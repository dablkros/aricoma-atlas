"""Offline regression tests for the disposable collector and its Unix client."""

import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from atlas.prophylaxis.errors import AuthenticationFailedError, HostKeyUnknownError, NxosResultStorageError, SSH_AUTH_ERRORS
from atlas.vpn import collector_app, interactive


ENTRYPOINT = str(Path(__file__).resolve().parents[1] / "deployment/checkpoint/collector.py")


class CheckpointCollectorTests(unittest.TestCase):
    def test_collector_can_prepare_private_ansible_home(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            trusted = directory / "known_hosts"
            trusted.write_text("test-only")
            original = os.umask(0o077)
            try:
                with patch("uvicorn.run") as start:
                    runpy.run_path(ENTRYPOINT, run_name="__main__")
                self.assertEqual(start.call_args.kwargs["uds"], "/lease/http")
                with patch.object(collector_app.backend, "known_hosts_file", trusted):
                    home = collector_app.backend._prepare_home(directory, require_keys=True)
                self.assertEqual(home.stat().st_mode & 0o777, 0o700)
                self.assertEqual((home / ".ssh").stat().st_mode & 0o777, 0o700)
                copy = home / ".ssh/known_hosts"
                self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
                self.assertEqual(copy.read_text(), "test-only")
            finally:
                os.umask(original)

    def test_execution_failure_reaches_backend_without_credentials(self):
        client = TestClient(runpy.run_path(ENTRYPOINT)["app"])
        body = {
            "host": "192.0.2.1", "port": 22, "transport": "ssh",
            "platform": "f5-big-ip-tmos", "collector_id": "f5_raw",
            "check_id": "device_facts", "raw_mode": "identity",
            "credentials": {"password": "fixture-password", "username": "fixture-user"},
        }
        errors = (HostKeyUnknownError, AuthenticationFailedError, NxosResultStorageError, *SSH_AUTH_ERRORS.values())
        for error in errors:
            exc = error()
            with patch.object(collector_app.backend, "execute", side_effect=exc):
                response = client.post("/execute", json=body)
            self.assertEqual(response.status_code, 502)
            self.assertNotIn("fixture", response.text)
            with patch.object(interactive.socket, "socket"), patch.object(
                interactive.http.client, "HTTPConnection"
            ) as http:
                upstream = http.return_value.getresponse.return_value
                upstream.status = response.status_code
                upstream.read.return_value = response.content
                with self.assertRaises(interactive.VPNProphylaxisError) as caught:
                    interactive.post(Path("/mock"), body)
                self.assertEqual(caught.exception.code, exc.code)
                http.return_value.close.assert_called_once()
        bad = client.post("/execute", json={**body, "credentials": "fixture-password"})
        self.assertEqual(bad.status_code, 422)
        self.assertNotIn("fixture", bad.text)

    def test_untrusted_or_large_diagnostics_stay_generic(self):
        for content in (
            b'{"error":{"code":"private-token"}}',
            b'{"error":{"code":[]}}',
            b'{"error":{"code":"host_key_unknown"}}' + b" " * 1025,
            b"not-json",
        ):
            upstream = Mock(status=502)
            upstream.read.return_value = content
            self.assertEqual(interactive._collector_failure(upstream), "vpn_collection_failed")
            upstream.read.assert_called_once_with(1025)
