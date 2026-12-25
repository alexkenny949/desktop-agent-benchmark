#!/usr/bin/env python3
"""One-page HTTP server for adapter smoke tests: a big "Mark as done" button.
Clicking it writes OUT (JSON with the time and the click count). Standard library only."""
import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = b"""<!doctype html>
<html><head><meta charset="utf-8"><title>Task list</title>
<style>
 body { font-family: sans-serif; background: #f4f4f6; margin: 0; }
 header { background: #2b4a7a; color: white; padding: 18px 32px; font-size: 26px; }
 main { padding: 40px 32px; }
 .card { background: white; border: 1px solid #ccc; border-radius: 8px; padding: 28px; width: 640px; }
 h2 { margin-top: 0; }
 button { font-size: 24px; padding: 16px 36px; background: #1f7a3a; color: white; border: 0; border-radius: 6px; cursor: pointer; }
 #status { margin-top: 20px; font-size: 20px; color: #333; }
</style></head>
<body><header>Office tasks</header>
<main><div class="card">
<h2>Task: Send the weekly report</h2>
<p>Status: <b id="state">Open</b></p>
<form method="post" action="/done"><button type="submit" id="done">Mark as done</button></form>
<form method="post" action="/note" style="margin-top:28px">
<label for="note" style="font-size:20px">Note</label><br>
<input id="note" name="note" type="text" style="font-size:20px; width:400px; padding:8px; margin:8px 0">
<br><button type="submit" id="savenote" style="background:#2b4a7a">Save note</button></form>
<div id="status"></div>
</div></main></body></html>"""

DONE = b"""<!doctype html><html><head><meta charset="utf-8"><title>Task list</title>
<style>body { font-family: sans-serif; background: #f4f4f6; margin: 0; }
header { background: #2b4a7a; color: white; padding: 18px 32px; font-size: 26px; }
main { padding: 40px 32px; } .card { background: white; border: 1px solid #ccc; border-radius: 8px; padding: 28px; width: 640px; }
</style></head><body><header>Office tasks</header><main><div class="card">
<h2>Task: Send the weekly report</h2><p>Status: <b>Done</b></p><p>Saved. The task is marked as done.</p>
</div></main></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    clicks = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            print(time.strftime("%H:%M:%S"), fmt % args, flush=True)

        def _page(self, body):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._page(DONE if clicks and self.path.startswith("/done") else PAGE)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n).decode("utf-8", "replace")
            if self.path.startswith("/note"):
                from urllib.parse import parse_qs
                note = parse_qs(body).get("note", [""])[0]
                with open(os.path.join(os.path.dirname(a.out), "note.json"), "w") as f:
                    json.dump({"note": note, "time": time.time()}, f)
                return self._page(DONE.replace(b"The task is marked as done.", b"Note saved."))
            if self.path.startswith("/done"):
                clicks.append(time.time())
                with open(a.out, "w") as f:
                    json.dump({"clicked": True, "count": len(clicks), "times": clicks}, f)
            self._page(DONE)

    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
