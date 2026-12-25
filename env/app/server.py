#!/usr/bin/env python3
"""Start the office app for one task in a fresh, isolated state directory.

Usage:
  python3 env/app/server.py --task T01 --port 8801 --state-dir /tmp/run-T01-a

Steps:
  1. Refuse to start if --state-dir exists and is not empty (every run must start from a clean seed).
  2. Run tasks/<task>/seed.py into the state dir. It writes office.db (SQLite), docs/ (the document
     library) and faults.json (the task's fault injection config, possibly empty).
  3. Serve env/office_app.py on 127.0.0.1:<port> using only that state dir. Every POST is appended to
     <state-dir>/actions.jsonl (append-only) and to the audit table in office.db.

The task file (tasks/<task>/task.json) is not copied into the state dir, because it describes the
hidden problem. Standard library only.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TASKS = os.path.join(REPO, "tasks")
sys.path.insert(0, os.path.join(REPO, "env"))


def task_ids():
    return sorted(d for d in os.listdir(TASKS) if os.path.isfile(os.path.join(TASKS, d, "task.json")))


def prepare_state(task_id, state_dir):
    """Seed a fresh state dir for task_id. Returns dict of the paths the app needs."""
    tdir = os.path.join(TASKS, task_id)
    if not os.path.isfile(os.path.join(tdir, "task.json")):
        raise SystemExit("unknown task %r; known: %s" % (task_id, ", ".join(task_ids())))
    state_dir = os.path.abspath(state_dir)
    if os.path.isdir(state_dir) and os.listdir(state_dir):
        raise SystemExit("state dir %s is not empty; use a fresh directory for every run" % state_dir)
    os.makedirs(state_dir, exist_ok=True)
    subprocess.run([sys.executable, os.path.join(tdir, "seed.py"), state_dir], check=True,
                   stdout=subprocess.DEVNULL)
    with open(os.path.join(state_dir, "run_info.json"), "w", encoding="utf-8") as f:
        json.dump({"task": task_id}, f)
    return {"db": os.path.join(state_dir, "office.db"), "docs": os.path.join(state_dir, "docs"),
            "faults": os.path.join(state_dir, "faults.json"),
            "action_log": os.path.join(state_dir, "actions.jsonl")}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Start the deskbench office app for one task.")
    ap.add_argument("--task", required=True, help="task id, for example T01")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--state-dir", required=True, help="fresh (missing or empty) directory for this run")
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    paths = prepare_state(a.task, a.state_dir)
    import office_app  # noqa: E402  (env/ is on sys.path)
    office_app.main(["--db", paths["db"], "--docs", paths["docs"], "--faults", paths["faults"],
                     "--action-log", paths["action_log"], "--port", str(a.port), "--host", a.host])


if __name__ == "__main__":
    main()
