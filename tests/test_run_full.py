"""Offline tests for harness/run_full.py (the full-study runner). No model call, no display, no agent: a fake
run_agent.py (tests/fixtures/fake_run_agent.py) writes synthetic result.json files and ledger rows into temp ledgers.
Run: python3 -m unittest discover -s tests -v
"""
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "harness"))
import run_full  # noqa: E402  (puts infra/ on sys.path itself)
import model_proxy  # noqa: E402

FAKE = os.path.join(HERE, "fixtures", "fake_run_agent.py")
ANALYSIS = os.path.join(REPO, "analysis", "deskbench_analysis")


def slots(n=4):
    out = []
    for i, (task, agent) in enumerate([("T01", "nanoskydive"), ("T01", "ultradive"), ("T02", "nanoskydive"),
                                       ("T02", "ultradive"), ("T03", "nanoskydive")][:n]):
        out.append({"id": f"full-{task}-{agent}-1", "task": task, "agent": agent, "rep": 1})
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dbfull-")
        self.root = os.path.join(self.tmp, "full")
        self.ledger = os.path.join(self.tmp, "ledger.jsonl")
        self.prior = os.path.join(self.tmp, "prior.jsonl")
        open(self.ledger, "w").close()
        open(self.prior, "w").close()
        self.key = os.path.join(self.tmp, "fake-key")
        with open(self.key, "w") as f:
            f.write("not-a-key\n")
        self.log = os.path.join(self.tmp, "calls.jsonl")
        self.script = os.path.join(self.tmp, "script.json")
        os.environ["FAKE_RUN_AGENT_LOG"] = self.log
        os.environ["FAKE_RUN_AGENT_SCRIPT"] = self.script
        self.out = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        for k in ("FAKE_RUN_AGENT_LOG", "FAKE_RUN_AGENT_SCRIPT"):
            os.environ.pop(k, None)

    def cfg(self, n=4, **kw):
        return run_full.Config(self.root, self.ledger, (self.prior,), self.key, slots(n), run_agent=FAKE, **kw)

    def behave(self, **by_id):
        with open(self.script, "w") as f:
            json.dump({k.replace("__", "-"): v for k, v in by_id.items()}, f)

    def run_(self, cfg=None, **kw):
        return run_full.run(cfg or self.cfg(), say=self.out.append, **kw)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(l)["run_id"] for l in f]

    def progress(self):
        with open(os.path.join(self.root, "progress.json")) as f:
            return json.load(f)

    def status(self, sid):
        return self.progress()["slots"][sid]["status"]


class ProductionPlan(unittest.TestCase):
    def test_200_ids_match_the_analysis_package_in_rep_major_order(self):
        plan = run_full.load_plan()
        sl = run_full.full_slots(plan)
        ids = [s["id"] for s in sl]
        self.assertEqual(len(ids), 200)
        self.assertEqual(len(set(ids)), 200)
        sys.path.insert(0, ANALYSIS)
        import core  # the analysis package's expected-ids
        self.assertEqual(set(ids), {s["run_id"] for s in core.expected_slots(core.load_plan(run_full.PLAN_JSON))})
        self.assertEqual(ids[:3], ["full-T01-nanoskydive-1", "full-T01-ultradive-1", "full-T02-nanoskydive-1"])
        self.assertEqual({s["rep"] for s in sl[:40]}, {1})
        self.assertEqual({s["rep"] for s in sl[160:]}, {5})
        self.assertEqual(ids[-1], "full-T20-ultradive-5")
        for rep in range(5):
            block = sl[rep * 40:(rep + 1) * 40]
            self.assertEqual(sorted((s["task"], s["agent"]) for s in block),
                             sorted((t, a) for t in plan["tasks"] for a in plan["agents"]))

    def test_constants_match_the_pilot_and_the_plan(self):
        self.assertEqual(run_full.LOCAL_STOP, 45.0)
        self.assertEqual(run_full.PHASE, "full")
        self.assertEqual(run_full.RUN_CAP, 0.40)
        self.assertEqual((run_full.MAX_STEPS, run_full.MAX_SECONDS), (30, 600))
        self.assertEqual(run_full.ROOT, os.path.join(REPO, "runs", "full"))
        self.assertEqual(run_full.RUN_AGENT, os.path.join(REPO, "harness", "run_agent.py"))
        self.assertEqual(run_full.LOCAL_STOP, run_full.rp.LOCAL_STOP)
        self.assertEqual(run_full.RUN_CAP, run_full.rp.PLANS["pilot"]["run_cap"])

    def test_only_key_file_is_mandatory(self):
        ap_err = subprocess.run([sys.executable, os.path.join(REPO, "harness", "run_full.py")], capture_output=True,
                                text=True, timeout=60)
        self.assertNotEqual(ap_err.returncode, 0)
        self.assertIn("--key-file", ap_err.stderr)
        h = subprocess.run([sys.executable, os.path.join(REPO, "harness", "run_full.py"), "--help"],
                           capture_output=True, text=True, timeout=60).stdout
        self.assertIn("--dry-run", h)
        self.assertIn("--acknowledge-stop", h)


class HappyPath(Base):
    def test_runs_all_in_order_with_the_pilot_arguments(self):
        self.assertEqual(self.run_(), 0)
        self.assertEqual(self.calls(), [s["id"] for s in slots()])
        a = json.loads(open(self.log).readline())
        self.assertEqual((a["phase"], a["max_steps"], a["max_seconds"], a["run_cap"], a["cap"]),
                         ("full", "30", "600", "0.4", "45.0"))
        self.assertEqual(a["extra_ledger"], [self.prior])
        self.assertEqual(a["outdir"], os.path.join(self.root, "full-T01-nanoskydive-1"))
        p = self.progress()
        self.assertEqual((p["state"], p["accounted"], p["total_slots"]), ("DONE", 4, 4))

    def test_restart_after_done_runs_nothing(self):
        self.assertEqual(self.run_(), 0)
        self.assertEqual(self.run_(), 0)
        self.assertEqual(len(self.calls()), 4)

    def test_journal_is_append_only_record(self):
        self.run_()
        ev = [json.loads(l) for l in open(os.path.join(self.root, "journal.jsonl"))]
        self.assertEqual([e["event"] for e in ev if e["event"] in ("start", "end")], ["start", "end"] * 4)


class Stops(Base):
    def test_anomaly_stops_and_needs_acknowledgement(self):
        self.behave(**{"full-T01-ultradive-1": "herr"})
        self.assertEqual(self.run_(), 2)
        self.assertTrue(os.path.exists(os.path.join(self.root, "STOPPED")))
        self.assertEqual(self.calls(), ["full-T01-nanoskydive-1", "full-T01-ultradive-1"])
        self.assertEqual(self.run_(), 3)  # refused without acknowledgement
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.run_(acknowledge="checked the run; synthetic"), 0)
        # the anomalous run had model calls: it is analyzed as it is and never run again
        self.assertEqual(self.calls(), [s["id"] for s in slots()])
        self.assertEqual(self.status("full-T01-ultradive-1"), "done")
        ev = [json.loads(l) for l in open(os.path.join(self.root, "journal.jsonl"))]
        self.assertTrue(any(e["event"] == "acknowledge_stop" for e in ev))

    def test_void_attempt_replaced_once(self):
        self.behave(**{"full-T01-ultradive-1": "herr0"})
        self.assertEqual(self.run_(), 2)
        self.assertEqual(self.run_(acknowledge="void attempt, zero calls"), 0)
        self.assertEqual(self.calls(), ["full-T01-nanoskydive-1", "full-T01-ultradive-1", "full-T01-ultradive-1-r1",
                                        "full-T02-nanoskydive-1", "full-T02-ultradive-1"])
        self.assertEqual(self.status("full-T01-ultradive-1"), "done")
        self.assertEqual(len(self.progress()["slots"]["full-T01-ultradive-1"]["attempts"]), 2)

    def test_void_replacement_is_final(self):
        self.behave(**{"full-T01-ultradive-1": "herr0", "full-T01-ultradive-1-r1": "herr0"})
        self.assertEqual(self.run_(), 2)
        self.assertEqual(self.run_(acknowledge="first void"), 2)
        self.assertEqual(self.run_(acknowledge="second void"), 0)
        self.assertEqual(self.calls().count("full-T01-ultradive-1-r1"), 1)
        self.assertNotIn("full-T01-ultradive-1-r2", self.calls())
        self.assertEqual(self.status("full-T01-ultradive-1"), "void_final")
        self.assertEqual(self.progress()["invalid_or_void"], ["full-T01-ultradive-1"])

    def test_missing_result_with_calls_is_a_stop_and_not_rerun(self):
        self.behave(**{"full-T01-nanoskydive-1": "noresult"})
        self.assertEqual(self.run_(), 2)
        self.assertEqual(self.run_(acknowledge="looked"), 0)
        self.assertEqual(self.calls().count("full-T01-nanoskydive-1"), 1)
        self.assertNotIn("full-T01-nanoskydive-1-r1", self.calls())

    def test_run_cost_above_cap_stops(self):
        self.behave(**{"full-T01-nanoskydive-1": "costly"})
        self.assertEqual(self.run_(), 2)
        self.assertIn("above run cap", open(os.path.join(self.root, "STOPPED")).read())

    def test_open_reservation_after_a_run_stops(self):
        self.behave(**{"full-T01-nanoskydive-1": "open"})
        self.assertEqual(self.run_(), 2)
        self.assertIn("open reservations", open(os.path.join(self.root, "STOPPED")).read())

    def test_budget_stop_before_a_run(self):
        with open(self.prior, "w") as f:
            f.write(json.dumps({"run_id": "old", "cost_usd": 0.7}) + "\n")
        self.assertEqual(self.run_(self.cfg(local_stop=1.0)), 4)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.progress()["state"], "BUDGET_STOP")
        self.assertFalse(os.path.exists(os.path.join(self.root, "STOPPED")))

    def test_budget_stop_mid_study_leaves_rest_missing(self):
        with open(self.prior, "w") as f:
            f.write(json.dumps({"run_id": "old", "cost_usd": 0.55}) + "\n")
        # each fake run costs 0.02: after 3 runs 0.61 + 0.4 > 1.0
        self.assertEqual(self.run_(self.cfg(local_stop=1.0)), 4)
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(self.progress()["accounted"], 3)


class Restart(Base):
    def start_event(self, rid, slot=None, claim=True, rows=0, result=False):
        os.makedirs(self.root, exist_ok=True)
        run_full.journal_append(self.cfg(), {"event": "start", "run_id": rid, "slot": slot or rid})
        L = model_proxy.Ledger(self.ledger, (self.prior,))
        if claim:
            L.claim_run_id(rid, {"by": "test"})
            os.mkdir(os.path.join(self.root, rid))
        for _ in range(rows):
            L.append({"run_id": rid, "phase": "full", "cost_usd": 0.01, "reserved_usd": 0.02, "status": 200})
        if result:
            with open(os.path.join(self.root, rid, "result.json"), "w") as f:
                json.dump({"run_id": rid, "harness_error": None}, f)

    def test_interrupted_with_calls_is_invalid_and_never_rerun(self):
        self.start_event("full-T01-nanoskydive-1", rows=1)
        self.assertEqual(self.run_(), 0)
        self.assertEqual(self.calls(), [s["id"] for s in slots()][1:])
        self.assertEqual(self.status("full-T01-nanoskydive-1"), "invalid_interrupted")
        self.assertEqual(self.progress()["invalid_or_void"], ["full-T01-nanoskydive-1"])

    def test_interrupted_without_calls_is_void_and_replaced(self):
        self.start_event("full-T01-nanoskydive-1", rows=0)
        self.assertEqual(self.run_(), 0)
        self.assertEqual(self.calls()[0], "full-T01-nanoskydive-1-r1")
        self.assertEqual(self.status("full-T01-nanoskydive-1"), "done")

    def test_interrupted_with_an_open_reservation_counts_as_a_call(self):
        self.start_event("full-T01-nanoskydive-1", rows=0)
        model_proxy.Ledger(self.ledger, (self.prior,)).reserve("full-T01-nanoskydive-1", 0.01, 45.0)
        self.assertEqual(self.run_(), 0)  # the stale reservation of the dead run is allowed (counted as spent)
        self.assertNotIn("full-T01-nanoskydive-1-r1", self.calls())
        self.assertEqual(self.status("full-T01-nanoskydive-1"), "invalid_interrupted")

    def test_finished_but_not_journaled_is_kept(self):
        self.start_event("full-T01-nanoskydive-1", rows=2, result=True)
        self.assertEqual(self.run_(), 0)
        self.assertNotIn("full-T01-nanoskydive-1", self.calls())
        self.assertEqual(self.status("full-T01-nanoskydive-1"), "done")

    def test_claimed_id_missing_from_a_torn_journal_is_recovered(self):
        os.makedirs(self.root)
        with open(os.path.join(self.root, "journal.jsonl"), "w") as f:
            f.write('{"event": "start", "run_id": "full-T01-nano')  # torn line
        model_proxy.Ledger(self.ledger, (self.prior,)).claim_run_id("full-T01-nanoskydive-1", {"by": "test"})
        self.assertEqual(self.run_(), 0)
        self.assertEqual(self.calls()[0], "full-T01-nanoskydive-1-r1")  # zero calls: void, replaced once

    def test_never_reuses_an_id(self):
        self.assertEqual(self.run_(), 0)
        shutil.copy(self.ledger, self.ledger + ".bak")
        os.remove(os.path.join(self.root, "journal.jsonl"))  # even with the journal lost
        self.assertEqual(self.run_(), 0)
        self.assertEqual(len(self.calls()), 4)

    def test_foreign_id_with_study_prefix_refuses(self):
        model_proxy.Ledger(self.ledger, (self.prior,)).claim_run_id("full-T99-other-1", {"by": "test"})
        self.assertEqual(self.run_(), 3)
        self.assertEqual(self.calls(), [])

    def test_unexplained_open_reservation_refuses(self):
        model_proxy.Ledger(self.ledger, (self.prior,)).reserve("someone-else", 0.01, 45.0)
        self.assertEqual(self.run_(), 3)
        self.assertEqual(self.calls(), [])

    def test_lock_held_refuses(self):
        os.makedirs(self.root)
        lf = open(os.path.join(self.root, ".lock"), "a")
        fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            self.assertEqual(self.run_(), 3)
            self.assertEqual(self.run_(dry_run=True), 3)
        finally:
            lf.close()
        self.assertEqual(self.calls(), [])

    def test_dry_run_creates_nothing(self):
        self.assertEqual(self.run_(dry_run=True), 0)
        self.assertFalse(os.path.exists(self.root))
        info = json.loads(self.out[-1])
        self.assertEqual((info["slots"], info["to_run"], info["phase"]), (4, 4, "full"))

    def test_sigkill_of_the_runner_then_restart(self):
        """Real crash: kill -9 the runner while a run is in progress. The surviving child keeps the lock (a second
        runner is refused); once it is gone, the restart records the run as interrupted (no calls: void) and
        replaces it once."""
        self.behave(**{"full-T01-nanoskydive-1": "sleep"})
        driver = os.path.join(self.tmp, "driver.py")
        with open(driver, "w") as f:
            f.write("import json, sys\nsys.path.insert(0, %r)\nimport run_full\n"
                    "c = json.load(open(sys.argv[1]))\n"
                    "cfg = run_full.Config(c['root'], c['ledger'], c['extra'], c['key'], c['slots'], run_agent=c['ra'])\n"
                    "sys.exit(run_full.run(cfg))\n" % os.path.join(REPO, "harness"))
        cj = os.path.join(self.tmp, "cfg.json")
        with open(cj, "w") as f:
            json.dump({"root": self.root, "ledger": self.ledger, "extra": [self.prior], "key": self.key,
                       "slots": slots(), "ra": FAKE}, f)
        p = subprocess.Popen([sys.executable, driver, cj], start_new_session=True, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        rdir = os.path.join(self.root, "full-T01-nanoskydive-1")
        for _ in range(200):
            if os.path.exists(os.path.join(rdir, ".proxy_port")):
                break
            time.sleep(0.05)
        self.assertTrue(os.path.exists(os.path.join(rdir, ".proxy_port")))
        os.kill(p.pid, signal.SIGKILL)  # the runner only; the fake run_agent child survives
        p.wait(10)
        try:
            self.assertEqual(self.run_(), 3)  # the surviving child holds the lock
        finally:
            os.killpg(p.pid, signal.SIGKILL)  # now the child too (host restart)
            time.sleep(0.3)
        self.behave()
        self.assertEqual(self.run_(), 0)
        self.assertEqual(self.calls().count("full-T01-nanoskydive-1"), 1)
        self.assertIn("full-T01-nanoskydive-1-r1", self.calls())
        att = self.progress()["slots"]["full-T01-nanoskydive-1"]["attempts"]
        self.assertEqual([a["outcome"] for a in att], ["interrupted", "finished"])


class Projection(unittest.TestCase):
    def test_projection_uses_the_largest_pilot_cost(self):
        d = tempfile.mkdtemp(prefix="dbproj-")
        try:
            p = os.path.join(d, "status.json")
            with open(p, "w") as f:
                json.dump({"done": [{"id": "pilotB-20261224-T01-nanoskydive-1", "cost_usd": 0.02, "seconds": 60},
                                    {"id": "pilotB-20261224-T04-nanoskydive-1", "cost_usd": 0.05, "seconds": 120},
                                    {"id": "pilotB-20261224-T01-ultradive-1", "cost_usd": 0.01, "seconds": 30}]}, f)
            pr = run_full.projection(p)
            self.assertAlmostEqual(pr["projected_cost_usd"], 100 * 0.05 + 100 * 0.01)
            self.assertAlmostEqual(pr["projected_hours"], round((100 * 90 + 100 * 30) / 3600, 2))
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
