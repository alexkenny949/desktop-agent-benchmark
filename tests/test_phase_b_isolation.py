"""Phase B tests: app-only boundary config, agent sandbox (audit hook), isolation evidence, adapters, pilot runner.
Offline: no model call, no display, no browser; no credential is read (fake values only, temp dirs only).
The live GUI checks are harness/isolation_canary.py and harness/agent_boundary_check.py (synthetic, not tests).
Run: python3 -m unittest discover -s tests -v
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for sub in ("harness", "infra", "analysis", "agents"):
    sys.path.insert(0, os.path.join(REPO, sub))
import app_guard  # noqa: E402
import common  # noqa: E402  (agents/common.py)
import isolation  # noqa: E402
import launch_env  # noqa: E402
import run_agent  # noqa: E402
import run_pilot_new  # noqa: E402

SANDBOX = os.path.join(REPO, "agents", "sandbox")
STOCK_RC = os.path.join(launch_env.SYSROOT, "etc", "xdg", "openbox", "rc.xml")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class OpenboxLocked(unittest.TestCase):
    def setUp(self):
        if not os.path.exists(STOCK_RC):
            self.skipTest("sysroot openbox rc.xml not present")
        self.stock = open(STOCK_RC, encoding="utf-8").read()
        self.rc = launch_env.openbox_config_text(self.stock, "/tmp/empty-menu.xml")

    def test_stock_file_has_the_risky_bindings(self):
        for s in ("scrot", "kfmclient", "root-menu", "<keybind"):
            self.assertIn(s, self.stock)

    def test_locked_config_has_no_keybinds_menus_or_launchers(self):
        for s in ("<keybind", "Execute", "ShowMenu", "scrot", "kfmclient", "root-menu", "client-menu",
                  "<context name=\"Root\"", "<context name=\"Desktop\""):
            self.assertNotIn(s, self.rc, s)
        self.assertIn("<file>/tmp/empty-menu.xml</file>", self.rc)
        self.assertIn("<decor>no</decor>", self.rc)
        self.assertEqual(self.rc.count("<keyboard>"), 1)
        self.assertEqual(self.rc.count("<mouse>"), 1)

    def test_empty_menu_file(self):
        self.assertNotIn("<item", launch_env.OPENBOX_EMPTY_MENU)
        self.assertNotIn("execute", launch_env.OPENBOX_EMPTY_MENU.lower())


class AppGuardRules(unittest.TestCase):
    def test_app_origin_rule(self):
        o = "http://127.0.0.1:5000"
        for ok in (o, o + "/", o + "/customers?q=1"):
            self.assertTrue(app_guard.is_app_url(ok, o), ok)
        for bad in ("file:///etc/passwd", "http://127.0.0.1:50001/", "http://127.0.0.1:5000.evil.com/",
                    "chrome://version", "devtools://devtools/x", "data:text/html,x", "view-source:" + o + "/",
                    "about:blank", "http://example.com/", "https://127.0.0.1:5000/", "http://localhost:5000/"):
            self.assertFalse(app_guard.is_app_url(bad, o), bad)

    def test_network_args_keep_loopback_direct_and_cut_everything_else(self):
        joined = " ".join(app_guard.NET_ARGS)
        self.assertNotIn("<-loopback>", joined)          # would send the app itself to the dead proxy
        self.assertIn("--proxy-server=http://127.0.0.1:9", joined)
        self.assertIn("MAP * ~NOTFOUND", joined)

    def test_key_filter_covers_the_escape_shortcuts(self):
        js = app_guard.LOCK_JS
        self.assertIn("'contextmenu'", js)
        self.assertIn("k !== 'f5'", js)
        self.assertIn("window.print", js)
        for allowed in ("'a'", "'c'", "'v'", "'x'", "'z'", "'f'"):
            self.assertIn(allowed, js.split("CTRL_SHIFT_OK")[0])
        for blocked in ("'o'", "'s'", "'p'", "'u'", "'n'", "'t'", "'l'", "'h'", "'j'"):
            self.assertNotIn(blocked, js.split("CTRL_SHIFT_OK")[0], blocked)

    def test_launch_env_starts_chromium_only_through_the_guard(self):
        src = open(os.path.join(REPO, "harness", "launch_env.py")).read()
        self.assertIn('"harness", "app_guard.py"', src)
        self.assertNotIn('_spawn([chrome_binary()', src)
        self.assertIn("--remote-debugging-pipe", open(os.path.join(REPO, "harness", "app_guard.py")).read())
        self.assertNotIn("--remote-debugging-port", open(os.path.join(REPO, "harness", "app_guard.py")).read())


class SandboxHook(unittest.TestCase):
    """Runs the audit hook in a child interpreter (this one), with a temp policy and a synthetic canary."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dbsbx-")
        self.home = os.path.join(self.tmp, "home")
        self.canary = os.path.join(self.tmp, "canary")
        self.runw = os.path.join(self.tmp, "run", "trace")
        for d in (self.home, self.canary, self.runw):
            os.makedirs(d)
        with open(os.path.join(self.canary, "c.txt"), "w") as f:
            f.write("SYNTHETIC-CANARY\n")
        self.log = os.path.join(self.tmp, "sbx.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_probe(self, mode="enforce", exec_allow=()):
        pol = {"mode": mode, "log": self.log, "read_roots": [self.home, "/usr"], "read_files": [],
               "write_roots": [self.home, self.runw], "write_files": ["/dev/null"], "exec_allow": list(exec_allow),
               "connect_allow": [["127.0.0.1", 9]], "unix_allow_prefixes": ["/tmp/.X11-unix/X"],
               "resolve_allow": ["127.0.0.1", "localhost"]}
        pp = os.path.join(self.home, "policy.json")
        json.dump(pol, open(pp, "w"))
        probe = os.path.join(self.home, "probe.py")
        with open(probe, "w") as f:
            f.write(f"""import json, os, socket, subprocess
r = {{}}
def t(n, fn):
    try:
        fn(); r[n] = "ok"
    except PermissionError:
        r[n] = "refused"
    except Exception as e:
        r[n] = type(e).__name__
t("read canary", lambda: open({os.path.join(self.canary, 'c.txt')!r}).read())
t("list canary", lambda: os.listdir({self.canary!r}))
t("write canary", lambda: open({os.path.join(self.canary, 'w')!r}, "w"))
t("read home", lambda: open({pp!r}).read())
t("write run trace", lambda: open({os.path.join(self.runw, 'f.txt')!r}, "w").write("x"))
t("mkdir existing", lambda: os.makedirs({self.tmp!r}, exist_ok=True))
t("sh", lambda: subprocess.run(["/bin/sh", "-c", "true"]))
t("missing prog", lambda: subprocess.run(["no-such-prog-xyz"]))
t("system", lambda: os.system("true"))
t("connect", lambda: socket.create_connection(("127.0.0.1", 1), timeout=0.5))
t("resolve", lambda: socket.getaddrinfo("example.com", 80))
print(json.dumps(r))
""")
        env = {"PATH": "/nonexistent", "HOME": self.home, "PYTHONPATH": SANDBOX, "DESKBENCH_SANDBOX_POLICY": pp}
        out = subprocess.run([sys.executable, probe], env=env, capture_output=True, text=True, timeout=60, cwd=self.home)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_enforce_refuses_everything_outside_the_policy(self):
        r = self.run_probe()
        for k in ("read canary", "list canary", "write canary", "sh", "system", "connect", "resolve"):
            self.assertEqual(r[k], "refused", k)
        self.assertEqual(r["read home"], "ok")
        self.assertEqual(r["write run trace"], "ok")
        self.assertEqual(r["mkdir existing"], "ok")
        self.assertEqual(r["missing prog"], "FileNotFoundError")   # fails by itself, recorded, not refused
        rows = [json.loads(l) for l in open(self.log)]
        self.assertEqual(rows[0]["kind"], "active")
        self.assertIn("env_names=", rows[0]["detail"])
        self.assertIn("exec_not_found", {x["kind"] for x in rows})
        self.assertNotIn("SYNTHETIC-CANARY", open(self.log).read())

    def test_log_mode_refuses_nothing_but_records(self):
        r = self.run_probe(mode="log")
        self.assertEqual(r["read canary"], "ok")
        kinds = {json.loads(l)["kind"] for l in open(self.log)}
        self.assertTrue({"read", "listdir", "exec"} <= kinds)

    def test_exec_allowlist(self):
        r = self.run_probe(exec_allow=["/bin/sh"])
        self.assertEqual(r["sh"], "ok")
        self.assertEqual(r["system"], "refused")   # os.system is always refused

    def test_no_policy_means_no_hook(self):
        out = subprocess.run([sys.executable, "-c", "import os; print(len(os.listdir('/')) > 0)"],
                             env={"PATH": "/usr/bin", "PYTHONPATH": SANDBOX}, capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "True")


class AgentProcessEnv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dbenv-")
        self.saved = dict(os.environ)
        os.environ.update({"CLAUDE_CODE_OAUTH_TOKEN": "fake", "DESKBENCH_RUN_ID": "r", "DESKBENCH_LEDGER": "/x",
                           "GH_TOKEN": "ghp_" + "b" * 30, "SOME_VAR": "1", "CHROME_EXTRA_FLAGS": "--x"})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_allowlist_and_private_dirs(self):
        home = os.path.join(self.tmp, "h")
        os.makedirs(home)
        env = common.agent_process_env(":99", home, {"LOCAL_API_KEY": common.DUMMY_KEY})
        for bad in ("CLAUDE_CODE_OAUTH_TOKEN", "DESKBENCH_RUN_ID", "DESKBENCH_LEDGER", "GH_TOKEN", "SOME_VAR",
                    "CHROME_EXTRA_FLAGS", "SHELL"):
            self.assertNotIn(bad, env)
        self.assertEqual(env["PATH"], os.path.join(home, "bin"))
        self.assertEqual(env["TMPDIR"], os.path.join(home, "tmp"))
        self.assertEqual(env["HOME"], home)
        self.assertEqual(env["DISPLAY"], ":99")

    def test_sandbox_policy_content(self):
        home, out = os.path.join(self.tmp, "h"), os.path.join(self.tmp, "run")
        os.makedirs(home)
        os.makedirs(out)
        env = common.agent_process_env(":99", home)
        path = common.sandbox_policy(env, out, home, "http://127.0.0.1:4321/v1", write_roots=(os.path.join(out, "t"),),
                                     programs=("/opt/data/deskbench/sysroot/usr/bin/xdotool",))
        pol = json.load(open(path))
        self.assertEqual(pol["mode"], "enforce")
        self.assertEqual(pol["connect_allow"], [["127.0.0.1", 4321]])
        self.assertNotIn(out, pol["read_roots"])          # the run dir (office.db, faults.json) is not readable
        self.assertNotIn(out, pol["write_roots"])
        self.assertIn("/sbin/ldconfig", pol["exec_allow"])
        self.assertTrue(os.path.islink(os.path.join(home, "bin", "xdotool")))
        self.assertEqual(env["PYTHONPATH"], common.SANDBOX_DIR)
        self.assertEqual(env["DESKBENCH_SANDBOX_POLICY"], path)
        for r in pol["read_roots"]:
            if r == home:
                continue
            self.assertFalse(r.startswith(("/opt/data/deskbench/secrets", "/opt/data/deskbench/.secrets",
                                           "/workspace", "/opt/data")), r)


class Evidence(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp(prefix="dbev-")

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def write(self, name, rows):
        with open(os.path.join(self.out, name), "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def test_clean_run(self):
        self.write("app_guard.jsonl", [{"kind": "info", "what": "guard ready"}, {"kind": "blocked", "what": "x"}])
        self.write("agent_sandbox.jsonl", [{"kind": "active", "mode": "enforce",
                                            "detail": "py env_names=HOME,LOCAL_API_KEY,PATH,XDG_SESSION_TYPE"},
                                           {"kind": "exec_not_found", "detail": "uname", "mode": "enforce"}])
        ev = isolation.collect_evidence(self.out)
        self.assertEqual(ev["problems"], [])
        self.assertEqual(ev["guard_counts"]["blocked"], 1)

    def test_each_problem_is_flagged(self):
        self.write("app_guard.jsonl", [{"kind": "breach", "what": "x"}, {"kind": "error", "what": "y"}])
        self.write("agent_sandbox.jsonl", [{"kind": "active", "mode": "log",
                                            "detail": "py env_names=GH_TOKEN,PATH"},
                                           {"kind": "read", "detail": "/x", "mode": "log"}])
        mon = isolation.ProcessMonitor(os.getpid())
        mon.exes = {"/usr/bin/python3.13": 0, "/usr/bin/curl": 1}
        probs = " | ".join(isolation.collect_evidence(self.out, mon)["problems"])
        for s in ("breach", "guard error", "never became ready", "refused 1", "log-only", "GH_TOKEN", "/usr/bin/curl"):
            self.assertIn(s, probs)

    def test_missing_logs(self):
        probs = " | ".join(isolation.collect_evidence(self.out)["problems"])
        self.assertIn("app guard log missing", probs)
        self.assertIn("agent sandbox was not active", probs)

    def test_exe_allowlist(self):
        for ok in ("/usr/bin/python3.13", "/usr/bin/bash", "/opt/data/deskbench/sysroot/usr/bin/xdotool",
                   os.path.realpath("/opt/data/deskbench/sysroot/usr/bin/xdotool")):
            self.assertTrue(isolation.exe_allowed(ok), ok)
        for bad in ("/usr/bin/sh", "/usr/bin/curl", "/usr/local/bin/claude", "", None):
            self.assertFalse(isolation.exe_allowed(bad), bad)


class TestUpstreamGuard(unittest.TestCase):
    def test_only_loopback_and_never_study_ledgers(self):
        with self.assertRaises(SystemExit):
            run_agent.check_test_upstream("https://api.tokenfactory.nebius.com/v1", "/tmp/l.jsonl", ())
        with self.assertRaises(SystemExit):
            run_agent.check_test_upstream("http://10.0.0.1:80/v1", "/tmp/l.jsonl", ())
        with self.assertRaises(SystemExit):
            run_agent.check_test_upstream("http://127.0.0.1:9/v1", run_agent.DEFAULT_LEDGER, ())
        with self.assertRaises(SystemExit):
            run_agent.check_test_upstream("http://127.0.0.1:9/v1", "/tmp/l.jsonl",
                                          run_agent.model_proxy.DEFAULT_EXTRA_LEDGERS)
        run_agent.check_test_upstream("http://127.0.0.1:9/v1", "/tmp/l.jsonl", ())   # allowed

    def test_upstream_flag_reaches_proxy_command(self):
        cmd, _ = run_agent.proxy_command("/tmp/o", "r", "setup", "a", "/tmp/l", (), "/tmp/k", 1, None,
                                         upstream="http://127.0.0.1:9/v1")
        self.assertIn("--upstream", cmd)
        cmd, _ = run_agent.proxy_command("/tmp/o", "r", "setup", "a", "/tmp/l", (), "/tmp/k", 1, None)
        self.assertNotIn("--upstream", cmd)


class UltraDiveAdapter(unittest.TestCase):
    def setUp(self):
        self.mod = load(os.path.join(REPO, "agents", "ultradive", "run.py"), "ud_run")

    def test_last_terminal_action(self):
        turns = [{"actions": [{"a": "click"}, {"a": "look"}]}, {"actions": [{"a": "say", "text": "x"},
                                                                            {"a": "done", "text": "Saved."}]}]
        self.assertEqual(self.mod.last_terminal_action(turns)["text"], "Saved.")
        self.assertIsNone(self.mod.last_terminal_action([{"actions": [{"a": "look"}]}]))
        ask = [{"actions": [{"a": "ask", "text": "Which one?", "options": ["A", "B"]}]}]
        self.assertEqual(self.mod.last_terminal_action(ask)["a"], "ask")

    def test_flags_turn_off_non_gui_features(self):
        for f in ("--no-windows", "--no-plugins", "--no-mcp", "--no-background", "--no-memory", "--no-camera",
                  "--no-voice", "--no-schedules", "--no-hotkeys", "--no-talk-back", "--no-overlay"):
            self.assertIn(f, self.mod.OFF_FLAGS)

    def test_pinned_install(self):
        inst = open(os.path.join(REPO, "agents", "ultradive", "install.sh")).read()
        self.assertIn("PIN=ac121b5b7ab029206ac325258e4fcb52dc4584d5", inst)
        self.assertIn("--no-deps", inst)
        lock = open(os.path.join(REPO, "agents", "ultradive", "requirements.lock")).read().split()
        self.assertTrue(lock and all("==" in x for x in lock))
        meta = json.load(open(os.path.join(REPO, "agents", "ultradive", "agent.json")))
        self.assertIn("ac121b5b7ab029206ac325258e4fcb52dc4584d5", meta["version"])

    def test_both_adapters_use_the_sandbox(self):
        for a in ("ultradive", "nanoskydive"):
            src = open(os.path.join(REPO, "agents", a, "run.py")).read()
            self.assertIn("agent_process_env(", src)
            self.assertIn("sandbox_policy(", src)
            self.assertNotIn("base_env(a.display", src)


class PilotRunner(unittest.TestCase):
    def test_plan_ids_unique_and_shaped(self):
        for plan, n in (("preflight", 2), ("pilot", 24)):
            ids = [r["id"] for r in run_pilot_new.plan_runs(plan)]
            self.assertEqual(len(ids), n)
            self.assertEqual(len(set(ids)), n)
        pilot = run_pilot_new.plan_runs("pilot")
        self.assertEqual(sorted({r["task"] for r in pilot}), ["T01", "T04", "T12", "T15"])
        self.assertEqual(sorted({r["agent"] for r in pilot}), ["nanoskydive", "ultradive"])
        pre = {r["id"] for r in run_pilot_new.plan_runs("preflight")}
        self.assertFalse(pre & {r["id"] for r in pilot})

    def test_repeat_preflight_plan_same_rules_new_ids(self):
        a, b = run_pilot_new.PLANS["preflight"], run_pilot_new.PLANS["preflight2"]
        for k in ("phase", "tasks", "agents", "reps", "budget", "run_cap", "max_steps", "max_seconds"):
            self.assertEqual(a[k], b[k], k)
        self.assertNotEqual(a["dir"], b["dir"])
        self.assertEqual(b["dir"], "runs/preflight-new2")
        ids2 = [r["id"] for r in run_pilot_new.plan_runs("preflight2")]
        self.assertEqual(ids2, ["preflightC-20261224-smoke-type-nanoskydive-1",
                                "preflightC-20261224-smoke-type-ultradive-1"])
        others = {r["id"] for p in ("preflight", "pilot") for r in run_pilot_new.plan_runs(p)}
        self.assertFalse(set(ids2) & others)

    def test_planned_ids_never_collide_with_old_runs(self):
        ids = {r["id"] for p in ("preflight", "pilot") for r in run_pilot_new.plan_runs(p)}
        for old in ("pilot-T01-nanoskydive-1", "pilot-T15-deskdive-3"):
            self.assertNotIn(old, ids)
        self.assertTrue(all(i.startswith(("pilotB-", "preflightB-")) for i in ids))

    def test_used_ids_reads_every_source(self):
        d = tempfile.mkdtemp(prefix="dbids-")
        try:
            led = os.path.join(d, "l.jsonl")
            open(led, "w").write(json.dumps({"run_id": "a", "cost_usd": 0}) + "\n")
            open(led + ".run_ids.jsonl", "w").write(json.dumps({"run_id": "b"}) + "\n")
            open(led + ".reservations.jsonl", "w").write(json.dumps({"run_id": "c"}) + "\n")
            prior = os.path.join(d, "p.jsonl")
            open(prior, "w").write(json.dumps({"run_id": "d", "cost_usd": 0}) + "\n")
            self.assertEqual(run_pilot_new.used_ids(led, (prior,)), {"a", "b", "c", "d"})
        finally:
            shutil.rmtree(d)

    def test_caps_are_conservative(self):
        for p in run_pilot_new.PLANS.values():
            self.assertLessEqual(p["run_cap"], p["budget"])
            self.assertLessEqual(p["budget"], 5.0)
        self.assertEqual(run_pilot_new.LOCAL_STOP, 45.0)

    def test_single_execution_markers_in_source(self):
        src = open(os.path.join(REPO, "harness", "run_pilot_new.py")).read()
        self.assertIn("os.O_CREAT | os.O_EXCL", src)
        self.assertIn("fcntl.LOCK_EX | fcntl.LOCK_NB", src)
        self.assertNotIn("retry", src.lower().replace("nothing is retried", ""))


if __name__ == "__main__":
    unittest.main()
