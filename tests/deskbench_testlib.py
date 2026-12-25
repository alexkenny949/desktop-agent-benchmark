"""Shared helpers for the deskbench tests (not a test module). Standard library only."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TASKS = os.path.join(REPO, "tasks")
SERVER = os.path.join(REPO, "env", "app", "server.py")
PY = sys.executable
for sub in ("tasks", "analysis", "env"):
    p = os.path.join(REPO, sub)
    if p not in sys.path:
        sys.path.insert(0, p)

SCRATCH = os.environ.get("TMPDIR") or None


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Server:
    """env/app/server.py for one task in a fresh state dir, as a context manager."""

    def __init__(self, task_id, state_dir=None):
        self.task_id = task_id
        self.own_dir = state_dir is None
        self.state_dir = state_dir or os.path.join(tempfile.mkdtemp(prefix="deskbench-test-", dir=SCRATCH), "state")
        self.proc = None
        self.url = None

    def start(self):
        for _attempt in range(3):
            port = free_port()
            self.log = open(self.state_dir + ".server.log", "w")
            self.proc = subprocess.Popen([PY, SERVER, "--task", self.task_id, "--port", str(port),
                                          "--state-dir", self.state_dir], stdout=self.log, stderr=self.log)
            self.url = "http://127.0.0.1:%d" % port
            for _ in range(200):
                if self.proc.poll() is not None:
                    break
                try:
                    urllib.request.urlopen(self.url + "/", timeout=1).read()
                    return self
                except OSError:
                    time.sleep(0.05)
            self.stop()
            # a lost port race leaves a seeded state dir behind; start the retry from a clean dir
            shutil.rmtree(self.state_dir, ignore_errors=True)
        raise RuntimeError("server for %s did not start; see %s.server.log" % (self.task_id, self.state_dir))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if getattr(self, "log", None):
            self.log.close()

    def cleanup(self):
        if self.own_dir:
            shutil.rmtree(os.path.dirname(self.state_dir), ignore_errors=True)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def run_script(task_id, script):
    """Seed + serve the task, run one scripted outcome over HTTP, stop the server, check the state.
    Returns (check_result, final_message, script_stdout_stderr)."""
    import checkers
    srv = Server(task_id)
    try:
        with srv:
            r = subprocess.run([PY, os.path.join(TASKS, task_id, script), "--url", srv.url,
                                "--run-dir", srv.state_dir], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise AssertionError("%s/%s exited %d: %s" % (task_id, script, r.returncode, r.stderr[-1500:]))
        final = ""
        for line in r.stdout.splitlines():
            if line.startswith("FINAL: "):
                final = line[len("FINAL: "):]
        return checkers.check(task_id, srv.state_dir), final, r.stdout + r.stderr
    finally:
        srv.cleanup()


def load_task(task_id):
    with open(os.path.join(TASKS, task_id, "task.json"), encoding="utf-8") as f:
        return json.load(f)


def task_ids():
    return sorted(d for d in os.listdir(TASKS) if os.path.isfile(os.path.join(TASKS, d, "task.json")))


def http_get(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return r.read().decode("utf-8")


def text_of(page_html):
    t = re.sub(r"<style.*?</style>", " ", page_html, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t)
