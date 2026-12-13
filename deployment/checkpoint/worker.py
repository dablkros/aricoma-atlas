import asyncio
import ipaddress
import json
from pathlib import Path
import re
import socket
import subprocess
import time

from checkpoint import CheckpointError, DestinationDenied, Profile, challenge, discover, process, hostname

root = Path("/lease")


def ip(*args):
    return subprocess.check_output(["ip", *args], timeout=3, text=True)


def ready(targets):
    links = json.loads(ip("-j", "-d", "addr", "show", "dev", "snx-xfrm"))
    link = links[0]
    info = link["linkinfo"]
    if info["info_kind"] != "xfrm" or not any(a["family"] == "inet" and a["scope"] == "global"
                                               for a in link["addr_info"]):
        return False
    ident = int(str(info["info_data"]["if_id"]), 0)
    # Never request key material or send diagnostics to stdout.
    states = ip("xfrm", "state", "list", "nokeys")
    policies = ip("xfrm", "policy", "list")
    marker = rf"\bif_id (?:{ident}|{hex(ident)})\b"
    pairs = set()
    for block in re.split(r"(?m)^src ", states):
        match = re.match(r"(\S+) dst (\S+)", block)
        if match and "proto esp" in block and re.search(marker, block):
            pairs.add(match.groups())
    directions = set()
    for block in re.split(r"(?m)^src ", policies):
        match = re.search(r"\bdir (in|out)\b", block)
        if match and re.search(marker, block):
            directions.add(match[1])
    return (any(a != b and (b, a) in pairs for a, b in pairs)
            and directions == {"in", "out"}
            and all(json.loads(ip("-j", "route", "get", t))[0]["dev"] == "snx-xfrm"
                    for t in targets))


def office_address():
    links = json.loads(ip("-j", "-4", "addr", "show", "dev", "snx-xfrm"))
    for entry in links[0]["addr_info"]:
        if entry["family"] == "inet" and entry["scope"] == "global":
            address = ipaddress.IPv4Address(entry["local"])
            if not (address.is_unspecified or address.is_loopback or address.is_multicast):
                return str(address)
    raise ValueError("office_address_missing")


async def probe_target(target, address):
    # A disappearing XFRM route must never send a management probe via eth0.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"snx-xfrm\0")
        probe.bind((address, 0))
        probe.setblocking(False)
        try:
            async with asyncio.timeout(6):
                await asyncio.get_running_loop().sock_connect(probe, (target, 22))
        except (ConnectionRefusedError, TimeoutError):
            (root / "target_failed").touch()
            raise


def protect(config, targets):
    lines = ["table inet atlas {", "chain input { type filter hook input priority 0; policy drop; iifname lo accept; ct state established,related accept; udp sport { 500, 4500 } accept; ip protocol esp accept; }", "chain forward { type filter hook forward priority 0; policy drop; }",
             "chain output { type filter hook output priority -150; policy drop;",
             f'meta skuid 0 oifname "eth0" ip daddr {ipaddress.IPv4Address(config["gateway_address"])} tcp dport {int(config.get("port", 443))} accept',
             f'meta skuid 0 oifname "eth0" ip daddr {ipaddress.IPv4Address(config["gateway_address"])} udp dport {{ 500, 4500 }} accept',
             f'meta skuid 0 oifname "eth0" ip daddr {ipaddress.IPv4Address(config["gateway_address"])} ip protocol esp accept',
             "meta skuid 0 oifname lo accept", "oifname lo ip daddr 127.0.0.1 tcp dport 7779 meta skuid 12001 accept",
             "oifname lo ip saddr 127.0.0.1 tcp sport 5900 meta skuid 12001 accept",
             "oifname lo ip daddr 127.0.0.1 tcp dport 5900 meta skuid 12001 accept"]
    for host, address in config["hosts"].items():
        hostname(host)
        addr = ipaddress.IPv4Address(address)
        if not addr.is_global or addr.is_multicast:
            raise ValueError()
        lines.append(f'meta skuid 12001 oifname "eth0" ip daddr {addr} tcp dport 443 accept')
    for addr in targets:
        lines.append(f'meta skuid 0 oifname \"snx-xfrm\" ip daddr {addr} tcp dport 22 accept')
        lines.append(f'meta skuid 12002 oifname "snx-xfrm" ip daddr {addr} tcp dport 22 accept')
    subprocess.run(["nft", "-f", "-"], input="\n".join(lines + ["}", "}",""]),
                   check=True, text=True, timeout=4)


async def prepare_sign_in(child, profile, local=None):
    # Only fixed markers and a validated DNS name may cross the lease boundary.
    stage = "challenge_timeout"
    try:
        async with asyncio.timeout(25):
            url = await challenge(child, profile)
        stage = "callback_missing"
        async with asyncio.timeout(3):
            while not any(row.split()[1] == "0100007F:1E63" and row.split()[3] == "0A"
                          for row in Path("/proc/net/tcp").read_text().splitlines()[1:]):
                await asyncio.sleep(.05)
        stage = "browser_handoff_failed"
        if local:
            (root / "deadline").write_text(str(int(time.time()) + 119))
            return asyncio.create_task(local.deliver(url))
        async with asyncio.timeout(3):
            _, writer = await asyncio.open_unix_connection(str(root / "browser/start"))
            try:
                writer.write(json.dumps(url).encode())
                await writer.drain()
            finally:
                writer.close()
        (root / "deadline").write_text(str(int(time.time()) + 119))
    except DestinationDenied as exc:
        with (root / exc.marker).open("x", encoding="ascii") as marker:
            if exc.host:
                marker.write(hostname(exc.host))
        raise
    except CheckpointError:
        (root / "challenge_missing").touch()
        raise
    except (OSError, TimeoutError):
        (root / stage).touch()
        raise


def authentication_failure(folder, local):
    # A connection to the SSH socket alone says nothing about OTP or IKE success.
    for marker, reason in (
        ("sysctl_mismatch", "xfrm_sysctl_failed"),
        ("xfrm_link", "xfrm_policy_failed"),
        ("xfrm_start", "xfrm_link_failed"),
        ("session_ready", "ipsec_setup_failed"),
        ("ike_rejected", "ike_denied"),
        ("ike_accepted", "office_mode_failed"),
        ("otp_received", "ike_exchange_failed"),
    ):
        if (folder / marker).is_file():
            return reason
    if local:
        return "ssh_after_callback" if (folder / "callback_connected").exists() else "ssh_no_callback"
    return None


async def authenticate(child, profile, local):
    handoff = await prepare_sign_in(child, profile, local)
    try:
        async with asyncio.timeout(120):
            while child.returncode is None:
                if handoff and handoff.done() and handoff.exception():
                    (root / "browser_handoff_failed").touch()
                    raise handoff.exception()
                if not local and (root / "browser/crash").exists():
                    raise ValueError()
                if (root / "tunnel_created").is_file() and Path("/sys/class/net/snx-xfrm").exists():
                    return
                await asyncio.sleep(.2)
        raise ValueError()
    except (ValueError, TimeoutError):
        marker = authentication_failure(root, local)
        if marker:
            (root / marker).touch()
        raise
    finally:
        if handoff:
            handoff.cancel()
            await asyncio.gather(handoff, return_exceptions=True)


async def run():
    config = json.loads((root / "policy").read_text())
    destinations = config.get("destinations", config["hosts"])
    profile = Profile(config["gateway"], tuple(destinations) or (config["gateway"],), config.get("port", 443))
    targets = [str(ipaddress.IPv4Address(t)) for t in config["targets"]]
    if json.loads(Path("/etc/atlas/snx-linux.json").read_text()) != {"os_name": "Linux"}:
        raise ValueError()
    Path("/run/snx").mkdir()
    try:
        protect(config, targets)
    except (OSError, subprocess.SubprocessError):
        (root / "filter_failed").touch()
        raise
    try:
        methods = await discover(profile)
    except CheckpointError as exc:
        # Fixed markers only. Engine output may contain sensitive information.
        code = str(exc)
        marker = code if code in {"discovery_timeout", "engine_unavailable"} else "discovery_failed"
        (root / marker).touch()
        raise
    if config["discovery"]:
        (root / "methods").write_text(json.dumps({"methods": methods}))
        (root / "filtered").touch()
        return
    if config["login"] not in methods:
        (root / "method_missing").touch()
        raise ValueError()
    (root / "filtered").touch()
    local = None
    if config.get("browser") == "ssh":
        from local_browser import LocalBrowser
        local = LocalBrowser(root, config)
    try:
        if local:
            await local.attach()
        else:
            async with asyncio.timeout(35):
                while not (root / "browser/ready").exists():
                    await asyncio.sleep(.2)
            async with asyncio.timeout(120):
                while not (root / "operator-ready").exists():
                    await asyncio.sleep(.2)
    except BaseException:
        if local:
            local.close()
        raise
    async with process(profile.command(config["login"]) + ["--no-dns=true"]) as child:
        try:
            if local:
                await local.supervise(authenticate(child, profile, local))
            else:
                await authenticate(child, profile, None)
        finally:
            if local:
                local.close()
        (root / "authenticated").touch()
        async with asyncio.timeout(20):
            while child.returncode is None:
                try:
                    if ready(targets):
                        break
                except (subprocess.SubprocessError, KeyError, IndexError):
                    pass
                await asyncio.sleep(.4)
            if child.returncode is not None:
                raise ValueError()
        address = office_address()
        (root / "address").write_text(address)
        await probe_target(targets[0], address)
        if child.returncode is not None or not ready(targets) or office_address() != address:
            raise ValueError()
        (root / "validated").touch()
        while child.returncode is None and ready(targets):
            await asyncio.sleep(1)
        raise ValueError()


async def main():
    task = asyncio.create_task(run())
    try:
        while not task.done() and not (root / "stop").exists():
            await asyncio.sleep(.2)
        task.cancel()
        await task
    except Exception:
        (root / "failed").touch()
    finally:
        (root / "done").touch()


if __name__ == "__main__":
    asyncio.run(main())
