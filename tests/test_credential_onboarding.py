import unittest
from unittest.mock import patch

from atlas.api.schemas.credentials import CredentialOnboardingRequest
from atlas.api.errors import AtlasError
from atlas.api.routes.credentials import _plan_hash, _translate
from atlas.services.netbox import NetBoxPatchError
from atlas.services.credential_onboarding import (
    CredentialOnboardingInvalid,
    CredentialOnboardingService,
)
from atlas.services.errors import DependencyError


class FakeSecrets:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.writes = []

    def read_secret_with_metadata(self, path):
        if path not in self.values:
            raise DependencyError("secret_not_found")
        value, version = self.values[path]
        return dict(value), {"version": version}

    def read_secret_metadata(self, path):
        if path not in self.values:
            raise DependencyError("secret_not_found")
        _value, version = self.values[path]
        return {
            "current_version": version,
            "versions": {
                str(version): {"destroyed": False, "deletion_time": ""},
            },
        }

    def write_secret(self, path, data, *, cas):
        current = self.values.get(path)
        expected = 0 if current is None else current[1]
        if cas != expected:
            raise DependencyError("unavailable")
        version = 1 if current is None else current[1] + 1
        self.values[path] = (dict(data), version)
        self.writes.append((path, dict(data), cas))


class FakeNetBox:
    def __init__(self):
        self.device = {
            "id": 7,
            "name": "forti-mt-2",
            "status": {"value": "active"},
            "tenant": {"id": 3, "name": "Acme", "slug": "acme"},
            "site": {"id": 4, "name": "Bratislava", "slug": "bratislava"},
            "device_type": {
                "manufacturer": {"name": "Fortinet", "slug": "fortinet"},
            },
            "platform": None,
            "custom_fields": {"site_note": "preserve"},
        }
        self.devices = {7: self.device}
        self.platforms = [{"id": 12, "slug": "fortios", "name": "FortiOS"}]
        self.services = []
        self.posts = []
        self.patches = []

    def get(self, endpoint):
        device_id = self.device_id_from_endpoint(endpoint)
        return self.devices[device_id]

    @staticmethod
    def device_id_from_endpoint(endpoint):
        prefix = "/api/dcim/devices/"
        if not endpoint.startswith(prefix) or not endpoint.endswith("/"):
            raise AssertionError(endpoint)
        return int(endpoint[len(prefix):-1])

    def get_all(self, endpoint, params=None):
        if endpoint == "/api/dcim/platforms/":
            return [item for item in self.platforms if item["slug"] == params["slug"]]
        if endpoint == "/api/dcim/devices/":
            return list(self.devices.values())
        raise AssertionError((endpoint, params))

    def get_device_services(self, device_id, name):
        if device_id not in self.devices or name != "fortios-api":
            raise AssertionError((device_id, name))
        return list(self.services if device_id == 7 else [])

    def post(self, endpoint, payload):
        if endpoint != "/api/ipam/services/":
            raise AssertionError(endpoint)
        service = {"id": 50, **payload}
        if payload["device"] == 7:
            self.services.append(service)
        self.posts.append((endpoint, payload))
        return service

    def patch(self, endpoint, payload):
        device = self.devices[self.device_id_from_endpoint(endpoint)]
        if "platform" in payload:
            device["platform"] = {"id": payload["platform"], "slug": "fortios"}
        device["custom_fields"].update(payload.get("custom_fields", {}))
        self.patches.append((endpoint, payload))
        return self.device


def api_request(**overrides):
    values = {
        "device_ids": [7],
        "platform": "fortios",
        "credential_profile": "forti-mt",
        "prophylaxis_enabled": True,
        "prophylaxis_auth": "api_token",
        "prophylaxis_api": {"api_token": "fixture-api-token"},
        "fortios_api_port": 444,
    }
    values.update(overrides)
    return CredentialOnboardingRequest(**values)


class CredentialOnboardingTests(unittest.TestCase):
    def setUp(self):
        self.netbox = FakeNetBox()
        self.secrets = FakeSecrets()
        self.service = CredentialOnboardingService(
            self.netbox, self.secrets, self.secrets
        )

    def f5_request(self):
        self.netbox.device.update({
            "device_type": {"manufacturer": {"name": "F5", "slug": "f5"}},
            "platform": {"id": 47, "slug": "f5-big-ip-tmos"},
            "custom_fields": {
                "atlas_collection_profile": "auto", "atlas_connection_id": "lab",
                "profylaxia_checks": ["identity"], "profylaxia_enabled": True,
                "oxidized_enabled": False, "monitoring_enabled": False,
            },
        })
        self.netbox.platforms = [self.netbox.device["platform"]]
        return CredentialOnboardingRequest(
            device_ids=[7], platform="f5-big-ip-tmos", credential_profile="lab",
            prophylaxis_enabled=True, prophylaxis_auth="ssh", profylaxia_checks=["identity"],
            prophylaxis_ssh={"username": "fixture-user", "password": "fixture-password"},
        )

    def test_netbox_47_verifies_f5_and_reuse_without_rewriting(self):
        body = self.f5_request()
        fields = self.netbox.device["custom_fields"]
        fields["profylaxia_checks"] = [{"value": "identity", "label": "Identity & inventory"}]
        fields["atlas_collection_profile"] = {"value": "auto", "label": "Automatic"}
        original_patch = self.netbox.patch

        def netbox_patch(endpoint, payload):
            result = original_patch(endpoint, payload)
            # NetBox 4.7 returns labeled choices even when PATCH sent strings.
            fields["profylaxia_checks"] = [{"value": "identity", "label": "Identity & inventory"}]
            return result

        with patch.object(self.netbox, "patch", side_effect=netbox_patch):
            result = self.service.apply(body, expected_plan=self.service.plan(body))
        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual([op["action"] for op in result["operations"]], ["UNCHANGED", "UNCHANGED"])
        self.assertEqual(self.netbox.patches[0][1], {"custom_fields": {"credential_profile": "lab"}})
        reuse = body.model_copy(update={"credential_mode": "reuse", "prophylaxis_ssh": None})
        with patch.object(self.secrets, "read_secret_with_metadata", side_effect=AssertionError):
            preview = self.service.plan(reuse)
            self.assertEqual([op["action"] for op in preview["operations"]], ["REUSE", "UNCHANGED"])
            self.service.apply(reuse, expected_plan=preview)
        self.assertEqual(len(self.secrets.writes), 1)
        self.assertEqual(len(self.netbox.patches), 1)

    def test_netbox_checks_compare_values_independently_of_order_and_labels(self):
        body = self.f5_request()
        fields = self.netbox.device["custom_fields"]
        fields.update(credential_profile="lab", profylaxia_checks=[
            {"value": "full_collection", "label": "Full collection"},
            {"value": "identity", "label": "Identity & inventory"},
        ])
        both = body.model_copy(update={"profylaxia_checks": ["identity", "full_collection"]})
        self.assertEqual(self.service.plan(both)["operations"][-1]["action"], "UNCHANGED")
        self.assertEqual(self.service.plan(body)["operations"][-1]["action"], "UPDATE")
        self.service.apply(body, expected_plan=self.service.plan(body))
        self.assertEqual(self.netbox.patches[0][1], {"custom_fields": {"profylaxia_checks": ["identity"]}})

    def test_unconfirmed_check_value_keeps_verification_failure(self):
        body = self.f5_request()
        fields = self.netbox.device["custom_fields"]
        fields.update(credential_profile="lab", profylaxia_checks=[
            {"value": "full_collection", "label": "Identity & inventory"},
        ])
        with patch.object(self.netbox, "patch", return_value={}):
            with self.assertRaises(AtlasError) as failed:
                _translate(lambda: self.service.apply(body, expected_plan=self.service.plan(body)),
                           operation_name="apply")
        self.assertEqual(failed.exception.code, "credential_onboarding_verify_failed")

    def test_partial_apply_replan_recovers_without_second_secret_write(self):
        body = self.f5_request()
        preview = self.service.plan(body)
        with patch.object(self.netbox, "patch", side_effect=NetBoxPatchError(400)):
            with self.assertRaises(AtlasError) as failed:
                _translate(lambda: self.service.apply(body, expected_plan=preview), operation_name="apply")
        self.assertEqual(failed.exception.status_code, 422)
        self.assertIn("NetBox returned HTTP 400", failed.exception.message)
        self.assertIn("OpenBao confirmed 1", failed.exception.message)
        self.assertNotIn("fixture", failed.exception.message)
        updated = self.service.plan(body)
        self.assertEqual([op["action"] for op in updated["operations"]], ["UNCHANGED", "UPDATE"])
        self.assertNotEqual(_plan_hash(body, updated, "key"), _plan_hash(body, preview, "key"))
        self.service.apply(body, expected_plan=updated)
        self.assertEqual(self.netbox.patches[0][1], {"custom_fields": {"credential_profile": "lab"}})
        self.assertEqual(self.netbox.device["custom_fields"]["atlas_connection_id"], "lab")
        self.service.apply(body, expected_plan=self.service.plan(body))
        self.assertEqual(len(self.netbox.patches), 1)
        self.assertEqual(len(self.secrets.writes), 1)

    def test_openbao_failure_does_not_assign_profile(self):
        body = self.f5_request()
        preview = self.service.plan(body)
        with patch.object(self.secrets, "write_secret", side_effect=DependencyError("unavailable")):
            with self.assertRaises(AtlasError) as failed:
                _translate(lambda: self.service.apply(body, expected_plan=preview), operation_name="apply")
        self.assertEqual(failed.exception.code, "credential_onboarding_openbao_write_failed")
        self.assertNotIn("fixture", failed.exception.message)
        self.assertFalse(self.netbox.patches)

    def test_unconfirmed_netbox_update_is_not_reported_as_applied(self):
        body = self.f5_request()
        preview = self.service.plan(body)
        with patch.object(self.netbox, "patch", return_value={}):
            with self.assertRaises(AtlasError) as failed:
                _translate(lambda: self.service.apply(body, expected_plan=preview), operation_name="apply")
        self.assertEqual(failed.exception.code, "credential_onboarding_verify_failed")

    def test_plan_is_secret_free_and_creates_exact_purpose_leaf(self):
        result = self.service.plan(api_request())

        self.assertTrue(result["apply_allowed"])
        self.assertIn(
            {
                "target": "openbao",
                "purpose": "prophylaxis",
                "path": "devices/credentials/fortinet/forti-mt/prophylaxis",
                "action": "CREATE",
                "version": 0,
                "blocked": False,
            },
            result["operations"],
        )
        self.assertNotIn("fixture-api-token", repr(result))

    def test_plan_fingerprint_is_keyed_and_changes_with_secret_value(self):
        first = api_request()
        second = api_request(prophylaxis_api={"api_token": "other-token"})

        self.assertNotEqual(
            _plan_hash(first, {"operations": []}, "operator-token-a"),
            _plan_hash(second, {"operations": []}, "operator-token-a"),
        )
        self.assertNotEqual(
            _plan_hash(first, {"operations": []}, "operator-token-a"),
            _plan_hash(first, {"operations": []}, "operator-token-b"),
        )
        self.assertNotIn("fixture-api-token", repr(first))

    def test_existing_different_secret_requires_explicit_replace(self):
        path = "devices/credentials/fortinet/forti-mt/prophylaxis"
        self.secrets.values[path] = ({"api_token": "old-token"}, 6)

        blocked = self.service.plan(api_request())
        replacement = self.service.plan(api_request(replace_existing=True))

        self.assertFalse(blocked["apply_allowed"])
        self.assertEqual(blocked["operations"][0]["action"], "CONFLICT")
        self.assertTrue(replacement["apply_allowed"])
        self.assertEqual(replacement["operations"][0]["action"], "UPDATE")

    def test_reuse_existing_profile_reads_only_metadata_and_updates_netbox(self):
        path = "devices/credentials/fortinet/forti-mt/prophylaxis"
        self.secrets.values[path] = ({"api_token": "existing-token"}, 4)
        request = api_request(
            credential_mode="reuse",
            prophylaxis_api=None,
            profylaxia_checks=["identity", "full_collection"],
        )

        preview = self.service.plan(request)
        result = self.service.apply(request, expected_plan=preview)

        self.assertTrue(preview["apply_allowed"])
        self.assertEqual(preview["operations"][0]["action"], "REUSE")
        self.assertEqual(preview["operations"][0]["version"], 4)
        self.assertEqual([], self.secrets.writes)
        self.assertEqual(result["status"], "APPLIED")
        fields = self.netbox.patches[0][1]["custom_fields"]
        self.assertEqual(fields["credential_profile"], "forti-mt")
        self.assertEqual(
            fields["profylaxia_checks"], ["identity", "full_collection"]
        )

    def test_ssh_is_blocked_when_fortios_api_service_selects_api(self):
        self.netbox.services = [{"id": 50, "name": "fortios-api", "protocol": {"value": "tcp"}, "ports": [444]}]
        request = api_request(
            prophylaxis_auth="ssh",
            prophylaxis_api=None,
            prophylaxis_ssh={"username": "reader", "password": "password"},
            fortios_api_port=None,
        )

        result = self.service.plan(request)

        self.assertFalse(result["apply_allowed"])
        self.assertEqual(result["operations"][1]["reason"], "fortios_api_service_selects_api_transport")

    def test_apply_uses_cas_creates_service_and_preserves_custom_fields(self):
        request = api_request()
        result = self.service.apply(
            request,
            expected_plan=self.service.plan(request),
        )

        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual(self.secrets.writes[0][2], 0)
        self.assertEqual(self.netbox.posts[0][1]["ports"], [444])
        fields = self.netbox.patches[0][1]["custom_fields"]
        self.assertNotIn("site_note", fields)
        self.assertEqual(self.netbox.device["custom_fields"]["site_note"], "preserve")
        self.assertEqual(fields["credential_profile"], "forti-mt")
        self.assertTrue(fields["profylaxia_enabled"])
        self.assertFalse(fields["oxidized_enabled"])

    def test_platform_manufacturer_mismatch_is_rejected(self):
        self.netbox.device["device_type"]["manufacturer"] = {
            "name": "Cisco", "slug": "cisco"
        }

        with self.assertRaisesRegex(
            CredentialOnboardingInvalid, "does not belong"
        ):
            self.service.plan(api_request())

    def test_batch_requires_one_manufacturer_and_plans_each_device(self):
        second = {
            **self.netbox.device,
            "id": 8,
            "name": "forti-mt-3",
            "custom_fields": {},
        }
        self.netbox.devices[8] = second

        result = self.service.plan(api_request(device_ids=[7, 8]))

        self.assertTrue(result["apply_allowed"])
        self.assertEqual([7, 8], [item["id"] for item in result["devices"]])
        device_operations = [
            item for item in result["operations"] if item.get("object") == "device"
        ]
        self.assertEqual([7, 8], [item["device"]["id"] for item in device_operations])

        second["device_type"] = {
            "manufacturer": {"name": "Cisco", "slug": "cisco"},
        }
        with self.assertRaisesRegex(CredentialOnboardingInvalid, "same manufacturer"):
            self.service.plan(api_request(device_ids=[7, 8]))

    def test_options_include_tenants_and_device_tenant(self):
        result = self.service.options()

        self.assertEqual(
            [{"id": 3, "name": "Acme", "slug": "acme"}],
            result["tenants"],
        )
        self.assertEqual(result["tenants"][0], result["devices"][0]["tenant"])

    def test_batch_requires_one_tenant(self):
        second = {
            **self.netbox.device,
            "id": 8,
            "name": "forti-other-customer",
            "tenant": {"id": 4, "name": "Other", "slug": "other"},
            "custom_fields": {},
        }
        self.netbox.devices[8] = second

        with self.assertRaisesRegex(CredentialOnboardingInvalid, "same tenant"):
            self.service.plan(api_request(device_ids=[7, 8]))

    def test_batch_rejects_device_without_tenant(self):
        self.netbox.device["tenant"] = None

        with self.assertRaisesRegex(CredentialOnboardingInvalid, "belong to a tenant"):
            self.service.plan(api_request())

    def test_shared_vendor_profile_preserves_each_device_platform(self):
        self.netbox.device.update({
            "device_type": {
                "manufacturer": {"name": "Cisco", "slug": "cisco"},
            },
            "platform": {"id": 21, "slug": "cisco-ios"},
        })
        second = {
            **self.netbox.device,
            "id": 8,
            "name": "access-1200",
            "platform": {"id": 22, "slug": "cisco-catalyst-1200"},
            "custom_fields": {},
        }
        self.netbox.devices[8] = second
        request = api_request(
            device_ids=[7, 8],
            platform=None,
            preserve_device_platforms=True,
            credential_profile="site-cisco",
            prophylaxis_auth="ssh",
            prophylaxis_api=None,
            prophylaxis_ssh={"username": "reader", "password": "password"},
            fortios_api_port=None,
        )

        preview = self.service.plan(request)
        result = self.service.apply(request, expected_plan=preview)

        self.assertTrue(preview["apply_allowed"])
        self.assertTrue(preview["preserve_device_platforms"])
        self.assertEqual(
            self.secrets.writes[0][0],
            "devices/credentials/cisco/site-cisco/prophylaxis",
        )
        self.assertEqual(
            [patch[1] for patch in self.netbox.patches],
            [
                {"custom_fields": {
                    "credential_profile": "site-cisco", "profylaxia_enabled": True,
                    "oxidized_enabled": False, "monitoring_enabled": False,
                }},
                {"custom_fields": self.netbox.devices[8]["custom_fields"]},
            ],
        )
        self.assertEqual(result["status"], "APPLIED")


if __name__ == "__main__":
    unittest.main()
