#!/usr/bin/env python3
"""SYNTHETIC TEST FIXTURE - NOT STUDY EVIDENCE. A scripted stand-in for the provider (no model is called).

The real chain runs unchanged in front of it: agent -> agent adapter -> harness/run_agent.py -> infra/model_proxy.py
(ledger, caps, key injection) -> this server. Replies are scripted per role, chosen by a substring of the request's
system prompt (or first message), one reply per call, the last reply repeating when the list runs out:

    {"rules": [{"match": "You direct a fast assistant", "replies": ["done \\"finished\\""]},
               {"match": "", "replies": ["press ctrl+o", "ok"]}],
     "reviewer": "ALLOW fixture reviewer"}

Streaming calls get SSE chunks plus a usage chunk; non-streaming calls get one JSON reply. Every request is logged
(--log JSONL: role rule, stream, image count, max_tokens, whether an Authorization header came) and every inline
image the agent sent is saved under --images (so a test can check what a model would have seen).

    python3 tests/fixtures/scripted_upstream.py --script S.json --log L.jsonl --images DIR --ready-file F
"""
import argparse
import base64
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()


def first_text(body):
    for m in body.get("messages") or []:
        c = m.get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return " ".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text")
    return ""


def images(body):
    out = []
    for m in body.get("messages") or []:
        c = m.get("content")
        if isinstance(c, list):
            for p in c:
                if isinstance(p, dict) and p.get("type") == "image_url":
                    out.append((p.get("image_url") or {}).get("url", ""))
    return out


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._json(200, {"object": "list", "data": [{"id": "Qwen/Qwen3.8-27B", "object": "model"}]})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) or b"{}"
        body = json.loads(raw)
        stream = bool(body.get("stream"))
        text = first_text(body)
        srv = self.server
        rule_i = next((i for i, r in enumerate(srv.rules) if r["match"] in text), None)
        imgs = images(body)
        with LOCK:
            srv.calls += 1
            call = srv.calls
            if rule_i is not None and stream:
                k = srv.counters.get(rule_i, 0)
                srv.counters[rule_i] = k + 1
                replies = srv.rules[rule_i]["replies"]
                reply = replies[min(k, len(replies) - 1)]
            else:
                reply = srv.reviewer
            saved = []
            for j, url in enumerate(imgs):
                if url.startswith("data:") and "," in url and srv.images:
                    head, b64 = url.split(",", 1)
                    ext = "png" if "png" in head else "jpg"
                    path = os.path.join(srv.images, f"call{call:04d}-img{j}.{ext}")
                    with open(path, "wb") as f:
                        f.write(base64.b64decode(b64))
                    saved.append(os.path.basename(path))
            with open(srv.log, "a") as f:
                f.write(json.dumps({"call": call, "t": round(time.time(), 3), "rule": rule_i, "stream": stream,
                                    "images": len(imgs), "saved": saved, "max_tokens": body.get("max_tokens"),
                                    "auth_header": bool(self.headers.get("Authorization")),
                                    "reply": reply[:200], "body_sha_len": len(raw)}) + "\n")
            if srv.bodies:
                with open(os.path.join(srv.bodies, f"call{call:04d}.json"), "wb") as f:
                    f.write(raw)
        usage = {"prompt_tokens": 1000 * max(1, len(imgs)) + len(text) // 4, "completion_tokens": 30}
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        if not stream:
            self._json(200, {"id": "fx", "object": "chat.completion", "model": body.get("model"),
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": reply},
                                          "finish_reason": "stop"}], "usage": usage})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def send(obj):
            data = ("data: " + (obj if isinstance(obj, str) else json.dumps(obj)) + "\n\n").encode()
            self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
            self.wfile.flush()
        try:
            for i in range(0, len(reply), 12):
                send({"id": "fx", "object": "chat.completion.chunk", "model": body.get("model"),
                      "choices": [{"index": 0, "delta": {"content": reply[i:i + 12]}, "finish_reason": None}]})
                time.sleep(0.005)
            send({"id": "fx", "object": "chat.completion.chunk", "model": body.get("model"),
                  "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
            send({"id": "fx", "object": "chat.completion.chunk", "model": body.get("model"), "choices": [],
                  "usage": usage})
            send("[DONE]")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--script", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--images")
    ap.add_argument("--bodies")
    ap.add_argument("--ready-file")
    a = ap.parse_args()
    script = json.load(open(a.script))
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    srv.rules, srv.reviewer = script["rules"], script.get("reviewer", "ALLOW fixture reviewer")
    srv.counters, srv.calls, srv.log, srv.images, srv.bodies = {}, 0, a.log, a.images, a.bodies
    for d in (a.images, a.bodies):
        if d:
            os.makedirs(d, exist_ok=True)
    if a.ready_file:
        tmp = a.ready_file + ".tmp"
        with open(tmp, "w") as f:
            f.write(str(srv.server_address[1]))
        os.replace(tmp, a.ready_file)
    srv.serve_forever()


if __name__ == "__main__":
    main()
