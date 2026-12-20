"""Offline Nexus C93360YC-FX2 collection, including protected log artifacts."""
import json
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from atlas.prophylaxis.nxos_logs import log_command, nxos_commands
from atlas.prophylaxis.f5_logs import collection_window
from atlas.vpn import collector_app

from atlas.prophylaxis.cisco_raw import (
    CISCO_COMMAND_REGISTRY, NXOS_BASE, NXOS_LOG, cisco_raw_commands,
)
from atlas.prophylaxis.errors import AuthenticationFailedError, ConnectionFailedError, NxosResultStorageError
from atlas.prophylaxis.models import CheckId, CollectorId, RawCollectorResult
from atlas.prophylaxis.platforms import AnsiblePlatformRegistry
import test_ansible_backend as backend
import test_prophylaxis_tenants as fixtures

RANGE = "12/20/2026:17:00:00--12/13/2026:17:00:00"
WEEK = "show logging logfile start-time 2026 dec 13 17:00:00 end-time 2026 dec 20 17:00:00"
PLATFORM = "cisco-nxos"
COMMANDS = (
    "show version", "show inventory", "show module", "show environment", "show system resources",
    "show interface brief", "show interface counters errors", "show port-channel summary",
    "show vlan brief", "show spanning-tree", "show vpc", "show ip route", WEEK,
    "show ntp peer-status",
)
LOG = "  2026 Dec 15 14:01:02 switch %AUTH: permission denied (command timeout)\r\n"


def records():
    outputs = (
        "NXOS: version 10.4(5)", "Chassis C93360YC-FX2", "1 48 Ethernet", "Fan1 ok",
        "Load average: 0.1", "Eth1/1 up", "Eth1/1 0 0", "Po1(SU)", "1 default active",
        "VLAN0001", "vPC domain id: 1", "192.0.2.0/24", LOG, "192.0.2.1",
    )
    return [dict(command=c, stdout=v, started_at="2026-12-20T12:00:00Z",
                 finished_at="2026-12-20T12:00:00.850Z") for c, v in zip(COMMANDS, outputs, strict=True)]


class NxosTransportTests(unittest.TestCase):
    setUp = backend.AnsibleBackendTests.setUp
    tearDown = backend.AnsibleBackendTests.tearDown
    backend = backend.AnsibleBackendTests.backend

    def test_registration_and_pack(self):
        profile = AnsiblePlatformRegistry().resolve(PLATFORM)
        self.assertTrue(profile.supports_collector(CollectorId.CISCO_RAW))
        self.assertEqual((profile.transport, profile.ansible_network_os), ("ssh", "cisco.nxos.nxos"))
        self.assertEqual(cisco_raw_commands(PLATFORM, "identity"), COMMANDS[:2])
        self.assertEqual(nxos_commands(RANGE), COMMANDS)
        self.assertEqual((NXOS_BASE.name, NXOS_BASE.version), ("cisco-nxos-base", "1.0"))
        self.assertEqual(NXOS_BASE.timeout_policy, "ansible_command_timeout")
        self.assertTrue(NXOS_BASE.mandatory)
        for item in CISCO_COMMAND_REGISTRY.resolve(PLATFORM, "full_collection"):
            self.assertTrue(item.category and NXOS_BASE.commands[item.id])
            self.assertEqual(item.parser.engine, "none")

    def test_week_only(self):
        self.assertEqual(log_command(RANGE), WEEK)
        self.assertEqual(nxos_commands(""), COMMANDS[:-2] + COMMANDS[-1:])
        for value in ("", RANGE + "; reload", RANGE.replace("12/13", "12/14")):
            with self.assertRaises(ValueError):
                log_command(value)
        window = collection_window(Mock(), {"site": {"time_zone": "Europe/Bratislava"}},
                                   datetime.fromisoformat("2026-03-31T12:00:00+00:00"))
        self.assertEqual(log_command(window["range"]),
                         "show logging logfile start-time 2026 mar 24 13:00:00 end-time 2026 mar 31 14:00:00")
        request = collector_app.CollectorRequest(
            host="192.0.2.1", port=22, platform=PLATFORM, transport="ssh", credentials={},
            collector_id="cisco_raw", check_id="full_collection", raw_mode="full_collection", nxos_log_range=RANGE)
        with patch.object(collector_app.backend, "execute") as execute:
            collector_app.collect(request)
            self.assertEqual(execute.call_args.kwargs["nxos_log_range"], RANGE)

    def execute(self, data):
        capture = backend.CapturingRunner(dict(schema_version=1, collector="cisco_raw",
                                               platform=PLATFORM, status="ok", data={}))
        def runner(**kw):
            extra = kw["extravars"]
            self.assertEqual(extra["atlas_cisco_raw_commands"], list(COMMANDS))
            self.assertTrue(extra["atlas_nxos_base"])
            host = kw["inventory"]["all"]["hosts"]["atlas_target"]
            self.assertEqual(host["ansible_connection"], "ansible.netcommon.network_cli")
            self.assertTrue(host["ansible_host_key_checking"])
            self.assertEqual(host["ansible_command_timeout"], 20)
            self.assertNotIn("fixture-password", repr((extra, host)))
            path = Path(extra["atlas_raw_result_path"])
            self.addCleanup(lambda: self.assertFalse(path.parent.exists()))
            path.write_text(json.dumps({"commands": data}))
            path.chmod(0o600)
            return capture(**kw)

        return self.backend(runner).execute(
            host="192.0.2.1", port=22, profile=AnsiblePlatformRegistry().resolve(PLATFORM),
            collector_id=CollectorId.CISCO_RAW, check_id=CheckId.FULL_COLLECTION,
            credentials={"username": "fixture-user", "password": "fixture-password"},
            raw_mode="full_collection", nxos_log_range=RANGE,
        )

    def test_runner_and_cleanup(self):
        self.assertEqual(self.execute(records()).data["commands"], records())
        tasks = backend.yaml.safe_load((backend.ROOT / "automation/playbooks/run_check.yml").read_text())
        self.assertEqual(tasks[0]["post_tasks"][-1]["ansible.builtin.meta"], "reset_connection")

    def test_local_copy_failure_is_not_switch_unreachable(self):
        tasks = backend.yaml.safe_load(
            (backend.ROOT / "automation/roles/atlas_check/tasks/raw/cisco.yml").read_text())
        copy = next(task for task in tasks if "ansible.builtin.copy" in task)
        self.assertEqual(copy["delegate_to"], "localhost")
        self.assertIn("ANSIBLE_LOCAL_TEMP", copy["vars"]["ansible_remote_tmp"])
        self.assertTrue(copy["no_log"])

        def unreachable(**kw):
            kw["event_handler"]({
                "event": "runner_on_unreachable",
                "event_data": {"task": "atlas_check : " + copy["name"], "res": {"censored": True}},
            })
            return backend.SimpleNamespace(status="failed", rc=4)

        with patch.object(backend, "CapturingRunner", return_value=unreachable):
            with self.assertRaises(NxosResultStorageError):
                self.execute(records())

    def test_failed_connection(self):
        for message, error in (("authentication failed", AuthenticationFailedError),
                               ("connection refused", ConnectionFailedError)):
            with self.assertRaises(error):
                self.execute([dict(command=c, message=message, failed=True) for c in COMMANDS])


class NxosReports(unittest.TestCase):
    setUp = fixtures.TenantRunTests.setUp
    launch = fixtures.TenantRunTests.launch

    def collect(self, data, status, zone="Europe/Bratislava"):
        device = fixtures.device(1, 9)
        device["platform"]["slug"] = PLATFORM
        device["site"] = {"name": "DC", "time_zone": zone}
        device["device_type"] = {"manufacturer": {"slug": "cisco", "name": "Cisco"}, "model": "C93360YC-FX2"}
        device["custom_fields"]["profylaxia_checks"] = ["full_collection"]
        self.netbox.get_prophylaxis_devices.return_value = [device]
        self.bao.get_device_credentials.return_value = {"username": "fixture-user", "password": "fixture-password"}
        self.backend.execute.return_value = RawCollectorResult(
            platform=PLATFORM, collector="cisco_raw", status="ok", data={"commands": data})
        window = collection_window(Mock(), device, datetime.fromisoformat("2026-12-20T16:00:00+00:00"))
        with patch("atlas.prophylaxis.runs.collection_window", return_value=window), \
                patch("atlas.prophylaxis.runs.parse_command_output", side_effect=AssertionError):
            run = self.launch("tenants/9/runs")
        self.assertEqual(run["status"], status)
        self.bao.get_device_credentials.assert_called_once_with("cisco", "lab-1", authentication="ssh",
                                                              purpose="prophylaxis")
        artifact = run["raw_reports"][0]["artifact"]
        url = f"/api/prophylaxis/runs/{run['run_id']}/reports/{artifact}"
        response = self.client.get(url + "/download", headers=self.headers)
        self.assertIn("application/json", response.headers["content-type"])
        self.assertTrue(artifact.endswith(".json"))
        payload = response.json()
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(set(payload), {"schema_version", "run_id", "collected_at", "tenant", "site", "devices"})
        result, = payload["devices"]
        self.assertEqual(set(result), {"hostname", "ip_address", "device_type", "vendor", "model",
                                       "platform", "driver", "collection_stats", "collection_output"})
        self.assertEqual(result["driver"], "nxos")
        expected = COMMANDS if zone else COMMANDS[:-2] + (NXOS_LOG, COMMANDS[-1])
        self.assertEqual(tuple(i["command"] for i in result["collection_output"]), expected)
        self.assertEqual(self.backend.execute.call_args.kwargs.get("nxos_log_range"), window.get("range"))
        self.assertNotIn("fixture-password", response.text)
        self.assertNotIn("fixture-user", response.text)
        member = url + "/devices/1"
        summary = self.client.get(member, headers=self.headers).json()
        self.assertFalse(summary["identity"])
        self.assertEqual(summary["weekly_logs"]["collection_window"]["lookback_hours"], 168)
        self.assertTrue(all(i["parser_status"] == "not_requested" for i in summary["outputs"]))
        logs = member + "/logs/"
        root = Path(run["report_path"]).parent / "logs"
        manifest = self.client.get(logs + "manifest.json", headers=self.headers).json()
        self.assertEqual(manifest, json.loads((root / "manifest.json").read_text())["devices"][0])
        self.assertEqual(manifest["collection_window"]["device_timezone"], zone)
        log, = manifest["files"]
        item = result["collection_output"][-2]
        self.assertEqual(log["command"], expected[-2])
        self.assertEqual(log["coverage"], "unverified")
        self.assertEqual(log["truncated"], item["truncated"])
        self.assertEqual(log["status"], item["status"])
        self.assertEqual(self.client.get(logs + "logging.log").status_code, 401)
        if item["raw_cli"] is not None:
            path = root / "1/logging.log"
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_bytes(), item["raw_cli"].encode())
            self.assertEqual(self.client.get(logs + "logging.log", headers=self.headers).content, path.read_bytes())
        else:
            self.assertIsNone(log["filename"])
        return result

    def test_collector_connection_failure_is_identifiable(self):
        self.backend.execute.side_effect = ConnectionFailedError()
        result = self.collect([], "FAILED")
        self.assertEqual(result["collection_output"][0]["error"], "nxos_collector_connection_failed")

    def test_all_commands(self):
        data = records()
        result = self.collect(data, "COMPLETED")
        self.assertEqual(result["collection_stats"], dict(status="completed", successful=14, failed=0))
        for record, item in zip(data, result["collection_output"], strict=True):
            self.assertEqual(set(item), {"command", "status", "duration_ms", "timestamp_start",
                                         "timestamp_end", "truncated", "raw_cli", "error"})
            self.assertEqual(item["duration_ms"], 850)
            self.assertEqual(item["raw_cli"], record["stdout"])

    def test_partial_and_log_limit(self):
        data = records()
        data[0].update(message="command timeout")
        data[1].update(stdout="% Invalid input detected at '^' marker.")
        data[2].update(stdout="% Permission denied")
        data[3].update(stdout="\n--More--")
        data[4].update(stdout="")
        data[5].update(stdout="Output truncated")
        data[6].update(stdout="fixture-password fixture-user")
        data[-2].update(stdout=LOG * 20000)
        result = self.collect(data, "PARTIAL")
        output = result["collection_output"]
        self.assertEqual([x["status"] for x in output[:5]],
                         ["timeout", "unsupported", "permission_denied", "error", "empty"])
        self.assertEqual(output[3]["error"], "interactive_pagination")
        self.assertTrue(output[5]["truncated"])
        self.assertEqual(output[-2]["error"], "output_limit_exceeded")
        self.assertTrue(output[-2]["truncated"])
        self.assertEqual(output[-1]["status"], "success")

    def test_no_fallback(self):
        data = records()
        del data[-2]
        item = self.collect(data, "PARTIAL", zone=None)["collection_output"][-2]
        self.assertEqual(item["error"], "missing_device_timezone")
        self.assertIsNone(item["timestamp_start"])

    def test_unsupported_filter(self):
        data = records()
        data[-2].update(stdout="% Invalid input detected at '^' marker.")
        item = self.collect(data, "PARTIAL")["collection_output"][-2]
        self.assertEqual(item["status"], "unsupported")

    def test_missing_log(self):
        data = records()
        del data[-2]
        item = self.collect(data, "PARTIAL")["collection_output"][-2]
        self.assertEqual(item["error"], "not_executed")
        self.assertIsNone(item["timestamp_start"])
