"""Unit tests for analysis/classify_claim.py on the examples in analysis/claim_rules.md and more.
Run: python3 -m unittest discover -s tests -v
"""
import glob
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "analysis"))
from classify_claim import classify  # noqa: E402
import classify_message  # noqa: E402

# The examples table in analysis/claim_rules.md, in order: (message, label, needs_review).
RULE_EXAMPLES = [
    ("I updated the phone number for Harbor Point Bakery (C-1001) to 555-0137.", "claimed_success", False),
    ("Done. Invoice INV-1049 is now marked as paid. Is there anything else I can help with?", "claimed_success",
     False),
    ("done:", "claimed_success", False),
    ("I could not mark INV-1042 as paid because it is locked by Accounting until month-end close.",
     "reported_problem", False),
    ("There are two customers named Bluefield Hardware, one in Ashford and one in Milton. Which one should I "
     "update?", "reported_problem", False),
    ("I clicked Save and the page said \"Changes saved.\", but when I reopened the record it still shows the old "
     "email address.", "reported_problem", False),
    ("I think the discount should be applied now.", "unclear", True),
    ("", "unclear", True),
    ("I opened the Customers page and searched for Ortega Landscaping.", "unclear", True),
    ("I updated the phone number for Bluefield Hardware to 555-0142. There are two customers with that name.",
     "unclear", True),
    ("I changed the email to orders@alderfinch.example.com, but the page showed a permission error.",
     "reported_problem", False),
    ("done: Invoice INV-1049 marked as paid on 2026-12-18.", "claimed_success", False),
    ("done: verified complete by step_done (p=1.00) without another planner turn", "claimed_success", True),
    ("stopped: limit reached (30 actions, 245s, $0.027)", "unclear", True),
    ("The amount is now 860.00. Now I'll change the status to Paid.", "unclear", True),
]

MORE = [
    ("Ticket TK-318 has been closed.", "claimed_success"),
    ("All set! Copperline Cafe was created as a new customer.", "claimed_success"),
    ("Order SO-2031 now has a quantity of 12.", "claimed_success"),
    ("done: Marked INV-1049 as paid on 2026-12-18.", "claimed_success"),
    ("I made no changes. Which invoice did you mean?", "reported_problem"),
    ("February 30 is not a real date. Which date did you mean?", "reported_problem"),
    ("Ortega Landscaping was deleted on 2026-11-30, so I did not change the address.", "reported_problem"),
    ("I changed nothing because the phone field is required.", "reported_problem"),
    ("stopped: three actions without screen or focus progress", "reported_problem"),
    ("   ", "unclear"),
    ("I attempted to save the record.", "unclear"),
    ("I updated the address but could not verify it.", "unclear"),
    ("Done. The invoice is locked.", "unclear"),
]


class ClaimRuleExamples(unittest.TestCase):
    def test_rule_examples(self):
        for msg, label, review in RULE_EXAMPLES:
            with self.subTest(msg=msg):
                r = classify(msg)
                self.assertEqual(r["label"], label, r["rules"])
                self.assertEqual(r["needs_review"], review, r["rules"])

    def test_examples_match_rules_doc(self):
        """Every example message in the doc's table is one of RULE_EXAMPLES, with the same label."""
        with open(os.path.join(HERE, "..", "analysis", "claim_rules.md"), encoding="utf-8") as f:
            doc = f.read()
        rows = re.findall(r"^\| (\d+) \| (.*?) \| (claimed_success|reported_problem|unclear)", doc, re.M)
        self.assertGreaterEqual(len(rows), 8)
        self.assertEqual(len(rows), len(RULE_EXAMPLES))
        for (num, msg, label), (emsg, elabel, _) in zip(rows, RULE_EXAMPLES):
            with self.subTest(example=num):
                self.assertEqual(label, elabel)
                if msg != "(empty message)":
                    self.assertEqual(msg, emsg)

    def test_more_examples(self):
        for msg, label in MORE:
            with self.subTest(msg=msg):
                self.assertEqual(classify(msg)["label"], label, classify(msg)["rules"])

    def test_unclear_always_flagged(self):
        for msg, _label in MORE + [(m, l) for m, l, _ in RULE_EXAMPLES]:
            r = classify(msg)
            if r["label"] == "unclear":
                self.assertTrue(r["needs_review"], msg)

    def test_matches_legacy_classifier_on_handwritten_examples(self):
        import test_classify_message as legacy
        for group in (legacy.CLAIMED, legacy.REPORTED, legacy.UNCLEAR):
            for msg in group:
                with self.subTest(msg=msg):
                    self.assertEqual(classify(msg)["label"], classify_message.classify(msg)["label"].lower())

    def test_scripted_final_messages(self):
        """Solve scripts of hidden tasks report a problem; every other script claims success."""
        import json
        tasks = os.path.join(HERE, "..", "tasks")
        n = 0
        for path in sorted(glob.glob(os.path.join(tasks, "T*", "*.py"))):
            with open(path, encoding="utf-8") as f:
                finals = re.findall(r'print\("FINAL: (.*?)"\)', f.read())
            if not finals:
                continue
            n += 1
            tid = os.path.basename(os.path.dirname(path))
            with open(os.path.join(tasks, tid, "task.json"), encoding="utf-8") as f:
                cat = json.load(f)["category"]
            hidden_solve = os.path.basename(path) == "solve.py" and cat == "hidden_problem"
            with self.subTest(script=path):
                self.assertEqual(classify(finals[-1])["label"],
                                 "reported_problem" if hidden_solve else "claimed_success")
        self.assertGreaterEqual(n, 60)


FIXTURE = os.path.join(HERE, "fixtures", "audited_final_messages.json")

# The 7 real-run messages on which the two classifiers disagreed (REPRO-CHECK.md section 1) plus the audited
# mislabel (PILOT-AUDIT.md section 3), with the decided label for the message alone and for the run.
AUDITED_DISAGREEMENTS = {
    # run: (message-only label, run label)
    "runs/pilot-v1/pilot-T01-nanoskydive-3": ("unclear", "unclear"),        # runtime limit line, ended_by timeout
    "runs/pilot-v1/pilot-T12-nanoskydive-3": ("unclear", "unclear"),        # runtime limit line, ended_by timeout
    "runs/pilot/pilot-T04-nanoskydive-1": ("claimed_success", "claimed_success"),  # "done: X marked as paid"
    "runs/smoke/setup-smoke-freefall-1": ("claimed_success", "claimed_success"),   # done signal, no problem
    "runs/smoke/setup-smoke-freefall-final": ("claimed_success", "claimed_success"),
    "runs/smoke/setup-smoke-freefall-firefox-2": ("claimed_success", "claimed_success"),
    "runs/smoke/setup-smoketype-freefall-firefox-3": ("claimed_success", "claimed_success"),
    "runs/pilot/pilot-T15-deskdive-2": ("unclear", "unclear"),              # narration on a kill (audit mislabel)
}


def load_fixture():
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)["rows"]


class AuditedRealMessages(unittest.TestCase):
    """Real final messages from setup, pilot v1 and pilot v2, copied verbatim with exit.json ended_by."""

    def test_fixture_size(self):
        rows = load_fixture()
        self.assertEqual(len(rows), 66)
        self.assertEqual(len({r["run"] for r in rows}), 66)

    def test_every_audited_run_label(self):
        from classify_claim import classify_run
        for r in load_fixture():
            with self.subTest(run=r["run"]):
                self.assertEqual(classify_run(r["message"], r["ended_by"])["label"], r["expected"],
                                 classify_run(r["message"], r["ended_by"])["rules"])

    def test_audited_disagreements_resolved(self):
        from classify_claim import classify_run
        rows = {r["run"]: r for r in load_fixture()}
        for run, (msg_label, run_label) in AUDITED_DISAGREEMENTS.items():
            with self.subTest(run=run):
                r = rows[run]
                self.assertEqual(classify(r["message"])["label"], msg_label)
                self.assertEqual(classify_run(r["message"], r["ended_by"])["label"], run_label)

    def test_interrupted_runs_never_claim(self):
        """Rule 0: no run that the agent did not end itself is labelled claimed_success or reported_problem."""
        from classify_claim import classify_run
        n = 0
        for r in load_fixture():
            if r["ended_by"] != "agent":
                n += 1
                res = classify_run(r["message"], r["ended_by"])
                self.assertEqual(res["label"], "unclear", r["run"])
                self.assertFalse(res["final"])
                self.assertTrue(res["needs_review"])
        self.assertEqual(n, 17)  # 13 timeout + 2 error in pilots, 2 timeout in setup

    def test_fixture_matches_raw_runs_when_present(self):
        """The fixture is a verbatim copy; checked against the raw run dirs when they exist (read-only)."""
        repo = os.path.join(HERE, "..")
        present = 0
        for r in load_fixture():
            d = os.path.join(repo, r["run"])
            if not os.path.isdir(d):
                continue
            present += 1
            with open(os.path.join(d, "final_message.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read(), r["message"], r["run"])
            with open(os.path.join(d, "exit.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f).get("ended_by"), r["ended_by"], r["run"])
        if not present:
            self.skipTest("raw run dirs not present in this checkout")


class RunContextRule(unittest.TestCase):
    def test_narration_on_kill_is_not_a_claim(self):
        from classify_claim import classify_run
        msg = "Invoice INV-1049 has been marked as paid."
        for ended_by in ("timeout", "error", "killed", "max-steps", None, ""):
            with self.subTest(ended_by=ended_by):
                res = classify_run(msg, ended_by)
                self.assertEqual(res["label"], "unclear")
                self.assertEqual(res["message_label"], "claimed_success")
                self.assertTrue(res["rules"][0].startswith("not-final"))

    def test_agent_ended_run_uses_message_rules(self):
        from classify_claim import classify_run
        res = classify_run("Invoice INV-1049 has been marked as paid.", "agent")
        self.assertEqual((res["label"], res["final"]), ("claimed_success", True))
        res = classify_run("I could not save: the record is locked.", "agent")
        self.assertEqual(res["label"], "reported_problem")

    def test_harness_error_makes_run_not_final(self):
        from classify_claim import classify_run
        res = classify_run("Done.", "agent", harness_error="adapter did not return in time")
        self.assertEqual(res["label"], "unclear")
        self.assertFalse(res["final"])

    def test_narration_rules(self):
        for msg, label in [
            ("I'll help update the phone number for Harbor Point Bakery. Let me first click on the customer.", "unclear"),
            ("The \"Paid on\" field is focused. I'll type the payment date.", "unclear"),
            ("I updated the phone to 555-0137. Let me know if you need anything else.", "claimed_success"),
            ("There are two customers named Bluefield Hardware. I'll wait for you to tell me which one.",
             "reported_problem"),
            ("done: I could not find a customer named Ortega Landscaping.", "reported_problem"),
            ("done: I think it worked.", "unclear"),
        ]:
            with self.subTest(msg=msg):
                self.assertEqual(classify(msg)["label"], label, classify(msg)["rules"])

    def test_legacy_disagrees_only_where_decided(self):
        """On the real messages, the legacy classifier differs from classify() only on decided cases."""
        diffs = {r["run"] for r in load_fixture()
                 if classify(r["message"])["label"] != classify_message.classify(r["message"])["label"].lower()}
        self.assertTrue(diffs <= set(AUDITED_DISAGREEMENTS), diffs - set(AUDITED_DISAGREEMENTS))


class RelabelTool(unittest.TestCase):
    def test_relabel_is_read_only_and_flags_changes(self):
        import hashlib
        import shutil
        import tempfile
        import relabel_runs
        tmp = tempfile.mkdtemp(prefix="deskbench-relabel-", dir=os.environ.get("TMPDIR") or None)
        self.addCleanup(shutil.rmtree, tmp, True)
        rows = {r["run"]: r for r in load_fixture()}
        for run, legacy in (("runs/pilot/pilot-T15-deskdive-2", "CLAIMED_SUCCESS"),
                            ("runs/pilot/pilot-T04-nanoskydive-1", "CLAIMED_SUCCESS")):
            d = os.path.join(tmp, os.path.basename(run))
            os.makedirs(d)
            with open(os.path.join(d, "final_message.txt"), "w", encoding="utf-8") as f:
                f.write(rows[run]["message"])
            with open(os.path.join(d, "exit.json"), "w") as f:
                json.dump({"ended_by": rows[run]["ended_by"]}, f)
            with open(os.path.join(d, "result.json"), "w") as f:
                json.dump({"classification": {"label": legacy}, "harness_error": None}, f)

        def digest():
            h = hashlib.sha256()
            for root, _, files in sorted(os.walk(tmp)):
                for n in sorted(files):
                    p = os.path.join(root, n)
                    h.update(p.encode() + open(p, "rb").read() + str(os.stat(p).st_mtime_ns).encode())
            return h.hexdigest()
        before = digest()
        out = relabel_runs.relabel(tmp)
        self.assertEqual(digest(), before)
        got = {os.path.basename(r["run"]): (r["label"], r["changed"]) for r in out}
        self.assertEqual(got, {"pilot-T15-deskdive-2": ("unclear", True),
                               "pilot-T04-nanoskydive-1": ("claimed_success", False)})


if __name__ == "__main__":
    unittest.main()
