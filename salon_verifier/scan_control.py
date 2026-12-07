"""Durable checkpoints and cooperative stop/resume for website and email work."""
from __future__ import annotations

import contextvars
import hashlib
import json
import time
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait


class Paused(Exception):
    pass


def connect(app):
    c = app.connect()
    c.executescript("""
      CREATE TABLE IF NOT EXISTS scan_sessions (
        kind TEXT PRIMARY KEY, signature TEXT, source_hash TEXT, reference_hash TEXT,
        options TEXT, state TEXT, phase TEXT, updated_at REAL);
      CREATE TABLE IF NOT EXISTS scan_items (
        kind TEXT, group_name TEXT, item_key TEXT, payload TEXT,
        PRIMARY KEY(kind,group_name,item_key));
    """)
    return c


def reference_hash(app):
    return hashlib.sha256(app.REFERENCE.read_bytes()).hexdigest() if app.REFERENCE.exists() else ""


class Checkpoint:
    def __init__(self, app, kind, signature, options, resume=False):
        self.app, self.kind = app, kind
        self.c = connect(app)
        signature = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
        old = self.c.execute("SELECT * FROM scan_sessions WHERE kind=?", (kind,)).fetchone()
        if resume and (not old or old["signature"] != signature):
            self.c.close()
            raise ValueError("Saved progress no longer matches the source, checks or settings. Start a fresh scan.")
        if resume and time.time() - old["updated_at"] > options.get("fresh_days", 7) * 86400:
            self.c.close()
            raise ValueError("Saved progress has expired. Start a fresh scan for current evidence.")
        if not resume:
            self.c.execute("DELETE FROM scan_items WHERE kind=?", (kind,))
        self.c.execute("INSERT OR REPLACE INTO scan_sessions VALUES (?,?,?,?,?,?,?,?)", (
            kind, signature, app.source_fingerprint(), reference_hash(app), json.dumps(options), "running",
            old["phase"] if resume else "starting", time.time()))
        self.c.commit()

    def items(self, group):
        return {row[0]: json.loads(row[1]) for row in self.c.execute(
            "SELECT item_key,payload FROM scan_items WHERE kind=? AND group_name=?", (self.kind, group))}

    def put(self, group, key, payload):
        self.c.execute("INSERT OR REPLACE INTO scan_items VALUES (?,?,?,?)", (self.kind, group, str(key), json.dumps(payload)))
        self.c.execute("UPDATE scan_sessions SET updated_at=? WHERE kind=?", (time.time(), self.kind))
        self.c.commit()

    def state(self, state, phase=None):
        self.c.execute("UPDATE scan_sessions SET state=?,phase=COALESCE(?,phase),updated_at=? WHERE kind=?", (state, phase, time.time(), self.kind))
        self.c.commit()

    def check_stop(self):
        if self.app.STOP_EVENT.is_set():
            raise Paused()

    def map(self, group, keys, worker, workers=4, progress=None, on_result=None):
        """Schedule at most `workers` requests; finish/save in-flight work before pausing."""
        keys = list(dict.fromkeys(str(key) for key in keys))
        saved = self.items(group)
        results = {key: saved[key] for key in keys if key in saved}
        remaining = iter(key for key in keys if key not in results)
        self.state("running", group)
        if progress:
            progress(len(results), len(keys))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            active = {}
            def fill():
                while len(active) < workers and not self.app.STOP_EVENT.is_set():
                    key = next(remaining, None)
                    if key is None:
                        break
                    active[pool.submit(contextvars.copy_context().run, worker, key)] = key
            fill()
            while active:
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for task in done:
                    key = active.pop(task)
                    result = task.result()
                    self.put(group, key, result)
                    results[key] = result
                    if on_result:
                        on_result(key, result)
                    if progress:
                        progress(len(results), len(keys))
                fill()
        self.check_stop()
        return results

    def close(self):
        self.c.close()


def status(app):
    c = connect(app)
    try:
        row = c.execute("SELECT * FROM scan_sessions ORDER BY updated_at DESC LIMIT 1").fetchone()
        if not row or row["state"] == "complete":
            return {"resumable": False, "phase": "", "state": "idle"}
        matches = row["source_hash"] == app.source_fingerprint() and row["reference_hash"] == reference_hash(app)
        options = json.loads(row["options"])
        matches = matches and time.time() - row["updated_at"] <= options.get("fresh_days", 7) * 86400
        if row["kind"] == "radar" and matches:
            settings = app.radar_service.settings_for(c)
            matches = options.get("config_hash") == app.radar_service.config_hash(settings)
        return {"resumable": matches, "kind": row["kind"], "phase": row["phase"], "state": row["state"],
                "options": options, "reason": "" if matches else "Source, reference or settings changed; start a new scan"}
    finally:
        c.close()


def handle_post(app, handler, path):
    if path not in ("/api/scan/stop", "/api/scan/resume"):
        return False
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        if not 0 <= length <= 1000:
            raise ValueError("Scan control request is too large")
        handler.rfile.read(length)
        with app.JOB_LOCK:
            if path.endswith("/stop"):
                if app.JOB["state"] != "running":
                    handler.reply({"error": "There is no active scan to stop"}, 409)
                    return True
                app.STOP_EVENT.set()
                app.JOB["stop_requested"] = True
                handler.reply({"stopping": True, "message": "Stopping after in-flight requests are saved. Completed work will be retained."})
                return True
            if app.JOB["state"] == "running":
                handler.reply({"error": "Wait for in-flight requests to finish before resuming"}, 409)
                return True
            saved = status(app)
            if not saved["resumable"]:
                handler.reply({"error": saved.get("reason") or "No resumable scan for this sheet"}, 409)
                return True
            app.STOP_EVENT.clear()
            app.JOB.update(state="running", phase="resuming", error="", stop_requested=False)
            if saved["kind"] == "radar":
                target, args, kwargs = app.radar_service.run, (app,), {"resume": True}
            else:
                options = saved["options"]
                target, args, kwargs = app.run_verification, (options["online"], options["radar"]), {"resume": True}
            threading.Thread(target=target, args=args, kwargs=kwargs, daemon=True).start()
            handler.reply({"resumed": True, "message": "Completed requests are cached; continuing pending work."})
    except (ValueError, TypeError) as exc:
        handler.reply({"error": str(exc)}, 400)
    return True
