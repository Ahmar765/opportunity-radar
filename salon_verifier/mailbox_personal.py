"""Per-browser helper pairing and results. Worker credentials never authorize browser APIs."""
from contextlib import nullcontext
import hashlib
import json
from http.cookies import SimpleCookie, CookieError
import secrets
import time
from urllib.parse import urlsplit

try:
    from . import mailbox_bridge as bridge, radar_core as core, radar_providers as providers, radar_service as service
except ImportError:
    import mailbox_bridge as bridge
    import radar_core as core
    import radar_providers as providers
    import radar_service as service

PREFIX = bridge.PREFIX
WORKER_PATHS = (PREFIX + "claim", PREFIX + "device/work", PREFIX + "device/result")
BROWSER_PATHS = (PREFIX + "pair", PREFIX + "start", PREFIX + "disconnect", PREFIX + "pause")
COOKIE = "mailbox_browser"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def connect(app):
    c = bridge.connect(app)
    c.executescript("""
      CREATE TABLE IF NOT EXISTS mailbox_sessions (owner TEXT PRIMARY KEY, expires REAL NOT NULL);
      CREATE TABLE IF NOT EXISTS mailbox_pairs (code_hash TEXT PRIMARY KEY, owner TEXT NOT NULL UNIQUE, expires REAL NOT NULL);
      CREATE TABLE IF NOT EXISTS mailbox_devices (id TEXT PRIMARY KEY, owner TEXT NOT NULL UNIQUE,
        token_hash TEXT NOT NULL, name TEXT NOT NULL, seen REAL NOT NULL DEFAULT 0);
      CREATE TABLE IF NOT EXISTS mailbox_batches (owner TEXT PRIMARY KEY, snapshot TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS mailbox_personal_jobs (owner TEXT, snapshot TEXT, email TEXT,
        device TEXT NOT NULL, token TEXT NOT NULL, lease_until REAL NOT NULL, result TEXT,
        PRIMARY KEY(owner,snapshot,email));
    """)
    return c


def owner_for(app, headers):
    try:
        cookie = SimpleCookie()
        cookie.load(headers.get("Cookie", ""))
        token = cookie[COOKIE].value
        if len(token) != 64:
            return ""
    except (KeyError, ValueError, CookieError):
        return ""
    c = connect(app)
    try:
        owner = digest(token)
        return owner if c.execute("SELECT 1 FROM mailbox_sessions WHERE owner=? AND expires>?", (owner, time.time())).fetchone() else ""
    finally:
        c.close()


def browser_session(app, handler):
    owner = owner_for(app, handler.headers)
    token = ""
    if not owner:
        token = secrets.token_hex(32)
        owner = digest(token)
    c = connect(app)
    try:
        expired = [row[0] for row in c.execute("SELECT owner FROM mailbox_sessions WHERE expires<?", (time.time(),))]
        for old in expired:
            for table in ("mailbox_sessions", "mailbox_pairs", "mailbox_devices", "mailbox_batches", "mailbox_personal_jobs"):
                c.execute(f"DELETE FROM {table} WHERE owner=?", (old,))
        c.execute("INSERT OR REPLACE INTO mailbox_sessions VALUES (?,?)", (owner, time.time() + 30 * 86400))
        c.commit()
        return owner, token
    finally:
        c.close()


def device_for(c, headers):
    credential = headers.get("X-Mailbox-Agent-Secret", "")
    parts = credential.split(".")
    if len(parts) != 2 or len(parts[1]) < 32:
        return None
    return c.execute("SELECT d.id,d.owner,d.name FROM mailbox_devices d JOIN mailbox_sessions s ON s.owner=d.owner "
                     "WHERE d.id=? AND d.token_hash=? AND s.expires>?",
                     (parts[0], digest(parts[1]), time.time())).fetchone()


def pair(c, owner):
    code = secrets.token_hex(6).upper()
    c.execute("DELETE FROM mailbox_pairs WHERE expires<?", (time.time(),))
    c.execute("INSERT OR REPLACE INTO mailbox_pairs VALUES (?,?,?)", (digest(code), owner, time.time() + 300))
    c.commit()
    return {"code": "-".join(code[i:i+4] for i in range(0, 12, 4)), "expires_in": 300}


def claim(c, payload):
    code = str(payload.get("code", "")).replace("-", "").replace(" ", "").upper()
    name = str(payload.get("name", "My computer")).strip()[:80] or "My computer"
    if len(code) != 12:
        raise ValueError("Enter the 12-character connection code shown on the website")
    c.execute("BEGIN IMMEDIATE")
    row = c.execute("SELECT owner FROM mailbox_pairs WHERE code_hash=? AND expires>?", (digest(code), time.time())).fetchone()
    if not row:
        raise ValueError("Connection code expired or already used. Create a new code on the website.")
    owner = row[0]
    device_id, token = secrets.token_hex(16), secrets.token_urlsafe(48)
    c.execute("DELETE FROM mailbox_devices WHERE owner=?", (owner,))
    c.execute("DELETE FROM mailbox_personal_jobs WHERE owner=? AND result IS NULL", (owner,))
    c.execute("INSERT INTO mailbox_devices VALUES (?,?,?,?,?)", (device_id, owner, digest(token), name, time.time()))
    c.execute("DELETE FROM mailbox_pairs WHERE owner=?", (owner,))
    c.commit()
    return {"credential": device_id + "." + token, "device_id": device_id, "name": name}


def helper_status(app, owner):
    c = connect(app)
    try:
        snapshot, _, rows = bridge.current(app, c)
        device = c.execute("SELECT name,seen FROM mailbox_devices WHERE owner=?", (owner,)).fetchone()
        batch = c.execute("SELECT snapshot FROM mailbox_batches WHERE owner=?", (owner,)).fetchone()
        total = len({r["contacts"]["companyemail"]["value"].casefold() for r in rows
                     if providers.EMAIL_RE.fullmatch(r["contacts"]["companyemail"]["value"])})
        checked = c.execute("SELECT COUNT(*) FROM mailbox_personal_jobs WHERE owner=? AND snapshot=? AND result IS NOT NULL", (owner, snapshot)).fetchone()[0]
        pending = bool(c.execute("SELECT 1 FROM mailbox_pairs WHERE owner=? AND expires>?", (owner, time.time())).fetchone())
        return {"personal": True, "available": True, "configured": bool(device),
                "online": bool(device and time.time() - device[1] < 150), "device_name": device[0] if device else "",
                "checked": checked, "total": total, "scan_ready": bool(snapshot),
                "active": bool(snapshot and batch and batch[0] == snapshot), "pair_pending": pending}
    finally:
        c.close()


def start(app, c, owner):
    if not c.execute("SELECT 1 FROM mailbox_devices WHERE owner=?", (owner,)).fetchone():
        raise ValueError("Connect your computer first")
    snapshot, _, _ = bridge.current(app, c)
    if not snapshot:
        raise ValueError("Finish a current Radar scan with email checks enabled first")
    c.execute("INSERT OR REPLACE INTO mailbox_batches VALUES (?,?)", (owner, snapshot))
    c.execute("DELETE FROM mailbox_personal_jobs WHERE owner=? AND snapshot<>?", (owner, snapshot))
    c.commit()
    return {"started": True}


def work(app, c, device):
    device_id, owner, _ = device
    snapshot, _, rows = bridge.current(app, c)
    c.execute("BEGIN IMMEDIATE")
    c.execute("UPDATE mailbox_devices SET seen=? WHERE id=?", (time.time(), device_id))
    batch = c.execute("SELECT snapshot FROM mailbox_batches WHERE owner=?", (owner,)).fetchone()
    if not snapshot or not batch or batch[0] != snapshot:
        c.commit()
        return {"job": None, "reason": "On the website, finish the Radar scan and click Check emails on my computer"}
    emails = sorted({r["contacts"]["companyemail"]["value"].casefold() for r in rows
                     if providers.EMAIL_RE.fullmatch(r["contacts"]["companyemail"]["value"])})
    for email in emails:
        saved = c.execute("SELECT result,lease_until FROM mailbox_personal_jobs WHERE owner=? AND snapshot=? AND email=?", (owner, snapshot, email)).fetchone()
        if saved and (saved[0] is not None or saved[1] > time.time()):
            continue
        token = secrets.token_urlsafe(32)
        c.execute("INSERT OR REPLACE INTO mailbox_personal_jobs VALUES (?,?,?,?,?,?,NULL)",
                  (owner, snapshot, email, device_id, token, time.time() + 300))
        c.commit()
        return {"job": {"snapshot": snapshot, "email": email, "token": token}}
    c.commit()
    return {"job": None, "reason": "All emails in your current scan have been checked"}


def submit(app, c, device, payload):
    device_id, owner, _ = device
    snapshot, email, token = (payload.get(key, "") for key in ("snapshot", "email", "token"))
    raw = payload.get("reacher")
    if not all(isinstance(v, str) for v in (snapshot, email, token)) or not isinstance(raw, dict):
        raise ValueError("Expected job identity and raw Reacher result")
    if str(raw.get("input", "")).strip().casefold() != email:
        raise ValueError("Result does not match the leased email")
    active, settings, _ = bridge.current(app, c)
    if not active or snapshot != active:
        raise ValueError("This scan changed; discard the old job")
    c.execute("BEGIN IMMEDIATE")
    batch = c.execute("SELECT snapshot FROM mailbox_batches WHERE owner=?", (owner,)).fetchone()
    if not batch or batch[0] != snapshot:
        raise ValueError("Computer checks were paused; discard this job")
    job = c.execute("SELECT result,lease_until FROM mailbox_personal_jobs WHERE owner=? AND snapshot=? AND email=? AND device=? AND token=?",
                    (owner, snapshot, email, device_id, token)).fetchone()
    if not job or job[1] < time.time():
        raise ValueError("Mailbox lease expired or belongs to another helper")
    if job[0] is not None:
        c.rollback()
        return {"accepted": True, "duplicate": True}
    result = dict(providers.normalize_reacher(email, raw, settings["allow_role_accounts"]),
                  verification_level="mailbox", verification_origin="personal_computer_helper", verified_at=core.now())
    c.execute("UPDATE mailbox_personal_jobs SET result=? WHERE owner=? AND snapshot=? AND email=?", (json.dumps(result), owner, snapshot, email))
    c.execute("UPDATE mailbox_devices SET seen=? WHERE id=?", (time.time(), device_id))
    c.commit()
    return {"accepted": True, "status": result["status"]}


def overlay(app, owner, records):
    """Apply only this browser's results, before filters and CSV selection."""
    c = connect(app)
    try:
        snapshot, settings, _ = bridge.current(app, c)
        if not snapshot:
            return records
        results = {row[0]: json.loads(row[1]) for row in c.execute(
            "SELECT email,result FROM mailbox_personal_jobs WHERE owner=? AND snapshot=? AND result IS NOT NULL", (owner, snapshot))}
        if not results:
            return records
        checks = [dict(row) for row in c.execute("SELECT * FROM checks")]
        for record in records:
            email = record["contacts"]["companyemail"]["value"].casefold()
            if email in results:
                values, row_checks = service.row_input(app, record["row_id"], record["source_values"], checks)
                record["contacts"]["companyemail"] = core.contact_status(values, row_checks, results[email])["companyemail"]
                core.finalize(record, settings)
        return records
    finally:
        c.close()


def browser_request_allowed(handler):
    if handler.headers.get("X-Mailbox-UI") != "1":
        return False
    origin = handler.headers.get("Origin", "")
    if origin and urlsplit(origin).netloc != handler.headers.get("Host", ""):
        return False
    return handler.headers.get("Sec-Fetch-Site", "same-origin") != "cross-site"


def handle_get(app, handler, parsed):
    if parsed.path in (PREFIX + "download", PREFIX + "download-source"):
        name = "mailbox-helper-source.zip" if parsed.path.endswith("-source") else "mailbox-helper-windows.zip"
        path = app.ROOT / "downloads" / name
        if not path.is_file():
            handler.reply({"error": "The helper download is not packaged on this deployment yet"}, 503)
            return True
        handler.send_response(200)
        handler.send_header("Content-Type", "application/zip")
        handler.send_header("Content-Disposition", f'attachment; filename="{name}"')
        handler.send_header("Content-Length", str(path.stat().st_size))
        handler.end_headers()
        with path.open("rb") as source:
            while data := source.read(256 * 1024):
                handler.wfile.write(data)
        return True
    if parsed.path != PREFIX + "status":
        return False
    owner, token = browser_session(app, handler)
    data = json.dumps(helper_status(app, owner)).encode()
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    if token:
        secure = "; Secure" if handler.headers.get("X-Forwarded-Proto") == "https" else ""
        handler.send_header("Set-Cookie", f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000{secure}")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)
    return True


def handle_post(app, handler, path):
    if path not in WORKER_PATHS + BROWSER_PATHS:
        return False
    c = None
    try:
        payload = None
        if path.endswith("/claim"):
            length = int(handler.headers.get("Content-Length", "0"))
            if not 0 <= length <= 200_000:
                raise ValueError("Mailbox request too large")
            payload = json.loads(handler.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object")
            code = str(payload.get("code", "")).replace("-", "").replace(" ", "").upper()
            if not hasattr(app, "WORKSPACE_ID") and hasattr(app, "WORKSPACE_MANAGER"):
                ws_id = app.WORKSPACE_MANAGER.store(app.STATE_ROOT).lookup_pair_route(digest(code))
                if ws_id:
                    app = app.WORKSPACE_MANAGER.get_workspace(app.STATE_ROOT, ws_id).proxy()
        elif path in (PREFIX + "device/work", PREFIX + "device/result"):
            device_id = handler.headers.get("X-Mailbox-Agent-Secret", "").split(".")[0]
            if device_id and not hasattr(app, "WORKSPACE_ID") and hasattr(app, "WORKSPACE_MANAGER"):
                ws_id = app.WORKSPACE_MANAGER.store(app.STATE_ROOT).lookup_device_route(device_id)
                if ws_id:
                    app = app.WORKSPACE_MANAGER.get_workspace(app.STATE_ROOT, ws_id).proxy()

        with (app.use_workspace() if hasattr(app, "use_workspace") else nullcontext()):
            c = connect(app)
            device = None
            owner = ""
            if path in BROWSER_PATHS:
                owner = owner_for(app, handler.headers)
                if not owner or not browser_request_allowed(handler):
                    handler.reply({"error": "Open the helper controls in this browser first"}, 403)
                    return True
            elif not path.endswith("/claim"):
                device = device_for(c, handler.headers)
                if not device:
                    handler.reply({"error": "This helper is disconnected. Create a new connection code."}, 401)
                    return True
            if payload is None:
                length = int(handler.headers.get("Content-Length", "0"))
                if not 0 <= length <= 200_000:
                    raise ValueError("Mailbox request too large")
                payload = json.loads(handler.rfile.read(length) or b"{}")
                if not isinstance(payload, dict):
                    raise ValueError("Expected a JSON object")
            with app.JOB_LOCK:
                if path.endswith("/claim"):
                    result = claim(c, payload)
                    if hasattr(app, "WORKSPACE_ID") and hasattr(app, "WORKSPACE_MANAGER"):
                        store = app.WORKSPACE_MANAGER.store(app.BASE_STATE_ROOT)
                        code = str(payload.get("code", "")).replace("-", "").replace(" ", "").upper()
                        store.delete_pair_route(digest(code))
                        store.register_device_route(result["device_id"], app.WORKSPACE_ID, time.time() + 30 * 86400)
                elif path.endswith("/pair"):
                    result = pair(c, owner)
                    if hasattr(app, "WORKSPACE_ID") and hasattr(app, "WORKSPACE_MANAGER"):
                        code = result["code"].replace("-", "")
                        app.WORKSPACE_MANAGER.store(app.BASE_STATE_ROOT).register_pair_route(
                            digest(code), app.WORKSPACE_ID, time.time() + result["expires_in"]
                        )
                elif path.endswith("/start"):
                    result = start(app, c, owner)
                elif path.endswith("/pause"):
                    c.execute("DELETE FROM mailbox_batches WHERE owner=?", (owner,))
                    c.commit()
                    result = {"paused": True}
                elif path.endswith("/disconnect"):
                    for table in ("mailbox_devices", "mailbox_pairs", "mailbox_batches"):
                        c.execute(f"DELETE FROM {table} WHERE owner=?", (owner,))
                    c.commit()
                    if hasattr(app, "WORKSPACE_ID") and hasattr(app, "WORKSPACE_MANAGER"):
                        app.WORKSPACE_MANAGER.store(app.BASE_STATE_ROOT).clear_routes_for_workspace(app.WORKSPACE_ID)
                    result = {"disconnected": True}
                elif path.endswith("/work"):
                    result = work(app, c, device)
                else:
                    result = submit(app, c, device, payload)
            handler.reply(result)
    except (ValueError, TypeError) as exc:
        handler.reply({"error": str(exc)}, 400)
    finally:
        if c is not None:
            c.close()
    return True
