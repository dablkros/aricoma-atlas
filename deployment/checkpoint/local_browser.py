"""Single-lease SSH browser transport. Linux worker only, no host TCP listeners."""
import asyncio
from contextlib import asynccontextmanager, suppress
import socket
import struct


def peer_uid(conn):
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


@asynccontextmanager
async def endpoint(path, uid):
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_UNIX) as server:
        server.setblocking(False)
        server.bind(str(path))
        try:
            server.listen(4)
            # The worker has no CHOWN capability. Enforce the UID on each accepted fd.
            path.chmod(0o666)
            async def accept():
                while True:
                    conn, _ = await loop.sock_accept(server)
                    if peer_uid(conn) == uid:
                        return conn
                    conn.close()
            yield accept
        finally:
            path.unlink(missing_ok=True)


class LocalBrowser:
    def __init__(self, root, config):
        self.root = root
        self.uid = config["ssh_uid"]
        self.backend = config["backend_uid"]
        self.control = None

    async def attach(self):
        async with endpoint(self.root / "ssh/control", self.uid) as accept:
            try:
                async with asyncio.timeout(120):
                    self.control = await accept()
                    await asyncio.get_running_loop().sock_sendall(self.control, b"1")
            except TimeoutError:
                (self.root / "ssh_timeout").touch()
                raise
        (self.root / "ssh_connected").touch()

    async def forward(self, accept):
        # Pass the connected fd directly to socat. No HTTP parsing, probes or logs.
        with await accept() as conn:
            (self.root / "callback_connected").touch()
            conn.setblocking(True)
            child = await asyncio.create_subprocess_exec(
                "socat", "STDIO", "TCP4:127.0.0.1:7779", stdin=conn, stdout=conn,
                stderr=asyncio.subprocess.DEVNULL)
            try:
                if await child.wait():
                    raise RuntimeError("relay_failed")
            finally:
                if child.returncode is None:
                    with suppress(ProcessLookupError):
                        child.kill()
                    await child.wait()

    async def deliver(self, url):
        loop = asyncio.get_running_loop()
        async with endpoint(self.root / "ssh/callback", self.uid) as callback:
            relay = asyncio.create_task(self.forward(callback))
            try:
                async with endpoint(self.root / "local-url", self.backend) as receive:
                    async with asyncio.timeout(110):
                        with await receive() as client:
                            await loop.sock_sendall(client, url.encode("ascii") + b"\n")
                del url
                await relay
            finally:
                relay.cancel()
                await asyncio.gather(relay, return_exceptions=True)

    async def supervise(self, operation):
        loop = asyncio.get_running_loop()
        connection = asyncio.create_task(loop.sock_recv(self.control, 1))
        task = asyncio.create_task(operation)
        try:
            await asyncio.wait([connection, task], return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                return await task
            (self.root / "ssh_lost").touch()
            raise RuntimeError("ssh_lost")
        finally:
            for pending in (connection, task):
                pending.cancel()
            await asyncio.gather(connection, task, return_exceptions=True)

    def close(self):
        if self.control:
            self.control.close()
