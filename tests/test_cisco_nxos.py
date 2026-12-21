"""Offline Nexus C93360YC-FX2 collection, including protected log artifacts."""
import json
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from atlas.integrations.cisco_support import (
    CiscoEoxResult, CiscoSoftwareSuggestion, CiscoSupportAPIError, CiscoSupportClient,
)
from atlas.integrations.cisco_support.client import NXOS_GUIDE
from atlas.prophylaxis.nxos_logs import log_command, nxos_commands, nxos_manifest
from atlas.prophylaxis.raw_export import export_device
from atlas.vpn.prophylaxis_client import extended_collection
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
OLD_WEEK = "show logging logfile start-time 2026 dec 13 17:00:00 end-time 2026 dec 20 17:00:00"
PIPE = ' | include ".*-[0-4]-"'
WEEK = OLD_WEEK + PIPE
PLATFORM = "cisco-nxos"
EXTRA = {
    "show clock": "12:00:00 CET Sun Dec 20 2026",
    "show hostname": "switch01",
    "show interface": "Ethernet1/1 is up",
    "show interface description": "Eth1/1 uplink",
    "show interface status": "Eth1/1 connected",
    "show interface transceiver details": "Ethernet1/1 transceiver is present",
    "show ip interface brief": "Eth1/1 192.0.2.1 up",
    "show ip arp": "192.0.2.2 0000.5e00.5301",
    "show mac address-table": "10 0000.5e00.5301 Eth1/1",
    "show cdp neighbors detail": "Device ID switch02",
    "show lldp neighbors detail": "System Name switch02",
    "show processes cpu history": "CPU history",
    "show processes memory": "PID 100 memory 100",
    "show license summary": "License summary",
    "show license all": "License status",
    "show license usage": "Feature enabled",
    "show crypto ca certificates": "Certificate status Available",
    "show cores": "Module Process",
    "dir bootflash:": "123 bytes free",
    "show diagnostic result module all": "Module 1 Pass",
    "show ntp status": "Clock is synchronized",
    "show ntp peers": "192.0.2.1",
}
COMMANDS = (
    "show version", "show inventory", "show module", "show environment", "show system resources",
    "show interface brief", "show interface counters errors", "show port-channel summary",
    "show vlan brief", "show spanning-tree", "show vpc", "show ip route", *EXTRA, WEEK,
    "show ntp peer-status",
)
LOG = "  2026 Dec 15 14:01:02 switch %AUTH-3-DENIED: permission denied (command timeout)\r\n"


def records():
    outputs = (
        "  BIOS: version 05.53\n  NXOS: version 10.4(5) [Maintenance Release]\n"
        "  NXOS image file is: bootflash:///nxos64-cs.10.4.5.M.bin\n"
        "  Processor Board ID BOARD01\nKernel uptime is 405 day(s), 1 hour(s), 59 minute(s), 36 second(s)\n"
        "  Reason: Reload",
        'NAME: "Chassis", DESCR: "Nexus"\nPID: C93360YC-FX2 , VID: V01 , SN: CHASSIS01',
        "1 48 Ethernet", "Fan1 ok",
        "Load average: 0.1", "Eth1/1 up", "Eth1/1 0 0", "Po1(SU)", "1 default active",
        "VLAN0001", "vPC domain id: 1", "192.0.2.0/24", *EXTRA.values(), LOG, "192.0.2.1",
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
        self.assertEqual((NXOS_BASE.name, NXOS_BASE.version), ("cisco-nxos-base", "1.1"))
        self.assertEqual(NXOS_BASE.timeout_policy, "ansible_command_timeout")
        self.assertTrue(NXOS_BASE.mandatory)
        for item in CISCO_COMMAND_REGISTRY.resolve(PLATFORM, "full_collection"):
            self.assertTrue(item.category and NXOS_BASE.commands[item.id])
            self.assertEqual(item.parser.engine, "none")

    def test_pack_is_read_only_and_has_one_bounded_log(self):
        self.assertEqual(len(COMMANDS), len(set(COMMANDS)))
        self.assertTrue(all(c.startswith("show ") or c == "dir bootflash:" for c in COMMANDS))
        self.assertFalse(any("running-config" in c or ";" in c for c in COMMANDS))
        self.assertEqual([c for c in COMMANDS if "|" in c], [OLD_WEEK + PIPE])
        self.assertEqual([c for c in COMMANDS if c.startswith("show logging")], [WEEK])
        self.assertNotIn("show asp drop", COMMANDS)
        self.assertNotIn("show interface transceiver details", cisco_raw_commands("cisco-ios", "full_collection"))

    def test_vpn_timeout_scope(self):
        body = dict(collector_id=CollectorId.CISCO_RAW, platform=PLATFORM, raw_mode="full_collection")
        self.assertTrue(extended_collection(body))
        self.assertFalse(extended_collection(dict(body, raw_mode="identity")))
        self.assertFalse(extended_collection(dict(body, platform="cisco-ios-xe")))
        self.assertTrue(extended_collection(dict(body, collector_id="f5_raw", platform="f5-big-ip-tmos")))

    def test_historical_failed_run_keeps_its_original_plan(self):
        report = {"run_id": "old", "nxos_window": {"range": RANGE}, "outputs": {},
                  "device": {"hostname": "unit", "netbox_id": 1, "management_ip": "192.0.2.1",
                             "platform": PLATFORM},
                  "ignored_commands": [], "connection": {"reason_code": "connection_failed"}}
        exported = export_device(report)
        self.assertEqual(exported["collection_stats"]["failed"], 14)
        self.assertEqual([i["command"] for i in exported["collection_output"]],
                         [c.removesuffix(PIPE) for c in COMMANDS if c not in EXTRA])
        self.assertEqual(nxos_manifest(report, exported)["command_pack_version"], "1.0")

    def test_session_paging_control_is_nxos_only(self):
        tasks = backend.yaml.safe_load(
            (backend.ROOT / "automation/roles/atlas_check/tasks/raw/cisco.yml").read_text())
        setup = next(t for t in tasks if "ansible.netcommon.cli_command" in t)
        self.assertEqual(setup["when"], "atlas_nxos_base | default(false)")
        self.assertEqual(setup["ansible.netcommon.cli_command"]["command"], "terminal length 0")
        self.assertLess(tasks.index(setup), next(i for i, t in enumerate(tasks) if "loop" in t))
        self.assertEqual(len(NXOS_BASE.paged_commands), 10)
        self.assertNotIn("show radius-server statistics", COMMANDS)

    def test_week_only(self):
        self.assertEqual(log_command(RANGE), WEEK)
        self.assertEqual(nxos_commands(""), COMMANDS[:-2] + COMMANDS[-1:])
        for value in ("", RANGE + "; reload", RANGE.replace("12/13", "12/14")):
            with self.assertRaises(ValueError):
                log_command(value)
        window = collection_window(Mock(), {"site": {"time_zone": "Europe/Bratislava"}},
                                   datetime.fromisoformat("2026-03-31T12:00:00+00:00"))
        self.assertEqual(log_command(window["range"]),
                         "show logging logfile start-time 2026 mar 24 13:00:00 end-time 2026 mar 31 14:00:00" + PIPE)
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
        self.member = member
        if result["collection_stats"]["status"] == "completed":
            facts = summary["identity"]
            self.assertEqual(facts["os_version"], "10.4(5)")
            self.assertEqual(facts["serial_number"], "CHASSIS01")
            self.assertTrue(facts["uptime"].startswith("405 day"))
            self.assertEqual(facts["boot_image"], "nxos64-cs.10.4.5.M.bin")
            self.assertNotIn("os_build", facts)
            self.assertEqual([i["parser_engine"] for i in summary["outputs"][:2]], ["ntc_textfsm"] * 2)
            self.assertEqual(self.client.get(url + "/download", headers=self.headers).json(), payload)
        self.assertEqual(summary["weekly_logs"]["collection_window"]["lookback_hours"], 168)
        self.assertTrue(all(i["parser_status"] == "not_requested" for i in summary["outputs"]
                            if i["command"] not in COMMANDS[:2]))
        logs = member + "/logs/"
        root = Path(run["report_path"]).parent / "logs"
        manifest = self.client.get(logs + "manifest.json", headers=self.headers).json()
        self.assertEqual(manifest, json.loads((root / "manifest.json").read_text())["devices"][0])
        self.assertEqual(manifest["collection_window"]["device_timezone"], zone)
        self.assertEqual(manifest["command_pack_version"], "1.1")
        self.assertNotIn("pack_version", manifest["collection_window"])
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

    def test_identity_lifecycle_with_netbox_display_name(self):
        support = self.service.cisco_support = Mock()
        support.hardware_eox_by_pid.return_value = CiscoSupportClient._eox_result([{
            "EOXRecord": [{"EOLProductID": "N3K-C31128PQ-10GE", "ProductBulletinNumber": "EOL13779",
                           "EndOfSaleDate": {"value": "2022-02-25"},
                           "LastDateOfSupport": {"value": "2027-02-28"}}],
        }])
        support.software_eox.return_value = CiscoEoxResult(())
        support.software_suggestions.return_value = ()
        device = fixtures.device(1, 9)
        device["platform"]["slug"] = PLATFORM
        device["device_type"] = {"manufacturer": {"slug": "cisco"}, "model": "Nexus 31128PQ-10GE"}
        device["serial"] = "CHASSIS01"
        self.netbox.get_prophylaxis_devices.return_value = [device]
        self.bao.get_device_credentials.return_value = {"username": "unit", "password": "test"}
        data = records()[:2]
        data[1]["stdout"] = data[1]["stdout"].replace("C93360YC-FX2", "N3K-C31128PQ-10GE")
        self.backend.execute.return_value = RawCollectorResult(
            platform=PLATFORM, collector="cisco_raw", status="ok", data={"commands": data})
        run = self.launch("tenants/9/runs")
        self.assertEqual(run["status"], "COMPLETED")
        txt = self.client.get(f"/api/prophylaxis/runs/{run['run_id']}/report.txt", headers=self.headers)
        for value in ("2022-02-25", "2027-02-28", "EOL13779"):
            self.assertIn(value, txt.text)
        support.hardware_eox_by_pid.assert_called_once_with("N3K-C31128PQ-10GE")
        support.software_eox.assert_called_once_with("10.4(5)", "NX-OS")

    def test_cisco_lifecycle_browse_and_text(self):
        support = self.service.cisco_support = Mock()
        data = records()
        pid = "N9K-C93360YC-FX2"
        data[1]["stdout"] = data[1]["stdout"].replace("C93360YC-FX2", pid)
        support.hardware_eox_by_pid.return_value = CiscoEoxResult((), "SSA_ERR_026")
        support.software_eox.return_value = CiscoSupportClient._eox_result([{
            "EOXRecord": [{"EOXError": {"ErrorID": "SSA_ERR_022", "ErrorDataValue": NXOS_GUIDE}}],
        }])
        support.software_suggestions.return_value = tuple(
            CiscoSoftwareSuggestion(pid, "NX-OS", release, release, None, None, suggested)
            for release, suggested in (("10.5(6)", True), ("10.6(4)", True), ("10.7(1)", False))
        )
        self.collect(data, "COMPLETED")
        summary = self.client.get(self.member, headers=self.headers).json()["cisco_support"]
        txt = self.client.get(self.member.split("/reports/")[0] + "/report.txt", headers=self.headers)
        self.assertEqual(txt.status_code, 200)
        for text in (txt.text, json.dumps(summary)):
            for expected in (pid, "SSA_ERR_026", NXOS_GUIDE, "10.5(6)", "10.6(4)"):
                self.assertIn(expected, text)
            self.assertNotIn("10.7(1)", text)
        support.hardware_eox_by_pid.assert_called_once_with(pid)
        support.hardware_eox.assert_not_called()
        support.software_eox.assert_called_once_with("10.4(5)", "NX-OS")
        support.software_suggestions.assert_called_once_with(pid, "10.4(5)")

    def test_cisco_failure_does_not_fail_collection(self):
        support = self.service.cisco_support = Mock()
        support.hardware_eox_by_pid.side_effect = CiscoSupportAPIError("connection_failed")
        support.software_eox.return_value = CiscoEoxResult(())
        support.software_suggestions.return_value = ()
        self.collect(records(), "COMPLETED")
        summary = self.client.get(self.member, headers=self.headers).json()["cisco_support"]
        self.assertIn("cisco_connection_failed", summary["hardware_eox"])
        self.assertIn("No EoX record", summary["software_eox"])
        self.assertIn("cisco_pid_not_covered", summary["software_suggestion"])

    def test_wrong_chassis_skips_support(self):
        support = self.service.cisco_support = Mock()
        data = records()
        data[1]["stdout"] = data[1]["stdout"].replace("C93360YC-FX2", "N9K-C9999")
        self.collect(data, "COMPLETED")
        self.assertFalse(support.mock_calls)
        summary = self.client.get(self.member, headers=self.headers).json()["cisco_support"]
        self.assertIn("Skipped", summary["status"])

    def test_all_commands(self):
        data = records()
        result = self.collect(data, "COMPLETED")
        self.assertEqual(result["collection_stats"], dict(status="completed", successful=len(COMMANDS), failed=0))
        for record, item in zip(data, result["collection_output"], strict=True):
            self.assertEqual(set(item), {"command", "status", "duration_ms", "timestamp_start",
                                         "timestamp_end", "truncated", "raw_cli", "error"})
            self.assertEqual(item["duration_ms"], 850)
            self.assertEqual(item["raw_cli"], record["stdout"])

    def test_weekly_severity_before_report_size_limit(self):
        data = records()
        data[-2]["stdout"] = LOG.replace("-3-", "-5-") * 20000 + LOG
        result = self.collect(data, "COMPLETED")
        self.assertEqual(result["collection_output"][-2]["raw_cli"], LOG)
        manifest = self.client.get(self.member + "/logs/manifest.json", headers=self.headers).json()
        counts = manifest["files"][0]["severity_counts"]
        self.assertEqual((counts["3"], counts["5"]), (1, 20000))
        txt = self.client.get(self.member.split("/reports/")[0] + "/report.txt", headers=self.headers)
        self.assertIn("syslog_error", txt.text)

    def test_no_weekly_events_at_requested_levels(self):
        data = records()
        data[-2]["stdout"] = LOG.replace("-3-", "-6-")
        result = self.collect(data, "COMPLETED")
        self.assertEqual(result["collection_output"][-2]["raw_cli"], "")
        manifest = self.client.get(self.member + "/logs/manifest.json", headers=self.headers).json()
        self.assertEqual(manifest["files"][0]["query_result"], "filtered_out")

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

    def test_full_output_reaches_json_and_browse(self):
        data = records()
        specs = CISCO_COMMAND_REGISTRY.resolve(PLATFORM, "full_collection")
        for spec, row in zip(specs, data, strict=True):
            if spec.id in NXOS_BASE.paged_commands:
                count = 65000 if spec.command == "show interface" else 4000
                row["stdout"] = "Ethernet1/1 is up\n" * count + "FINAL-LINE"
        result = self.collect(data, "COMPLETED")
        for spec, row, exported in zip(specs, data, result["collection_output"], strict=True):
            if spec.id not in NXOS_BASE.paged_commands:
                continue
            self.assertEqual(exported["raw_cli"], row["stdout"])
            url = f"{self.member}/commands/{spec.id}"
            self.assertEqual(self.client.get(url + "?full=true").status_code, 401)
            preview = self.client.get(url + "?limit=65536", headers=self.headers).json()
            self.assertTrue(preview["raw_response_truncated"])
            full = self.client.get(url + "?full=true", headers=self.headers).json()
            self.assertFalse(full["raw_response_truncated"])
            self.assertEqual(full["raw_output"], row["stdout"])

    def test_pager_left_in_output_is_an_error(self):
        data = records()
        i = COMMANDS.index("show interface")
        data[i].update(stdout="Ethernet1/1 is up\n\x1b[7m--More--\x1b[0m")
        result = self.collect(data, "PARTIAL")
        self.assertEqual(result["collection_output"][i]["error"], "interactive_pagination")

    def test_partial_extension_continues_to_weekly_logs(self):
        data = records()
        idx = COMMANDS.index("show interface description")
        data[idx].update(stdout="% Invalid input detected at '^' marker.")
        result = self.collect(data, "PARTIAL")
        self.assertEqual(result["collection_stats"]["failed"], 1)
        self.assertEqual(result["collection_output"][idx]["status"], "unsupported")
        self.assertEqual(result["collection_output"][-2]["raw_cli"], LOG)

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

    def test_device_filter_empty_is_success(self):
        data = records()
        data[-2].update(stdout="")
        item = self.collect(data, "COMPLETED")["collection_output"][-2]
        self.assertEqual(item["raw_cli"], "")
        manifest = self.client.get(self.member + "/logs/manifest.json", headers=self.headers).json()
        self.assertEqual(manifest["files"][0]["query_result"], "no_matches")

    def test_grep_error_is_not_an_empty_success(self):
        data = records()
        data[-2].update(stdout="grep: invalid option -- '['\nUsage: grep [OPTION]...")
        item = self.collect(data, "PARTIAL")["collection_output"][-2]
        self.assertEqual(item["error"], "severity_filter_rejected")
        self.assertIsNone(item["raw_cli"])

    def test_missing_log(self):
        data = records()
        del data[-2]
        item = self.collect(data, "PARTIAL")["collection_output"][-2]
        self.assertEqual(item["error"], "not_executed")
        self.assertIsNone(item["timestamp_start"])
