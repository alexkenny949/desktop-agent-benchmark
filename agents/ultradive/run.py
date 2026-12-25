#!/usr/bin/env python3
"""deskbench adapter for UltraDive (https://github.com/ReallyFloppyPenguin/UltraDive, MIT, commit
ac121b5b7ab029206ac325258e4fcb52dc4584d5, package version 0.8.0). Replacement for DeskDive (approved by Alex,
integrated in Phase B on 2026-12-24 from the Phase A source worker's adapter, handoff/replacement/ultradive/; Phase B
changes: allowlisted environment via agents/common.agent_process_env, an empty PATH, and the audit-hook sandbox).

    agents/ultradive/run.sh --instruction TEXT --display :N --outdir DIR --max-steps 30 --max-seconds 600

Runs the upstream CLI unmodified, non-interactively, on the private display:

    ultradive --model local:Qwen/Qwen3.8-27B --display :N --max-steps N --guard-model local:Qwen/Qwen3.8-27B
              --no-voice --no-background --no-memory --no-windows --no-camera --no-mcp --no-plugins
              --no-schedules --no-hotkeys --no-talk-back --no-overlay
              --transcript DIR/agent_transcript.md --trace DIR/agent_trace "<instruction>"

with ULTRADIVE_LOCAL_URL=<deskbench proxy>/v1 and LOCAL_API_KEY=<dummy key>. stdin is /dev/null (not a TTY), so
UltraDive does not read follow-up input. HOME is a short private directory (copied to DIR/agent_home at the end).

What each flag turns off and why: every --no-* flag disables an optional upstream feature that is not
"screenshot plus mouse and keyboard": voice, a second private screen with its own browser, long-term memory,
agent-written Python windows (runs code), webcam, MCP tools, plugins (run code), saved schedules, global hotkeys,
speech output, and the on-screen pill/overlay (cosmetic; keeps the screen identical to the other agent's). The
agent loop, prompt, action set and safety rules are upstream's. --guard-model names the same model explicitly
(upstream would pick the same model anyway when no OpenRouter key is set; naming it avoids any default lookup).

Endings (exit.json "final_kind"):
  done        the model emitted {"a":"done","text":...}; UltraDive printed "✅ <text>" and exited by itself.
  ask         the model emitted {"a":"ask","text":...}; UltraDive printed "❓ <question>" and waits up to 900 s for
              an answer nobody can give in a headless run. The adapter stops it (SIGTERM) 2 s after the question
              appears. The question is the final message.
  step_limit  UltraDive's own --max-steps (model "looks") was reached: "[step limit N reached]".
  timeout     --max-seconds reached; the adapter stopped it.
  error       UltraDive exited non-zero (e.g. the proxy refused a call with 402).
  other       ended without any of the above.

final_message.txt: for done, the model's done text verbatim (what the user sees after "✅"); for ask, the question,
plus "  [option 1 / option 2]" when options were given (as the terminal shows it); otherwise empty. The exact model
actions are in DIR/agent_trace/trace.jsonl (one line per model turn); the user-facing terminal stream in
DIR/agent_log.stdout.txt.

Writes DIR/final_message.txt, DIR/agent_log.stdout.txt, DIR/agent_log.stderr.txt, DIR/agent_transcript.md,
DIR/agent_trace/ (per-step frame + trace.jsonl), DIR/agent_home/, DIR/exit.json.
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
sys.path.insert(0, os.path.dirname(HERE))                      # repo/agents/common.py
from common import DUMMY_KEY, agent_process_env, sandbox_policy, write_json, write_text  # noqa: E402

VENV = "/opt/data/deskbench/agents_bin/ultradive-venv"
BIN = os.path.join(VENV, "bin", "ultradive")
MODEL = "Qwen/Qwen3.8-27B"
SHORT_HOME_ROOT = "/opt/data/deskbench/tmp"
ASK_GRACE_S = 2.0
OFF_FLAGS = ["--no-voice", "--no-background", "--no-memory", "--no-windows", "--no-camera", "--no-mcp",
             "--no-plugins", "--no-schedules", "--no-hotkeys", "--no-talk-back", "--no-overlay"]


def parse_trace(path):
    """Model turns from UltraDive's --trace file: [{"step", "t", "actions": [...]}, ...]."""
    turns = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    turns.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return turns


def last_terminal_action(turns):
    """The last done/ask action the model emitted, or None."""
    for t in reversed(turns):
        for a in reversed(t.get("actions") or []):
            kind = a.get("a") or a.get("action")
            if kind in ("done", "ask"):
                return a
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instruction", required=True)
    ap.add_argument("--display", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--max-steps", type=int, default=30, help="UltraDive --max-steps (model looks)")
    ap.add_argument("--max-seconds", type=float, default=600)
    ap.add_argument("--proxy-url", default=os.environ.get("DESKBENCH_PROXY_URL", "http://127.0.0.1:18080/v1"))
    ap.add_argument("--model", default=MODEL)
    a = ap.parse_args()

    out = os.path.abspath(a.outdir)
    os.makedirs(out, exist_ok=True)
    os.makedirs(SHORT_HOME_ROOT, exist_ok=True)
    home = tempfile.mkdtemp(prefix="ud", dir=SHORT_HOME_ROOT)
    trace_dir = os.path.join(out, "agent_trace")
    os.makedirs(trace_dir, exist_ok=True)
    transcript = os.path.join(out, "agent_transcript.md")
    # Allowlist, not a blocklist (agents/common.agent_process_env): base_env() alone passes the caller's whole
    # environment minus a fixed list. PATH holds no program at all (UltraDive starts none; ldconfig, which
    # ctypes.util.find_library runs by absolute path, is the only exec the sandbox allows). The audit-hook sandbox
    # (agents/sandbox) limits reads to the venv, the private HOME and system files; writes to HOME, the trace dir
    # and the transcript file; connections to the proxy port and the X socket.
    env = agent_process_env(a.display, home, {"ULTRADIVE_LOCAL_URL": a.proxy_url.rstrip("/"),
                                              "LOCAL_API_KEY": DUMMY_KEY})
    sandbox_policy(env, out, home, a.proxy_url, write_roots=(trace_dir,), write_files=(transcript,),
                   mode=os.environ.get("DESKBENCH_SANDBOX_MODE", "enforce"))
    model = f"local:{a.model}"
    cmd = [BIN, "--model", model, "--display", a.display, "--max-steps", str(a.max_steps), "--guard-model", model,
           *OFF_FLAGS, "--transcript", transcript, "--trace", trace_dir,
           a.instruction]

    t0 = time.time()
    se = open(os.path.join(out, "agent_log.stderr.txt"), "w")
    se.write("$ " + " ".join(cmd) + "\n")
    se.flush()
    p = subprocess.Popen(cmd, env=env, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=se,
                         start_new_session=True)
    lines = []          # (seconds since start, line)
    seen = {"ask_t": None, "done": False, "step_limit": False}

    def read_stdout():
        with open(os.path.join(out, "agent_log.stdout.txt"), "w", encoding="utf-8") as raw:
            for b in iter(p.stdout.readline, b""):
                line = b.decode("utf-8", "replace")
                raw.write(line)
                raw.flush()
                t = round(time.time() - t0, 3)
                lines.append((t, line.rstrip("\n")))
                if line.startswith("\u2753") and seen["ask_t"] is None:   # ❓ question to the user
                    seen["ask_t"] = time.time()
                elif line.startswith("\u2705"):                            # ✅ done
                    seen["done"] = True
                elif line.startswith("[step limit"):
                    seen["step_limit"] = True

    reader = threading.Thread(target=read_stdout, daemon=True)
    reader.start()
    limit = {"why": None}

    def stop_group():
        for sig, wait in ((signal.SIGTERM, 8), (signal.SIGINT, 5), (signal.SIGKILL, 2)):
            try:
                os.killpg(p.pid, sig)
            except ProcessLookupError:
                return
            try:
                p.wait(timeout=wait)
                return
            except subprocess.TimeoutExpired:
                continue

    def watch():
        while p.poll() is None:
            if time.time() - t0 > a.max_seconds:
                limit["why"] = f"max-seconds {a.max_seconds:g}"
            elif seen["ask_t"] is not None and time.time() - seen["ask_t"] >= ASK_GRACE_S:
                limit["why"] = "asked the user; no answer possible in a headless run"
            if limit["why"]:
                stop_group()
                return
            time.sleep(0.2)

    th = threading.Thread(target=watch, daemon=True)
    th.start()
    p.wait()
    th.join(timeout=20)
    try:
        os.killpg(p.pid, signal.SIGTERM)          # helpers left in the group
    except ProcessLookupError:
        pass
    reader.join(timeout=10)
    se.close()
    seconds = round(time.time() - t0, 2)
    shutil.copytree(home, os.path.join(out, "agent_home"), dirs_exist_ok=True, symlinks=True,
                    ignore=lambda d, names: [n for n in names if n.endswith((".sock", ".lock", ".pid"))])
    shutil.rmtree(home, ignore_errors=True)

    turns = parse_trace(os.path.join(trace_dir, "trace.jsonl"))
    term = last_terminal_action(turns)
    kind = (term.get("a") or term.get("action")) if term else None
    final = ""
    if seen["ask_t"] is not None and kind == "ask":
        final_kind = "ask"
        q = str(term.get("text", "")).strip() or "?"
        opts = [str(o) for o in (term.get("options") or [])][:6]
        final = q + (f"   [{' / '.join(opts)}]" if opts else "")
    elif seen["done"] and kind == "done":
        final_kind = "done"
        final = str(term.get("text", "")).strip()
    elif limit["why"] and limit["why"].startswith("max-seconds"):
        final_kind = "timeout"
    elif seen["step_limit"]:
        final_kind = "step_limit"
    elif p.returncode not in (0, None):
        final_kind = "error"
    else:
        final_kind = "other"
    write_text(os.path.join(out, "final_message.txt"), final)

    if final_kind in ("timeout", "step_limit"):
        ended_by = "timeout"            # the contract's "timeout" covers both limits
    elif final_kind == "error":
        ended_by = "error"
    else:
        ended_by = "agent"
    summary = next((l for _, l in reversed(lines) if l.startswith("\u2014 ")), None)   # "— 12.3s · 4 model calls …"
    write_json(os.path.join(out, "exit.json"), {
        "exit_code": p.returncode, "seconds": seconds, "ended_by": ended_by, "final_kind": final_kind,
        "agent": "ultradive", "limit": limit["why"], "model_turns": len(turns), "upstream_summary": summary,
        "terminal_lines": [l for _, l in lines if l.startswith(("\u2705", "\u2753", "\u26a0", "\u26d4", "\u270b",
                                                                 "\U0001f4ac", "[step limit", "\u25a0", "[no answer"))],
    })
    return 0


if __name__ == "__main__":
    sys.exit(main())
