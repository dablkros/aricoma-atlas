"""Offline collection and NetBox write boundaries."""
import unittest

from atlas.prophylaxis.inventory import (
    InventoryIdentity, cisco_chassis, hostname_matches, raw_identity, valid_serial,
)
from atlas.services.errors import DependencyError
import test_prophylaxis_tenants as fixtures
import test_cisco_nxos as nxos


class InventoryEvidenceTests(unittest.TestCase):
    def test_only_chassis(self):
        fan = 'NAME: "Fan 1"\nPID: FAN, VID: V02, SN: FAN01\n'
        first = 'NAME: "Switch 1"\nPID: SWITCH, VID: V02, SN: HW01\n'
        second = first.replace("1", "2")
        self.assertEqual(cisco_chassis(fan + first), ("SWITCH", "HW01"))
        self.assertEqual(cisco_chassis(first + second), (None, None))
        self.assertEqual(cisco_chassis(fan), (None, None))
        self.assertEqual(cisco_chassis('NAME: "1" DESCR: "CBS"\nPID: CBS VID: V05 SN: ABC01'),
                         ("CBS", "ABC01"))

    def test_unreliable_serial_and_hostnames(self):
        for bad in (None, "", "0", "0000", "N/A", "unknown", "<redacted>", "X" * 7, "abc\ndef"):
            self.assertIsNone(valid_serial(bad))
        self.assertTrue(hostname_matches("switch", "SWITCH.example.org."))
        self.assertFalse(hostname_matches("switch.one", "switch.two"))

    def test_vendor_specific_sources(self):
        for platform, command, text, model in (
            ("fortios", "get system status", "Version: FortiGate-60F v7.4.0\nSerial-Number: LAB01", "FortiGate-60F"),
            ("checkpoint-gaia", "show asset all", "Model: SG1000\nSerial Number: LAB01", "SG1000"),
            ("f5-big-ip-tmos", "show sys hardware", "Host Board Serial XYZ\nChassis Serial LAB01", None),
            ("cisco-nxos", "show inventory", 'NAME: "Chassis"\nPID: NX, VID: V01, SN: LAB01', "NX"),
        ):
            item = {"stdout": text, "status": "success"}
            report = {"device": {"platform": platform}, "outputs": {command: item}}
            self.assertEqual(raw_identity(report), InventoryIdentity(None, model, "LAB01"))
            item["truncated"] = True
            self.assertIsNone(raw_identity(report).serial_number)
        report = {"device": {"platform": "cisco-nxos"}, "outputs": {
            "show version": {"status": "success", "stdout": "  Device name: lab\nProcessor Board ID BOARD1"},
        }}
        self.assertEqual(raw_identity(report), InventoryIdentity("lab", None, None))


class InventoryRunTests(unittest.TestCase):
    launch = fixtures.TenantRunTests.launch
    collect = nxos.NxosReports.collect

    def setUp(self):
        fixtures.TenantRunTests.setUp(self)
        self.service.inventory_reconciliation_enabled = True
        self.device = fixtures.device(1, 9)
        self.device["serial"] = ""
        self.netbox.get_prophylaxis_devices.return_value = [self.device]
        self.netbox.get.return_value = self.device.copy()
        self.netbox.patch.return_value = {"serial": "F5-01"}
        self.bao.get_device_credentials.return_value = {"username": "unit", "password": "fixture"}
        self.commands = {c["command"]: c for c in self.backend.execute.return_value.data["commands"]}
        self.commands["show sys hardware"]["stdout"] = "Chassis Serial F5-01"

    def run_checks(self):
        run = self.launch("tenants/9/runs")
        return {r["check"]: r for r in run["results"]}

    def test_first_collection_then_repeat_without_model_or_hostname(self):
        first = self.run_checks()
        self.netbox.patch.assert_called_once_with("/api/dcim/devices/1/", {"serial": "F5-01"})
        self.assertEqual(first["serial_inventory"]["values"]["state"], "populated")
        self.netbox.get.return_value["serial"] = "f5-01"
        self.assertEqual(self.run_checks()["serial_inventory"]["values"]["state"], "matched")
        self.netbox.patch.assert_called_once()

    def test_different_hostname_blocks_write(self):
        self.commands["list sys global-settings hostname"]["stdout"] = " hostname other.example.org"
        results = self.run_checks()
        self.assertEqual(results["hostname_inventory"]["evaluation"], "WARNING")
        self.assertEqual(results["serial_inventory"]["values"]["reason_code"], "serial_identity_conflict")
        self.netbox.patch.assert_not_called()

    def test_placeholder_is_unverified(self):
        self.commands["show sys hardware"]["stdout"] = "Chassis Serial 0"
        result = self.run_checks()["serial_inventory"]
        self.assertEqual(result["evaluation"], "UNKNOWN")
        self.netbox.patch.assert_not_called()

    def test_existing_serial_and_change_of_target(self):
        self.netbox.get.return_value["serial"] = "existing"
        self.assertEqual(self.run_checks()["serial_inventory"]["evaluation"], "FAIL")
        self.netbox.get.return_value.update(serial="", tenant={"id": 77})
        self.assertEqual(self.run_checks()["serial_inventory"]["error"], "netbox_target_changed")
        self.netbox.patch.assert_not_called()

    def test_write_failure_preserves_raw_collection(self):
        self.netbox.patch.side_effect = DependencyError("connection_failed")
        results = self.run_checks()
        self.assertEqual(results["serial_inventory"]["error"], "serial_netbox_update_failed")
        self.assertEqual(results["identity"]["evaluation"], "PASS")

    def test_full_collection_verifies_chassis(self):
        self.netbox.get.return_value.update(platform={"slug": "cisco-nxos"},
                                            device_type={"model": "Nexus 93360YC-FX2"})
        self.netbox.patch.return_value = {"serial": "CHASSIS01"}
        data = nxos.records()
        data[1]["stdout"] = data[1]["stdout"].replace("C93360YC-FX2", "N9K-C93360YC-FX2")
        next(c for c in data if c["command"] == "show hostname")["stdout"] = "UNIT-1.example.org"
        self.collect(data, "COMPLETED")
        self.netbox.patch.assert_called_once_with("/api/dcim/devices/1/", {"serial": "CHASSIS01"})
        txt = self.client.get(self.member.split("/reports/")[0] + "/report.txt", headers=self.headers)
        for check in ("hostname_inventory", "model_inventory", "serial_inventory", "populated"):
            self.assertIn(check, txt.text)

    def test_inconsistent_cli_names_block_write(self):
        self.netbox.get.return_value.update(platform={"slug": "cisco-nxos"})
        data = nxos.records()
        data[0]["stdout"] += "\n  Device name: other"
        self.collect(data, "PARTIAL")
        self.netbox.patch.assert_not_called()

    def test_model_mismatch_alone_blocks_write(self):
        self.netbox.get.return_value["device_type"] = {"model": "r4800"}
        self.commands["show sys hardware"]["stdout"] += "\nChassis Model r5900"
        self.assertEqual(self.run_checks()["model_inventory"]["evaluation"], "FAIL")
        self.netbox.patch.assert_not_called()
