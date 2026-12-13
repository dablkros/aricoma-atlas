"""Synthetic local browser checks. No VPN, browser or SSH server required."""
import asyncio
import importlib.util
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / "deployment/checkpoint/local_browser.py"
spec = importlib.util.spec_from_file_location("local_browser", source)
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)


class LocalBrowserTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "ssh").mkdir()
        self.browser = local.LocalBrowser(self.root, {"ssh_uid": os.getuid(), "backend_uid": os.getuid()})
        self.addCleanup(self.browser.close)
        if not hasattr(socket, "SO_PEERCRED"):
            self.enterContext(patch.object(local, "peer_uid", return_value=os.getuid()))

    async def connect(self, name):
        path = self.root / name
        async with asyncio.timeout(3):
            while not path.is_socket():
                await asyncio.sleep(.01)
            reader, writer = await asyncio.open_unix_connection(str(path))
            self.addCleanup(writer.close)
            return reader, writer

    async def test_control_disconnect_cancels_operation(self):
        task = asyncio.create_task(self.browser.attach())
        reader, writer = await self.connect("ssh/control")
        await asyncio.wait_for(task, 2)
        self.assertEqual(await reader.readexactly(1), b"1")
        self.assertFalse((self.root / "ssh/control").exists())
        writer.close()
        with self.assertRaisesRegex(RuntimeError, "ssh_lost"):
            await asyncio.wait_for(self.browser.supervise(asyncio.sleep(5)), 2)
        self.assertTrue((self.root / "ssh_lost").exists())

    async def test_link_and_relay_are_ephemeral(self):
        async def fake_forward(accept):
            with await accept() as peer:
                await asyncio.get_running_loop().sock_sendall(peer, b"fixture")
        url = "https://id.example.org/start"
        with patch.object(self.browser, "forward", fake_forward):
            task = asyncio.create_task(self.browser.deliver(url))
            link, _ = await self.connect("local-url")
            self.assertEqual(await link.readline(), url.encode() + b"\n")
            relay, _ = await self.connect("ssh/callback")
            self.assertEqual(await relay.read(), b"fixture")
            await asyncio.wait_for(task, 2)
        self.assertFalse((self.root / "local-url").exists())
        self.assertFalse((self.root / "ssh/callback").exists())

    async def test_wrong_uid_cannot_consume_link(self):
        async with local.endpoint(self.root / "local-url", os.getuid() + 1) as accept:
            pending = asyncio.create_task(accept())
            reader, _ = await self.connect("local-url")
            self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
            self.assertFalse(pending.done())
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
