"""Offline tests for infra/model_proxy.py: fake upstream on 127.0.0.1, temp ledgers, fake key files.

No network, no model calls, and no real credential is read: an audit hook refuses (and records) any open() under
the deskbench secrets directories while these tests run, and tearDownModule fails the run if one was attempted.

Run: python3 -m unittest discover -s tests -v      (or: python3 infra/test_model_proxy.py)
Repeat run for flakiness: DESKBENCH_PROXY_REPEAT=20 python3 -m unittest tests.test_model_proxy
"""
import base64
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "infra"))
import model_proxy as mp  # noqa: E402

# ------------------------------------------------------------------ no credential reads during these tests
FORBIDDEN_DIRS = sorted({os.path.realpath(p) for p in (
    os.path.join(REPO, "..", "secrets"), os.path.join(REPO, "..", ".secrets"),
    "/opt/data/deskbench/secrets", "/opt/data/deskbench/.secrets")})
VIOLATIONS = []


def _audit(event, args):
    if event != "open" or not args or not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    path = os.fsdecode(args[0])
    real = os.path.realpath(path)
    for d in FORBIDDEN_DIRS:
        if real == d or real.startswith(d + os.sep):
            VIOLATIONS.append(real)
            raise PermissionError(f"test audit hook: credential path access refused: {real}")


sys.addaudithook(_audit)


def tearDownModule():
    if VIOLATIONS and VIOLATIONS != [PROBE]:
        raise AssertionError(f"tests tried to open credential paths: {VIOLATIONS}")


PROBE = os.path.join(FORBIDDEN_DIRS[0], "audit-hook-probe-does-not-exist")
FAKE_KEY = "sk-test-not-a-real-key-0123456789"
MODEL = "Qwen/Qwen3.8-27B"
SEEN = []  # (path, headers, body) of upstream requests
INFLIGHT, MAX_INFLIGHT, INFLIGHT_LOCK = 0, 0, threading.Lock()  # concurrent MODE:slow calls at the fake upstream


def png(w, h):
    """A valid tiny PNG header with the given size (only the size matters to the proxy)."""
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    chunk = struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr))
    return b"\x89PNG\r\n\x1a\n" + chunk


def data_url(raw, mime="image/png"):
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


class FakeUpstream(BaseHTTPRequestHandler):
    """Behavior is chosen by the first message's text: MODE:normal (default), no_usage, http500, http400,
    slow, cut_stream, overrun."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append((self.path, dict(self.headers), body))
        mode = "normal"
        try:
            c = body["messages"][0]["content"]
            text = c if isinstance(c, str) else c[0].get("text", "")
            if text.startswith("MODE:"):
                mode = text[5:]
        except (KeyError, IndexError, TypeError, AttributeError):
            pass
        if mode == "slow":
            global INFLIGHT, MAX_INFLIGHT
            with INFLIGHT_LOCK:
                INFLIGHT += 1
                MAX_INFLIGHT = max(MAX_INFLIGHT, INFLIGHT)
            time.sleep(0.3)
            with INFLIGHT_LOCK:
                INFLIGHT -= 1
        if mode in ("http500", "http400"):
            data = json.dumps({"error": {"message": f"fake failure, key {FAKE_KEY}"}}).encode()
            self.send_response(500 if mode == "http500" else 400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        usage = {"prompt_tokens": 40, "completion_tokens": min(100, body.get("max_tokens") or 100)}
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        if mode == "overrun":
            usage = {"prompt_tokens": 1000, "completion_tokens": 100000}
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            events = [{"choices": [{"delta": {"content": "click 1 2\n"}}]}]
            if mode == "cut_stream":
                line = b"data: " + json.dumps(events[0]).encode() + b"\n\n"
                self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
                self.wfile.flush()
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            events.append({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]})
            if (body.get("stream_options") or {}).get("include_usage") and mode != "no_usage":
                events.append({"choices": [], "usage": usage})
            for ev in events:
                line = b"data: " + json.dumps(ev).encode() + b"\n\n"
                self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
            line = b"data: [DONE]\n\n"
            self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(line), line))
        else:
            obj = {"choices": [{"message": {"content": "hi"}}]}
            if mode != "no_usage":
                obj["usage"] = usage
            data = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)


def msg(text="hi", max_tokens=100, stream=False, **extra):
    b = {"model": MODEL, "messages": [{"role": "user", "content": text}], "max_tokens": max_tokens}
    if stream:
        b["stream"] = True
    b.update(extra)
    return b


class ProxyTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="deskbench-proxytest-", dir=os.environ.get("TMPDIR") or None)
        cls.up = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
        cls.up.daemon_threads = True
        threading.Thread(target=cls.up.serve_forever, daemon=True).start()
        cls.key_file = os.path.join(cls.tmp, "fake-key")
        with open(cls.key_file, "w") as f:
            f.write(FAKE_KEY + "\n")
        os.chmod(cls.key_file, 0o600)
        cls.servers = []

    @classmethod
    def tearDownClass(cls):
        for s in cls.servers:
            s.shutdown()
        cls.up.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def path(self, name):
        return os.path.join(self.tmp, f"{self.id().rsplit('.', 1)[-1]}-{name}")

    def start_proxy(self, ledger, cap=45.0, run_cap=None, run_id="r1", extra=(), **kw):
        ready = self.path(f"ready{time.time_ns()}")
        box = []
        t = threading.Thread(target=mp.serve, daemon=True, kwargs=dict(
            port=0, ledger_path=ledger, cap=cap, phase="test", run_id=run_id,
            upstream=f"http://127.0.0.1:{self.up.server_address[1]}/v1", key_file=self.key_file,
            run_cap=run_cap, ready_file=ready, extra_ledgers=extra, httpd_box=box, **kw))
        t.start()
        for _ in range(250):
            if os.path.exists(ready):
                self.servers.extend(box)
                return int(open(ready).read())
            time.sleep(0.02)
        raise RuntimeError("proxy did not start")

    def post(self, port, body, headers=None, path="/v1/chat/completions"):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        c.request("POST", path, json.dumps(body), {"Content-Type": "application/json", "Authorization": "Bearer dummy",
                                                   **(headers or {})})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    @staticmethod
    def rows(ledger):
        return [json.loads(l) for l in open(ledger)] if os.path.exists(ledger) else []

    @staticmethod
    def calls(ledger):
        return [r for r in ProxyTestBase.rows(ledger) if not r.get("refused")]


class Basics(ProxyTestBase):
    def test_audit_hook_blocks_credential_paths(self):
        with self.assertRaises(PermissionError):
            open(PROBE)
        VIOLATIONS.remove(PROBE)

    def test_cost(self):
        self.assertAlmostEqual(mp.cost_usd("Qwen/Qwen3.8-27B", 1_000_000, 1_000_000), 3.45)
        self.assertAlmostEqual(mp.cost_usd("nvidia/Nemotron-3.5-Super-VL", 1_000_000, 1_000_000), 1.20)

    def test_streaming_usage_forced_and_recorded(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        img = {"type": "image_url", "image_url": {"url": data_url(png(1280, 800))}}
        status, data = self.post(port, {"model": MODEL, "stream": True, "max_tokens": 50,
                                        "messages": [{"role": "user", "content": [{"type": "text", "text": "x"}, img]}]})
        self.assertEqual(status, 200)
        self.assertIn(b"click 1 2", data)
        self.assertIn(b'"cost"', data)
        path, headers, body = SEEN[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertTrue(body["stream_options"]["include_usage"])
        self.assertEqual(headers["Authorization"], f"Bearer {FAKE_KEY}")
        self.assertEqual(body["messages"][0]["content"][1], img)
        (row,) = self.rows(ledger)
        self.assertEqual((row["prompt_tokens"], row["completion_tokens"], row["images"]), (40, 50, 1))
        self.assertAlmostEqual(row["cost_usd"], mp.cost_usd(MODEL, 40, 50))
        self.assertEqual((row["phase"], row["run_id"], row["usage_source"]), ("test", "r1", "upstream"))
        self.assertGreater(row["reserved_usd"], row["cost_usd"])
        for f in (ledger, ledger + ".reservations.jsonl"):
            self.assertNotIn(FAKE_KEY, open(f).read())

    def test_upstream_error_text_is_scrubbed(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        status, data = self.post(port, msg("MODE:http400"))
        self.assertEqual(status, 400)
        self.assertNotIn(FAKE_KEY.encode(), data)
        self.assertNotIn(FAKE_KEY, open(ledger).read())

    def test_health_reports_totals_with_prior(self):
        prior = self.path("prior.jsonl")
        with open(prior, "w") as f:
            f.write(json.dumps({"purpose": "smoke", "cost_usd": 0.25}) + "\n")
        port = self.start_proxy(self.path("l.jsonl"), extra=(prior,))
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/health")
        h = json.loads(c.getresponse().read())
        self.assertEqual((h["prior_usd"], h["total_usd"], h["run_id"]), (0.25, 0.25, "r1"))


class LedgerRace(ProxyTestBase):
    """Regression: the ledger row used to be written after the response, so a reader right after the reply
    (DeskDive's step counter, the harness, tests) could miss it (REPRO-CHECK.md: 3 of 7 runs failed)."""

    def _slow_settle(self, port_ledger):
        # Make the ledger write slow. With the old order (reply, then write) every check below fails.
        orig = mp.Ledger.settle

        def slow(self_, rid, row):
            time.sleep(0.05)
            return orig(self_, rid, row)
        mp.Ledger.settle = slow
        self.addCleanup(setattr, mp.Ledger, "settle", orig)

    def test_row_visible_when_response_complete_non_stream(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        self._slow_settle(ledger)
        for i in range(1, 11):
            self.assertEqual(self.post(port, msg())[0], 200)
            self.assertEqual(len(self.calls(ledger)), i)

    def test_row_visible_when_response_complete_stream(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        self._slow_settle(ledger)
        for i in range(1, 11):
            self.assertEqual(self.post(port, msg(stream=True))[0], 200)
            rows = self.calls(ledger)
            self.assertEqual(len(rows), i)
            self.assertEqual(rows[-1]["usage_source"], "upstream")

    def test_many_fast_calls_no_lag(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        for i in range(1, 41):
            self.assertEqual(self.post(port, msg(stream=bool(i % 2)))[0], 200)
            self.assertEqual(len(self.calls(ledger)), i)
        self.assertEqual(mp.Ledger(ledger).summary()["open_reservations"], 0)


class FailClosed(ProxyTestBase):
    def test_unpriced_model_refused(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        n = len(SEEN)
        status, _ = self.post(port, {"model": "openai/gpt-6.1-terra", "max_tokens": 10, "messages": []})
        self.assertEqual(status, 403)
        self.assertEqual(len(SEEN), n)
        self.assertEqual(self.calls(ledger), [])
        self.assertEqual(self.rows(ledger)[-1]["refusal"], "unpriced_model")

    def test_unbounded_requests_refused(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger, max_tokens_limit=1000)
        n = len(SEEN)
        bad = [
            {"model": MODEL, "messages": [{"role": "user", "content": "x"}]},             # no max_tokens
            msg(max_tokens=None),
            msg(max_tokens=1001),                                                         # above the limit
            msg(max_tokens=0), msg(max_tokens="50"), msg(max_tokens=True), msg(max_tokens=50.5),
            msg(n=2),
            {"model": MODEL, "max_tokens": 10, "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "https://example.com/x.png"}}]}]},  # remote image
            {"model": MODEL, "max_tokens": 10, "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": data_url(b"not an image")}}]}]},  # unreadable size
            {"model": MODEL, "max_tokens": 10, "messages": [{"role": "user", "content": [{"type": "image_url"}]}]},
        ]
        for b in bad:
            with self.subTest(body=str(b)[:80]):
                self.assertEqual(self.post(port, b)[0], 400)
        self.assertEqual(len(SEEN), n)
        self.assertEqual(self.calls(ledger), [])
        self.assertEqual(mp.Ledger(ledger).summary()["open_reservations"], 0)

    def test_default_max_tokens_is_explicit_opt_in(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger, default_max_tokens=300)
        status, _ = self.post(port, {"model": MODEL, "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 200)
        self.assertEqual(SEEN[-1][2]["max_tokens"], 300)
        row = self.calls(ledger)[-1]
        self.assertTrue(row["max_tokens_injected"])
        self.assertEqual(row["max_tokens"], 300)

    def test_missing_usage_charges_full_reservation(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        for stream in (False, True):
            self.assertEqual(self.post(port, msg("MODE:no_usage", stream=stream))[0], 200)
            row = self.calls(ledger)[-1]
            self.assertTrue(row["usage_estimated"])
            self.assertEqual(row["usage_source"], "reservation")
            self.assertEqual(row["cost_usd"], row["reserved_usd"])
            self.assertEqual(row["completion_tokens"], 100)

    def test_upstream_5xx_and_cut_stream_charge_reservation_4xx_charges_zero(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        self.assertEqual(self.post(port, msg("MODE:http500"))[0], 500)
        r = self.calls(ledger)[-1]
        self.assertEqual((r["usage_source"], r["cost_usd"]), ("reservation", r["reserved_usd"]))
        self.assertEqual(self.post(port, msg("MODE:http400"))[0], 400)
        r = self.calls(ledger)[-1]
        self.assertEqual((r["usage_source"], r["cost_usd"]), ("none", 0.0))
        try:
            self.post(port, msg("MODE:cut_stream", stream=True))
        except (http.client.HTTPException, OSError):
            pass
        for _ in range(100):
            if len(self.calls(ledger)) == 3:
                break
            time.sleep(0.02)
        r = self.calls(ledger)[-1]
        self.assertEqual((r["usage_source"], r["cost_usd"]), ("reservation", r["reserved_usd"]))
        self.assertEqual(mp.Ledger(ledger).summary()["open_reservations"], 0)

    def test_upstream_unreachable_charges_zero_and_replies_502(self):
        ledger = self.path("l.jsonl")
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        dead = s.getsockname()[1]
        s.close()
        ready = self.path("ready")
        box = []
        threading.Thread(target=mp.serve, daemon=True, kwargs=dict(
            port=0, ledger_path=ledger, cap=45.0, phase="test", run_id="r1", upstream=f"http://127.0.0.1:{dead}/v1",
            key_file=self.key_file, ready_file=ready, httpd_box=box)).start()
        for _ in range(250):
            if os.path.exists(ready):
                break
            time.sleep(0.02)
        self.servers.extend(box)
        status, _ = self.post(int(open(ready).read()), msg())
        self.assertEqual(status, 502)
        r = self.calls(ledger)[-1]
        self.assertEqual((r["status"], r["cost_usd"]), (502, 0.0))

    def test_overrun_stops_all_spending_until_acknowledged(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger)
        self.assertEqual(self.post(port, msg("MODE:overrun", max_tokens=10))[0], 200)
        r = self.calls(ledger)[-1]
        self.assertGreater(r["overrun_usd"], 0)
        self.assertAlmostEqual(r["cost_usd"], mp.cost_usd(MODEL, 1000, 100000))
        port2 = self.start_proxy(ledger, run_id="other-run")  # every proxy on this ledger stops
        for p in (port, port2):
            status, data = self.post(p, msg())
            self.assertEqual((status, json.loads(data)["error"]["type"]), (402, "bound_overrun"))
        with self.assertRaises(SystemExit):
            mp.main(["--ledger", ledger, "--no-extra-ledger", "--ack-overrun", r["reservation_id"]])  # no --note
        mp.main(["--ledger", ledger, "--no-extra-ledger", "--ack-overrun", r["reservation_id"], "--note", "test"])
        self.assertEqual(self.post(port, msg())[0], 200)

    def test_corrupt_ledgers_stop_spending(self):
        cases = {
            "garbage": "{\"cost_usd\": 0.1}\nnot json\n",
            "partial": "{\"cost_usd\": 0.1}\n{\"cost_usd\": 0.",
            "nocost": "{\"run_id\": \"x\"}\n",
            "negative": "{\"cost_usd\": -1}\n",
            "string": "{\"cost_usd\": \"0.1\"}\n",
        }
        for name, content in cases.items():
            with self.subTest(case=name):
                ledger = self.path(f"{name}.jsonl")
                port = self.start_proxy(ledger)  # starts clean, then the file goes bad
                with open(ledger, "w") as f:
                    f.write(content)
                n = len(SEEN)
                status, data = self.post(port, msg())
                self.assertEqual(status, 503)
                self.assertEqual(json.loads(data)["error"]["type"], "ledger_unreadable")
                self.assertEqual(len(SEEN), n)
                with self.assertRaises(SystemExit):
                    mp.serve(0, ledger, 45.0, "test", "r2", "http://127.0.0.1:9/v1", self.key_file)

    def test_corrupt_prior_ledger_stops_spending(self):
        prior = self.path("prior.jsonl")
        with open(prior, "w") as f:
            f.write("{\"cost_usd\": 0.1}\n")
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger, extra=(prior,))
        with open(prior, "a") as f:
            f.write("{\"usage\": {}}\n")
        self.assertEqual(self.post(port, msg())[0], 503)

    def test_missing_prior_ledger_refuses_start(self):
        with self.assertRaises(SystemExit):
            mp.serve(0, self.path("l.jsonl"), 45.0, "test", "r1", "http://127.0.0.1:9/v1", self.key_file,
                     extra_ledgers=(self.path("does-not-exist.jsonl"),))

    def test_cap_limits_at_start(self):
        for cap in (0, -1, 50.01, 100):
            with self.subTest(cap=cap), self.assertRaises(SystemExit):
                mp.serve(0, self.path("l.jsonl"), cap, "test", "r1", "http://127.0.0.1:9/v1", self.key_file)
        for bad_id in ("", "unknown id", "../x", "a" * 129, None):
            with self.subTest(run_id=bad_id), self.assertRaises(SystemExit):
                mp.serve(0, self.path("l.jsonl"), 45.0, "test", bad_id, "http://127.0.0.1:9/v1", self.key_file)


class SpendGuard(ProxyTestBase):
    def test_precharge_refuses_before_cap_is_reached(self):
        """Spent is below the cap, but this call's worst case would cross it: refused, nothing upstream."""
        ledger = self.path("l.jsonl")
        with open(ledger, "w") as f:
            f.write(json.dumps({"run_id": "old", "cost_usd": 44.999}) + "\n")
        port = self.start_proxy(ledger)
        n = len(SEEN)
        status, data = self.post(port, msg(max_tokens=1000))  # worst case > $0.001
        self.assertEqual(status, 402)
        self.assertIn("spend cap", json.loads(data)["error"]["message"])
        self.assertEqual(len(SEEN), n)
        self.assertTrue(self.rows(ledger)[-1]["refused"])
        self.assertEqual(self.post(port, msg(max_tokens=1))[0], 200)  # small enough still fits

    def test_prior_ledger_counts_against_cap(self):
        prior = self.path("prior.jsonl")
        with open(prior, "w") as f:
            f.write(json.dumps({"purpose": "smoke-test", "cost_usd": 44.9995}) + "\n")
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger, extra=(prior,))
        self.assertEqual(self.post(port, msg(max_tokens=500))[0], 402)
        self.assertEqual(self.calls(ledger), [])

    def test_cap_reached_mid_run(self):
        ledger = self.path("l.jsonl")
        b = msg(max_tokens=100)
        reserve = mp.cost_usd(MODEL, mp.request_bound(json.loads(json.dumps(b)))["prompt_tokens"], 100)
        actual = mp.cost_usd(MODEL, 40, 100)
        # room for two settled calls plus one more reservation, not for a third settled call plus a reservation
        cap = 2 * actual + reserve + actual / 2
        port = self.start_proxy(ledger, cap=cap)
        codes = [self.post(port, msg(max_tokens=100))[0] for _ in range(5)]
        self.assertEqual(codes, [200, 200, 200, 402, 402])
        self.assertLessEqual(sum(r["cost_usd"] for r in self.rows(ledger)), cap)

    def test_run_cap(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger, run_cap=0.0001)
        self.assertEqual(self.post(port, msg(max_tokens=100))[0], 402)
        self.assertEqual(self.rows(ledger)[-1]["refusal"], "run_cap")

    def test_concurrent_proxies_cannot_overspend(self):
        """Two proxies on one ledger, 24 parallel slow calls. The cap holds 5.5 worst-case reservations, so at most
        5 calls can ever be in flight upstream at once (calls that settle below their reservation free room for
        later ones), and the total charged never exceeds the cap."""
        global MAX_INFLIGHT
        ledger = self.path("l.jsonl")
        b = msg("MODE:slow", max_tokens=200)
        reserve = mp.cost_usd(MODEL, mp.request_bound(json.loads(json.dumps(b)))["prompt_tokens"], 200)
        cap = reserve * 5.5
        p1 = self.start_proxy(ledger, cap=cap, run_id="ra")
        p2 = self.start_proxy(ledger, cap=cap, run_id="rb")
        with INFLIGHT_LOCK:
            MAX_INFLIGHT = 0
        codes = []
        lock = threading.Lock()

        def go(port):
            s, _ = self.post(port, msg("MODE:slow", max_tokens=200))
            with lock:
                codes.append(s)
        ts = [threading.Thread(target=go, args=(p1 if i % 2 else p2,)) for i in range(24)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        ok = codes.count(200)
        self.assertEqual(ok + codes.count(402), 24)
        self.assertGreaterEqual(ok, 1)
        self.assertGreaterEqual(codes.count(402), 1)
        self.assertLessEqual(MAX_INFLIGHT, 5)
        total = sum(r["cost_usd"] for r in self.rows(ledger))
        self.assertLessEqual(total, cap)
        self.assertEqual(len(self.calls(ledger)), ok)
        s = mp.Ledger(ledger).summary()
        self.assertEqual(s["open_reservations"], 0)

    def test_multiprocess_reservations_respect_cap(self):
        """Eight processes race to reserve $0.01 each against a $0.25 cap: never more than 25 reservations."""
        ledger = self.path("l.jsonl")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import model_proxy as mp\n"
                "L = mp.Ledger(sys.argv[2]); n = 0\n"
                "for _ in range(10):\n"
                "    try:\n        L.reserve('p', 0.01, 0.25); n += 1\n"
                "    except mp.GuardError:\n        pass\n"
                "print(n)\n")
        procs = [subprocess.Popen([sys.executable, "-c", code, os.path.join(REPO, "infra"), ledger],
                                  stdout=subprocess.PIPE, text=True) for _ in range(8)]
        got = sum(int(p.communicate(timeout=60)[0]) for p in procs)
        self.assertEqual(got, 25)
        s = mp.Ledger(ledger).summary()
        self.assertEqual(s["open_reservations"], 25)
        self.assertAlmostEqual(s["total_usd"], 0.25)

    def test_open_reservation_counts_and_settle_is_not_double_counted(self):
        ledger = self.path("l.jsonl")
        L = mp.Ledger(ledger)
        rid = L.reserve("x", 1.0, 45.0)
        self.assertEqual(L.summary()["total_usd"], 1.0)              # crash now: stays reserved (fail closed)
        L._append_unlocked(L.path, {"run_id": "x", "cost_usd": 0.2, "reservation_id": rid})  # settled, no release
        self.assertAlmostEqual(L.summary()["total_usd"], 0.2)
        self.assertEqual(L.summary()["open_reservations"], 0)

    def test_aggregate_of_both_real_ledgers(self):
        """The two existing ledgers (copied, read only) add up to the recorded pre-Phase-B spend $1.5675201 plus
        whatever the Phase B runs (preflight, pilot, full study; ids with the prefixes below) have spent since."""
        main = os.path.join(REPO, "runs", "spend_ledger.jsonl")
        prior = os.path.normpath(os.path.join(REPO, "..", "spend", "ledger.jsonl"))
        if not (os.path.exists(main) and os.path.exists(prior)):
            self.skipTest("existing ledgers not present in this checkout")
        m, p = self.path("main.jsonl"), self.path("prior.jsonl")
        shutil.copyfile(main, m)
        shutil.copyfile(prior, p)
        s = mp.Ledger(m, (p,)).summary()
        phase_b = 0.0
        with open(m, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if str(row.get("run_id", "")).startswith(("preflightB-", "preflightC-", "pilotB-", "full-")):
                    phase_b += float(row.get("cost_usd") or 0)
        self.assertAlmostEqual(s["total_usd"], 1.5675201 + phase_b, places=7)
        self.assertAlmostEqual(s["ledger_usd"] - phase_b, 1.566673, places=6)
        self.assertAlmostEqual(s["prior_usd"], 0.000847, places=6)
        self.assertEqual(mp.DEFAULT_EXTRA_LEDGERS, (prior,))


class RunIds(ProxyTestBase):
    def test_request_cannot_name_another_run(self):
        ledger = self.path("l.jsonl")
        port = self.start_proxy(ledger, run_id="mine")
        self.assertEqual(self.post(port, msg(), {"X-Deskbench-Run-Id": "other"})[0], 403)
        self.assertEqual(self.post(port, msg(), path="/run/other/v1/chat/completions")[0], 403)
        self.assertEqual(self.post(port, msg(), {"X-Deskbench-Run-Id": "mine"})[0], 200)
        self.assertEqual(self.post(port, msg(), path="/run/mine/v1/chat/completions")[0], 200)
        self.assertEqual({r["run_id"] for r in self.rows(ledger)}, {"mine"})

    def test_claim_rejects_duplicates(self):
        ledger = self.path("l.jsonl")
        L = mp.Ledger(ledger)
        L.claim_run_id("pilot3-T01-a-1")
        with self.assertRaises(mp.DuplicateRunError):
            L.claim_run_id("pilot3-T01-a-1")
        L.append({"run_id": "used-before", "cost_usd": 0.0})
        with self.assertRaises(mp.DuplicateRunError):
            L.claim_run_id("used-before")
        with self.assertRaises(mp.LedgerError):
            L.claim_run_id("bad id")

    def test_claim_is_atomic_across_processes(self):
        ledger = self.path("l.jsonl")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import model_proxy as mp\n"
                "try:\n    mp.Ledger(sys.argv[2]).claim_run_id('same-id'); print('won')\n"
                "except mp.DuplicateRunError:\n    print('lost')\n")
        procs = [subprocess.Popen([sys.executable, "-c", code, os.path.join(REPO, "infra"), ledger],
                                  stdout=subprocess.PIPE, text=True) for _ in range(10)]
        outs = [p.communicate(timeout=60)[0].strip() for p in procs]
        self.assertEqual(outs.count("won"), 1, outs)
        self.assertEqual(outs.count("lost"), 9)

    def test_proxy_claim_refuses_used_id(self):
        ledger = self.path("l.jsonl")
        with open(ledger, "w") as f:
            f.write(json.dumps({"run_id": "pilot-T01-deskdive-1", "cost_usd": 0.003}) + "\n")
        with self.assertRaises(SystemExit) as cm:
            mp.serve(0, ledger, 45.0, "test", "pilot-T01-deskdive-1", "http://127.0.0.1:9/v1", self.key_file,
                     claim_run_id=True)
        self.assertIn("duplicate", str(cm.exception))

    def test_real_pilot_ids_are_rejected(self):
        main = os.path.join(REPO, "runs", "spend_ledger.jsonl")
        if not os.path.exists(main):
            self.skipTest("existing ledger not present")
        m = self.path("main.jsonl")
        shutil.copyfile(main, m)
        L = mp.Ledger(m)
        for rid in ("pilot-T15-deskdive-3", "pilot-T01-nanoskydive-1", "setup-coordprobe"):
            with self.subTest(run_id=rid), self.assertRaises(mp.DuplicateRunError):
                L.claim_run_id(rid)


class KeyFile(ProxyTestBase):
    def write(self, name, content, mode=0o600, sub=None):
        d = os.path.join(self.tmp, sub) if sub else self.tmp
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write(content)
        os.chmod(p, mode)
        return p

    def test_formats(self):
        self.assertEqual(mp.read_key_file(self.write("k1", "sk-abc\n")), "sk-abc")
        self.assertEqual(mp.read_key_file(self.write("k2", "NEBIUS_API_KEY=sk-def\n")), "sk-def")
        self.assertEqual(mp.read_key_file(self.write("k3", "# c\nexport NEBIUS_API_KEY=\"sk-ghi\"\n")), "sk-ghi")
        self.assertEqual(mp.read_key_file(self.write("k4", "abc==\n")), "abc==")

    def test_refusals(self):
        for p in (None, "", os.path.join(self.tmp, "missing"),
                  self.write("open", "sk-x\n", mode=0o644), self.write("grp", "sk-x\n", mode=0o640),
                  self.write("legacy", "NEBIUS_API_KEY=sk-x\n", sub=".secrets"),
                  self.write("empty", "", mode=0o600), self.write("twokeys", "a\nb\n"),
                  self.write("other", "OTHER_KEY=x\n"), self.write("spaces", "sk with space\n")):
            with self.subTest(path=p), self.assertRaises(SystemExit) as cm:
                mp.read_key_file(p)
            self.assertNotIn("sk-x", str(cm.exception))

    def test_directory_refused(self):
        d = os.path.join(self.tmp, "keydir")
        os.makedirs(d, exist_ok=True)
        with self.assertRaises(SystemExit):
            mp.read_key_file(d)

    def test_no_environment_or_default_fallback(self):
        old = {k: os.environ.get(k) for k in ("NEBIUS_API_KEY", "DESKBENCH_SECRETS", "DESKBENCH_KEY_FILE")}
        os.environ.update(NEBIUS_API_KEY="sk-env", DESKBENCH_SECRETS=self.key_file, DESKBENCH_KEY_FILE=self.key_file)
        try:
            with self.assertRaises(SystemExit):
                mp.read_key_file(None)
            with self.assertRaises(SystemExit):
                mp.serve(0, self.path("l.jsonl"), 45.0, "test", "r1", "http://127.0.0.1:9/v1", None)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        src = open(mp.__file__).read()
        self.assertFalse(hasattr(mp, "DEFAULT_SECRETS"))
        self.assertNotIn("DESKBENCH_SECRETS", src)
        self.assertNotIn("nebius.env", src)
        self.assertNotIn("os.environ.get(\"NEBIUS", src)

    def test_cli_requires_key_file_and_run_id(self):
        with self.assertRaises(SystemExit):
            mp.main(["--run-id", "x", "--no-extra-ledger", "--ledger", self.path("l.jsonl")])
        with self.assertRaises(SystemExit):
            mp.main(["--key-file", self.key_file, "--no-extra-ledger", "--ledger", self.path("l.jsonl")])

    def test_cli_report_reads_no_key(self):
        prior = self.path("prior.jsonl")
        with open(prior, "w") as f:
            f.write(json.dumps({"cost_usd": 0.5}) + "\n")
        r = subprocess.run([sys.executable, mp.__file__, "--report", "--ledger", self.path("l.jsonl"),
                            "--extra-ledger", prior], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["total_usd"], 0.5)


class Bounds(unittest.TestCase):
    def test_image_dims(self):
        self.assertEqual(mp.image_dims(png(1280, 800)), (1280, 800))
        self.assertEqual(mp.image_dims(b"GIF89a" + struct.pack("<HH", 10, 20) + b"\0" * 4), (10, 20))
        jpeg = (b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"\0" * 14 +
                b"\xff\xc0" + struct.pack(">HBHH", 17, 8, 600, 900) + b"\0" * 10)
        self.assertEqual(mp.image_dims(jpeg), (900, 600))
        self.assertIsNone(mp.image_dims(b"hello world"))

    def test_real_screen_jpeg(self):
        """A real 1280x800 frame from the setup smoke runs (read only), the format NanoSkydive sends."""
        import glob
        frames = sorted(glob.glob(os.path.join(REPO, "runs", "smoke", "**", "*.jpg"), recursive=True))
        if not frames:
            self.skipTest("no smoke frames in this checkout")
        with open(frames[0], "rb") as f:
            self.assertEqual(mp.image_dims(f.read()), (1280, 800))

    def test_image_tokens_floor_and_growth(self):
        self.assertEqual(mp.image_tokens(data_url(png(100, 100))), mp.IMAGE_TOKEN_ESTIMATE)
        self.assertGreaterEqual(mp.image_tokens(data_url(png(1280, 800))), 1600)
        self.assertGreater(mp.image_tokens(data_url(png(3840, 2160))), 10000)

    def test_bound_covers_real_usage(self):
        """A pilot-like NanoSkydive request: the prompt bound is above what Nebius billed (1386 tokens)."""
        b = {"model": MODEL, "max_tokens": 200, "stream": True, "messages": [
            {"role": "system", "content": "You control a desktop. " * 40},
            {"role": "user", "content": [{"type": "text", "text": "Task: update the phone."},
                                         {"type": "image_url", "image_url": {"url": data_url(png(1280, 800))}}]}]}
        bound = mp.request_bound(b)
        self.assertGreater(bound["prompt_tokens"], 1386)
        self.assertEqual((bound["completion_tokens"], bound["images"]), (200, 1))


def load_tests(loader, tests, pattern):
    """DESKBENCH_PROXY_REPEAT=N runs the proxy server tests N times (flakiness check)."""
    n = int(os.environ.get("DESKBENCH_PROXY_REPEAT", "1"))
    suite = unittest.TestSuite()
    for _ in range(max(n, 1)):
        suite.addTests(_module_tests(loader))
    return suite


def _module_tests(loader):
    mod = sys.modules[__name__]
    s = unittest.TestSuite()
    for name in ("Basics", "LedgerRace", "FailClosed", "SpendGuard", "RunIds", "KeyFile", "Bounds"):
        s.addTests(loader.loadTestsFromTestCase(getattr(mod, name)))
    return s


if __name__ == "__main__":
    unittest.main(verbosity=2)
