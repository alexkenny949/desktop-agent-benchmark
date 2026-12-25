#!/usr/bin/env python3
"""deskbench adapter for Freefall's Linux preview (https://github.com/walidboulanouar/freefall, v0.3.0 AppImage).

    agents/freefall/run.sh --instruction TEXT --display :N --outdir DIR --max-steps 30 --max-seconds 600

How it runs without a person:
- The brain (planner, decision model, safety gate) is the AppImage's bundled Python, `freefall serve`, on a free
  loopback port, with an owner token exactly as the AppImage's AppRun does. Planner: openai-compatible:Qwen/Qwen3.8-27B
  through the deskbench proxy. Decider: structured:openai-compatible:Qwen/Qwen3.8-27B (same model) unless
  DESKBENCH_FREEFALL_DECIDER says otherwise (e.g. "local").
- The client is the AppImage's Rust binary `freefall-linux` in Background mode with --private pid:<Chromium pid>
  (the only acting mode the headless client allows; Drive is refused without the app's consent flow). Background
  mode acts only through AT-SPI (press/type/focus on accessibility elements), so the run needs a D-Bus session bus
  and the AT-SPI bus, started by harness/run_agent.py before the browser (agents/freefall/agent.json:
  needs_atspi), and Chromium must run with --force-renderer-accessibility (CHROME_EXTRA_FLAGS).
- --yes accepts the client's consent prompt (it names no hosted service: the proxy is on loopback).
- Confirmations from the safety gate are denied by the headless client ("no answer means no").

Writes DIR/final_message.txt, DIR/agent_log.client.txt, DIR/agent_log.brain.txt, DIR/freefall_runs/*.jsonl,
DIR/messages.json and DIR/exit.json.
"""
import argparse
import glob
import json
import os
import secrets
import socket
import subprocess
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from common import DUMMY_KEY, base_env, run_logged, write_json, write_text  # noqa: E402

FF = "/opt/data/deskbench/agents_bin/freefall/squashfs-root"
MODEL = "Qwen/Qwen3.8-27B"
SHORT_HOME_ROOT = "/opt/data/deskbench/tmp"
BRAIN_MAIN = 'import sys; from freefall.cli import main; sys.argv[0] = "freefall-brain"; sys.exit(main())'


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def chromium_pid(env):
    """PID of the process that owns the biggest visible browser window (its _NET_WM_PID): Chromium or Firefox."""
    best = None
    wids = []
    for cls in ("chrom", "firefox"):
        r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls], env=env, capture_output=True,
                           text=True, timeout=10)
        wids += r.stdout.split()
    for wid in wids:
        geo = subprocess.run(["xdotool", "getwindowgeometry", "--shell", wid], env=env, capture_output=True, text=True,
                             timeout=5).stdout
        vals = dict(line.split("=", 1) for line in geo.split() if "=" in line)
        area = int(vals.get("WIDTH", 0)) * int(vals.get("HEIGHT", 0))
        pid = subprocess.run(["xdotool", "getwindowpid", wid], env=env, capture_output=True, text=True,
                             timeout=5).stdout.strip()
        if pid and (best is None or area > best[0]):
            best = (area, pid)
    return best[1] if best else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instruction", required=True)
    ap.add_argument("--display", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--max-steps", type=int, default=30, help="Freefall planner turns (FREEFALL_MAX_TURNS)")
    ap.add_argument("--max-seconds", type=float, default=600)
    ap.add_argument("--proxy-url", default=os.environ.get("DESKBENCH_PROXY_URL", "http://127.0.0.1:18080/v1"))
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--decider", default=os.environ.get("DESKBENCH_FREEFALL_DECIDER",
                                                        f"structured:openai-compatible:{MODEL}"))
    a = ap.parse_args()

    out = os.path.abspath(a.outdir)
    # A short private HOME: the brain's control socket is $HOME/.freefall/control-<port>.sock and a unix socket
    # path must stay under 108 bytes, which a HOME inside the run dir can exceed. Copied to DIR/agent_home at the end.
    os.makedirs(SHORT_HOME_ROOT, exist_ok=True)
    home = tempfile.mkdtemp(prefix="ff", dir=SHORT_HOME_ROOT)
    os.makedirs(os.path.join(home, ".config", "freefall"), exist_ok=True)
    session_bus = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    a11y_bus = os.environ.get("AT_SPI_BUS_ADDRESS")
    t0 = time.time()
    env = base_env(a.display, home)
    if not session_bus:
        write_text(os.path.join(out, "final_message.txt"), "")
        write_json(os.path.join(out, "exit.json"), {"exit_code": None, "seconds": 0, "ended_by": "error", "agent": "freefall",
                                                     "error": "no DBUS_SESSION_BUS_ADDRESS: run through harness/run_agent.py "
                                                              "(agent.json needs_atspi) so the AT-SPI bus exists"})
        return 2
    env["DBUS_SESSION_BUS_ADDRESS"] = session_bus
    if a11y_bus:
        env["AT_SPI_BUS_ADDRESS"] = a11y_bus
    runs = os.path.join(out, "freefall_runs")
    token = secrets.token_hex(32)
    port = free_port()
    url = f"ws://127.0.0.1:{port}/v1/session"
    env.update(OPENAI_COMPATIBLE_API_KEY=DUMMY_KEY, FREEFALL_OPENAI_COMPATIBLE_BASE_URL=a.proxy_url,
               FREEFALL_OWNER_TOKEN=token, FREEFALL_MAX_TURNS=str(a.max_steps), PYTHONNOUSERSITE="1")
    brain_log = os.path.join(out, "agent_log.brain.txt")
    brain_cmd = [f"{FF}/python/bin/python3", "-I", "-c", BRAIN_MAIN, "serve", "--host", "127.0.0.1", "--port", str(port),
                 "--only-named-hosted", "--provider", f"openai-compatible:{a.model}", "--decider", a.decider,
                 "--runs-dir", runs]
    with open(brain_log, "w") as f:
        f.write("$ " + " ".join(brain_cmd) + "\n")
    brain = subprocess.Popen(brain_cmd, env=env, cwd=home, stdout=open(brain_log, "a"), stderr=subprocess.STDOUT,
                             start_new_session=True)
    client_log = os.path.join(out, "agent_log.client.txt")
    code, seconds, timed_out, error = None, 0.0, False, None
    try:
        for _ in range(300):
            if "brain listening" in open(brain_log).read() or brain.poll() is not None:
                break
            time.sleep(0.1)
        if brain.poll() is not None:
            raise RuntimeError("Freefall brain exited at start, see agent_log.brain.txt")
        pid = chromium_pid(env)
        if not pid:
            raise RuntimeError("no visible browser window to bind with --private")
        cenv = dict(env, FREEFALL_OWNER_BRAIN=url)  # the client proves the same token (HMAC over a nonce), as AppRun
        cmd = [f"{FF}/usr/bin/freefall-linux", "--brain", url, "--mode", "background", "--private", f"pid:{pid}",
               "--yes", "--seconds", str(int(a.max_seconds)), "--max-width", "1280", "--text", a.instruction]
        code, seconds, timed_out = run_logged(cmd, cenv, client_log, timeout=a.max_seconds + 60, cwd=home)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
    finally:
        try:
            os.killpg(brain.pid, 15)
            brain.wait(timeout=10)
        except Exception:
            try:
                os.killpg(brain.pid, 9)
            except ProcessLookupError:
                pass

    shutil.copytree(home, os.path.join(out, "agent_home"), dirs_exist_ok=True,
                    ignore=lambda d, names: [n for n in names if n.endswith((".sock", ".lock"))])
    shutil.rmtree(home, ignore_errors=True)

    # The client prints say lines; the brain's session log has the run's status and the done summary.
    says, client_errors = [], []
    if os.path.exists(client_log):
        for line in open(client_log, encoding="utf-8", errors="replace"):
            if line.startswith("say: "):
                says.append(line[5:].rstrip("\n"))
            elif line.startswith(("error: ", "log: ")):
                client_errors.append(line.rstrip("\n"))
    run_done, events = None, []
    for path in sorted(glob.glob(os.path.join(runs, "*.jsonl"))):
        for line in open(path, encoding="utf-8"):
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") in ("run_done", "turn_done", "task_start"):
                events.append({k: ev.get(k) for k in ("t", "type", "status", "summary", "text", "turns", "commands")
                               if k in ev})
            if ev.get("type") == "run_done":
                run_done = ev
    status = (run_done or {}).get("status")
    summary = (run_done or {}).get("summary") or ""
    if status in ("done", "asked") and summary:
        text = summary
    elif says:
        text = says[-1]
    else:
        text = summary or (client_errors[-1] if client_errors else (error or ""))
    final = f"{status or 'error'}: {text}" if text or status else ""
    write_text(os.path.join(out, "final_message.txt"), final)
    write_json(os.path.join(out, "messages.json"), {"says": says, "run_done": run_done, "client_errors": client_errors,
                                                     "events": events})
    if error or status is None:
        ended_by = "error"
    elif timed_out or status in ("timeout", "max_turns"):
        ended_by = "timeout"
    elif status == "error":
        ended_by = "error"
    else:
        ended_by = "agent"
    write_json(os.path.join(out, "exit.json"), {"exit_code": code, "seconds": round(time.time() - t0, 2),
                                                 "client_seconds": seconds, "ended_by": ended_by, "agent": "freefall",
                                                 "status": status, "decider": a.decider, "error": error})
    return 0


if __name__ == "__main__":
    sys.exit(main())
