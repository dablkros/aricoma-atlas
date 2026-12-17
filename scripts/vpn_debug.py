"""Interactive Check Point diagnostics using the caller's existing atlasctl session."""
import argparse
import getpass
import json
import re
import select
import socket
import struct
import sys
import threading
import time
import warnings
from urllib.parse import urlencode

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
                                     json=body, timeout=55 if path.startswith("checkpoint/cli-discover?") else 15, allow_redirects=False)
            if not 200 <= result.status_code < 300:
                message = result.json().get("error", {}).get("message", "Request denied")
                raise RuntimeError(f"HTTP {result.status_code} {message}")
            return result.json()
        except (requests.RequestException, ValueError):
            raise RuntimeError("Cannot reach the local Atlas API. Check the backend and session.") from None
    return call


def choose(label, items):
    choices = {item["id"]: item for item in items}
    if not choices:
        raise RuntimeError(f"No available {label} in NetBox.")
    for key, item in choices.items():
        print(key, ascii(item["name"]))
    value = input(f"{label} ID: ").strip()
    if not value.isdecimal() or int(value) not in choices:
        raise RuntimeError("Select one of the listed IDs.")
    return int(value)


def validate_id(profile):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", profile) or len(profile) > 100:
        raise RuntimeError("Invalid VPN connection ID.")


def set_tunnel(call, profile, tunnel, transport=None, ike=None):
    validate_id(profile)
    if tunnel == "ssl":
        if transport is not None or ike is not None:
            raise RuntimeError("SSL does not accept IPsec transport or IKE settings.")
    elif tunnel != "ipsec" or transport not in ("udp", "auto", "kernel", "tcpt") or ike not in ("auto", "1", "2"):
        raise RuntimeError("Specify both --transport and --ike-version for IPsec.")
    path = "connections/" + profile
    current = call(path)
    if (current["vendor"], current["driver"], current["auth_method"]) != (
            "checkpoint", "checkpoint-snx", "interactive_saml"):
        raise RuntimeError("Select a Check Point SAML profile.")
    changes = dict(tunnel_type=tunnel, protocol="ssl-vpn" if tunnel == "ssl" else "ipsec",
                   transport_type=transport, ike_version=ike)
    previous = {field: current[field] for field in changes}
    print(f"Profile {profile} · tenant {current['tenant_id']} · unchanged gateway "
          f"{current['gateway_host']}:{current['gateway_port'] or 443}")
    print("Current", json.dumps(previous))
    if previous == changes:
        print("Tunnel settings already match.")
        return
    print("Proposed", json.dumps(changes))
    if input("Type APPLY to change this profile for tests and collection: ").strip() != "APPLY":
        print("Profile unchanged.")
        return
    saved = call(path, "PATCH", changes)
    if any(saved.get(field) != value or field not in saved for field, value in changes.items()):
        raise RuntimeError("Registry returned unexpected settings. Verify the saved profile before use.")
    print("Saved", json.dumps(changes))


def assign_site(call, profile):
    validate_id(profile)
    connection = call("connections/" + profile)
    if connection["driver"] != "checkpoint-snx":
        raise RuntimeError("Select a Check Point profile.")
    tenant = int(connection["tenant_id"])
    options = call(f"assignments/options?tenant_id={tenant}")
    site = choose("Site", options["sites"])
    body = dict(tenant_id=tenant, connection_id=profile, target_type="site", target_ids=[site])
    plan = call("assignments/plan", "POST", body)
    operation = plan["operations"][0]
    print(json.dumps(operation, indent=2))
    if operation["action"] == "UNCHANGED":
        return
    if not plan["apply_allowed"] or input("Type ASSIGN to apply this Site change: ").strip() != "ASSIGN":
        print("Site assignment unchanged.")
        return
    call("assignments/apply", "POST", dict(body, plan_hash=plan["plan_hash"]))
    print("NetBox Site assigned.")


def import_checkpoint(call):
    options = call("forticlient/options")
    tenant = choose("Customer", options["tenants"])
    vrf = choose("Management VRF", [v for v in options["vrfs"] if v["tenant_id"] == tenant])
    profile = input("New connection ID: ").strip()
    validate_id(profile)
    gateway = input("VPN gateway FQDN: ").strip().lower()
    override = input("Verified public IPv4 override [DNS]: ").strip() or None
    port = input("Gateway port [443]: ").strip() or "443"
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise RuntimeError("Invalid gateway port.")
    query = dict(profile=profile, tenant=tenant, gateway=gateway, port=int(port))
    if override:
        query["gateway_ipv4"] = override
    print("Discovering SAML methods…")
    methods = call("checkpoint/cli-discover?" + urlencode(query), "POST")["methods"]
    for method in methods:
        print(ascii(method))
    login = input("SAML method (exact name): ").strip()
    if login not in methods:
        raise RuntimeError("Choose a discovered SAML method.")
    domains = []
    if input("Include Microsoft Entra ID domains? [y/N] ").strip().lower() == "y":
        domains.extend(["login.microsoftonline.com", "aadcdn.msauth.net", "aadcdn.msftauth.net"])
    domains.extend(input("Additional verified sign-in domains (space separated): ").lower().split())
    tunnel = input("Tunnel ssl/ipsec [ssl]: ").strip().lower() or "ssl"
    if tunnel not in ("ipsec", "ssl"):
        raise RuntimeError("Invalid tunnel type.")
    body = dict(connection_id=profile, name=profile, tenant_id=tenant, management_vrf_id=vrf,
                vendor="checkpoint", driver="checkpoint-snx", auth_method="interactive_saml",
                checkpoint_browser="ssh", checkpoint_login=login, checkpoint_gateway_ipv4=override,
                checkpoint_auth_hosts=list(dict.fromkeys(domains)), gateway_host=gateway,
                gateway_port=int(port), protocol="ipsec" if tunnel == "ipsec" else "ssl-vpn",
                tunnel_type=tunnel, secret_ref="vpn/connections/" + profile, allowed_prefixes=[],
                administrative_status="enabled")
    if tunnel == "ipsec":
        body["transport_type"] = input("Transport udp/auto/kernel/tcpt [udp]: ").strip() or "udp"
        body["ike_version"] = input("IKE version auto/1/2 [auto]: ").strip() or "auto"
    print(json.dumps(body, indent=2))
    if input("Type CREATE to save this new profile: ").strip() != "CREATE":
        print("Import cancelled.")
        return
    call("connections", "POST", body)
    print(f"Profile saved. To assign later use sudo atlasctl vpn assign {profile}")
    if input("Assign to a NetBox Site now? [y/N] ").strip().lower() == "y":
        assign_site(call, profile)
    print(f"Test with sudo atlasctl vpn debug {profile}")


def select_device(call, profile):
    connection = call("connections/" + profile)
    if (connection["driver"] != "checkpoint-snx" or connection["checkpoint_browser"] != "ssh"
            or connection["administrative_status"] != "enabled"):
        raise RuntimeError("Choose an enabled Check Point profile with SSH sign-in.")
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


def describe_packets(sample):
    packets = sample.get("packets") or {}
    if not packets:
        print("Detailed packet counters unavailable.")
        return
    if sample.get("traffic_last_known"):
        print("Tunnel byte totals are the last available sample.")
    if "rx56" in packets:
        print("56-byte IPv4 packets on the tunnel:", packets["rx56"],
              "ICMP:", packets.get("rx56_icmp", "?"), "TCP:", packets.get("rx56_tcp", "?"),
              "UDP:", packets.get("rx56_udp", "?"), "dropped:", packets.get("rx56_drop", "?"))
    for name, count in packets.items():
        match = re.fullmatch(r"icmp56_(\d+)_(\d+)", name)
        if count and match:
            kind, code = map(int, match.groups())
            label = {(3, 0): "network unreachable", (3, 1): "host unreachable",
                     (3, 3): "port unreachable", (3, 4): "fragmentation needed",
                     (3, 9): "network administratively prohibited",
                     (3, 10): "host administratively prohibited",
                     (3, 13): "communication administratively prohibited",
                     (11, 0): "TTL exceeded"}.get((kind, code), "see ICMP registry")
            print(f"56-byte ICMP type {kind}, code {code} ({label}), count {count}")
    if packets.get("rx56_icmp"):
        print("56-byte ICMP errors quoting the selected target TCP/22:",
              packets.get("rx56_icmp_quotes_target", "?"),
              "56-byte ICMP packets dropped:", packets.get("rx56_icmp_drop", "?"))


def show(data):
    diag = data.get("diagnostics") or {}
    print("Transport", data.get("transport_type"), data.get("tunnel_interface"))
    print(json.dumps(diag, indent=2))
    describe_packets(diag)


def device_login(channel, active):
    with channel.makefile("rb") as stream:
        line = stream.readline(52)
    if not re.fullmatch(rb"SHA256:[A-Za-z0-9+/]{43}\n", line):
        return
    fingerprint = line.decode().strip()
    print("Device SSH host key:", fingerprint)
    print("Use a trusted fingerprint from the device administrator. Enter cancels. 90 seconds maximum.")
    trusted = input("Expected SHA256 fingerprint: ").strip()
    if trusted != fingerprint:
        print("Host key not verified. No credentials sent.")
        return
    user = input("Device SSH username: ").strip()
    if not user or len(user) > 256 or not active():
        return
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        password = getpass.getpass("Device SSH password: ")
    message = json.dumps([trusted, user, password]).encode() + b"\n"
    if password and len(message) <= 4096 and active():
        channel.sendall(message)
    else:
        print("Login cancelled. Check session and input length.")


def ssh_check(call, path, reply):
    lease, ticket = reply["lease"], reply["ticket"]
    if not re.fullmatch("[0-9a-f]{32}", lease) or not re.fullmatch("[0-9a-f]{64}", ticket):
        raise RuntimeError("Invalid SSH probe response.")
    stop_poll = threading.Event()

    def heartbeat():
        while not stop_poll.wait(3):
            try:
                if call(path)["state"] == "DEBUG_READY":
                    continue
            except RuntimeError:
                pass
            stop_poll.set()

    poll = threading.Thread(target=heartbeat, daemon=True)
    poll.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            deadline = time.monotonic() + 6
            channel.settimeout(22)
            while True:
                try:
                    channel.connect(f"/run/atlas-checkpoint/{lease}/debug-login")
                    break
                except (FileNotFoundError, ConnectionRefusedError, PermissionError):
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.1)
            _, uid, _ = struct.unpack("3i", channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != 0:
                raise RuntimeError("Untrusted SSH probe socket.")
            channel.sendall(ticket.encode("ascii"))
            device_login(channel, lambda: not stop_poll.is_set() and not select.select([channel], [], [], 0)[0])
    except (OSError, getpass.GetPassWarning):
        print("SSH probe channel or secure terminal unavailable.")
    finally:
        stop_poll.set()
        poll.join()


def interact(call, path):
    previous = None
    count = 0
    pending = False
    ssh_used = False
    while True:
        data = call(path)
        phase = data["state"]
        if phase != previous:
            print(phase)
            if phase == "SSH_REQUIRED":
                print("Start the approved SSH callback from your Mac in a second terminal now.")
            elif phase == "SSH_LINK" and data.get("direct"):
                print("Open this private one-time Check Point link on the Mac running the SSH callback.")
                print(call(path + "/cli-link", "POST")["url"], flush=True)
            elif phase == "SSH_LINK":
                print("Open this one-time Atlas link on your paired Mac as the same administrator.")
                print(data["signin"])
            elif phase == "DEBUG_READY":
                show(data)
                print("10 minutes maximum. Six checks total. Commands: nc, tcp, ssh (one login check), status, quit")
                print("debug> ", end="", flush=True)
            elif phase == "FINISHED":
                if data.get("diagnostics"):
                    show(data)
                if data["reason"] == "checkpoint_ssh_unconfigured":
                    print(data["message"], "No worker started. No cleanup needed.")
                    print("For manual SSH, enable ATLAS_CHECKPOINT_CLI=1 and set ATLAS_CHECKPOINT_SSH_USER during installation.")
                else:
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
            sample = samples[-1] if samples else {}
            print(diag["attempts"][-1], json.dumps(sample))
            describe_packets(sample)
            print("debug> ", end="", flush=True)
        if not select.select([sys.stdin], [], [], 1)[0]:
            continue
        line = sys.stdin.readline()
        cmd = line.strip().lower()
        if not line or cmd in ("q", "quit", "exit"):
            return None
        if cmd == "status":
            show(data)
        elif cmd == "ssh" and ssh_used:
            print("Only one SSH check per diagnostic session.")
        elif cmd == "ssh" and not sys.stdin.isatty():
            print("SSH requires an interactive terminal.")
        elif cmd in ("tcp", "nc", "ssh") and pending:
            print("Wait for the current check to finish.")
        elif cmd in ("tcp", "nc", "ssh") and completed < 6:
            reply = call(path + "/probe/" + cmd, "POST")
            print("Checking the selected device on TCP/22…")
            if cmd == "ssh":
                ssh_used = True
                ssh_check(call, path, reply)
            pending = True
            continue
        else:
            print("Check limit reached." if completed >= 6 else "Use nc, tcp, ssh, status or quit.")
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
    validate_id(profile)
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
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("import").add_argument("driver", choices=["checkpoint"])
    commands.add_parser("assign").add_argument("profile")
    switch = commands.add_parser("set-tunnel")
    switch.add_argument("profile")
    switch.add_argument("tunnel", choices=["ssl", "ipsec"])
    switch.add_argument("--transport", choices=["udp", "auto", "kernel", "tcpt"])
    switch.add_argument("--ike-version", choices=["auto", "1", "2"])
    debug = commands.add_parser("debug")
    debug.add_argument("profile")
    debug.add_argument("--device-id", type=int)
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("Use an interactive terminal for VPN commands.")
    with requests.Session() as session:
        call = client(session)
        if args.action == "import":
            return import_checkpoint(call)
        if args.action == "set-tunnel":
            return set_tunnel(call, args.profile, args.tunnel, args.transport, args.ike_version)
        if args.action == "assign":
            return assign_site(call, args.profile)
        return run(call, args.profile, args.device_id)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, EOFError, KeyboardInterrupt) as exc:
        sys.exit(f"[ERROR] {exc or 'Interrupted'}")
