"""Root-owned socket activation adapter for the Atlas backend UID only."""
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import socket
import struct
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge
import register

HOST = Path("/etc/ssh/ssh_host_ed25519_key.pub")


def ping(user, uid):
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(4)
        try:
            probe.connect("\0atlas-ws-" + user)
            if struct.unpack("3i", probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] != uid:
                return False
            return probe.recv(1) == b"1"
        except OSError:
            return False


def request(data):
    op = data["op"]
    admin = data["admin"]
    index = bridge.operator_index(admin)
    root = bridge.REGISTRY
    binding = root / "bindings" / index
    meta = root / ("settings-" + index)
    host_key = bridge.public(HOST.read_text())
    user, uid = bridge.pairing(admin) if binding.exists() else (None, None)
    if op in ("approve", "revoke"):
        if data.get("expected") != user:
            return {"error": "changed"}
        if op == "approve":
            key = bridge.public(data["key"])
            new = bridge.account(key)
            if user and new != user:
                return {"error": "changed"}
            host, port, name = data["host"], data["port"], data["name"]
            if (not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
                    or len(host) > 253 or type(port) is not int or not 1 <= port <= 65535
                    or not 1 <= len(name) <= 64 or not name.isprintable() or host_key != data["host_key"]):
                return {"error": "invalid"}
            args = ["register", admin, key]
        else:
            if not user:
                return {"error": "changed"}
            args = ["revoke", admin]
        result = subprocess.run([sys.executable, "-IB", str(Path(register.__file__)), *args],
                                capture_output=True, timeout=15)
        if result.returncode:
            return {"error": "registration"}
        if op == "revoke":
            meta.unlink(missing_ok=True)
            return {"account": None}
        register.write(meta, json.dumps(dict(account=new, name=name, host=host, port=port)))
        return {"account": new}
    if op == "selection":
        saved = json.loads(meta.read_text()) if user and meta.exists() else {}
        return {"account": user, "name": saved.get("name") if saved.get("account") == user else None}
    if op != "status":
        raise ValueError()
    out = {"account": user, "admin": admin, "host_key": host_key}
    try:
        register.verify_sshd(user or "atlasws-0000000000000000")
        out["ready"] = True
    except (SystemExit, subprocess.CalledProcessError):
        out["ready"] = False
    if user:
        saved = json.loads(meta.read_text()) if meta.exists() else {}
        if saved.get("account") == user:
            out.update({k: saved[k] for k in ("name", "host", "port", "seen") if k in saved})
        out["online"] = ping(user, uid)
        if out["online"]:
            out["seen"] = int(time.time())
            if saved.get("account") == user and out["seen"] - saved.get("seen", 0) >= 30:
                register.write(meta, json.dumps(dict(saved, seen=out["seen"])))
    return out


def main():
    with socket.socket(fileno=0) as conn:
        if struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] != pwd.getpwnam("atlas").pw_uid:
            return
        conn.settimeout(5)
        with conn.makefile("rb") as stream:
            raw = stream.readline(2049)
        if len(raw) > 2048 or not raw.endswith(b"\n"):
            return
        with open("/run/atlas-checkpoint/workstations.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                reply = request(json.loads(raw))
            except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
                reply = {"error": "host"}
            conn.sendall(json.dumps(reply).encode() + b"\n")


if __name__ == "__main__":
    main()
