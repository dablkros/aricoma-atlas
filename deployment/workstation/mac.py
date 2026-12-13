#!/usr/bin/env python3
"""Per-user macOS enrollment and LaunchAgent. No shell, browser data or SSH passwords."""
import argparse
import os
from pathlib import Path
import plistlib
import random
import re
import select
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import pump, public, account

HOME = Path.home()
BASE = HOME / ".atlas-workstation"
LABEL = "com.aricoma.atlas.workstation"
PLIST = HOME / "Library/LaunchAgents" / (LABEL + ".plist")
ALIAS = "atlas-paired"
DOMAIN = "gui/" + str(os.getuid())


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def config(host, port, user):
    if (len(host) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
            or not 1 <= port <= 65535 or not re.fullmatch("atlasws-[a-f0-9]{16}", user)):
        raise ValueError("Invalid canonical FQDN, SSH port or workstation")
    return f"""Host {ALIAS}
    HostName {host}
    Port {port}
    User {user}
    HostKeyAlias {ALIAS}
    HostKeyAlgorithms ssh-ed25519
    UserKnownHostsFile ~/.atlas-workstation/known_hosts
    GlobalKnownHostsFile /dev/null
    StrictHostKeyChecking yes
    UpdateHostKeys no
    VerifyHostKeyDNS no
    CheckHostIP no
    BatchMode yes
    IdentityAgent none
    IdentitiesOnly yes
    IdentityFile ~/.atlas-workstation/id_ed25519
    PreferredAuthentications publickey
    ClearAllForwardings yes
    ForwardAgent no
    ForwardX11 no
    RequestTTY no
    ControlMaster no
    ControlPath none
    ConnectTimeout 10
    ServerAliveInterval 15
    ServerAliveCountMax 3
"""


def local_listener():
    listener = socket.socket()
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 7779))
        return listener
    except OSError:
        listener.close()
        raise


def session(child, listen=local_listener):
    source, sink = child.stdout, child.stdin
    while True:
        event = os.read(source.fileno(), 1)
        if event == b"B":
            break
        if event != b"P":
            return
        sink.write(b"p")
        sink.flush()
    with listen() as listener:
        listener.listen(1)
        sink.write(b"R")
        sink.flush()
        ready = select.select([listener, source], [], [], 140)[0]
        if source in ready or listener not in ready:
            return
        conn, _ = listener.accept()
    with conn:
        ready = select.select([conn, source], [], [], 8)[0]
        if source in ready or conn not in ready or not conn.recv(1, socket.MSG_PEEK):
            return
        sink.write(b"C")
        sink.flush()
        if pump(conn, source, sink, None):
            select.select([source], [], [], 130)


def agent():
    delay = 1
    while True:
        started = time.monotonic()
        try:
            with subprocess.Popen(["/usr/bin/ssh", "-T", "-F", str(BASE / "config"), ALIAS],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as child:
                try:
                    session(child)
                finally:
                    if child.poll() is None:
                        child.kill()
        except OSError:
            pass
        if time.monotonic() - started > 60:
            delay = 1
        time.sleep(random.uniform(delay, delay * 1.2))
        delay = min(delay * 2, 30)


def main():
    if sys.platform != "darwin" or os.getuid() == 0:
        sys.exit("Run as the signed-in macOS user")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["key", "enroll", "endpoint", "rotate-host", "stop", "agent"])
    parser.add_argument("--host")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--host-key")
    args = parser.parse_args()
    if args.action == "agent":
        return agent()
    BASE.mkdir(mode=0o700, exist_ok=True)
    if BASE.is_symlink() or BASE.stat().st_uid != os.getuid():
        sys.exit("Unsafe installation directory")
    BASE.chmod(0o700)
    key = BASE / "id_ed25519"
    pub = BASE / "id_ed25519.pub"
    if args.action == "key":
        if not key.exists() and not pub.exists():
            subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        print(public(pub.read_text()))
        return
    if args.action == "stop":
        subprocess.run(["launchctl", "bootout", DOMAIN + "/" + LABEL])
        PLIST.unlink(missing_ok=True)
        return
    pin = BASE / "known_hosts"
    if not key.is_file() or not args.host:
        parser.error("Run key first and specify --host")
    settings = config(args.host.lower(), args.port, account(pub.read_text()))
    if args.action == "endpoint":
        if args.host_key or not pin.is_file():
            parser.error("Endpoint changes retain the enrolled host key")
    else:
        if not args.host_key or (args.action == "rotate-host" and not pin.is_file()):
            parser.error("Supply the independently verified --host-key")
        entry = (ALIAS + " " + public(args.host_key) + "\n").encode()
        if pin.exists() and pin.read_bytes() != entry and args.action != "rotate-host":
            sys.exit("Host key changed. Verify through the VM console before explicit rotation.")
        save(pin, entry)
    save(BASE / "config", settings.encode())
    for name in ("mac.py", "bridge.py"):
        save(BASE / name, Path(__file__).with_name(name).read_bytes())
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    save(PLIST, plistlib.dumps(dict(Label=LABEL, RunAtLoad=True, KeepAlive=True,
         ThrottleInterval=15, ProgramArguments=[sys.executable, "-IB", str(BASE / "mac.py"), "agent"])))
    subprocess.run(["launchctl", "bootout", DOMAIN + "/" + LABEL], stderr=subprocess.DEVNULL)
    subprocess.run(["launchctl", "bootstrap", DOMAIN, str(PLIST)], check=True)


if __name__ == "__main__":
    main()
