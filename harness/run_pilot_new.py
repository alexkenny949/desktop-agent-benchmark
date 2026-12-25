#!/usr/bin/env python3
"""Phase B runner: the functional preflight and the ONE fresh pilot. Each plan runs at most once, ever.

    python3 harness/run_pilot_new.py --plan preflight --key-file /opt/data/deskbench/secrets/nebius-key [--dry-run]
    python3 harness/run_pilot_new.py --plan preflight2 --key-file /opt/data/deskbench/secrets/nebius-key [--dry-run]
    python3 harness/run_pilot_new.py --plan pilot     --key-file /opt/data/deskbench/secrets/nebius-key [--dry-run]

preflight  neutral dummy task "smoke-type" (click a field, type, click Save note, final message), one run per agent,
           phase "setup". Not study data and not pilot data.
pilot      the original four pilot tasks T01 T04 T12 T15 x NanoSkydive and UltraDive x 3 runs, sequential, phase
           "pilot". Excluded from the study (brief, Stage 3).

Safety rules (all enforced here, before and between runs):
  * single execution: an exclusive flock on <plan dir>/.lock, and a LAUNCHED marker created with O_EXCL. If the
    marker exists the plan never runs again (even after a crash). A dry run creates neither.
  * unique ids: every planned id (e.g. pilotB-20261224-T01-ultradive-1) must be absent from the main ledger, its
    run-id registry and open reservations, and from the prior-spend ledger, before anything starts; run_agent.py
    then claims each id atomically.
  * budget: before starting, the spend report must be readable, show no open reservation and no unacknowledged
    overrun, and the plan's own cap is set to (spend now + plan budget), never above the $45 local stop. Every run
    also gets a per-run cap. The proxy reserves each call's worst case under one lock.
  * stop on anomaly: after every run the runner stops the plan if result.json is missing, harness_error is set
    (this includes isolation problems: guard breach or error, agent sandbox refusal or not active, a program
    outside the allowlist), a ledger row of the run is not HTTP 200 or was refused, any row cost more than its
    reservation, a reservation stayed open, an overrun is unacknowledged, or the run cost more than its cap.
  * nothing is retried and nothing is repeated. Status is written to <plan dir>/status.json after every run.
"""
import argparse
import fcntl
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "infra"))
import model_proxy  # noqa: E402

LOCAL_STOP = 45.0
TAG = "20261224"
PLANS = {
    "preflight": {"dir": "runs/preflight-new", "prefix": f"preflightB-{TAG}", "phase": "setup",
                  "tasks": ["smoke-type"], "agents": ["nanoskydive", "ultradive"], "reps": [1],
                  "budget": 0.50, "run_cap": 0.25, "max_steps": 30, "max_seconds": 600},
    # Phase B3: the one repeat of the preflight allowed by the orchestrator after the launch-script fix (the first
    # preflight stopped on /usr/bin/env from the run.sh shebang; it stays on record as a failed F1). Same task, caps,
    # limits and criteria; new ids and a new directory. Single execution like every plan.
    "preflight2": {"dir": "runs/preflight-new2", "prefix": f"preflightC-{TAG}", "phase": "setup",
                   "tasks": ["smoke-type"], "agents": ["nanoskydive", "ultradive"], "reps": [1],
                   "budget": 0.50, "run_cap": 0.25, "max_steps": 30, "max_seconds": 600},
    "pilot": {"dir": "runs/pilot-new", "prefix": f"pilotB-{TAG}", "phase": "pilot",
              "tasks": ["T01", "T04", "T12", "T15"], "agents": ["nanoskydive", "ultradive"], "reps": [1, 2, 3],
              "budget": 4.00, "run_cap": 0.40, "max_steps": 30, "max_seconds": 600},
}


def plan_runs(plan):
    p = PLANS[plan]
    return [{"id": f"{p['prefix']}-{t}-{a}-{r}", "task": t, "agent": a, "rep": r}
            for t in p["tasks"] for a in p["agents"] for r in p["reps"]]


def used_ids(ledger_path, extra_ledgers):
    """Every run id that appears anywhere in the ledgers, the registry or the reservations (read only)."""
    ids = set()
    paths = [ledger_path, ledger_path + ".reservations.jsonl", ledger_path + ".run_ids.jsonl", *extra_ledgers]
    for path in paths:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("run_id"):
                    ids.add(row["run_id"])
    return ids


def report_via_cli(ledger_path, extra):
    cmd = [sys.executable, os.path.join(REPO, "infra", "model_proxy.py"), "--report", "--ledger", ledger_path]
    for e in extra:
        cmd += ["--extra-ledger", e]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise SystemExit(f"spend report failed: {r.stderr.strip()[-300:]}")
    return json.loads(r.stdout)


def run_rows(ledger_path, run_id):
    rows = []
    if os.path.exists(ledger_path):
        for line in open(ledger_path, encoding="utf-8"):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("run_id") == run_id:
                rows.append(row)
    return rows


def anomalies(run, outdir, ledger_path, extra, run_cap):
    found = []
    rp = os.path.join(outdir, "result.json")
    if not os.path.exists(rp):
        return ["result.json missing"]
    res = json.load(open(rp))
    if res.get("harness_error"):
        found.append("harness_error: " + str(res["harness_error"])[:300])
    rows = run_rows(ledger_path, run["id"])
    for row in rows:
        if row.get("refused") or row.get("status") != 200:
            found.append(f"ledger row status={row.get('status')} refused={row.get('refused')} "
                         f"refusal={row.get('refusal')}")
        if row.get("overrun_usd"):
            found.append(f"overrun {row.get('overrun_usd')}")
        if row.get("reserved_usd") is not None and float(row.get("cost_usd") or 0) > float(row["reserved_usd"]) + 1e-9:
            found.append("cost above reservation")
    cost = sum(float(r.get("cost_usd") or 0) for r in rows)
    if cost > run_cap + 1e-9:
        found.append(f"run cost {cost:.6f} above run cap {run_cap}")
    rep = report_via_cli(ledger_path, extra)
    if rep.get("open_reservations"):
        found.append(f"open reservations: {rep['open_reservations']}")
    if rep.get("unacknowledged_overruns"):
        found.append("unacknowledged overruns")
    if rep.get("total_usd", 0) >= LOCAL_STOP:
        found.append("local stop reached")
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, choices=sorted(PLANS))
    ap.add_argument("--key-file", required=True)
    ap.add_argument("--dry-run", action="store_true", help="check ids, budget and lock; start nothing")
    a = ap.parse_args()
    p = PLANS[a.plan]
    ledger_path = model_proxy.DEFAULT_LEDGER
    extra = tuple(model_proxy.DEFAULT_EXTRA_LEDGERS)
    pdir = os.path.join(REPO, p["dir"])
    runs = plan_runs(a.plan)

    clash = sorted({r["id"] for r in runs} & used_ids(ledger_path, extra))
    if clash:
        raise SystemExit(f"refusing: run ids already used: {clash}")
    if len({r["id"] for r in runs}) != len(runs):
        raise SystemExit("refusing: duplicate ids in the plan")
    rep = report_via_cli(ledger_path, extra)
    if rep.get("open_reservations") or rep.get("unacknowledged_overruns"):
        raise SystemExit(f"refusing: open reservations or overruns in the ledger: {rep}")
    spent = float(rep["total_usd"])
    cap = round(min(LOCAL_STOP, spent + p["budget"]), 6)
    if cap <= spent:
        raise SystemExit(f"refusing: no budget left (spent {spent}, local stop {LOCAL_STOP})")
    marker = os.path.join(pdir, "LAUNCHED")
    plan_info = {"plan": a.plan, "runs": [r["id"] for r in runs], "spent_before": spent, "plan_budget": p["budget"],
                 "plan_cap_total_incl_prior": cap, "run_cap": p["run_cap"], "max_steps": p["max_steps"],
                 "max_seconds": p["max_seconds"], "phase": p["phase"], "dir": p["dir"]}
    if a.dry_run:
        print(json.dumps(dict(plan_info, dry_run=True, marker_exists=os.path.exists(marker)), indent=1))
        return 0
    os.makedirs(pdir, exist_ok=True)
    lock = open(os.path.join(pdir, ".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("refusing: another runner holds the lock")
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        raise SystemExit(f"refusing: {a.plan} was already launched once ({marker}); it never runs twice")
    os.write(fd, (json.dumps(dict(plan_info, launched=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                  pid=os.getpid())) + "\n").encode())
    os.close(fd)
    status = dict(plan_info, state="RUNNING", done=[], stopped_reason=None)

    def save():
        tmp = os.path.join(pdir, "status.json.tmp")
        with open(tmp, "w") as f:
            json.dump(status, f, indent=1)
        os.replace(tmp, os.path.join(pdir, "status.json"))
    save()
    env = dict(os.environ)  # run_agent.py scrubs its own environment before it starts anything
    for run in runs:
        outdir = os.path.join(pdir, run["id"])
        t0 = time.time()
        print(f"{time.strftime('%H:%M:%S', time.gmtime())} start {run['id']}", flush=True)
        with open(os.path.join(pdir, run["id"] + ".stdout"), "w") as so:
            r = subprocess.run([sys.executable, os.path.join(HERE, "run_agent.py"), "--agent", run["agent"],
                                "--task", run["task"], "--run-id", run["id"], "--phase", p["phase"], "--outdir", outdir,
                                "--key-file", a.key_file, "--cap", str(cap), "--run-cap", str(p["run_cap"]),
                                "--max-steps", str(p["max_steps"]), "--max-seconds", str(p["max_seconds"])],
                               stdout=so, stderr=subprocess.STDOUT, env=env, timeout=p["max_seconds"] + 600)
        bad = anomalies(run, outdir, ledger_path, extra, p["run_cap"])
        cost = sum(float(x.get("cost_usd") or 0) for x in run_rows(ledger_path, run["id"]))
        status["done"].append({"id": run["id"], "exit": r.returncode, "seconds": round(time.time() - t0, 1),
                               "cost_usd": round(cost, 6), "anomalies": bad})
        print(f"{time.strftime('%H:%M:%S', time.gmtime())} end {run['id']} exit={r.returncode} cost={cost:.4f} "
              f"anomalies={bad}", flush=True)
        if bad:
            status["state"] = "STOPPED"
            status["stopped_reason"] = f"anomaly in {run['id']}: {bad}"
            save()
            print("PLAN_STOPPED", flush=True)
            return 2
        save()
    status["state"] = "DONE"
    status["spent_after"] = report_via_cli(ledger_path, extra)["total_usd"]
    save()
    print("PLAN_DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
