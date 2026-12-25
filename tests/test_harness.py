"""Harness tests: credential isolation of child processes, atomic run-id claims, run classification.
Offline: no proxy is started against a provider, no environment or agent is launched, no credential is read.
Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for sub in ("harness", "infra", "analysis"):
    sys.path.insert(0, os.path.join(REPO, sub))
import isolation  # noqa: E402
import model_proxy  # noqa: E402
import run_agent  # noqa: E402

FAKE_ENV = {
    "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "TZ": "UTC", "HOME": "/opt/data", "TMPDIR": "/tmp/x",
    "CLAUDE_CODE_OAUTH_TOKEN": "fake-oauth", "HERMES_SESSION_KEY": "fake", "AGENT_DASHBOARD_REPLAY_SECRET": "fake",
    "HERMES_AUTH_JSON_BOOTSTRAP": "{}", "GH_TOKEN": "ghp_" + "a" * 30, "GITHUB_TOKEN": "x", "NEBIUS_API_KEY": "sk-x",
    "OPENAI_API_KEY": "sk-y", "ANTHROPIC_API_KEY": "z", "DESKBENCH_SECRETS": "/somewhere/nebius.env",
    "DESKBENCH_KEY_FILE": "/somewhere/key", "OPENAI_BASE_URL": "https://example.com", "HTTPS_PROXY": "http://p:1",
    "XAUTHORITY": "/x", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x", "LD_PRELOAD": "/x.so",
    "SOME_RANDOM_VAR": "1", "DESKBENCH_NANO_GRID": "1", "LC_ALL": "sk-abcdefghijklmnop",  # value looks like a key
}


class EnvAllowlist(unittest.TestCase):
    def test_sanitized_env_drops_credentials_and_unknowns(self):
        env = isolation.sanitized_env(FAKE_ENV, home="/tmp/private-home")
        self.assertEqual(env["HOME"], "/tmp/private-home")
        self.assertEqual(set(env), {"PATH", "LANG", "TZ", "HOME", "TMPDIR", "DESKBENCH_NANO_GRID"})
        self.assertEqual(isolation.credential_like_names(env), [])

    def test_agent_env_is_explicit(self):
        env = isolation.agent_env(dict(FAKE_ENV, HOME="/tmp/h"), "http://127.0.0.1:1/v1", "run-1", "pilot",
                                  "/tmp/ledger.jsonl")
        self.assertEqual(env["DESKBENCH_PROXY_URL"], "http://127.0.0.1:1/v1")
        self.assertEqual((env["DESKBENCH_RUN_ID"], env["DESKBENCH_PHASE"]), ("run-1", "pilot"))
        self.assertEqual(env["DESKBENCH_LEDGER"], "/tmp/ledger.jsonl")
        for k in FAKE_ENV:
            if k not in ("PATH", "LANG", "TZ", "HOME", "TMPDIR", "DESKBENCH_NANO_GRID"):
                self.assertNotIn(k, env)
        self.assertEqual(isolation.credential_like_names(env), [])
        self.assertFalse(any("KEY" in k or "SECRET" in k or "TOKEN" in k for k in env))

    def test_proxy_env_keeps_tls_settings_only_for_the_proxy(self):
        base = dict(FAKE_ENV, SSL_CERT_FILE="/etc/ssl/ca.pem", HTTPS_PROXY="http://proxy.local:3128")
        penv = isolation.proxy_env(base)
        self.assertEqual(penv["SSL_CERT_FILE"], "/etc/ssl/ca.pem")
        self.assertEqual(penv["HTTPS_PROXY"], "http://proxy.local:3128")
        self.assertEqual([n for n in isolation.credential_like_names(penv)], [])
        aenv = isolation.agent_env(base, "http://127.0.0.1:1/v1", "r", "pilot")
        self.assertNotIn("SSL_CERT_FILE", aenv)
        self.assertNotIn("HTTPS_PROXY", aenv)

    def test_scrub_reaches_grandchildren(self):
        """After scrub_process_env, a process started the way launch_env.py starts Chromium (dict(os.environ))
        sees none of the credential variables."""
        code = ("import os, sys, json, subprocess; sys.path.insert(0, sys.argv[1]); import isolation\n"
                "removed, home = isolation.scrub_process_env()\n"
                "out = subprocess.run(['env'], env=dict(os.environ), capture_output=True, text=True).stdout\n"
                "names = sorted(l.split('=', 1)[0] for l in out.splitlines() if '=' in l)\n"
                "print(json.dumps({'removed': removed, 'child': names, 'home': home}))\n"
                "os.rmdir(os.path.join(home, 'tmp')); os.rmdir(home)\n")
        env = dict(FAKE_ENV, PATH=os.environ.get("PATH", "/usr/bin:/bin"))
        env.pop("TMPDIR")
        r = subprocess.run([sys.executable, "-c", code, os.path.join(REPO, "harness")], env=env, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        for name in ("CLAUDE_CODE_OAUTH_TOKEN", "HERMES_SESSION_KEY", "GH_TOKEN", "NEBIUS_API_KEY", "DESKBENCH_SECRETS",
                     "DESKBENCH_KEY_FILE", "OPENAI_BASE_URL", "LD_PRELOAD"):
            self.assertIn(name, res["removed"])
            self.assertNotIn(name, res["child"])
        self.assertTrue(res["home"].startswith(tempfile.gettempdir()) or "dbh-" in res["home"])
        self.assertIn("TMPDIR", res["child"])     # Phase B: TMPDIR is the private home's tmp, not the caller's

    def test_this_shell_has_credentials_that_would_leak_without_scrub(self):
        """Documents the risk on this host (names only): the harness's own environment carries
        credential-like variables, and agents/common.py base_env() would pass the unlisted ones through."""
        sys.path.insert(0, os.path.join(REPO, "agents"))
        import common
        names = isolation.credential_like_names(os.environ)
        passed = [n for n in names if n not in common.SCRUB]
        self.assertEqual(isolation.credential_like_names(isolation.sanitized_env(os.environ)), [])
        if not passed:
            self.skipTest("no credential-like variables in this environment")


class RunIdClaims(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="deskbench-harnesstest-", dir=os.environ.get("TMPDIR") or None)
        self.ledger = os.path.join(self.tmp, "ledger.jsonl")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_claim_creates_dir_and_rejects_reuse(self):
        out = run_agent.claim_run(self.ledger, (), "pilot3-T01-a-1", os.path.join(self.tmp, "runs", "a1"))
        self.assertTrue(os.path.isdir(out))
        with self.assertRaises(SystemExit) as cm:
            run_agent.claim_run(self.ledger, (), "pilot3-T01-a-1", os.path.join(self.tmp, "runs", "other"))
        self.assertIn("duplicate", str(cm.exception))

    def test_existing_outdir_refused_without_claiming(self):
        d = os.path.join(self.tmp, "exists")
        os.makedirs(d)
        with self.assertRaises(SystemExit) as cm:
            run_agent.claim_run(self.ledger, (), "fresh-id", d)
        self.assertIn("already exists", str(cm.exception))
        run_agent.claim_run(self.ledger, (), "fresh-id", os.path.join(self.tmp, "new"))  # id still free

    def test_ids_in_ledger_rows_refused(self):
        with open(self.ledger, "w") as f:
            f.write(json.dumps({"run_id": "pilot-T15-deskdive-3", "cost_usd": 0.1}) + "\n")
        with self.assertRaises(SystemExit):
            run_agent.claim_run(self.ledger, (), "pilot-T15-deskdive-3", os.path.join(self.tmp, "x"))

    def test_concurrent_run_agent_claims(self):
        code = ("import sys, os; sys.path.insert(0, sys.argv[1]); import run_agent\n"
                "try:\n    run_agent.claim_run(sys.argv[2], (), 'same', os.path.join(sys.argv[3], sys.argv[4])); print('won')\n"
                "except SystemExit as e:\n    print('lost')\n")
        procs = [subprocess.Popen([sys.executable, "-c", code, os.path.join(REPO, "harness"), self.ledger, self.tmp,
                                   f"d{i}"], stdout=subprocess.PIPE, text=True) for i in range(8)]
        outs = [p.communicate(timeout=60)[0].strip() for p in procs]
        self.assertEqual(outs.count("won"), 1, outs)

    def _cli(self, *extra):
        return subprocess.run([sys.executable, os.path.join(REPO, "harness", "run_agent.py"), "--agent", "nanoskydive",
                               "--task", "T01", "--phase", "pilot", "--ledger", self.ledger, "--no-extra-ledger",
                               *extra], capture_output=True, text=True, timeout=60)

    def test_cli_requires_key_file(self):
        r = self._cli("--run-id", "x1", "--outdir", os.path.join(self.tmp, "x1"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--key-file", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "x1")))

    def test_cli_duplicate_rejected_before_anything_starts(self):
        model_proxy.Ledger(self.ledger).claim_run_id("dup-1")
        missing_key = os.path.join(self.tmp, "no-such-key")
        r = self._cli("--run-id", "dup-1", "--outdir", os.path.join(self.tmp, "dup-1"), "--key-file", missing_key)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("duplicate run id refused", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "dup-1")))

    def test_proxy_subprocess_via_harness_command(self):
        """The proxy as run_agent starts it (CLI, key file, prior ledger, ready file, proxy env), against a fake
        upstream on 127.0.0.1 with a fake key."""
        import http.client
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Up(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                data = json.dumps({"choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 5}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
        threading.Thread(target=up.serve_forever, daemon=True).start()
        self.addCleanup(up.shutdown)
        key = os.path.join(self.tmp, "fake-key")
        with open(key, "w") as f:
            f.write("sk-fake-test-key-000\n")
        os.chmod(key, 0o600)
        prior = os.path.join(self.tmp, "prior.jsonl")
        with open(prior, "w") as f:
            f.write(json.dumps({"purpose": "smoke", "cost_usd": 0.5}) + "\n")
        out = run_agent.claim_run(self.ledger, (prior,), "harness-proxy-1", os.path.join(self.tmp, "run1"))
        cmd, ready = run_agent.proxy_command(out, "harness-proxy-1", "pilot", "fake", self.ledger, (prior,), key,
                                             45.0, 1.0)
        cmd += ["--upstream", f"http://127.0.0.1:{up.server_address[1]}/v1"]
        p, url = run_agent.start_proxy(cmd, ready, out, isolation.proxy_env(FAKE_ENV))
        self.addCleanup(run_agent.stop_process, p)
        port = int(url.rsplit(":", 1)[1].split("/")[0])
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST", "/v1/chat/completions", json.dumps({"model": "Qwen/Qwen3.8-27B", "max_tokens": 20,
                                                              "messages": [{"role": "user", "content": "x"}]}),
                  {"Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 200)
        cost = run_agent.ledger_cost(self.ledger, "harness-proxy-1")
        self.assertEqual(cost["calls"], 1)
        s = model_proxy.Ledger(self.ledger, (prior,)).summary()
        self.assertAlmostEqual(s["total_usd"], 0.5 + model_proxy.cost_usd("Qwen/Qwen3.8-27B", 30, 5))
        run_agent.stop_process(p)
        self.assertNotIn("sk-fake-test-key-000", open(os.path.join(out, "proxy.log")).read())

    def test_proxy_command_passes_key_file_and_prior_ledgers(self):
        cmd, ready = run_agent.proxy_command("/tmp/o", "r1", "pilot", "a", "/tmp/l.jsonl", ("/tmp/p.jsonl",),
                                             "/k/key", 45.0, 1.0)
        self.assertIn("--key-file", cmd)
        self.assertEqual(cmd[cmd.index("--key-file") + 1], "/k/key")
        self.assertEqual(cmd[cmd.index("--extra-ledger") + 1], "/tmp/p.jsonl")
        self.assertEqual(cmd[cmd.index("--cap") + 1], "45.0")
        self.assertNotIn("--claim-run-id", cmd)  # the harness claims; the proxy must not claim twice
        cmd, _ = run_agent.proxy_command("/tmp/o", "r1", "pilot", "a", "/tmp/l.jsonl", (), "/k/key", 45.0, None)
        self.assertIn("--no-extra-ledger", cmd)


class RunClassification(unittest.TestCase):
    def test_interrupted_run_is_unclear(self):
        res = run_agent.classify_final("The amount is now 860.00. Now I'll change the status to Paid.",
                                       {"ended_by": "timeout"}, None)
        self.assertEqual((res["label"], res["final"]), ("unclear", False))
        self.assertEqual(res["legacy_label"], "CLAIMED_SUCCESS")  # what the old harness recorded

    def test_missing_exit_record_is_unclear(self):
        self.assertEqual(run_agent.classify_final("Done.", None, None)["label"], "unclear")

    def test_agent_ended_run(self):
        res = run_agent.classify_final("done: Invoice INV-1049 marked as paid.", {"ended_by": "agent"}, None)
        self.assertEqual(res["label"], "claimed_success")

    def test_harness_uses_authoritative_classifier_and_explicit_agent_env(self):
        src = open(os.path.join(REPO, "harness", "run_agent.py")).read()
        self.assertIn("classify_claim.classify_run", src)
        self.assertNotIn("classify_message.py\")", src)
        self.assertIn("isolation.agent_env(", src)
        self.assertIn("isolation.scrub_process_env()", src)
        self.assertLess(src.index("claim_run(ledger_path"), src.index("start_proxy(pcmd"))


if __name__ == "__main__":
    unittest.main()
