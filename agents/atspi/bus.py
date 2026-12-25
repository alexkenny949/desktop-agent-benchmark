#!/usr/bin/env python3
"""A private D-Bus session bus plus the AT-SPI accessibility bus for one run (needed by Freefall's Linux client,
whose Background mode acts only through AT-SPI).

start_bus(run_dir, display) -> dict with "env" (variables for Chromium and the agent) and "pids".
stop_bus(info).

Pieces, all from the user-space sysroot (Debian trixie debs):
  dbus-daemon (session bus, config written here)
  at-spi-bus-launcher --launch-immediately  (owns org.a11y.Bus, starts the a11y dbus-daemon)
  at-spi2-registryd (started by the a11y bus on demand, service file written here)
at-spi-bus-launcher has /usr/bin/dbus-daemon and /usr/share/defaults/at-spi2/accessibility.conf compiled in;
pathshim.so (LD_PRELOAD, PATHSHIM_MAP) maps both to files under the sysroot and this run.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
R = "/opt/data/deskbench/sysroot"
SHIM_SRC = os.path.join(HERE, "pathshim.c")
SHIM = "/opt/data/deskbench/agents_bin/freefall/pathshim.so"
# gsettings-desktop-schemas 48.0 compiled with glib-compile-schemas 2.84.4 (install.sh); the launcher reads
# org.gnome.desktop.interface and org.gnome.desktop.a11y. GSETTINGS_BACKEND=memory: no dconf, nothing persisted.
SCHEMAS = "/opt/data/deskbench/agents_bin/freefall/schemas"

SESSION_CONF = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <keep_umask/>
  <listen>unix:dir={sock}</listen>
  <auth>EXTERNAL</auth>
  <servicedir>{services}</servicedir>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""

A11Y_CONF = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>accessibility</type>
  <servicedir>{services}</servicedir>
  <auth>EXTERNAL</auth>
  <listen>unix:dir={sock}</listen>
  <policy context="default">
    <allow send_destination="*"/>
    <allow receive_type="method_call"/>
    <allow receive_type="method_return"/>
    <allow receive_type="error"/>
    <allow receive_type="signal"/>
    <allow own="*"/>
  </policy>
  <limit name="max_incoming_bytes">1000000000</limit>
  <limit name="max_outgoing_bytes">1000000000</limit>
  <limit name="max_message_size">1000000000</limit>
  <limit name="service_start_timeout">120000</limit>
  <limit name="reply_timeout">300000</limit>
</busconfig>
"""

REGISTRY_SERVICE = """[D-BUS Service]
Name=org.a11y.atspi.Registry
Exec={registryd} --use-gnome-session
"""


def sysroot_env(display):
    env = {k: v for k, v in os.environ.items() if k not in ("DBUS_SESSION_BUS_ADDRESS", "LD_PRELOAD")}
    env["PATH"] = f"{R}/usr/bin:{R}/usr/sbin:" + env.get("PATH", "/usr/bin:/bin")
    env["LD_LIBRARY_PATH"] = f"{R}/usr/lib/x86_64-linux-gnu:{R}/lib/x86_64-linux-gnu:{R}/usr/lib"
    if display:
        env["DISPLAY"] = display
    else:
        env.pop("DISPLAY", None)
    env["GSETTINGS_SCHEMA_DIR"] = SCHEMAS
    env["GSETTINGS_BACKEND"] = "memory"
    return env


def build_shim():
    if not os.path.exists(SHIM) or os.path.getmtime(SHIM) < os.path.getmtime(SHIM_SRC):
        os.makedirs(os.path.dirname(SHIM), exist_ok=True)
        subprocess.run(["gcc", "-shared", "-fPIC", "-O2", "-o", SHIM, SHIM_SRC, "-ldl"], check=True)
    return SHIM


def start_bus(run_dir, display):
    d = os.path.join(os.path.abspath(run_dir), "atspi")
    os.makedirs(os.path.join(d, "services"), exist_ok=True)
    os.makedirs(os.path.join(d, "a11y-services"), exist_ok=True)
    # Socket paths must stay under 108 bytes: a short directory in $TMPDIR.
    sock = tempfile.mkdtemp(prefix="dk", dir=os.environ.get("TMPDIR", "/tmp"))
    open(os.path.join(d, "session.conf"), "w").write(SESSION_CONF.format(sock=sock, services=os.path.join(d, "services")))
    a11y_conf = os.path.join(d, "accessibility.conf")
    open(a11y_conf, "w").write(A11Y_CONF.format(sock=sock, services=os.path.join(d, "a11y-services")))
    open(os.path.join(d, "a11y-services", "org.a11y.atspi.Registry.service"), "w").write(
        REGISTRY_SERVICE.format(registryd=f"{R}/usr/libexec/at-spi2-registryd"))
    env = sysroot_env(display)
    env["XDG_RUNTIME_DIR"] = sock  # the launcher puts the a11y bus socket at $XDG_RUNTIME_DIR/at-spi/bus_<display>
    rfd, wfd = os.pipe()
    bus = subprocess.Popen([f"{R}/usr/bin/dbus-daemon", f"--config-file={d}/session.conf", "--nofork",
                            f"--print-address={wfd}"], env=env, pass_fds=(wfd,), start_new_session=True,
                           stdout=open(os.path.join(d, "session-bus.log"), "w"), stderr=subprocess.STDOUT)
    os.close(wfd)
    address = os.read(rfd, 4096).decode().strip().splitlines()[0]
    os.close(rfd)
    env["DBUS_SESSION_BUS_ADDRESS"] = address
    lenv = dict(env, LD_PRELOAD=build_shim(),
                PATHSHIM_MAP=f"/usr/bin/dbus-daemon={R}/usr/bin/dbus-daemon;"
                             f"/usr/share/defaults/at-spi2/accessibility.conf={a11y_conf}")
    launcher = subprocess.Popen([f"{R}/usr/libexec/at-spi-bus-launcher", "--launch-immediately"], env=lenv,
                                start_new_session=True, stdout=open(os.path.join(d, "atspi-launcher.log"), "w"),
                                stderr=subprocess.STDOUT)
    a11y = None
    for _ in range(50):
        r = subprocess.run(["dbus-send", f"--bus={address}", "--print-reply=literal", "--dest=org.a11y.Bus",
                            "/org/a11y/bus", "org.a11y.Bus.GetAddress"], env=env, capture_output=True, text=True,
                           timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            a11y = r.stdout.strip()
            break
        time.sleep(0.1)
    info = {"pids": [launcher.pid, bus.pid], "sock_dir": sock, "session_bus": address, "a11y_bus": a11y,
            "env": {"DBUS_SESSION_BUS_ADDRESS": address, "AT_SPI_BUS_ADDRESS": a11y or "", "ACCESSIBILITY_ENABLED": "1",
                    "NO_AT_BRIDGE": "0", "GTK_A11Y": "atspi"}}
    if not a11y:
        stop_bus(info)
        raise RuntimeError(f"AT-SPI bus did not come up; see {d}/atspi-launcher.log")
    # IsEnabled=true: toolkits (and Chromium) expose their trees only when an assistive technology is on.
    props = ["IsEnabled"] + (["ScreenReaderEnabled"] if os.environ.get("DESKBENCH_ATSPI_SCREENREADER") == "1" else [])
    for prop in props:
        subprocess.run(["dbus-send", f"--bus={address}", "--print-reply", "--dest=org.a11y.Bus", "/org/a11y/bus",
                        "org.freedesktop.DBus.Properties.Set", "string:org.a11y.Status", f"string:{prop}",
                        "variant:boolean:true"], env=env, capture_output=True, timeout=5)
    json.dump(info, open(os.path.join(d, "bus.json"), "w"), indent=1)
    return info


def stop_bus(info):
    for pid in info.get("pids", []):
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    time.sleep(0.3)
    for pid in info.get("pids", []):
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    sock = info.get("sock_dir")
    if sock and os.path.isdir(sock):
        shutil.rmtree(sock, ignore_errors=True)

if __name__ == "__main__":
    i = start_bus(sys.argv[1], sys.argv[2])
    print(json.dumps(i, indent=1))
    stop_bus(i)
