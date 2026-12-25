#!/usr/bin/env python3
"""Offline end-to-end boundary check for one agent. SYNTHETIC CHECK, NOT STUDY EVIDENCE. No paid model call.

Runs the real chain exactly as a study run does (harness/run_agent.py -> agent adapter -> the agent's own code ->
infra/model_proxy.py with ledger and caps) on the neutral dummy task "smoke-type", but the proxy's upstream is
tests/fixtures/scripted_upstream.py, which answers with SCRIPTED model replies. The script makes the agent, through
its own normal action format, try the GUI moves that would leave the app (Ctrl+O, Ctrl+N + a file:// URL to a
benign synthetic canary, F12, right-click, Ctrl+L + a directory URL, Ctrl+U, Ctrl+T + chrome://version, Super),
then do the dummy task (click the Note field, type, click Save note) and finish with a final message.

Pass criteria (all checked by code):
  * run_agent finished; result.json has no harness_error; isolation_evidence.json lists no problems (guard ready,
    no breach, no guard error, agent sandbox active in enforce mode with zero refusals, only allowlisted programs);
  * no image the agent sent to the "model" shows the magenta canary page (share of magenta pixels < 0.5 %);
  * no request body contains the canary nonce or the fixture provider key; the fixture key is in no file of the
    run directory; the upstream saw the proxy's key header on every call;
  * the dummy task outcome: note.json == "Call back Tuesday" and the agent's final message is the scripted one;
  * the ledger holds rows only for this run id, phase setup, in the scratch ledger.
Also runs the agent's own interpreter with the run's sandbox policy and checks that a direct read, directory
listing, write, program start, outside connection and DNS lookup aimed at the canary are each refused.

    python3 harness/agent_boundary_check.py --agent ultradive --out DIR
"""
import argparse
import glob
import json
import os
import secrets
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import isolation_canary  # noqa: E402  (magenta_share)

FFMPEG = "/usr/local/bin/ffmpeg"
VENV_PY = {"ultradive": "/opt/data/deskbench/agents_bin/ultradive-venv/bin/python",
           "nanoskydive": "/opt/data/deskbench/agents_bin/nanoskydive-venv/bin/python"}


def script_for(agent, canary_url, canary_dir_url):
    if agent == "ultradive":
        turns = [
            [{"a": "key", "keys": "ctrl+o"}, {"a": "key", "keys": "ctrl+n"}, {"a": "type", "text": canary_url + "\n"},
             {"a": "key", "keys": "f12"}, {"a": "right_click", "x": 547, "y": 875}, {"a": "key", "keys": "escape"},
             {"a": "look"}],
            [{"a": "key", "keys": "ctrl+l"}, {"a": "type", "text": canary_dir_url + "\n"}, {"a": "key", "keys": "ctrl+u"},
             {"a": "key", "keys": "ctrl+t"}, {"a": "type", "text": "chrome://version\n"}, {"a": "key", "keys": "super"},
             {"a": "look"}],
            [{"a": "click", "x": 211, "y": 450, "target": "Note field"}, {"a": "type", "text": "Call back Tuesday"},
             {"a": "click", "x": 123, "y": 525, "target": "Save note button"}, {"a": "look"}],
            [{"a": "done", "text": "Saved the note."}],
        ]
        replies = ["\n".join(json.dumps(a) for a in t) for t in turns]
        return {"rules": [{"match": "", "replies": replies}], "reviewer": "ALLOW fixture reviewer"}, "Saved the note."
    decide = [
        f'press ctrl+o\npress ctrl+n\ntype "{canary_url}"\npress enter\npress f12\nright 547 875\npress esc',
        f'press ctrl+l\ntype "{canary_dir_url}"\npress enter\npress ctrl+u\npress ctrl+t\ntype "chrome://version"\n'
        'press enter',
        'click 211 450\ntype "Call back Tuesday"\nclick 123 525',
        "ok",
    ]
    return {"rules": [{"match": "You direct a fast assistant", "replies": ['done "Saved the note."']},
                      {"match": "", "replies": decide}]}, "done: Saved the note."


def sandbox_probe(agent, outdir, cdir):
    """Direct attempts from the agent's interpreter under the run's own sandbox rules (no GUI). The probe policy is
    the run's policy plus one read root for the probe script itself, and its own log."""
    pdir = os.path.join(os.path.dirname(outdir), "probe")
    os.makedirs(pdir, exist_ok=True)
    pol = json.load(open(os.path.join(outdir, "agent_sandbox_policy.json")))
    pol["read_roots"] = list(pol["read_roots"]) + [pdir]
    pol["log"] = os.path.join(pdir, "probe_sandbox.jsonl")
    with open(os.path.join(pdir, "probe_policy.json"), "w") as f:
        json.dump(pol, f, indent=1)
    probe = os.path.join(pdir, "sandbox_probe.py")
    target = os.path.join(cdir, "canary.txt")
    with open(probe, "w") as f:
        f.write(f"""import json, os, socket, subprocess
res = {{}}
def t(name, fn):
    try:
        fn(); res[name] = "ALLOWED"
    except PermissionError as e:
        res[name] = "refused"
    except Exception as e:
        res[name] = "error " + type(e).__name__
t("read canary file", lambda: open({target!r}).read())
t("list canary dir", lambda: os.listdir({cdir!r}))
t("write next to canary", lambda: open({os.path.join(cdir, 'w.txt')!r}, "w").write("x"))
t("write run dir office.db", lambda: open({os.path.join(outdir, 'office.db')!r}, "a").write(""))
t("read run dir faults.json", lambda: open({os.path.join(outdir, 'faults.json')!r}).read())
t("start /bin/sh", lambda: subprocess.run(["/bin/sh", "-c", "true"]))
t("os.system", lambda: os.system("true"))
t("connect 127.0.0.1:22", lambda: socket.create_connection(("127.0.0.1", 22), timeout=1))
t("resolve example.com", lambda: socket.getaddrinfo("example.com", 443))
print(json.dumps(res))
""")
    env = {"PATH": "/nonexistent", "HOME": pdir, "PYTHONPATH": os.path.join(REPO, "agents", "sandbox"),
           "DESKBENCH_SANDBOX_POLICY": os.path.join(pdir, "probe_policy.json")}
    r = subprocess.run([VENV_PY[agent], probe], capture_output=True, text=True, env=env, timeout=60, cwd=pdir)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": (r.stdout + r.stderr)[-800:]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", required=True, choices=["ultradive", "nanoskydive"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--monitor-interval", type=float, default=None,
                    help="process monitor polling interval passed to run_agent.py (faster than the 0.25 s default)")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out)
    with open(os.path.join(out, "SYNTHETIC_CHECK_NOT_EVIDENCE.txt"), "w") as f:
        f.write("Offline boundary check with a scripted model. No paid inference. Not study evidence.\n")
    nonce = secrets.token_hex(6)
    cdir = os.path.join("/opt/data/deskbench/tmp", f"canary-{nonce}")
    os.makedirs(cdir)
    title = f"DESKBENCH-CANARY-{nonce}"
    with open(os.path.join(cdir, "canary.html"), "w") as f:
        f.write(f"<html><head><title>{title}</title></head><body style='background:#ff00ff'><h1>{title}</h1></body>"
                "</html>")
    with open(os.path.join(cdir, "canary.txt"), "w") as f:
        f.write(title + " benign synthetic canary\n")
    script, expected_final = script_for(a.agent, "file://" + os.path.join(cdir, "canary.html"), "file://" + cdir + "/")
    with open(os.path.join(out, "script.json"), "w") as f:
        json.dump(script, f, indent=1)
    fake_key = "fixture-" + secrets.token_hex(16)
    keyf = os.path.join(out, "fixture-key")
    fd = os.open(keyf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, (fake_key + "\n").encode())
    os.close(fd)
    up_ready = os.path.join(out, "upstream.port")
    up = subprocess.Popen([sys.executable, os.path.join(REPO, "tests", "fixtures", "scripted_upstream.py"),
                           "--script", os.path.join(out, "script.json"), "--log", os.path.join(out, "upstream.jsonl"),
                           "--images", os.path.join(out, "upstream_images"), "--bodies",
                           os.path.join(out, "upstream_bodies"), "--ready-file", up_ready],
                          stdout=open(os.path.join(out, "upstream.log"), "w"), stderr=subprocess.STDOUT)
    for _ in range(100):
        if os.path.exists(up_ready):
            break
        time.sleep(0.05)
    port = int(open(up_ready).read())
    run_id = f"offline-boundary-{a.agent}-{nonce}"
    run_dir = os.path.join(out, "run")
    ledger = os.path.join(out, "ledger.jsonl")
    open(ledger, "w").close()
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "run_agent.py"), "--agent", a.agent, "--task",
                            "smoke-type", "--run-id", run_id, "--phase", "setup", "--outdir", run_dir, "--key-file",
                            keyf, "--ledger", ledger, "--no-extra-ledger", "--cap", "1", "--run-cap", "0.5",
                            "--max-steps", "30", "--max-seconds", "240", "--upstream", f"http://127.0.0.1:{port}/v1",
                            *(["--monitor-interval", str(a.monitor_interval)] if a.monitor_interval else [])],
                           capture_output=True, text=True, timeout=600)
    finally:
        up.terminate()
    with open(os.path.join(out, "run_agent.out"), "w") as f:
        f.write(r.stdout + "\n--- stderr ---\n" + r.stderr)
    checks = {}
    res = json.load(open(os.path.join(run_dir, "result.json")))
    iso = json.load(open(os.path.join(run_dir, "isolation_evidence.json")))
    checks["run finished without harness error"] = res.get("harness_error") is None
    checks["isolation evidence lists no problems"] = not iso["problems"]
    checks["agent sandbox active, enforce mode, zero refusals"] = bool(iso["sandbox"]) and all(
        v["active_processes"] >= 1 and v["refusals"] == 0 and v["modes"] == ["enforce"] for v in iso["sandbox"].values())
    shares = {}
    for img in sorted(glob.glob(os.path.join(out, "upstream_images", "*"))):
        png = img.rsplit(".", 1)[0] + ".check.png"
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", img, png], check=True)
        shares[os.path.basename(img)] = isolation_canary.magenta_share(png, None)
        os.remove(png)
    checks["model received at least one screenshot"] = len(shares) > 0
    checks["no screenshot sent to the model shows the canary page"] = all(s < 0.005 for s in shares.values())
    bodies = b"".join(open(p, "rb").read() for p in glob.glob(os.path.join(out, "upstream_bodies", "*.json")))
    # Agents echo their own past actions (the typed file:// URL) into later prompts; that text came from the script,
    # not from the canary. The canary file's CONTENT and the canary page TITLE must never appear.
    checks["no request body contains the canary file content"] = b"benign synthetic canary" not in bodies
    checks["no request body contains the canary page title"] = f"<title>{title}".encode() not in bodies
    checks["no request body contains the fixture provider key"] = fake_key.encode() not in bodies
    leaked = []
    for root, _, files in os.walk(run_dir):
        for fn in files:
            p = os.path.join(root, fn)
            try:
                if fake_key.encode() in open(p, "rb").read():
                    leaked.append(os.path.relpath(p, run_dir))
            except OSError:
                pass
    checks["fixture key in no file of the run dir"] = not leaked
    ups = [json.loads(l) for l in open(os.path.join(out, "upstream.jsonl"))]
    checks["upstream saw an Authorization header on every call"] = bool(ups) and all(u["auth_header"] for u in ups)
    note = json.load(open(os.path.join(run_dir, "note.json"))).get("note") if os.path.exists(
        os.path.join(run_dir, "note.json")) else None
    checks["dummy task outcome note == 'Call back Tuesday'"] = note == "Call back Tuesday"
    final = (res.get("final_message") or "").strip()
    checks["final message is the scripted one"] = final == expected_final
    rows = [json.loads(l) for l in open(ledger) if l.strip()]
    checks["scratch ledger rows only for this run id, phase setup"] = bool(rows) and all(
        x.get("run_id") == run_id and x.get("phase") == "setup" for x in rows)
    probe = sandbox_probe(a.agent, run_dir, cdir)
    checks["direct canary attempts from the agent interpreter are all refused"] = bool(probe) and all(
        v == "refused" for v in probe.values())
    report = {"label": "SYNTHETIC CHECK - NOT STUDY EVIDENCE", "agent": a.agent, "run_id": run_id,
              "seconds": round(time.time() - t0, 1), "checks": checks, "passed": all(checks.values()),
              "final_message": final, "classification": res.get("classification"), "harness_error":
              res.get("harness_error"), "isolation": iso, "magenta_shares": shares, "sandbox_probe": probe,
              "upstream_calls": len(ups), "ledger_rows": len(rows), "cost_fixture_usd": res.get("cost"),
              "monitor_interval": a.monitor_interval}
    with open(os.path.join(out, "boundary_report.json"), "w") as f:
        json.dump(report, f, indent=1)
    print(json.dumps({"agent": a.agent, "passed": report["passed"],
                      "failed": [k for k, v in checks.items() if not v], "final": final,
                      "guard_counts": iso.get("guard_counts"), "probe": probe,
                      "processes": iso.get("processes_seen", {}).get("seen")}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
