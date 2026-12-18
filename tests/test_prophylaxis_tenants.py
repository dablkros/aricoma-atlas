"""Tenant-scoped runs through the API, with offline inventory and transports."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

from fastapi.testclient import TestClient

from atlas.api.main import create_app
from atlas.config import Settings
from atlas.prophylaxis.models import RawCollectorResult
from atlas.prophylaxis.run_store import FileRunStore
from atlas.prophylaxis.runs import DeviceFactsRunService
from automation.library.atlas_f5_tmsh import IDENTITY, PLATFORM


def device(identifier, tenant):
    return {
        "id": identifier, "name": f"unit-{identifier}",
        "tenant": None if tenant is None else {"id": tenant, "name": f"Lab {tenant}"},
        "primary_ip4": {"address": f"192.0.2.{identifier}/24"},
        "platform": {"slug": PLATFORM},
        "device_type": {"manufacturer": {"slug": "f5"}},
        "custom_fields": {"credential_profile": f"lab-{identifier}", "profylaxia_checks": ["identity"]},
    }


class TenantRunTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        token = root / "operator"
        token.write_text("test-only-operator-token-for-tenant-tests")
        self.headers = {"Authorization": f"Bearer {token.read_text()}"}
        self.netbox, self.bao, self.backend = Mock(), Mock(), Mock()
        self.netbox.get_prophylaxis_devices.return_value = [
            device(1, 9), device(2, 8), device(3, None), device(4, 9),
        ]
        self.backend.execute.return_value = RawCollectorResult(
            platform=PLATFORM, collector="f5_raw", status="ok",
            data={"commands": [dict(command=c, stdout="ok") for c in IDENTITY]},
        )
        self.registry, self.session = Mock(), Mock()
        self.registry.resolve_for_execution.return_value = None
        self.service = DeviceFactsRunService(
            self.netbox, self.bao, backend=self.backend, store=FileRunStore(root / "runs"),
            concurrency=1, vpn_registry=self.registry, vpn_session=self.session, vpn_backend=self.backend,
        )
        app = create_app(
            Settings(environment="test", log_level="CRITICAL", _env_file=None,
                     monitoring_operator_token_file=token),
            dependencies=SimpleNamespace(prophylaxis_runs=self.service),
        )
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def launch(self, path):
        response = self.client.post("/api/prophylaxis/" + path, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        run_id = response.json()["run_id"]
        return self.client.get(f"/api/prophylaxis/runs/{run_id}", headers=self.headers).json()

    def test_download_site_json_and_separate_text(self):
        run = self.launch("tenants/9/runs")
        artifact = run["raw_reports"][0]["artifact"]
        root = f"/api/prophylaxis/runs/{run['run_id']}"
        url = f"{root}/reports/{artifact}/download"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url.replace(artifact, "other.json"), headers=self.headers).status_code, 404)
        response = self.client.get(url, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/json")
        self.assertEqual(response.headers["content-disposition"], f'attachment; filename="{artifact}"')
        self.assertTrue(artifact.endswith(".json"))
        self.assertIn("no-store", response.headers["cache-control"])
        payload = response.json()
        self.assertEqual(response.text, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        self.assertEqual(set(payload), {"schema_version", "run_id", "collected_at", "tenant", "site", "devices"})
        self.assertEqual(payload["tenant"], "Lab 9")
        self.assertEqual(payload, self.client.get(url + "?f5=true", headers=self.headers).json())
        self.assertEqual(payload["devices"][0]["collection_output"][0]["raw_cli"], "ok")
        self.assertNotIn("credential_profile", response.text)
        text = self.client.get(root + "/report.txt", headers=self.headers)
        self.assertTrue(text.headers["content-type"].startswith("text/plain"))
        self.assertIn(".txt", text.headers["content-disposition"])

    def test_historical_mixed_site_keeps_all_devices(self):
        run = self.launch("tenants/9/runs")
        artifact = run["raw_reports"][0]["artifact"]
        path = Path(run["report_path"]).parent / "sites" / artifact
        site = json.loads(path.read_text())
        switch = site["devices"][1]
        switch["device"].update(platform="cisco-cbs250-350", manufacturer="Cisco", device_type="CBS350")
        item = next(iter(switch["outputs"].values()))
        switch["outputs"] = {"show version": dict(item, command="show version", stdout="a\nb")}
        switch["ignored_commands"] = [dict(item, command="show system", status="timeout",
                                          stdout=None, reason_code="command_timeout")]
        path.write_text(json.dumps(site))
        url = f"/api/prophylaxis/runs/{run['run_id']}/reports/{artifact}/download"
        f5, cisco = self.client.get(url, headers=self.headers).json()["devices"]
        self.assertEqual(f5["driver"], "f5_bigip")
        self.assertEqual((cisco["device_type"], cisco["platform"], cisco["driver"]), ("SW", "cisco_smb", "s350"))
        self.assertEqual(cisco["collection_stats"], {"status": "partial", "successful": 1, "failed": 1})
        ok, timeout = cisco["collection_output"]
        self.assertEqual(ok["raw_cli"], "a\nb")
        self.assertIsNone(timeout["raw_cli"])
        self.assertEqual(timeout["error"], "command_timeout")
        self.assertEqual(json.loads(path.read_text()), site)

    def test_options_are_authorized_counted_and_minimal(self):
        url = "/api/prophylaxis/tenants"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.netbox.get_prophylaxis_devices.assert_not_called()
        self.assertEqual(self.client.get(url, headers=self.headers).json(), [
            {"id": 8, "name": "Lab 8", "device_count": 1},
            {"id": 9, "name": "Lab 9", "device_count": 2},
        ])

    def test_scope_enforced_before_vpn_credentials_and_collection(self):
        self.registry.resolve_for_execution.return_value = {"connection_id": "lab"}
        run = self.launch("tenants/9/runs")
        self.assertEqual(run["status"], "COMPLETED")
        self.assertEqual((run["tenant_id"], run["tenant_name"]), (9, "Lab 9"))
        self.netbox.get_prophylaxis_devices.assert_called_once_with(tenant_id=9)
        self.assertEqual(self.registry.resolve_for_execution.call_args_list, [call(1), call(4)])
        self.assertEqual(self.session.open.call_args.kwargs["target_ips"], ("192.0.2.1", "192.0.2.4"))
        self.assertEqual([c.args[1] for c in self.bao.get_device_credentials.call_args_list],
                         ["lab-1", "lab-4"])
        self.assertEqual([c.kwargs["host"] for c in self.backend.execute.call_args_list],
                         ["192.0.2.1", "192.0.2.4"])
        self.assertEqual({d["device_id"] for d in run["results"]}, {1, 4})
        root = Path(run["report_path"]).parent
        self.assertEqual(json.loads((root / "report-data.json").read_text())["run"]["tenant_id"], 9)
        self.assertIn("Lab 9", (root / "report.txt").read_text())
        self.assertEqual(sum(r["device_count"] for r in run["raw_reports"]), 2)

    def test_empty_or_invalid_scope_never_runs_everyone(self):
        url = "/api/prophylaxis/tenants/9/runs"
        self.assertEqual(self.client.post(url).status_code, 401)
        for value in ("0", "-1", "bad"):
            response = self.client.post(f"/api/prophylaxis/tenants/{value}/runs", headers=self.headers)
            self.assertEqual(response.status_code, 422)
        self.netbox.get_prophylaxis_devices.return_value = [device(1, True), device(2, "1"), device(3, 9)]
        run = self.launch("tenants/1/runs")
        self.assertEqual(run["status"], "FAILED")
        self.assertEqual(run["error"], "tenant_no_eligible_devices")
        self.registry.resolve_for_execution.assert_not_called()
        self.bao.get_device_credentials.assert_not_called()
        self.backend.execute.assert_not_called()

    def test_legacy_all_includes_unassigned(self):
        run = self.launch("runs")
        self.netbox.get_prophylaxis_devices.assert_called_once_with()
        self.assertIsNone(run["tenant_id"])
        self.assertEqual({d["device_id"] for d in run["results"]}, {1, 2, 3, 4})
