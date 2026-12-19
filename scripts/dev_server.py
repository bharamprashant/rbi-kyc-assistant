#!/usr/bin/env python3
"""Run the whole site locally, the way Vercel serves it: static files from public/, /api/<name> to api/<name>.py,
/mcp to the MCP endpoint. For demos without internet and for end-to-end tests. Usage: dev_server.py [port]"""
import importlib.util, sys
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import json as _json
_CFG = _json.loads((ROOT / "vercel.json").read_text())
REWRITES = {r["source"]: r["destination"] for r in _CFG.get("rewrites", [])}
SEC_HEADERS = [(h["key"], h["value"]) for blk in _CFG.get("headers", []) for h in blk["headers"]]
_handlers = {}


def api_handler(name):
    if name not in _handlers:
        f = ROOT / "api" / f"{name}.py"
        if not f.is_file() or not name.isidentifier():
            return None
        spec = importlib.util.spec_from_file_location(f"api_{name}", f)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        _handlers[name] = mod.handler
    return _handlers[name]


class Dev(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(ROOT / "public"), **k)

    def _route(self, verb):
        path = self.path.split("?", 1)[0]
        path = REWRITES.get(path, path)
        if path.startswith("/api/"):
            h = api_handler(path[5:])
            if not h:
                self.send_error(404); return
            if hasattr(h, "_send"):
                self._send = h._send.__get__(self)   # some Vercel handlers use a response helper
            getattr(h, f"do_{verb}", lambda s: s.send_error(405))(self)
            return
        if path != self.path.split("?", 1)[0]:
            self.path = path
        if verb == "GET":
            super().do_GET()
        else:
            self.send_error(405)

    def end_headers(self):
        for k, v in SEC_HEADERS:          # same security headers as vercel.json, so CSP problems show up locally
            self.send_header(k, v)
        super().end_headers()

    def do_GET(self): self._route("GET")
    def do_POST(self): self._route("POST")
    def do_DELETE(self): self._route("DELETE")
    def log_message(self, *a): pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"http://127.0.0.1:{port}  (MCP: http://127.0.0.1:{port}/mcp)")
    ThreadingHTTPServer(("127.0.0.1", port), Dev).serve_forever()
