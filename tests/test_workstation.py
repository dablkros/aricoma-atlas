"""Offline workstation enrollment, lease isolation and browser relay tests."""
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path("deployment/workstation").resolve()))
try:
    import bridge
    import mac
    import register
finally:
    sys.path.pop(0)

PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIH188Bc4yH9xR3PqGuZiMqZit/fkpMXS7FZZlDP6EoHS"
USER = bridge.account(PUB)


class Workstation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_alias_endpoint_and_strict_pin(self):
        path = self.root / "config"
        for host in ("127.0.0.1", "localhost", "a.b\nProxyCommand test", "bad:22", "a..com"):
            with self.assertRaises(ValueError):
                mac.config(host, 22, USER)
        for host, port in (("atlas.example.org", 22), ("new.example.org", 2222)):
            path.write_text(mac.config(host, port, USER))
            out = subprocess.check_output(["ssh", "-G", "-F", str(path), mac.ALIAS], text=True)
            self.assertIn("hostname " + host + "\n", out)
            self.assertIn("port " + str(port) + "\n", out)
            self.assertIn("hostkeyalias " + mac.ALIAS, out)
            self.assertRegex(out, r"stricthostkeychecking (true|yes)")
            self.assertRegex(out, r"updatehostkeys (false|no)")
            self.assertIn("identityfile ~/.atlas-workstation/id_ed25519", out)
            self.assertNotIn("localforward ", out)

    def test_pin_change_requires_explicit_rotation(self):
        base = self.root
        (base / "id_ed25519").touch()
        (base / "id_ed25519.pub").write_text(PUB)
        pin = base / "known_hosts"
        pin.write_text("previous pin")
        with patch.object(mac, "BASE", base), patch.object(mac.sys, "platform", "darwin"), \
                patch.object(mac.os, "getuid", return_value=base.stat().st_uid or 1), \
                patch.object(mac.os, "umask"), patch.object(mac.subprocess, "run") as run:
            if base.stat().st_uid == 0:
                self.skipTest("macOS enrollment requires a non-root account")
            for action in ("enroll", "endpoint"):
                with patch.object(sys, "argv", ["mac.py", action, "--host", "atlas.example.org", "--host-key", PUB]):
                    with self.assertRaises(SystemExit):
                        mac.main()
            run.assert_not_called()
            self.assertEqual(pin.read_text(), "previous pin")

    def test_account_binding_and_revocation(self):
        index = bridge.operator_index("operator")
        home = self.root / USER
        (home / ".ssh").mkdir(parents=True)
        (home / "operator").write_text(index)
        keys = home / ".ssh/authorized_keys"
        keys.write_text(bridge.restricted_key(PUB))
        (self.root / "bindings").mkdir()
        binding = self.root / "bindings" / index
        binding.write_text(USER)
        entry = SimpleNamespace(pw_shell=bridge.SHELL, pw_dir=str(home), pw_uid=2048)
        with patch.object(bridge.pwd, "getpwnam", return_value=entry):
            self.assertEqual(bridge.pairing("operator", self.root), (USER, 2048))
            with self.assertRaises(FileNotFoundError):
                bridge.pairing("other", self.root)
            keys.write_text(PUB)
            with self.assertRaises(ValueError):
                bridge.pairing("operator", self.root)
            binding.unlink()
            with self.assertRaises(FileNotFoundError):
                bridge.pairing("operator", self.root)

    def test_effective_sshd_restrictions(self):
        rules = Path("deployment/workstation/sshd.match").read_text()
        with patch.object(subprocess, "check_output", return_value=rules):
            register.verify_sshd(USER)
        with patch.object(subprocess, "check_output", return_value=rules.replace("DisableForwarding yes", "DisableForwarding no")):
            with self.assertRaises(SystemExit):
                register.verify_sshd(USER)

    def test_job_is_pinned_before_attach(self):
        # Keep Unix paths short even on macOS.
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as control:
            root = Path(tmp).resolve()
            job = root / ("a" * 32) / "ssh"
            job.mkdir(parents=True)
            (root / "ssh").symlink_to(job)
            (job / "workstation").write_text(USER)
            self.assertIsNone(bridge.pending(USER, [root]))
            control.bind(str(job / "control"))
            self.assertEqual(bridge.pending(USER, [root]), job)
            self.assertIsNone(bridge.pending("other", [root]))
            (job.parent / "stop").touch()
            self.assertIsNone(bridge.pending(USER, [root]))

    def test_frames_and_control_disconnect(self):
        a, b = socket.socketpair()
        c, d = socket.socketpair()
        control, worker = socket.socketpair()
        sink = io.BytesIO()
        with a, b, c, d, control, worker, c.makefile("rb") as source:
            b.settimeout(2)
            result = []
            thread = threading.Thread(target=lambda: result.append(bridge.pump(a, source, sink, control, 3)))
            thread.start()
            d.sendall(b"\0")
            d.sendall(b"\x03abc")
            self.assertEqual(b.recv(3), b"abc")
            b.sendall(b"xyz")
            d.sendall(b"\0\x01!")
            self.assertEqual(b.recv(1), b"!")
            worker.close()
            thread.join(4)
            self.assertEqual(result, [False])
            self.assertEqual(sink.getvalue(), b"\0\x03xyz")

    def test_idle_agent_answers_only_ping_without_binding_callback(self):
        from concurrent.futures import ThreadPoolExecutor
        left, right = socket.socketpair()
        with left, right, right.makefile("rb") as stdout, right.makefile("wb") as stdin:
            left.settimeout(2)
            with ThreadPoolExecutor(max_workers=1) as pool:
                client = pool.submit(mac.session, SimpleNamespace(stdout=stdout, stdin=stdin),
                                     lambda: self.fail("idle probe bound a port"))
                try:
                    left.sendall(b"P")
                    self.assertEqual(left.recv(1), b"p")
                finally:
                    left.shutdown(socket.SHUT_RDWR)
                client.result(timeout=3)

    def test_paired_callback_lifetime(self):
        # Simulate SSH stdin/stdout with a socket pair and a single local browser.
        from concurrent.futures import ThreadPoolExecutor
        left, right = socket.socketpair()
        binding = self.root / "binding"
        binding.write_text(USER)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, left, right, \
                socket.socket(socket.AF_UNIX) as control, socket.socket(socket.AF_UNIX) as callback, \
                left.makefile("rb") as src, left.makefile("wb") as sink, \
                right.makefile("rb") as stdout, right.makefile("wb") as stdin:
            job = Path(tmp)
            for sock, name in ((control, "control"), (callback, "callback")):
                sock.bind(str(job / name))
                sock.listen(1)
                sock.settimeout(4)
            port = []
            def listener():
                sock = socket.socket()
                sock.bind(("127.0.0.1", 0))
                port.append(sock.getsockname())
                return sock
            with patch.object(bridge, "pending", return_value=job), patch.object(bridge.signal, "alarm"), \
                    ThreadPoolExecutor(max_workers=2) as pool:
                server = pool.submit(bridge.serve, USER, binding, src, sink)
                client = pool.submit(mac.session, SimpleNamespace(stdout=stdout, stdin=stdin), listener)
                try:
                    with control.accept()[0] as link:
                        link.sendall(b"1")
                        with socket.create_connection(port[0], timeout=3) as browser:
                            browser.sendall(b"synthetic request")
                            with callback.accept()[0] as target:
                                target.settimeout(3)
                                self.assertEqual(target.recv(32), b"synthetic request")
                                target.sendall(b"synthetic response")
                                self.assertEqual(browser.recv(32), b"synthetic response")
                        self.assertFalse(server.done())
                    server.result(timeout=3)
                finally:
                    left.shutdown(socket.SHUT_RDWR)
                client.result(timeout=3)
