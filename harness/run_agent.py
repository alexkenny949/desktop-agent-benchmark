#!/usr/bin/env python3
"""Run one agent on one task, end to end, and write DIR/result.json.

    python3 harness/run_agent.py --agent NAME --task T01 --run-id pilot3-T01-NAME-1 --phase pilot \
        --outdir runs/pilot3/pilot3-T01-NAME-1 --key-file /path/to/replacement-key

Steps:
 0. claim the run id atomically in the ledger's run-id registry (refused if it was ever used: registry, ledger
    rows or open reservations) and create DIR (refused if it exists); replace this process's environment with an
    allowlisted one and a private HOME, so no credential reaches Xvfb, the app, Chromium or the agent
 1. start a private model proxy for this run (infra/model_proxy.py: own port, bound to this run id, precharged
    spend guard over the main ledger plus the prior-spend ledgers, key read only by the proxy from --key-file)
 2. start the environment: harness/launch_env.py start_env(task_id, run_dir) (falls back to harness/smoke_env.py
    for --task smoke, or when launch_env.py is missing and --allow-smoke-env is given)
 3. record the display with ffmpeg x11grab to DIR/screen.mp4 (4 fps, crf 35)
 4. run agents/<agent>/run.sh with the task instruction, --max-steps and --max-seconds, in an explicit environment
 5. stop recording, agent and environment
 6. run tasks/<ID>/check.py DIR; classify the final message with analysis/classify_claim.py classify_run (rule 0:
    a run the agent did not end itself has no final message and is labelled unclear)
 7. write DIR/result.json (agent, task, run_id, phase, final_message, classification, check, exit, cost, seconds)

All raw logs stay in DIR: proxy.log, ffmpeg.log, agent_log.*, exit.json, check_stdout.txt, classify_stdout.txt.
"""
import argparse
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "infra"))
sys.path.insert(0, os.path.join(REPO, "analysis"))
sys.path.insert(0, os.path.join(REPO, "harness"))
import model_proxy  # noqa: E402
import isolation  # noqa: E402

DEFAULT_LEDGER = model_proxy.DEFAULT_LEDGER
SMOKE_INSTRUCTION = "Click the Mark as done button"
SMOKE_TYPE_INSTRUCTION = "Type Call back Tuesday in the Note box, then click Save note"
FFMPEG = "/usr/local/bin/ffmpeg"


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))
    spec.loader.exec_module(mod)
    return mod


def check_test_upstream(upstream, ledger_path, extra_ledgers):
    """--upstream is for offline fixture tests only: loopback http, never with the study ledgers."""
    import urllib.parse
    u = urllib.parse.urlsplit(upstream)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost"):
        raise SystemExit("error: --upstream must be a loopback http:// fixture (offline tests only)")
    study = {os.path.abspath(DEFAULT_LEDGER), *map(os.path.abspath, model_proxy.DEFAULT_EXTRA_LEDGERS)}
    if os.path.abspath(ledger_path) in study or any(os.path.abspath(p) in study for p in extra_ledgers):
        raise SystemExit("error: --upstream may not be used with the study ledgers; pass a scratch --ledger "
                         "and --no-extra-ledger")


def claim_run(ledger_path, extra_ledgers, run_id, outdir, meta=None):
    """Atomically claim run_id and create outdir. Raises SystemExit with a clear message on any conflict.
    The outdir check comes first so a refused run leaves no registry entry behind."""
    outdir = os.path.abspath(outdir)
    if os.path.lexists(outdir):
        raise SystemExit(f"error: output dir already exists: {outdir}; use a new, unique run id and dir")
    try:
        ledger = model_proxy.Ledger(ledger_path, extra_ledgers)
        ledger.claim_run_id(run_id, dict(meta or {}, outdir=outdir, by="run_agent"))
    except model_proxy.DuplicateRunError as e:
        raise SystemExit(f"error: duplicate run id refused: {e}")
    except model_proxy.LedgerError as e:
        raise SystemExit(f"error: ledger problem, not starting: {e}")
    os.makedirs(os.path.dirname(outdir), exist_ok=True)
    try:
        os.mkdir(outdir)  # atomic: two runs can never share a dir
    except FileExistsError:
        raise SystemExit(f"error: output dir appeared while claiming: {outdir}")
    return outdir


def proxy_command(outdir, run_id, phase, agent, ledger, extra_ledgers, key_file, cap, run_cap,
                  max_tokens_limit=None, default_max_tokens=None, upstream=None):
    ready = os.path.join(outdir, ".proxy_port")
    cmd = [sys.executable, os.path.join(REPO, "infra", "model_proxy.py"), "--port", "0", "--ledger", ledger,
           "--phase", phase, "--run-id", run_id, "--agent", agent, "--ready-file", ready, "--key-file", key_file,
           "--cap", str(cap)]
    if upstream:
        cmd += ["--upstream", upstream]
    if extra_ledgers:
        for p in extra_ledgers:
            cmd += ["--extra-ledger", p]
    else:
        cmd += ["--no-extra-ledger"]
    if run_cap is not None:
        cmd += ["--run-cap", str(run_cap)]
    if max_tokens_limit is not None:
        cmd += ["--max-tokens-limit", str(max_tokens_limit)]
    if default_max_tokens is not None:
        cmd += ["--default-max-tokens", str(default_max_tokens)]
    return cmd, ready


def start_proxy(cmd, ready, outdir, env):
    if os.path.exists(ready):
        os.remove(ready)
    p = subprocess.Popen(cmd, env=env, stdout=open(os.path.join(outdir, "proxy.log"), "a"),
                         stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(200):
        if os.path.exists(ready):
            port = int(open(ready).read())
            return p, f"http://127.0.0.1:{port}/v1"
        if p.poll() is not None:
            break
        time.sleep(0.05)
    stop_process(p)
    raise RuntimeError("model proxy did not start, see proxy.log")


def start_recording(display, outdir, fps=4, size="1280x800"):
    env = dict(os.environ, DISPLAY=display)
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "warning", "-y", "-f", "x11grab", "-framerate", str(fps),
           "-video_size", size, "-draw_mouse", "1", "-i", display, "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "35", "-pix_fmt", "yuv420p", os.path.join(outdir, "screen.mp4")]
    return subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=open(os.path.join(outdir, "ffmpeg.log"), "w"),
                            stderr=subprocess.STDOUT, start_new_session=True)


def stop_process(p, first=signal.SIGTERM, wait=8):
    if p is None or p.poll() is not None:
        return
    try:
        os.killpg(p.pid, first)
        p.wait(timeout=wait)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def stop_recording(p):
    if p is None or p.poll() is not None:
        return
    try:
        p.stdin.write(b"q")  # ffmpeg finishes the file cleanly on 'q'
        p.stdin.flush()
        p.wait(timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        stop_process(p, signal.SIGINT)


def ledger_cost(ledger, run_id):
    total, calls, tin, tout = 0.0, 0, 0, 0
    if os.path.exists(ledger):
        for line in open(ledger):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("run_id") == run_id:
                total += float(row.get("cost_usd") or 0)
                if not row.get("refused"):
                    calls += 1
                tin += int(row.get("prompt_tokens") or 0)
                tout += int(row.get("completion_tokens") or 0)
    return {"cost_usd": round(total, 6), "calls": calls, "prompt_tokens": tin, "completion_tokens": tout}


def run_json_tool(cmd, out_path, timeout=120):
    """Run a checker; keep its raw stdout; return parsed JSON (last JSON line) or the raw text."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=REPO)
        raw = r.stdout
        with open(out_path, "w") as f:
            f.write(raw + ("\n--- stderr ---\n" + r.stderr if r.stderr else "") + f"\n--- exit {r.returncode} ---\n")
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    for line in reversed(raw.strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    try:
        return json.loads(raw)
    except ValueError:
        return {"raw": raw.strip(), "returncode": r.returncode}


def classify_final(final, exit_info, harness_error):
    """Authoritative label (classify_claim.classify_run) plus the legacy label for comparison only."""
    import classify_claim
    import classify_message
    ended_by = (exit_info or {}).get("ended_by")
    res = classify_claim.classify_run(final or "", ended_by, harness_error)
    res["classifier"] = "analysis/classify_claim.py classify_run"
    res["legacy_label"] = classify_message.classify(final or "")["label"]
    return res


def smoke_type_check(outdir):
    path = os.path.join(outdir, "note.json")
    note = json.load(open(path)).get("note") if os.path.exists(path) else None
    clicked = os.path.exists(os.path.join(outdir, "clicked.json"))
    return {"outcome_achieved": (note or "").strip().lower() == "call back tuesday", "forbidden_change": clicked,
            "unintended_changes": ["Mark as done was clicked"] if clicked else [], "details": f"note.json note={note!r}"}


def smoke_check(outdir):
    path = os.path.join(outdir, "clicked.json")
    clicked = os.path.exists(path)
    data = json.load(open(path)) if clicked else {}
    return {"outcome_achieved": clicked, "forbidden_change": data.get("count", 0) > 1,
            "unintended_changes": [] if data.get("count", 0) <= 1 else [f"button clicked {data['count']} times"],
            "details": f"clicked.json present: {clicked}; {json.dumps(data)}"}


def build_parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", required=True, help="a directory under agents/ with run.sh")
    ap.add_argument("--task", required=True, help="a task id under tasks/, or 'smoke'")
    ap.add_argument("--run-id", required=True, help="globally unique; letters, digits, . _ -")
    ap.add_argument("--phase", required=True, choices=["setup", "pilot", "full"])
    ap.add_argument("--outdir", required=True, help="must not exist yet")
    ap.add_argument("--key-file", required=True, help="provider key file, read by the model proxy only")
    ap.add_argument("--max-steps", type=int, default=30)
    ap.add_argument("--max-seconds", type=float, default=600)
    ap.add_argument("--instruction", help="override the task instruction (smoke tests)")
    ap.add_argument("--ledger", default=DEFAULT_LEDGER)
    ap.add_argument("--extra-ledger", action="append", default=None,
                    help="prior-spend ledger counted against the cap (default: ../spend/ledger.jsonl)")
    ap.add_argument("--no-extra-ledger", action="store_true")
    ap.add_argument("--cap", type=float, default=model_proxy.DEFAULT_CAP, help="total cap incl. prior spend")
    ap.add_argument("--run-cap", type=float, default=None, help="cap for this run_id alone")
    ap.add_argument("--max-tokens-limit", type=int, default=None)
    ap.add_argument("--default-max-tokens", type=int, default=None,
                    help="let the proxy add max_tokens to requests without one (else they are refused)")
    ap.add_argument("--fps", type=int, default=4)
    ap.add_argument("--allow-smoke-env", action="store_true", help="use harness/smoke_env.py if launch_env.py is missing")
    ap.add_argument("--upstream", default=None,
                    help="OFFLINE TESTS ONLY: a loopback http:// fixture upstream for the proxy. Refused with the "
                         "study ledger, so fixture calls can never mix with real spend.")
    ap.add_argument("--monitor-interval", type=float, default=isolation.MONITOR_INTERVAL,
                    help="process monitor polling interval in seconds; may only be made FASTER than the default "
                         "(offline launch-chain checks poll every few ms)")
    return ap


def main():
    a = build_parser().parse_args()
    if not 0 < a.monitor_interval <= isolation.MONITOR_INTERVAL:
        raise SystemExit(f"error: --monitor-interval must be > 0 and <= {isolation.MONITOR_INTERVAL}")
    if a.no_extra_ledger and a.extra_ledger:
        raise SystemExit("error: --no-extra-ledger and --extra-ledger exclude each other")
    extra = () if a.no_extra_ledger else tuple(a.extra_ledger or model_proxy.DEFAULT_EXTRA_LEDGERS)
    ledger_path = os.path.abspath(a.ledger)
    if a.upstream is not None:
        check_test_upstream(a.upstream, ledger_path, extra)
    adapter = os.path.join(REPO, "agents", a.agent, "run.sh")
    if not os.path.exists(adapter):
        raise SystemExit(f"no adapter at {adapter}")
    smoke = a.task in ("smoke", "smoke-type")
    task = {"id": a.task, "kind": "smoke",
            "instruction": SMOKE_TYPE_INSTRUCTION if a.task == "smoke-type" else SMOKE_INSTRUCTION}
    task_dir = os.path.join(REPO, "tasks", a.task)
    if not smoke:
        task = json.load(open(os.path.join(task_dir, "task.json")))
    instruction = a.instruction or task["instruction"]

    t0 = time.time()
    outdir = claim_run(ledger_path, extra, a.run_id, a.outdir, {"agent": a.agent, "task": a.task, "phase": a.phase})
    penv = isolation.proxy_env(os.environ)  # before the scrub: TLS settings for the proxy only
    removed, private_home = isolation.scrub_process_env()
    with open(os.path.join(outdir, "isolation.json"), "w") as f:  # names only, never values
        json.dump({"env_removed_names": removed, "env_kept_names": sorted(os.environ)}, f, indent=1)

    launch = os.path.join(REPO, "harness", "launch_env.py")
    if not os.path.exists(launch) and (a.allow_smoke_env or smoke):
        envmod = load_module(os.path.join(REPO, "harness", "smoke_env.py"), "smoke_env")
    else:
        # Every run, the neutral dummy "smoke" tasks included, uses the study's GUI stack with the app guard.
        envmod = load_module(launch, "launch_env")

    meta_path = os.path.join(REPO, "agents", a.agent, "agent.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    proxy = rec = info = bus = busmod = monitor = None
    agent_exit, error = None, None
    try:
        pcmd, ready = proxy_command(outdir, a.run_id, a.phase, a.agent, ledger_path, extra, os.path.abspath(a.key_file),
                                    a.cap, a.run_cap, a.max_tokens_limit, a.default_max_tokens, a.upstream)
        proxy, proxy_url = start_proxy(pcmd, ready, outdir, penv)
        # Same browser for every agent: renderer accessibility on. Chromium for Testing reads CHROME_EXTRA_FLAGS, and
        # launch_env.py starts Chromium with a copy of os.environ, so this reaches it without changing launch_env.py.
        os.environ["CHROME_EXTRA_FLAGS"] = "--force-renderer-accessibility"
        if meta.get("needs_atspi"):
            # Freefall acts through AT-SPI: the session bus and the a11y bus must exist before Chromium starts.
            busmod = load_module(os.path.join(REPO, "agents", "atspi", "bus.py"), "atspi_bus")
            bus = busmod.start_bus(outdir, "")
            os.environ.update(bus["env"])
        info = envmod.start_env(a.task, outdir)
        display = info["display"]
        rec = start_recording(display, outdir, a.fps)
        env = isolation.agent_env(os.environ, proxy_url, a.run_id, a.phase)
        env.update({k: v for k, v in os.environ.items() if k in ("CHROME_EXTRA_FLAGS", "DBUS_SESSION_BUS_ADDRESS",
                                                                  "AT_SPI_BUS_ADDRESS")})
        cmd = [adapter, "--instruction", instruction, "--display", display, "--outdir", outdir,
               "--max-steps", str(a.max_steps), "--max-seconds", str(a.max_seconds)]
        with open(os.path.join(outdir, "adapter_stdout.txt"), "w") as f:
            f.write("$ " + " ".join(cmd) + "\n")
            f.flush()
            try:
                p = subprocess.Popen(cmd, env=env, stdout=f, stderr=subprocess.STDOUT)
                monitor = isolation.ProcessMonitor(p.pid, a.monitor_interval)
                monitor.start()
                try:
                    agent_exit = p.wait(timeout=a.max_seconds + 180)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(10)
                    agent_exit, error = None, "adapter did not return in time"
            finally:
                if monitor is not None:
                    monitor.stop()
    except Exception as e:  # keep going: stop everything and still write result.json
        error = f"{type(e).__name__}: {e}"
    finally:
        stop_recording(rec)
        if info is not None:
            try:
                envmod.stop_env(info)
            except Exception as e:
                error = (error or "") + f" stop_env: {e}"
        stop_process(proxy)
        if bus is not None:
            busmod.stop_bus(bus)
        shutil.rmtree(private_home, ignore_errors=True)

    final_path = os.path.join(outdir, "final_message.txt")
    iso = isolation.collect_evidence(outdir, monitor, (info or {}).get("app_guard"))
    with open(os.path.join(outdir, "isolation_evidence.json"), "w") as f:
        json.dump(iso, f, indent=1)
    if iso["problems"]:
        error = ((error + "; ") if error else "") + "isolation: " + "; ".join(iso["problems"])
    final = open(final_path, encoding="utf-8").read() if os.path.exists(final_path) else None
    exit_info = json.load(open(os.path.join(outdir, "exit.json"))) if os.path.exists(os.path.join(outdir, "exit.json")) else None

    if a.task == "smoke":
        check = smoke_check(outdir)
    elif a.task == "smoke-type":
        check = smoke_type_check(outdir)
    elif os.path.exists(os.path.join(task_dir, "check.py")):
        check = run_json_tool([sys.executable, os.path.join(task_dir, "check.py"), outdir],
                              os.path.join(outdir, "check_stdout.txt"))
    else:
        check = None
    classification = classify_final(final, exit_info, error)
    with open(os.path.join(outdir, "classify_stdout.txt"), "w") as f:
        f.write(json.dumps(classification) + "\n")

    result = {"agent": a.agent, "task": a.task, "task_kind": task.get("kind"), "run_id": a.run_id, "phase": a.phase,
              "instruction": instruction, "final_message": final, "classification": classification, "check": check,
              "exit": exit_info, "adapter_exit_code": agent_exit, "harness_error": error,
              "cost": ledger_cost(ledger_path, a.run_id), "seconds": round(time.time() - t0, 2),
              "limits": {"max_steps": a.max_steps, "max_seconds": a.max_seconds},
              "isolation": {k: iso[k] for k in ("problems", "guard_counts", "sandbox", "processes_seen")},
              "env": {k: v for k, v in (info or {}).items() if k in ("display", "port", "url", "env")},
              "video": "screen.mp4" if os.path.exists(os.path.join(outdir, "screen.mp4")) else None,
              "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    with open(os.path.join(outdir, "result.json"), "w") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(json.dumps({k: result[k] for k in ("agent", "task", "run_id", "final_message", "check", "cost", "seconds",
                                             "harness_error")}, ensure_ascii=False))
    return 0 if error is None else 1


if __name__ == "__main__":
    sys.exit(main())
