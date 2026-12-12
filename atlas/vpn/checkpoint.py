"""Private snx-rs 6.7.2 adapter. Only run inside a disposable worker."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import re
import signal
from urllib.parse import urlsplit


LOGIN = r"vpn_[a-zA-Z0-9_-]{1,120}"
# snx-rs 6.7.2 prints the comma-separated factors for each visible realm.
METHOD = re.compile(r" *\[[^\r\n]{0,256}\]: (" + LOGIN + r") \(([^()\r\n]{1,512})\)")
METADATA = "/etc/atlas/snx-linux.json"


class CheckpointError(Exception):
    """Only stable error codes may cross the worker boundary."""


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

    def __post_init__(self):
        hostname(self.server)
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
            args.extend(["-o", login, "--tunnel-type", "ipsec"])
        return args

    def permits(self, url):
        if not url.isascii() or any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url):
            return False
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        # Gateways can spell out the default TLS port in the IdP URL.
        authority = parts.netloc.lower().removesuffix(":443")
        return parts.scheme == "https" and authority in self.destinations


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
        if profile.permits(line):
            return line
        if "://" in line:
            raise CheckpointError("destination_denied")
    raise CheckpointError("challenge_missing")
