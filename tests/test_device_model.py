import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from atlas.device_credentials import (
    DeviceValidationError, credential_path, oxidized_reference,
    resolve_oxidized_device, validate_admin_secret, validate_snmp_secret,
)
from atlas.openbao_client import (
    OpenBaoAuthenticationError,
    OpenBaoClient,
    OpenBaoError,
    OpenBaoNotFound,
)
from atlas.platforms import (
    ROOT, default_platform, enrich_device_types, load_platform_config, provision_platforms,
)
from scripts import bootstrap_netbox, provision_baseline, provision_netbox


def device():
    return {"name": "SW-CORE-01", "platform": {"slug": "cisco-ios-xe"},
            "device_type": {"manufacturer": {"slug": "cisco"}},
            "primary_ip4": {"address": "10.10.10.1/32"},
            "custom_fields": {"oxidized_enabled": True, "credential_profile": "cisco-default"}}


class MemoryNetBox:
    """Remote-state fake: persist writes, record unexpected endpoint changes."""
    def __init__(self):
        self.tables = {endpoint: [] for endpoint in (
            "/api/dcim/platforms/", "/api/dcim/manufacturers/", "/api/dcim/device-types/",
            "/api/dcim/device-roles/",
            "/api/dcim/devices/",
            "/api/extras/custom-fields/", "/api/extras/custom-field-choice-sets/",
            *(spec["endpoint"] for spec in provision_netbox.COMPONENT_SPECS.values()))}
        self.writes = []
        self.next_id = 1

    def get_all(self, endpoint):
        return copy.deepcopy(self.tables[endpoint])

    def post(self, endpoint, payload):
        obj = copy.deepcopy(payload)
        obj["id"] = self.next_id
        self.next_id += 1
        if endpoint == "/api/dcim/device-types/":
            obj["manufacturer"] = next(m for m in self.tables["/api/dcim/manufacturers/"]
                                       if m["id"] == obj["manufacturer"])
        self.tables[endpoint].append(obj)
        self.writes.append(("POST", endpoint, payload))
        return copy.deepcopy(obj)

    def bulk_post(self, endpoint, payloads, *args):
        return [self.post(endpoint, p) for p in payloads]

    def patch(self, endpoint, payload):
        prefix, pk, _ = endpoint.rsplit("/", 2)
        obj = next(o for o in self.tables[prefix + "/"] if o["id"] == int(pk))
        update = copy.deepcopy(payload)
        custom_fields = update.pop("custom_fields", None)
        obj.update(update)
        if custom_fields is not None:
            obj.setdefault("custom_fields", {}).update(custom_fields)
        self.writes.append(("PATCH", endpoint, payload))
        return copy.deepcopy(obj)

    def delete(self, endpoint):
        prefix, pk, _ = endpoint.rsplit("/", 2)
        table = self.tables[prefix + "/"]
        table[:] = [obj for obj in table if obj["id"] != int(pk)]
        self.writes.append(("DELETE", endpoint, None))


def item(slug="cisco-c9500-48y4c", model="Catalyst 9500-48Y4C", manufacturer="Cisco"):
    return {"file": Path("fixture.yaml"), "manufacturer": manufacturer, "model": model, "data": {
        "manufacturer": manufacturer, "slug": slug, "model": model}}


class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.config = load_platform_config()

    def test_actual_catalog_names_and_conservative_exclusions(self):
        for vendor, slug, model, expected in [
            ("Cisco", "cisco-c9200l-24t-4g-e", "C9200L-24T-4G-E", "cisco-ios-xe"),
            ("Cisco", "cisco-c9500-48y4c", "Catalyst 9500-48Y4C", "cisco-ios-xe"),
            ("Cisco", "cisco-catalyst-3850-48pt-12-mgig-plus-36-gig-upoe", "CATALYST 3850 48PT 12 MGIG+36 GIG UPOE", "cisco-ios-xe"),
            ("Cisco", "cisco-ws-c2960x-24ts-ll", "WS-C2960X-24TS-LL", "cisco-ios"),
            ("Cisco", "cisco-cbs220-24t-4g", "CBS220-24T-4G", "cisco-cbs"),
            ("Cisco", "cisco-cbs250-24t-4g", "CBS250-24T-4G", "cisco-cbs250-350"),
            ("Cisco", "cisco-cbs350-12xt", "CBS350-12XT", "cisco-cbs250-350"),
            ("Cisco", "cisco-cbs350-48t-4g", "CBS350-48T-4G", "cisco-cbs250-350"),
            ("Cisco", "cisco-c1200-24t-4x", "Catalyst C1200-24T-4X", "cisco-catalyst-1200"),
            ("Cisco", "cisco-c1300-48fp-4x", "Catalyst 1300-48FP-4X", "cisco-catalyst-1300"),
            ("Cisco", "cisco-c1300x-24p-4x", "Catalyst C1300X-24P-4X", "cisco-catalyst-1300"),
            ("Fortinet", "fortinet-fg-60f", "FortiGate 60F", "fortios"),
            ("Fortinet", "fortinet-fap-231f", "FortiAP 231F", "fortiap"),
            ("Fortinet", "fortinet-faz-810g", "FortiAnalyzer 810G", "fortianalyzer"),
            ("Juniper", "juniper-ex2300-24t", "EX2300-24T", "junos"),
            ("Juniper", "juniper-qfx5120-48y", "QFX5120-48Y", "junos"),
            ("Juniper", "juniper-mx204", "MX204", "junos"),
            ("Juniper", "juniper-qfx5130-48c", "QFX5130-48C", None),
            ("Sophos", "sophos-xg-135w", "XG 135w", "sophos-sfos"),
            ("Sophos", "sophos-xgs-4300", "XGS 4300", "sophos-sfos"),
            ("Sophos", "sophos-ap6-420e", "AP6 420E", "sophos-ap"),
            ("Sophos", "sophos-apx530", "APX530", "sophos-ap"),
            ("Sophos", "sophos-sd-red-60", "SD-RED 60", "sophos-red"),
            ("HPE", "hpe-aruba-6300f-48g-4sfp56", "Aruba 6300F-48G-4SFP56", "aruba-aos-cx"),
            ("HPE", "hpe-aruba-8400", "Aruba 8400", "aruba-aos-cx"),
            ("HPE", "hpe-aruba-2930f-48g-4sfpp", "Aruba 2930F-48G-4SFP+", "aruba-aos-switch"),
            ("HPE", "hpe-aruba-5406r-zl2", "Aruba 5406R zl2", "aruba-aos-switch"),
            ("HPE", "hpe-aruba-1930-48g", "Aruba 1930 48G", None),
            ("HPE", "hpe-aruba-ap-635", "Aruba AP-635", None),
            ("HPE", "hpe-a5500-48g-4sfp-hi", "A5500-48G-4SFP HI", None),
            ("Check Point", "check-point-sg9200", "SG9200", "checkpoint-gaia"),
            ("Check Point", "check-point-mho-175", "MHO-175", "checkpoint-gaia"),
            ("Check Point", "check-point-smart-1-6000-xl", "Smart-1 6000-XL", "checkpoint-gaia"),
            ("Check Point", "check-point-sg1595r", "SG1595R", "checkpoint-gaia-embedded"),
            ("Check Point", "check-point-sg2580", "SG2580", "checkpoint-gaia-embedded"),
            ("Check Point", "check-point-sg1430", "SG1430", None),
            ("Check Point", "check-point-cpap-sbte2000x", "SandBlast TE2000X", None),
            ("Fortinet", "fortinet-fpm-7620f", "FortiGate Module 7620F", None),
            ("Cisco", "cisco-n9k-unknown", "N9K-unknown", None),
            ("Cisco", "cisco-n9k-c93360yc-fx2", "Nexus 93360YC-FX2", None),
            ("Cisco", "unknown", "unknown", None),
        ]:
            with self.subTest(model=model):
                self.assertEqual(default_platform({"manufacturer": vendor, "slug": slug, "model": model}, self.config), expected)

    def test_conflicting_rules_fail(self):
        self.config["platform_mappings"]["Cisco"].append({"slugs": ["cisco-c9500-*"], "platform": "cisco-ios"})
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            default_platform(item()["data"], self.config)

    def test_mapping_is_tied_to_deployed_image(self):
        deployment = yaml.safe_load((ROOT / "deployment/oxidized.yaml").read_text())
        self.assertEqual(deployment["oxidized"]["docker_image"], self.config["oxidized"]["image"])
        self.assertEqual(self.config["oxidized_platform_mapping"]["cisco-cbs"]["model"], "ciscosmb")
        self.assertEqual(self.config["oxidized_platform_mapping"]["cisco-cbs250-350"]["model"], "ciscosmb")
        self.assertEqual(self.config["oxidized_platform_mapping"]["cisco-catalyst-1200"]["model"], "ciscosmb")
        self.assertEqual(self.config["oxidized_platform_mapping"]["cisco-catalyst-1300"]["model"], "ciscosmb")
        for platform in (
            "cisco-ios-xr", "cisco-aci", "cisco-ftd", "cisco-fxos",
            "cisco-aireos", "cisco-viptela",
        ):
            self.assertNotIn(platform, self.config["oxidized_platform_mapping"])
        self.assertEqual(self.config["oxidized_platform_mapping"]["fortios"]["model"], "fortigate")
        self.assertEqual(self.config["oxidized_platform_mapping"]["aruba-aos-cx"]["model"], "aoscx")
        self.assertEqual(self.config["oxidized_platform_mapping"]["aruba-aos-switch"]["model"], "procurve")
        d = device()
        d["platform"]["slug"] = "cisco-nxos"
        self.assertEqual(oxidized_reference(d).model, "nxos")

    def test_complete_provisioning_twice_and_dry_run(self):
        client = MemoryNetBox()
        with redirect_stdout(io.StringIO()):
            provision_netbox.provision(client, [item()], False, 200, False)
            self.assertEqual(client.writes, [])
            provision_netbox.provision(client, [item()], True, 200, False)
            writes = copy.deepcopy(client.writes)
            provision_netbox.provision(client, [item()], True, 200, False)
            self.assertEqual(client.writes, writes)
        types = client.tables["/api/dcim/device-types/"]
        xe = next(p for p in client.tables["/api/dcim/platforms/"] if p["slug"] == "cisco-ios-xe")
        self.assertEqual(types[0]["default_platform"], xe["id"])
        self.assertFalse(any("/devices/" in entry[1] for entry in client.writes))

    def test_check_point_platforms_provision_idempotently(self):
        client = MemoryNetBox()
        items = [
            item("check-point-sg9200", "SG9200", "Check Point"),
            item("check-point-sg2580", "SG2580", "Check Point"),
        ]
        with redirect_stdout(io.StringIO()):
            provision_netbox.provision(client, items, True, 200, False)
            writes = copy.deepcopy(client.writes)
            provision_netbox.provision(client, items, True, 200, False)
        self.assertEqual(client.writes, writes)
        manufacturer = next(
            obj for obj in client.tables["/api/dcim/manufacturers/"]
            if obj["name"] == "Check Point"
        )
        platforms = {
            obj["slug"]: obj for obj in client.tables["/api/dcim/platforms/"]
        }
        self.assertEqual(
            platforms["checkpoint-gaia"]["manufacturer"], manufacturer["id"]
        )
        self.assertEqual(
            platforms["checkpoint-gaia-embedded"]["manufacturer"],
            manufacturer["id"],
        )
        defaults = {
            obj["model"]: obj["default_platform"]
            for obj in client.tables["/api/dcim/device-types/"]
        }
        self.assertEqual(defaults["SG9200"], platforms["checkpoint-gaia"]["id"])
        self.assertEqual(
            defaults["SG2580"],
            platforms["checkpoint-gaia-embedded"]["id"],
        )
        self.assertFalse(any("/devices/" in entry[1] for entry in client.writes))

    def test_existing_type_enriched_then_unmapped_cleared_without_other_edits(self):
        client = MemoryNetBox()
        with redirect_stdout(io.StringIO()):
            manufacturers = provision_netbox.provision_manufacturers(client, [item()], True, False)
            c = copy.deepcopy(self.config)
            c["platforms"] = {k: v for k, v in c["platforms"].items() if v["manufacturer"] == "Cisco"}
            platforms = provision_platforms(client, manufacturers, c, True)
            obj = client.post("/api/dcim/device-types/", {"manufacturer": manufacturers["Cisco"]["id"],
                              "model": item()["model"], "description": "operator text", "default_platform": None})
            index = {("Cisco", obj["model"]): obj}
            self.assertEqual(enrich_device_types(client, [item()], index, platforms, c, False), 1)
            self.assertIsNone(client.tables["/api/dcim/device-types/"][0]["default_platform"])
            enrich_device_types(client, [item()], index, platforms, c, True)
            index = provision_netbox.load_device_type_index(client)
            self.assertEqual(enrich_device_types(client, [item()], index, platforms, c, True), 0)
            c["platform_mappings"]["Cisco"] = []
            enrich_device_types(client, [item()], index, platforms, c, True)
        stored = client.tables["/api/dcim/device-types/"][0]
        self.assertIsNone(stored["default_platform"])
        self.assertEqual(stored["description"], "operator text")
        self.assertTrue(all(set(w[2]) == {"default_platform"} for w in client.writes if w[0] == "PATCH"))

    def test_platform_manufacturer_conflict_is_fatal(self):
        client = MemoryNetBox()
        client.tables["/api/dcim/platforms/"] = [{"id": 1, "slug": "cisco-ios", "manufacturer": {"id": 99}}]
        with self.assertRaisesRegex(ValueError, "manufacturer conflict"), redirect_stdout(io.StringIO()):
            provision_platforms(client, {"Cisco": {"id": 2}}, self.config, True)

    def test_device_role_baseline_is_created_once(self):
        client = MemoryNetBox()
        roles = provision_baseline.load_device_roles()
        provision_baseline.validate_device_roles(roles)
        with redirect_stdout(io.StringIO()):
            first = provision_baseline.provision_device_roles(client, roles, True)
            second = provision_baseline.provision_device_roles(client, roles, True)
        self.assertEqual(first["created"], len(roles))
        self.assertEqual(second["created"], 0)
        self.assertEqual(second["existing"], len(roles))
        self.assertEqual(
            {role["slug"] for role in client.tables["/api/dcim/device-roles/"]},
            {"network-device", "switch", "router", "firewall", "load-balancer", "management-appliance"},
        )

    def test_credential_custom_field_is_idempotent(self):
        client = MemoryNetBox()
        _, fields = provision_baseline.load_baseline()
        desired = [f for f in fields if f["name"] == "credential_profile"]
        self.assertEqual(len(desired), 1)
        with redirect_stdout(io.StringIO()):
            first = provision_baseline.provision_custom_fields(client, desired, {}, True)
            second = provision_baseline.provision_custom_fields(client, desired, {}, True)
        self.assertEqual(first["created"], 1)
        self.assertEqual(second["created"], 0)
        self.assertEqual(second["drift"], 0)

    def test_atlas_collection_profile_baseline_is_generic_and_idempotent(self):
        client = MemoryNetBox()
        choice_sets, fields = provision_baseline.load_baseline()
        desired_choice_set = next(
            item for item in choice_sets
            if item["name"] == "Atlas collection profiles"
        )
        desired_field = next(
            item for item in fields
            if item["name"] == "atlas_collection_profile"
        )
        self.assertEqual("auto", desired_field["default"])
        self.assertEqual("Atlas collection profiles", desired_field["choice_set"])
        self.assertEqual(
            {
                "auto", "checkpoint-sms", "checkpoint-orchestrator",
                "checkpoint-security-group", "checkpoint-security-group-member",
                "checkpoint-gateway",
            },
            {value for value, _label in desired_choice_set["extra_choices"]},
        )
        with redirect_stdout(io.StringIO()):
            first_choices = provision_baseline.provision_choice_sets(
                client, [desired_choice_set], True,
            )
            second_choices = provision_baseline.provision_choice_sets(
                client, [desired_choice_set], True,
            )
            first_field = provision_baseline.provision_custom_fields(
                client, [desired_field], first_choices["objects"], True,
            )
            # NetBox serializes a custom-field choice_set as an object; the
            # in-memory transport otherwise preserves only the POST integer.
            stored_field = next(
                item for item in client.tables["/api/extras/custom-fields/"]
                if item["name"] == "atlas_collection_profile"
            )
            stored_field["choice_set"] = {
                "id": first_choices["objects"]["Atlas collection profiles"]["id"],
                "name": "Atlas collection profiles",
            }
            second_field = provision_baseline.provision_custom_fields(
                client, [desired_field], second_choices["objects"], True,
            )
        self.assertEqual(1, first_choices["created"])
        self.assertEqual(0, second_choices["created"])
        self.assertEqual(1, first_field["created"])
        self.assertEqual(0, second_field["created"])
        self.assertEqual(0, second_field["drift"])

    def test_clean_install_uses_only_vendor_neutral_monitoring_field(self):
        _choice_sets, fields = provision_baseline.load_baseline()
        names = {field["name"] for field in fields}

        self.assertIn("monitoring_enabled", names)
        self.assertNotIn("checkmk_enabled", names)

    def test_legacy_monitoring_values_migrate_and_rerun_is_idempotent(self):
        client = MemoryNetBox()
        legacy = client.post(
            "/api/extras/custom-fields/",
            {"name": "checkmk_enabled"},
        )
        client.tables["/api/dcim/devices/"] = [
            {
                "id": 100,
                "custom_fields": {
                    "checkmk_enabled": True,
                    "monitoring_enabled": False,
                    "credential_profile": "default",
                    "profylaxia_checks": [
                        {
                            "value": "cpu_utilization",
                            "label": "CPU utilization",
                        },
                    ],
                },
            },
            {
                "id": 101,
                "custom_fields": {
                    "checkmk_enabled": False,
                    "monitoring_enabled": True,
                },
            },
        ]
        _choice_sets, fields = provision_baseline.load_baseline()
        monitoring = [field for field in fields if field["name"] == "monitoring_enabled"]
        client.writes.clear()

        with redirect_stdout(io.StringIO()):
            first = provision_baseline.provision_custom_fields(
                client,
                monitoring,
                {},
                True,
            )
            writes = copy.deepcopy(client.writes)
            second = provision_baseline.provision_custom_fields(
                client,
                monitoring,
                {},
                True,
            )

        self.assertTrue(first["monitoring_migration"]["legacy_removed"])
        self.assertEqual(first["monitoring_migration"]["devices_updated"], 2)
        self.assertFalse(second["monitoring_migration"]["legacy_found"])
        self.assertEqual(client.writes, writes)
        self.assertEqual(
            [
                device["custom_fields"]["monitoring_enabled"]
                for device in client.tables["/api/dcim/devices/"]
            ],
            [True, False],
        )
        self.assertEqual(
            client.tables["/api/dcim/devices/"][0]["custom_fields"][
                "profylaxia_checks"
            ],
            [
                {
                    "value": "cpu_utilization",
                    "label": "CPU utilization",
                },
            ],
        )
        self.assertEqual(
            [write[2] for write in writes if "/api/dcim/devices/" in write[1]],
            [
                {"custom_fields": {"monitoring_enabled": True}},
                {"custom_fields": {"monitoring_enabled": False}},
            ],
        )
        self.assertNotIn(
            legacy,
            client.tables["/api/extras/custom-fields/"],
        )

    def test_exact_legacy_prophylaxis_choices_are_migrated_idempotently(self):
        client = MemoryNetBox()
        desired_choice_sets, _ = provision_baseline.load_baseline()
        desired = next(
            choice_set
            for choice_set in desired_choice_sets
            if choice_set["name"] == "Profylaxia checks"
        )
        legacy = copy.deepcopy(desired)
        legacy["extra_choices"] = copy.deepcopy(
            provision_baseline.LEGACY_PROPHYLAXIS_CHOICES
        )
        client.post(
            "/api/extras/custom-field-choice-sets/",
            legacy,
        )
        client.writes.clear()

        with redirect_stdout(io.StringIO()):
            first = provision_baseline.provision_choice_sets(
                client,
                [desired],
                True,
            )
            writes = copy.deepcopy(client.writes)
            second = provision_baseline.provision_choice_sets(
                client,
                [desired],
                True,
            )

        self.assertEqual(first["migrated"], 1)
        self.assertEqual(first["drift"], 0)
        self.assertEqual(second["migrated"], 0)
        self.assertEqual(second["drift"], 0)
        self.assertEqual(client.writes, writes)
        self.assertEqual(
            client.tables[
                "/api/extras/custom-field-choice-sets/"
            ][0]["extra_choices"],
            desired["extra_choices"],
        )

    def test_customized_prophylaxis_choices_remain_protected_drift(self):
        client = MemoryNetBox()
        desired_choice_sets, _ = provision_baseline.load_baseline()
        desired = next(
            choice_set
            for choice_set in desired_choice_sets
            if choice_set["name"] == "Profylaxia checks"
        )
        customized = copy.deepcopy(desired)
        customized["extra_choices"] = [
            *copy.deepcopy(
                provision_baseline.LEGACY_PROPHYLAXIS_CHOICES
            ),
            ["customer_check", "Customer check"],
        ]
        client.post(
            "/api/extras/custom-field-choice-sets/",
            customized,
        )
        client.writes.clear()

        with redirect_stdout(io.StringIO()):
            summary = provision_baseline.provision_choice_sets(
                client,
                [desired],
                True,
            )

        self.assertEqual(summary["migrated"], 0)
        self.assertEqual(summary["drift"], 1)
        self.assertEqual(client.writes, [])

    def test_previous_device_facts_label_is_migrated_idempotently(self):
        client = MemoryNetBox()
        desired_choice_sets, _ = provision_baseline.load_baseline()
        desired = next(
            choice_set
            for choice_set in desired_choice_sets
            if choice_set["name"] == "Profylaxia checks"
        )
        previous = copy.deepcopy(desired)
        previous["extra_choices"] = copy.deepcopy(
            provision_baseline.DEVICE_FACTS_V1_PROPHYLAXIS_CHOICES
        )
        client.post("/api/extras/custom-field-choice-sets/", previous)
        client.writes.clear()

        with redirect_stdout(io.StringIO()):
            first = provision_baseline.provision_choice_sets(
                client, [desired], True
            )
            writes = copy.deepcopy(client.writes)
            second = provision_baseline.provision_choice_sets(
                client, [desired], True
            )

        self.assertEqual(first["migrated"], 1)
        self.assertEqual(first["drift"], 0)
        self.assertEqual(second["migrated"], 0)
        self.assertEqual(second["drift"], 0)
        self.assertEqual(client.writes, writes)
        self.assertEqual(
            client.tables["/api/extras/custom-field-choice-sets/"][0][
                "extra_choices"
            ],
            desired["extra_choices"],
        )

    def test_individual_check_choice_set_migrates_to_groups(self):
        client = MemoryNetBox()
        desired_choice_sets, _ = provision_baseline.load_baseline()
        desired = next(
            choice_set
            for choice_set in desired_choice_sets
            if choice_set["name"] == "Profylaxia checks"
        )
        previous = copy.deepcopy(desired)
        previous["description"] = "options for profylaxia"
        previous["extra_choices"] = copy.deepcopy(
            provision_baseline.STABLE_ID_PROPHYLAXIS_CHOICES
        )
        client.post("/api/extras/custom-field-choice-sets/", previous)
        client.writes.clear()

        with redirect_stdout(io.StringIO()):
            summary = provision_baseline.provision_choice_sets(
                client, [desired], True
            )

        self.assertEqual(summary["migrated"], 1)
        self.assertEqual(summary["drift"], 0)
        self.assertEqual(
            client.tables["/api/extras/custom-field-choice-sets/"][0][
                "extra_choices"
            ],
            provision_baseline.GROUPED_PROPHYLAXIS_CHOICES,
        )

    def test_referenced_choices_are_remapped_before_removal(self):
        client = MemoryNetBox()
        desired_choice_sets, _ = provision_baseline.load_baseline()
        desired = next(
            choice_set
            for choice_set in desired_choice_sets
            if choice_set["name"] == "Profylaxia checks"
        )
        previous = copy.deepcopy(desired)
        previous["description"] = "options for profylaxia"
        previous["extra_choices"] = copy.deepcopy(
            provision_baseline.STABLE_ID_PROPHYLAXIS_CHOICES
        )
        choice_set = client.post(
            "/api/extras/custom-field-choice-sets/", previous
        )
        device = client.post(
            "/api/dcim/devices/",
            {
                "custom_fields": {
                    "profylaxia_checks": [
                        {"value": "uptime", "label": "Uptime"},
                        {
                            "value": "cpu_utilization",
                            "label": "CPU utilization",
                        },
                        {
                            "value": "interface errors",
                            "label": "interface errors",
                        },
                        {"value": "Routing table", "label": "Routing table"},
                    ],
                },
            },
        )
        client.writes.clear()

        with redirect_stdout(io.StringIO()):
            first = provision_baseline.provision_choice_sets(
                client, [desired], True
            )
            writes = copy.deepcopy(client.writes)
            second = provision_baseline.provision_choice_sets(
                client, [desired], True
            )

        self.assertEqual(first["migrated"], 1)
        self.assertEqual(first["migrated_device_values"], 1)
        self.assertEqual(second["migrated_device_values"], 0)
        self.assertEqual(client.writes, writes)
        self.assertEqual(
            client.tables["/api/dcim/devices/"][0]["custom_fields"][
                "profylaxia_checks"
            ],
            ["identity", "full_collection"],
        )
        self.assertEqual(
            writes[0],
            (
                "PATCH",
                f"/api/extras/custom-field-choice-sets/{choice_set['id']}/",
                {
                    "description": desired["description"],
                    "extra_choices": (
                        provision_baseline.transitional_prophylaxis_choices(
                            provision_baseline.STABLE_ID_PROPHYLAXIS_CHOICES
                        )
                    ),
                },
            ),
        )
        self.assertEqual(
            writes[1],
            (
                "PATCH",
                f"/api/dcim/devices/{device['id']}/",
                {
                    "custom_fields": {
                        "profylaxia_checks": [
                            "identity",
                            "full_collection",
                        ],
                    },
                },
            ),
        )
        self.assertEqual(
            writes[2][2]["extra_choices"],
            provision_baseline.GROUPED_PROPHYLAXIS_CHOICES,
        )

    def test_interrupted_group_migration_resumes_from_transitional_choices(self):
        client = MemoryNetBox()
        desired_choice_sets, _ = provision_baseline.load_baseline()
        desired = next(
            choice_set
            for choice_set in desired_choice_sets
            if choice_set["name"] == "Profylaxia checks"
        )
        transitional = copy.deepcopy(desired)
        transitional["extra_choices"] = (
            provision_baseline.transitional_prophylaxis_choices(
                provision_baseline.STABLE_ID_PROPHYLAXIS_CHOICES
            )
        )
        client.post("/api/extras/custom-field-choice-sets/", transitional)
        device = client.post(
            "/api/dcim/devices/",
            {
                "custom_fields": {
                    "profylaxia_checks": ["cpu_utilization"],
                },
            },
        )
        client.writes.clear()

        with redirect_stdout(io.StringIO()):
            summary = provision_baseline.provision_choice_sets(
                client, [desired], True
            )

        self.assertEqual(summary["migrated"], 1)
        self.assertEqual(summary["migrated_device_values"], 1)
        self.assertEqual(
            client.tables["/api/dcim/devices/"][0]["custom_fields"][
                "profylaxia_checks"
            ],
            ["full_collection"],
        )
        self.assertEqual(
            client.writes[0],
            (
                "PATCH",
                f"/api/dcim/devices/{device['id']}/",
                {"custom_fields": {"profylaxia_checks": ["full_collection"]}},
            ),
        )
        self.assertEqual(
            client.writes[1][2]["extra_choices"],
            provision_baseline.GROUPED_PROPHYLAXIS_CHOICES,
        )

    def test_upgrade_fixture_selections_migrate_to_expected_groups(self):
        client = MemoryNetBox()
        desired_choice_sets, _ = provision_baseline.load_baseline()
        desired = next(
            choice_set
            for choice_set in desired_choice_sets
            if choice_set["name"] == "Profylaxia checks"
        )
        previous = copy.deepcopy(desired)
        previous["extra_choices"] = copy.deepcopy(
            provision_baseline.STABLE_ID_PROPHYLAXIS_CHOICES
        )
        client.post("/api/extras/custom-field-choice-sets/", previous)
        client.post(
            "/api/dcim/devices/",
            {
                "custom_fields": {
                    "profylaxia_checks": [
                        "cpu_utilization",
                        "os_version",
                    ],
                },
            },
        )

        with redirect_stdout(io.StringIO()):
            summary = provision_baseline.provision_choice_sets(
                client, [desired], True
            )

        self.assertEqual(summary["migrated_device_values"], 1)
        self.assertEqual(
            client.tables["/api/dcim/devices/"][0]["custom_fields"][
                "profylaxia_checks"
            ],
            ["identity", "full_collection"],
        )

    def test_stale_mapping_invalidates_cached_build(self):
        manifest = bootstrap_netbox.load_manifest()
        with tempfile.TemporaryDirectory() as directory:
            build = Path(directory)
            (build / "Cisco").mkdir()
            (build / "Cisco/a.yaml").write_text("{}")
            report = {"total": 1, "catalog": manifest["catalog"], "upstream_commit": manifest["upstream"]["commit"],
                      "vendors": {v: {"patterns": p} for v, p in bootstrap_netbox.expected_vendor_patterns(manifest).items()},
                      "platform_mapping_sha256": "outdated",
                      "local_device_types_sha256": bootstrap_netbox.local_device_types_digest()}
            with patch.object(bootstrap_netbox, "DEVICE_TYPE_BUILD", build), \
                 patch.object(bootstrap_netbox, "load_catalog_report", return_value=report), \
                 patch.object(bootstrap_netbox, "get_upstream_origin", return_value=manifest["upstream"]["repository"]):
                current, reasons = bootstrap_netbox.catalog_status(manifest)
            self.assertFalse(current)
            self.assertIn("platform mapping changed or enrichment is missing", reasons)

    def test_local_cbs350_12xt_definition_is_conservative(self):
        path = ROOT / "catalog/device-types/Cisco/CBS350-12XT.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))

        self.assertEqual(data["model"], "CBS350-12XT")
        self.assertEqual(data["slug"], "cisco-cbs350-12xt")
        self.assertEqual(
            default_platform(data, self.config),
            "cisco-cbs250-350",
        )
        physical = [
            interface
            for interface in data["interfaces"]
            if interface["type"] == "10gbase-t"
        ]
        self.assertEqual(len(physical), 12)
        self.assertEqual(
            [
                interface["name"]
                for interface in data["interfaces"]
                if interface.get("mgmt_only")
            ],
            ["OOB"],
        )

    def test_local_device_type_change_invalidates_cached_build(self):
        manifest = bootstrap_netbox.load_manifest()
        with tempfile.TemporaryDirectory() as directory:
            build = Path(directory)
            (build / "Cisco").mkdir()
            (build / "Cisco/a.yaml").write_text("{}")
            report = {
                "total": 1,
                "catalog": manifest["catalog"],
                "upstream_commit": manifest["upstream"]["commit"],
                "vendors": {
                    vendor: {"patterns": patterns}
                    for vendor, patterns in (
                        bootstrap_netbox.expected_vendor_patterns(
                            manifest
                        ).items()
                    )
                },
                "platform_mapping_sha256": bootstrap_netbox.mapping_digest(),
                "local_device_types_sha256": "outdated",
            }
            with patch.object(
                bootstrap_netbox,
                "DEVICE_TYPE_BUILD",
                build,
            ), patch.object(
                bootstrap_netbox,
                "load_catalog_report",
                return_value=report,
            ), patch.object(
                bootstrap_netbox,
                "get_upstream_origin",
                return_value=manifest["upstream"]["repository"],
            ):
                current, reasons = bootstrap_netbox.catalog_status(manifest)

            self.assertFalse(current)
            self.assertIn("local Device Type definitions changed", reasons)


class CredentialTests(unittest.TestCase):
    def test_reference_and_hostname_rename(self):
        d = device()
        ref = oxidized_reference(d)
        self.assertEqual(ref.path, "devices/credentials/cisco/cisco-default/oxidized")
        self.assertEqual(ref.model, "ios")
        self.assertEqual(ref.address, "10.10.10.1")
        d["name"] = "renamed"
        self.assertEqual(oxidized_reference(d).path, ref.path)

    def test_no_fallbacks(self):
        for field, value, message in [
            ("platform", None, "Missing NetBox platform"),
            ("platform", {"slug": "unknown"}, "No Oxidized mapping"),
            ("custom_fields", {"oxidized_enabled": True}, "Missing credential_profile"),
            ("device_type", {}, "Missing manufacturer"),
            ("primary_ip4", None, "Missing or invalid primary IP"),
            ("name", None, "Missing device name"),
        ]:
            with self.subTest(field=field, value=value):
                d = device(); d[field] = value
                client = Mock()
                with self.assertRaisesRegex(DeviceValidationError, message):
                    resolve_oxidized_device(d, client, "fixture")
                client.kv_read.assert_not_called()

    def test_malformed_nested_fields_are_explicit_device_errors(self):
        cases = (
            ("platform", "cisco-ios-xe", "missing_platform"),
            ("device_type", "cisco", "missing_manufacturer"),
            ("primary_ip4", "10.10.10.1/32", "missing_primary_ip"),
        )
        for field, value, code in cases:
            with self.subTest(field=field):
                d = device()
                d[field] = value
                client = Mock()
                with self.assertRaises(DeviceValidationError) as raised:
                    resolve_oxidized_device(d, client, "fixture")
                self.assertEqual(raised.exception.code, code)
                client.kv_read.assert_not_called()

    def test_supported_platforms_and_ipv6_are_resolved_without_guessing(self):
        cases = (
            ("cisco-ios-xe", "cisco", "ios"),
            ("fortios", "fortinet", "fortigate"),
            ("junos", "juniper", "junos"),
            ("aruba-aos-cx", "hpe", "aoscx"),
            ("aruba-aos-switch", "hpe", "procurve"),
            ("checkpoint-gaia", "check-point", "gaiaos"),
        )
        for platform, vendor, model in cases:
            with self.subTest(platform=platform):
                d = device()
                d["platform"] = {"slug": platform}
                d["device_type"]["manufacturer"]["slug"] = vendor
                d["primary_ip4"] = None
                d["primary_ip6"] = {"address": "2001:db8::10/64"}
                client = Mock()
                client.kv_read.return_value = {
                    "username": "fixture-user",
                    "password": "fixture-password",
                }

                resolved = resolve_oxidized_device(d, client, "fixture-token")

                self.assertEqual(resolved.reference.model, model)
                self.assertEqual(resolved.reference.address, "2001:db8::10")

    def test_checkpoint_gaia_embedded_remains_unmapped(self):
        d = device()
        d["platform"] = {"slug": "checkpoint-gaia-embedded"}
        d["device_type"]["manufacturer"]["slug"] = "check-point"
        client = Mock()

        with self.assertRaises(DeviceValidationError) as raised:
            resolve_oxidized_device(d, client, "fixture-token")

        self.assertEqual(raised.exception.code, "unsupported_platform")
        client.kv_read.assert_not_called()

    def test_disabled_devices_do_not_read_secrets(self):
        for enabled in (False, None, "true", 1):
            d = device(); d["custom_fields"]["oxidized_enabled"] = enabled
            client = Mock()
            self.assertIsNone(resolve_oxidized_device(d, client, "fixture"))
            client.kv_read.assert_not_called()

    def test_paths_reject_traversal_and_preserve_profile_case(self):
        self.assertEqual(credential_path("cisco", "SW-CORE-01"), "devices/credentials/cisco/SW-CORE-01/admin")
        for bad in ("../other", "a/b", "a%2fb", "x?y", " x", "x\n", "", "..", "a\\b"):
            with self.subTest(value=bad), self.assertRaises(DeviceValidationError):
                credential_path("cisco", bad)
        with self.assertRaises(DeviceValidationError):
            credential_path("Cisco Systems, Inc.", "profile")
        self.assertEqual(
            credential_path("cisco", "profile", "oxidized"),
            "devices/credentials/cisco/profile/oxidized",
        )
        with self.assertRaises(DeviceValidationError):
            credential_path("cisco", "profile", "unknown")

    def test_secret_resolution_no_secret_repr_and_optional_enable(self):
        client = Mock()
        client.kv_read.return_value = {"username": "fixture-user", "password": "fixture-secret"}
        resolved = resolve_oxidized_device(device(), client, "fixture-token")
        self.assertNotIn("fixture-secret", repr(resolved))
        self.assertNotIn("fixture-user", repr(resolved))
        self.assertNotIn("enable_password", resolved.credentials)
        client.kv_read.assert_called_once_with("fixture-token", "devices/credentials/cisco/cisco-default/oxidized", mount="atlas")
        client.kv_read.return_value["enable_password"] = "fixture-enable"
        self.assertEqual(resolve_oxidized_device(device(), client, "fixture-token").credentials["enable_password"], "fixture-enable")

    def test_admin_secret_accepts_optional_expert_password_without_repr(self):
        secret = {
            "username": "fixture-user", "password": "fixture-password",
            "expert_password": "fixture-expert",
        }
        validated = validate_admin_secret(secret)
        self.assertEqual("fixture-expert", validated["expert_password"])

    def test_missing_and_denied_secrets_are_distinct_and_redacted(self):
        for error, message in [(OpenBaoNotFound("sensitive-body"), "Credential profile not found"),
                               (OpenBaoError("sensitive-body"), "Unable to read credential profile")]:
            with self.subTest(error=type(error)):
                client = Mock(); client.kv_read.side_effect = error
                with self.assertRaisesRegex(DeviceValidationError, message) as raised:
                    resolve_oxidized_device(device(), client, "fixture")
                self.assertNotIn("sensitive-body", str(raised.exception))
                self.assertTrue(raised.exception.__suppress_context__)

    def test_invalid_admin_schema_is_redacted(self):
        for secret in (None, {}, {"username": "fixture-user"}, {"username": "u", "password": ""},
                       {"username": "u", "password": "sensitive-body", "enable_password": 42},
                       {"username": "u", "password": "sensitive-body", "expert_password": 42}):
            with self.subTest(secret=secret), self.assertRaisesRegex(DeviceValidationError, "Invalid admin credential schema"):
                validate_admin_secret(secret)

    def test_snmp_contract(self):
        for secret in ({"version": "2c", "community": "fixture-community"},
                       {"version": "3", "username": "fixture", "auth_protocol": "SHA256", "auth_password": "fixture-auth",
                        "privacy_protocol": "AES", "privacy_password": "fixture-privacy"}):
            self.assertEqual(validate_snmp_secret(secret), secret)
        for secret in ({}, {"version": "2c"}, {"version": "3", "username": "fixture"}, {"version": []}):
            with self.assertRaises(DeviceValidationError):
                validate_snmp_secret(secret)

    def test_openbao_http_errors_do_not_echo_response_or_token(self):
        for status, expected in (
            (404, OpenBaoNotFound),
            (403, OpenBaoAuthenticationError),
            (500, OpenBaoError),
        ):
            response = Mock(status_code=status, text="sensitive-body")
            with patch("atlas.openbao_client.requests.request", return_value=response):
                with self.assertRaises(expected) as raised:
                    OpenBaoClient().kv_read("sensitive-token", "devices/credentials/cisco/p/admin")
            self.assertNotIn("sensitive", str(raised.exception))
            self.assertEqual(raised.exception.status_code, status)
