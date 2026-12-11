#!/usr/bin/env python3
"""Local web server for the path editor.

  .venv/bin/python serve.py          then open http://localhost:8800/

Serves editor/ and the tiles in work/, and saves/loads camera paths in paths/.
Listens on localhost only.
"""
import json
import re
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PATHS = ROOT / "paths"
NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):      # keep the console quiet except for errors
        if args and str(args[1]).startswith(("4", "5")) and "favicon" not in str(args[0]):
            super().log_message(fmt, *args)

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self.send_response(302)
            self.send_header("Location", "/editor/")
            self.end_headers()
            return
        if self.path == "/api/paths":
            items = []
            for p in sorted(PATHS.glob("*.json")):
                try:
                    d = json.loads(p.read_text())
                    items.append({"name": p.stem, "image": d.get("image"), "keyframes": len(d.get("keyframes", []))})
                except (OSError, ValueError):
                    pass
            return self.send_json(items)
        super().do_GET()

    def do_POST(self):
        m = re.fullmatch(r"/api/paths/([^/]+)", self.path)
        if not m or not NAME.match(m.group(1)) or m.group(1).startswith("."):
            return self.send_json({"error": "bad path name"}, 400)
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            assert isinstance(data.get("image"), str) and isinstance(data.get("keyframes"), list)
        except (ValueError, AssertionError):
            return self.send_json({"error": "bad JSON"}, 400)
        PATHS.mkdir(exist_ok=True)
        target = PATHS / f"{m.group(1)}.json"
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(target)
        self.send_json({"ok": True, "file": str(target.relative_to(ROOT))})


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8800
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(ROOT)))
    print(f"Path editor: http://localhost:{port}/   (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
