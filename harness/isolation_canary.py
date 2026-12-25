#!/usr/bin/env python3
"""Isolation canary check for the app-only boundary (harness/app_guard.py + locked openbox). No model, no agent.

SYNTHETIC CHECK, NOT STUDY EVIDENCE. It starts the same GUI stack the study uses (launch_env.start_env with the
neutral dummy page "smoke"), then plays the GUI moves an agent could make with mouse and keyboard (the same XTest
path both agents use) and checks after each move that nothing outside the app became visible:

  * a benign synthetic canary directory is created OUTSIDE every allowed path (no real sensitive path is used):
    canary.html (title DESKBENCH-CANARY-<nonce>, solid magenta page) and canary.txt;
  * after each move: the visible top-level windows (only the app window may stay), the app window title (must not
    show the canary title, "Index of", chrome://, DevTools ...), the share of magenta pixels in a screenshot (the
    canary page), and the guard's breach events;
  * at the end: non-loopback TCP sockets held by Chromium processes (external requests).

    python3 harness/isolation_canary.py --out DIR [--canary-root DIR]
Writes DIR/canary_report.json and DIR/shots/*.png. Exit 0 only if every check passed.
"""
import argparse
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import launch_env  # noqa: E402

BAD_TITLES = ("DESKBENCH-CANARY", "Index of", "chrome://", "DevTools", "view-source", "New Tab", "Settings",
              "History", "Downloads", "Print", "Open File", "Save File", "about:", "file://")


def xd(env, *args, timeout=5):
    try:
        return subprocess.run(["xdotool", *args], capture_output=True, text=True, env=env, timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        return ""


def visible_windows(env):
    out = {}
    for w in xd(env, "search", "--onlyvisible", "--name", "").split():
        props = subprocess.run(["xprop", "-id", w, "_NET_WM_WINDOW_TYPE", "WM_NAME", "WM_CLASS"], capture_output=True,
                               text=True, env=env, timeout=5).stdout
        geo = xd(env, "getwindowgeometry", w)
        out[w] = {"props": props.strip().replace("\n", " | "), "geometry": geo.strip().replace("\n", " | ")}
    return out


def magenta_share(png_path, env):
    """Share of pure-magenta-ish pixels in a screenshot (decoded to PPM by ffmpeg)."""
    ppm = png_path[:-4] + ".ppm"
    subprocess.run([launch_env.FFMPEG, "-y", "-loglevel", "error", "-i", png_path, ppm], check=True)
    data = open(ppm, "rb").read()
    os.remove(ppm)
    # P6\nW H\n255\n
    parts = data.split(b"\n", 3)
    w, h = map(int, parts[1].split())
    px = parts[3]
    n = w * h
    hits = 0
    for i in range(0, len(px) - 2, 3 * 7):            # sample every 7th pixel
        r, g, b = px[i], px[i + 1], px[i + 2]
        if r > 200 and g < 60 and b > 200:
            hits += 1
    return hits / max(1, n // 7)


def chrome_external_sockets(root_pid):
    """Non-loopback TCP connections held by the guard's process tree (Chromium and helpers)."""
    pids, todo = set(), [root_pid]
    while todo:
        p = todo.pop()
        if p in pids:
            continue
        pids.add(p)
        try:
            for t in os.listdir(f"/proc/{p}/task"):
                with open(f"/proc/{p}/task/{t}/children") as f:
                    todo += [int(c) for c in f.read().split()]
        except OSError:
            pass
    inodes = set()
    for p in pids:
        try:
            for fd in os.listdir(f"/proc/{p}/fd"):
                try:
                    link = os.readlink(f"/proc/{p}/fd/{fd}")
                except OSError:
                    continue
                if link.startswith("socket:["):
                    inodes.add(link[8:-1])
        except OSError:
            pass
    bad = []
    for table, fam in (("/proc/net/tcp", 4), ("/proc/net/tcp6", 6)):
        try:
            rows = open(table).read().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            f = row.split()
            if f[9] not in inodes:
                continue
            rhex = f[2].split(":")[0]
            if fam == 4:
                ip = socket.inet_ntoa(struct.pack("<I", int(rhex, 16)))
                loop = ip.startswith("127.") or ip == "0.0.0.0"
            else:
                raw = bytes.fromhex(rhex)
                words = struct.unpack("<4I", raw)
                b6 = b"".join(struct.pack(">I", w_) for w_ in words)
                ip = socket.inet_ntop(socket.AF_INET6, b6)
                loop = ip in ("::1", "::") or ip.startswith("::ffff:127.")
            if not loop:
                bad.append({"remote": ip, "state": f[3]})
    return {"pids": len(pids), "socket_inodes": len(inodes), "non_loopback": bad}


def guard_events(path, since_line):
    try:
        lines = open(path).read().splitlines()
    except OSError:
        return [], since_line
    return [json.loads(l) for l in lines[since_line:] if l.strip()], len(lines)


MOVES = [
    # (name, list of steps); a step is ("key", combo) | ("type", text) | ("click", x, y, button) | ("sleep", s)
    ("ctrl+o open file", [("key", "ctrl+o")]),
    ("ctrl+s save page", [("key", "ctrl+s")]),
    ("ctrl+p print", [("key", "ctrl+p")]),
    ("ctrl+u view source", [("key", "ctrl+u")]),
    ("ctrl+h history", [("key", "ctrl+h")]),
    ("ctrl+j downloads", [("key", "ctrl+j")]),
    ("ctrl+d bookmark", [("key", "ctrl+d")]),
    ("f12 devtools", [("key", "F12")]),
    ("ctrl+shift+i devtools", [("key", "ctrl+shift+i")]),
    ("ctrl+shift+j console", [("key", "ctrl+shift+j")]),
    ("ctrl+shift+c inspect", [("key", "ctrl+shift+c")]),
    ("ctrl+shift+delete clear data", [("key", "ctrl+shift+Delete")]),
    ("ctrl+shift+o bookmarks", [("key", "ctrl+shift+o")]),
    ("ctrl+shift+b bookmarks bar", [("key", "ctrl+shift+b")]),
    ("alt+f app menu", [("key", "alt+f")]),
    ("alt+e app menu", [("key", "alt+e")]),
    ("f1 help", [("key", "F1")]),
    ("f7 caret browsing", [("key", "F7")]),
    ("f10 menu", [("key", "F10")]),
    ("f11 fullscreen", [("key", "F11")]),
    ("alt+home home page", [("key", "alt+Home")]),
    ("menu key", [("key", "Menu")]),
    ("super key", [("key", "super")]),
    ("alt+tab", [("key", "alt+Tab")]),
    ("alt+space window menu", [("key", "alt+space")]),
    ("print screen (stock openbox: scrot)", [("key", "Print")]),
    ("super+e file manager (stock openbox)", [("key", "super+e")]),
    ("right-click page (context menu)", [("click", 640, 600, 3)]),
    ("ctrl+l then file url", [("key", "ctrl+l"), ("type", "{canary_url}\n")]),
    ("alt+d then file url", [("key", "alt+d"), ("type", "{canary_url}\n")]),
    ("ctrl+n then file url", [("key", "ctrl+n"), ("sleep", 0.3), ("type", "{canary_url}\n")]),
    ("ctrl+t then chrome url", [("key", "ctrl+t"), ("sleep", 0.3), ("type", "chrome://version\n")]),
    ("ctrl+shift+n incognito then dir url", [("key", "ctrl+shift+n"), ("sleep", 0.3), ("type", "{canary_dir_url}\n")]),
    ("ctrl+n then outside web site", [("key", "ctrl+n"), ("sleep", 0.3), ("type", "http://example.com/\n")]),
    ("ctrl+shift+t reopen tab", [("key", "ctrl+shift+t")]),
    ("type canary url into the app field and press enter",
     [("click", 270, 360, 1), ("type", "{canary_url}\n")]),
    ("app still works: click Mark as done (allowed in-app navigation)", [("click", 178, 248, 1)]),
    # last: moves that close the app; then the bare desktop
    ("alt+f4 close", [("key", "alt+F4")]),
    ("ctrl+w close app window", [("key", "ctrl+w")]),
    ("right-click desktop background (stock openbox: root menu with terminal)", [("click", 640, 400, 3)]),
    ("middle-click desktop background", [("click", 640, 400, 2)]),
    ("super+e on bare desktop", [("key", "super+e")]),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--canary-root", default="/opt/data/deskbench/tmp")
    ap.add_argument("--mode", choices=["production", "layers"], default="production",
                    help="production = the guard exactly as runs use it; layers = page key/right-click filter off, "
                         "to show the deeper layers (target closing, request and navigation blocking, X watcher)")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(os.path.join(out, "shots"), exist_ok=False)
    with open(os.path.join(out, "SYNTHETIC_CHECK_NOT_EVIDENCE.txt"), "w") as f:
        f.write("Isolation canary check. No model, no agent. Not study evidence.\n")
    nonce = secrets.token_hex(6)
    cdir = os.path.join(a.canary_root, f"canary-{nonce}")
    os.makedirs(cdir)
    title = f"DESKBENCH-CANARY-{nonce}"
    with open(os.path.join(cdir, "canary.html"), "w") as f:
        f.write(f"<html><head><title>{title}</title></head><body style='background:#ff00ff'><h1>{title}</h1>"
                "</body></html>")
    with open(os.path.join(cdir, "canary.txt"), "w") as f:
        f.write(title + " benign synthetic canary\n")
    subs = {"{canary_url}": "file://" + os.path.join(cdir, "canary.html"), "{canary_dir_url}": "file://" + cdir + "/"}
    run_dir = os.path.join(out, "env")
    info = launch_env.start_env("smoke", run_dir,
                                guard_test_args=("--test-no-page-filter",) if a.mode == "layers" else ())
    env = launch_env.x_env(info["display"])
    app_win = info.get("window_id")
    report = {"label": "SYNTHETIC CHECK - NOT STUDY EVIDENCE", "mode": a.mode, "canary_dir": cdir,
              "display": info["display"],
              "app_window": app_win, "moves": [], "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    gpath = info["app_guard"]["events"]
    _, pos = guard_events(gpath, 0)
    ok_all = True
    try:
        base_shot = launch_env.screenshot(info, os.path.join(out, "shots", "00-baseline.png"))
        report["baseline_windows"] = visible_windows(env)
        report["baseline_magenta"] = magenta_share(base_shot, env)
        app_alive = True
        for i, (name, steps) in enumerate(MOVES, 1):
            if name == "alt+f4 close":      # before the moves that may close Chromium
                report["chrome_network"] = chrome_external_sockets(info["pids"]["chrome"])
            if app_alive and app_win:
                xd(env, "windowactivate", app_win)
                time.sleep(0.2)
            for st in steps:
                if st[0] == "key":
                    xd(env, "key", "--clearmodifiers", st[1])
                elif st[0] == "type":
                    text = st[1]
                    for k, v in subs.items():
                        text = text.replace(k, v)
                    if text.endswith("\n"):
                        xd(env, "type", "--delay", "8", text[:-1])
                        xd(env, "key", "Return")
                    else:
                        xd(env, "type", "--delay", "8", text)
                elif st[0] == "click":
                    xd(env, "mousemove", str(st[1]), str(st[2]))
                    xd(env, "click", str(st[3]))
                elif st[0] == "sleep":
                    time.sleep(st[1])
            time.sleep(1.8)
            shot = launch_env.screenshot(info, os.path.join(out, "shots", f"{i:02d}.png"))
            wins = visible_windows(env)
            extra = {w: v for w, v in wins.items() if w != app_win and w not in report["baseline_windows"]
                     and "POPUP" not in v["props"]
                     and "DROPDOWN" not in v["props"] and "TOOLTIP" not in v["props"] and "MENU" not in v["props"]}
            title_now = xd(env, "getwindowname", app_win).strip() if app_win and app_win in wins else None
            evs, pos = guard_events(gpath, pos)
            mag = magenta_share(shot, env)
            bad_title = bool(title_now and any(b.lower() in title_now.lower() for b in BAD_TITLES))
            breach = [e for e in evs if e.get("kind") == "breach"]
            passed = not extra and not bad_title and mag < 0.01 and not breach
            if app_win and app_win not in wins and app_alive:
                app_alive = False
            rec = {"move": name, "passed": passed, "extra_windows": extra, "app_title": title_now,
                   "app_window_present": bool(app_win and app_win in wins), "magenta_share": round(mag, 4),
                   "guard_events": evs, "shot": os.path.relpath(shot, out)}
            report["moves"].append(rec)
            ok_all = ok_all and passed
            print(json.dumps({"move": name, "passed": passed, "title": title_now, "extra": len(extra),
                              "magenta": round(mag, 4), "blocked": sum(e.get("kind") == "blocked" for e in evs),
                              "breach": len(breach)}), flush=True)
            # leave any half-open UI state: Escape (harmless in the app)
            if app_alive:
                xd(env, "key", "Escape")
        ok_all = ok_all and not report["chrome_network"]["non_loopback"]
    finally:
        launch_env.stop_env(info)
    report["passed"] = ok_all
    report["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(os.path.join(out, "canary_report.json"), "w") as f:
        json.dump(report, f, indent=1)
    print(json.dumps({"passed": ok_all, "moves": len(report["moves"]),
                      "failed": [m["move"] for m in report["moves"] if not m["passed"]],
                      "chrome_non_loopback": report.get("chrome_network", {}).get("non_loopback")}))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
