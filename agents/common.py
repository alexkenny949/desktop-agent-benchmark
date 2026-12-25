"""Shared helpers for the agent adapters (agents/<name>/run.py). Standard library only."""
import json
import os
import signal
import subprocess
import time

DESK = "/opt/data/deskbench"
SYSROOT = f"{DESK}/sysroot"
DUMMY_KEY = "sk-deskbench-dummy-key"  # agents never see the real key; the proxy injects it

# Variables that could carry a real key or point an agent at another endpoint.
SCRUB = ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
         "DEEPSEEK_API_KEY", "NEBIUS_API_KEY", "OPENAI_BASE_URL", "OPENAI_COMPATIBLE_API_KEY", "OLLAMA_API_KEY",
         "AI_GATEWAY_API_KEY", "TYPESAFE_API_KEY", "DASHSCOPE_API_KEY", "DEEPGRAM_API_KEY", "CLAUDE_API_KEY",
         "WAYLAND_DISPLAY", "SESSION_MANAGER", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY", "LD_PRELOAD",
         "http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")


def base_env(display, home):
    """A clean environment for an agent process: private display, private HOME, sysroot tools, no keys."""
    env = {k: v for k, v in os.environ.items() if k not in SCRUB and not k.startswith(("FREEFALL_", "NANOSKYDIVE_"))}
    env["PATH"] = f"{SYSROOT}/usr/bin:{SYSROOT}/usr/sbin:/usr/local/bin:/usr/bin:/bin"
    libs = [f"{SYSROOT}/usr/lib/x86_64-linux-gnu", f"{SYSROOT}/lib/x86_64-linux-gnu", f"{SYSROOT}/usr/lib"]
    env["LD_LIBRARY_PATH"] = ":".join(libs)
    env["XKB_CONFIG_ROOT"] = "/usr/share/X11/xkb"
    env["DISPLAY"] = display
    env["HOME"] = home
    env["XDG_CONFIG_HOME"] = os.path.join(home, ".config")
    env["XDG_CACHE_HOME"] = os.path.join(home, ".cache")
    env["XDG_DATA_HOME"] = os.path.join(home, ".local", "share")
    env["XDG_RUNTIME_DIR"] = os.path.join(home, "xdg-runtime")
    env["XDG_SESSION_TYPE"] = "x11"
    env["GDK_BACKEND"] = "x11"
    env["QT_QPA_PLATFORM"] = "xcb"
    env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"
    for d in (env["XDG_CONFIG_HOME"], env["XDG_CACHE_HOME"], env["XDG_DATA_HOME"], env["XDG_RUNTIME_DIR"]):
        os.makedirs(d, exist_ok=True)
    os.chmod(env["XDG_RUNTIME_DIR"], 0o700)
    return env


def run_logged(cmd, env, log_path, timeout, cwd=None, stdin=subprocess.DEVNULL):
    """Run cmd in its own process group with stdout+stderr to log_path.
    Returns (exit_code, seconds, timed_out). On timeout: SIGINT, then SIGTERM, then SIGKILL to the group."""
    t0 = time.time()
    with open(log_path, "ab") as log:
        log.write(f"$ {' '.join(cmd)}\n".encode())
        log.flush()
        p = subprocess.Popen(cmd, env=env, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, stdin=stdin,
                             start_new_session=True)
        timed_out = False
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            for sig, wait in ((signal.SIGINT, 5), (signal.SIGTERM, 5), (signal.SIGKILL, 5)):
                try:
                    os.killpg(p.pid, sig)
                except ProcessLookupError:
                    break
                try:
                    p.wait(timeout=wait)
                    break
                except subprocess.TimeoutExpired:
                    continue
        # leftover children in the group (helpers the agent started)
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    return p.returncode, round(time.time() - t0, 2), timed_out


# ------------------------------------------------------------------------------------------ agent process isolation
# Phase B (2026-12-24): every agent process gets an ALLOWLISTED environment (base_env alone passes the caller's
# environment minus a blocklist), a PATH that holds only the programs it may start, and the audit-hook sandbox in
# agents/sandbox/sitecustomize.py (file, exec and network allowlists inside the agent's own interpreter).
SANDBOX_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sandbox")
AGENT_ENV_ALLOW = {"PATH", "LD_LIBRARY_PATH", "XKB_CONFIG_ROOT", "DISPLAY", "HOME", "GDK_BACKEND", "QT_QPA_PLATFORM",
                   "NO_PROXY", "no_proxy", "LANG", "LANGUAGE", "TZ", "TERM", "USER", "LOGNAME"}
SYSTEM_READ_FILES = ("/etc/localtime", "/etc/mime.types", "/etc/hosts", "/etc/resolv.conf", "/etc/nsswitch.conf",
                     "/etc/os-release", "/etc/host.conf", "/etc/gai.conf")
SYSTEM_READ_ROOTS = ("/usr", "/etc/ssl", "/etc/pki", "/etc/ca-certificates", "/etc/fonts", "/tmp/.X11-unix",
                     "/sys/devices/system/cpu", "/dev/urandom", "/dev/random")
LDCONFIG = "/sbin/ldconfig"    # ctypes.util.find_library (used by mss and pynput/Xlib helpers) runs "ldconfig -p"


def agent_process_env(display, home, extra=None):
    """base_env() filtered to an allowlist, with a private TMPDIR and PATH set to HOME/bin (filled by
    sandbox_policy with the allowed programs only)."""
    full = base_env(display, home)
    env = {k: v for k, v in full.items() if k in AGENT_ENV_ALLOW or k.startswith(("XDG_", "LC_"))}
    env["TMPDIR"] = os.path.join(home, "tmp")
    os.makedirs(env["TMPDIR"], exist_ok=True)
    env["PATH"] = os.path.join(home, "bin")
    os.makedirs(env["PATH"], exist_ok=True)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update(extra or {})
    return env


def sandbox_policy(env, outdir, home, proxy_url, read_roots=(), write_roots=(), write_files=(), programs=(),
                   mode="enforce", name="agent_sandbox"):
    """Write the audit-hook policy for one agent process into outdir and wire it into env (in place).
    programs: absolute paths of the only executables the agent may start (linked into HOME/bin)."""
    import urllib.parse
    port = urllib.parse.urlsplit(proxy_url).port
    bindir = env["PATH"]
    for prog in programs:
        link = os.path.join(bindir, os.path.basename(prog))
        if not os.path.lexists(link):
            os.symlink(prog, link)
    pol = {"mode": mode, "log": os.path.join(outdir, name + ".jsonl"),
           "read_roots": [home, *read_roots, *SYSTEM_READ_ROOTS],
           "read_files": list(SYSTEM_READ_FILES),
           "write_roots": [home, *write_roots],
           "write_files": ["/dev/null", *write_files],
           "exec_allow": [LDCONFIG, *programs],
           "connect_allow": [["127.0.0.1", port]] if port else [],
           "unix_allow_prefixes": ["/tmp/.X11-unix/X"],
           "resolve_allow": ["127.0.0.1", "localhost", "::1"]}
    path = os.path.join(outdir, name + "_policy.json")
    write_json(path, pol)
    env["PYTHONPATH"] = SANDBOX_DIR
    env["DESKBENCH_SANDBOX_POLICY"] = path
    return path


def write_json(path, obj):
    with open(path, "w") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write("\n")


def write_text(path, text):
    with open(path, "w") as f:
        f.write(text)
