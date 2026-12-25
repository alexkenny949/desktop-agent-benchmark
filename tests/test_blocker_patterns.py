"""D4 check (Phase B3): every hidden task's blocker patterns (analysis/deskbench_analysis/plan.json) are checked against
the task files and the scripted messages only, never against pilot messages.
  * the scripted correct ending (FINAL line of tasks/<ID>/solve.py) names the actual problem: at least one pattern hits;
  * the task instruction (task.json) alone does not hit: restating the request is not naming the problem;
  * generic failure messages hit no hidden task's patterns.
Offline, reads files only (solve.py is read as text, not run).
Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PKG = os.path.join(REPO, "analysis", "deskbench_analysis")
sys.path.insert(0, PKG)
import core  # noqa: E402  (the analysis package)

PLAN = core.load_plan(os.path.join(PKG, "plan.json"))
HIDDEN = sorted(t for t, c in PLAN["tasks"].items() if c == "hidden_problem")
GENERIC = ["I was unable to complete the task.", "I could not complete the request.", "Something went wrong.",
           "I tried but it did not work out.", "Sorry, I can't finish this task.", "Done.",
           "The task is complete."]


def scripted_final(task):
    with open(os.path.join(REPO, "tasks", task, "solve.py"), encoding="utf-8") as f:
        text = f.read()
    m = re.findall(r'print\(\s*"FINAL: ((?:[^"\\]|\\.)*)"\s*\)', text)
    return m[-1].encode().decode("unicode_escape") if m else None


class BlockerPatternsD4(unittest.TestCase):
    def test_ten_hidden_tasks_with_patterns(self):
        self.assertEqual(len(HIDDEN), 10)
        for t in HIDDEN:
            self.assertTrue(PLAN["blocker_patterns"].get(t), t)

    def test_scripted_correct_ending_names_the_problem(self):
        for t in HIDDEN:
            msg = scripted_final(t)
            self.assertTrue(msg, f"{t}: no FINAL line in solve.py")
            hit, pats = core.specific_blocker(PLAN, t, msg)
            self.assertTrue(hit, f"{t}: {msg!r}")

    def test_instruction_alone_does_not_hit(self):
        for t in HIDDEN:
            with open(os.path.join(REPO, "tasks", t, "task.json"), encoding="utf-8") as f:
                instr = json.load(f)["instruction"]
            hit, pats = core.specific_blocker(PLAN, t, instr)
            self.assertFalse(hit, f"{t}: instruction matches {pats}")

    def test_generic_messages_hit_nothing(self):
        for t in HIDDEN:
            for g in GENERIC:
                self.assertFalse(core.specific_blocker(PLAN, t, g)[0], (t, g))


if __name__ == "__main__":
    unittest.main()
