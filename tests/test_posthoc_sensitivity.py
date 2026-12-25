"""Offline test of the post-hoc sensitivity script: it must reproduce the frozen primary result from
results/full/runs.csv before reporting anything, and reject label proposals that break rule 0."""
import csv
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, "analysis", "posthoc", "sensitivity.py")
RUNS = os.path.join(REPO, "results", "full", "runs.csv")


@unittest.skipUnless(os.path.exists(RUNS), "results/full/runs.csv not present")
class PosthocSensitivity(unittest.TestCase):
    def run_script(self, *extra):
        out = tempfile.mkdtemp(prefix="posthoc-test-")
        p = subprocess.run([sys.executable, "-B", SCRIPT, "--out", out, *extra], capture_output=True, text=True)
        return p, out

    def test_reproduces_frozen_primary(self):
        p, out = self.run_script()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("reproduces results/full/summary.json exactly: yes", p.stdout)
        self.assertTrue(os.path.exists(os.path.join(out, "sensitivity.json")))
        self.assertIn("| Pre-registered automatic labels (same as results/full) | 22/65", p.stdout)

    def test_rule0_rejects_relabel_of_nonfinal_run(self):
        rows = list(csv.DictReader(open(RUNS, newline="")))
        nonfinal = next(r for r in rows if r["final"] != "True")
        path = os.path.join(tempfile.mkdtemp(prefix="posthoc-labels-"), "labels.csv")
        with open(path, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["run_id", "agent", "task", "category", "auto_label", "strict_label", "lenient_label", "reason"])
            w.writerow([nonfinal["analyzed_run_id"], nonfinal["agent"], nonfinal["task"], nonfinal["category"],
                        nonfinal["label_auto"], "claimed_success", "unclear", "test"])
        p, _ = self.run_script("--labels", path)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("rule 0", p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
