"""Socket-activated, single lease Docker launcher. Install root-owned outside checkout."""
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import subprocess
import sys
import time

ROOT = Path("/run/atlas-checkpoint")
POLICY_FILE = Path("/etc/atlas/checkpoint.json")
LABEL = "org.aricoma.atlas.checkpoint"
DOCKER = "/usr/bin/docker"


def docker(*args):
    return subprocess.check_output([DOCKER, *args], stderr=subprocess.DEVNULL,
                                   timeout=35, text=True).strip()


def cleanup():
    for cid in docker("ps", "-aq", "--no-trunc", "--filter", "label=" + LABEL).split():
        if re.fullmatch("[a-f0-9]{64}", cid):
            docker("rm", "-f", cid)


def launch(role, key, folder, network, uid):
    args = ["run", "-d", "--pull=never", "--log-driver=none", "--read-only",
            "--name", f"atlas-{role}-{key}", "--label", LABEL + "=" + key,
            "--network", network, "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--ulimit", "core=0", "--pids-limit=256", "--cpus=2", "--memory=1g",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m,mode=1777",
            "--mount", f"type=bind,src={folder},dst=/lease", "--user", uid]
    if role == "worker":
        args += ["--cap-add=NET_ADMIN", "--tmpfs", "/run:rw,nosuid,nodev,size=16m",
                 "--sysctl", "net.ipv4.ip_forward=0"]
    if role == "browser":
        args += ["--shm-size=256m"]
    return docker(*args, "atlas-checkpoint-" + role + ":6.7.2")


def lease(conn):
    conn.settimeout(5)
    request = json.loads(conn.makefile("rb").readline(4096))
    policy = json.loads(POLICY_FILE.read_text())
    profile = policy["profiles"][request["profile"]]
    if request["gateway"] != profile["gateway"] or request["port"] != profile.get("port", 443):
        return
    if not policy.get("enabled") or profile["tenant"] != request["tenant"]:
        return
    if profile["admin"] != request["admin"] or not profile.get("approved"):
        return
    discovery = request.get("discover") is True
    testing = "test_target" in request
    if testing:
        if discovery or "targets" in request or not isinstance(request["test_target"], str):
            return
        targets = [request["test_target"]]
    else:
        targets = profile["targets"] if discovery else request["targets"]
    if not targets or not set(targets) <= set(profile["targets"]):
        return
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
        (folder / "policy").write_text(json.dumps(dict(profile, targets=targets, discovery=discovery)))
        (folder / "policy").chmod(0o600)
        worker = launch("worker", key, folder, "bridge", "0:0")
        if not re.fullmatch("[a-f0-9]{64}", worker):
            return
        network = "container:" + worker
        if discovery:
            for _ in range(140):
                if (folder / "filtered").exists():
                    conn.sendall((profile["login"] + "\n").encode())
                    break
                if (folder / "failed").exists():
                    break
                time.sleep(.2)
            return
        conn.sendall((key + "\n").encode())
        state = "initial"
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if select.select([conn], [], [], 0.25)[0]:
                return
            if (folder / "failed").exists() or (folder / "done").exists():
                if testing:
                    (folder / "failed").touch()
                    # Give the owner a bounded window to read sanitized evidence.
                    select.select([conn], [], [], 3)
                return
            if state == "initial" and (folder / "filtered").exists():
                browser = launch("browser", key, folder / "browser", network, "12001:12001")
                state = "browser"
                deadline = time.monotonic() + 165
            if state == "browser" and (folder / "authenticated").exists():
                docker("rm", "-f", browser)
                state = "validating"
                deadline = time.monotonic() + 45
            if state == "validating" and (folder / "validated").exists():
                if testing:
                    # Only publish success once the browser is gone and the worker
                    # has verified the route, address and the single TCP target.
                    if (folder / "address").is_file():
                        (folder / "tested").touch()
                        select.select([conn], [], [], 3)
                    return
                launch("collector", key, folder / "collector", network, "12002:12002")
                state = "collecting"
                deadline = time.monotonic() + 3600
    finally:
        import shutil
        (folder / "stop").touch()
        for _ in range(25):
            if (folder / "done").exists():
                break
            time.sleep(.2)
        cleanup()
        shutil.rmtree(folder)
        if testing:
            try:
                conn.sendall(b"cleaned\n")
            except OSError:
                pass


if __name__ == "__main__":
    with open("/run/atlas-checkpoint/broker.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cleanup()
        import shutil
        for stale in ROOT.iterdir():
            if re.fullmatch("[0-9a-f]{32}", stale.name) and stale.is_dir() and not stale.is_symlink():
                shutil.rmtree(stale)
        if sys.argv[1:] != ["cleanup"]:
            lease(socket.socket(fileno=0))
