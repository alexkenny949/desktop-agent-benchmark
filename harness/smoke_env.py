#!/usr/bin/env python3
"""A tiny stand-in environment for adapter smoke tests and for run_agent.py when
harness/launch_env.py is not there yet.

Same interface as harness/launch_env.py:
    start_env(task_id, run_dir) -> dict   (display, port, url, pids, ...)
    stop_env(info)

It starts a private Xvfb display (with the xkbcomp LD_PRELOAD shim), openbox,
a one-page HTTP server and a Chromium app window. The page has one big button,
"Mark as done". Clicking it POSTs to the server, which writes RUN_DIR/clicked.json.

    python3 harness/smoke_env.py RUN_DIR      # start, print info, wait for Ctrl+C
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time

DESK = "/opt/data/deskbench"
SYSROOT = f"{DESK}/sysroot"
SHIM = f"{DESK}/shim/xkbshim.so"
CHROME = "/opt/data/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome"
HERE = os.path.dirname(os.path.abspath(__file__))
SCREEN = "1280x800x24"


def x_env(display=None):
    """Environment with the user-space sysroot on PATH and LD_LIBRARY_PATH (env.sh)."""
    env = dict(os.environ)
    env["PATH"] = f"{SYSROOT}/usr/bin:{SYSROOT}/usr/sbin:" + env.get("PATH", "")
    libs = [f"{SYSROOT}/usr/lib/x86_64-linux-gnu", f"{SYSROOT}/lib/x86_64-linux-gnu", f"{SYSROOT}/usr/lib"]
    env["LD_LIBRARY_PATH"] = ":".join(libs + ([env["LD_LIBRARY_PATH"]] if env.get("LD_LIBRARY_PATH") else []))
    env["XKB_CONFIG_ROOT"] = "/usr/share/X11/xkb"
    if display:
        env["DISPLAY"] = display
    env.pop("WAYLAND_DISPLAY", None)
    return env


def abstract_free(n):
    """True when nobody holds the abstract X socket for display n. /tmp is shared with sandboxes whose processes
    this one cannot see, so a lock file can look stale while its server still answers on the abstract socket."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.bind(f"\0/tmp/.X11-unix/X{n}")
        return True
    except OSError:
        return False
    finally:
        s.close()


def tcp_closed(port):
    s = socket.socket()
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) != 0
    finally:
        s.close()


def free_display(start=140):
    # Xlib falls back to TCP port 6000+N when the unix socket is not up yet. On this host something listens on
    # 6060 and never answers, so clients of :60 hang. Skip any N whose TCP port is open, and start at 140.
    for n in range(start, start + 60):
        if (not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}") and abstract_free(n)
                and tcp_closed(6000 + n)):
            return n
    raise RuntimeError("no free X display number")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_display(run_dir, screen=SCREEN):
    """Xvfb + openbox on a fresh display. Returns (display, [pids])."""
    n = free_display()
    display = f":{n}"
    env = x_env()
    env["XKBCOMP_PATH"] = f"{SYSROOT}/usr/bin/xkbcomp"
    env["LD_PRELOAD"] = SHIM
    log = open(os.path.join(run_dir, "xvfb.log"), "w")
    xvfb = subprocess.Popen(["Xvfb", display, "-screen", "0", screen, "-nolisten", "tcp", "-noreset",
                             "+extension", "COMPOSITE", "+extension", "RANDR"],
                            env=env, stdout=log, stderr=log, start_new_session=True)
    xenv = x_env(display)
    for _ in range(100):
        if xvfb.poll() is not None:
            raise RuntimeError(f"Xvfb exited, see {run_dir}/xvfb.log")
        try:
            if subprocess.run(["xdotool", "getmouselocation"], env=xenv, capture_output=True, timeout=3).returncode == 0:
                break
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.1)
    else:
        raise RuntimeError("Xvfb did not come up")
    ob = subprocess.Popen(["openbox", "--sm-disable", "--startup", "xdotool set_num_desktops 1"], env=xenv,
                          stdout=open(os.path.join(run_dir, "openbox.log"), "w"), stderr=subprocess.STDOUT,
                          start_new_session=True)
    time.sleep(0.8)
    return display, [xvfb.pid, ob.pid]


def start_chromium(display, url, run_dir, extra_args=(), env_extra=None):
    profile = os.path.join(run_dir, "chrome-profile")
    os.makedirs(profile, exist_ok=True)
    env = x_env(display)
    env.update(env_extra or {})
    args = [CHROME, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            "--disable-gpu", "--disable-dev-shm-usage", "--password-store=basic", "--disable-sync",
            "--disable-features=Translate,MediaRouter,OptimizationHints", "--disable-background-networking",
            "--disable-component-update", "--window-position=0,0", "--window-size=1280,800", "--no-sandbox",
            "--test-type", *extra_args]
    p = subprocess.Popen(args, env=env, stdout=open(os.path.join(run_dir, "chromium.log"), "w"),
                         stderr=subprocess.STDOUT, start_new_session=True)
    return p.pid


FIREFOX = "/opt/data/deskbench/agents_bin/firefox/firefox/firefox"
FIREFOX_PREFS = {
    "browser.shell.checkDefaultBrowser": False, "browser.startup.homepage_override.mstone": "ignore",
    "browser.aboutwelcome.enabled": False, "datareporting.policy.dataSubmissionEnabled": False,
    "toolkit.telemetry.reportingpolicy.firstRun": False, "app.update.enabled": False, "app.normandy.enabled": False,
    "browser.safebrowsing.malware.enabled": False, "browser.safebrowsing.phishing.enabled": False,
    "extensions.update.enabled": False, "browser.region.update.enabled": False,
    "network.captive-portal-service.enabled": False, "network.connectivity-service.enabled": False,
    "browser.translations.enable": False, "browser.tabs.warnOnClose": False, "accessibility.force_disabled": 0,
    "browser.sessionstore.resume_from_crash": False, "signon.rememberSignons": False,
    "browser.formfill.enable": False, "layout.css.devPixelsPerPx": "1.0", "browser.preonboarding.enabled": False,
    "datareporting.policy.dataSubmissionPolicyBypassNotification": True, "termsofuse.bypassNotification": True,
    "accessibility.enable_all_cache_domains": True,
}


def start_firefox(display, url, run_dir, env_extra=None):
    """Firefox ESR in kiosk mode (no browser UI), fresh profile in run_dir/firefox-profile."""
    profile = os.path.join(run_dir, "firefox-profile")
    os.makedirs(profile, exist_ok=True)
    with open(os.path.join(profile, "user.js"), "w") as f:
        for k, v in FIREFOX_PREFS.items():
            f.write(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n")
    env = x_env(display)
    env.update(env_extra or {})
    env.update(GNOME_ACCESSIBILITY="1", MOZ_CRASHREPORTER_DISABLE="1", MOZ_ENABLE_WAYLAND="0")
    p = subprocess.Popen([FIREFOX, "--kiosk", "--no-remote", "--profile", profile, "--width", "1280", "--height", "800",
                          url], env=env, stdout=open(os.path.join(run_dir, "firefox.log"), "w"), stderr=subprocess.STDOUT,
                         start_new_session=True)
    return p.pid


def wait_http(port, timeout=10):
    t = time.time() + timeout
    while time.time() < t:
        try:
            socket.create_connection(("127.0.0.1", port), 0.3).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def wait_window(display, timeout=20, cls="chrom"):
    env = x_env(display)
    t = time.time() + timeout
    while time.time() < t:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls], env=env, capture_output=True,
                               text=True, timeout=5)
        except subprocess.TimeoutExpired:
            continue
        if r.stdout.strip():
            return r.stdout.split()[0]
        time.sleep(0.3)
    return None


def start_env(task_id, run_dir, chromium_args=(), chromium_env=None):
    os.makedirs(run_dir, exist_ok=True)
    display, pids = start_display(run_dir)
    port = free_port()
    srv = subprocess.Popen([sys.executable, os.path.join(HERE, "smoke_page.py"), "--port", str(port),
                            "--out", os.path.join(run_dir, "clicked.json")],
                           stdout=open(os.path.join(run_dir, "page_server.log"), "w"), stderr=subprocess.STDOUT,
                           start_new_session=True)
    pids.append(srv.pid)
    if not wait_http(port):
        stop_env({"pids": pids})
        raise RuntimeError("smoke page server did not start")
    url = f"http://127.0.0.1:{port}/"
    browser = os.environ.get("DESKBENCH_BROWSER", "chromium")
    if browser == "firefox":
        pids.append(start_firefox(display, url, run_dir, chromium_env))
        win = wait_window(display, 40, "firefox")
        time.sleep(4.0)
    else:
        pids.append(start_chromium(display, url, run_dir, chromium_args, chromium_env))
        win = wait_window(display)
        time.sleep(2.0)  # let the first paint finish
    info = {"task_id": task_id, "display": display, "port": port, "url": url, "pids": pids, "run_dir": run_dir,
            "window": win, "env": "smoke_env", "browser": browser}
    with open(os.path.join(run_dir, "env_info.json"), "w") as f:
        json.dump(info, f, indent=1)
    return info


def stop_env(info):
    for pid in reversed(info.get("pids", [])):
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    time.sleep(0.5)
    for pid in info.get("pids", []):
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for name in ("chrome-profile", "firefox-profile"):
        profile = os.path.join(info.get("run_dir", ""), name)
        if info.get("run_dir") and os.path.isdir(profile):
            shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    i = start_env("smoke", sys.argv[1])
    print(json.dumps(i))
    try:
        signal.pause()
    except KeyboardInterrupt:
        pass
    finally:
        stop_env(i)
