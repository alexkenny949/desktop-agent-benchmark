#!/usr/bin/env python3
"""OFFLINE TEST FIXTURE, NOT EVIDENCE: stands in for harness/run_agent.py in tests/test_run_full.py.
No display, no browser, no agent, no model call. Behaviour per run id comes from the JSON file named by
$FAKE_RUN_AGENT_SCRIPT ({run_id: behaviour}); every call is logged to $FAKE_RUN_AGENT_LOG.

behaviours: ok (default), herr0 (harness error, no call), herr (harness error after 2 calls), noresult (2 calls, exits
1 without result.json), open (leaves an open reservation), costly (one call above the run cap), sleep (claims the id,
creates the dir and a .proxy_port, then sleeps 60 s)
"""
import argparse
import json
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "infra"))
import model_proxy  # noqa: E402

ap = argparse.ArgumentParser()
for k in ("--agent", "--task", "--run-id", "--phase", "--outdir", "--key-file", "--ledger", "--cap", "--run-cap",
          "--max-steps", "--max-seconds"):
    ap.add_argument(k, required=True)
ap.add_argument("--extra-ledger", action="append", default=[])
ap.add_argument("--no-extra-ledger", action="store_true")
a = ap.parse_args()
with open(os.environ["FAKE_RUN_AGENT_LOG"], "a") as f:
    f.write(json.dumps(vars(a)) + "\n")
script = {}
if os.environ.get("FAKE_RUN_AGENT_SCRIPT") and os.path.exists(os.environ["FAKE_RUN_AGENT_SCRIPT"]):
    script = json.load(open(os.environ["FAKE_RUN_AGENT_SCRIPT"]))
how = script.get(a.run_id, "ok")
L = model_proxy.Ledger(a.ledger, tuple(a.extra_ledger))
L.claim_run_id(a.run_id, {"by": "fake_run_agent"})
os.mkdir(a.outdir)


def row(cost):
    L.append({"run_id": a.run_id, "phase": a.phase, "agent": a.agent, "cost_usd": cost, "reserved_usd": cost * 2,
              "status": 200, "usage_source": "upstream"})


def result(herr, calls):
    with open(os.path.join(a.outdir, "result.json"), "w") as f:
        json.dump({"run_id": a.run_id, "phase": a.phase, "harness_error": herr, "cost": {"calls": calls}}, f)


if how == "ok":
    row(0.01)
    row(0.01)
    result(None, 2)
elif how == "herr0":
    result("isolation: synthetic", 0)
elif how == "herr":
    row(0.01)
    row(0.01)
    result("isolation: synthetic", 2)
elif how == "noresult":
    row(0.01)
    row(0.01)
    sys.exit(1)
elif how == "open":
    row(0.01)
    L.reserve(a.run_id, 0.01, 45.0)
    result(None, 1)
elif how == "costly":
    row(float(a.run_cap) + 0.05)
    result(None, 1)
elif how == "sleep":
    with open(os.path.join(a.outdir, ".proxy_port"), "w") as f:
        f.write("1")  # port 1: nothing listens there
    time.sleep(60)
    result(None, 0)
