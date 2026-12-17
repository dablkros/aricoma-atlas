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


def launch(role, key, folder, network, uid, *, tenant=None):
    # Compatibility arguments are internal only. Runtime owns all templates.
    return runtime().launch(role, key, tenant=tenant)



def mark_failed(folder):
    try:
        (folder / "failed").touch(exist_ok=False)
    except FileExistsError:
        pass


def report(stage, exc):
    # Never log exception messages, request bodies, Docker responses or engine output.
    status = getattr(exc, "status_code", None)
    suffix = f" status={status}" if type(status) is int else ""
    print(f"checkpoint stage={stage} type={type(exc).__name__}{suffix}", file=sys.stderr, flush=True)


def discovery_error(conn, code):
    print(f"checkpoint discovery={code}", file=sys.stderr, flush=True)
    conn.sendall((json.dumps({"error": code}) + "\n").encode())


def discover_methods(conn, folder, key):
    deadline = time.monotonic() + 28
    next_check = 0
    while time.monotonic() < deadline:
        if (folder / "filtered").exists():
            fd = os.open(folder / "methods", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with open(fd, "rb") as methods:
                data = methods.read(16385)
            if len(data) > 16384:
                return discovery_error(conn, "worker_failed")
            conn.sendall(data + b"\n")
            return
        if (folder / "failed").exists():
            for marker in ("filter_failed", "discovery_timeout", "engine_unavailable", "discovery_failed"):
                if (folder / marker).exists():
                    return discovery_error(conn, marker)
            return discovery_error(conn, "worker_failed")
        if time.monotonic() >= next_check:
            next_check = time.monotonic() + 1
            if not runtime().alive(key):
                # The discovery worker exits immediately after writing the result.
                if (folder / "filtered").exists() or (folder / "failed").exists():
                    continue
                return discovery_error(conn, "worker_exited")
        if select.select([conn], [], [], .2)[0]:
            return
    discovery_error(conn, "discovery_timeout")


def ssh_accounts(operator):
    import pwd
    # Once pairing is enabled, missing/revoked registrations must fail closed.
    if Path("/etc/atlas-workstations/bindings").exists():
        sys.path.insert(0, "/usr/local/lib/atlas-workstations")
        from bridge import pairing
        user, uid = pairing(operator)
        return {"ssh_uid": uid, "backend_uid": pwd.getpwnam("atlas").pw_uid,
                "workstation": user}
    path = Path(__file__).with_name("ssh-user")
    meta = path.stat()
    if meta.st_uid != 0 or meta.st_mode & 0o022 or not path.is_file() or path.is_symlink():
        raise ValueError("unsafe_ssh_configuration")
    uid = pwd.getpwnam(path.read_text().strip()).pw_uid
    backend = pwd.getpwnam("atlas").pw_uid
    if uid < 1000 or uid in (backend, 65534):
        raise ValueError("invalid_ssh_user")
    return {"ssh_uid": uid, "backend_uid": backend}


def lease(conn):
    conn.settimeout(5)
    with conn.makefile("rb", buffering=0) as stream:
        line = stream.readline(4097)
    if len(line) > 4096 or not line.endswith(b"\n"):
        raise ValueError("invalid_frame")
    request = json.loads(line)
    from request import Request
    validated = Request.parse(request)
    discovery, testing = validated.discover, validated.testing
    try:
        profile = load_profile(validated)
    except (socket.gaierror, ValueError) as exc:
        if not discovery:
            raise
        return discovery_error(conn, "dns_failed" if isinstance(exc, socket.gaierror) else "gateway_denied")
    local = profile.get("browser") == "ssh" and not discovery
    if local:
        try:
            profile.update(ssh_accounts(validated.admin))
        except (OSError, KeyError, ValueError):
            conn.sendall(b"ssh_unconfigured\n")
            return
    if validated.debug:
        manual = validated.cli and Path(__file__).with_name("cli-only").is_file()
        if not local or ("workstation" not in profile and not manual) or profile.get("gateway_address") in validated.targets:
            conn.sendall(b"ssh_unconfigured\n")
            return
        profile["debug"] = True
    profile["stability_test"] = validated.stability_test
    profile["connectivity_test"] = testing
    validation_timeout = 730 if validated.stability_test or validated.debug else (100 if testing else 45)
    targets = list(validated.targets)
    key = secrets.token_hex(16)
    folder = ROOT / key
    folder.mkdir(mode=0o711)
    folder.chmod(0o711)
    try:
        if local:
            (folder / "ssh").mkdir(mode=0o711)
            (folder / "ssh").chmod(0o711)
            if "workstation" in profile:
                marker = folder / "ssh/workstation"
                marker.write_text(profile["workstation"])
                marker.chmod(0o644)
            (ROOT / "ssh").symlink_to(folder / "ssh")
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
        try:
            worker = launch("worker", key, folder, "bridge", "0:0")
        except Exception as exc:
            if not discovery:
                if isinstance(exc, ValueError) and str(exc) == "tun_unavailable":
                    conn.sendall(b"tun_unavailable\n")
                    return
                raise
            report("launch", exc)
            from docker.errors import ImageNotFound
            return discovery_error(conn, "image_missing" if isinstance(exc, ImageNotFound) else "launch_failed")
        if not re.fullmatch("[a-f0-9]{64}", worker):
            return
        network = "container:" + worker
        if discovery:
            return discover_methods(conn, folder, key)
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
                message = conn.recv(1 if validated.debug else 64)
                if validated.debug and message in (b"n", b"p", b"s"):
                    if not all((folder / name).is_file() for name in ("authenticated", "debug_ready")):
                        return
                    if message == b"s":
                        digest = bytearray()
                        while len(digest) < 64:
                            chunk = conn.recv(64 - len(digest))
                            if not chunk:
                                return
                            digest.extend(chunk)
                        if not re.fullmatch(b"[0-9a-f]{64}", digest):
                            return
                        marker = folder / "ssh-probe.pending"
                        marker.write_bytes(digest)
                        marker.replace(folder / "debug_ssh")
                    else:
                        (folder / ("debug_nc" if message == b"n" else "debug_tcp")).touch(exist_ok=False)
                elif message == b"ready\n" and state == "browser":
                    (folder / "operator-ready").touch(exist_ok=False)
                else:
                    return
            if (folder / "failed").exists() or (folder / "done").exists():
                if testing:
                    mark_failed(folder)
                    # Give the owner a bounded window to read sanitized evidence.
                    select.select([conn], [], [], 3)
                return
            if local and state == "initial" and (folder / "filtered").exists():
                state = "local"
                deadline = time.monotonic() + 285
            if state == "local" and (folder / "authenticated").exists():
                state = "validating"
                deadline = time.monotonic() + validation_timeout
            if state == "initial" and (folder / "filtered").exists():
                try:
                    launch("browser", key, folder / "browser", network, "12001:12001")
                except Exception as exc:
                    report("browser_launch", exc)
                    (folder / "browser_launch_failed").touch()
                    mark_failed(folder)
                    if testing:
                        select.select([conn], [], [], 3)
                    return
                state = "browser"
                deadline = time.monotonic() + 285
            if state == "browser" and (folder / "authenticated").exists():
                runtime().remove_role(key, "browser")
                state = "validating"
                deadline = time.monotonic() + validation_timeout
            if state == "validating" and (folder / "validated").exists():
                if testing:
                    # Only publish success once the browser is gone and the worker
                    # has verified the route, address and the single TCP target.
                    if (folder / "address").is_file():
                        (folder / "tested").touch(exist_ok=False)
                        select.select([conn], [], [], 3)
                    return
                launch("collector", key, folder / "collector", network, "12002:12002", tenant=validated.tenant)
                state = "collecting"
                deadline = time.monotonic() + 3600
    finally:
        import shutil
        if local and (ROOT / "ssh").is_symlink():
            (ROOT / "ssh").unlink()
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


def main():
    with open("/run/atlas-checkpoint/broker.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # A running lease owns all its resources. Reconciliation must defer.
            raise SystemExit(0)
        try:
            cleanup()
        except Exception as exc:
            report("reconcile", exc)
            return 1
        import shutil
        if (ROOT / "ssh").is_symlink():
            (ROOT / "ssh").unlink()
        for stale in ROOT.iterdir():
            if re.fullmatch("[0-9a-f]{32}", stale.name) and stale.is_dir() and not stale.is_symlink():
                shutil.rmtree(stale)
        if sys.argv[1:] != ["cleanup"]:
            with socket.socket(fileno=0) as conn:
                try:
                    lease(conn)
                except Exception as exc:
                    report("lease", exc)
                    return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        report("startup", exc)
        sys.exit(1)
