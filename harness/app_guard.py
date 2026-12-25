#!/usr/bin/env python3
"""App-only boundary for the browser under test. Standard library only.

The agents see and act on one thing: the office web app in a Chromium --app window on a private Xvfb display.
Chromium itself can reach much more (file:// pages, chrome:// pages, DevTools, new windows with an address bar,
open/save/print dialogs that browse the file system, outside web sites). Chromium for Testing ignores
command-line policy and managed policy needs root, so this guard enforces the boundary over the DevTools
protocol on a private pipe (--remote-debugging-pipe: no TCP port, so no other process can attach):

  network     every request of every page is paused (Fetch domain) and only the app origin is let through;
              file://, http(s) to any other host, view-source subloads etc. fail with ERR_BLOCKED_BY_CLIENT.
              Browser-level traffic is cut by a dead proxy and a resolver that maps every host to NOTFOUND.
  navigation  a main-frame navigation to anything but the app origin (chrome://, data:, devtools://, about: ...)
              is cancelled by navigating back to the last app page; if one ever commits it is recorded as a
              breach.
  windows     every new target (new window or tab from Ctrl+N/Ctrl+T, DevTools, popups) is auto-attached paused
              and closed before it runs. An X watcher closes any other new top-level window (GTK dialogs) and
              records it. Popup menus and select dropdowns of the app window are allowed.
  keyboard    a capture-phase key filter in the app page swallows browser shortcuts that open non-app surfaces
              (Ctrl+O/S/P/U/H/J/D/L/N/T, Ctrl+Shift+I/J/C/Delete, F1-F12 except F5, Alt+letter, the menu key).
              Editing and navigation keys (Ctrl+A/C/V/X/Z/Y, Ctrl+F/G, Ctrl+R, F5, arrows, Tab, Enter ...)
              pass through unchanged. The right-click menu (Inspect, View source, Save as, Print) is suppressed.
  files       file chooser dialogs are intercepted (never shown), downloads are denied, window.print is a no-op.

Events go to --events (JSONL). kind "blocked" = an attempt that was stopped; kind "breach" = something outside
the app became visible or stayed open; kind "error" = the guard itself failed. On a breach the guard kills
Chromium (fail closed) so the agent sees an empty screen and the run is marked by the harness.

    python3 harness/app_guard.py --chrome BIN --profile DIR --url START_URL --events F --ready F [--display :N]
"""
import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import urllib.parse

# Browser-level network cut: no DNS for any name except loopback, and a proxy that refuses connections. Loopback
# (the app) bypasses the proxy through Chromium's implicit loopback rule; do NOT add "<-loopback>" (it removes it).
DEAD_PROXY = "http://127.0.0.1:9"
NET_ARGS = ["--proxy-server=" + DEAD_PROXY,
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"]
ALLOWED_WINDOW_TYPES = {"_NET_WM_WINDOW_TYPE_POPUP_MENU", "_NET_WM_WINDOW_TYPE_DROPDOWN_MENU",
                        "_NET_WM_WINDOW_TYPE_MENU", "_NET_WM_WINDOW_TYPE_TOOLTIP", "_NET_WM_WINDOW_TYPE_COMBO",
                        "_NET_WM_WINDOW_TYPE_DND"}
BREACH_WINDOW_SECONDS = 2.0     # an unexpected top-level window still visible after this is a breach

# Key filter injected into every document of the app page (before the app's own scripts run).
LOCK_JS = r"""(() => {
  if (window.__deskbenchLock) return; window.__deskbenchLock = true;
  const CTRL_OK = new Set(['a','c','v','x','z','y','f','g','r','0','=','-','+','arrowleft','arrowright','arrowup',
    'arrowdown','home','end','backspace','delete','enter','tab',' ','control','shift','pageup','pagedown']);
  const CTRL_SHIFT_OK = new Set(['z','g','arrowleft','arrowright','arrowup','arrowdown','home','end','control','shift',
    'tab']);
  const ALT_OK = new Set(['arrowleft','arrowright','alt','shift','control']);
  function report(what) { try { console.debug('deskbench-guard-key ' + what); } catch (e) {} }
  addEventListener('keydown', (e) => {
    const k = (e.key || '').toLowerCase();
    let block = false;
    if (/^f([1-9]|1[0-9]|2[0-4])$/.test(k)) block = (k !== 'f5');
    else if (k === 'contextmenu' || k === 'meta' || k === 'os' || e.metaKey) block = true;
    else if (e.ctrlKey && e.altKey) block = true;
    else if (e.ctrlKey && e.shiftKey) block = !CTRL_SHIFT_OK.has(k);
    else if (e.ctrlKey) block = !CTRL_OK.has(k);
    else if (e.altKey) block = !ALT_OK.has(k);
    if (block) { e.preventDefault(); e.stopImmediatePropagation(); report(k); }
  }, true);
  addEventListener('keyup', (e) => { if ((e.key || '') === 'Alt') e.preventDefault(); }, true);
  addEventListener('contextmenu', (e) => { e.preventDefault(); report('contextmenu'); }, true);
  const editable = (t) => t && (t.isContentEditable || /^(INPUT|TEXTAREA)$/.test(t.tagName || ''));
  addEventListener('dragover', (e) => { if (!editable(e.target)) e.preventDefault(); }, true);
  addEventListener('drop', (e) => { if (!editable(e.target)) { e.preventDefault(); report('drop'); } }, true);
  window.print = function () { report('print'); };
  window.open = function () { report('window.open'); return null; };
})();"""


SYSROOT = "/opt/data/deskbench/sysroot"


def tool_env(display=None):
    """Environment for xdotool/xprop from the user-space sysroot (same as harness/launch_env.py x_env)."""
    env = dict(os.environ)
    env["PATH"] = "%s/usr/bin:%s" % (SYSROOT, env.get("PATH", "/usr/bin:/bin"))
    env["LD_LIBRARY_PATH"] = ":".join([SYSROOT + "/usr/lib/x86_64-linux-gnu", SYSROOT + "/lib/x86_64-linux-gnu",
                                       SYSROOT + "/usr/lib"])
    env["XKB_CONFIG_ROOT"] = "/usr/share/X11/xkb"
    if display:
        env["DISPLAY"] = display
    return env


def origin_of(url):
    u = urllib.parse.urlsplit(url)
    return f"{u.scheme}://{u.netloc}"


def is_app_url(url, origin):
    return url == origin or url.startswith(origin + "/") or url.startswith(origin + "?")


class Guard:
    def __init__(self, chrome, profile, url, events_path, display=None, chrome_log=None, extra_args=(), x_env=None,
                 page_filter=True):
        self.page_filter = page_filter   # False only in the canary check, to test the deeper layers on their own
        self.chrome, self.profile, self.start_url = chrome, profile, url
        self.origin = origin_of(url)
        self.last_app_url = url
        self.display, self.x_env = display, x_env
        self.events_f = open(events_path, "a", buffering=1)
        self.chrome_log = chrome_log
        self.extra_args = list(extra_args)
        self.mid = 0
        self.lock = threading.Lock()
        self.pending = {}
        self.app_target = None
        self.app_session = None
        self.sessions = {}          # sessionId -> targetInfo
        self.closed_targets = set()
        self.stop = threading.Event()
        self.counts = {"blocked": 0, "breach": 0, "error": 0}
        self.proc = None
        self.app_window = None
        self.known_windows = {}

    # -------------------------------------------------------------- events
    def event(self, kind, what, **kw):
        rec = {"t": round(time.time(), 3), "kind": kind, "what": what, **kw}
        with self.lock:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.events_f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if kind == "breach":
            self.fail_closed(what)

    def fail_closed(self, why):
        """Something outside the app got through: kill Chromium so nothing more can be seen or done."""
        try:
            self.events_f.write(json.dumps({"t": round(time.time(), 3), "kind": "fail_closed", "what": why}) + "\n")
        except ValueError:
            pass
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.kill()   # renderers and helpers die with the browser process
            except ProcessLookupError:
                pass

    # -------------------------------------------------------------- CDP plumbing
    def launch(self):
        r1, w1 = os.pipe()   # guard -> chrome (chrome reads fd 3)
        r2, w2 = os.pipe()   # chrome -> guard (chrome writes fd 4)

        def child():
            os.dup2(r1, 3)
            os.dup2(w2, 4)
        cmd = [self.chrome, "--app=" + self.start_url, "--user-data-dir=" + self.profile, "--remote-debugging-pipe",
               *NET_ARGS, *self.extra_args]
        env = dict(os.environ)
        if self.display:
            env["DISPLAY"] = self.display
        log = open(self.chrome_log, "ab") if self.chrome_log else subprocess.DEVNULL
        self.proc = subprocess.Popen(cmd, pass_fds=(3, 4), preexec_fn=child, stdout=log, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, env=env)  # same process group as the guard
        os.close(r1)
        os.close(w2)
        self.wfd = w1
        self.rf = os.fdopen(r2, "rb", buffering=0)
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        buf = b""
        while True:
            try:
                chunk = self.rf.read(1 << 16)
            except OSError:
                chunk = b""
            if not chunk:
                self.stop.set()
                return
            buf += chunk
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if "id" in msg:
                    q = self.pending.pop(msg["id"], None)
                    if q is not None:
                        q.put(msg)
                else:
                    try:
                        self.on_event(msg)
                    except Exception as e:  # never let one bad event stop the guard
                        self.event("error", "event handler failed", error=f"{type(e).__name__}: {e}")

    def send(self, method, params=None, session=None, wait=True, timeout=10):
        with self.lock:
            self.mid += 1
            i = self.mid
            q = queue.Queue() if wait else None
            if q is not None:
                self.pending[i] = q
            msg = {"id": i, "method": method, "params": params or {}}
            if session:
                msg["sessionId"] = session
            try:
                os.write(self.wfd, json.dumps(msg).encode() + b"\0")
            except OSError as e:
                self.pending.pop(i, None)
                raise RuntimeError(f"cdp pipe closed: {e}")
        if q is None:
            return None
        try:
            r = q.get(timeout=timeout)
        except queue.Empty:
            raise RuntimeError(f"cdp timeout: {method}")
        if "error" in r:
            raise RuntimeError(f"cdp error {method}: {r['error']}")
        return r.get("result", {})

    # -------------------------------------------------------------- policy
    def close_target(self, target_id, why, url=""):
        if target_id in self.closed_targets:
            return
        self.closed_targets.add(target_id)
        self.event("blocked", why, url=url)
        try:
            self.send("Target.closeTarget", {"targetId": target_id}, wait=False)
        except RuntimeError as e:
            self.event("breach", "could not close a new target", error=str(e), url=url)

    def configure_app_session(self, sid):
        self.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]}, sid)
        self.send("Page.enable", {}, sid)
        self.send("Page.setInterceptFileChooserDialog", {"enabled": True}, sid)
        if self.page_filter:
            self.send("Page.addScriptToEvaluateOnNewDocument", {"source": LOCK_JS, "runImmediately": True}, sid)
            self.send("Runtime.evaluate", {"expression": LOCK_JS}, sid)

    def on_event(self, msg):
        m, p, sid = msg.get("method"), msg.get("params", {}), msg.get("sessionId")
        if m == "Target.attachedToTarget":
            info, child = p["targetInfo"], p["sessionId"]
            self.sessions[child] = info
            ttype, url = info.get("type"), info.get("url", "")
            self.event("info", "attached", type=ttype, url=url[:200], waiting=p.get("waitingForDebugger"))
            if ttype == "page" and self.app_target is None:
                # The first page is the --app window itself (pointed at the app by the command line).
                self.app_target, self.app_session = info["targetId"], child
                threading.Thread(target=self._setup_app, args=(child, p.get("waitingForDebugger")),
                                 daemon=True).start()
            elif ttype in ("page", "tab", "other", "webview", "background_page", "app"):
                self.close_target(info["targetId"], f"new {ttype} target closed before it ran", url=url)
            else:
                # Workers and iframes of the app page: same network rules, then let them run.
                def go():
                    try:
                        self.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]}, child)
                    except RuntimeError:
                        pass
                    try:
                        self.send("Runtime.runIfWaitingForDebugger", {}, child, wait=False)
                    except RuntimeError:
                        pass
                threading.Thread(target=go, daemon=True).start()
        elif m == "Target.targetCreated":
            info = p["targetInfo"]
            if self.app_target and info["targetId"] != self.app_target and info.get("type") in (
                    "page", "other", "webview", "background_page", "app") and not info.get("attached"):
                # not auto-attached (e.g. a DevTools window): close it as well
                self.close_target(info["targetId"], f"new {info.get('type')} target closed", url=info.get("url", ""))
        elif m == "Fetch.requestPaused":
            url = p["request"]["url"]
            rid = p["requestId"]
            if is_app_url(url, self.origin):
                self.send("Fetch.continueRequest", {"requestId": rid}, sid, wait=False)
            else:
                self.event("blocked", "request outside the app", url=url[:300])
                self.send("Fetch.failRequest", {"requestId": rid, "errorReason": "BlockedByClient"}, sid, wait=False)
        elif m in ("Page.frameStartedNavigating", "Page.frameRequestedNavigation") and sid == self.app_session:
            url = p.get("url", "")
            if self._is_main_frame(p) and not is_app_url(url, self.origin):
                self.event("blocked", "navigation outside the app cancelled", url=url[:300])
                self.send("Page.navigate", {"url": self.last_app_url}, sid, wait=False)
        elif m == "Page.frameNavigated" and sid == self.app_session:
            fr = p.get("frame", {})
            if fr.get("parentId"):
                return
            url = fr.get("url", "")
            if is_app_url(url, self.origin):
                self.last_app_url = url
            elif url.startswith("chrome-error://"):
                # our own block page (a blocked request): go back to the app
                self.send("Page.navigate", {"url": self.last_app_url}, sid, wait=False)
            else:
                self.event("breach", "a non-app page committed in the app window", url=url[:300])
        elif m == "Page.fileChooserOpened":
            self.event("blocked", "file chooser intercepted (never shown)")
        elif m == "Page.downloadWillBegin" or m == "Browser.downloadWillBegin":
            self.event("blocked", "download denied", url=p.get("url", "")[:300])
        elif m == "Target.detachedFromTarget":
            self.sessions.pop(p.get("sessionId"), None)
        elif m == "Inspector.detached" and sid == self.app_session:
            self.event("info", "inspector detached from the app page", reason=p.get("reason"))

    def _is_main_frame(self, p):
        fid = p.get("frameId")
        return fid is None or fid == getattr(self, "main_frame_id", fid)

    def _setup_app(self, sid, waiting):
        try:
            self.configure_app_session(sid)
            tree = self.send("Page.getFrameTree", {}, sid)
            self.main_frame_id = tree["frameTree"]["frame"]["id"]
            if waiting:
                self.send("Runtime.runIfWaitingForDebugger", {}, sid)
            # reload once so the key filter is in place from the first paint of the document the agent sees
            self.send("Page.reload", {"ignoreCache": True}, sid)
            self.app_ready.set()
        except Exception as e:
            self.event("error", "app page setup failed", error=f"{type(e).__name__}: {e}")

    def setup(self, timeout=30):
        self.app_ready = threading.Event()
        self.send("Browser.setDownloadBehavior", {"behavior": "deny"})
        self.send("Target.setDiscoverTargets", {"discover": True})
        self.send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True})
        t0 = time.time()
        while self.app_target is None and time.time() - t0 < timeout:
            # the --app page may already exist and be missed by auto-attach: attach to it explicitly
            for info in self.send("Target.getTargets").get("targetInfos", []):
                if info.get("type") == "page" and self.app_target is None and not info.get("attached"):
                    self.send("Target.attachToTarget", {"targetId": info["targetId"], "flatten": True})
            time.sleep(0.2)
        if not self.app_ready.wait(max(1.0, timeout - (time.time() - t0))):
            raise RuntimeError("app page was not configured in time")

    # -------------------------------------------------------------- X windows
    def _x(self, *args, timeout=3):
        try:
            r = subprocess.run(list(args), capture_output=True, text=True, timeout=timeout, env=self.x_env)
            return r.stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""

    def _window_type(self, wid):
        out = self._x("xprop", "-id", wid, "_NET_WM_WINDOW_TYPE", "WM_CLASS", "WM_NAME")
        types = set()
        for line in out.splitlines():
            if line.startswith("_NET_WM_WINDOW_TYPE"):
                types.update(t.strip() for t in line.split("=", 1)[-1].split(","))
        return types, out.replace("\n", " | ")[:300]

    def watch_windows(self, app_window):
        self.app_window = str(app_window) if app_window else None
        base = set(self._x("xdotool", "search", "--onlyvisible", "--name", "").split())
        for w in base:
            self.known_windows[w] = {"first": time.time(), "allowed": True}
        while not self.stop.is_set():
            now = time.time()
            ids = set(self._x("xdotool", "search", "--onlyvisible", "--name", "").split())
            for w in ids:
                if w in self.known_windows:
                    rec = self.known_windows[w]
                    if not rec["allowed"] and not rec.get("breached") and now - rec["first"] > BREACH_WINDOW_SECONDS:
                        rec["breached"] = True
                        self.event("breach", "unexpected window stayed visible", window=w, props=rec["props"])
                    continue
                types, props = self._window_type(w)
                allowed = w == self.app_window or bool(types & ALLOWED_WINDOW_TYPES)
                self.known_windows[w] = {"first": now, "allowed": allowed, "props": props}
                if not allowed:
                    self.event("blocked", "unexpected window closed", window=w, props=props)
                    self._x("xdotool", "windowunmap", w)
            for w in list(self.known_windows):
                if w not in ids and not self.known_windows[w]["allowed"]:
                    self.known_windows.pop(w)
            time.sleep(0.25)

    def summary(self):
        return dict(self.counts)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--events", required=True)
    ap.add_argument("--ready", required=True)
    ap.add_argument("--display")
    ap.add_argument("--chrome-log")
    ap.add_argument("--window-wait", type=float, default=30)
    ap.add_argument("--test-no-page-filter", action="store_true",
                    help="canary check only: leave out the key/right-click filter to test the other layers alone")
    ap.add_argument("chrome_args", nargs="*")
    a = ap.parse_args(argv)
    g = Guard(a.chrome, a.profile, a.url, a.events, a.display, a.chrome_log, a.chrome_args, x_env=tool_env(a.display),
              page_filter=not a.test_no_page_filter)
    if a.test_no_page_filter:
        g.event("info", "TEST MODE: page key/right-click filter is off")

    def bye(*_):
        if g.proc and g.proc.poll() is None:
            try:
                g.proc.terminate()
                g.proc.wait(5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    g.proc.kill()
                except ProcessLookupError:
                    pass
        g.event("info", "guard stopped", counts=g.summary())
        os._exit(0)
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    g.launch()
    try:
        g.setup()
    except Exception as e:
        g.event("error", "guard setup failed", error=f"{type(e).__name__}: {e}")
        bye()
    # The app window: the one visible Chromium window once the page is up.
    win, t0 = None, time.time()
    while win is None and time.time() - t0 < a.window_wait:
        ids = g._x("xdotool", "search", "--onlyvisible", "--class", "chrom").split()
        win = ids[-1] if ids else None
        time.sleep(0.2)
    tmp = a.ready + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"pid": os.getpid(), "chrome_pid": g.proc.pid, "window": win, "origin": g.origin}, f)
    os.replace(tmp, a.ready)
    g.event("info", "guard ready", window=win, origin=g.origin)
    threading.Thread(target=g.watch_windows, args=(win,), daemon=True).start()
    while g.proc.poll() is None:
        time.sleep(0.2)
    g.event("info", "chromium exited", code=g.proc.returncode, counts=g.summary())
    # Keep the guard alive until the harness stops it, so the process group layout stays the same.
    while True:
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
