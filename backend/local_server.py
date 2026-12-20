"""Run the whole app locally with no AWS account:  python backend/local_server.py
Serves the frontend at http://localhost:8080 and the API at /api (in-memory database)."""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("ORGANIZER_KEY", "demo123")
os.environ.setdefault("FRONTEND_URL", "http://localhost:8080")

import app  # noqa: E402

FRONT = os.path.join(HERE, "..", "frontend")
TYPES = {".html": "text/html", ".css": "text/css", ".js": "application/javascript", ".svg": "image/svg+xml"}


class H(BaseHTTPRequestHandler):
    def _api(self):
        n = int(self.headers.get("Content-Length") or 0)
        event = {
            "rawPath": urlparse(self.path).path[len("/api"):] or "/",
            "requestContext": {"http": {"method": self.command}},
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": self.rfile.read(n).decode() if n else "",
        }
        r = app.handler(event)
        data = r["body"].encode()
        self.send_response(r["statusCode"])
        for k, v in r["headers"].items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/api"):
            return self._api()
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.normpath(os.path.join(FRONT, rel))
        if not full.startswith(os.path.normpath(FRONT)) or not os.path.isfile(full):
            self.send_error(404)
            return
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if urlparse(self.path).path.startswith("/api"):
            return self._api()
        self.send_error(404)

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"Winter Blood Guard running at http://localhost:{port}  (organizer passcode: {os.environ['ORGANIZER_KEY']})")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
