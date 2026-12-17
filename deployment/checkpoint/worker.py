import asyncio
import errno
import ipaddress
import json
from pathlib import Path
import re
import socket
import subprocess
import time

from checkpoint import DEBUG_COUNTERS, ICMP_CODES, ICMP_LABELS
from checkpoint import CheckpointError, DestinationDenied, Profile, challenge, discover, process, hostname

root = Path("/lease")


def ip(*args):
    return subprocess.check_output(["ip", *args], timeout=3, text=True)


def selection(profile):
    # The interface alone cannot distinguish UDP, TCPT and SSL.
    transport = "ssl" if profile.tunnel_type == "ssl" else (root / "esp_transport").read_text().strip()
    interface = profile.interfaces().get(transport)
    if not interface:
        (root / "transport_mismatch").touch()
        raise ValueError("transport_mismatch")
    return transport, interface


def tun_available():
    import fcntl
    # Linux TUNGETFEATURES, no device creation or namespace changes.
    with open("/dev/net/tun", "r+b", buffering=0) as tun:
        return bool(int.from_bytes(fcntl.ioctl(tun, 0x800454cf, bytes(4)), "little") & 1)


def ready(targets, interface):
    links = json.loads(ip("-j", "-d", "addr", "show", "dev", interface))
    link = links[0]
    info = link["linkinfo"]
    if not targets or "UP" not in link["flags"] or link["ifname"] != interface:
        return False
    if not any(a["family"] == "inet" and a["scope"] == "global"
               for a in link["addr_info"]):
        return False
    if interface == "snx-tun":
        if info["info_kind"] != "tun" or info.get("info_data", {}).get("type", "tun") != "tun":
            return False
    elif interface != "snx-xfrm" or info["info_kind"] != "xfrm" or not xfrm_ready(info):
        return False
    return all(json.loads(ip("-j", "route", "get", t))[0]["dev"] == interface for t in targets)


def xfrm_ready(info):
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
            and directions == {"in", "out"})


def office_address(interface):
    links = json.loads(ip("-j", "-4", "addr", "show", "dev", interface))
    for entry in links[0]["addr_info"]:
        if entry["family"] == "inet" and entry["scope"] == "global":
            address = ipaddress.IPv4Address(entry["local"])
            if not (address.is_unspecified or address.is_loopback or address.is_multicast):
                return str(address)
    raise ValueError("office_address_missing")


async def probe_target(target, address, interface, *, ssh=None):
    # A disappearing tunnel route must never send a management probe via eth0.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode("ascii") + b"\0")
        probe.bind((address, 0))
        probe.setblocking(False)
        async with asyncio.timeout(6):
            await asyncio.get_running_loop().sock_connect(probe, (target, 22))
        if ssh is not None:
            from ssh_probe import authenticate
            probe.setblocking(True)
            return await authenticate(probe, *ssh)
        return "connected"


def counters(interface):
    try:
        stats = Path("/sys/class/net") / interface / "statistics"
        return tuple(int((stats / name).read_text()) for name in ("rx_bytes", "tx_bytes"))
    except (OSError, ValueError):
        return None


def firewall_counts():
    # Only read the disposable worker table. Never export raw rules or packet data.
    try:
        table = subprocess.check_output(["nft", "-j", "list", "table", "inet", "atlas"],
                                        text=True, timeout=1, stderr=subprocess.DEVNULL)
        counts = {}
        for entry in json.loads(table)["nftables"]:
            rule = entry.get("rule", {})
            label = rule.get("comment")
            if label in DEBUG_COUNTERS or label in ("input_drop", "output_drop", "forward_drop", "tcp_out", "tcp_in"):
                for expr in rule["expr"]:
                    if "counter" in expr:
                        counts[label] = counts.get(label, 0) + expr["counter"]["packets"]
        return counts
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def route_snapshot(target, address, interface):
    # Reproduce the socket's explicit Office Mode bind and SO_BINDTODEVICE.
    try:
        route = json.loads(ip("-j", "-4", "route", "get", target, "from", address,
                              "oif", interface, "ipproto", "tcp", "dport", "22"))[0]
        if route["dev"] != interface:
            return None
        info = json.loads(ip("-j", "-4", "addr", "show", "dev", interface))[0]
        prefix = next(a["prefixlen"] for a in info["addr_info"] if a["local"] == address)
        return dict(interface=interface, source=address, prefix=prefix, mtu=info["mtu"],
                    gateway=str(ipaddress.IPv4Address(route["gateway"])) if route.get("gateway") else None)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError, StopIteration):
        return None


def sample(interface):
    result = firewall_counts()
    traffic = counters(interface)
    if traffic:
        result.update(rx_bytes=traffic[0], tx_bytes=traffic[1])
    return result


def delta(before, after):
    return {k: after[k] - before[k] for k in before.keys() & after.keys() if after[k] >= before[k]}


def diagnostic_delta(before, after):
    values = delta(before, after)
    packets = {key: values.pop(key) for key in sorted(values.keys() & DEBUG_COUNTERS)}
    if packets:
        # Keep zeros for headline counters, omit unused ICMP type/code buckets.
        values["packets"] = {k: v for k, v in packets.items() if v or k not in ICMP_LABELS}
    return values


async def netcat_check(target):
    # Fixed executable, approved IPv4 and port only. Never return client output.
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/nc.openbsd", "-n", "-z", "-v", "-w", "6", str(ipaddress.IPv4Address(target)), "22",
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        async with asyncio.timeout(8):
            return "connected" if await proc.wait() == 0 else "nc_failed"
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


async def test_connectivity(child, targets, interface, address, ipsec, stability, debug=False):
    start = sample(interface)
    attempts = []
    measurements = []
    route = route_snapshot(targets[0], address, interface)
    reply = root / "ka_reply"
    keepalive = "waiting" if ipsec else "not_applicable"

    last_traffic = {}

    def record(snapshot=None):
        current = sample(interface) if snapshot is None else snapshot
        data = dict(keepalive=keepalive, attempts=attempts, measurements=measurements,
                    route=route, **diagnostic_delta(start, current))
        if "rx_bytes" in data and "tx_bytes" in data:
            last_traffic.update(rx_bytes=data["rx_bytes"], tx_bytes=data["tx_bytes"])
        elif last_traffic:
            data.update(last_traffic, traffic_last_known=True)
        if ipsec:
            try:
                count, rtt = map(int, reply.read_text().split())
                data.update(keepalive_replies=count, last_rtt_us=rtt)
            except FileNotFoundError:
                if keepalive == "missing":
                    data["keepalive_replies"] = 0
            except (OSError, ValueError):
                pass  # Older images only have the presence marker.
        tmp = root / "diagnostics.tmp"
        tmp.write_text(json.dumps(data))
        tmp.replace(root / "diagnostics")

    def check():
        if child.returncode is not None or not ready(targets, interface) or office_address(interface) != address:
            raise ValueError("tunnel_lost")

    def check_debug():
        nonlocal keepalive
        check()
        if ipsec and (not reply.is_file() or time.time() - reply.stat().st_mtime > 60):
            keepalive = "stale"
            (root / "keepalive_failed").touch()
            raise ValueError("keepalive_failed")

    async def ssh_login(verifier):
        from ssh_probe import with_operator
        task = asyncio.create_task(with_operator(root, verifier, lambda streams: probe_target(
            targets[0], address, interface, ssh=streams)))
        try:
            while not task.done():
                await asyncio.wait([task], timeout=2)
                check_debug()
            return task.result()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def probe(method="tcp", verifier=None):
        for attempt in range(1 if debug else 3):
            if attempt:
                await asyncio.sleep(2)
            check()
            before = sample(interface)
            try:
                if method == "ssh":
                    result = await ssh_login(verifier)
                elif method == "nc":
                    result = await netcat_check(targets[0])
                else:
                    await probe_target(targets[0], address, interface)
                    result = "connected"
            except OSError as exc:
                failure = exc
                if isinstance(exc, TimeoutError):
                    result = "timeout"
                elif isinstance(exc, ConnectionRefusedError):
                    result = "refused"
                elif exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH):
                    result = "unreachable"
                else:
                    raise
            after = sample(interface)
            attempts.append(result)
            measurements.append(dict(method=method, rx_before=before.get("rx_bytes"), tx_before=before.get("tx_bytes"),
                                     rx_after=after.get("rx_bytes"), tx_after=after.get("tx_bytes"),
                                     **diagnostic_delta(before, after)))
            record(after)
            check()
            if result == "connected":
                return
            if attempt == 2:
                (root / ("target_" + result)).touch()
                raise failure

    try:
        if ipsec:
            (root / "waiting_keepalive").touch()
            deadline = time.monotonic() + 40
            ticks = 0
            while not reply.is_file():
                if debug and ticks % 4 == 0:
                    record()
                ticks += 1
                if child.returncode is not None or time.monotonic() >= deadline:
                    keepalive = "missing"
                    (root / "keepalive_failed").touch()
                    raise ValueError("keepalive_failed")
                check()
                await asyncio.sleep(.5)
            keepalive = "confirmed"
            (root / "waiting_keepalive").unlink(missing_ok=True)
        record()
        if debug:
            # One request at a time. Neither input nor commands come from a shell.
            deadline = time.monotonic() + 600
            next_sample = 0
            (root / "debug_ready").touch()
            while time.monotonic() < deadline:
                if time.monotonic() >= next_sample:
                    check_debug()
                    record()
                    next_sample = time.monotonic() + 2
                for method in ("tcp", "nc", "ssh"):
                    command = root / ("debug_" + method)
                    if command.is_file():
                        verifier = command.read_bytes() if method == "ssh" else None
                        command.unlink()
                        if len(attempts) >= 6:
                            raise ValueError("debug_limit")
                        try:
                            async with asyncio.timeout(deadline - time.monotonic()):
                                await probe(method, verifier)
                        except TimeoutError:
                            break
                await asyncio.sleep(.2)
            (root / "debug_expired").touch()
            raise ValueError("debug_expired")
        await probe()
        if stability:
            (root / "monitoring").touch()
            await monitor(child, targets, interface, address, duration=600)
            (root / "monitoring").unlink(missing_ok=True)
            if ipsec and (not reply.is_file() or time.time() - reply.stat().st_mtime > 60):
                keepalive = "stale"
                (root / "keepalive_failed").touch()
                raise ValueError("keepalive_failed")
            await probe()
    finally:
        record()


def allow_keepalive(interface, debug=False):
    # snx-rs 6.7.2 binds this inner UDP flow to its tunnel. Never allow it on eth0.
    if interface not in ("snx-tun", "snx-xfrm"):
        raise ValueError("invalid_interface")
    addr = ipaddress.IPv4Address((root / "ka_peer").read_text())
    if addr.is_unspecified or addr.is_loopback or addr.is_multicast or addr.is_link_local:
        raise ValueError("invalid_keepalive_peer")
    verdict = 'counter accept comment "keepalive_out"' if debug else "accept"
    rule = f'insert rule inet atlas output meta skuid 0 oifname "{interface}" ip daddr {addr} udp dport 18234 {verdict}'
    if debug:
        rule += (f'\ninsert rule inet atlas input iifname "{interface}" ip saddr {addr} '
                 'udp sport 18234 counter comment "keepalive_in"')
    subprocess.run(["nft", "-f", "-"], input=rule + "\n", check=True, text=True, timeout=4)


def debug_input(dev, target):
    # Non-terminal observation rules, including ICMP errors from intermediate routers.
    tcp = f'{dev} ip saddr {target} tcp sport 22'
    yield f'{tcp} tcp flags & (syn | ack) == (syn | ack) counter comment "tcp_synack_in"'
    yield f'{tcp} tcp flags & rst == rst counter comment "tcp_rst_in"'
    yield f'{dev} ip protocol icmp counter comment "icmp_in"'
    yield f'{dev} icmp type 3 counter comment "icmp_unreachable"'
    yield f'{dev} icmp type 3 icmp code {{ 9, 10, 13 }} counter comment "icmp_admin_prohibited"'
    yield f'{dev} icmp type 3 icmp code 4 counter comment "icmp_fragmentation_needed"'
    yield f'{dev} ip length 56 counter comment "rx56"'
    for proto in ("tcp", "udp", "icmp"):
        yield f'{dev} ip length 56 ip protocol {proto} counter comment "rx56_{proto}"'
    # RFC 792: 8-byte ICMP header followed by the original IPv4 header.
    # Require IHL=5, fragment offset zero and TCP before matching the quoted
    # destination and port. Only the match count leaves the kernel.
    yield (f'{dev} ip length 56 icmp type {{ 3, 5, 11, 12 }} '
           '@th,64,8 == 0x45 @th,112,16 & 0x1fff == 0 @th,136,8 == 6 '
           f'@th,192,32 == 0x{int(target):08x} @th,240,16 == 22 '
           'counter comment "rx56_icmp_quotes_target"')
    for kind, count in ICMP_CODES.items():
        for code in range(count):
            match = f'icmp type {kind} icmp code {code}'
            yield f'{dev} {match} counter comment "icmp_{kind}_{code}"'
            yield f'{dev} ip length 56 {match} counter comment "icmp56_{kind}_{code}"'


def protect(config, targets, interfaces):
    debug = config.get("debug", False)
    interfaces = set(interfaces)
    if debug and (not config.get("connectivity_test") or len(targets) != 1):
        raise ValueError("invalid_debug")
    lines = ["table inet atlas {", "chain input { type filter hook input priority 0; policy drop;"]
    if config.get("connectivity_test"):
        for interface in interfaces:
            if interface not in ("snx-tun", "snx-xfrm"):
                raise ValueError("invalid_interface")
            for addr in targets:
                # Count replies before conntrack filtering, without accepting them.
                lines.append(f'iifname "{interface}" ip saddr {ipaddress.IPv4Address(addr)} tcp sport 22 counter comment "tcp_in"')
    gateway = ipaddress.IPv4Address(config["gateway_address"])
    if debug:
        target = ipaddress.IPv4Address(targets[0])
        lines.append(f'iifname "eth0" ip saddr {gateway} udp sport 4500 counter comment "nat_t_in"')
        for interface in interfaces:
            lines.extend(debug_input(f'iifname "{interface}"', target))
    lines.append('iifname lo accept; ct state established,related accept; udp sport { 500, 4500 } accept; ip protocol esp accept;')
    if debug:
        # Only packets which missed all existing accepts reach these counters.
        for interface in interfaces:
            dev = f'iifname "{interface}"'
            lines.extend([f'{dev} ip length 56 counter comment "rx56_drop"',
                          f'{dev} ip length 56 ip protocol icmp counter comment "rx56_icmp_drop"',
                          f'{dev} ip protocol icmp counter comment "icmp_drop"',
                          f'{dev} ip saddr {target} tcp sport 22 counter comment "tcp_drop"'])
    lines.extend(['counter drop comment "input_drop"; }',
             'chain forward { type filter hook forward priority 0; policy drop; counter drop comment "forward_drop"; }',
             "chain output { type filter hook output priority -150; policy drop;"])
    if debug:
        lines.append(f'oifname "eth0" ip daddr {gateway} udp dport 4500 counter comment "nat_t_out"')
        for interface in interfaces:
            lines.append(f'meta skuid 0 oifname "{interface}" ip daddr {target} tcp dport 22 '
                         'tcp flags & (syn | ack) == syn counter comment "tcp_syn_out"')
    lines.extend([f'meta skuid 0 oifname "eth0" ip daddr {ipaddress.IPv4Address(config["gateway_address"])} tcp dport {int(config.get("port", 443))} accept',
             f'meta skuid 0 oifname "eth0" ip daddr {ipaddress.IPv4Address(config["gateway_address"])} udp dport {{ 500, 4500 }} accept',
             f'meta skuid 0 oifname "eth0" ip daddr {ipaddress.IPv4Address(config["gateway_address"])} ip protocol esp accept',
             "meta skuid 0 oifname lo accept", "oifname lo ip daddr 127.0.0.1 tcp dport 7779 meta skuid 12001 accept",
             "oifname lo ip saddr 127.0.0.1 tcp sport 5900 meta skuid 12001 accept",
             "oifname lo ip daddr 127.0.0.1 tcp dport 5900 meta skuid 12001 accept"])
    for host, address in config["hosts"].items():
        hostname(host)
        addr = ipaddress.IPv4Address(address)
        if not addr.is_global or addr.is_multicast:
            raise ValueError()
        lines.append(f'meta skuid 12001 oifname "eth0" ip daddr {addr} tcp dport 443 accept')
    for interface in interfaces:
        if interface not in ("snx-xfrm", "snx-tun"):
            raise ValueError("invalid_interface")
        for addr in targets:
            for uid in (0, 12002):
                verdict = 'counter accept comment "tcp_out"' if uid == 0 and config.get("connectivity_test") else "accept"
                lines.append(f'meta skuid {uid} oifname "{interface}" ip daddr {ipaddress.IPv4Address(addr)} tcp dport 22 {verdict}')
    if debug:
        lines.append('udp dport 18234 counter comment "keepalive_drop"')
    lines.append('counter drop comment "output_drop"')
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


def authentication_failure(folder, local, tunnel_type="ipsec"):
    if tunnel_type == "ssl":
        if (folder / "sysctl_mismatch").is_file():
            return "ssl_sysctl_failed"
        if (folder / "session_ready").is_file():
            return "ssl_setup_failed"
        if (folder / "otp_received").is_file():
            return "ssl_auth_failed"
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
                if (root / "tunnel_created").is_file():
                    transport, interface = selection(profile)
                    if Path("/sys/class/net", interface).exists():
                        (root / "transport").write_text(transport)
                        return interface
                await asyncio.sleep(.2)
        raise ValueError()
    except (ValueError, TimeoutError):
        marker = authentication_failure(root, local, profile.tunnel_type)
        if marker:
            (root / marker).touch()
        raise
    finally:
        if handoff:
            handoff.cancel()
            await asyncio.gather(handoff, return_exceptions=True)


async def monitor(child, targets, interface, address, duration=None):
    until = time.monotonic() + duration if duration is not None else None
    while child.returncode is None and ready(targets, interface) and office_address(interface) == address:
        (root / "healthy").touch()
        if until is not None and time.monotonic() >= until:
            return
        await asyncio.sleep(1)
    raise ValueError("tunnel_lost")


async def run():
    config = json.loads((root / "policy").read_text())
    destinations = config.get("destinations", config["hosts"])
    profile = Profile(config["gateway"], tuple(destinations) or (config["gateway"],), config.get("port", 443),
                      config.get("tunnel_type", "ipsec"), config.get("transport_type"), config.get("ike_version"))
    targets = [str(ipaddress.IPv4Address(t)) for t in config["targets"]]
    if json.loads(Path("/etc/atlas/snx-linux.json").read_text()) != {"os_name": "Linux"}:
        raise ValueError()
    Path("/run/snx").mkdir()
    try:
        protect(config, targets, profile.interfaces().values())
    except (OSError, subprocess.SubprocessError):
        (root / "filter_failed").touch()
        raise
    if not config["discovery"] and "snx-tun" in profile.interfaces().values():
        try:
            if not tun_available():
                raise OSError("no_tun")
        except OSError:
            (root / "tun_unavailable").touch()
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
                interface = await local.supervise(authenticate(child, profile, local))
            else:
                interface = await authenticate(child, profile, None)
        finally:
            if local:
                local.close()
        (root / "authenticated").touch()
        async with asyncio.timeout(20):
            while child.returncode is None:
                try:
                    if ready(targets, interface):
                        if profile.tunnel_type == "ipsec":
                            if not (root / "ka_peer").is_file():
                                await asyncio.sleep(.2)
                                continue
                            allow_keepalive(interface, config.get("debug", False))
                        break
                except (subprocess.SubprocessError, KeyError, IndexError):
                    pass
                await asyncio.sleep(.4)
            if child.returncode is not None:
                raise ValueError()
        address = office_address(interface)
        (root / "address").write_text(address)
        try:
            if config.get("connectivity_test"):
                await test_connectivity(child, targets, interface, address,
                                        profile.tunnel_type == "ipsec", config.get("stability_test"), config.get("debug", False))
            else:
                await probe_target(targets[0], address, interface)
                if child.returncode is not None or not ready(targets, interface) or office_address(interface) != address:
                    raise ValueError()
            (root / "validated").touch()
            await monitor(child, targets, interface, address)
        finally:
            (root / "healthy").unlink(missing_ok=True)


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
