"""Offline F5 full collection, including protected log downloads."""
import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from atlas.prophylaxis.f5_logs import collection_window, log_observation, planned_logs
from atlas.prophylaxis.models import RawCollectorResult
from atlas.vpn import collector_app
from automation.library import atlas_f5_tmsh as tmsh
from test_f5_raw import Channel
import test_prophylaxis_tenants as fixtures

RANGE = "12/16/2026:18:39:50--12/9/2026:18:39:50"


class WindowTests(unittest.TestCase):
    def test_absolute_range_crosses_dst(self):
        nb = Mock()
        nb.get.return_value = {"time_zone": "Europe/Bratislava"}
        for date, expected in (
            ("2026-12-16T17:39:50+00:00", RANGE),
            ("2026-03-31T12:00:00+00:00", "3/31/2026:14:00:00--3/24/2026:13:00:00"),
            ("2026-10-28T12:00:00+00:00", "10/28/2026:13:00:00--10/21/2026:14:00:00"),
        ):
            window = collection_window(nb, {"site": {"id": 8}}, datetime.fromisoformat(date))
            nb.get.assert_called_with("/api/dcim/sites/8/")
            self.assertEqual(window["range"], expected)
            self.assertEqual(datetime.fromisoformat(window["end"]) - datetime.fromisoformat(window["start"]),
                             timedelta(hours=168))
        for zone, code in (("bad/zone", "invalid_device_timezone"),
                           ("Europe/Bratislava", "ambiguous_log_range")):
            window = collection_window(nb, {"site": {"time_zone": zone}},
                                       datetime(2026, 10, 25, 1, 15, tzinfo=timezone.utc))
            self.assertEqual(window["error"], code)
        for value in ("7d", RANGE + "; bash", RANGE.replace("12/9/", "12/32/"), RANGE.replace("12/9/", "12/15/")):
            with self.assertRaises(ValueError):
                tmsh.log_commands(value)

    def test_tmsh_filter_and_pre_filter_history(self):
        old = planned_logs({"range": RANGE})
        legacy = planned_logs({"range": RANGE, "severity_filter": "0-4"})
        self.assertNotIn("notice", legacy[0])
        commands = planned_logs({"range": RANGE, "severity_filter": tmsh.LTM_POLICY})
        self.assertEqual(commands, tmsh.log_commands(RANGE))
        for kind, original, command in zip(tmsh.LOG_TYPES, old, commands, strict=True):
            self.assertEqual(original, f"show sys log {kind} range {RANGE}")
            prefix, pattern = command.split(' | grep -E "')
            self.assertEqual(prefix, original)
            self.assertTrue(pattern.endswith('"'))
            for level in ("emerg", "alert", "crit", "err", "warning", "warn"):
                self.assertRegex(f"  {kind} 12-15 09:00:00 {level} event", pattern[:-1])
            for level in ("notice", "info", "debug"):
                self.assertNotRegex(f"{kind} 12-15 09:00:00 {level} err warning", pattern[:-1])

    def test_network_pack(self):
        required = {
            "show net interface", "show net trunk", "list net trunk", "show net route", "show net arp",
            "list sys management-ip", "list sys management-route", "list sys dns", "list sys ntp",
            "cd /; list net vlan recursive", "cd /; list net self recursive", "cd /; list net route-domain recursive",
        }
        self.assertTrue(required.issubset(tmsh.FULL))
        self.assertEqual(len(set(tmsh.FULL)), 43)
        self.assertFalse(any(c.startswith("list net management-") for c in tmsh.FULL))

    def test_no_matches_and_transport_errors(self):
        marker = b"No log message found that matches query. File may be empty\r\n"
        for channel in (Channel(marker), Channel(marker, rc=1), Channel(b"", stderr=marker)):
            result = tmsh.drain(channel, 1024, float("inf"), log=True)
            self.assertEqual(result["stdout"], marker.decode())
        for channel, error in (
            (Channel(marker, eof=False), "incomplete_output"),
            (Channel(marker, rc=-1), "incomplete_output"),
            (Channel(marker, stderr=b"Permission denied"), "permission denied"),
            (Channel(b"Syntax Error: unexpected argument"), "tmsh_syntax_error"),
            (Channel(b"", stderr=b"Syntax Error: unexpected argument"), "tmsh_syntax_error"),
            (Channel(b"01020036:3: operation failed"), "tmsh_system_error"),
            (Channel(b"Unknown command"), "unsupported_command"),
            (Channel(b"grep: invalid option", stderr=b"Permission denied"), "permission denied"),
            (Channel(b"Unsupported command"), "unsupported_command"),
            (Channel(b"grep: invalid option"), "severity_filter_rejected"),
            (Channel(b"grep: memory exhausted"), "command_execution_error"),
            (Channel(b"", stderr=b"Usage: grep [OPTION]"), "severity_filter_rejected"),
            (Channel(b"Output was truncated"), "incomplete_output"),
        ):
            self.assertEqual(tmsh.drain(channel, 1024, float("inf"), log=True)["message"], error)

    def test_tmm_observations_do_not_imply_weekly_coverage(self):
        body = ("tmm boot_marker : fixture\ntmm 10-29 16:46:55 notice permission denied\n"
                "tmm 10-29 16:38:53 notice " + tmsh.NO_MATCH)
        output = tmsh.drain(Channel(body.encode()), 1024, float("inf"), log=True)
        item = dict(raw_cli=output["stdout"], status="success", truncated=False)
        observation = log_observation(item)
        self.assertEqual(observation["query_result"], "records_observed")
        self.assertEqual(observation["first_timestamp_in_output"], "10-29 16:46:55")
        self.assertEqual(observation["last_timestamp_in_output"], "10-29 16:38:53")
        self.assertEqual(observation["coverage"], "unverified")
        self.assertEqual(log_observation(dict(item, raw_cli=""))["query_result"], "empty_output")
        clipped = log_observation(dict(item, raw_cli=tmsh.NO_MATCH, truncated=True))
        self.assertEqual(clipped["query_result"], "unknown")
        self.assertEqual(clipped["output_completeness"], "incomplete")

    def test_transport_boundaries(self):
        out = b"Dec 15 14:01:02 test process: permission denied\n" * 30000
        result = tmsh.drain(Channel(out, stderr=b"Warning: test"), tmsh.LOG_LIMIT, float("inf"), log=True)
        self.assertEqual(result["stdout"].encode(), out)
        self.assertEqual(result["stderr"], "Warning: test")
        clipped = tmsh.drain(Channel(out), 65536, float("inf"), log=True)
        self.assertTrue(clipped["truncated"])
        self.assertTrue(out.startswith(clipped["stdout"].encode()))
        self.assertGreater(len(clipped["stdout"]), 65000)
        invalid = tmsh.drain(Channel(b"Syntax Error: Invalid Date"), 100, float("inf"), log=True)
        self.assertEqual(invalid["message"], "invalid_date_range")

    def test_log_markers_and_real_pager(self):
        for body in (b"Dec 15 14:01:02 test process: press enter", b"event mentions --More--"):
            self.assertEqual(tmsh.drain(Channel(body), 1024, float("inf"), log=True)["stdout"], body.decode())
        paged = tmsh.drain(Channel(b"line\n--More--"), 1024, float("inf"), log=True)
        self.assertEqual(paged["message"], "interactive_pagination")

    def test_one_transport_full_pack(self):
        channels = []
        def open_channel(timeout):
            ch = Channel(b"passphrase top-secret\n-----BEGIN PRIVATE KEY-----\nfixture\n-----END PRIVATE KEY-----")
            channels.append(ch)
            return ch
        with patch("paramiko.SSHClient") as factory:
            client = factory.return_value.__enter__.return_value
            client.get_transport.return_value.open_session.side_effect = open_channel
            records = tmsh.collect(dict(host="example.invalid", port=22, username="user", password="pwd",
                                        connect_timeout=3, command_timeout=2, known_hosts_path="mock",
                                        mode="full_collection", max_bytes=1048576, log_range=RANGE))
            client.connect.assert_called_once()
        self.assertEqual(len(channels), 50)
        self.assertTrue(all(c.closed for c in channels))
        self.assertEqual(tuple(c.command for c in channels), tmsh.FULL + tmsh.log_commands(RANGE))
        self.assertNotIn("top-secret", str(records))
        self.assertNotIn("fixture", str(records))
        self.assertTrue(all(c.command.startswith(("show ", "list ", "cd /; list ", "cd /; show ")) for c in channels))

    def test_only_explicit_filter_rejection_retries_once(self):
        channels = [Channel() for _ in tmsh.FULL] + [
            Channel(b"", stderr=b'Syntax Error: unexpected argument "|"'),
            Channel(b"grep: invalid option"),
            Channel(b"Syntax Error: unexpected argument"),
            Channel(b"Syntax Error: Invalid Date"),
            Channel(b"Permission denied: grep"),
            Channel(b"01020036:3: operation failed"),
            Channel(b"Syntax Error: invalid command show sys log ltm range abc | grep -E abc"),
            Channel(b""),
        ]
        emitted = []
        with patch("paramiko.SSHClient") as factory:
            transport = factory.return_value.__enter__.return_value.get_transport.return_value
            transport.open_session.side_effect = channels
            tmsh.collect(dict(host="example.invalid", port=22, username="user", password="pwd",
                              connect_timeout=3, command_timeout=2, known_hosts_path="mock",
                              mode="full_collection", max_bytes=1048576, log_range=RANGE), emitted.append)
        logs = emitted[len(tmsh.FULL):]
        self.assertEqual(len(logs), 7)
        self.assertEqual(transport.open_session.call_count, len(tmsh.FULL) + 8)
        self.assertEqual(logs[0]["filter_fallback"], "severity_filter_rejected")
        self.assertEqual(logs[0]["command"], "show sys log ltm range " + RANGE)
        self.assertEqual(logs[0]["message"], "severity_filter_rejected")
        self.assertTrue(all("filter_fallback" not in item for item in logs[1:]))
        self.assertEqual([item["command"] for item in logs[1:]], list(tmsh.log_commands(RANGE)[1:]))

    def test_vpn_window_forwarding(self):
        request = collector_app.CollectorRequest(
            host="192.0.2.1", port=22, platform=tmsh.PLATFORM, transport="ssh", credentials={},
            collector_id="f5_raw", check_id="full_collection", raw_mode="full_collection", f5_log_range=RANGE)
        with patch.object(collector_app.backend, "execute") as execute:
            collector_app.collect(request)
            self.assertEqual(execute.call_args.kwargs["f5_log_range"], RANGE)


class WeeklyDownloadTests(unittest.TestCase):
    setUp = fixtures.TenantRunTests.setUp
    launch = fixtures.TenantRunTests.launch

    def test_site_batches_respect_encoded_limit(self):
        store = self.service.store
        self.assertEqual(store.MAX_REPORT_BYTES, 256 * 1024 * 1024)
        reports = [{"line": "č\n" * 100} for _ in range(4)]
        with patch.object(store, "MAX_REPORT_BYTES", 1000):
            parts = list(store._site_batches({"devices": reports}))
            self.assertEqual(len(parts), 2)
            for part in parts:
                encoded = json.dumps(part, ensure_ascii=False, indent=2).encode()
                self.assertLess(len(encoded), store.MAX_REPORT_BYTES)
            self.assertEqual([d for p in parts for d in p["devices"]], reports)

    def test_weekly_records_and_no_matches_round_trip(self):
        self.check_weekly_round_trip(False)

    def test_filter_retry_preserves_range_and_filters_downloads(self):
        self.check_weekly_round_trip(True)

    def check_weekly_round_trip(self, retry):
        device = fixtures.device(1, 9)
        device["site"] = {"name": "DC", "time_zone": "Europe/Bratislava"}
        device["custom_fields"]["profylaxia_checks"] = ["full_collection"]
        self.netbox.get_prophylaxis_devices.return_value = [device]
        empty = {"kernel", "tmm"}
        outputs = {kind: (tmsh.NO_MATCH if kind in empty else f"{kind} 12-15 09:00:00 notice drop\n{kind} 12-15 09:00:01 err event")
                   + "\r\n" for kind in tmsh.LOG_TYPES}

        outputs["ltm"] += "ltm 12-15 09:00:02 notice h mcpd[1]: Pool /P/a member /P/b:80 monitor status down.\n"
        outputs["security"] += "security 12-15 09:00:02 err h AUTHCACHE Error processing cookie secret-example\n"

        def collect(**kw):
            channels = [Channel() for _ in tmsh.FULL] + [Channel(v.encode()) for v in outputs.values()]
            if retry:
                channels.insert(len(tmsh.FULL), Channel(b'Syntax Error: unexpected argument "grep"'))
            with patch("paramiko.SSHClient") as factory:
                client = factory.return_value.__enter__.return_value
                client.get_transport.return_value.open_session.side_effect = channels
                records = tmsh.collect(dict(host="example.invalid", port=22, username="user", password="pwd",
                                            connect_timeout=3, command_timeout=2, known_hosts_path="mock",
                                            mode="full_collection", max_bytes=1048576, log_range=kw["f5_log_range"]))
            return RawCollectorResult(platform=tmsh.PLATFORM, collector="f5_raw", status="ok",
                                      data={"commands": records})

        self.backend.execute.side_effect = collect
        run = self.launch("tenants/9/runs")
        self.assertEqual(run["status"], "COMPLETED")
        root = Path(run["report_path"]).parent / "logs" / "1"
        manifest = json.loads((root / "manifest.json").read_text())
        self.assertEqual(manifest["collection_window"]["device_timezone"], "Europe/Bratislava")
        self.assertEqual(manifest["collection_window"]["severity_filter"], tmsh.LTM_POLICY)
        artifact = run["raw_reports"][0]["artifact"]
        url = f"/api/prophylaxis/runs/{run['run_id']}/reports/{artifact}"
        exported = self.client.get(url + "/download", headers=self.headers).json()["devices"][0]
        self.assertEqual(exported["collection_stats"]["successful"], 50)
        self.assertEqual(manifest.pop("artifact"), artifact)
        detail = self.client.get(url + "/devices/1", headers=self.headers).json()
        self.assertEqual(detail["weekly_logs"], manifest)
        self.assertEqual(detail["f5_health"]["pools"]["down"], 1)
        self.assertNotIn("secret-example", json.dumps(exported))
        self.assertIn("pool_down_events", Path(run["report_path"]).read_text())
        for kind, file, item in zip(outputs, manifest["files"], exported["collection_output"][-7:], strict=True):
            self.assertEqual(file["command"], item["command"])
            if retry and kind == "ltm":
                self.assertEqual(file["filter_fallback"], "severity_filter_rejected")
                self.assertEqual(item["command"], "show sys log ltm range " +
                                 self.backend.execute.call_args.kwargs["f5_log_range"])
                zipped = self.client.get(url + "/devices/1/logs/logs.zip", headers=self.headers)
                with ZipFile(io.BytesIO(zipped.content)) as archive:
                    self.assertEqual(archive.read("ltm.log"), item["raw_cli"].encode())
                    self.assertNotIn(b"notice drop", archive.read("ltm.log"))
            else:
                self.assertNotIn("filter_fallback", file)
                self.assertIn(" | grep -E ", item["command"])
            self.assertTrue(item["command"].startswith(f"show sys log {kind} range "))
            self.assertEqual(item["status"], "success")
            self.assertIsNone(item["error"])
            self.assertNotIn("query_result", item)
            self.assertEqual(file["query_result"], "no_matches" if kind in empty else "records_observed")
            expected = outputs[kind] if kind in empty else outputs[kind].split("\n", 1)[1]
            self.assertEqual(file["severity_counts"]["5"], int(kind not in empty) + int(kind == "ltm"))
            if kind == "security":
                expected = expected.replace("secret-example", "<redacted>")
            self.assertEqual(file["severity_counts"]["3"], int(kind not in empty) + int(kind == "security"))
            self.assertEqual(item["raw_cli"], expected)
            self.assertEqual((root / f"{kind}.log").read_bytes(), expected.encode())

    def test_ha_files_and_authorization(self):
        devices = [fixtures.device(i, 9) for i in (1, 4)]
        for device in devices:
            device["site"] = {"name": "DC", "id": 7, "time_zone": "Europe/Bratislava"}
            device["custom_fields"]["profylaxia_checks"] = ["full_collection"]
        self.netbox.get_prophylaxis_devices.return_value = devices
        def collect(**kw):
            records = [dict(command=c, stdout="ok") for c in tmsh.FULL]
            logs = [dict(command=c, stdout=kw["host"] + "\n") for c in tmsh.log_commands(kw["f5_log_range"])]
            logs[0]["stdout"] = ("ltm 12-15 09:00:00 warning " + logs[0]["stdout"]
                                 + "ltm 12-15 09:00:01 err passphrase private-value\n"
                                 + "ltm 12-15 09:00:02 notice filtered-event\n")
            logs[1].update(truncated=True)
            logs[2].update(stdout="")
            logs[3].update(failed=True, message="command timeout")
            return RawCollectorResult(platform=tmsh.PLATFORM, collector="f5_raw", status="ok",
                                      data={"commands": records + logs})
        self.backend.execute.side_effect = collect
        run = self.launch("tenants/9/runs")
        self.assertEqual(run["status"], "PARTIAL")
        self.assertEqual(len({c.kwargs["f5_log_range"] for c in self.backend.execute.call_args_list}), 1)
        root = Path(run["report_path"]).parent / "logs"
        self.assertEqual(len(json.loads((root / "manifest.json").read_text())["devices"]), 2)
        artifact = run["raw_reports"][0]["artifact"]
        url = f"/api/prophylaxis/runs/{run['run_id']}/reports/{artifact}"
        json_data = self.client.get(url + "/download", headers=self.headers).json()
        summary = self.client.get(url, headers=self.headers).json()
        self.assertEqual(summary["commands_failed"], 4)
        for device, exported in zip(devices, json_data["devices"], strict=True):
            ident = device["id"]
            self.assertEqual(exported["collection_stats"], {"status": "partial", "successful": 48, "failed": 2})
            member = f"{url}/devices/{ident}"
            logs = member + "/logs/"
            self.assertEqual(self.client.get(logs + "logs.zip").status_code, 401)
            metadata = self.client.get(member, headers=self.headers).json()["weekly_logs"]
            self.assertEqual(metadata["device_id"], ident)
            self.assertNotIn("private-value", str(exported))
            self.assertNotIn("filtered-event", str(exported))
            archive = self.client.get(logs + "logs.zip", headers=self.headers)
            self.assertEqual(archive.status_code, 200)
            with ZipFile(io.BytesIO(archive.content)) as bundle:
                manifest = self.client.get(logs + "manifest.json", headers=self.headers).json()
                self.assertEqual(manifest, json.loads(bundle.read("manifest.json")))
                self.assertEqual(len(manifest["files"]), 7)
                for item, output in zip(manifest["files"], exported["collection_output"][-7:], strict=True):
                    self.assertEqual(item["status"], output["status"])
                    if not item["filename"]:
                        self.assertEqual(item["error"], "command_timeout")
                        continue
                    name = item["filename"]
                    data = self.client.get(logs + name, headers=self.headers).content
                    self.assertEqual(data, bundle.read(name))
                    self.assertEqual(data, output["raw_cli"].encode())
                    self.assertEqual(len(data), item["size_bytes"])
                    self.assertEqual((root / str(ident) / name).stat().st_mode & 0o777, 0o600)
                self.assertIn(f"192.0.2.{ident}\n".encode(), bundle.read("ltm.log"))
                self.assertEqual(bundle.read("kernel.log"), b"")
                self.assertTrue(manifest["files"][1]["truncated"])
                self.assertEqual(manifest["files"][1]["error"], "output_limit_exceeded")
        for path in (url + "/devices/12/logs/ltm.log", logs + "unknown.log",
                     logs.replace(artifact, "other.json") + "ltm.log"):
            self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
        target = root / "1" / "ltm.log"
        target.rename(target.with_suffix(".original"))
        target.symlink_to(root / "4" / "ltm.log")
        self.assertEqual(self.client.get(url + "/devices/1/logs/logs.zip", headers=self.headers).status_code, 404)
