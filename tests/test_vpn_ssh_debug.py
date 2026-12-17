"""Offline SSH diagnostic checks. No external listeners or customer credentials."""
import asyncio
import hashlib
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import paramiko

from deployment.checkpoint import ssh_probe
from scripts import vpn_debug


class Device(paramiko.ServerInterface):
    def __init__(self):
        self.logins = []
        self.channels = []

    def check_auth_password(self, username, password):
        self.logins.append(username)
        return paramiko.AUTH_SUCCESSFUL if password == "fixture" else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        self.channels.append(kind)
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED


class DebugSSH(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = paramiko.RSAKey.generate(2048)

    async def exercise(self, fingerprint, password):
        device = Device()
        client, remote = socket.socketpair()
        with client, remote, paramiko.Transport(remote) as server:
            server.add_server_key(self.key)
            import threading
            server.start_server(event=threading.Event(), server=device)
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                ticket = b"a" * 64
                digest = hashlib.sha256(ticket).hexdigest().encode()
                async def check(streams):
                    return await ssh_probe.authenticate(client, *streams)
                def operator():
                    with socket.socket(socket.AF_UNIX) as channel:
                        channel.settimeout(5)
                        channel.connect(str(root / "debug-login"))
                        channel.sendall(ticket)
                        vpn_debug.device_login(channel, lambda: True)
                task = asyncio.create_task(ssh_probe.with_operator(root, digest, check))
                await asyncio.sleep(0)
                with patch("builtins.input", side_effect=[fingerprint, "tester"]), \
                        patch("getpass.getpass", return_value=password) as prompt:
                    await asyncio.to_thread(operator)
                result = await task
                self.assertFalse((root / "debug-login").exists())
                self.assertEqual(device.channels, [])
                self.assertEqual(prompt.call_count, len(device.logins))
                return result, device.logins

    async def test_password_only_no_shell(self):
        self.assertEqual(await self.exercise(self.key.fingerprint, "fixture"), ("ssh_authenticated", ["tester"]))

    async def test_no_retry(self):
        self.assertEqual(await self.exercise(self.key.fingerprint, "incorrect"), ("ssh_auth_failed", ["tester"]))

    async def test_mismatch_never_prompts_or_authenticates(self):
        self.assertEqual(await self.exercise("wrong", "fixture"), ("ssh_cancelled", []))

    async def test_wrong_ticket_never_contacts_device(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            check = AsyncMock()
            task = asyncio.create_task(ssh_probe.with_operator(root, b"0" * 64, check))
            await asyncio.sleep(0)
            with socket.socket(socket.AF_UNIX) as channel:
                channel.connect(str(root / "debug-login"))
                channel.sendall(b"x" * 64)
                self.assertEqual(await task, "ssh_cancelled")
            check.assert_not_awaited()

    def test_disconnect_before_handshake_no_prompt(self):
        client, remote = socket.socketpair()
        remote.close()
        with client, patch("builtins.input") as user, patch("getpass.getpass") as password:
            vpn_debug.device_login(client, lambda: True)
            user.assert_not_called()
            password.assert_not_called()
