"""Per-browser workspace isolation and session persistence."""
from __future__ import annotations

from contextlib import closing, contextmanager
from contextvars import ContextVar
import functools
import hashlib
import json
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import threading
import time

COOKIE_NAME = "verifier_session"
SESSION_TTL = 30 * 86400
_TOKEN_RE = re.compile(r"^[0-9a-f]{64}$")
_ACTIVE_WORKSPACE: ContextVar[Workspace | None] = ContextVar("verifier_workspace", default=None)


def active_workspace() -> Workspace | None:
    return _ACTIVE_WORKSPACE.get()


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def valid_hex_id(value: str) -> bool:
    return isinstance(value, str) and bool(_TOKEN_RE.fullmatch(value))


class SessionStore:
    """SQLite-backed registry for browser workspaces and helper routing."""

    def __init__(self, base_state_root: Path):
        self.base_state_root = Path(base_state_root)
        self.db_path = self.base_state_root / "sessions.sqlite3"
        self.lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(self.db_path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def _init_db(self) -> None:
        with self.lock, closing(self._connect()) as c, c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS workspace_sessions (
                    ws_id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mailbox_pair_routes (
                    code_hash TEXT PRIMARY KEY,
                    ws_id TEXT NOT NULL,
                    expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mailbox_device_routes (
                    device_id TEXT PRIMARY KEY,
                    ws_id TEXT NOT NULL,
                    expires REAL NOT NULL
                );
            """)

    def session_for_token(self, token: str) -> str:
        if not valid_hex_id(token):
            return ""
        ws_id = digest(token)
        now = time.time()
        with self.lock, closing(self._connect()) as c:
            row = c.execute(
                "SELECT expires FROM workspace_sessions WHERE ws_id=? AND expires>?",
                (ws_id, now),
            ).fetchone()
            if not row:
                return ""
            if row["expires"] - now < SESSION_TTL - 86400:
                c.execute(
                    "UPDATE workspace_sessions SET updated_at=?, expires=? WHERE ws_id=?",
                    (now, now + SESSION_TTL, ws_id),
                )
                c.commit()
            return ws_id

    def create_session(self, protected_ws_ids=None, on_cleanup=None) -> tuple[str, str]:
        protected = set(protected_ws_ids or ())
        now = time.time()
        token = secrets.token_hex(32)
        ws_id = digest(token)
        expired_ids = []
        with self.lock, closing(self._connect()) as c:
            rows = c.execute("SELECT ws_id FROM workspace_sessions WHERE expires<?", (now,)).fetchall()
            for row in rows:
                old = row[0]
                if old in protected:
                    continue
                expired_ids.append(old)
                c.execute("DELETE FROM workspace_sessions WHERE ws_id=?", (old,))
                c.execute("DELETE FROM mailbox_pair_routes WHERE ws_id=?", (old,))
                c.execute("DELETE FROM mailbox_device_routes WHERE ws_id=?", (old,))
            c.execute("DELETE FROM mailbox_pair_routes WHERE expires<?", (now,))
            c.execute("DELETE FROM mailbox_device_routes WHERE expires<?", (now,))
            c.execute(
                "INSERT INTO workspace_sessions (ws_id, created_at, updated_at, expires) VALUES (?,?,?,?)",
                (ws_id, now, now, now + SESSION_TTL),
            )
            c.commit()
        for old in expired_ids:
            if on_cleanup:
                on_cleanup(old)
            if valid_hex_id(old):
                shutil.rmtree(self.base_state_root / "workspaces" / old, ignore_errors=True)
        return ws_id, token

    def register_pair_route(self, code_hash: str, ws_id: str, expires: float) -> None:
        if not valid_hex_id(ws_id):
            return
        with self.lock, closing(self._connect()) as c, c:
            c.execute("DELETE FROM mailbox_pair_routes WHERE expires<?", (time.time(),))
            c.execute("INSERT OR REPLACE INTO mailbox_pair_routes VALUES (?,?,?)", (code_hash, ws_id, expires))

    def lookup_pair_route(self, code_hash: str) -> str:
        with self.lock, closing(self._connect()) as c:
            row = c.execute(
                "SELECT ws_id FROM mailbox_pair_routes WHERE code_hash=? AND expires>?",
                (code_hash, time.time()),
            ).fetchone()
            return row[0] if row else ""

    def delete_pair_route(self, code_hash: str) -> None:
        with self.lock, closing(self._connect()) as c, c:
            c.execute("DELETE FROM mailbox_pair_routes WHERE code_hash=?", (code_hash,))

    def register_device_route(self, device_id: str, ws_id: str, expires: float) -> None:
        if not valid_hex_id(ws_id):
            return
        with self.lock, closing(self._connect()) as c, c:
            c.execute("DELETE FROM mailbox_device_routes WHERE ws_id=?", (ws_id,))
            c.execute("INSERT OR REPLACE INTO mailbox_device_routes VALUES (?,?,?)", (device_id, ws_id, expires))

    def lookup_device_route(self, device_id: str) -> str:
        with self.lock, closing(self._connect()) as c:
            row = c.execute(
                "SELECT ws_id FROM mailbox_device_routes WHERE device_id=? AND expires>?",
                (device_id, time.time()),
            ).fetchone()
            return row[0] if row else ""

    def clear_routes_for_workspace(self, ws_id: str) -> None:
        with self.lock, closing(self._connect()) as c, c:
            c.execute("DELETE FROM mailbox_pair_routes WHERE ws_id=?", (ws_id,))
            c.execute("DELETE FROM mailbox_device_routes WHERE ws_id=?", (ws_id,))


class Workspace:
    """Isolated per-session state for spreadsheets, checks, radar scans, and jobs."""

    def __init__(self, ws_id: str, state_root: Path, app_module):
        self.ws_id = ws_id
        self.state_root = Path(state_root)
        self.app_module = app_module
        self.uploads = self.state_root / "uploads"
        self.selection = self.state_root / "selection.json"
        self.db = self.state_root / "verifier.sqlite3"
        self.reference = self.state_root / "reference.csv"
        self.public_findings = self.state_root / "public_findings.json"
        self.db_schema_lock = threading.Lock()
        self.job_lock = threading.RLock()
        self.stop_event = threading.Event()
        self.quality_lock = threading.Lock()
        self.quality_cache: dict = {}
        self.job = {
            "state": "idle", "done": 0, "total": 0, "phase": "",
            "websites_done": 0, "websites_total": 0, "error": "",
        }
        self.table_cache: tuple | None = None
        self.settings: dict = {}
        self.source: Path = app_module.DATA_ROOT / "No spreadsheet selected.csv"
        self.selected_sheet: str | None = None
        self.header_row: int = 0
        self.field_overrides: dict = {}
        self.excluded_columns: set[str] = set()
        self.fields: list[str] = []
        with self.activate():
            self.settings = app_module.load_settings()
            self.selected_sheet = self.settings.get("sheet")
            self.header_row = int(self.settings.get("header_row", 0) or 0)
            mapping = self.settings.get("mapping")
            self.field_overrides = dict(mapping) if isinstance(mapping, dict) else {}
            excluded = self.settings.get("excluded_columns")
            self.excluded_columns = {name for name in excluded if isinstance(name, str)} if isinstance(excluded, list) else set()
            self.source = app_module.choose_source()
            self.fields = app_module.current_table()[1]

    @contextmanager
    def activate(self):
        token = _ACTIVE_WORKSPACE.set(self)
        try:
            yield self
        finally:
            _ACTIVE_WORKSPACE.reset(token)

    def proxy(self) -> WorkspaceAppProxy:
        return WorkspaceAppProxy(self)


_WS_ATTR_MAP = {
    "STATE_ROOT": "state_root",
    "UPLOADS": "uploads",
    "SELECTION": "selection",
    "DB": "db",
    "REFERENCE": "reference",
    "PUBLIC_FINDINGS": "public_findings",
    "SETTINGS": "settings",
    "SOURCE": "source",
    "SELECTED_SHEET": "selected_sheet",
    "HEADER_ROW": "header_row",
    "FIELD_OVERRIDES": "field_overrides",
    "EXCLUDED_COLUMNS": "excluded_columns",
    "TABLE_CACHE": "table_cache",
    "FIELDS": "fields",
    "JOB": "job",
    "JOB_LOCK": "job_lock",
    "STOP_EVENT": "stop_event",
    "QUALITY_CACHE": "quality_cache",
    "QUALITY_LOCK": "quality_lock",
    "DB_SCHEMA_LOCK": "db_schema_lock",
    "WORKSPACE_ID": "ws_id",
}


class WorkspaceAppProxy:
    """Module-compatible facade that binds app calls to one Workspace."""

    def __init__(self, workspace: Workspace):
        object.__setattr__(self, "_ws", workspace)
        object.__setattr__(self, "_mod", workspace.app_module)

    def use_workspace(self):
        return self._ws.activate()

    def __getattr__(self, name: str):
        ws = object.__getattribute__(self, "_ws")
        mod = object.__getattribute__(self, "_mod")
        if name == "BASE_STATE_ROOT":
            return getattr(mod, "STATE_ROOT")
        if name in _WS_ATTR_MAP:
            return getattr(ws, _WS_ATTR_MAP[name])
        value = getattr(mod, name)
        if callable(value) and getattr(value, "__module__", None) == mod.__name__ and not isinstance(value, type):
            @functools.wraps(value)
            def bound(*args, **kwargs):
                with ws.activate():
                    return value(*args, **kwargs)
            return bound
        return value

    def __setattr__(self, name: str, value) -> None:
        ws = object.__getattribute__(self, "_ws")
        mod = object.__getattribute__(self, "_mod")
        if name in _WS_ATTR_MAP:
            setattr(ws, _WS_ATTR_MAP[name], value)
        else:
            setattr(mod, name, value)


class WorkspaceManager:
    """Tracks active in-memory workspaces per base state root."""

    def __init__(self, app_module):
        self.app_module = app_module
        self._lock = threading.Lock()
        self._stores: dict[Path, SessionStore] = {}
        self._workspaces: dict[tuple[Path, str], Workspace] = {}

    def store(self, base_state_root: Path) -> SessionStore:
        root = Path(base_state_root).resolve()
        with self._lock:
            existing = self._stores.get(root)
            if existing is None:
                existing = SessionStore(root)
                self._stores[root] = existing
            return existing

    def get_workspace(self, base_state_root: Path, ws_id: str) -> Workspace:
        if not valid_hex_id(ws_id):
            raise ValueError("Invalid workspace identifier")
        root = Path(base_state_root).resolve()
        key = (root, ws_id)
        with self._lock:
            ws = self._workspaces.get(key)
            if ws is None:
                ws = Workspace(ws_id, root / "workspaces" / ws_id, self.app_module)
                self._workspaces[key] = ws
            return ws

    def create_workspace(self, base_state_root: Path) -> tuple[Workspace, str]:
        root = Path(base_state_root).resolve()
        store = self.store(root)
        with self._lock:
            protected = {
                ws_id
                for (r, ws_id), ws in self._workspaces.items()
                if r == root and ws.job.get("state") == "running"
            }
        def drop(old_ws_id: str) -> None:
            with self._lock:
                self._workspaces.pop((root, old_ws_id), None)
        ws_id, token = store.create_session(protected_ws_ids=protected, on_cleanup=drop)
        return self.get_workspace(root, ws_id), token

    def resolve_token(self, base_state_root: Path, token: str) -> Workspace | None:
        if not token:
            return None
        root = Path(base_state_root).resolve()
        ws_id = self.store(root).session_for_token(token)
        if not ws_id:
            return None
        return self.get_workspace(root, ws_id)
