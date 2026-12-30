"""Identity projection over existing, unmodified report artifacts."""
from copy import deepcopy
from unittest import TestCase

from atlas.api.routes.prophylaxis import _report_summary
from atlas.prophylaxis.overview import overview
from atlas.prophylaxis.raw_export import export_device
import test_prophylaxis_tenants as fixtures


def result(text="", **kwargs):
    return {"status": "success", "stdout": text, "parsing_status": "skipped", **kwargs}


def report(platform, **outputs):
    return {"device": {"platform": platform, "hostname": "netbox", "management_ip": "192.0.2.1"},
            "outputs": outputs, "ignored_commands": [], "mode": "identity", "connection": {},
            "collection": {"status": "completed", "total_commands": len(outputs)}}


class OverviewTests(TestCase):
    def test_tmos_only_main_package_and_chassis(self):
        stored = report("f5-big-ip-tmos", **{
            "show sys version": result("Main Package\n  Version 17.5.1.11\n  Build 0.0.12\nHotfix\n  Build 23"),
            "show sys hardware": result("Host software version  F5OS-A\nChassis Serial  ABC-123\nHost Board Serial 0"),
            "list sys global-settings hostname": result("sys global-settings {\n hostname big.example.org\n}"),
            "show sys clock": result("Sys::Clock\nMon Dec 21 01:15:00 CET 2026"),
            "show sys log ltm range example": result("Uptime: 13 days\nBuild 5"),
        })
        for item, name in zip(stored["outputs"].values(), stored["outputs"]):
            item["command"] = name
        original = deepcopy(stored)
        exported = export_device(stored)
        facts, commands = overview(stored)
        self.assertEqual(facts, {"os_version": "17.5.1.11", "os_build": "0.0.12",
                                 "serial_number": "ABC-123", "hostname": "big.example.org"})
        self.assertEqual(commands["show sys hardware"]["category"], "hardware_inventory")
        self.assertEqual(commands["show sys version"]["category"], "device_identity")
        self.assertEqual(stored, original)
        self.assertEqual(export_device(stored), exported)

    def test_nexus_os_and_chassis_over_module(self):
        stored = report("cisco-nxos", **{
            "show version": result(structured_data=[{"os": "10.4(5)", "bios": "05.53", "uptime": "404 days"}]),
            "show inventory": result(normalized_data={"items": [
                {"name": "fan 1", "serial_number": "FAN"}, {"name": "Chassis", "serial_number": "NX1"}]}),
        })
        facts, _ = overview(stored)
        self.assertEqual(facts, {"os_version": "10.4(5)", "uptime": "404 days", "serial_number": "NX1"})
        stored["outputs"]["show version"] = result("  BIOS: version 05.53\n  NXOS: version 10.4(5) [Maintenance Release]")
        self.assertEqual(overview(stored)[0]["os_version"], "10.4(5)")

    def test_cisco_templates_and_smb_inventory(self):
        for platform in ("cisco-ios", "cisco-ios-xe", "cisco-asa"):
            stored = report(platform, **{"show version": result(structured_data=[
                {"version": "15.1", "serial": ["SN01"], "uptime": "3 weeks"}])})
            self.assertEqual(overview(stored)[0], {"os_version": "15.1", "serial_number": "SN01", "uptime": "3 weeks"})
        for platform in ("cisco-cbs", "cisco-cbs250-350", "cisco-catalyst-1200", "cisco-catalyst-1300"):
            stored = report(platform, **{
                "show version": result("Active-image: sample\n  Version: 3.6.0.3\nInactive-image: test\n  Version: 2.0"),
                "show inventory": result('NAME: "1" DESCR: "CBS"\nPID: CBS VID: V05 SN: ABC01'),
                "show system": result("System Up Time (days,hour:min:sec): 12,03:04:05"),
            })
            self.assertEqual(overview(stored)[0], {"os_version": "3.6.0.3", "serial_number": "ABC01",
                                                  "uptime": "12,03:04:05"})

    def test_fortios(self):
        stored = report("fortios", **{
            "get system status": result("Version: FortiGate-VM64-KVM v8.0.2,build0251,260928 (GA.F)\n"
                                        "Serial-Number: LAB01\nHostname: fgt-1"),
            "get system performance status": result("Uptime: 8 days, 1 hours, 3 minutes"),
        })
        self.assertEqual(overview(stored)[0], {"os_version": "8.0.2", "os_build": "0251",
                                               "hostname": "fgt-1", "serial_number": "LAB01",
                                               "uptime": "8 days, 1 hours, 3 minutes"})

    def test_gaia_and_zero_uptime(self):
        stored = report("checkpoint-gaia", **{
            "show version all": result("Product version Check Point Gaia R81.20\nOS build 634"),
            "show uptime": result(normalized_data={"uptime_seconds": 0}),
            "show asset all": result(normalized_data={"serial_number": "CP123", "model": "Smart-1 600-M"}),
        })
        self.assertEqual(overview(stored)[0], {"os_version": "R81.20", "os_build": "634",
                                               "model": "Smart-1 600-M", "serial_number": "CP123", "uptime_seconds": 0})

    def test_incomplete_or_unrelated_output_is_ignored(self):
        stored = report("f5-big-ip-tmos", **{
            "show sys version": result("Version 17", truncated=True),
            "show sys hardware": result("Host Board Serial 4\nChassis Serial 0"),
            "show cm device": result("hostname peer\nBuild 10"),
            "show sys log audit": result("Version 14.0.0\nChassis Serial XXX"),
        })
        self.assertEqual(overview(stored)[0], {})

    def test_missing_timezone_skipped_not_attempted(self):
        stored = report("f5-big-ip-tmos")
        stored["f5_window"] = {"error": "missing_device_timezone"}
        stored["collection"].update(attempted=43, successful=41, error=9)
        stored["ignored_commands"] = [{"command": "show sys log ltm", "reason_code": "missing_device_timezone"}] * 7
        summary = _report_summary({"run_id": "test", "devices": [stored]})
        self.assertEqual((summary["commands_attempted"], summary["commands_failed"], summary["commands_skipped"]),
                         (43, 2, 7))


class ExplorerApiTests(TestCase):
    setUp = fixtures.TenantRunTests.setUp
    launch = fixtures.TenantRunTests.launch

    def test_protected_read_only_derived_identity_and_bounded_raw(self):
        self.backend.execute.return_value.data["commands"][0]["stdout"] = "Version 17.5.1.11\nBuild 0.0.12\nother-private-data"
        run = self.launch("tenants/9/runs")
        artifact = run["raw_reports"][0]["artifact"]
        url = f"/api/prophylaxis/runs/{run['run_id']}/reports/{artifact}"
        before = self.client.get(url + "/download", headers=self.headers).content
        member = url + "/devices/1"
        self.assertEqual(self.client.get(member).status_code, 401)
        body = self.client.get(member, headers=self.headers).json()
        self.assertEqual(body["identity"]["os_version"], "17.5.1.11")
        self.assertNotIn("other-private-data", str(body))
        cmd = member + "/commands/show_sys_version?limit=7"
        self.assertEqual(self.client.get(cmd).status_code, 401)
        self.assertEqual(self.client.get(cmd, headers=self.headers).json()["raw_output"], "Version")
        self.assertEqual(before, self.client.get(url + "/download", headers=self.headers).content)
