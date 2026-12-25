"""Credential and profile isolation for harness child processes. Standard library only.

The harness itself may run from a shell that holds credentials (for example an agent runtime's OAuth token or
session key). Everything the harness starts (Xvfb, the office app, Chromium, the AT-SPI bus and the agent
adapter) inherits os.environ, and agents/common.py base_env() only removes a fixed list of names. So the harness
replaces its own environment with an allowlisted one before it starts anything (scrub_process_env), and gives
the agent adapter an explicit environment (agent_env). The provider key never enters any environment: only the
model proxy reads it, from the --key-file path given on the proxy's command line.
"""
import json
import os
import re
import tempfile

# Names passed through unchanged. Everything else is dropped.
ENV_ALLOW = ("PATH", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "LC_NUMERIC", "LC_TIME", "TZ",
             "TMPDIR", "USER", "LOGNAME", "SHELL", "TERM", "PLAYWRIGHT_BROWSERS_PATH", "PYTHONDONTWRITEBYTECODE")
# Harness settings that agents and the environment read. Never credentials.
DESKBENCH_ALLOW = ("DESKBENCH_BROWSER", "DESKBENCH_NANO_GRID", "DESKBENCH_AGENT_MAX_COST", "DESKBENCH_ATSPI_SCREENREADER",
                   "DESKBENCH_FREEFALL_DECIDER")
CREDENTIAL_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSW|AUTH|CRED|COOKIE|SESSION)", re.I)
# TLS trust and outbound proxy settings: for the model proxy process only (see proxy_env).
PROXY_NET_ALLOW = ("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "HTTPS_PROXY",
                   "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy")
# Values that look like credentials are dropped even under an allowed name.
CREDENTIAL_VALUE = re.compile(r"(sk-[A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9_-]{10,}\.|gh[pousr]_[A-Za-z0-9]{20,}|"
                              r"-----BEGIN [A-Z ]*PRIVATE KEY-----)")


def credential_like_names(env):
    """Names in env that look like they could carry a credential (names only; values are never returned)."""
    return sorted(k for k, v in env.items() if CREDENTIAL_NAME.search(k) or CREDENTIAL_VALUE.search(v or ""))


def sanitized_env(environ, home=None):
    """Allowlisted copy of environ. home replaces HOME when given (a private dir for this run)."""
    out = {}
    for k, v in environ.items():
        if (k in ENV_ALLOW or k in DESKBENCH_ALLOW) and not CREDENTIAL_NAME.search(k) and not CREDENTIAL_VALUE.search(v):
            out[k] = v
    out.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    if home:
        out["HOME"] = home
    return out


def proxy_env(environ):
    """Environment for the model proxy: the allowlist plus TLS and outbound-proxy settings it may need to reach the
    provider over HTTPS. Captured before scrub_process_env. Never given to the agent or the GUI environment.
    Holds no provider key: the proxy reads the key from --key-file only."""
    env = sanitized_env(environ, home=environ.get("HOME"))
    for k in PROXY_NET_ALLOW:
        if k in environ and not CREDENTIAL_VALUE.search(environ[k]):
            env[k] = environ[k]
    return env


SHORT_HOME_ROOT = "/opt/data/deskbench/tmp"   # short: Chromium puts a unix socket under TMPDIR (108-byte limit)


def scrub_process_env(home_root=None):
    """Replace os.environ with the allowlisted environment and a private HOME (and a TMPDIR inside it, so no child
    writes temp files into the caller's temp dir). Returns (removed names, home)."""
    if home_root is None and os.path.isdir(SHORT_HOME_ROOT):
        home_root = SHORT_HOME_ROOT
    home = tempfile.mkdtemp(prefix="dbh-", dir=home_root)
    clean = sanitized_env(os.environ, home=home)
    clean["TMPDIR"] = os.path.join(home, "tmp")
    os.makedirs(clean["TMPDIR"], exist_ok=True)
    removed = sorted(set(os.environ) - set(clean))
    os.environ.clear()
    os.environ.update(clean)
    return removed, home


def agent_env(base, proxy_url, run_id, phase, ledger=None):
    """Explicit environment for an agent adapter: the scrubbed base plus the run settings it needs.
    ledger is the spend ledger path (DeskDive's step counter reads it); it holds no credential."""
    env = sanitized_env(base, home=base.get("HOME"))
    env.update(DESKBENCH_PROXY_URL=proxy_url, DESKBENCH_RUN_ID=run_id, DESKBENCH_PHASE=phase)
    if ledger:
        env["DESKBENCH_LEDGER"] = ledger
    leaked = credential_like_names(env)
    if leaked:
        raise RuntimeError(f"agent environment would carry credential-like variables: {leaked}")
    return env


# ------------------------------------------------------------------------------ subprocess allowlist (observed)
# Programs the agent adapter's process tree may run. Enforcement is per agent (PATH = HOME/bin with only the
# allowed programs, plus the audit hook in agents/sandbox); this monitor independently records every executable
# that appears in the tree, so a run with anything else is flagged.
ALLOWED_EXE_PREFIXES = ("/usr/bin/python3", "/usr/local/bin/python3")
# Default polling interval of ProcessMonitor (seconds). Study runs use it; offline checks may only poll faster.
# The monitor samples, so a program that lives shorter than the interval can be missed: the launch chain
# (agents/*/run.sh) therefore uses an absolute bash shebang and bash builtins only (no /usr/bin/env, dirname or
# readlink), and tests/test_launch_chain.py keeps it that way.
MONITOR_INTERVAL = 0.25
# Agent variables whose NAMES look credential-like but are not: the two carry the agents/common.py DUMMY_KEY
# (never a real key: the proxy injects the real one), XDG_SESSION_TYPE is "x11".
DUMMY_KEY_VARS = ("LOCAL_API_KEY", "NANOSKYDIVE_API_KEY", "XDG_SESSION_TYPE")
ALLOWED_EXES = ("/usr/bin/bash", "/bin/bash", "/usr/sbin/ldconfig", "/sbin/ldconfig", "/usr/sbin/ldconfig.real",
                "/opt/data/deskbench/sysroot/usr/bin/xdotool")


def exe_allowed(exe):
    allowed = {os.path.realpath(e) for e in ALLOWED_EXES} | set(ALLOWED_EXES)
    return bool(exe) and (exe in allowed or exe.startswith(ALLOWED_EXE_PREFIXES))


def process_tree(root):
    seen, todo = [], [root]
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.append(p)
        try:
            for t in os.listdir(f"/proc/{p}/task"):
                with open(f"/proc/{p}/task/{t}/children") as f:
                    todo += [int(c) for c in f.read().split()]
        except OSError:
            pass
    return seen


class ProcessMonitor:
    """Polls the adapter's process tree and records every executable seen (path only, never arguments)."""

    def __init__(self, root_pid, interval=MONITOR_INTERVAL):
        import threading
        self.root, self.interval = root_pid, interval
        self.exes = {}            # exe -> first seen (seconds since start)
        self.t0 = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        import time
        self.t0 = time.time()
        while not self._stop.is_set():
            for p in process_tree(self.root):
                try:
                    exe = os.readlink(f"/proc/{p}/exe")
                except OSError:
                    continue
                if exe.endswith(" (deleted)"):
                    exe = exe[:-10]
                self.exes.setdefault(exe, round(time.time() - self.t0, 2))
            self._stop.wait(self.interval)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(5)

    def report(self):
        return {"seen": dict(sorted(self.exes.items())),
                "not_allowed": sorted(e for e in self.exes if not exe_allowed(e))}


def _read_jsonl(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        rows.append({"kind": "unparsable"})
    except OSError:
        return None
    return rows


def collect_evidence(outdir, monitor=None, guard_info=None):
    """Isolation evidence for one run, written to isolation_evidence.json. problems = reasons to treat the run as
    an anomaly: a guard breach or guard error, a missing guard log, no active agent sandbox, any sandbox refusal,
    or a program outside the allowlist."""
    problems = []
    events = _read_jsonl((guard_info or {}).get("events") or os.path.join(outdir, "app_guard.jsonl"))
    counts = {}
    if events is None:
        problems.append("app guard log missing")
        events = []
    for e in events:
        counts[e.get("kind")] = counts.get(e.get("kind"), 0) + 1
    if counts.get("breach"):
        problems.append(f"app guard breach x{counts['breach']}")
    if counts.get("error"):
        problems.append(f"app guard error x{counts['error']}")
    if not any(e.get("what") == "guard ready" for e in events):
        problems.append("app guard never became ready")
    sandbox = {}
    logs = sorted(f for f in os.listdir(outdir) if f.startswith("agent_sandbox") and f.endswith(".jsonl"))
    for name in logs:
        rows = _read_jsonl(os.path.join(outdir, name)) or []
        act = sum(1 for r in rows if r.get("kind") == "active")
        refused = [r for r in rows if r.get("kind") not in ("active", "exec_not_found")]
        sandbox[name] = {"active_processes": act, "refusals": len(refused),
                         "refusal_kinds": sorted({r.get("kind") for r in refused}),
                         "exec_not_found": sorted({r.get("detail") for r in rows if r.get("kind") == "exec_not_found"}),
                         "modes": sorted({r.get("mode") for r in rows if r.get("mode")})}
        if refused:
            problems.append(f"agent sandbox refused {len(refused)} operation(s) ({name})")
        names = set()
        for r in rows:
            if r.get("kind") == "active" and "env_names=" in (r.get("detail") or ""):
                names.update(n for n in r["detail"].split("env_names=", 1)[1].split(",") if n)
        sandbox[name]["agent_env_names"] = sorted(names)
        cred = sorted(n for n in names if CREDENTIAL_NAME.search(n) and n not in DUMMY_KEY_VARS)
        if cred:
            problems.append("credential-like variables in the agent environment: " + ", ".join(cred))
        if "log" in sandbox[name]["modes"]:
            problems.append("agent sandbox ran in log-only mode")
    if not logs or not any(v["active_processes"] for v in sandbox.values()):
        problems.append("agent sandbox was not active")
    procs = monitor.report() if monitor is not None else {"seen": {}, "not_allowed": []}
    if procs["not_allowed"]:
        problems.append("programs outside the allowlist: " + ", ".join(procs["not_allowed"]))
    blocked = [{"what": e.get("what"), "url": e.get("url"), "props": e.get("props")} for e in events
               if e.get("kind") == "blocked"]
    return {"problems": problems, "guard_counts": counts, "guard_blocked": blocked[:50], "sandbox": sandbox,
            "processes_seen": procs}
