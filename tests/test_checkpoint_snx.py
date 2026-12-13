import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from atlas.vpn import checkpoint as snx


class Adapter(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.profile = snx.Profile("vpn.example.org", ("id.example.org",))
        self.child = AsyncMock(returncode=0)
        self.child.wait.return_value = 0

    def test_validation(self):
        for host in ("--help", "vpn.example.org:443", "127.0.0.1", "localhost"):
            with self.assertRaises(snx.CheckpointError):
                snx.Profile(host, self.profile.destinations)
        with self.assertRaises(snx.CheckpointError):
            self.profile.command("vpn_test --ignore-server-cert")
        args = self.profile.command("vpn_test")
        self.assertIn("ipsec", args)
        self.assertEqual(args[args.index("--transport-type") + 1], "kernel")
        self.assertIn(snx.METADATA, args)
        self.assertNotIn("--ignore-server-cert", args)

    @patch("asyncio.create_subprocess_exec")
    async def test_info(self, spawn):
        spawn.return_value = self.child
        self.child.stdout.readline.side_effect = [
            b" [Test]: vpn_test (identity_provider)\n",
            b"[Other]: vpn_other (password)\n",
            b"  [Multi]: vpn_multi (certificate, identity_provider)\n",
            b"[]: vpn_test (identity_provider)\n",
            b"[Other]: vpn_false (not_identity_provider)\n", b""]
        self.assertEqual(await snx.discover(self.profile), ["vpn_multi", "vpn_test"])

    async def test_challenge(self):
        self.assertTrue(self.profile.permits("https://id.example.org/start"))
        url = "https://ID.example.org:443/start"
        self.child.stdout.readline.side_effect = [b"notice", url.encode()]
        self.assertEqual(await snx.challenge(self.child, self.profile), url)

    async def test_denied(self):
        for url in ("http://id.example.org", "https://id.example.org@evil.example",
                    "https://id.example.org.evil.example", "https://id.example.org:8443", "https://id.example.org:443:443",
                    "https://id.example.org\\@evil.example"):
            self.child.stdout.readline.side_effect = [(url + "/private").encode()]
            with self.assertRaisesRegex(snx.CheckpointError, "^destination_denied$"):
                await snx.challenge(self.child, self.profile)

    @patch("asyncio.create_subprocess_exec")
    async def test_exit(self, spawn):
        spawn.return_value = self.child
        self.child.stdout.readline.side_effect = [b""]
        self.child.wait.return_value = 1
        with self.assertRaisesRegex(snx.CheckpointError, "discovery_failed"):
            await snx.discover(self.profile)
