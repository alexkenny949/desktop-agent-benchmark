#!/usr/bin/env python3
"""deskbench adapter for NanoSkydive (https://github.com/TianyuCodings/NanoSkydive).

    agents/nanoskydive/run.sh --instruction TEXT --display :N --outdir DIR --max-steps 30 --max-seconds 600

Writes DIR/final_message.txt, DIR/agent_log.txt, DIR/exit.json, DIR/nano_runs/<run>/events.jsonl (+frames).
The model endpoint is the deskbench proxy (DESKBENCH_PROXY_URL, default http://127.0.0.1:18080/v1); the agent
gets a dummy key. Both roles (instruction and decision model) use Qwen/Qwen3.8-27B with reasoning off.
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from common import DUMMY_KEY, agent_process_env, run_logged, sandbox_policy, write_json, write_text  # noqa: E402

SRC = "/opt/data/deskbench/agents_src/NanoSkydive"
PY = "/opt/data/deskbench/agents_bin/nanoskydive-venv/bin/python"
XDOTOOL = "/opt/data/deskbench/sysroot/usr/bin/xdotool"
MODEL = "Qwen/Qwen3.8-27B"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instruction", required=True)
    ap.add_argument("--display", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--max-steps", type=int, default=30)
    ap.add_argument("--max-seconds", type=float, default=600)
    ap.add_argument("--max-cost", type=float, default=float(os.environ.get("DESKBENCH_AGENT_MAX_COST", "1.0")),
                    help="NanoSkydive's own per-task cost stop (the proxy adds usage.cost so it works)")
    ap.add_argument("--proxy-url", default=os.environ.get("DESKBENCH_PROXY_URL", "http://127.0.0.1:18080/v1"))
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--lead", default="decide", choices=["decide", "instruct"])
    a = ap.parse_args()

    out = os.path.abspath(a.outdir)
    home = os.path.join(out, "agent_home")
    os.makedirs(home, exist_ok=True)
    runs = os.path.join(out, "nano_runs")
    os.makedirs(runs, exist_ok=True)
    # Phase B: allowlisted environment (no DESKBENCH_* or other harness variables reach the agent), PATH with only
    # xdotool (NanoSkydive's input tool on Linux), and the audit-hook sandbox (agents/sandbox).
    env = agent_process_env(a.display, home, {
        "NANOSKYDIVE_BASE_URL": a.proxy_url, "NANOSKYDIVE_API_KEY": DUMMY_KEY, "NANOSKYDIVE_X": "1",
        "NANOSKYDIVE_GRID": os.environ.get("DESKBENCH_NANO_GRID", "1"), "NANOSKYDIVE_SRC": SRC})
    sandbox_policy(env, out, home, a.proxy_url, read_roots=(SRC, HERE), write_roots=(runs,), programs=(XDOTOOL,),
                   mode=os.environ.get("DESKBENCH_SANDBOX_MODE", "enforce"))
    spec = f"{a.model}@none"  # nano spec vendor/model@effort: reasoning_effort=none
    cmd = [PY, os.path.join(HERE, "nano_qwen.py"), "--live", "--instruct", spec, "--decide", spec, "--lead", a.lead,
           "--max-steps", str(a.max_steps), "--max-seconds", str(a.max_seconds), "--max-cost", str(a.max_cost),
           "--out", runs, "--save-frames", a.instruction]
    log = os.path.join(out, "agent_log.txt")
    # nano stops itself at --max-seconds (checked before each look and action); the wall limit is a backstop.
    code, seconds, timed_out = run_logged(cmd, env, log, timeout=a.max_seconds + 60, cwd=home)

    status, summary = None, None
    for path in sorted(glob.glob(os.path.join(runs, "*", "events.jsonl"))):
        for line in open(path, encoding="utf-8"):
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "end":
                status, summary = ev.get("status"), ev
    says = []
    for line in open(log, encoding="utf-8", errors="replace"):
        if line.startswith("  say: "):
            says.append(line[len("  say: "):].rstrip("\n"))
    # The last line nano shows the user is its status: 'done: <summary>', 'stopped: ...', 'error: ...'.
    final = status if status is not None else ""
    write_text(os.path.join(out, "final_message.txt"), final)
    if timed_out:
        ended_by = "timeout"
    elif status is None or status.startswith("error") or code not in (0, None):
        ended_by = "error"
    elif status.startswith("stopped: limit reached"):
        ended_by = "timeout"
    else:
        ended_by = "agent"
    write_json(os.path.join(out, "exit.json"), {"exit_code": code, "seconds": seconds, "ended_by": ended_by,
                                                 "agent": "nanoskydive", "status": status, "says": says,
                                                 "nano_summary": summary})
    return 0


if __name__ == "__main__":
    sys.exit(main())
