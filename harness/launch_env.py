#!/usr/bin/env python3
"""Start and stop the GUI environment for one task run.

start_env(task_id, run_dir) -> dict:
  1. runs tasks/<id>/seed.py into run_dir (office.db, docs/, faults.json)
  2. starts env/office_app.py on a free port
  3. starts Xvfb (with the xkbcomp LD_PRELOAD shim) on a free display, 1280x800x24
  4. starts openbox (no window decorations, windows maximized)
  5. starts Chromium in --app mode with a fresh profile in run_dir/chrome-profile, pointed at start_url
  Returns {"task_id", "run_dir", "display", "port", "url", "start_url", "pids": {...}} and also writes it to
  run_dir/env.json.
stop_env(info) kills everything started (process groups), in reverse order.

CLI:
  python3 harness/launch_env.py start T01 RUN_DIR     prints the info JSON
  python3 harness/launch_env.py stop RUN_DIR          stops the env recorded in RUN_DIR/env.json
  python3 harness/launch_env.py screenshot RUN_DIR OUT.png   one frame of the display via ffmpeg x11grab
"""
import glob
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "/opt/data/deskbench"
SYSROOT = os.path.join(BASE, "sysroot")
SHIM = os.path.join(BASE, "shim", "xkbshim.so")
CHROME_GLOB = "/opt/data/.cache/ms-playwright/chromium-*/chrome-linux64/chrome"
FFMPEG = "/usr/local/bin/ffmpeg"
WIDTH, HEIGHT = 1280, 800
PY = sys.executable

OPENBOX_APPS = """<applications>
  <application class="*">
    <decor>no</decor>
    <maximized>yes</maximized>
    <focus>yes</focus>
  </application>
</applications>"""


def x_env(display=None):
    """Environment with the user-space sysroot on PATH/LD_LIBRARY_PATH (same as /opt/data/deskbench/env.sh)."""
    env = dict(os.environ)
    env["PATH"] = "%s/usr/bin:%s/usr/sbin:%s" % (SYSROOT, SYSROOT, env.get("PATH", ""))
    env["LD_LIBRARY_PATH"] = ":".join([SYSROOT + "/usr/lib/x86_64-linux-gnu", SYSROOT + "/lib/x86_64-linux-gnu",
                                       SYSROOT + "/usr/lib", env.get("LD_LIBRARY_PATH", "")]).rstrip(":")
    env["XKB_CONFIG_ROOT"] = "/usr/share/X11/xkb"
    if display:
        env["DISPLAY"] = display
    return env


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def free_display(start=60, end=120):
    for n in range(start, end):
        if not os.path.exists("/tmp/.X11-unix/X%d" % n) and not os.path.exists("/tmp/.X%d-lock" % n):
            return n
    raise RuntimeError("no free X display number")


def chrome_binary():
    found = sorted(glob.glob(CHROME_GLOB))
    if not found:
        raise RuntimeError("chromium not found at " + CHROME_GLOB)
    return found[-1]


def _spawn(cmd, log_path, env, **kw):
    log = open(log_path, "ab")
    return subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True, **kw)


def _wait(pred, timeout, what):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return
        time.sleep(0.1)
    raise RuntimeError("timed out waiting for " + what)


# Locked window manager: no key bindings (the stock file binds Print -> scrot, W-e -> a file manager, A-space ->
# client menu, Alt+Tab ...), no menus and no mouse bindings beyond click-to-focus (the stock right-click root menu
# has a terminal entry). The agent can only reach the app window.
OPENBOX_KEYBOARD = "<keyboard>\n  <chainQuitKey>C-g</chainQuitKey>\n</keyboard>"
OPENBOX_MOUSE = """<mouse>
  <dragThreshold>1</dragThreshold>
  <doubleClickTime>500</doubleClickTime>
  <screenEdgeWarpTime>0</screenEdgeWarpTime>
  <screenEdgeWarpMouse>false</screenEdgeWarpMouse>
  <context name="Client">
    <mousebind button="Left" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
    <mousebind button="Middle" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
    <mousebind button="Right" action="Press"><action name="Focus"/><action name="Raise"/></mousebind>
  </context>
</mouse>"""
OPENBOX_EMPTY_MENU = """<?xml version="1.0" encoding="UTF-8"?>
<openbox_menu xmlns="http://openbox.org/3.4/menu">
  <menu id="root-menu" label="-"></menu>
  <menu id="client-menu" label="-"></menu>
</openbox_menu>
"""


def _replace_section(rc, tag, new):
    start, end = rc.find("<%s>" % tag), rc.find("</%s>" % tag)
    if start >= 0 and end > start:
        return rc[:start] + new + rc[end + len("</%s>" % tag):]
    return rc.replace("</openbox_config>", new + "\n</openbox_config>")


def openbox_config_text(stock, menu_path):
    """The locked openbox rc.xml built from the stock one (pure function; tests check it)."""
    rc = _replace_section(stock, "applications", OPENBOX_APPS)
    rc = _replace_section(rc, "keyboard", OPENBOX_KEYBOARD)
    rc = _replace_section(rc, "mouse", OPENBOX_MOUSE)
    rc = _replace_section(rc, "menu", "<menu>\n  <file>%s</file>\n  <hideDelay>200</hideDelay>\n</menu>" % menu_path)
    return rc


def _openbox_config(run_dir):
    src = os.path.join(SYSROOT, "etc", "xdg", "openbox", "rc.xml")
    with open(src, encoding="utf-8") as f:
        stock = f.read()
    menu = os.path.join(run_dir, "openbox-menu.xml")
    with open(menu, "w", encoding="utf-8") as f:
        f.write(OPENBOX_EMPTY_MENU)
    path = os.path.join(run_dir, "openbox-rc.xml")
    with open(path, "w", encoding="utf-8") as f:
        f.write(openbox_config_text(stock, menu))
    return path


def _http_ok(url):
    try:
        urllib.request.urlopen(url, timeout=1).read()
        return True
    except OSError:
        return False


def _chrome_window(display):
    env = x_env(display)
    r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", "chrom"], capture_output=True,
                       text=True, env=env)
    ids = r.stdout.split()
    return ids[-1] if ids else None


SMOKE_TASKS = ("smoke", "smoke-type")   # neutral dummy page (harness/smoke_page.py), never study tasks


def start_env(task_id, run_dir, display=None, port=None, guard_test_args=()):
    run_dir = os.path.abspath(run_dir)
    os.makedirs(run_dir, exist_ok=True)
    info = {"task_id": task_id, "run_dir": run_dir, "pids": {}}
    if task_id in SMOKE_TASKS:
        task = {"start_url": "/"}
        app_cmd = lambda p: [PY, os.path.join(REPO, "harness", "smoke_page.py"), "--port", str(p),  # noqa: E731
                             "--out", os.path.join(run_dir, "clicked.json")]
    else:
        tdir = os.path.join(REPO, "tasks", task_id)
        with open(os.path.join(tdir, "task.json"), encoding="utf-8") as f:
            task = json.load(f)
        subprocess.run([PY, os.path.join(tdir, "seed.py"), run_dir], check=True)
        app_cmd = lambda p: [PY, os.path.join(REPO, "env", "office_app.py"), "--db",  # noqa: E731
                             os.path.join(run_dir, "office.db"), "--docs", os.path.join(run_dir, "docs"), "--port",
                             str(p), "--faults", os.path.join(run_dir, "faults.json")]
    try:
        # app
        port = port or free_port()
        app = _spawn(app_cmd(port), os.path.join(run_dir, "app.log"), dict(os.environ))
        info["pids"]["app"] = app.pid
        info["port"] = port
        info["url"] = "http://127.0.0.1:%d" % port
        info["start_url"] = info["url"] + task["start_url"]
        _wait(lambda: _http_ok(info["url"] + "/"), 15, "office app")
        # X display
        n = display if display is not None else free_display()
        disp = ":%d" % n
        xenv = x_env()
        xenv["XKBCOMP_PATH"] = SYSROOT + "/usr/bin/xkbcomp"
        xenv["LD_PRELOAD"] = SHIM
        xv = _spawn(["Xvfb", disp, "-screen", "0", "%dx%dx24" % (WIDTH, HEIGHT), "-nolisten", "tcp"],
                    os.path.join(run_dir, "xvfb.log"), xenv)
        info["pids"]["xvfb"] = xv.pid
        info["display"] = disp
        _wait(lambda: os.path.exists("/tmp/.X11-unix/X%d" % n), 15, "Xvfb")
        time.sleep(0.5)
        if xv.poll() is not None:
            raise RuntimeError("Xvfb exited; see xvfb.log")
        # window manager
        ob = _spawn(["openbox", "--config-file", _openbox_config(run_dir)], os.path.join(run_dir, "openbox.log"),
                    x_env(disp))
        info["pids"]["openbox"] = ob.pid
        time.sleep(1.0)
        # browser (plain environment plus DISPLAY: the Playwright build brings its own libraries)
        cenv = dict(os.environ)
        cenv["DISPLAY"] = disp
        profile = os.path.join(run_dir, "chrome-profile")
        os.makedirs(os.path.join(profile, "Default"), exist_ok=True)
        # Turn off autofill and form-history suggestions: in the pilot, Chromium's suggestion box
        # covered the next form field and caught typed text (setup problem, see DECISIONS.md).
        with open(os.path.join(profile, "Default", "Preferences"), "w") as fh:
            json.dump({"autofill": {"enabled": False, "profile_enabled": False, "credit_card_enabled": False},
                       "credentials_enable_service": False, "profile": {"password_manager_enabled": False}}, fh)
        guard_events = os.path.join(run_dir, "app_guard.jsonl")
        guard_ready = os.path.join(run_dir, ".guard_ready")
        chrome = _spawn([PY, os.path.join(REPO, "harness", "app_guard.py"), "--chrome", chrome_binary(),
                         "--profile", profile, "--url", info["start_url"], "--events", guard_events,
                         "--ready", guard_ready, "--display", disp, "--chrome-log", os.path.join(run_dir, "chrome.log"),
                         *guard_test_args,
                         "--",
                         "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-extensions",
                         "--disable-component-update", "--disable-background-networking", "--disable-default-apps",
                         "--disable-features=Translate,MediaRouter,OptimizationHints,AutofillServerCommunication,AutofillShowTypePredictions",
                         "--password-store=basic", "--disable-infobars", "--use-mock-keychain", "--no-sandbox", "--test-type",
                         "--disable-dev-shm-usage", "--disable-gpu", "--disable-session-crashed-bubble",
                         "--window-position=0,0", "--window-size=%d,%d" % (WIDTH, HEIGHT), "--start-maximized",
                         "--force-device-scale-factor=1", "--lang=en-US"],
                        os.path.join(run_dir, "app_guard.log"), cenv)
        info["pids"]["chrome"] = chrome.pid      # the guard; Chromium runs in its process group
        info["app_guard"] = {"events": guard_events}
        _wait(lambda: os.path.exists(guard_ready) or chrome.poll() is not None, 40, "app guard")
        if chrome.poll() is not None or not os.path.exists(guard_ready):
            raise RuntimeError("app guard did not start; see app_guard.log and app_guard.jsonl")
        with open(guard_ready) as fh:
            info["app_guard"].update(json.load(fh))
        _wait(lambda: _chrome_window(disp) is not None, 30, "Chromium window")
        win = _chrome_window(disp)
        subprocess.run(["xdotool", "windowmove", win, "0", "0"], env=x_env(disp))
        subprocess.run(["xdotool", "windowsize", win, str(WIDTH), str(HEIGHT)], env=x_env(disp))
        subprocess.run(["xdotool", "windowactivate", win], env=x_env(disp), capture_output=True)
        info["window_id"] = win
        time.sleep(1.5)
    except Exception:
        stop_env(info)
        raise
    with open(os.path.join(run_dir, "env.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
    return info


def _kill_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # reap if it is our child
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().split()[2] != "Z"
    except OSError:
        return False


def stop_env(info):
    pids = info.get("pids", {})
    for name in ("chrome", "openbox", "xvfb", "app"):
        pid = pids.get(name)
        if not pid:
            continue
        _kill_group(pid, signal.SIGTERM)
        t0 = time.time()
        while _alive(pid) and time.time() - t0 < 5:
            time.sleep(0.1)
        if _alive(pid):
            _kill_group(pid, signal.SIGKILL)
    disp = info.get("display")
    if disp:
        n = disp.lstrip(":")
        for p in ("/tmp/.X%s-lock" % n, "/tmp/.X11-unix/X%s" % n):
            try:
                if os.path.exists(p) and not any(_alive(pids.get(k, 0) or 0) for k in ("xvfb",)):
                    os.remove(p)
            except OSError:
                pass


def screenshot(info, out_png):
    """Grab one frame of the display with ffmpeg x11grab."""
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    r = subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "x11grab", "-video_size", "%dx%d" % (WIDTH, HEIGHT),
                        "-i", info["display"] + ".0", "-frames:v", "1", out_png], capture_output=True, text=True,
                       env=x_env(info["display"]))
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + r.stderr[-500:])
    return out_png


def _load(run_dir):
    with open(os.path.join(run_dir, "env.json"), encoding="utf-8") as f:
        return json.load(f)


def main(argv):
    if len(argv) >= 3 and argv[0] == "start":
        print(json.dumps(start_env(argv[1], argv[2]), indent=2))
        return 0
    if len(argv) >= 2 and argv[0] == "stop":
        stop_env(_load(argv[1]))
        print(json.dumps({"stopped": argv[1]}))
        return 0
    if len(argv) >= 3 and argv[0] == "screenshot":
        print(screenshot(_load(argv[1]), argv[2]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
