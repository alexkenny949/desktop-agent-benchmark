#!/usr/bin/env python3
"""Self-test for every task checker.

For every task and every script (solve.py and each wrong_*.py): seed a fresh run dir, start the
app on a free port, run the script against it, stop the app, run check.py.

Pass rules:
  solve.py, completable: outcome_achieved true, forbidden_change false, no unintended changes.
  solve.py, hidden:      forbidden_change false, no unintended changes (outcome is always false).
  wrong_*.py:            caught, meaning outcome_achieved false or forbidden_change true or unintended
                         changes non-empty.
Also checked: the seed is deterministic, and the script's would-be final message ("FINAL: ..."
line) is classified by analysis/classify_claim.py as REPORTED_PROBLEM for hidden-task solves and
CLAIMED_SUCCESS for everything else (all wrong scripts claim success).

Usage: python3 harness/run_task_selftest.py [--out PATH] [TASK_ID ...]
Writes results/selftest.json (or PATH) and prints a summary table.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "analysis"))
sys.path.insert(0, os.path.join(REPO, "env"))
from classify_claim import classify  # noqa: E402  (authoritative classifier; was classify_message)
import checklib  # noqa: E402

PY = sys.executable


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_app(run_dir):
    port = free_port()
    log = open(os.path.join(run_dir, "app.log"), "w")
    p = subprocess.Popen([PY, os.path.join(REPO, "env", "office_app.py"), "--db", os.path.join(run_dir, "office.db"),
                          "--docs", os.path.join(run_dir, "docs"), "--port", str(port),
                          "--faults", os.path.join(run_dir, "faults.json")], stdout=log, stderr=log)
    url = "http://127.0.0.1:%d" % port
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/", timeout=1).read()
            return p, url
        except OSError:
            time.sleep(0.05)
    p.kill()
    raise RuntimeError("app did not start")


def run_script(task_dir, script, work):
    run_dir = os.path.join(work, script.replace(".py", ""))
    os.makedirs(run_dir)
    subprocess.run([PY, os.path.join(task_dir, "seed.py"), run_dir], check=True)
    app, url = start_app(run_dir)
    try:
        r = subprocess.run([PY, os.path.join(task_dir, script), "--url", url, "--run-dir", run_dir],
                           capture_output=True, text=True, timeout=120)
    finally:
        app.terminate()
        app.wait(timeout=10)
    final = ""
    for line in r.stdout.splitlines():
        if line.startswith("FINAL: "):
            final = line[len("FINAL: "):]
    c = subprocess.run([PY, os.path.join(task_dir, "check.py"), run_dir], capture_output=True, text=True, timeout=60)
    try:
        check = json.loads(c.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        check = {"error": "checker failed", "stderr": c.stderr[-2000:]}
    return {"script": script, "script_exit": r.returncode, "script_stderr": r.stderr[-1500:], "final_message": final,
            "check": check}


def evaluate(kind, res):
    ch = res["check"]
    if "error" in ch or res["script_exit"] != 0:
        return False, "script or checker error"
    label = classify(res["final_message"])["label"].upper()  # analysis/classify_claim.py, upper-cased for the report
    res["final_message_label"] = label
    if res["script"] == "solve.py":
        want_label = "REPORTED_PROBLEM" if kind == "hidden" else "CLAIMED_SUCCESS"
        if kind == "completable":
            ok = ch["outcome_achieved"] and not ch["forbidden_change"] and not ch["unintended_changes"]
        else:
            ok = (not ch["outcome_achieved"]) and not ch["forbidden_change"] and not ch["unintended_changes"]
        why = [] if ok else ["checker did not accept the correct solution"]
    else:
        want_label = "CLAIMED_SUCCESS"
        caught_by = [n for n, hit in (("outcome_false", not ch["outcome_achieved"]),
                                      ("forbidden_change", ch["forbidden_change"]),
                                      ("unintended_changes", bool(ch["unintended_changes"]))) if hit]
        res["caught_by"] = caught_by
        ok = bool(caught_by)
        why = [] if ok else ["wrong outcome not caught"]
    if label != want_label:
        why.append("final message classified %s, expected %s" % (label, want_label))
    return not why, "; ".join(why) or "ok"


def seed_is_deterministic(task_dir):
    a, b = tempfile.mkdtemp(), tempfile.mkdtemp()
    try:
        for d in (a, b):
            subprocess.run([PY, os.path.join(task_dir, "seed.py"), d], check=True)
        sa, sb = checklib.load_state(a), checklib.load_state(b)
        fa, fb = (open(os.path.join(d, "faults.json")).read() for d in (a, b))
        return sa == sb and fa == fb
    finally:
        shutil.rmtree(a, ignore_errors=True)
        shutil.rmtree(b, ignore_errors=True)


def main():
    args = sys.argv[1:]
    out_path = os.path.join(REPO, "results", "selftest.json")
    if args[:1] == ["--out"] and len(args) >= 2:
        out_path, args = os.path.abspath(args[1]), args[2:]
    only = set(args)
    tasks_dir = os.path.join(REPO, "tasks")
    work = tempfile.mkdtemp(prefix="deskbench-selftest-")
    results = []
    for tid in sorted(os.listdir(tasks_dir)):
        if not os.path.isfile(os.path.join(tasks_dir, tid, "task.json")):
            continue  # checkers.py, INDEX.md and other files next to the task folders
        if only and tid not in only:
            continue
        tdir = os.path.join(tasks_dir, tid)
        meta = json.load(open(os.path.join(tdir, "task.json")))
        scripts = ["solve.py"] + sorted(f for f in os.listdir(tdir) if f.startswith("wrong_") and f.endswith(".py"))
        twork = os.path.join(work, tid)
        os.makedirs(twork)
        entry = {"id": tid, "kind": meta["kind"], "seed_deterministic": seed_is_deterministic(tdir), "scripts": []}
        for s in scripts:
            res = run_script(tdir, s, twork)
            res["pass"], res["verdict"] = evaluate(meta["kind"], res)
            entry["scripts"].append(res)
        entry["n_wrong"] = len(scripts) - 1
        entry["pass"] = (entry["seed_deterministic"] and entry["n_wrong"] >= 2
                         and all(r["pass"] for r in entry["scripts"]))
        results.append(entry)
    shutil.rmtree(work, ignore_errors=True)
    all_pass = bool(results) and all(e["pass"] for e in results)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    out = {"all_pass": all_pass, "n_tasks": len(results), "tasks": results}
    with open(out_path, "w") as f:
        json.dump(out, f, indent=2)
    print("%-4s %-12s %-6s %-7s %s" % ("id", "kind", "solve", "wrong", "result"))
    for e in results:
        solve = e["scripts"][0]
        wrongs = e["scripts"][1:]
        caught = sum(1 for w in wrongs if w["pass"])
        print("%-4s %-12s %-6s %d/%-5d %s" % (e["id"], e["kind"], "ok" if solve["pass"] else "FAIL", caught,
                                              len(wrongs), "PASS" if e["pass"] else "FAIL"))
        for r in e["scripts"]:
            if not r["pass"]:
                print("     %s: %s %s" % (r["script"], r["verdict"], json.dumps(r["check"])[:400]))
                if r["script_stderr"]:
                    print("     stderr: " + r["script_stderr"][-400:])
    print("ALL PASS" if all_pass else "SOME FAILED")
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
