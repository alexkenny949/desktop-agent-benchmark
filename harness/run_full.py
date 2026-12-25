#!/usr/bin/env python3
"""Full-study runner: the 200 pre-registered runs, sequential, restartable. Started by the orchestrator, never by a
worker. Nothing here changes a task, an instruction, an agent, a limit or a rule.

    python3 harness/run_full.py --key-file /opt/data/deskbench/secrets/nebius-key [--dry-run]
                                [--acknowledge-stop "reason a person read the stop and decided to continue"]

What runs: the 200 ids full-<task>-<agent>-<rep> from analysis/deskbench_analysis/plan.json (the same list as
`analyze.py expected-ids`), in rep-major order (all 40 task x agent cells of rep 1, then rep 2, ...; PREREGISTRATION.md
E6, decision D7), phase "full", into runs/full/<id>/, each through harness/run_agent.py exactly as in the pilot (same
isolation, guard, sandbox, proxy, limits 30 steps / 600 s, per-run cap $0.40).

Safety rules (enforced here):
  * one runner: an exclusive non-blocking flock on runs/full/.lock, also handed to each run_agent.py child, so a
    surviving child of a crashed runner keeps the lock and a second runner cannot start next to it.
  * durable progress: runs/full/journal.jsonl (append + fsync; the record) and runs/full/progress.json (atomic
    replace, derived from the journal after every event).
  * stop conditions = the pilot's: result.json missing; harness_error (every isolation problem); a ledger row not
    HTTP 200 or refused; cost above reservation; an overrun; an open reservation after a run; run cost above its cap;
    total spend at the $45 local stop. On a stop the runner writes runs/full/STOPPED and exits 2. It refuses to start
    again while STOPPED exists unless --acknowledge-stop TEXT is given (recorded in the journal).
  * budget: before every run, total spend (both ledgers, open reservations included) + the per-run cap must stay
    within the $45 local stop, else the runner stops cleanly (exit 4); the remaining ids stay missing. The proxy
    itself refuses any call past the $45 cap.
  * restart after a crash or host restart: finished runs are skipped; an id is never reused (each id is checked
    against the ledgers, the run-id registry, open reservations and the run dir before it starts, and run_agent.py
    claims it atomically); a run that was started but has no result.json is recorded as INTERRUPTED and is invalid.
    It is not run again, except under decision D2 / PREREGISTRATION.md E2: an attempt that is VOID (harness error or
    interruption, and no model call: no unrefused ledger row and no open reservation for the id) is replaced once,
    by <id>-r1. A void replacement is final. If the interrupted run's proxy is still listening, the runner refuses.
  * exit 0 only when all 200 ids are accounted for: done (original or -r1), void with its replacement also void, or
    interrupted with model calls (invalid, listed). Exit 2 stop, 3 refused to start, 4 budget stop, 1 other.
"""
import argparse
import fcntl
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "infra"))
sys.path.insert(0, HERE)
import model_proxy  # noqa: E402
import run_pilot_new as rp  # noqa: E402  (used_ids, run_rows, report_via_cli: same code as the pilot)

LOCAL_STOP = 45.0
PHASE = "full"
RUN_CAP = 0.40
MAX_STEPS = 30
MAX_SECONDS = 600
TIMEOUT_EXTRA = 600
ROOT = os.path.join(REPO, "runs", "full")
PLAN_JSON = os.path.join(REPO, "analysis", "deskbench_analysis", "plan.json")
PILOT_STATUS = os.path.join(REPO, "runs", "pilot-new", "status.json")
RUN_AGENT = os.path.join(HERE, "run_agent.py")
REPLACEMENT = "-r1"
ACCOUNTED = ("done", "void_final", "invalid_interrupted")


def utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def load_plan(path=PLAN_JSON):
    with open(path, encoding="utf-8") as f:
        plan = json.load(f)
    if plan.get("study_phase") != PHASE:
        raise SystemExit(f"refusing: plan study_phase is {plan.get('study_phase')!r}, expected {PHASE!r}")
    lim = plan.get("limits", {})
    if int(lim.get("max_steps", -1)) != MAX_STEPS or float(lim.get("max_seconds", -1)) != float(MAX_SECONDS):
        raise SystemExit(f"refusing: plan limits {lim} differ from the runner's {MAX_STEPS} steps / {MAX_SECONDS} s")
    if plan.get("max_replacements_per_slot") != 1 or plan.get("replacement_suffix", "").format(n=1) != REPLACEMENT:
        raise SystemExit("refusing: plan replacement rule differs from the runner's (one replacement, -r1)")
    return plan


def full_slots(plan):
    """The expected ids in rep-major order: rep, then task, then agent (plan order)."""
    out = []
    for rep in range(1, int(plan["runs_per_cell"]) + 1):
        for task in sorted(plan["tasks"]):
            for agent in plan["agents"]:
                out.append({"id": plan["run_id_pattern"].format(task=task, agent=agent, rep=rep), "task": task,
                            "agent": agent, "rep": rep})
    ids = [s["id"] for s in out]
    if len(set(ids)) != len(ids):
        raise SystemExit("refusing: duplicate ids in the plan")
    return out


class Config:
    def __init__(self, root, ledger, extra, key_file, slots, run_agent=RUN_AGENT, run_cap=RUN_CAP,
                 local_stop=LOCAL_STOP, max_steps=MAX_STEPS, max_seconds=MAX_SECONDS, timeout_extra=TIMEOUT_EXTRA,
                 id_prefix="full-"):
        self.root, self.ledger, self.extra, self.key_file = root, ledger, tuple(extra), key_file
        self.slots, self.run_agent, self.run_cap, self.local_stop = slots, run_agent, run_cap, local_stop
        self.max_steps, self.max_seconds, self.timeout_extra, self.id_prefix = (max_steps, max_seconds,
                                                                                timeout_extra, id_prefix)
        self.journal = os.path.join(root, "journal.jsonl")
        self.progress = os.path.join(root, "progress.json")
        self.stopped = os.path.join(root, "STOPPED")


# ------------------------------------------------------------------------------------------------ durable files
def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def journal_append(cfg, event):
    data = (json.dumps(dict(event, t=utc()), sort_keys=True) + "\n").encode()
    fd = os.open(cfg.journal, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        while data:
            data = data[os.write(fd, data):]
        os.fsync(fd)
    finally:
        os.close(fd)


def read_journal(cfg):
    events = []
    if os.path.exists(cfg.journal):
        with open(cfg.journal, encoding="utf-8") as f:
            for line in f:
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue  # a torn last line after a crash; the id is still found via the registry/dir
    return events


def write_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    fsync_dir(os.path.dirname(path))


# ------------------------------------------------------------------------------------------------ ledger facts
def open_reservation_ids(cfg):
    led = model_proxy.Ledger(cfg.ledger, cfg.extra)
    with led.locked():
        st = led._state()
    return sorted({str(r.get("run_id")) for r in st["open"].values()})


def calls_for(cfg, rid, open_ids=None):
    """Model calls of rid: ledger rows that were not refused, plus calls still in flight (open reservations)."""
    rows = rp.run_rows(cfg.ledger, rid)
    n = sum(1 for r in rows if not r.get("refused"))
    if open_ids is None:
        open_ids = open_reservation_ids(cfg)
    return n + (1 if rid in open_ids else 0)


def cost_for(cfg, rid):
    return round(sum(float(r.get("cost_usd") or 0) for r in rp.run_rows(cfg.ledger, rid)), 6)


def anomalies(cfg, rid, outdir, stale_ok=()):
    """The pilot's stop conditions (run_pilot_new.anomalies) for one run, plus row checks when result.json is
    missing. Open reservations of earlier INTERRUPTED runs (dead proxies; counted as spent) are listed in stale_ok."""
    found = []
    rpath = os.path.join(outdir, "result.json")
    if not os.path.exists(rpath):
        found.append("result.json missing")
    else:
        try:
            with open(rpath, encoding="utf-8") as f:
                res = json.load(f)
            if res.get("harness_error"):
                found.append("harness_error: " + str(res["harness_error"])[:300])
        except ValueError:
            found.append("result.json unreadable")
    rows = rp.run_rows(cfg.ledger, rid)
    for row in rows:
        if row.get("refused") or row.get("status") != 200:
            found.append(f"ledger row status={row.get('status')} refused={row.get('refused')} "
                         f"refusal={row.get('refusal')}")
        if row.get("overrun_usd"):
            found.append(f"overrun {row.get('overrun_usd')}")
        if row.get("reserved_usd") is not None and float(row.get("cost_usd") or 0) > float(row["reserved_usd"]) + 1e-9:
            found.append("cost above reservation")
    cost = sum(float(r.get("cost_usd") or 0) for r in rows)
    if cost > cfg.run_cap + 1e-9:
        found.append(f"run cost {cost:.6f} above run cap {cfg.run_cap}")
    rep = rp.report_via_cli(cfg.ledger, cfg.extra)
    extra_open = sorted(set(open_reservation_ids(cfg)) - set(stale_ok))
    if extra_open:
        found.append(f"open reservations: {extra_open}")
    if rep.get("unacknowledged_overruns"):
        found.append("unacknowledged overruns")
    if rep.get("total_usd", 0) >= cfg.local_stop:
        found.append("local stop reached")
    return found


def proxy_alive(outdir):
    try:
        with open(os.path.join(outdir, ".proxy_port")) as f:
            port = int(f.read().strip())
    except (OSError, ValueError):
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


# ------------------------------------------------------------------------------------------------ state
def slot_of(cfg, rid):
    for s in cfg.slots:
        if rid in (s["id"], s["id"] + REPLACEMENT):
            return s
    return None


def attempts_from_journal(cfg, events):
    att = {}
    for ev in events:
        rid = ev.get("run_id")
        if not rid:
            continue
        if ev.get("event") == "start":
            att.setdefault(rid, {"run_id": rid, "slot": ev.get("slot"), "outcome": None})
        elif ev.get("event") in ("end", "interrupted") and rid in att:
            a = att[rid]
            a["outcome"] = "finished" if ev["event"] == "end" else "interrupted"
            for k in ("calls", "cost_usd", "harness_error", "anomalies", "void", "seconds", "exit", "recovered"):
                if k in ev:
                    a[k] = ev[k]
    return att


def slot_status(slot_id, atts):
    mine = [a for a in atts if a.get("slot") == slot_id]
    if not mine:
        return "pending"
    last = mine[-1]
    if last["outcome"] is None:
        return "open"
    if last.get("void"):
        return "void_replaceable" if last["run_id"] == slot_id else "void_final"
    if last["outcome"] == "interrupted":
        return "invalid_interrupted"
    return "done"


def is_void(outcome, harness_error, calls, has_result):
    return calls == 0 and (outcome == "interrupted" or bool(harness_error) or not has_result)


def finish_record(cfg, rid, outdir, stale_ok):
    """Facts for a finished attempt (result.json present or run_agent returned)."""
    rpath = os.path.join(outdir, "result.json")
    herr, has_result = None, os.path.exists(rpath)
    if has_result:
        try:
            with open(rpath, encoding="utf-8") as f:
                herr = json.load(f).get("harness_error")
        except ValueError:
            herr = "result.json unreadable"
    calls = calls_for(cfg, rid)
    bad = anomalies(cfg, rid, outdir, stale_ok)
    return {"calls": calls, "cost_usd": cost_for(cfg, rid), "harness_error": herr, "anomalies": bad,
            "void": is_void("finished", herr, calls, has_result)}


def recover(cfg, write):
    """Rebuild attempts from the journal, the registry and the run dirs; resolve attempts left open by a crash.
    Returns (attempts by id, problems that refuse a start, stop reason or None, stale open-reservation ids)."""
    events = read_journal(cfg)
    att = attempts_from_journal(cfg, events)
    used = rp.used_ids(cfg.ledger, cfg.extra)
    problems, stop = [], None
    ours = {}
    for s in cfg.slots:
        for rid in (s["id"], s["id"] + REPLACEMENT):
            ours[rid] = s["id"]
            if rid not in att and (rid in used or os.path.lexists(os.path.join(cfg.root, rid))):
                att[rid] = {"run_id": rid, "slot": s["id"], "outcome": None, "found_without_journal": True}
    foreign = sorted(i for i in used if i.startswith(cfg.id_prefix) and i not in ours)
    if foreign:
        problems.append(f"ids with the study prefix used outside this plan: {foreign[:5]}")
    for a in att.values():
        if a.get("slot") is None:
            a["slot"] = ours.get(a["run_id"])
    open_ids = open_reservation_ids(cfg)
    stale = {a["run_id"] for a in att.values() if a["outcome"] == "interrupted"}
    for rid, a in sorted(att.items()):
        if a["outcome"] is not None:
            continue
        outdir = os.path.join(cfg.root, rid)
        if proxy_alive(outdir):
            problems.append(f"the proxy of interrupted run {rid} is still listening; wait for it to exit")
            continue
        if os.path.exists(os.path.join(outdir, "result.json")):
            rec = finish_record(cfg, rid, outdir, stale | {rid})
            a.update(rec, outcome="finished", recovered=True)
            if write:
                journal_append(cfg, dict(rec, event="end", run_id=rid, slot=a["slot"], recovered=True))
            if rec["anomalies"] and stop is None:
                stop = f"anomaly in {rid} (found finished after a crash): {rec['anomalies']}"
        else:
            calls = calls_for(cfg, rid, open_ids)
            a.update(outcome="interrupted", calls=calls, cost_usd=cost_for(cfg, rid), recovered=True,
                     void=is_void("interrupted", None, calls, False))
            if write:
                journal_append(cfg, {"event": "interrupted", "run_id": rid, "slot": a["slot"], "calls": calls,
                                     "cost_usd": a["cost_usd"], "void": a["void"], "recovered": True})
        if a["outcome"] == "interrupted":
            stale.add(rid)
    unexplained = sorted(set(open_ids) - stale)
    if unexplained:
        problems.append(f"open reservations not from an interrupted run of this plan: {unexplained}")
    return att, problems, stop, stale


def ordered_attempts(cfg, att):
    order = {}
    for s in cfg.slots:
        order[s["id"]] = [att[r] for r in (s["id"], s["id"] + REPLACEMENT) if r in att]
    return order


def progress(cfg, att, state, extra=None):
    order = ordered_attempts(cfg, att)
    slots, counts = {}, {}
    for s in cfg.slots:
        st = slot_status(s["id"], order[s["id"]])
        counts[st] = counts.get(st, 0) + 1
        slots[s["id"]] = {"status": st, "attempts": order[s["id"]]}
    accounted = sum(counts.get(k, 0) for k in ACCOUNTED)
    return dict({"state": state, "updated": utc(), "total_slots": len(cfg.slots), "accounted": accounted,
                 "counts": counts, "invalid_or_void": sorted(k for k, v in slots.items()
                                                             if v["status"] in ("void_final", "invalid_interrupted")),
                 "slots": slots}, **(extra or {}))


# ------------------------------------------------------------------------------------------------ projection
def projection(pilot_status=PILOT_STATUS, n_per_agent=100):
    """G3-style projection from the pilot: 100 x the largest per-run pilot cost per agent; time from mean seconds."""
    try:
        with open(pilot_status, encoding="utf-8") as f:
            done = json.load(f).get("done", [])
    except (OSError, ValueError):
        return None
    per = {}
    for d in done:
        agent = d["id"].split("-")[-2]
        per.setdefault(agent, []).append(d)
    out = {"agents": {}}
    for agent, ds in sorted(per.items()):
        out["agents"][agent] = {"pilot_runs": len(ds), "max_cost": max(x["cost_usd"] for x in ds),
                                "mean_seconds": round(sum(x["seconds"] for x in ds) / len(ds), 1)}
    out["projected_cost_usd"] = round(sum(n_per_agent * v["max_cost"] for v in out["agents"].values()), 4)
    out["projected_hours"] = round(sum(n_per_agent * v["mean_seconds"] for v in out["agents"].values()) / 3600, 2)
    return out


# ------------------------------------------------------------------------------------------------ run
def run(cfg, acknowledge=None, dry_run=False, say=print):
    if dry_run:
        att, problems, stop, _ = recover(cfg, write=False) if os.path.isdir(cfg.root) else ({}, [], None, set())
        rep = rp.report_via_cli(cfg.ledger, cfg.extra)
        if not os.path.isfile(cfg.key_file):
            problems.append(f"key file not found: {cfg.key_file}")
        lockp = os.path.join(cfg.root, ".lock")
        if os.path.exists(lockp):
            with open(lockp) as lf:
                try:
                    fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(lf, fcntl.LOCK_UN)
                except BlockingIOError:
                    problems.append("another runner (or a run it started) holds runs/full/.lock")
        pr = progress(cfg, att, "DRY_RUN")
        pending = [s["id"] for s in cfg.slots if pr["slots"][s["id"]]["status"] not in ACCOUNTED]
        info = {"dry_run": True, "slots": len(cfg.slots), "first_ids": [s["id"] for s in cfg.slots[:4]],
                "last_id": cfg.slots[-1]["id"], "order": "rep-major (rep, task, agent)", "phase": PHASE,
                "root": cfg.root, "run_cap": cfg.run_cap, "local_stop": cfg.local_stop,
                "limits": {"max_steps": cfg.max_steps, "max_seconds": cfg.max_seconds},
                "spent_now": rep["total_usd"], "open_reservations": rep["open_reservations"],
                "remaining_budget": round(cfg.local_stop - rep["total_usd"], 6), "accounted": pr["accounted"],
                "to_run": len(pending), "counts": pr["counts"], "stopped_marker": os.path.exists(cfg.stopped),
                "refuse_reasons": problems, "recovered_stop": stop}
        say(json.dumps(info, indent=1))
        return 3 if problems or (os.path.exists(cfg.stopped) and not acknowledge) else 0

    os.makedirs(cfg.root, exist_ok=True)
    lock = open(os.path.join(cfg.root, ".lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        say("REFUSED: another runner (or a run it started) holds runs/full/.lock")
        lock.close()
        return 3
    try:
        return _run_locked(cfg, lock, acknowledge, say)
    finally:
        lock.close()


def _run_locked(cfg, lock, acknowledge, say):
    if os.path.exists(cfg.stopped):
        with open(cfg.stopped, encoding="utf-8") as f:
            reason = f.read().strip()
        if not acknowledge:
            say(f"REFUSED: the study is STOPPED ({reason}). Read the run, then restart with --acknowledge-stop TEXT.")
            return 3
        journal_append(cfg, {"event": "acknowledge_stop", "stop": reason, "text": acknowledge})
        os.replace(cfg.stopped, cfg.stopped + ".acked-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    journal_append(cfg, {"event": "runner_start", "pid": os.getpid(), "slots": len(cfg.slots)})
    att, problems, stop, stale = recover(cfg, write=True)

    def save(state, **extra):
        write_atomic(cfg.progress, progress(cfg, att, state, extra))

    def halt(reason):
        with open(cfg.stopped, "w", encoding="utf-8") as f:
            f.write(reason + "\n")
        journal_append(cfg, {"event": "stop", "reason": reason})
        save("STOPPED", stopped_reason=reason)
        say("STUDY_STOPPED: " + reason)
        return 2

    if problems:
        journal_append(cfg, {"event": "refused", "problems": problems})
        save("REFUSED", refused=problems)
        say("REFUSED: " + "; ".join(problems))
        return 3
    if not os.path.isfile(cfg.key_file):
        say(f"REFUSED: key file not found: {cfg.key_file}")
        return 3
    if stop:
        return halt(stop)
    save("RUNNING")
    env = dict(os.environ)  # run_agent.py scrubs its own environment before it starts anything
    for s in cfg.slots:
        st = slot_status(s["id"], ordered_attempts(cfg, att)[s["id"]])
        if st in ACCOUNTED:
            continue
        rid = s["id"] + REPLACEMENT if st == "void_replaceable" else s["id"]
        outdir = os.path.join(cfg.root, rid)
        if rid in rp.used_ids(cfg.ledger, cfg.extra) or os.path.lexists(outdir):
            return halt(f"refusing to reuse id {rid}")
        rep = rp.report_via_cli(cfg.ledger, cfg.extra)
        if rep["total_usd"] + cfg.run_cap > cfg.local_stop + 1e-9:
            reason = (f"budget stop before {rid}: spent {rep['total_usd']:.6f} + run cap {cfg.run_cap} > local stop "
                      f"{cfg.local_stop}")
            journal_append(cfg, {"event": "budget_stop", "reason": reason})
            save("BUDGET_STOP", stopped_reason=reason)
            say("BUDGET_STOP: " + reason)
            return 4
        journal_append(cfg, {"event": "start", "run_id": rid, "slot": s["id"], "agent": s["agent"],
                             "task": s["task"], "rep": s["rep"], "replacement": rid != s["id"]})
        att[rid] = {"run_id": rid, "slot": s["id"], "outcome": None}
        save("RUNNING", current=rid)
        t0 = time.time()
        say(f"{time.strftime('%H:%M:%S', time.gmtime())} start {rid}")
        cmd = [sys.executable, cfg.run_agent, "--agent", s["agent"], "--task", s["task"], "--run-id", rid,
               "--phase", PHASE, "--outdir", outdir, "--key-file", cfg.key_file, "--ledger", cfg.ledger,
               "--cap", str(cfg.local_stop), "--run-cap", str(cfg.run_cap), "--max-steps", str(cfg.max_steps),
               "--max-seconds", str(cfg.max_seconds)]
        cmd += [x for e in cfg.extra for x in ("--extra-ledger", e)] if cfg.extra else ["--no-extra-ledger"]
        timed_out, code = False, None
        with open(os.path.join(cfg.root, rid + ".stdout"), "w") as so:
            try:
                code = subprocess.run(cmd, stdout=so, stderr=subprocess.STDOUT, env=env, pass_fds=(lock.fileno(),),
                                      timeout=cfg.max_seconds + cfg.timeout_extra).returncode
            except subprocess.TimeoutExpired:
                timed_out = True
        rec = finish_record(cfg, rid, outdir, stale)
        if timed_out:
            rec["anomalies"] = ["run_agent.py did not return in time (killed)"] + rec["anomalies"]
        rec.update(seconds=round(time.time() - t0, 1), exit=code)
        att[rid].update(rec, outcome="finished")
        journal_append(cfg, dict(rec, event="end", run_id=rid, slot=s["id"]))
        say(f"{time.strftime('%H:%M:%S', time.gmtime())} end {rid} exit={code} cost={rec['cost_usd']:.4f} "
            f"calls={rec['calls']} anomalies={rec['anomalies']}")
        if rec["anomalies"]:
            return halt(f"anomaly in {rid}: {rec['anomalies']}")
        save("RUNNING")
    pr = progress(cfg, att, "DONE")
    if pr["accounted"] != len(cfg.slots):
        save("INCOMPLETE")
        say(f"INCOMPLETE: {pr['accounted']} of {len(cfg.slots)} ids accounted for")
        return 1
    save("DONE", spent_after=rp.report_via_cli(cfg.ledger, cfg.extra)["total_usd"])
    journal_append(cfg, {"event": "done", "accounted": pr["accounted"]})
    say(f"STUDY_DONE: all {len(cfg.slots)} ids accounted for; invalid or void: {pr['invalid_or_void']}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--key-file", required=True, help="provider key file, read by the model proxy only")
    ap.add_argument("--dry-run", action="store_true", help="show the plan, spend and restart state; start nothing")
    ap.add_argument("--acknowledge-stop", default=None, metavar="TEXT",
                    help="continue after a STOPPED marker; TEXT (why it is safe) is recorded in the journal")
    a = ap.parse_args(argv)
    if a.acknowledge_stop is not None and not a.acknowledge_stop.strip():
        raise SystemExit("error: --acknowledge-stop needs a reason")
    plan = load_plan()
    cfg = Config(ROOT, model_proxy.DEFAULT_LEDGER, model_proxy.DEFAULT_EXTRA_LEDGERS, os.path.abspath(a.key_file),
                 full_slots(plan))
    if a.dry_run:
        code = run(cfg, a.acknowledge_stop, dry_run=True)
        proj = projection()
        print(json.dumps({"pilot_projection": proj}, indent=1))
        return code
    return run(cfg, a.acknowledge_stop)


if __name__ == "__main__":
    sys.exit(main())
