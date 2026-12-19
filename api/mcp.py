from http.server import BaseHTTPRequestHandler
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root, so `core` imports on Vercel
from core.mcp import handle_http, MAX_BODY


class handler(BaseHTTPRequestHandler):
    def _send(self, status, headers, body):
        self.send_response(status)
        for k, v in headers.items():
            if k.lower() != "content-length":
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            n = int(self.headers.get("content-length", "0"))
        except ValueError:
            n = 0
        body = self.rfile.read(min(max(n, 0), MAX_BODY + 1))
        self._send(*handle_http("POST", dict(self.headers), body))

    def do_GET(self):
        self._send(*handle_http("GET", dict(self.headers), b""))

    def do_DELETE(self):
        self._send(*handle_http("DELETE", dict(self.headers), b""))

    def log_message(self, *a):   # never log request lines (privacy)
        pass
