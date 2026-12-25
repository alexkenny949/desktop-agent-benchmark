#!/usr/bin/env python3
"""Local OpenAI-compatible proxy with a spend ledger and a precharged hard cost cap.

Agents talk to http://127.0.0.1:PORT/v1 with a dummy key. The proxy forwards to Nebius Token Factory
(https://api.tokenfactory.nebius.com/v1), adds the real key read from an explicit key file, records token usage
and cost for every call in a JSONL ledger, and refuses any call whose worst-case cost would take the total
spend over the cap. Standard library only.

    python3 infra/model_proxy.py --port 0 --run-id pilot3-T01-x-1 --key-file /path/to/key --ready-file F
    python3 infra/model_proxy.py --report        # spend totals across all ledgers, no key needed

Spending guard (fails closed):
- Before a call is forwarded, its worst-case cost is reserved: prompt tokens bounded from the request (text
  characters / 2, plus per-image tokens from the image size, at least 1600 per image) and completion tokens
  bounded by max_tokens. The check "spent + open reservations + this reservation <= cap" and the reservation
  itself happen under one exclusive file lock, so concurrent proxies sharing a ledger cannot overspend together.
- "Spent" is the sum over the main ledger plus every prior-spend ledger (--extra-ledger, read only; by default
  ../spend/ledger.jsonl next to the repo). A configured ledger that is missing, a line that is not JSON, a row
  without a valid cost_usd, or an incomplete last line stops all spending until a person fixes the file.
- Refused (HTTP 400/402/403), never forwarded: models without a price, requests without max_tokens (or
  max_completion_tokens) or above --max-tokens-limit, n other than 1, images that are not inline data: URLs or
  whose size cannot be read, run ids other than this proxy's own.
- After the call the reservation is settled with the real cost from upstream usage. If usage is missing or the
  call failed after it may have reached the provider (5xx, timeout, cut stream), the full reservation is charged.
  Upstream 4xx answers are charged 0. If a call ever costs more than its reservation (the bound was wrong), every
  proxy on the ledger refuses further calls until a person records a review with --ack-overrun ID --note TEXT.
- The ledger row is written before the response is completed for the client, so a client that has read the
  whole response can rely on the row being in the ledger.
- Reservations live in LEDGER.reservations.jsonl; one left open by a crash keeps counting against the cap.
- --cap above ABSOLUTE_CAP ($50, the user's limit) is refused at start.

Run ids: the proxy serves exactly one run id (--run-id). A request naming another run id (X-Deskbench-Run-Id
header or /run/<id>/v1 path) is refused. --claim-run-id registers the run id atomically in
LEDGER.run_ids.jsonl and refuses to start if the id was used before (registry, ledger rows or reservations).

Key: only --key-file is read, never an environment variable and never a default path. The file must be a regular
file readable by its owner only (mode 600 or stricter) and must not live in a directory named .secrets (the
legacy location). It holds either the bare key on one line or NEBIUS_API_KEY=<key>. The key is never logged.
"""
import argparse
import base64
import binascii
import contextlib
import fcntl
import http.client
import json
import math
import os
import re
import stat
import struct
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# USD per million tokens (input, output). Nebius /v1/models listing, 2026-12-23.
PRICES = {
    "Qwen/Qwen3.8-27B": (0.45, 3.00),
    "nvidia/Nemotron-3.5-Super-VL": (0.30, 0.90),
}
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_LEDGER = os.path.join(REPO, "runs", "spend_ledger.jsonl")
DEFAULT_EXTRA_LEDGERS = (os.path.normpath(os.path.join(REPO, "..", "spend", "ledger.jsonl")),)
DEFAULT_UPSTREAM = "https://api.tokenfactory.nebius.com/v1"
DEFAULT_CAP = 45.0
ABSOLUTE_CAP = 50.0
DEFAULT_MAX_TOKENS_LIMIT = 4096
IMAGE_TOKEN_ESTIMATE = 1600       # floor per image (Nebius counted a 1280x800 screenshot as about 1000)
IMAGE_PATCH = 28                  # pixels per vision patch side; 2 tokens per patch are assumed (headroom)
CHARS_PER_TOKEN = 2               # conservative: real text is about 3 to 4 characters per token
MESSAGE_OVERHEAD_TOKENS = 16
MAX_BODY_BYTES = 32 * 1024 * 1024
MAX_KEY_FILE_BYTES = 4096
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
LEGACY_SECRET_DIRS = (".secrets",)


class GuardError(Exception):
    """A request the guard refuses. status is the HTTP status sent to the client."""

    def __init__(self, status, kind, message):
        super().__init__(message)
        self.status, self.kind, self.message = status, kind, message


class LedgerError(Exception):
    """A ledger cannot be read or trusted: all spending stops (fail closed)."""


class DuplicateRunError(LedgerError):
    pass


def cost_usd(model, prompt_tokens, completion_tokens):
    pin, pout = PRICES[model]  # KeyError for an unknown model: callers check PRICES first
    return (prompt_tokens or 0) * pin / 1e6 + (completion_tokens or 0) * pout / 1e6


def utc(t=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


# ------------------------------------------------------------------------------------------------ key file
def read_key_file(path):
    """Read the provider key from an explicit file. Error messages never contain file contents."""
    if not path:
        raise SystemExit("model_proxy: --key-file is required (no default, no environment fallback)")
    real = os.path.realpath(path)
    if any(part in LEGACY_SECRET_DIRS for part in real.split(os.sep)):
        raise SystemExit(f"model_proxy: refusing a key file in a legacy '.secrets' directory: {real}")
    try:
        st = os.stat(real)
    except OSError as e:
        raise SystemExit(f"model_proxy: key file not usable: {real} ({type(e).__name__})")
    if not stat.S_ISREG(st.st_mode):
        raise SystemExit(f"model_proxy: key file is not a regular file: {real}")
    if st.st_mode & 0o077:
        raise SystemExit(f"model_proxy: key file {real} is readable by group or others (mode "
                         f"{stat.S_IMODE(st.st_mode):o}); it must be owner-only. The proxy does not change it.")
    if st.st_size == 0 or st.st_size > MAX_KEY_FILE_BYTES:
        raise SystemExit(f"model_proxy: key file {real} is empty or too large to be a key file")
    with open(real, encoding="utf-8") as f:
        lines = [ln.strip() for ln in f.read().splitlines() if ln.strip() and not ln.strip().startswith("#")]
    key = None
    for ln in lines:
        m = re.match(r"^(export\s+)?NEBIUS_API_KEY\s*=\s*(.*)$", ln)
        if m:
            key = m.group(2).strip().strip("\"'")
            break
    if key is None and len(lines) == 1 and not re.search(r"\s", lines[0]) and not re.match(
            r"^(export\b|[A-Z_][A-Z0-9_]*=[^=])", lines[0]):
        key = lines[0]
    if not key or re.search(r"\s", key):
        raise SystemExit(f"model_proxy: no key found in {real} (expected one bare key line or NEBIUS_API_KEY=...)")
    return key


# ------------------------------------------------------------------------------------------------ bounds
def image_dims(data):
    """(width, height) from PNG, GIF, JPEG or WEBP bytes, else None."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
            return struct.unpack("<HH", data[6:10])
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker == 0xFF:
                    i += 1
                    continue
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg = struct.unpack(">H", data[i + 2:i + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                i += 2 + seg
            return None
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            chunk = data[12:16]
            if chunk == b"VP8 " and len(data) >= 30:
                w, h = struct.unpack("<HH", data[26:30])
                return w & 0x3FFF, h & 0x3FFF
            if chunk == b"VP8L" and len(data) >= 25:
                bits = int.from_bytes(data[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if chunk == b"VP8X" and len(data) >= 30:
                return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    except struct.error:
        return None
    return None


def image_tokens(url):
    if not isinstance(url, str) or not url.startswith("data:"):
        raise GuardError(400, "unbounded_request", "only inline data: images can be priced by the deskbench proxy")
    head, _, payload = url.partition(",")
    if ";base64" not in head:
        raise GuardError(400, "unbounded_request", "image data URL is not base64")
    try:
        data = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError):
        raise GuardError(400, "unbounded_request", "image data URL does not decode")
    dims = image_dims(data)
    if not dims or dims[0] <= 0 or dims[1] <= 0:
        raise GuardError(400, "unbounded_request", "image size cannot be read, so its cost cannot be bounded")
    w, h = dims
    return max(IMAGE_TOKEN_ESTIMATE, 2 * math.ceil(w / IMAGE_PATCH) * math.ceil(h / IMAGE_PATCH))


IMAGE_TYPES = ("image_url", "input_image", "image")


def _image_url(part):
    v = part.get("image_url")
    if isinstance(v, dict):
        v = v.get("url")
    if v is None and isinstance(part.get("source"), dict):  # {"type": "image", "source": {"data": ...}}
        src = part["source"]
        if src.get("type") == "base64" and src.get("data"):
            v = "data:%s;base64,%s" % (src.get("media_type") or "image/png", src["data"])
    if v is None and isinstance(part.get("image"), str):
        v = part["image"]
    return v


def _strip_images(obj, found):
    """Copy of obj with image parts replaced by a short placeholder; image URLs collected in found."""
    if isinstance(obj, dict):
        if obj.get("type") in IMAGE_TYPES:
            found.append(_image_url(obj))
            return {"type": "image"}
        return {k: _strip_images(v, found) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip_images(v, found) for v in obj]
    return obj


def request_bound(body, max_tokens_limit=DEFAULT_MAX_TOKENS_LIMIT, default_max_tokens=None):
    """Worst-case token counts for one request, or GuardError. May set body["max_tokens"] when
    default_max_tokens is given and the request has no bound (recorded as max_tokens_injected)."""
    if body.get("n") not in (None, 1):
        raise GuardError(400, "unbounded_request", "n must be 1 (or absent) at the deskbench proxy")
    bounds = [body.get(k) for k in ("max_tokens", "max_completion_tokens") if body.get(k) is not None]
    injected = False
    if not bounds:
        if default_max_tokens is None:
            raise GuardError(400, "unbounded_request", "max_tokens is required by the deskbench proxy (no "
                             "unbounded completions)")
        body["max_tokens"] = int(default_max_tokens)
        bounds, injected = [body["max_tokens"]], True
    for b in bounds:
        if isinstance(b, bool) or not isinstance(b, int) or b < 1 or b > max_tokens_limit:
            raise GuardError(400, "unbounded_request", f"max_tokens must be an integer from 1 to {max_tokens_limit}")
    found = []
    text = json.dumps(_strip_images(body, found), ensure_ascii=False)
    img = sum(image_tokens(u) for u in found)
    n_msgs = len(body["messages"]) if isinstance(body.get("messages"), list) else 1
    prompt = math.ceil(len(text) / CHARS_PER_TOKEN) + img + MESSAGE_OVERHEAD_TOKENS * max(n_msgs, 1)
    return {"prompt_tokens": prompt, "completion_tokens": max(bounds), "images": len(found),
            "max_tokens_injected": injected}


def estimate_prompt_tokens(body):
    """Kept for callers of the old interface: (prompt token bound, number of images). Unbounded images raise."""
    found = []
    text = json.dumps(_strip_images(body, found), ensure_ascii=False)
    return math.ceil(len(text) / CHARS_PER_TOKEN) + sum(image_tokens(u) for u in found), len(found)


def count_images(body):
    found = []
    _strip_images(body, found)
    return len(found)


def valid_usage(u):
    if not isinstance(u, dict):
        return False
    vals = [u.get("prompt_tokens"), u.get("completion_tokens")]
    return all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in vals)


# ------------------------------------------------------------------------------------------------ ledger
class Ledger:
    """Append-only JSONL spend ledger plus a reservation file and a run-id registry next to it.

    Every read-check-write runs under an exclusive flock on LEDGER.lock, so several proxy processes sharing one
    ledger see each other's spend and reservations. Prior-spend ledgers are read only."""

    def __init__(self, path, extra_ledgers=()):
        self.path = os.path.abspath(path)
        self.reservations_path = self.path + ".reservations.jsonl"
        self.registry_path = self.path + ".run_ids.jsonl"
        self.lock_path = self.path + ".lock"
        self.extra = [os.path.abspath(p) for p in extra_ledgers]
        for p in self.extra:
            if p == self.path:
                raise LedgerError(f"prior-spend ledger is the main ledger: {p}")
            if not os.path.isfile(p):
                raise LedgerError(f"prior-spend ledger missing: {p}")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._tlock = threading.Lock()

    @contextlib.contextmanager
    def locked(self):
        """Exclusive lock across threads and processes. Never nest (flock is per open file)."""
        with self._tlock:
            fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)

    @staticmethod
    def _read(path, missing_ok):
        try:
            with open(path, encoding="utf-8") as f:
                data = f.read()
        except FileNotFoundError:
            if missing_ok:
                return []
            raise LedgerError(f"ledger missing: {path}")
        if data and not data.endswith("\n"):
            raise LedgerError(f"{path}: last line is incomplete (interrupted write?); fix it by hand before spending")
        rows = []
        for n, line in enumerate(data.splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                raise LedgerError(f"{path}:{n}: line is not JSON")
            if not isinstance(row, dict):
                raise LedgerError(f"{path}:{n}: line is not a JSON object")
            rows.append(row)
        return rows

    @staticmethod
    def _cost(row, where):
        c = row.get("cost_usd")
        if isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) or c < 0:
            raise LedgerError(f"{where}: row has no valid cost_usd")
        return float(c)

    def _state(self):
        main = self._read(self.path, missing_ok=True)
        committed, run_totals, settled_ids = 0.0, {}, set()
        for i, row in enumerate(main, 1):
            c = self._cost(row, f"{self.path}:{i}")
            committed += c
            run_totals[row.get("run_id")] = run_totals.get(row.get("run_id"), 0.0) + c
            if row.get("reservation_id"):
                settled_ids.add(row["reservation_id"])
        prior, prior_by_file = 0.0, {}
        for p in self.extra:
            s = sum(self._cost(row, f"{p}:{i}") for i, row in enumerate(self._read(p, missing_ok=False), 1))
            prior_by_file[p] = s
            prior += s
        open_res, acked = {}, set()
        for i, row in enumerate(self._read(self.reservations_path, missing_ok=True), 1):
            kind, rid = row.get("kind"), row.get("reservation_id")
            if kind == "reserve" and rid:
                self._cost({"cost_usd": row.get("reserved_usd")}, f"{self.reservations_path}:{i}")
                open_res[rid] = row
            elif kind == "release" and rid:
                open_res.pop(rid, None)
            elif kind == "overrun_ack" and rid:
                acked.add(rid)
            else:
                raise LedgerError(f"{self.reservations_path}:{i}: unknown reservation row")
        for rid in settled_ids:  # settled but the release row was lost in a crash
            open_res.pop(rid, None)
        overruns = [row.get("reservation_id") for row in main
                    if isinstance(row.get("overrun_usd"), (int, float)) and row["overrun_usd"] > 0
                    and row.get("reservation_id") not in acked]
        outstanding, run_out = 0.0, {}
        for row in open_res.values():
            outstanding += float(row["reserved_usd"])
            run_out[row.get("run_id")] = run_out.get(row.get("run_id"), 0.0) + float(row["reserved_usd"])
        return {"main": main, "committed": committed, "prior": prior, "prior_by_file": prior_by_file,
                "open": open_res, "outstanding": outstanding, "run_totals": run_totals, "run_outstanding": run_out,
                "overruns": overruns}

    @staticmethod
    def _summary(st, run_id=None):
        return {"ledger_usd": round(st["committed"], 8), "prior_usd": round(st["prior"], 8),
                "prior_by_file": {k: round(v, 8) for k, v in st["prior_by_file"].items()},
                "outstanding_usd": round(st["outstanding"], 8), "open_reservations": len(st["open"]),
                "total_usd": round(st["committed"] + st["prior"] + st["outstanding"], 8),
                "run_usd": round(st["run_totals"].get(run_id, 0.0) + st["run_outstanding"].get(run_id, 0.0), 8),
                "unacknowledged_overruns": st["overruns"]}

    def summary(self, run_id=None):
        with self.locked():
            return self._summary(self._state(), run_id)

    def totals(self, run_id=None):
        """(total spend incl. prior ledgers and open reservations, the same for run_id)."""
        s = self.summary(run_id)
        return s["total_usd"], s["run_usd"]

    def _append_unlocked(self, path, row):
        data = (json.dumps(row, sort_keys=True) + "\n").encode()
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            while data:
                data = data[os.write(fd, data):]
            os.fsync(fd)
        finally:
            os.close(fd)

    def append(self, row):
        with self.locked():
            self._append_unlocked(self.path, row)

    def reserve(self, run_id, amount, cap, run_cap=None, meta=None):
        """Atomically check the cap and reserve amount. Returns the reservation id or raises GuardError."""
        with self.locked():
            s = self._summary(self._state(), run_id)
            if s["unacknowledged_overruns"]:
                raise GuardError(402, "bound_overrun", "a call cost more than its reserved worst case, so the cost "
                                 "bound is not trustworthy; spending stopped until a person reviews it "
                                 f"(model_proxy.py --ack-overrun ID): {s['unacknowledged_overruns'][:3]}")
            if s["total_usd"] + amount > cap + 1e-12:
                raise GuardError(402, "spend_cap", f"deskbench spend cap: spent+reserved ${s['total_usd']:.6f} "
                                 f"(prior ledgers ${s['prior_usd']:.6f}) + this call up to ${amount:.6f} > cap "
                                 f"${cap:.2f}. No more model calls.")
            if run_cap is not None and s["run_usd"] + amount > run_cap + 1e-12:
                raise GuardError(402, "run_cap", f"deskbench per-run cap for {run_id}: ${s['run_usd']:.6f} + up to "
                                 f"${amount:.6f} > ${run_cap:.2f}.")
            rid = uuid.uuid4().hex
            self._append_unlocked(self.reservations_path, dict(meta or {}, kind="reserve", reservation_id=rid,
                                                               run_id=run_id, reserved_usd=round(amount, 8),
                                                               time=utc()))
            return rid

    def settle(self, reservation_id, row):
        """Write the call's ledger row, then release its reservation."""
        with self.locked():
            self._append_unlocked(self.path, dict(row, reservation_id=reservation_id))
            self._append_unlocked(self.reservations_path, {"kind": "release", "reservation_id": reservation_id,
                                                           "time": utc()})

    def ack_overrun(self, reservation_id, note):
        """Record that a person reviewed one overrun (spending resumes if no other overrun is open)."""
        with self.locked():
            st = self._state()
            if reservation_id not in st["overruns"]:
                raise LedgerError(f"no unacknowledged overrun with reservation id {reservation_id}")
            self._append_unlocked(self.reservations_path, {"kind": "overrun_ack", "reservation_id": reservation_id,
                                                           "note": note, "time": utc()})

    def claim_run_id(self, run_id, meta=None):
        """Register run_id atomically; DuplicateRunError if it was ever used in this ledger family."""
        if not isinstance(run_id, str) or not RUN_ID_RE.match(run_id):
            raise LedgerError(f"invalid run id {run_id!r} (letters, digits, . _ -, at most 128)")
        with self.locked():
            for row in self._read(self.registry_path, missing_ok=True):
                if row.get("run_id") == run_id:
                    raise DuplicateRunError(f"run id {run_id} was already claimed at {row.get('time')}")
            st = self._state()
            n = sum(1 for row in st["main"] if row.get("run_id") == run_id)
            if n:
                raise DuplicateRunError(f"ledger already has {n} rows for run id {run_id}")
            if any(r.get("run_id") == run_id for r in st["open"].values()):
                raise DuplicateRunError(f"run id {run_id} has an open reservation")
            for p in self.extra:
                if any(row.get("run_id") == run_id for row in self._read(p, missing_ok=False)):
                    raise DuplicateRunError(f"prior ledger {p} has rows for run id {run_id}")
            self._append_unlocked(self.registry_path, dict(meta or {}, run_id=run_id, time=utc(), pid=os.getpid()))


def cap_check(ledger, cap, run_id=None, run_cap=None, amount=0.0):
    """None when a call costing up to `amount` may go ahead, else the refusal message. Makes no reservation
    (Proxy uses Ledger.reserve, which checks and reserves atomically). With amount 0 a total at the cap refuses."""
    try:
        total, run_total = ledger.totals(run_id)
    except LedgerError as e:
        return f"deskbench ledger unreadable, spending stopped: {e}"

    def over(spent, limit):
        return spent >= limit if amount == 0 else spent + amount > limit

    if over(total, cap):
        return f"deskbench spend cap reached: total ${total:.4f} (+${amount:.4f}) vs cap ${cap:.2f}. No more model calls."
    if run_cap is not None and over(run_total, run_cap):
        return f"deskbench per-run cap reached for run {run_id}: ${run_total:.4f} vs ${run_cap:.2f}."
    return None


# ------------------------------------------------------------------------------------------------ server
class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "deskbench-proxy/2"
    cfg = None  # set in serve()

    def log_message(self, fmt, *args):  # one short line per request on stderr, no bodies, no headers
        sys.stderr.write("%s proxy %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _route(self):
        """(run id named in the path or None, upstream path suffix after /v1)."""
        path = self.path
        run_id = None
        if path.startswith("/run/"):
            _, _, rest = path.partition("/run/")
            run_id, _, path = rest.partition("/")
            path = "/" + path
        if path.startswith("/v1/"):
            path = path[3:]
        elif path == "/v1":
            path = "/"
        return run_id, path

    def _named_run_ids(self, path_run_id):
        """Run ids named by the request; each must equal this proxy's run id."""
        return [x for x in (self.headers.get("X-Deskbench-Run-Id"), path_run_id) if x]

    def _upstream(self):
        u = self.cfg["upstream"]
        kind = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        return kind(u.netloc, timeout=self.cfg["timeout"])

    def _headers_out(self):
        return {"Authorization": "Bearer " + self.cfg["key"], "Content-Type": "application/json",
                "Accept": self.headers.get("Accept") or "*/*"}

    def _scrub(self, text):
        return text.replace(self.cfg["key"], "<key>") if self.cfg["key"] else text

    def _refuse(self, err, model=None, log=True):
        if log:
            try:
                self.cfg["ledger"].append({"time": utc(), "run_id": self.cfg["run_id"], "phase": self.cfg["phase"],
                                           "model": model if isinstance(model, str) else None, "refused": True,
                                           "status": err.status, "refusal": err.kind, "prompt_tokens": 0,
                                           "completion_tokens": 0, "cost_usd": 0.0})
            except (OSError, LedgerError):
                pass
        return self._send_json(err.status, {"error": {"message": err.message, "type": err.kind, "code": err.status}})

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        _, path = self._route()
        if path in ("/health", "/healthz"):
            try:
                s = self.cfg["ledger"].summary(self.cfg["run_id"])
            except LedgerError as e:
                return self._send_json(503, {"ok": False, "error": str(e)})
            return self._send_json(200, {"ok": not self.cfg.get("tripped"), "cap_usd": self.cfg["cap"],
                                         "run_id": self.cfg["run_id"], **s})
        if path.rstrip("/") == "/models":
            data = [{"id": m, "object": "model", "owned_by": "deskbench-proxy"} for m in PRICES]
            return self._send_json(200, {"object": "list", "data": data})
        return self._send_json(404, {"error": {"message": f"not handled by deskbench proxy: GET {path}"}})

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        t0 = time.time()
        path_run_id, path = self._route()
        cfg = self.cfg
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES:
            self.close_connection = True
            return self._send_json(413, {"error": {"message": "request body missing a valid size or too large"}})
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._send_json(400, {"error": {"message": "request body is not a JSON object"}})
        if path not in ("/chat/completions", "/completions"):
            return self._send_json(404, {"error": {"message": f"deskbench proxy forwards only /v1/chat/completions, not {path}"}})
        model = body.get("model")
        if any(x != cfg["run_id"] for x in self._named_run_ids(path_run_id)):
            return self._refuse(GuardError(403, "run_id_mismatch", f"this proxy serves run {cfg['run_id']} only"), model)
        if cfg.get("tripped"):
            return self._refuse(GuardError(503, "proxy_tripped", "ledger write failed earlier; spending stopped"), model)
        if not isinstance(model, str) or model not in PRICES:
            return self._refuse(GuardError(403, "unpriced_model", f"model {model!r} has no price in the deskbench "
                                           f"proxy; allowed: {sorted(PRICES)}"), model)
        try:
            bound = request_bound(body, cfg["max_tokens_limit"], cfg["default_max_tokens"])
            reserved = cost_usd(model, bound["prompt_tokens"], bound["completion_tokens"])
            rid = cfg["ledger"].reserve(cfg["run_id"], reserved, cfg["cap"], cfg["run_cap"],
                                        {"model": model, "phase": cfg["phase"]})
        except GuardError as e:
            return self._refuse(e, model)
        except LedgerError as e:
            return self._refuse(GuardError(503, "ledger_unreadable", f"deskbench ledger unreadable, spending "
                                           f"stopped: {e}"), model, log=False)
        stream = bool(body.get("stream"))
        if stream:
            opts = body.get("stream_options") if isinstance(body.get("stream_options"), dict) else {}
            opts["include_usage"] = True
            body["stream_options"] = opts
        row = {"time": utc(t0), "run_id": cfg["run_id"], "phase": cfg["phase"], "model": model, "stream": stream,
               "images": bound["images"], "max_tokens": body.get("max_tokens", body.get("max_completion_tokens")),
               "agent": self.headers.get("X-Deskbench-Agent") or cfg["agent"], "reserved_usd": round(reserved, 8)}
        if bound["max_tokens_injected"]:
            row["max_tokens_injected"] = True
        st = {"usage": None, "status": None, "client_gone": False, "err": None, "refused_conn": False,
              "replied": False, "settled": False}

        def settle():
            if st["settled"]:
                return
            st["settled"] = True
            self._charge(row, bound, reserved, model, st, t0)
            try:
                cfg["ledger"].settle(rid, row)
            except (OSError, LedgerError) as e:
                cfg["tripped"] = True  # cannot record spend: refuse everything after this call
                sys.stderr.write(f"proxy: LEDGER WRITE FAILED, spending stopped: {type(e).__name__}\n")

        try:
            conn = self._upstream()
            try:
                conn.request("POST", cfg["upstream"].path.rstrip("/") + path, json.dumps(body), self._headers_out())
            except ConnectionRefusedError:
                st["refused_conn"] = True
                raise
            resp = conn.getresponse()
            st["status"] = resp.status
            if resp.status != 200 or not stream:
                data = resp.read()
                if resp.status == 200:
                    try:
                        obj = json.loads(data)
                        u = obj.get("usage") if isinstance(obj, dict) else None
                        if valid_usage(u):
                            st["usage"] = dict(u)
                            u["cost"] = round(cost_usd(model, u["prompt_tokens"], u["completion_tokens"]), 8)
                            data = json.dumps(obj).encode()
                    except ValueError:
                        pass
                else:
                    data = self._scrub(data.decode("utf-8", "replace")).encode()
                    st["err"] = data[:300].decode("utf-8", "replace")
                settle()  # ledger row first, then the reply (no race for readers of the ledger)
                st["replied"] = True
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.getheader("Content-Type") or "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                st["replied"] = True
                self.send_response(200)
                self.send_header("Content-Type", resp.getheader("Content-Type") or "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for line in resp:  # SSE lines, passed through as they arrive
                    if line.startswith(b"data:") and b'"usage"' in line:
                        try:
                            ev = json.loads(line[5:])
                            u = ev.get("usage") if isinstance(ev, dict) else None
                            if valid_usage(u):
                                st["usage"] = dict(u)
                                u["cost"] = round(cost_usd(model, u["prompt_tokens"], u["completion_tokens"]), 8)
                                line = b"data: " + json.dumps(ev).encode() + b"\n"
                        except ValueError:
                            pass
                    if not st["client_gone"]:
                        try:
                            self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
                            self.wfile.flush()
                        except OSError:
                            st["client_gone"] = True  # keep draining upstream so usage is still recorded
                settle()  # before the terminating chunk: the row exists once the client sees the end
                if not st["client_gone"]:
                    try:
                        self.wfile.write(b"0\r\n\r\n")
                        self.wfile.flush()
                    except OSError:
                        st["client_gone"] = True
            conn.close()
        except (OSError, http.client.HTTPException) as e:
            st["err"] = self._scrub(repr(e))[:300]
        settle()
        if not st["replied"]:
            try:
                self._send_json(502, {"error": {"message": f"deskbench proxy: upstream failed: {st['err']}"}})
            except OSError:
                pass

    @staticmethod
    def _charge(row, bound, reserved, model, st, t0):
        status, usage = st["status"], st["usage"]
        row.update(status=status if status is not None else 502, seconds=round(time.time() - t0, 3),
                   client_disconnected=st["client_gone"])
        if st["err"]:
            row["error"] = st["err"]
        if status == 200 and usage is not None:
            row.update(prompt_tokens=usage["prompt_tokens"], completion_tokens=usage["completion_tokens"],
                       usage_estimated=False, usage_source="upstream")
            details = usage.get("completion_tokens_details") or {}
            if isinstance(details, dict) and details.get("reasoning_tokens") is not None:
                row["reasoning_tokens"] = details.get("reasoning_tokens")
            row["cost_usd"] = round(cost_usd(model, row["prompt_tokens"], row["completion_tokens"]), 8)
            if row["cost_usd"] > reserved + 1e-9:
                row["overrun_usd"] = round(row["cost_usd"] - reserved, 8)
        elif (status is not None and 400 <= status < 500) or (status is None and st["refused_conn"]):
            row.update(prompt_tokens=0, completion_tokens=0, usage_estimated=False, usage_source="none", cost_usd=0.0)
        else:
            # 200 without usage, 5xx, timeout or a cut stream: charge the full worst case (fail closed).
            row.update(prompt_tokens=bound["prompt_tokens"], completion_tokens=bound["completion_tokens"],
                       usage_estimated=True, usage_source="reservation", cost_usd=round(reserved, 8))


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        """A client that drops an idle keep-alive connection is normal; log one line, not a traceback."""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, TimeoutError)):
            sys.stderr.write(f"{time.strftime('%H:%M:%S')} proxy client {client_address[1]} closed: {type(exc).__name__}\n")
        else:
            super().handle_error(request, client_address)


def serve(port, ledger_path, cap, phase, run_id, upstream, key_file, run_cap=None, agent=None, timeout=300,
          ready_file=None, extra_ledgers=(), max_tokens_limit=DEFAULT_MAX_TOKENS_LIMIT, default_max_tokens=None,
          claim_run_id=False, httpd_box=None):
    if not (0 < cap <= ABSOLUTE_CAP):
        raise SystemExit(f"model_proxy: --cap must be > 0 and <= ${ABSOLUTE_CAP:.2f} (got {cap})")
    if run_cap is not None and not (0 < run_cap <= cap):
        raise SystemExit("model_proxy: --run-cap must be > 0 and <= --cap")
    if not isinstance(run_id, str) or not RUN_ID_RE.match(run_id):
        raise SystemExit(f"model_proxy: invalid --run-id {run_id!r}")
    if not (1 <= max_tokens_limit <= 32768):
        raise SystemExit("model_proxy: --max-tokens-limit must be from 1 to 32768")
    if default_max_tokens is not None and not (1 <= default_max_tokens <= max_tokens_limit):
        raise SystemExit("model_proxy: --default-max-tokens must be from 1 to --max-tokens-limit")
    try:
        ledger = Ledger(ledger_path, extra_ledgers)
        s = ledger.summary(run_id)
        if claim_run_id:
            ledger.claim_run_id(run_id, {"phase": phase, "agent": agent, "by": "model_proxy"})
    except DuplicateRunError as e:
        raise SystemExit(f"model_proxy: duplicate run id refused: {e}")
    except LedgerError as e:
        raise SystemExit(f"model_proxy: ledger problem, not starting: {e}")
    key = read_key_file(key_file)  # last: no key is read unless everything else is in order
    cfg = {"key": key, "ledger": ledger, "cap": cap, "phase": phase, "run_id": run_id,
           "upstream": urllib.parse.urlsplit(upstream.rstrip("/")), "run_cap": run_cap, "agent": agent,
           "timeout": timeout, "max_tokens_limit": max_tokens_limit, "default_max_tokens": default_max_tokens,
           "tripped": False}
    handler = type("BoundProxy", (Proxy,), {"cfg": cfg})  # one config per server, even in one process
    httpd = QuietServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    if httpd_box is not None:
        httpd_box.append(httpd)
    actual = httpd.server_address[1]
    print(f"deskbench proxy on http://127.0.0.1:{actual}/v1 phase={phase} run_id={run_id} cap=${cap} "
          f"spent=${s['total_usd']:.6f} (prior ${s['prior_usd']:.6f}) ledger={ledger.path}", file=sys.stderr, flush=True)
    if ready_file:
        tmp = ready_file + ".tmp"
        with open(tmp, "w") as f:
            f.write(str(actual))
        os.replace(tmp, ready_file)  # atomic: readers never see an empty file
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=0, help="0 picks a free port (written to --ready-file)")
    ap.add_argument("--ledger", default=os.environ.get("DESKBENCH_LEDGER", DEFAULT_LEDGER))
    ap.add_argument("--extra-ledger", action="append", default=None,
                    help="read-only prior-spend ledger (repeatable); default: ../spend/ledger.jsonl next to the repo")
    ap.add_argument("--no-extra-ledger", action="store_true", help="explicitly count no prior-spend ledger")
    ap.add_argument("--cap", type=float, default=DEFAULT_CAP)
    ap.add_argument("--run-cap", type=float, default=None)
    ap.add_argument("--phase", default="unknown")
    ap.add_argument("--run-id")
    ap.add_argument("--claim-run-id", action="store_true", help="register the run id atomically; refuse duplicates")
    ap.add_argument("--agent")
    ap.add_argument("--upstream", default=DEFAULT_UPSTREAM)
    ap.add_argument("--key-file", help="explicit provider key file (required to serve)")
    ap.add_argument("--max-tokens-limit", type=int, default=DEFAULT_MAX_TOKENS_LIMIT)
    ap.add_argument("--default-max-tokens", type=int, default=None,
                    help="inject this max_tokens into requests that have none (off by default: such requests are refused)")
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--ready-file", help="write the bound port here once listening")
    ap.add_argument("--report", action="store_true", help="print spend totals as JSON and exit (reads no key)")
    ap.add_argument("--ack-overrun", metavar="RESERVATION_ID", help="record a reviewed overrun and exit")
    ap.add_argument("--note", default="", help="reason for --ack-overrun")
    a = ap.parse_args(argv)
    if a.no_extra_ledger and a.extra_ledger:
        ap.error("--no-extra-ledger and --extra-ledger exclude each other")
    extra = () if a.no_extra_ledger else tuple(a.extra_ledger or DEFAULT_EXTRA_LEDGERS)
    if a.ack_overrun:
        if not a.note:
            ap.error("--ack-overrun needs --note")
        try:
            Ledger(a.ledger, extra).ack_overrun(a.ack_overrun, a.note)
        except LedgerError as e:
            raise SystemExit(f"model_proxy: {e}")
        return
    if a.report:
        try:
            print(json.dumps(Ledger(a.ledger, extra).summary(a.run_id), indent=1))
        except LedgerError as e:
            raise SystemExit(f"model_proxy: {e}")
        return
    if not a.run_id:
        ap.error("--run-id is required to serve")
    serve(a.port, a.ledger, a.cap, a.phase, a.run_id, a.upstream, a.key_file, a.run_cap, a.agent, a.timeout,
          a.ready_file, extra, a.max_tokens_limit, a.default_max_tokens, a.claim_run_id)


if __name__ == "__main__":
    main()
