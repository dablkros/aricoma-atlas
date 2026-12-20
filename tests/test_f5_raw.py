"""Offline BIG-IP tests. No network or device credentials required."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import paramiko

from atlas.prophylaxis.ansible_backend import AnsibleBackend, _failure_from_event
from atlas.prophylaxis.errors import HostKeyUnknownError
from atlas.prophylaxis.models import CheckId, CollectorId, RawCollectorResult
from atlas.prophylaxis.platforms import ANSIBLE_PLATFORMS
from atlas.prophylaxis.run_store import FileRunStore
from atlas.prophylaxis.runs import DeviceFactsRunService
from atlas.vpn import collector_app
from automation.library import atlas_f5_tmsh as tmsh


class Channel:
    def __init__(self, stdout=b"ok", stderr=b"", rc=0, eof=True):
        self.out, self.err = stdout, stderr
        self.rc, self.eof_received = rc, eof
        self.closed = not eof

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self.closed = True

    def exec_command(self, command):
        self.command = command

    def recv_ready(self):
        return bool(self.out)

    def recv_stderr_ready(self):
        return bool(self.err)

    def recv(self, size):
        block, self.out = self.out[:size], self.out[size:]
        return block

    def recv_stderr(self, size):
        block, self.err = self.err[:size], self.err[size:]
        return block

    def exit_status_ready(self):
        return True

    def recv_exit_status(self):
        return self.rc


class F5Tests(unittest.TestCase):
    def setUp(self):
        self.params = dict(
            host="192.0.2.1", port=22, username="fixture-user", password="fixture-secret",
            connect_timeout=3, command_timeout=2, known_hosts_path="mocked",
            mode="full_collection", max_bytes=1048576,
        )

    def test_native_sequential_reuse_redaction_large_output_and_cleanup(self):
        certs = b"cert\n" * 190000 + b"ENDCERT"
        channels = [Channel(b"fixture-user fixture-secret"), Channel(stderr=b"Syntax Error: unexpected argument")]
        channels += [Channel() for _ in range(len(tmsh.FULL) - 3)] + [Channel(certs)]
        opened = []

        def start(timeout):
            if opened:
                self.assertTrue(opened[-1].closed)
            opened.append(channels[len(opened)])
            return opened[-1]

        with patch("paramiko.SSHClient") as factory:
            client = factory.return_value.__enter__.return_value
            transport = client.get_transport.return_value
            transport.open_session.side_effect = start
            records = tmsh.collect(self.params)
            client.connect.assert_called_once()
            client.load_host_keys.assert_called_once_with("mocked")
            self.assertIsInstance(client.set_missing_host_key_policy.call_args.args[0], paramiko.RejectPolicy)
            factory.return_value.__exit__.assert_called_once()
        self.assertEqual(len(opened), 43)
        self.assertEqual(tuple(c.command for c in opened), tmsh.FULL)
        self.assertEqual(opened[0].command, "show sys version")
        self.assertEqual(opened[-1].command, "cd /; list sys file ssl-cert recursive")
        self.assertTrue(opened[-1].closed)
        self.assertNotIn("fixture-", json.dumps(records))
        self.assertEqual(records[1]["message"], "tmsh_error")
        self.assertEqual(records[-1]["stdout"].encode(), certs)

    def test_channel_errors(self):
        for ch, expected in (
            (Channel(b"Syntax Error: unexpected argument"), "tmsh_error"),
            (Channel(stderr=b"Access denied"), "permission denied"),
            (Channel(b"Permission denied"), "permission denied"),
            (Channel(b"x" * 32765 + b"--More--"), "interactive_pagination"),
            (Channel(rc=1), "command_execution_error"),
            (Channel(b"Output truncated"), "incomplete_output"),
            (Channel(rc=-1), "incomplete_output"),
            (Channel(eof=False), "incomplete_output"),
            (Channel(b"x" * 65537), "output_limit_exceeded"),
            (Channel(stderr=b"unexpected diagnostic"), "command_execution_error"),
        ):
            with self.subTest(expected=expected):
                transport = Mock()
                transport.open_session.return_value = ch
                result = tmsh.execute(transport, tmsh.FULL[0], 1, 65536, ())
                self.assertEqual(result["message"], expected)
                self.assertNotIn("stdout", result)
                self.assertTrue(ch.closed)

    def test_timeout_and_refused_channel_do_not_reconnect(self):
        with patch("paramiko.SSHClient") as factory:
            self.params["mode"] = "identity"
            client = factory.return_value.__enter__.return_value
            transport = client.get_transport.return_value
            transport.open_session.side_effect = [
                TimeoutError(), paramiko.SSHException("refused"), Channel(), Channel(),
            ]
            records = tmsh.collect(self.params)
            self.assertEqual(records[0]["message"], "command timeout")
            self.assertEqual(records[1]["message"], "ssh_channel_failed")
            self.assertEqual(records[-1]["stdout"], "ok")
            client.connect.assert_called_once()

    def test_auth_diagnostics(self):
        for exc, expected in (
            (paramiko.AuthenticationException("Authentication timeout."), "ssh_auth_timeout"),
            (paramiko.AuthenticationException("Authentication failed: transport shut down or saw EOF"),
             "ssh_auth_interrupted"),
            (paramiko.BadAuthenticationType("fixture", ["publickey"]), "ssh_auth_method_unsupported"),
            (paramiko.ssh_exception.PartialAuthentication(["password"]), "ssh_auth_incomplete"),
            (paramiko.AuthenticationException("fixture-secret"), "authentication_failed"),
        ):
            code = tmsh.auth_error_code(exc)
            self.assertEqual(code, expected)
            result = {"msg": "authentication failed", "atlas_error_code": code}
            self.assertEqual(_failure_from_event({"event_data": {"res": result}}).code, expected)
        for invalid in ("fixture-secret", []):
            result = {"msg": "authentication failed", "atlas_error_code": invalid}
            self.assertEqual(_failure_from_event({"event_data": {"res": result}}).code, "authentication_failed")

    def test_partial_auth_never_opens_channel(self):
        with patch("paramiko.SSHClient") as factory:
            transport = factory.return_value.__enter__.return_value.get_transport.return_value
            transport.is_authenticated.return_value = False
            with self.assertRaises(paramiko.ssh_exception.PartialAuthentication):
                tmsh.collect(self.params)
            transport.open_session.assert_not_called()

    def test_auth_failure_and_cleanup(self):
        with patch("paramiko.SSHClient") as factory:
            client = factory.return_value.__enter__.return_value
            client.connect.side_effect = paramiko.AuthenticationException()
            with self.assertRaises(paramiko.AuthenticationException):
                tmsh.collect(self.params)
            factory.return_value.__exit__.assert_called_once()
        for message, code in (("authentication failed", "authentication_failed"),
                              ("could not connect to device", "connection_failed"),
                              ("bad host key", "host_key_mismatch")):
            event = {"event_data": {"res": {"msg": message}}}
            self.assertEqual(_failure_from_event(event).code, code)

    def test_missing_host_keys_blocks_even_with_non_strict_global_default(self):
        runner = Mock()
        backend = AnsibleBackend(
            Path(__file__).resolve().parents[1] / "automation", known_hosts_file=Path("absent-test-file"),
            strict_host_keys=False, connect_timeout=2, command_timeout=2, job_timeout=3,
            fortios_validate_certs=True, runner=runner,
        )
        with self.assertRaises(HostKeyUnknownError):
            backend.execute(host="192.0.2.1", port=22, profile=ANSIBLE_PLATFORMS[tmsh.PLATFORM],
                            collector_id=CollectorId.F5_RAW, check_id=CheckId.FULL_COLLECTION,
                            credentials={}, raw_mode="full_collection")
        runner.assert_not_called()

    def test_vpn_dispatch(self):
        request = collector_app.CollectorRequest(
            host="192.0.2.1", port=22, platform=tmsh.PLATFORM, transport="ssh",
            collector_id="f5_raw", check_id="full_collection", raw_mode="full_collection",
            credentials={},
        )
        with patch.object(collector_app.backend, "execute") as execute:
            collector_app.collect(request)
            self.assertEqual(execute.call_args.kwargs["profile"].module_family, "atlas_f5_tmsh")

    def test_partial_site_export_without_parsing(self):
        device = {
            "id": 5, "name": "standby", "primary_ip4": {"address": "192.0.2.1/24"},
            "platform": {"slug": tmsh.PLATFORM},
            "tenant": {"name": "Lab", "slug": "lab"}, "site": {"name": "DC", "slug": "dc"},
            "device_type": {"manufacturer": {"slug": "f5", "name": "F5"}, "model": "Tenant"},
            "custom_fields": {"credential_profile": "lab", "profylaxia_checks": ["full_collection"]},
        }
        records = [dict(command=c, stdout="ok", started_at="2026-12-16T12:00:00Z",
                        finished_at="2026-12-16T12:00:01Z") for c in tmsh.FULL]
        for i, error in enumerate(("command timeout", "permission denied", "output_limit_exceeded",
                                   "unsupported_command")):
            records[i].update(message=error, failed=True)
        records[-1]["stdout"] = "cert\n" * 180000 + "ENDCERT"
        backend, bao = Mock(), Mock()
        backend.execute.return_value = RawCollectorResult(
            platform=tmsh.PLATFORM, collector=CollectorId.F5_RAW, status="ok", data={"commands": records},
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = FileRunStore(Path(tmp))
            service = DeviceFactsRunService(Mock(), bao, backend=backend, store=store, concurrency=1)
            service.netbox.get_prophylaxis_devices.return_value = [device]
            run = service.submit()
            with patch("atlas.prophylaxis.runs.parse_command_output", side_effect=AssertionError):
                service.run(run.run_id)
            completed = service.get(run.run_id)
            self.assertEqual(completed.status, "PARTIAL")
            self.assertEqual(completed.results[0].evaluation.value, "WARNING")
            bao.get_device_credentials.assert_called_once_with(
                "f5", "lab", authentication="ssh", purpose="prophylaxis",
            )
            self.assertIn("Raw collection artifacts:", store.text_report_path(run.run_id).read_text())
            reports = completed.raw_reports
            path = store.site_report_path(run.run_id, reports[0].artifact, f5=True)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            payload = json.loads(path.read_text())
            self.assertEqual(set(payload), {"run_id", "schema_version", "collected_at", "tenant", "site", "devices"})
            self.assertEqual(payload["schema_version"], "1.0")
            item, = payload["devices"]
            self.assertEqual(set(item), {"hostname", "ip_address", "device_type", "vendor", "model",
                                         "platform", "driver", "collection_stats", "collection_output"})
            self.assertEqual(item["collection_stats"], {"status": "partial", "successful": 39, "failed": 11})
            output = item["collection_output"]
            self.assertEqual(set(output[0]), {"command", "status", "duration_ms", "timestamp_start",
                                              "timestamp_end", "truncated", "raw_cli", "error"})
            self.assertEqual(output[0]["status"], "timeout")
            self.assertIsNone(output[0]["raw_cli"])
            self.assertEqual(output[1]["status"], "permission_denied")
            self.assertTrue(output[2]["truncated"])
            self.assertEqual(output[3]["status"], "unsupported")
            self.assertEqual(output[4]["status"], "success")
            self.assertEqual(len(output), 50)
            self.assertTrue(all(i["error"] == "missing_device_timezone" for i in output[-7:]))
            output = output[:-7]
            self.assertEqual(output[-1]["duration_ms"], 1000)
            self.assertEqual(output[-1]["raw_cli"], records[-1]["stdout"])
            self.assertIsNone(output[-1]["error"])

    def test_device_failure_and_independent_ha_member(self):
        def device(identifier):
            return {
                "id": identifier, "name": f"member-{identifier}",
                "primary_ip4": {"address": f"192.0.2.{identifier}/24"},
                "platform": {"slug": tmsh.PLATFORM},
                "device_type": {"manufacturer": {"slug": "f5"}},
                "custom_fields": {"credential_profile": "lab", "profylaxia_checks": ["identity"]},
            }

        backend, netbox = Mock(), Mock()
        netbox.get_prophylaxis_devices.return_value = [device(1), device(2)]
        backend.execute.side_effect = [
            HostKeyUnknownError(),
            RawCollectorResult(
                platform=tmsh.PLATFORM, collector=CollectorId.F5_RAW, status="ok",
                data={"commands": [dict(command=c, stdout="ok") for c in tmsh.IDENTITY]},
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            store = FileRunStore(Path(tmp))
            service = DeviceFactsRunService(netbox, Mock(), backend=backend, store=store, concurrency=1)
            run = service.submit()
            service.run(run.run_id)
            report, = service.get(run.run_id).raw_reports
            path = store.site_report_path(run.run_id, report.artifact, f5=True)
            failed, ok = json.loads(path.read_text())["devices"]
            self.assertEqual(failed["collection_stats"]["status"], "failed")
            self.assertEqual(failed["collection_output"][0]["error"], "host_key_unknown")
            self.assertIsNone(failed["collection_output"][0]["timestamp_start"])
            self.assertEqual(ok["collection_stats"]["successful"], 4)
            self.assertEqual(ok["collection_stats"]["status"], "completed")
            self.assertEqual(backend.execute.call_count, 2)
