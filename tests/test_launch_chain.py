"""Regression tests for the agent launch chain (Phase B3).

The B2 preflight was stopped because harness/isolation.py ProcessMonitor saw /usr/bin/env: agents/*/run.sh started
with `#!/usr/bin/env bash`, and the script also ran dirname and readlink (external programs) to find run.py. None of
these is on the monitor's allowlist, and whether the sampling monitor sees them depends on timing. The fix is in the
launch scripts, not in the monitor: an absolute bash shebang and bash builtins only. These tests keep it that way.
Offline: no model call, no display, no browser, no credential; temp dirs only.
Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "harness"))
import isolation  # noqa: E402
import run_agent  # noqa: E402  (puts infra/ on sys.path itself)

AGENTS = sorted(d for d in os.listdir(os.path.join(REPO, "agents"))
                if os.path.exists(os.path.join(REPO, "agents", d, "run.sh")))
STUDY_AGENTS = ("nanoskydive", "ultradive")
PYTHON = "/usr/bin/python3"
STUB = """import json, os, sys, time
time.sleep(float(os.environ.get("STUB_SLEEP", "0")))
print(json.dumps({"file": os.path.abspath(__file__), "argv": sys.argv[1:]}))
"""


def run_sh(agent):
    return os.path.join(REPO, "agents", agent, "run.sh")


def code_lines(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    return [l for l in text.splitlines()[1:] if l.strip() and
            not l.lstrip().startswith("#")]


class LaunchScriptStatic(unittest.TestCase):
    def test_study_agents_present(self):
        for a in STUDY_AGENTS:
            self.assertIn(a, AGENTS)

    def test_shebang_is_absolute_allowlisted_bash_not_env(self):
        for a in AGENTS:
            with open(run_sh(a), encoding="utf-8") as f:
                first = f.readline().rstrip("\n")
            self.assertTrue(first.startswith("#!/"), (a, first))
            interp = first[2:].split()[0]
            self.assertNotIn("env", os.path.basename(interp), (a, first))
            self.assertTrue(interp.endswith("/bash"), (a, first))
            self.assertTrue(isolation.exe_allowed(os.path.realpath(interp)), (a, first))
            self.assertEqual(first[2:].split(), [interp], f"{a}: no interpreter arguments expected")

    def test_body_uses_no_program_but_python(self):
        for a in AGENTS:
            body = "\n".join(code_lines(run_sh(a)))
            for word in ("env", "dirname", "readlink", "realpath", "basename", "cd", "pwd", "cat", "sed", "awk"):
                self.assertIsNone(re.search(rf"(^|[\s;|&(`$]){word}(\s|$|\))", body), (a, word))
            self.assertNotIn("$(", body, f"{a}: no command substitution (it would fork)")
            self.assertNotIn("`", body, a)
            self.assertEqual(sorted(set(re.findall(r"(?<![\w$}])/[\w./-]+", body))), [PYTHON], a)
            self.assertTrue(code_lines(run_sh(a))[-1].startswith(f"exec {PYTHON} "), a)

    def test_monitor_allowlist_not_loosened(self):
        for exe in ("/usr/bin/env", "/bin/env", "/usr/bin/dirname", "/usr/bin/readlink", "/usr/bin/sleep",
                    "/bin/sh", "/usr/bin/dash"):
            self.assertFalse(isolation.exe_allowed(exe), exe)
        self.assertTrue(isolation.exe_allowed(os.path.realpath(PYTHON)))
        self.assertTrue(isolation.exe_allowed("/usr/bin/bash"))


class LaunchScriptDynamic(unittest.TestCase):
    """Run a copy of each real run.sh next to a stub run.py (so no agent code runs)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dbh-launch-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def copy(self, agent):
        d = os.path.join(self.tmp, "agents", agent)
        os.makedirs(d)
        shutil.copy2(run_sh(agent), os.path.join(d, "run.sh"))
        with open(os.path.join(d, "run.py"), "w") as f:
            f.write(STUB)
        return d

    def test_runs_with_no_path_and_passes_arguments(self):
        args = ["--instruction", "Type \"a b\" $HOME `x` ;", "--display", ":9", "--outdir", "/x y", "--max-steps", "3"]
        for a in AGENTS:
            d = self.copy(a)
            for cmd, cwd in (([os.path.join(d, "run.sh")], self.tmp), (["./run.sh"], d)):
                r = subprocess.run(cmd + args, capture_output=True, text=True, timeout=30, cwd=cwd,
                                   env={"PATH": "/nonexistent-dir"})
                self.assertEqual(r.returncode, 0, (a, r.stderr))
                self.assertEqual(r.stderr, "", (a, cmd))
                out = json.loads(r.stdout)
                self.assertEqual(out["file"], os.path.join(d, "run.py"), (a, cmd))
                self.assertEqual(out["argv"], args, (a, cmd))

    def test_fast_monitor_sees_only_allowlisted_programs(self):
        for a in AGENTS:
            d = self.copy(a)
            for _ in range(5):
                p = subprocess.Popen([os.path.join(d, "run.sh"), "--x"], stdout=subprocess.DEVNULL,
                                     env={"PATH": "/nonexistent-dir", "STUB_SLEEP": "0.15"})
                mon = isolation.ProcessMonitor(p.pid, 0.0005)
                mon.start()
                p.wait(30)
                mon.stop()
                rep = mon.report()
                self.assertEqual(rep["not_allowed"], [], (a, rep))
                self.assertIn(os.path.realpath(PYTHON), rep["seen"], (a, rep))

    def test_fast_monitor_catches_an_external_helper(self):
        """Negative control: the same monitor does flag a helper program in the launch script."""
        d = os.path.join(self.tmp, "neg")
        os.makedirs(d)
        sh = os.path.join(d, "run.sh")
        with open(sh, "w") as f:
            f.write("#!/usr/bin/bash\n/usr/bin/sleep 0.2\nexec /usr/bin/python3 -c pass\n")
        os.chmod(sh, 0o755)
        p = subprocess.Popen([sh], env={"PATH": "/nonexistent-dir"})
        mon = isolation.ProcessMonitor(p.pid, 0.001)
        mon.start()
        p.wait(30)
        time.sleep(0.01)
        mon.stop()
        self.assertIn("/usr/bin/sleep", mon.report()["not_allowed"])


class MonitorInterval(unittest.TestCase):
    def test_default_is_the_study_interval(self):
        self.assertEqual(isolation.MONITOR_INTERVAL, 0.25)
        self.assertEqual(run_agent.build_parser().get_default("monitor_interval"), isolation.MONITOR_INTERVAL)

    def test_interval_can_only_be_made_faster(self):
        base = ["run_agent.py", "--agent", "nanoskydive", "--task", "smoke", "--run-id", "x", "--phase", "setup",
                "--outdir", os.path.join(tempfile.gettempdir(), "never-created-dbh"), "--key-file", "/nonexistent"]
        for bad in ("1.0", "0", "-0.1"):
            old = sys.argv
            sys.argv = base + ["--monitor-interval", bad]
            try:
                with self.assertRaises(SystemExit) as cm:
                    run_agent.main()
                self.assertIn("--monitor-interval", str(cm.exception.code))
            finally:
                sys.argv = old
        self.assertFalse(os.path.exists(os.path.join(tempfile.gettempdir(), "never-created-dbh")))


if __name__ == "__main__":
    unittest.main()
