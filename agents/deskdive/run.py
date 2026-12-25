#!/usr/bin/env python3
"""deskbench adapter for DeskDive (https://github.com/lymvista/DeskDive, v0.4.2 Linux x86_64 release binary).

    agents/deskdive/run.sh --instruction TEXT --display :N --outdir DIR --max-steps 30 --max-seconds 600

Runs `deskdive run --prompt TEXT --text-only --headless --session x11` with stdin closed: DeskDive does the task,
prints its final reply on stdout and exits at end of input. Model routing (deskdive.toml written per run):
brain = Qwen/Qwen3.8-27B through the deskbench proxy (openai-compat), decide = "local", motor = "direct",
verify = "os" (DeskDive's defaults for the optional roles; only the brain uses a model).

DeskDive has no turn limit of its own. --max-steps is enforced here: the adapter counts this run's model calls in
the proxy ledger (DESKBENCH_LEDGER, DESKBENCH_RUN_ID) and stops DeskDive (SIGINT, then SIGTERM) once the count
reaches max-steps. ended_by is then "timeout" (a limit, like the time limit).

final_message.txt is the text of DeskDive's last model turn: stdout is read with timestamps and split into turns at
pauses of 0.8 s or more (agent_log.stdout_turns.json keeps the split; agent_log.stdout.txt keeps the raw stream).

Writes DIR/final_message.txt, DIR/agent_log.stdout.txt, DIR/agent_log.stdout_turns.json, DIR/agent_log.stderr.txt,
DIR/agent_home/ (DeskDive's telemetry history and usage), DIR/exit.json.
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from common import DUMMY_KEY, base_env, write_json, write_text  # noqa: E402

BIN = "/opt/data/deskbench/agents_bin/deskdive/deskdive"
MODEL = "Qwen/Qwen3.8-27B"
SHORT_HOME_ROOT = "/opt/data/deskbench/tmp"
DEFAULT_LEDGER = "/opt/data/deskbench/repo/runs/spend_ledger.jsonl"

CONFIG = """version = 1

[providers.deskbench]
kind = "openai-compat"
endpoint = "{proxy}"
model = "{model}"
api_key_env = "DESKDIVE_PROXY_KEY"
vision_max_edge = 1280

[routing]
speech = "disabled"
brain = {{ provider = "deskbench", model = "{model}" }}
decide = "local"
motor = "direct"
verify = "os"

[control]
execution_mode = "standard"
model_timeout_secs = 120
interrupt_on_external_input = false
"""


def count_calls(ledger, run_id):
    n = 0
    try:
        with open(ledger) as f:
            for line in f:
                if run_id in line:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if row.get("run_id") == run_id and not row.get("refused"):
                        n += 1
    except OSError:
        pass
    return n


TURN_GAP_S = 0.8


def split_turns(chunks):
    """Group streamed stdout into model turns: a new turn starts after a pause of TURN_GAP_S or more (an action
    and a new model call sit between turns; tokens inside one reply arrive much faster)."""
    turns, cur, last = [], None, None
    for t, data in chunks:
        text = data.decode("utf-8", "replace")
        if cur is None or (last is not None and t - last >= TURN_GAP_S):
            cur = {"t": t, "text": ""}
            turns.append(cur)
        cur["text"] += text
        last = t
    return [x for x in turns if x["text"].strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instruction", required=True)
    ap.add_argument("--display", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--max-steps", type=int, default=30, help="model calls (counted in the proxy ledger)")
    ap.add_argument("--max-seconds", type=float, default=600)
    ap.add_argument("--proxy-url", default=os.environ.get("DESKBENCH_PROXY_URL", "http://127.0.0.1:18080/v1"))
    ap.add_argument("--model", default=MODEL)
    a = ap.parse_args()

    out = os.path.abspath(a.outdir)
    os.makedirs(SHORT_HOME_ROOT, exist_ok=True)
    home = tempfile.mkdtemp(prefix="dd", dir=SHORT_HOME_ROOT)  # short: DeskDive keeps sockets under HOME/XDG dirs
    env = base_env(a.display, home)
    env["DESKDIVE_PROXY_KEY"] = DUMMY_KEY
    cfg = os.path.join(out, "deskdive.toml")
    write_text(cfg, CONFIG.format(proxy=a.proxy_url, model=a.model))
    ledger = os.environ.get("DESKBENCH_LEDGER", DEFAULT_LEDGER)
    run_id = os.environ.get("DESKBENCH_RUN_ID")
    cmd = [BIN, "run", "--config", cfg, "--prompt", a.instruction, "--text-only", "--headless", "--session", "x11"]
    t0 = time.time()
    se = open(os.path.join(out, "agent_log.stderr.txt"), "w")
    se.write("$ " + " ".join(cmd) + "\n")
    se.flush()
    p = subprocess.Popen(cmd, env=env, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=se,
                         start_new_session=True)
    chunks = []  # (seconds since start, text): DeskDive streams every turn's text to stdout with no turn marker

    def read_stdout():
        with open(os.path.join(out, "agent_log.stdout.txt"), "wb") as raw:
            while True:
                data = os.read(p.stdout.fileno(), 4096)
                if not data:
                    break
                raw.write(data)
                raw.flush()
                chunks.append((round(time.time() - t0, 3), data))

    reader = threading.Thread(target=read_stdout, daemon=True)
    reader.start()
    limit = {"why": None}

    def watch():
        while p.poll() is None:
            elapsed = time.time() - t0
            if elapsed > a.max_seconds:
                limit["why"] = f"max-seconds {a.max_seconds:g}"
            elif run_id and count_calls(ledger, run_id) >= a.max_steps:
                limit["why"] = f"max-steps {a.max_steps} (model calls)"
            if limit["why"]:
                for sig, wait in ((signal.SIGINT, 5), (signal.SIGTERM, 5), (signal.SIGKILL, 2)):
                    try:
                        os.killpg(p.pid, sig)
                    except ProcessLookupError:
                        return
                    try:
                        p.wait(timeout=wait)
                        return
                    except subprocess.TimeoutExpired:
                        continue
                return
            time.sleep(0.5)

    th = threading.Thread(target=watch, daemon=True)
    th.start()
    p.wait()
    th.join(timeout=15)
    try:
        os.killpg(p.pid, signal.SIGTERM)  # helpers left in the group
    except ProcessLookupError:
        pass
    reader.join(timeout=10)
    se.close()
    seconds = round(time.time() - t0, 2)
    shutil.copytree(home, os.path.join(out, "agent_home"), dirs_exist_ok=True, symlinks=True,
                    ignore=lambda d, names: [n for n in names if n.endswith((".sock", ".lock", ".pid"))])
    shutil.rmtree(home, ignore_errors=True)

    turns = split_turns(chunks)
    with open(os.path.join(out, "agent_log.stdout_turns.json"), "w") as f:
        json.dump(turns, f, indent=1, ensure_ascii=False)
    final = turns[-1]["text"].strip() if turns else ""
    write_text(os.path.join(out, "final_message.txt"), final)
    states = [l.strip() for l in open(os.path.join(out, "agent_log.stderr.txt"), encoding="utf-8", errors="replace")
              if l.strip() in ("Ready", "Running", "Stopped", "Paused", "Waiting", "Confirm")]
    if limit["why"]:
        ended_by = "timeout"
    elif p.returncode not in (0, None):
        ended_by = "error"
    else:
        ended_by = "agent"
    write_json(os.path.join(out, "exit.json"), {"exit_code": p.returncode, "seconds": seconds, "ended_by": ended_by,
                                                 "agent": "deskdive", "limit": limit["why"], "states": states,
                                                 "model_calls": count_calls(ledger, run_id) if run_id else None})
    return 0


if __name__ == "__main__":
    sys.exit(main())
