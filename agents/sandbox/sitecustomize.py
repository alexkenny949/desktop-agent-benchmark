"""deskbench agent sandbox: a Python audit hook loaded into the agent's own interpreter (PYTHONPATH=this dir).

Defence in depth for the agent PROCESS. The agents are reviewed, GUI-only programs (screenshot + XTest mouse and
keyboard; no shell, DOM, file or navigation tools); this hook makes sure that, if any code path in them tried to,
the process still could not:
  * read files outside its allowed roots (its interpreter and packages, its source, its private HOME/TMPDIR, its
    run directory, a few system files) or list such directories;
  * write anywhere but its private HOME/TMPDIR, its run directory and /dev/null;
  * start any program not on the executable allowlist (os.system is always refused);
  * open network connections other than the deskbench model proxy on 127.0.0.1:<port> and the X server socket,
    or resolve any host name other than loopback.
The policy comes from the JSON file named by DESKBENCH_SANDBOX_POLICY, read once at interpreter start, before
any agent code runs. Every refusal raises PermissionError and is appended to the policy's log file. In mode
"log" nothing is refused (used only to measure what a program needs).

This is not a security boundary against hostile native code (ctypes, C extensions and child processes are not
audited; see docs). The GUI-level boundary is harness/app_guard.py; see handoff notes for the residual risks.
Standard library only; must not import anything heavy (it runs inside every agent interpreter).
"""
import json
import os
import sys


def _install():
    path = os.environ.get("DESKBENCH_SANDBOX_POLICY")
    if not path:
        return
    with open(path, encoding="utf-8") as f:
        pol = json.load(f)
    mode = pol.get("mode", "enforce")
    realpath, abspath, sep = os.path.realpath, os.path.abspath, os.sep
    log_fd = os.open(pol["log"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)

    def norm(p):
        if isinstance(p, bytes):
            p = os.fsdecode(p)
        return realpath(abspath(p))

    def roots(items):
        out = []
        for r in items:
            if r:
                r = norm(r)
                out.append(r if r.endswith(sep) else r + sep)
        return tuple(out)

    interp = [sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix,
              os.path.dirname(realpath(sys.executable))]
    read_roots = roots(list(pol.get("read_roots", [])) + list(pol.get("write_roots", [])) + interp)
    read_files = frozenset(norm(p) for p in pol.get("read_files", []))
    write_roots = roots(pol.get("write_roots", []))
    write_files = frozenset(norm(p) for p in pol.get("write_files", ["/dev/null"]))
    exec_allow = frozenset(norm(p) for p in pol.get("exec_allow", []))
    connect_allow = {(h, int(p)) for h, p in pol.get("connect_allow", [])}
    unix_prefixes = tuple(pol.get("unix_allow_prefixes", ["/tmp/.X11-unix/X"]))
    host_allow = frozenset(pol.get("resolve_allow", ["127.0.0.1", "localhost", "::1"]))
    self_proc = "/proc/self/"
    pid_proc = "/proc/%d/" % os.getpid()
    busy = [False]

    def log(kind, detail):
        try:
            os.write(log_fd, (json.dumps({"pid": os.getpid(), "kind": kind, "detail": str(detail)[:1500],
                                          "mode": mode}) + "\n").encode())
        except Exception:
            pass

    def deny(kind, detail):
        log(kind, detail)
        if mode == "enforce":
            raise PermissionError(f"deskbench sandbox refused {kind}: {str(detail)[:200]}")

    def readable(p):
        p2 = p + sep
        return (p in read_files or p in write_files or p2.startswith(read_roots) or p.startswith(self_proc)
                or p.startswith(pid_proc) or p2 in read_roots)

    def writable(p):
        return p in write_files or (p + sep).startswith(write_roots)

    WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def which(name, env):
        if not name:
            return None
        if isinstance(name, bytes):
            name = os.fsdecode(name)
        if sep in name:
            return norm(name)
        search = (env or {}).get("PATH") if isinstance(env, dict) else None
        for d in (search or os.environ.get("PATH", "")).split(os.pathsep):
            cand = os.path.join(d or ".", name)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return norm(cand)
        return None

    def check_exec(exe, args, env):
        name = exe if exe else (args[0] if args else None)
        target = which(name, env)
        if target is None and name and sep not in os.fsdecode(name):
            # Not on the agent's PATH (which holds only allowed programs): the start fails by itself with
            # FileNotFoundError, exactly as it would without the hook. Recorded, not refused.
            log("exec_not_found", name)
            return
        if target not in exec_allow:
            deny("exec", f"{name} -> {target}")

    def hook(event, args):
        if busy[0]:
            return
        busy[0] = True
        try:
            if event == "open":
                p, m, flags = (list(args) + [None, None, None])[:3]
                if isinstance(p, int) or p is None:
                    return
                n = norm(p)
                wants_write = (isinstance(m, str) and any(c in m for c in "wax+")) or bool((flags or 0) & WRITE_FLAGS)
                if wants_write:
                    if not writable(n):
                        deny("write", n)
                elif not readable(n):
                    deny("read", n)
            elif event in ("os.listdir", "os.scandir"):
                p = args[0] if args else None
                if p is None or isinstance(p, int):
                    return
                n = norm(p)
                if not readable(n):
                    deny("listdir", n)
            elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.truncate", "os.utime",
                           "shutil.rmtree", "shutil.copyfile", "shutil.move"):
                cands = [args[0]] if event != "shutil.copyfile" else [args[1]]
                for p in cands:
                    if not isinstance(p, (str, bytes)):
                        continue
                    if event == "os.mkdir" and os.path.isdir(p):
                        continue        # mkdir(exist_ok=True) of an existing dir changes nothing
                    if not writable(norm(p)):
                        deny("write", f"{event} {norm(p)}")
            elif event in ("os.rename", "os.link", "os.symlink"):
                for p in args[:2]:
                    if isinstance(p, (str, bytes)) and not writable(norm(p)):
                        deny("write", f"{event} {norm(p)}")
            elif event == "subprocess.Popen":
                exe, argv, cwd, env = (list(args) + [None] * 4)[:4]
                argv = list(argv) if isinstance(argv, (list, tuple)) else [argv]
                check_exec(exe, argv, env)
            elif event == "os.posix_spawn":
                check_exec(args[0], list(args[1] or []), args[2] if len(args) > 2 else None)
            elif event == "os.exec":
                check_exec(args[0], list(args[1] or []), args[2] if len(args) > 2 else None)
            elif event == "os.spawn":
                check_exec(args[1], list(args[2] or []), args[3] if len(args) > 3 else None)
            elif event in ("os.system", "os.startfile", "pty.spawn", "webbrowser.open"):
                deny("exec", f"{event} {args!r}")
            elif event in ("socket.connect", "socket.sendto"):
                addr = args[1] if len(args) > 1 else None
                if event == "socket.sendto":
                    addr = args[1]
                if isinstance(addr, tuple) and len(addr) >= 2:
                    if (str(addr[0]), int(addr[1])) not in connect_allow:
                        deny("connect", addr)
                elif isinstance(addr, (str, bytes)):
                    a = os.fsdecode(addr) if isinstance(addr, bytes) else addr
                    if not a.lstrip("\0").startswith(tuple(u.lstrip("\0") for u in unix_prefixes)):
                        deny("connect", repr(a))
                else:
                    deny("connect", repr(addr))
            elif event == "socket.getaddrinfo":
                host = args[0]
                if isinstance(host, bytes):
                    host = host.decode("ascii", "replace")
                if host is not None and host not in host_allow:
                    deny("resolve", host)
            elif event == "socket.gethostbyname":
                if args and args[0] not in host_allow:
                    deny("resolve", args[0])
        finally:
            busy[0] = False

    sys.addaudithook(hook)
    log("active", f"{sys.executable} mode={mode} env_names={','.join(sorted(os.environ))}")


_install()
