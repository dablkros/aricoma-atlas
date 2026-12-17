"""Private snx-rs 6.7.2 adapter. Only run inside a disposable worker."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from ipaddress import ip_address
import re
import signal
from urllib.parse import urlsplit


LOGIN = r"vpn_[a-zA-Z0-9_-]{1,120}"
# snx-rs 6.7.2 prints the comma-separated factors for each visible realm.
METHOD = re.compile(r" *\[[^\r\n]{0,256}\]: (" + LOGIN + r") \(([^()\r\n]{1,512})\)")
METADATA = "/etc/atlas/snx-linux.json"


# Shared, fixed vocabulary for the worker and the backend. No packet text.
ICMP_CODES = {0: 1, 3: 16, 5: 4, 8: 1, 11: 2, 12: 3}
ICMP_LABELS = {
    f"{prefix}_{kind}_{code}"
    for prefix in ("icmp", "icmp56")
    for kind, count in ICMP_CODES.items() for code in range(count)
}
DEBUG_COUNTERS = ICMP_LABELS | {
    "tcp_syn_out", "tcp_synack_in", "tcp_rst_in", "tcp_drop",
    "icmp_in", "icmp_drop", "icmp_unreachable", "icmp_admin_prohibited",
    "icmp_fragmentation_needed", "keepalive_in", "keepalive_out", "keepalive_drop",
    "nat_t_in", "nat_t_out", "rx56", "rx56_tcp", "rx56_udp", "rx56_icmp",
    "rx56_drop", "rx56_icmp_drop", "rx56_icmp_quotes_target",
}


class CheckpointError(Exception):
    """Only stable error codes may cross the worker boundary."""


class DestinationDenied(CheckpointError):
    def __init__(self, marker, host=None):
        super().__init__("destination_denied")
        self.marker = marker
        self.host = host


def hostname(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        raise CheckpointError("invalid_host")
    labels = value.split(".")
    if len(labels) < 2 or not re.fullmatch("[a-z]{2,63}", labels[-1]) or any(
        not re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in labels
    ):
        raise CheckpointError("invalid_host")
    return value


@dataclass(frozen=True)
class Profile:
    server: str
    destinations: tuple[str, ...]
    port: int = 443
    tunnel_type: str = "ipsec"
    transport_type: str | None = None
    ike_version: str | None = None

    def interfaces(self):
        if self.tunnel_type == "ssl":
            return {"ssl": "snx-tun"}
        choices = {"kernel": "snx-xfrm", "udp": "snx-tun", "tcpt": "snx-tun"}
        return choices if self.transport_type == "auto" else {self.transport_type: choices[self.transport_type]}

    def __post_init__(self):
        hostname(self.server)
        if self.tunnel_type == "ipsec":
            if self.transport_type is None:
                object.__setattr__(self, "transport_type", "udp")
            if self.ike_version is None:
                object.__setattr__(self, "ike_version", "auto")
            if self.transport_type not in ("auto", "kernel", "tcpt", "udp") or self.ike_version not in ("auto", "1", "2"):
                raise CheckpointError("invalid_ipsec_options")
        elif self.tunnel_type != "ssl" or self.transport_type is not None or self.ike_version is not None:
            raise CheckpointError("invalid_tunnel")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise CheckpointError("invalid_port")
        if not isinstance(self.destinations, tuple) or not self.destinations:
            raise CheckpointError("missing_destinations")
        for host in self.destinations:
            hostname(host)

    def command(self, login=None):
        target = self.server if self.port == 443 else f"{self.server}:{self.port}"
        args = ["snx-rs", "-m", "info" if login is None else "standalone",
                "-s", target, "--log-level", "error", "--client-logging-data", METADATA]
        if login is not None:
            if not isinstance(login, str) or not re.fullmatch(LOGIN, login):
                raise CheckpointError("invalid_login")
            args.extend(["-o", login, "--tunnel-type", self.tunnel_type])
            if self.tunnel_type == "ipsec":
                args.extend(["--transport-type", self.transport_type, "--ike-version", self.ike_version])
        return args

    def validate_destination(self, url):
        if not url.isascii() or any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url):
            raise DestinationDenied("destination_invalid")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            raise DestinationDenied("destination_invalid") from None
        if not parts.hostname or parts.username is not None:
            raise DestinationDenied("destination_invalid")
        if parts.scheme != "https":
            raise DestinationDenied("destination_scheme")
        if port not in (None, 443):
            raise DestinationDenied("destination_port")
        try:
            ip_address(parts.hostname)
        except ValueError:
            pass
        else:
            raise DestinationDenied("destination_ip")
        try:
            host = hostname(parts.hostname)
        except CheckpointError:
            raise DestinationDenied("destination_invalid") from None
        if parts.netloc.lower() not in (host, host + ":443"):
            raise DestinationDenied("destination_invalid")
        if host not in self.destinations:
            raise DestinationDenied("destination_denied", host)

    def permits(self, url):
        try:
            self.validate_destination(url)
        except DestinationDenied:
            return False
        return True


@asynccontextmanager
async def process(args):
    # Caller supplies a read-only image, fresh HOME and no user configuration.
    try:
        child = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=16384,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/run/snx"},
        )
    except OSError:
        raise CheckpointError("engine_unavailable") from None
    try:
        yield child
    finally:
        if child.returncode is None:
            try:
                child.send_signal(signal.SIGINT)
                await asyncio.wait_for(child.wait(), 5)
            except asyncio.TimeoutError:
                if child.returncode is None:
                    child.kill()
            except ProcessLookupError:
                pass
        await child.wait()


async def output(child):
    for _ in range(256):
        try:
            raw = await child.stdout.readline()
        except ValueError:
            raise CheckpointError("engine_output_limit") from None
        if not raw:
            return
        yield raw.decode("utf-8", "replace").rstrip("\r\n")
    raise CheckpointError("engine_output_limit")


async def discover(profile):
    try:
        async with asyncio.timeout(20), process(profile.command()) as child:
            methods = set()
            async for line in output(child):
                match = METHOD.fullmatch(line)
                if match and "identity_provider" in {factor.strip() for factor in match[2].split(",")}:
                    methods.add(match[1])
            if await child.wait():
                raise CheckpointError("discovery_failed")
            return sorted(methods)
    except TimeoutError:
        raise CheckpointError("discovery_timeout") from None


async def challenge(child, profile):
    async for line in output(child):
        if "://" in line:
            profile.validate_destination(line)
            return line
    raise CheckpointError("challenge_missing")
