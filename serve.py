"""
Run Tiny Competitor Watch on your own computer.

    cp .env.example .env      (once, then add your keys)
    python3 serve.py
    -> open http://localhost:8000

Serves public/index.html and the same /api/brief and /api/run endpoints
that Vercel runs in production.
"""

import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "api"))
import _common  # noqa: E402

_common.load_env()
import _lib  # noqa: E402

PORT = int(os.environ.get("PORT", 8000))


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=os.path.join(ROOT, "public"), **kw)

    def _json(self, status, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/brief"):
            return self._json(*_lib.handle_brief())
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/run"):
            length = int(self.headers.get("content-length") or 0)
            return self._json(*_lib.handle_run(json.loads(self.rfile.read(length) or b"{}")))
        self.send_error(404)

    def log_message(self, fmt, *args):
        msg = fmt % args          # only log API calls
        if "/api/" in msg:
            sys.stderr.write("  " + msg + "\n")


if __name__ == "__main__":
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Note: ANTHROPIC_API_KEY isn't set, so checks will fail. Add it to .env\n")
    print(f"Tiny Competitor Watch running at http://localhost:{PORT}  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
