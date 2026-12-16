#!/usr/bin/python3 -I
"""Restricted SSH login shell and shared workstation transport. No command execution."""
import base64
import errno
import hashlib
import os
from pathlib import Path
import pwd
import re
import select
import signal
import socket
import sys
import struct
import time

# Only host-installed drivers may advertise a pending job.
DRIVERS = (Path("/run/atlas-checkpoint"),)
REGISTRY = Path("/etc/atlas-workstations")


def public(value):
    kind, blob, *_ = value.split()
    raw = base64.b64decode(blob, validate=True)
    if kind != "ssh-ed25519" or len(raw) != 51 or raw[:19] != b"\0\0\0\x0bssh-ed25519\0\0\0 ":
        raise ValueError("Expected an Ed25519 public key")
    return kind + " " + base64.b64encode(raw).decode()


def account(key):
    return "atlasws-" + hashlib.sha256(public(key).encode()).hexdigest()[:16]


SHELL = "/usr/local/lib/atlas-workstations/bridge.py"


def operator_index(operator):
    if not re.fullmatch(r"[a-zA-Z0-9_.@-]{1,64}", operator):
        raise ValueError("Invalid Atlas operator")
    return hashlib.sha256(operator.encode()).hexdigest()


def restricted_key(key):
    return 'restrict,command="atlas-workstation" ' + public(key) + "\n"


def pairing(operator, root=REGISTRY):
    index = operator_index(operator)
    user = (root / "bindings" / index).read_text().strip()
    if not re.fullmatch("atlasws-[a-f0-9]{16}", user):
        raise ValueError("Invalid workstation")
    home = root / user
    entry = pwd.getpwnam(user)
    if (entry.pw_shell != SHELL or entry.pw_dir != str(home) or entry.pw_uid < 1000
            or entry.pw_uid == 65534 or (home / "operator").read_text().strip() != index):
        raise ValueError("Wrong workstation account")
    key = (home / ".ssh/authorized_keys").read_text()
    raw = key.partition('command="atlas-workstation" ')[2]
    if not raw or account(raw) != user or restricted_key(raw) != key:
        raise ValueError("Invalid registration")
    return user, entry.pw_uid


def pending(account, roots=DRIVERS):
    for root in roots:
        try:
            path = (root / "ssh").resolve(strict=True)
            if (path.parent.parent != root or path.name != "ssh" or
                    not re.fullmatch("[0-9a-f]{32}", path.parent.name)):
                continue
            if ((path / "workstation").read_text() == account and
                    (path / "control").is_socket() and
                    not (path.parent / "stop").exists()):
                return path
        except OSError:
            continue


def pump(conn, source, sink, watch, timeout=145):
    """Opaque duplex stream. Length zero half-closes the peer's socket."""
    end = time.monotonic() + timeout
    buffer = bytearray()
    receive = send = True
    conn.settimeout(5)
    while receive or send:
        ready = select.select([source] + ([watch] if watch is not None else []) + ([conn] if send else []), [], [],
                              max(0, end - time.monotonic()))[0]
        if not ready or watch in ready:
            return False
        if conn in ready:
            data = conn.recv(16384)
            sink.write(len(data).to_bytes(2, "big") + data)
            sink.flush()
            send = bool(data)
        if source in ready:
            data = os.read(source.fileno(), 16386)
            if not data or not receive:
                return False
            buffer.extend(data)
            while len(buffer) >= 2:
                size = int.from_bytes(buffer[:2], "big")
                if size > 16384:
                    return False
                if len(buffer) < size + 2:
                    break
                if size:
                    conn.sendall(buffer[2:2+size])
                else:
                    if len(buffer) != 2:
                        return False
                    receive = False
                    try:
                        conn.shutdown(socket.SHUT_WR)
                    except OSError as exc:
                        # The callback may have closed before the browser's EOF arrived.
                        if exc.errno != errno.ENOTCONN:
                            raise
                del buffer[:2+size]
    return True


def serve(account, registration, source, sink, probe=None):
    # No forwarding or listener while idle. Disconnect on revocation.
    while registration.read_text().strip() == account:
        job = pending(account)
        if job:
            break
        ready = select.select([source, probe] if probe else [source], [], [], 1)[0]
        if source in ready:
            return
        if probe in ready:
            with probe.accept()[0] as peer:
                if struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] != 0:
                    continue
                sink.write(b"P")
                sink.flush()
                if not select.select([source], [], [], 3)[0] or os.read(source.fileno(), 1) != b"p":
                    return
                peer.sendall(b"1")
    else:
        return
    signal.alarm(165)
    sink.write(b"B")
    sink.flush()
    if not select.select([source], [], [], 10)[0] or os.read(source.fileno(), 1) != b"R":
        return
    if pending(account) != job or registration.read_text().strip() != account:
        return
    with socket.socket(socket.AF_UNIX) as control:
        control.settimeout(5)
        control.connect(str(job / "control"))
        if control.recv(1) != b"1":
            return
        ready = select.select([control, source], [], [], 135)[0]
        if control in ready or source not in ready or os.read(source.fileno(), 1) != b"C":
            return
        # Always use the captured lease directory, never follow the current job again.
        if registration.read_text().strip() != account or (job.parent / "stop").exists():
            return
        with socket.socket(socket.AF_UNIX) as callback:
            callback.connect(str(job / "callback"))
            if pump(callback, source, sink, control):
                # snx-rs may still be negotiating IKE after the browser has closed.
                select.select([control, source], [], [], 120)


def main():
    account = pwd.getpwuid(os.getuid()).pw_name
    if (sys.argv[1:] != ["-c", "atlas-workstation"] or not os.getenv("SSH_CONNECTION")
            or os.getenv("SSH_ORIGINAL_COMMAND") or not re.fullmatch("atlasws-[a-f0-9]{16}", account)):
        return 1
    try:
        index = (REGISTRY / account / "operator").read_text().strip()
        if not re.fullmatch("[0-9a-f]{64}", index):
            return 1
        with socket.socket(socket.AF_UNIX) as probe:
            probe.bind("\0atlas-ws-" + account)
            probe.listen(2)
            serve(account, REGISTRY / "bindings" / index, sys.stdin.buffer, sys.stdout.buffer, probe)
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
