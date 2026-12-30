"""Offline AFI 0.6 and 0.7 contract and Atlas run acceptance. No live credentials."""

from uuid import UUID
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import ssl
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yaml

from atlas.config import Settings
from atlas.openbao_client import OpenBaoNotFound
from atlas.prophylaxis.afi import AfiClient, AfiError, Firmware
from atlas.prophylaxis.afi_evidence import project_raw, project_standard
from atlas.prophylaxis.cisco_raw import cisco_raw_commands
from atlas.prophylaxis.models import RawCollectorResult
from atlas.services.afi import AfiService, describe
from automation.library.atlas_f5_tmsh import IDENTITY
from scripts import afi_cli, deploy_backend
import test_backend_runtime
import test_prophylaxis_tenants as fixtures


NOW = datetime(2026, 1, 3, 10, tzinfo=timezone.utc)
IP = "192.0.2.77"
URL = "https://" + IP
READ, WRITE = ("afi_" + c * 43 for c in "rw")
IOS = Firmware("Cisco", "C9300L-24P-4G", "IOS-XE", "17.12.4")
NX = Firmware("Cisco", "N9K-C93360YC-FX2", "NX-OS", "10.3(5)M")
BIG = Firmware("F5", "F5 C131", "BIG-IP", "17.1.0")
HOST = Firmware("F5", "F5 C131", "F5OS-A", "1.8.4")
SLUGS = {"IOS-XE": "cisco-ios-xe", "NX-OS": "cisco-nxos", "BIG-IP": "f5-big-ip-tmos"}


TENANT_HW = """Sys::Hardware
Hardware Version Information
  Name cpus
  Type base-board
  Model Intel
Hardware Version Information
  Name host_platform
  Type chassis
  Model F5
  Parameters -- --
     Host platform name C131
     Host software version F5OS-A
Hardware Version Information
  Name qat-0a
  Type coproc
     version FW: 2.2.0
Platform
  Name BIG-IP Tenant
System Information
  Type Z101
  Chassis Serial -
  Host Board Serial 0"""


def sample(key):
    device = fixtures.device(1, 9)
    device["serial"] = "SERIAL01"
    device["device_type"] = {"manufacturer": {"slug": key.manufacturer.lower()}, "model": key.model}
    device["platform"]["slug"] = SLUGS[key.platform]
    if key == BIG:
        commands = {"show sys version": "Product BIG-IP\nVersion 17.1.0\nBuild 1.2.3",
                    "show sys hardware": "Chassis Model F5 C131\nChassis Serial SERIAL01",
                    "list sys global-settings hostname": "hostname unit-1", "show sys clock": "12:00:00"}
    else:
        commands = {"show version": ("NXOS: version " if key == NX else "Cisco IOS XE Software, Version ")
                    + key.installed, "show inventory": 'NAME: "Chassis", DESCR: "Switch"\n'
                    + f"PID: {key.model}, VID: V02, SN: SERIAL01"}
    report = {"device": {"platform": SLUGS[key.platform], "netbox_id": 1,
                         "hostname": "unit-1", "device_type": key.model},
              "connection": {"status": "connected"},
              "outputs": {k: {"status": "success", "stdout": v, "finished_at": NOW.isoformat()}
                          for k, v in commands.items()}}
    return report, device


def lookup(key):
    return {
        "model": {"id": 13, "name": key.model, "pid": None}, "platform": key.platform, "installed": key.installed,
        "installed_compatibility": "UNKNOWN" if key == BIG else "CONFIRMED",
        "release_inventory": {
            "latest_known": key.installed, "basis": "tenant_publications" if key == BIG else "publication_date",
            "coverage": "unverified_pairing" if key == BIG else "documented_subset",
            "trains": [{"name": "lab", "latest_known": key.installed, "releases": ["PRIVATE"]}],
        },
        "recommendations": {"vendor": {"source": "vendor", "version": key.installed,
                                       "matches": True, "historical_only": True}},
        "observations": [{"source": "cisco-eox", "finished_at": NOW.isoformat(), "model_id": 13,
                          "stale": True, "details": {"LastDateOfSupport": "2027-01-03", "other": "PRIVATE"}}]
                        if key.manufacturer == "Cisco" else [],
    }


def evaluation(status="UNKNOWN", reason="version_not_confirmed", **fields):
    return {"status": status, "reason": reason, "compatibility": "UNKNOWN",
            "vendor_suggested": [], "suggested_in_train": [], **fields}


def response(data, status=200):
    obj = Mock(status=status)
    obj.getheader.return_value = None
    obj.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
    return obj


class Contract(unittest.TestCase):
    def setUp(self):
        self.api = AfiClient(URL)
        self.conn = self.enterContext(patch("atlas.prophylaxis.afi.http.client.HTTPSConnection"))
        self.sleep = self.enterContext(patch("atlas.prophylaxis.afi.time.sleep"))
        self.reply = self.conn.return_value.getresponse
        self.vault = Mock()
        self.vault.read_secret.side_effect = lambda path: {
            "origin": IP, "token": WRITE if path.endswith("discovery") else READ}
        self.settings = Settings(_env_file=None, afi_enabled=True, afi_base_url=URL, afi_discovery_enabled=True)
        self.afi = AfiService(self.settings, self.vault)
        self.addCleanup(self.afi.pool.shutdown)
        self.store = Mock()
        self.requests = []
        self.failure = None
        self.expected_reader = READ

    def serve(self):
        method, path, body, headers = self.conn.return_value.request.call_args.args
        payload = json.loads(body) if body else {}
        self.requests.append((path, payload))
        if path.endswith("/health"):
            self.assertNotIn("Authorization", headers)
            return response({"status": "ok", "version": "0.6.0"})
        writer = headers["Authorization"] == "Bearer " + WRITE
        if path.endswith("/me"):
            return response({"kind": "client", "discovery_write": writer})
        self.assertEqual(method, "POST")
        if path.endswith("/observations"):
            self.assertTrue(writer)
            return response({"model_id": 13, "managed": True, "created": False, "activated": False,
                             "changed": True, "review_needed": False, "first_seen": NOW.isoformat(),
                             "last_seen": payload["observed_at"]})
        self.assertEqual(path, "/api/v1/catalog/lookup")
        self.assertEqual(headers["Authorization"], "Bearer " + self.expected_reader)
        if self.failure:
            return response({}, self.failure)
        return response(lookup(Firmware(payload["manufacturer"], payload["product"],
                                        payload["platform"], payload["installed"])))

    def test_discovery_only_including_followup_and_writes_disabled(self):
        from atlas.services.errors import DependencyError

        def secret(path):
            if path.endswith("/read"):
                raise DependencyError("secret_not_found")
            return {"origin": IP, "token": WRITE}

        self.vault.read_secret.side_effect = secret
        self.reply.side_effect = self.serve
        self.expected_reader = WRITE
        status = self.afi.test_access()
        self.assertEqual((status["read"], status["discovery"]), ("OK", "OK"))
        self.failure = 404
        with patch("atlas.services.afi.Timer") as timer:
            self.afi.process("run", {"1": "NX-OS"}, {"1": (NX, NOW)}, self.store)
        self.store.get.return_value.afi = self.store.save_afi.call_args.args[1]
        self.failure = None
        self.afi.followup(*timer.call_args.kwargs["args"])
        row = self.store.save_afi.call_args.args[1]["devices"]["1"]
        self.assertEqual(row["followup"]["status"], "OK")
        self.assertEqual(row["discovery"], "OK")
        self.afi.discovery = False
        self.afi.process("run", {"1": "NX-OS"}, {"1": (NX, NOW)}, self.store)
        row = self.store.save_afi.call_args.args[1]["devices"]["1"]
        self.assertEqual(row["lookup"]["status"], "OK")
        self.assertEqual(row["discovery"], "OFF")
        self.assertEqual(sum(p.endswith("/observations") for p, _ in self.requests), 1)

    def test_normalized_matches_preserve_exact_results(self):
        for key, prefix in ((NX, "NXOS-"), (NX, "NX-OS-"), (IOS, "IOSXE-"), (IOS, "IOS-XE-")):
            with self.subTest(prefix=prefix):
                version = prefix + key.installed
                data = lookup(key)
                data["installed_compatibility"] = "UNKNOWN"
                data["recommendations"]["vendor"].update(version=version, matches=False, historical_only=False)
                data["evaluation"] = evaluation(
                    "RECOMMENDED", "matches_recommendation", compatibility="CONFIRMED",
                    normalized_installed=key.installed, recommended=version,
                    recommendation_source="vendor", matches_recommendation=True,
                    vendor_suggested=[version], suggested_in_train=[version])
                self.reply.return_value = response(data)
                result = self.api.lookup(READ, key)
                self.assertEqual(result["installed"], key.installed)
                self.assertEqual(result["installed_compatibility"], "UNKNOWN")
                self.assertFalse(result["recommendations"]["vendor"]["matches"])
                self.assertTrue(result["evaluation"]["matches_recommendation"])
                self.assertEqual(result["evaluation"]["normalized_installed"], key.installed)
                data["installed"] = version
                self.reply.return_value = response(data)
                with self.assertRaisesRegex(AfiError, "IDENTITY_MISMATCH"):
                    self.api.lookup(READ, key)

    def test_evaluation_validation_and_legacy_lookup(self):
        self.reply.return_value = response(lookup(NX))
        self.assertNotIn("evaluation", self.api.lookup(READ, NX))
        valid = evaluation()
        invalid = [{k: v for k, v in valid.items() if k != missing} for missing in valid]
        invalid.extend([evaluation(matches_recommendation=1), evaluation(matches_recommendation="true"),
                        evaluation(status="UNSUPPORTED"), evaluation(vendor_suggested="10.4(6)")])
        for obj in invalid:
            with self.subTest(obj=obj):
                self.reply.return_value = response({**lookup(NX), "evaluation": obj})
                with self.assertRaisesRegex(AfiError, "INVALID_RESPONSE"):
                    self.api.lookup(READ, NX)

    def test_unknown_is_a_valid_assessment_and_preserves_reason(self):
        for reason in ("missing_installed", "version_not_confirmed", "order_unknown", "stale_inventory",
                       "multiple_suggestions", "unverified_pairing", "no_train_evidence"):
            with self.subTest(reason=reason):
                key = BIG if reason == "unverified_pairing" else NX
                suggestions = ["10.3(5)", "10.3(6)"] if reason == "multiple_suggestions" else []
                data = lookup(key)
                data["evaluation"] = evaluation(reason=reason, suggested_in_train=suggestions,
                                                vendor_suggested=suggestions)
                self.reply.return_value = response(data)
                entry = self.afi.read(self.api, READ, key, None)
                self.assertEqual(entry["status"], "OK")
                fields = describe(dict(platform=key.platform, model=key.model, installed=key.installed,
                                       measured=NOW.isoformat(), discovery="OFF", lookup=entry))
                self.assertEqual(fields["Firmware assessment"], "UNKNOWN")
                self.assertEqual(fields["Reason"], reason)
                self.assertEqual(fields["Recommended in train"], "Unknown")
                self.assertIn("Historical only", fields["Vendor recommendation"])
                self.assertEqual("Inventory warning" in fields, reason == "stale_inventory")

    def test_scopes_and_disabled(self):
        disabled = AfiService(Settings(_env_file=None), self.vault)
        self.assertFalse(disabled.test_access()["enabled"])
        self.conn.assert_not_called()
        self.vault.read_secret.assert_not_called()
        self.reply.side_effect = self.serve
        self.assertEqual(self.afi.test_access()["discovery"], "OK")
        self.assertEqual([path.split("/")[-1] for path, _ in self.requests], ["health", "me", "me"])
        for token, write in ((READ, True), (WRITE, False)):
            with self.assertRaisesRegex(AfiError, "WRONG_CLIENT_SCOPE"):
                self.api.verify(token, write)
        self.vault.read_secret.side_effect = None
        self.vault.read_secret.return_value = {"origin": "other", "token": READ}
        with self.assertRaisesRegex(AfiError, "TOKEN_ORIGIN_MISMATCH"):
            self.api.credential(self.vault, "read")

    def test_https_retries_and_fixed_diagnostics(self):
        for url in ("http://afi", "https://user@afi", URL + "/api/v1", URL + "?x", URL + "#x"):
            with self.assertRaises(AfiError):
                AfiClient(url)
        for error, code, attempts in [
            *[(response({}, n), f"HTTP_{n}", 1) for n in (301, 401, 403, 404, 409, 422)],
            (response({}, 429), "HTTP_429", 3), (response({}, 503), "HTTP_503", 3),
            (TimeoutError(READ), "TIMEOUT", 3), (ssl.SSLError(READ), "TLS_VALIDATION_FAILED", 1),
            (response(b"bad"), "INVALID_RESPONSE", 1), (response({"leak": READ}), "INVALID_RESPONSE", 1),
        ]:
            with self.subTest(code=code):
                self.conn.reset_mock()
                self.reply.side_effect = [error] * attempts
                with self.assertRaisesRegex(AfiError, "^" + code + "$"):
                    self.api.lookup(READ, NX)
                self.assertEqual(self.conn.call_count, attempts)
                self.assertEqual(self.conn.call_args.kwargs["timeout"], 3)
                self.conn.return_value.sock.settimeout.assert_called_with(10)
        retry = response({}, 429)
        retry.getheader.return_value = "7"
        self.reply.side_effect = [retry, response({}, 403)]
        with self.assertRaisesRegex(AfiError, "HTTP_403"):
            self.api.register(WRITE, IOS, NOW)
        self.sleep.assert_called_with(7)
        a, b = self.conn.return_value.request.call_args_list[-2:]
        self.assertEqual(a.args[2], b.args[2])

    def test_raw_and_standard_evidence(self):
        for key in (IOS, NX, Firmware("Cisco", "C9500-48Y4C", "IOS-XE", "17.12.4a"),
                    Firmware("Cisco", "C9200L-24T-4X", "IOS-XE", "17.12.4")):
            report, device = sample(key)
            self.assertEqual(project_raw(report, device, []), (key, NOW))
            outputs = report["outputs"]
            raw = SimpleNamespace(status="ok", context={}, data={
                cmd.replace(" ", "_"): item["stdout"] for cmd, item in outputs.items()})
            checks = [SimpleNamespace(check=k + "_inventory", values=SimpleNamespace(state="matched"),
                                      evaluation="PASS") for k in ("model", "serial")]
            facts = SimpleNamespace(model=key.model, os_version=key.installed, serial_number="SERIAL01")
            self.assertEqual(project_standard(SLUGS[key.platform], facts, raw, checks)[0], key)
            outputs["show version"]["truncated"] = True
            with self.assertRaises(AfiError):
                project_raw(report, device, [])
            outputs["show version"]["truncated"] = False
            outputs["show inventory"]["stdout"] += "\n" + outputs["show inventory"]["stdout"]
            with self.assertRaises(AfiError):
                project_raw(report, device, [])
        report, device = sample(NX)
        report["outputs"]["show version"]["stdout"] += "\nACI"
        with self.assertRaises(AfiError):
            project_raw(report, device, [])
        report, device = sample(BIG)
        device["serial"] = ""
        with self.assertRaisesRegex(AfiError, "PAIRING"):
            project_raw(report, device, [])

    def test_tenant_rejects_ambiguous_or_incomplete_evidence(self):
        for text in (TENANT_HW.replace("C131", "C131\n Host platform name C132"),
                     TENANT_HW.replace("host_platform", "other"),
                     TENANT_HW.replace("C131", "bad-code"), TENANT_HW + "\n" + TENANT_HW):
            report, device = sample(BIG)
            report["outputs"]["show sys hardware"]["stdout"] = text
            with self.assertRaises(AfiError):
                project_raw(report, device, [])
        for command in ("show sys hardware", "show sys version"):
            report, device = sample(BIG)
            report["outputs"]["show sys hardware"]["stdout"] = TENANT_HW
            report["outputs"][command]["truncated"] = True
            with self.assertRaises(AfiError):
                project_raw(report, device, [])

    def test_tenant_does_not_contribute_to_discovery_of_verified_peer(self):
        self.reply.side_effect = self.serve
        report, device = sample(BIG)
        report["outputs"]["show sys hardware"]["stdout"] = TENANT_HW
        tenant = project_raw(report, device, [])
        self.afi.process("run", {"1": "BIG-IP", "2": "BIG-IP"},
                         {"1": tenant, "2": (BIG, NOW + timedelta(minutes=5))}, self.store)
        rows = self.store.save_afi.call_args.args[1]["devices"]
        self.assertEqual(rows["1"]["registrations"], [])
        self.assertEqual(len(rows["2"]["registrations"]), 1)
        self.assertEqual(sum(p.endswith("/observations") for p, _ in self.requests), 1)

    def test_contract_deduplication_and_all_platforms(self):
        self.reply.side_effect = self.serve
        samples = {str(n): (key, NOW + timedelta(minutes=n)) for n, key in
                   enumerate((IOS, NX, BIG, HOST, IOS, IOS))}
        targets = {k: value[0].platform for k, value in samples.items()}
        self.afi.process("run", targets, samples, self.store)
        rows = self.store.save_afi.call_args.args[1]["devices"]
        posts = [p for url, p in self.requests if url.endswith("/observations")]
        reads = [p for url, p in self.requests if url.endswith("/lookup")]
        self.assertEqual((len(posts), len(reads)), (5, 4))
        for p in posts:
            self.assertEqual(set(p), {"source", "manufacturer", "model", "platform",
                                     "installed_version", "observed_at"})
            self.assertEqual(p["source"], "atlas")
        for p in reads:
            self.assertEqual(set(p), {"manufacturer", "product", "platform", "installed"})
        self.assertEqual([p["observed_at"] for p in posts if p["platform"] == "IOS-XE"],
                         [NOW.isoformat(), (NOW + timedelta(minutes=5)).isoformat()])
        for device, row in rows.items():
            self.assertEqual(row["lookup"]["status"], "OK")
            self.assertEqual(row["display"]["Platform"], targets[device])
            self.assertIn("Historical only", row["display"]["Vendor recommendation"])
            self.assertEqual(row["display"]["Aricoma recommendation"], "Unknown")
        self.assertIn("2027-01-03", rows["1"]["display"]["cisco-eox"])
        self.assertIn("unverified_pairing", rows["2"]["display"]["Basis / coverage"])
        self.assertEqual(rows["3"]["display"]["Installed compatibility"], "CONFIRMED")
        self.assertNotIn("PRIVATE", json.dumps(rows))

    def test_read_only_delay_and_mismatch(self):
        self.reply.side_effect = self.serve
        self.afi.discovery = False
        self.failure = 404
        with patch("atlas.services.afi.Timer") as timer:
            self.afi.process("run", {"1": "NX-OS"}, {"1": (NX, NOW)}, self.store)
        self.assertEqual(self.store.save_afi.call_args.args[1]["status"], "RECHECK_SCHEDULED")
        self.failure = None
        self.store.get.return_value.afi = self.store.save_afi.call_args.args[1]
        self.afi.followup(*timer.call_args.kwargs["args"])
        row = self.store.save_afi.call_args.args[1]["devices"]["1"]
        self.assertEqual(row["lookup"]["status"], "NO_DATA")
        self.assertEqual(row["followup"]["status"], "OK")
        self.assertFalse(any(url.endswith("/observations") for url, _ in self.requests))
        self.vault.read_secret.assert_called_with("integrations/afi/read")
        empty = lookup(NX)
        empty["release_inventory"]["trains"] = []
        self.reply.side_effect = [response(empty)]
        self.assertEqual(self.afi.read(self.api, READ, NX, None)["status"], "NO_DATA")
        for change in ({"platform": "ACI"}, {"installed": "1"}, {"model": {"id": 99, "name": NX.model, "pid": None}}):
            self.reply.side_effect = [response({**lookup(NX), **change})]
            with self.assertRaisesRegex(AfiError, "IDENTITY_MISMATCH"):
                self.api.lookup(READ, NX, 13)

    def test_scope_and_response_fail_closed(self):
        for identity in ({"kind": "admin", "discovery_write": False},
                         {"kind": "client", "discovery_write": "false"}):
            self.reply.return_value = response(identity)
            with self.assertRaisesRegex(AfiError, "WRONG_CLIENT_SCOPE"):
                self.api.verify(READ, False)
        self.reply.return_value = response({"status": "ok", "version": "0.7.0"})
        self.api.health()
        self.assertEqual(self.api.health_version, "0.7.0")
        self.reply.return_value = response({"status": "degraded", "version": "0.7.0"})
        with self.assertRaisesRegex(AfiError, "HEALTH_OR_VERSION_MISMATCH"):
            self.api.health()
        self.reply.return_value = response({"model_id": 13})
        result = self.afi.evaluate(self.api, READ, WRITE, "OK", NX, [NOW])
        self.assertEqual(result["discovery"], "INVALID_RESPONSE")
        self.assertNotIn("data", result["lookup"])

    def test_discovery_denied_keeps_read_only_lookup(self):
        self.reply.side_effect = [response({}, 403), response(lookup(NX))]
        result = self.afi.evaluate(self.api, READ, WRITE, "OK", NX, [NOW])
        self.assertEqual(result["discovery"], "HTTP_403")
        self.assertEqual(result["lookup"]["status"], "OK")

    def test_outage_each_platform(self):
        self.reply.side_effect = self.serve
        self.failure = 503
        for key in (BIG, HOST, NX, IOS):
            item = self.afi.evaluate(self.api, READ, WRITE, "OK", key, [NOW])
            self.assertEqual(item["lookup"]["status"], "HTTP_503")

    def test_token_rotation_and_clear(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(afi_cli, "OpenBaoClient") as vault, \
                patch("getpass.getpass", return_value=READ):
            root = Path(directory)
            (root / ".runtime").mkdir()
            (root / ".runtime/afi.yaml").write_text("ip: " + IP)
            self.reply.side_effect = self.serve
            vault.return_value.kv_read_metadata.side_effect = [OpenBaoNotFound("missing"),
                                                              {"current_version": 1}, {"current_version": 2}]
            for clear in (False, False, True):
                afi_cli.update_token("read", clear, root)
            calls = vault.return_value.kv_write.call_args_list
            self.assertEqual([c.kwargs["cas"] for c in calls], [0, 1, 2])
            self.assertEqual(calls[-1].args[2], {})
            self.assertEqual(calls[0].args[1], "integrations/afi/read")


class Deployment(unittest.TestCase):
    setUp = test_backend_runtime.BackendRuntimeTests.setUp
    tearDown = test_backend_runtime.BackendRuntimeTests.tearDown

    def test_file_only_and_ca(self):
        self.assertEqual(deploy_backend.afi_settings(self.root), {})
        config = self.root / ".runtime/afi.yaml"
        config.write_text("ip: " + IP)
        ca = self.root / ".runtime/afi-ca.pem"
        ca.write_text("fixture")
        compose = deploy_backend.prepare_runtime(self.config, self.root, self.ui_urls)
        services = yaml.safe_load(compose.read_text())["services"]
        env = services["backend"]["environment"]
        self.assertEqual(env["ATLAS_AFI_BASE_URL"], URL)
        self.assertEqual(env["ATLAS_AFI_DISCOVERY_ENABLED"], "false")
        self.assertIn(f"{ca.resolve()}:/run/secrets/afi-ca.pem:ro", services["backend"]["volumes"])
        self.assertNotIn("ATLAS_AFI", str(services["vpn-worker"]))
        config.write_text("ip: " + IP + "\ndiscovery_enabled: true")
        self.assertEqual(deploy_backend.afi_settings(self.root)["ATLAS_AFI_DISCOVERY_ENABLED"], "true")
        config.write_text("ip: " + IP + "\ntoken: not-allowed")
        with self.assertRaises(ValueError):
            deploy_backend.afi_settings(self.root)


class Runs(unittest.TestCase):
    launch = fixtures.TenantRunTests.launch
    serve = Contract.serve

    def setUp(self):
        fixtures.TenantRunTests.setUp(self)
        Contract.setUp(self)
        self.service.afi = self.afi
        self.client.app.state.dependencies.afi = self.afi
        self.reply.side_effect = self.serve
        self.netbox.get_device_services.return_value = []
        self.bao.get_device_credentials.return_value = {"username": "unit", "password": "secret"}
        self.service.inventory_reconciliation_enabled = True
        self.device(BIG)

    def device(self, key):
        report, device = sample(key)
        self.netbox.get_prophylaxis_devices.return_value = [device]
        self.netbox.get.return_value = device
        slug = SLUGS[key.platform]
        commands = IDENTITY if key == BIG else cisco_raw_commands(slug, "identity")
        self.backend.execute.return_value = RawCollectorResult(
            platform=slug, collector="f5_raw" if key == BIG else "cisco_raw", status="ok",
            data={"commands": [dict(command=c, stdout=report["outputs"].get(c, {}).get("stdout", "ok"),
                                    started_at=NOW.isoformat(), finished_at=NOW.isoformat()) for c in commands]})

    def test_operator_connection(self):
        url = "/api/integrations/afi/test"
        self.assertEqual(self.client.post(url).status_code, 401)
        self.conn.assert_not_called()
        result = self.client.post(url, headers=self.headers)
        self.assertEqual(result.json()["read"], "OK")
        self.assertNotIn(READ, result.text)

    def test_evaluation_saved_and_reopened_with_separate_followup(self):
        self.device(NX)
        first = lookup(NX)
        first["release_inventory"]["trains"] = []
        first["evaluation"] = evaluation(reason="no_train_evidence")
        later = lookup(NX)
        later["release_inventory"]["latest_known"] = "10.6(2)"
        later["evaluation"] = evaluation(
            "RECOMMENDED", "matches_recommendation", compatibility="CONFIRMED",
            train="10.3", normalized_installed=NX.installed, latest_in_train="10.3(6)",
            latest_known="10.6(2)", recommended=NX.installed, recommendation_source="aricoma",
            matches_recommendation=True, vendor_suggested=["10.6(2)"])
        with patch(__name__ + ".lookup", side_effect=[first, later]), patch("atlas.services.afi.Timer") as timer:
            run = self.launch("tenants/9/runs")
            self.afi.pool.shutdown()
            timer.assert_called_once()
            self.assertEqual(timer.call_args.args[0], 900)
            self.afi.followup(*timer.call_args.kwargs["args"])
        root = Path(run["report_path"]).parent
        before = self.conn.call_count
        saved = self.client.get(f"/api/prophylaxis/runs/{run['run_id']}", headers=self.headers).json()
        self.assertEqual(saved["status"], "COMPLETED")
        row = saved["afi"]["devices"]["1"]
        self.assertEqual(row["lookup"]["status"], "NO_DATA")
        self.assertEqual(row["lookup"]["data"]["evaluation"]["status"], "UNKNOWN")
        self.assertEqual(row["followup"]["status"], "OK")
        for key in ("lookup", "followup"):
            self.assertTrue(datetime.fromisoformat(row[key]["at"]).tzinfo)
            report = json.loads((root / "report-data.json").read_text())
            self.assertEqual(report["devices"][0]["afi"][key]["data"]["evaluation"],
                             row[key]["data"]["evaluation"])
        fields = row["display"]
        self.assertEqual(fields["Follow-up · Firmware assessment"], "RECOMMENDED")
        self.assertEqual(fields["Follow-up · Latest in train"], "10.3(6)")
        self.assertEqual(fields["Follow-up · Latest known (all trains)"], "10.6(2)")
        self.assertEqual(fields["Follow-up · Recommendation source"], "aricoma")
        txt = (root / "report.txt").read_text()
        for value in ("no_train_evidence", "RECOMMENDED", "10.3(6)", "10.6(2)", "aricoma"):
            self.assertIn(value, txt)
        self.assertEqual(self.conn.call_count, before)

    def test_train_status_is_independent_of_global_latest(self):
        for status, reason, latest in (("UP_TO_DATE", "latest_in_train", HOST.installed),
                                       ("UPDATE_AVAILABLE", "newer_in_train", "1.8.5")):
            data = lookup(HOST)
            data["release_inventory"]["latest_known"] = "1.9.0"
            data["evaluation"] = evaluation(status, reason, compatibility="CONFIRMED", train="1.8",
                                            latest_known="1.9.0", latest_in_train=latest,
                                            matches_recommendation=False)
            self.reply.side_effect = [response(data)]
            entry = self.afi.read(self.api, READ, HOST, None)
            fields = describe(dict(platform=HOST.platform, model=HOST.model, installed=HOST.installed,
                                   measured=NOW.isoformat(), discovery="OFF", lookup=entry))
            self.assertEqual(fields["Firmware assessment"], status)
            self.assertEqual(fields["Recommendation match (normalized)"], "No")
            self.assertEqual(fields["Latest in train"], latest)
            self.assertEqual(fields["Latest known (all trains)"], "1.9.0")

    def test_tenant_lookup_without_serial_and_with_hostname_mismatch(self):
        device = self.netbox.get.return_value
        device["device_type"]["model"] = "BIG-IP r4800"
        device["serial"] = ""
        for output in self.backend.execute.return_value.data["commands"]:
            output["stdout"] = {
                "show sys version": "Sys::Version\nMain Package\n Product BIG-IP\n Version 17.5.1.11\n Build 0.0.12",
                "show sys hardware": TENANT_HW,
                "list sys global-settings hostname": "hostname different.lab",
            }.get(output["command"], output["stdout"])
        run = self.launch("tenants/9/runs")
        self.afi.pool.shutdown()
        saved = self.service.get(UUID(run["run_id"]))
        row = saved.afi["devices"]["1"]
        self.assertEqual(row["discovery"], "READ_ONLY")
        self.assertEqual(row["lookup"]["status"], "OK")
        self.assertEqual(row["display"]["Hardware platform"], "F5 C131")
        self.assertIn("hostname_mismatch", saved.model_dump_json())
        self.netbox.patch.assert_not_called()
        self.assertFalse(any(path.endswith("/observations") for path, _ in self.requests))
        self.assertEqual([body for path, body in self.requests if path.endswith("/lookup")],
                         [{"manufacturer": "F5", "product": "F5 C131", "platform": "BIG-IP",
                           "installed": "17.5.1.11"}])
        root = Path(run["report_path"]).parent
        text = (root / "report.txt").read_text()
        for value in ("BIG-IP Tenant", "F5 C131", "17.5.1.11", "READ_ONLY"):
            self.assertIn(value, text)
        self.assertNotIn("F5OS-A", row["display"])
        data = json.loads((root / "report-data.json").read_text())
        self.assertEqual(data["devices"][0]["afi"]["deployment"], "Tenant")

    def test_saved_enrichment_and_raw_separation(self):
        for key in (IOS, NX, BIG):
            with self.subTest(key=key):
                self.device(key)
                run = self.launch("tenants/9/runs")
                self.afi.pool.shutdown()
                saved = self.service.get(UUID(run["run_id"]))
                self.assertEqual(saved.status, "COMPLETED", saved.results)
                self.assertEqual(saved.afi["status"], "DONE", saved.afi)
                row = saved.afi["devices"]["1"]
                self.assertEqual(row.get("installed"), key.installed, row)
                self.assertEqual(row["lookup"]["status"], "OK")
                root = Path(run["report_path"]).parent
                self.assertIn(key.installed, (root / "report.txt").read_text())
                self.assertIn("Aricoma Firmware Intelligence", (root / "report.txt").read_text())
                if key == BIG:
                    self.assertNotIn("verzia hostiteľa nezistená", (root / "report.txt").read_text())
                data = json.loads((root / "report-data.json").read_text())
                self.assertEqual(data["devices"][0]["afi"]["installed"], key.installed)
                before = self.conn.call_count
                url = f"/api/prophylaxis/runs/{run['run_id']}"
                self.assertEqual(self.client.get(url, headers=self.headers).json()["afi"], saved.afi)
                payload = self.client.get(url + "/reports/" + run["raw_reports"][0]["artifact"] +
                                          "/download", headers=self.headers)
                self.assertEqual(payload.status_code, 200)
                self.assertNotIn('"afi"', payload.text)
                self.assertEqual(self.conn.call_count, before)
                self.assertNotIn(READ, saved.model_dump_json())
                self.afi = self.service.afi = AfiService(self.settings, self.vault)
                self.addCleanup(self.afi.pool.shutdown)

    def test_partial_skips_truncated_version(self):
        self.backend.execute.return_value.data["commands"][0].update(stdout="x" * 2048)
        self.service.raw_command_max_bytes = 1024
        run = self.launch("tenants/9/runs")
        self.afi.pool.shutdown()
        self.assertEqual(run["status"], "PARTIAL")
        self.conn.assert_not_called()
        snapshot = json.loads((Path(run["report_path"]).parent / "result.json").read_text())
        self.assertIn("reason", snapshot["afi"]["devices"]["1"])

    def test_outage_and_queue_errors_do_not_change_run(self):
        self.reply.side_effect = TimeoutError(READ)
        run = self.launch("tenants/9/runs")
        self.afi.pool.shutdown()
        saved = json.loads((Path(run["report_path"]).parent / "result.json").read_text())
        self.assertEqual(saved["status"], "COMPLETED")
        self.assertEqual(saved["afi"], {"status": "UNAVAILABLE", "reason": "TIMEOUT"})
        self.assertNotIn(READ, str(saved))
        run = self.launch("tenants/9/runs")  # pool is closed
        self.assertEqual(run["status"], "COMPLETED")
        self.assertEqual(run["afi"]["reason"], "QUEUE_ERROR")

    def test_disabled_no_requests(self):
        self.service.afi = None
        run = self.launch("tenants/9/runs")
        self.assertIsNone(run["afi"])
        self.conn.assert_not_called()
        self.vault.read_secret.assert_not_called()

    def test_partial_run_keeps_valid_peer_and_afi_eox(self):
        self.device(NX)
        invalid = fixtures.device(2, 9)
        invalid["custom_fields"]["credential_profile"] = ""
        self.netbox.get_prophylaxis_devices.return_value.append(invalid)
        run = self.launch("tenants/9/runs")
        self.afi.pool.shutdown()
        saved = self.service.get(UUID(run["run_id"]))
        self.assertEqual(saved.status, "PARTIAL")
        self.assertEqual(saved.afi["devices"]["1"]["lookup"]["status"], "OK")
        self.assertIn("reason", saved.afi["devices"]["2"])
        self.assertEqual(sum(path.endswith("/observations") for path, _ in self.requests), 1)
        txt = Path(saved.report_path).read_text()
        self.assertNotIn("Cisco Support", txt)
        self.assertIn("cisco-eox", txt)

    def test_background_worker_cannot_block_run_or_change_history(self):
        from threading import Event
        release = Event()
        started = Event()

        def wait_for_worker():
            started.set()
            if not release.wait(5):
                raise TimeoutError()
            return self.serve()

        self.reply.side_effect = wait_for_worker
        try:
            run = self.launch("tenants/9/runs")
            self.assertTrue(started.wait(2))
            self.assertEqual(run["status"], "COMPLETED")
            self.assertEqual(run["afi"]["status"], "PENDING")
            result = Path(run["report_path"]).parent / "result.json"
            mtime = result.stat().st_mtime_ns
        finally:
            release.set()
        self.afi.pool.shutdown()
        self.assertEqual(result.stat().st_mtime_ns, mtime)
        self.assertEqual(json.loads(result.read_text())["afi"]["status"], "DONE")
