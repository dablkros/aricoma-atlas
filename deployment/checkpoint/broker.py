"""Socket-activated, single lease Docker launcher. Install root-owned outside checkout."""
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
from functools import lru_cache
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_profile import load_profile

ROOT = Path("/run/atlas-checkpoint")


@lru_cache(maxsize=1)
def runtime():
    from runtime import Runtime
    return Runtime()


def cleanup(key=None):
    manager = runtime()
    if key is None:
        manager.reconcile()
    else:
        manager.destroy(key)


def launch(role, key, folder, network, uid):
    # Compatibility arguments are internal only. Runtime owns all templates.
    return runtime().launch(role, key)



def mark_failed(folder):
    try:
        (folder / "failed").touch(exist_ok=False)
    except FileExistsError:
        pass


def lease(conn):
    conn.settimeout(5)
    with conn.makefile("rb", buffering=0) as stream:
        line = stream.readline(4097)
    if len(line) > 4096 or not line.endswith(b"\n"):
        raise ValueError("invalid_frame")
    request = json.loads(line)
    from request import Request
    validated = Request.parse(request)
    profile = load_profile(validated)
    discovery, testing = validated.discover, validated.testing
    targets = list(validated.targets)
    key = secrets.token_hex(16)
    folder = ROOT / key
    folder.mkdir(mode=0o711)
    folder.chmod(0o711)
    try:
        # Worker sees children. Browser and collector cannot access each other.
        for role, uid in (("browser", 12001), ("collector", 12002)):
            path = folder / role
            path.mkdir()
            os.chown(path, uid, -1)
            path.chmod(0o755)
        (folder / "policy").write_text(json.dumps(dict(profile, targets=targets, discovery=discovery, job=validated.job, tenant=validated.tenant)))
        (folder / "policy").chmod(0o600)
        (folder / "browser/hosts").write_text(json.dumps(profile["hosts"]))
        (folder / "browser/hosts").chmod(0o644)
        worker = launch("worker", key, folder, "bridge", "0:0")
        if not re.fullmatch("[a-f0-9]{64}", worker):
            return
        network = "container:" + worker
        if discovery:
            for _ in range(140):
                if (folder / "filtered").exists():
                    fd = os.open(folder / "methods", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with open(fd, "rb") as methods:
                        data = methods.read(16385)
                    if len(data) <= 16384:
                        conn.sendall(data + b"\n")
                    break
                if (folder / "failed").exists():
                    break
                time.sleep(.2)
            return
        conn.sendall((key + "\n").encode())
        state = "initial"
        deadline = time.monotonic() + 60
        next_check = 0
        while time.monotonic() < deadline:
            if time.monotonic() >= next_check:
                next_check = time.monotonic() + 1
                roles = ["worker"]
                if state == "browser" and not (folder / "authenticated").exists():
                    roles.append("browser")
                if state == "collecting":
                    roles.append("collector")
                if not all(runtime().alive(key, role) for role in roles):
                    mark_failed(folder)
            if select.select([conn], [], [], 0.25)[0]:
                message = conn.recv(64)
                if message == b"ready\n" and state == "browser":
                    (folder / "operator-ready").touch(exist_ok=False)
                else:
                    return
            if (folder / "failed").exists() or (folder / "done").exists():
                if testing:
                    mark_failed(folder)
                    # Give the owner a bounded window to read sanitized evidence.
                    select.select([conn], [], [], 3)
                return
            if state == "initial" and (folder / "filtered").exists():
                browser = launch("browser", key, folder / "browser", network, "12001:12001")
                state = "browser"
                deadline = time.monotonic() + 285
            if state == "browser" and (folder / "authenticated").exists():
                runtime().remove_role(key, "browser")
                state = "validating"
                deadline = time.monotonic() + 45
            if state == "validating" and (folder / "validated").exists():
                if testing:
                    # Only publish success once the browser is gone and the worker
                    # has verified the route, address and the single TCP target.
                    if (folder / "address").is_file():
                        (folder / "tested").touch(exist_ok=False)
                        select.select([conn], [], [], 3)
                    return
                launch("collector", key, folder / "collector", network, "12002:12002")
                state = "collecting"
                deadline = time.monotonic() + 3600
    finally:
        import shutil
        try:
            (folder / "stop").touch(exist_ok=False)
        except FileExistsError:
            pass
        for _ in range(25):
            if (folder / "done").exists():
                break
            time.sleep(.2)
        cleanup(key)
        shutil.rmtree(folder)
        if testing:
            try:
                conn.sendall(b"cleaned\n")
            except OSError:
                pass


if __name__ == "__main__":
    with open("/run/atlas-checkpoint/broker.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # A running lease owns all its resources. Reconciliation must defer.
            raise SystemExit(0)
        cleanup()
        import shutil
        for stale in ROOT.iterdir():
            if re.fullmatch("[0-9a-f]{32}", stale.name) and stale.is_dir() and not stale.is_symlink():
                shutil.rmtree(stale)
        if sys.argv[1:] != ["cleanup"]:
            lease(socket.socket(fileno=0))
