"""Railway entry point: persistent state and optional owner login."""
from __future__ import annotations

import base64
import binascii
import hmac
import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent / "source"))
import app as verifier  # noqa: E402


class HostedHandler(verifier.Handler):
    def authorized(self):
        if urlsplit(self.path).path in verifier.radar_service.mailbox_paths():
            return True  # mailbox_bridge authenticates these two worker-only endpoints.
        if os.environ.get("VERIFIER_PUBLIC_ACCESS", "").lower() == "true":
            return True
        password = os.environ.get("VERIFIER_WEB_PASSWORD", "")
        header = self.headers.get("Authorization", "")
        try:
            scheme, token = header.split(" ", 1)
            credentials = base64.b64decode(token, validate=True).decode("utf-8")
            _, supplied = credentials.split(":", 1)
            if (password and scheme.lower() == "basic"
                    and hmac.compare_digest(supplied.encode(), password.encode())):
                return True
        except (ValueError, UnicodeError, binascii.Error):
            pass
        body = b"Sign in to Spreadsheet Verifier."
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Spreadsheet Verifier", charset="UTF-8"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True
        return False

    def do_GET(self):
        if urlsplit(self.path).path == "/health":
            self.reply({"ok": True})
        elif self.authorized():
            super().do_GET()

    def do_POST(self):
        if self.authorized():
            super().do_POST()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()


def main():
    if os.environ.get("VERIFIER_PUBLIC_ACCESS", "").lower() != "true" and not os.environ.get("VERIFIER_WEB_PASSWORD"):
        raise SystemExit("Set VERIFIER_WEB_PASSWORD before publishing the verifier.")
    if not os.environ.get("VERIFIER_DATA_DIR"):
        raise SystemExit("Set VERIFIER_DATA_DIR to a mounted persistent volume.")
    with verifier.connect():
        pass
    port = int(os.environ.get("PORT", "8770"))
    server = ThreadingHTTPServer((os.environ.get("VERIFIER_HOST", "0.0.0.0"), port), HostedHandler)
    print(f"Spreadsheet Verifier listening on port {server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
