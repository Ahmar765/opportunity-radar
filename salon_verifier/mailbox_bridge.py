"""Authenticated outbound PC worker bridge; no SMTP listener is exposed publicly."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time

try:
    from . import radar_service as service, radar_core as core, radar_providers as providers
except ImportError:
    import radar_service as service
    import radar_core as core
    import radar_providers as providers

PREFIX = "/api/radar/mailbox/"
PATHS = (PREFIX + "work", PREFIX + "result")


def authorized(headers):
    expected = os.environ.get("MAILBOX_AGENT_SECRET", "")
    supplied = headers.get("X-Mailbox-Agent-Secret", "")
    return len(expected) >= 32 and hmac.compare_digest(expected.encode(), supplied.encode())


def connect(app):
    c = service.connect(app)
    c.executescript("""
      CREATE TABLE IF NOT EXISTS mailbox_jobs (
        snapshot TEXT, email TEXT, token TEXT NOT NULL, lease_until REAL NOT NULL,
        result TEXT, PRIMARY KEY(snapshot,email));
      CREATE TABLE IF NOT EXISTS mailbox_worker (id INTEGER PRIMARY KEY CHECK(id=1), seen REAL NOT NULL);
    """)
    return c


def current(app, c):
    settings = service.settings_for(c)
    state, meta = service.state_for(app, c, settings)
    if state != "complete" or not settings["email"]:
        return "", settings, []
    snapshot = hashlib.sha256(json.dumps(meta, sort_keys=True).encode()).hexdigest()
    rows = [json.loads(row[0]) for row in c.execute("SELECT payload FROM radar_leads ORDER BY row_id")]
    return snapshot, settings, rows


def status(app, c, snapshot="", rows=()):
    worker = c.execute("SELECT seen FROM mailbox_worker WHERE id=1").fetchone()
    online = bool(worker and time.time() - worker[0] < 150)
    total = len({r["contacts"]["companyemail"]["value"].casefold() for r in rows
                 if providers.EMAIL_RE.fullmatch(r["contacts"]["companyemail"]["value"])})
    done = c.execute("SELECT COUNT(*) FROM mailbox_jobs WHERE snapshot=? AND result IS NOT NULL", (snapshot,)).fetchone()[0] if snapshot else 0
    return {"configured": len(os.environ.get("MAILBOX_AGENT_SECRET", "")) >= 32,
            "online": online, "checked": done, "total": total,
            "last_seen": worker[0] if worker else None}


def public_status(app):
    c = connect(app)
    try:
        with app.JOB_LOCK:
            snapshot, _, rows = current(app, c)
            return status(app, c, snapshot, rows)
    finally:
        c.close()


def work(app):
    c = connect(app)
    try:
        with app.JOB_LOCK:
            snapshot, _, rows = current(app, c)
            c.execute("BEGIN IMMEDIATE")
            c.execute("INSERT OR REPLACE INTO mailbox_worker VALUES (1,?)", (time.time(),))
            if not snapshot:
                c.commit()
                return {"job": None, "reason": "Waiting for a complete, current radar scan with email checks enabled"}
            c.execute("DELETE FROM mailbox_jobs WHERE snapshot<>?", (snapshot,))
            emails = sorted({r["contacts"]["companyemail"]["value"].casefold() for r in rows
                             if providers.EMAIL_RE.fullmatch(r["contacts"]["companyemail"]["value"])})
            for email in emails:
                saved = c.execute("SELECT result,lease_until FROM mailbox_jobs WHERE snapshot=? AND email=?", (snapshot, email)).fetchone()
                if saved and (saved[0] is not None or saved[1] > time.time()):
                    continue
                token = secrets.token_urlsafe(32)
                c.execute("INSERT OR REPLACE INTO mailbox_jobs VALUES (?,?,?,?,NULL)",
                          (snapshot, email, token, time.time() + 300))
                c.commit()
                return {"job": {"snapshot": snapshot, "email": email, "token": token}}
            c.commit()
            return {"job": None, "reason": "All unique emails checked or currently leased"}
    finally:
        c.close()


def submit(app, payload):
    snapshot, email, token = (payload.get(key, "") for key in ("snapshot", "email", "token"))
    raw = payload.get("reacher")
    if not all(isinstance(v, str) for v in (snapshot, email, token)) or not isinstance(raw, dict):
        raise ValueError("Expected job identity and a raw Reacher response")
    if str(raw.get("input", "")).strip().casefold() != email.casefold():
        raise ValueError("Reacher response does not match the leased email")
    c = connect(app)
    try:
        with app.JOB_LOCK:
            active, settings, rows = current(app, c)
            if not active or snapshot != active:
                raise ValueError("This scan changed; discard the old mailbox job")
            c.execute("BEGIN IMMEDIATE")
            job = c.execute("SELECT token,lease_until,result FROM mailbox_jobs WHERE snapshot=? AND email=?", (snapshot, email)).fetchone()
            if not job or not hmac.compare_digest(job[0], token) or job[1] < time.time():
                raise ValueError("Mailbox job lease expired or does not match")
            if job[2] is not None:
                c.rollback()
                return {"accepted": True, "duplicate": True}
            result = dict(providers.normalize_reacher(email, raw, settings["allow_role_accounts"]),
                          verification_level="mailbox", verification_origin="computer_helper", verified_at=core.now())
            checks = [dict(row) for row in c.execute("SELECT * FROM checks")]
            for record in rows:
                if record["contacts"]["companyemail"]["value"].casefold() != email:
                    continue
                values, row_checks = service.row_input(app, record["row_id"], record["source_values"], checks)
                record["contacts"]["companyemail"] = core.contact_status(values, row_checks, result)["companyemail"]
                core.finalize(record, settings)
                c.execute("UPDATE radar_leads SET payload=? WHERE row_id=?", (json.dumps(record), record["row_id"]))
            c.execute("UPDATE mailbox_jobs SET result=? WHERE snapshot=? AND email=?", (json.dumps(result), snapshot, email))
            c.execute("INSERT OR REPLACE INTO mailbox_worker VALUES (1,?)", (time.time(),))
            c.commit()
            return {"accepted": True, "status": result["status"]}
    finally:
        c.close()


def handle_post(app, handler, path):
    if path not in PATHS:
        return False
    if not authorized(handler.headers):
        handler.reply({"error": "Mailbox helper authentication required"}, 401)
        return True
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        if not 0 <= length <= 200_000:
            raise ValueError("Mailbox request too large")
        payload = json.loads(handler.rfile.read(length) or b"{}")
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        handler.reply(work(app) if path.endswith("/work") else submit(app, payload))
    except (TypeError, ValueError) as exc:
        handler.reply({"error": str(exc)}, 400)
    return True
