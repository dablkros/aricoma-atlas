from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from atlas.prophylaxis.checkpoint_raw import (
    checkpoint_raw_commands,
    parse_checkpoint_asset_all,
    parse_checkpoint_command_output,
)
from atlas.prophylaxis.checkpoint_registry import (
    CheckPointProfileError,
    resolve_checkpoint_collection_profile,
)
from atlas.prophylaxis.cisco_raw import CiscoRawDeviceReport, classify_command_record
from atlas.prophylaxis.run_store import FileRunStore
from atlas.prophylaxis.runs import DeviceFactsRunService


FIXTURES = Path(__file__).parent / "fixtures" / "checkpoint_gaia"


class CheckPointRawTests(unittest.TestCase):
    def record(self, command, stdout, shell="gaia_clish"):
        return {
            "command": command,
            "shell": shell,
            "started_at": "2026-11-12T10:00:00Z",
            "finished_at": "2026-11-12T10:00:01Z",
            "stdout": stdout,
            "message": "",
            "failed": False,
        }

    def test_historical_errors_are_preserved_but_cli_errors_fail(self):
        for command in ("hcp --show-last-full", "tail -3000 /var/log/messages",
                        "show syslog dmesg", "dmesg", "show configuration"):
            result = classify_command_record(
                self.record(command, "log: connection timed out, permission denied"),
                platform="checkpoint-gaia", max_output_bytes=4096,
            )
            self.assertEqual("success", result.status)
            self.assertIn("timed out", result.stdout)
        for command, output in [("show virtual-system all", "CLINFR0329 Invalid command"),
                                ("hcp --show-last-full", "bash: hcp: command not found")]:
            result = classify_command_record(self.record(command, output),
                                              platform="checkpoint-gaia", max_output_bytes=4096)
            self.assertEqual("unsupported", result.status)

    def test_group_member_serial_stays_in_raw_output_only(self):
        from atlas.prophylaxis.overview import overview
        profile = "checkpoint-security-group"
        record = self.record("show asset all", "Serial Number: MEMBER01", "gaia_gclish")
        result = classify_command_record(record, platform="checkpoint-gaia", max_output_bytes=4096)
        parsed = parse_checkpoint_command_output(result, profile=profile, shell="gaia_gclish")
        self.assertEqual("no_parser", parsed.parsing_status)
        self.assertIn("MEMBER01", parsed.stdout)
        facts, _ = overview({"device": {"platform": "checkpoint-gaia", "collection_profile": profile},
                             "outputs": {"show asset all": parsed.model_dump()}})
        self.assertNotIn("serial_number", facts)

    def test_explicit_profile_wins_and_incompatible_platform_is_rejected(self):
        device = {
            "platform": {"slug": "checkpoint-gaia"},
            "role": {"slug": "security-gateway"},
            "custom_fields": {"atlas_collection_profile": "checkpoint-orchestrator"},
        }
        self.assertEqual(
            "checkpoint-orchestrator",
            resolve_checkpoint_collection_profile(device),
        )
        device["platform"] = {"slug": "cisco-ios-xe"}
        with self.assertRaisesRegex(CheckPointProfileError, "incompatible"):
            resolve_checkpoint_collection_profile(device)

    def test_auto_requires_unambiguous_platform_and_role(self):
        mapped = {
            "platform": {"slug": "checkpoint-gaia"},
            "role": {"slug": "maestro-orchestrator"},
            "custom_fields": {"atlas_collection_profile": "auto"},
        }
        self.assertEqual(
            "checkpoint-orchestrator",
            resolve_checkpoint_collection_profile(mapped),
        )
        mapped["role"] = {"slug": "switch"}
        with self.assertRaisesRegex(CheckPointProfileError, "unsupported_profile"):
            resolve_checkpoint_collection_profile(mapped)

    def test_profiles_select_distinct_command_packs(self):
        sms = checkpoint_raw_commands("checkpoint-sms", "full_collection")
        orchestrator = checkpoint_raw_commands(
            "checkpoint-orchestrator", "full_collection",
        )
        group = checkpoint_raw_commands(
            "checkpoint-security-group", "full_collection",
        )
        self.assertIn("api status", {item["command"] for item in sms})
        self.assertNotIn("api status", {item["command"] for item in orchestrator})
        self.assertIn("asg stat", {item["command"] for item in group})
        self.assertTrue(all(item["scope"] == "orchestrator" for item in orchestrator))
        self.assertTrue(all(
            item["shell"] == "gaia_gclish"
            for item in group if item["command"] != "asg stat"
        ))
        member = checkpoint_raw_commands("checkpoint-security-group-member", "full_collection")
        self.assertTrue(member)
        self.assertTrue(all(x["shell"] == "gaia_clish" for x in member))
        self.assertNotIn("asg stat", {x["command"] for x in member})

    def test_export_roles_and_unattempted_commands(self):
        from atlas.prophylaxis.raw_export import export_device
        record = dict(self.record("show hostname", ""), message="not_executed", failed=True)
        result = classify_command_record(record, platform="checkpoint-gaia", max_output_bytes=4096)
        for profile, role in (("sms", "security-management"), ("orchestrator", "maestro-orchestrator"),
                              ("security-group-member", "security-group-member"),
                              ("security-group", "security-group"), ("gateway", "firewall")):
            exported = export_device({
                "device": {"platform": "checkpoint-gaia", "hostname": "lab", "management_ip": "192.0.2.1",
                           "collection_profile": "checkpoint-" + profile},
                "outputs": {}, "ignored_commands": [result.model_dump(mode="json")], "connection": {},
            })
            self.assertEqual(role, exported["device_type"])
            item = exported["collection_output"][0]
            self.assertEqual("not_executed", item["error"])
            self.assertIsNone(item["timestamp_start"])

    def test_gaia_diagnostics_and_incomplete_config(self):
        denied = "I/O error : Permission denied\nEXPERT0019  Invalid command usage."
        syntax = "sh: -c: line 0: syntax error near unexpected token"
        for cmd, output, status in (
            ("show syslog dmesg", denied, "permission_denied"),
            ("show configuration", "set hostname lab\n" + denied, "truncated"),
            ("show asset all", syntax, "error"),
            ("show clock", "Sun Oct 4 21:49:48 2026 CEST\n" + syntax, "error"),
        ):
            result = classify_command_record(self.record(cmd, output),
                                              platform="checkpoint-gaia", max_output_bytes=4096)
            self.assertEqual(status, result.status)
            if status == "truncated":
                self.assertIn("set hostname lab", result.stdout)

    def test_diagnostics_stay_raw_in_every_profile(self):
        from atlas.prophylaxis.checkpoint_registry import CHECKPOINT_PROFILES
        for profile in CHECKPOINT_PROFILES:
            for spec in checkpoint_raw_commands(profile, "full_collection"):
                cmd = spec["command"]
                if cmd in {"show version all", "show uptime", "show asset all"}:
                    continue
                raw = classify_command_record(self.record(cmd, "sample output"),
                                              platform="checkpoint-gaia", max_output_bytes=4096)
                result = parse_checkpoint_command_output(raw, profile=profile, shell=spec["shell"])
                self.assertEqual("no_parser", result.parsing_status, cmd)
                self.assertEqual("sample output", result.stdout)
                self.assertIsNone(result.structured_data)
                self.assertIsNone(result.normalized_data)

    def test_checkpoint_raw_mode_uses_existing_collection_selection(self):
        identity = {
            "platform": {"slug": "checkpoint-gaia"},
            "custom_fields": {"profylaxia_checks": ["identity"]},
        }
        full = {
            "platform": {"slug": "checkpoint-gaia"},
            "custom_fields": {
                "profylaxia_checks": ["identity", "full_collection"],
            },
        }
        self.assertEqual(
            "identity", DeviceFactsRunService._selected_raw_mode(identity),
        )
        self.assertEqual(
            "full_collection", DeviceFactsRunService._selected_raw_mode(full),
        )

    def test_real_asset_fixture_extracts_confirmed_mho_values(self):
        rows = parse_checkpoint_asset_all(
            (FIXTURES / "mho140_show_asset_all.raw").read_text(),
        )
        self.assertEqual("MSN2410", rows[0]["hardware_platform"])
        self.assertEqual("Maestro Orchestrator 140", rows[0]["model"])
        self.assertEqual({"model", "hardware_platform", "serial_number"}, set(rows[0]))
        self.assertEqual([], parse_checkpoint_asset_all("Serial Number:\nCPU Model: lab"))

    def test_real_version_fixture_uses_exact_ntc_template_and_keeps_raw(self):
        raw_text = (FIXTURES / "mho140_show_version_all.raw").read_text()
        raw = classify_command_record(
            self.record("show version all", raw_text),
            max_output_bytes=65536,
            platform="checkpoint-gaia",
        )
        parsed = parse_checkpoint_command_output(
            raw, profile="checkpoint-orchestrator", shell="gaia_clish",
        )
        self.assertEqual("success", parsed.parsing_status)
        self.assertEqual(
            "checkpoint_gaia_show_version_all.textfsm", parsed.parser_template,
        )
        self.assertEqual({"version", "build"}, set(parsed.structured_data[0]))
        self.assertEqual("R81.20", parsed.normalized_data["os_version"])
        self.assertEqual(634, parsed.normalized_data["os_build"])
        self.assertEqual(raw.stdout, parsed.stdout)

    def test_no_parser_does_not_fail_successful_collection(self):
        raw = classify_command_record(
            self.record("show configuration", "set hostname example"),
            max_output_bytes=65536,
            platform="checkpoint-gaia",
        )
        parsed = parse_checkpoint_command_output(
            raw, profile="checkpoint-orchestrator", shell="gaia_clish",
        )
        self.assertEqual("success", parsed.status)
        self.assertEqual("no_parser", parsed.parsing_status)
        self.assertEqual("set hostname example", parsed.stdout)

    def test_report_contract_keeps_profile_shell_scope_and_vendor_neutral_site(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = FileRunStore(Path(temporary))
            run = store.create()
            report = CiscoRawDeviceReport.model_validate({
                "schema_version": "1.0", "run_id": str(run.run_id),
                "mode": "identity",
                "device": {
                    "netbox_id": 7, "hostname": "ZI1DLNMHOP01",
                    "platform": "checkpoint-gaia", "management_ip": "192.0.2.7",
                    "collection_profile": "checkpoint-orchestrator",
                    "tenant": {"name": "Customer A", "slug": "customer-a"},
                    "site": {"name": "DC Martin", "slug": "dc-martin"},
                },
                "connection": {"transport": "ssh", "status": "connected", "port": 22},
                "collection": {
                    "status": "completed", "total_commands": 1,
                    "attempted": 1, "successful": 1,
                },
                "outputs": {
                    "show version all": {
                        "command": "show version all", "status": "success",
                        "duration_ms": 1, "started_at": "2026-11-12T10:00:00Z",
                        "finished_at": "2026-11-12T10:00:01Z", "stdout": "fixture",
                        "shell_context": "gaia_clish", "execution_scope": "orchestrator",
                    },
                },
                "started_at": "2026-11-12T10:00:00Z",
                "finished_at": "2026-11-12T10:00:01Z",
            }).model_dump(mode="json")
            artifacts = store.write_site_reports(
                run.run_id, (report,),
                started_at=datetime(2026, 11, 12, tzinfo=timezone.utc),
            )
            payload = json.loads((
                Path(temporary) / str(run.run_id) / "sites" / artifacts[0].artifact
            ).read_text(encoding="utf-8"))
            self.assertEqual("atlas_network_site_collection", payload["document_type"])
            stored = payload["devices"][0]
            self.assertEqual(
                "checkpoint-orchestrator", stored["device"]["collection_profile"],
            )
            self.assertEqual(
                "orchestrator",
                stored["outputs"]["show version all"]["execution_scope"],
            )


if __name__ == "__main__":
    unittest.main()
