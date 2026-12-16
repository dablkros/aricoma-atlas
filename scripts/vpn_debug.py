"""Interactive Check Point diagnostics using the caller's existing atlasctl session."""
import argparse
import json
import re
import select
import sys
import time

import requests

if __package__:
    from .admin_auth_cli import API, read_token
else:
    from admin_auth_cli import API, read_token


def client(session):
    token = read_token()
    if not token:
        raise RuntimeError("Run sudo atlasctl login first.")
    session.trust_env = False
    session.headers.update({"Authorization": "Bearer " + token, "X-Atlas-CLI": "1"})

    def call(path, method="GET", body=None):
        try:
            result = session.request(method, API.removesuffix("/auth") + "/v1/vpn/" + path,
                                     json=body, timeout=10, allow_redirects=False)
            if not 200 <= result.status_code < 300:
                message = result.json().get("error", {}).get("message", "Request denied")
                raise RuntimeError(f"HTTP {result.status_code} {message}")
            return result.json()
        except (requests.RequestException, ValueError):
            raise RuntimeError("Cannot reach the local Atlas API. Check the backend and session.") from None
    return call


def select_device(call, profile):
    connection = call("connections/" + profile)
    if (connection["driver"] != "checkpoint-snx" or connection["checkpoint_browser"] != "ssh"
            or connection["administrative_status"] != "enabled"):
        raise RuntimeError("Choose an enabled Check Point profile with paired sign-in.")
    options = call(f"assignments/options?tenant_id={int(connection['tenant_id'])}")
    sites = {s["id"] for s in options["sites"] if s["connection_id"] == profile}
    devices = {d["id"]: d for d in options["devices"] if d["site_id"] in sites}
    if not devices:
        raise RuntimeError("No active proof devices at Sites assigned to this VPN.")
    for key, device in devices.items():
        print(key, ascii(device["site_name"]), ascii(device["name"]))
    value = input("NetBox device ID: ").strip()
    if not value.isdecimal() or int(value) not in devices:
        raise RuntimeError("Select one of the listed IDs.")
    return int(value)


def show(data):
    diag = data.get("diagnostics") or {}
    print("Transport", data.get("transport_type"), data.get("tunnel_interface"))
    print(json.dumps(diag, indent=2))


def interact(call, path):
    previous = None
    count = 0
    pending = False
    while True:
        data = call(path)
        phase = data["state"]
        if phase != previous:
            print(phase)
            if phase == "SSH_LINK":
                print("Open this one-time Atlas link on your paired Mac as the same administrator.")
                print(data["signin"])
            elif phase == "DEBUG_READY":
                show(data)
                print("10 minutes maximum. Six checks total. Commands: nc, tcp, status, quit")
                print("debug> ", end="", flush=True)
            elif phase == "FINISHED":
                print(data["message"], "Cleanup confirmed:", data["cleaned"])
                return 0 if data["cleaned"] and data["reason"] == "checkpoint_debug_expired" else 1
            previous = phase
        if phase != "DEBUG_READY":
            time.sleep(1)
            continue
        diag = data.get("diagnostics") or {}
        completed = len(diag.get("attempts", []))
        if completed > count:
            count = completed
            pending = False
            samples = diag.get("measurements") or []
            print(diag["attempts"][-1], json.dumps(samples[-1] if samples else {}))
            print("debug> ", end="", flush=True)
        if not select.select([sys.stdin], [], [], 1)[0]:
            continue
        line = sys.stdin.readline()
        cmd = line.strip().lower()
        if not line or cmd in ("q", "quit", "exit"):
            return None
        if cmd == "status":
            show(data)
        elif cmd in ("tcp", "nc") and pending:
            print("Wait for the current check to finish.")
        elif cmd in ("tcp", "nc") and completed < 6:
            call(path + "/probe/" + cmd, "POST")
            print("Checking the selected device on TCP/22…")
            pending = True
            continue
        else:
            print("Check limit reached." if completed >= 6 else "Use nc, tcp, status or quit.")
        print("debug> ", end="", flush=True)


def stop(call, path):
    call(path, "DELETE")
    deadline = time.monotonic() + 65
    while time.monotonic() < deadline:
        data = call(path)
        if data["state"] == "FINISHED":
            if not data["cleaned"]:
                raise RuntimeError("Worker cleanup not confirmed. Check atlasctl vpn checkpoint-status.")
            print("Tunnel closed and cleanup confirmed.")
            return
        time.sleep(.5)
    raise RuntimeError("Cleanup not confirmed. Check atlasctl vpn checkpoint-status.")


def run(call, profile, device):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", profile) or len(profile) > 100:
        raise RuntimeError("Invalid VPN connection ID.")
    if device is None:
        device = select_device(call, profile)
    data = call(f"connections/{profile}/debug", "POST", {"device_id": device})
    path = "debug/" + data["run"]
    finished = None
    try:
        print(f"Profile {profile} · NetBox {device} · {data['target']}:22")
        finished = interact(call, path)
    except KeyboardInterrupt:
        print("\nClosing tunnel…")
    finally:
        if finished is None:
            stop(call, path)
    return finished or 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile")
    parser.add_argument("--device-id", type=int)
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("Use an interactive terminal for the one-time sign-in link.")
    with requests.Session() as session:
        return run(client(session), args.profile, args.device_id)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, EOFError, KeyboardInterrupt) as exc:
        sys.exit(f"[ERROR] {exc or 'Interrupted'}")
