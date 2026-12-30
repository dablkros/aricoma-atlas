"""Conservative projection of existing Atlas identity evidence, without I/O."""

from datetime import datetime
import re
from typing import NamedTuple

from atlas.prophylaxis.afi import AfiError, Firmware
from atlas.prophylaxis.inventory import cisco_chassis, hostname_matches, model_matches, raw_identity
from atlas.prophylaxis.models import EvaluationOutcome
from atlas.prophylaxis.overview import overview
from atlas.prophylaxis.run_models import utc_now


PLATFORMS = {"cisco-ios-xe": "IOS-XE", "cisco-nxos": "NX-OS", "f5-big-ip-tmos": "BIG-IP"}


def require(ok, code="IDENTITY_UNVERIFIED"):
    if not ok:
        raise AfiError(code)


def verified_pid(report, device):
    inventory = report["outputs"].get("show inventory", {})
    if inventory.get("status") != "success" or inventory.get("truncated"):
        return None
    pid, serial = cisco_chassis(inventory.get("stdout") or "")
    if not pid or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", pid):
        return None
    pid = pid.upper()
    expected = str(device.get("serial") or "").strip().upper()
    if expected and expected != (serial or "").upper():
        return None
    kind = device.get("device_type")
    if not isinstance(kind, dict):
        return None
    model = str(kind.get("part_number") or kind.get("model") or "").strip().upper()
    return pid if model_matches(report["device"]["platform"], pid, model) else None


def cisco(platform, pid, version, text):
    require(pid and version)
    if platform == "NX-OS":
        require(not re.search(r"(?i)\baci\b|aci-n9000", text), "PLATFORM_UNVERIFIED")
        pattern = r"^[ \t]*NXOS:[ \t]*version[ \t]+([^\s,]+)"
        if re.search(r"(?i)\bNX-OS\b", text):
            pattern = pattern.replace("NXOS:", "(?:NXOS|system):")
    else:
        pattern = r"^Cisco IOS[ -]XE Software[^\n]*?\bVersion[ \t]+([^\s,]+)"
        require(len(re.findall(r"(?m)^[ *]*\d+[ \t]+\d+[ \t]+C\d+\S*[ \t]+\d+\.", text)) <= 1,
                "STACK_AMBIGUOUS")
    releases = re.findall(pattern, text, re.I | re.M)
    require(releases == [version], "VERSION_OR_PLATFORM_UNVERIFIED")
    return Firmware("Cisco", pid.upper(), platform, version)


class TenantLookup(NamedTuple):
    """Tenant CLI evidence permits catalog reads only."""
    key: Firmware
    measured: datetime


def tenant_platform(report):
    hardware = report["outputs"].get("show sys hardware", {})
    text = (hardware.get("stdout") or "").replace("\r", "")
    if not re.search(r"(?im)^[ \t]*Name[ \t]+BIG-IP[ \t]+Tenant\b", text):
        return None
    require(hardware.get("status") == "success" and not hardware.get("truncated"), "HARDWARE_INCOMPLETE")

    def values(body, field):
        return re.findall(rf"(?im)^[ \t]*{field}[ \t]+(.+?)[ \t]*$", body)

    sections = re.split(r"(?im)^[ \t]*(Hardware Version Information|Platform|System Information)[ \t]*$", text)
    hosts = []
    platforms = []
    for title, body in zip(sections[1::2], sections[2::2]):
        names = values(body, "Name")
        if title.lower() == "platform":
            platforms.extend(names)
        elif title.lower() == "hardware version information" and names == ["host_platform"]:
            hosts.append(body)
    require(platforms == ["BIG-IP Tenant"] and len(hosts) == 1, "PLATFORM_UNVERIFIED")
    codes = values(hosts[0], "Host platform name")
    require(values(hosts[0], "Type") == ["chassis"] and len(codes) == 1, "PLATFORM_UNVERIFIED")
    return codes[0]


def project_raw(report, device, checks):
    info = report["device"]
    platform = PLATFORMS[info["platform"]]
    require(info["netbox_id"] == device["id"] and info.get("device_type")
            and info["device_type"] == device["device_type"].get("model"))
    require(report["connection"]["status"] == "connected")
    command = "show sys version" if platform == "BIG-IP" else "show version"
    output = report["outputs"].get(command, {})
    require(output.get("status") == "success" and not output.get("truncated"), "VERSION_INCOMPLETE")
    measured = datetime.fromisoformat(output["finished_at"].replace("Z", "+00:00"))
    require(measured.utcoffset() is not None, "INVALID_TIME")
    facts, _ = overview(report)
    if platform == "BIG-IP" and (code := tenant_platform(report)):
        text = output["stdout"]
        require(re.findall(r"(?im)^[ \t]*Product[ \t]+(\S+)", text) == ["BIG-IP"], "PLATFORM_UNVERIFIED")
        version = facts.get("os_version")
        require(version and re.findall(r"(?im)^[ \t]*Version[ \t]+(\S+)", text) == [version],
                "VERSION_INCOMPLETE")
        return TenantLookup(Firmware("F5", "F5 " + code, platform, version), measured)
    require(all(row.evaluation == EvaluationOutcome.PASS for row in checks))
    identity = raw_identity(report)
    require(identity.serial_number and identity.model and not identity.conflicting_names)
    require(facts.get("os_version"), "VERSION_INCOMPLETE")
    if identity.hostname:
        require(hostname_matches(identity.hostname, info["hostname"]))
    version = facts.get("os_version")
    text = output["stdout"]
    if platform == "BIG-IP":
        # Chassis evidence AND an existing NetBox serial binding are needed.
        # Neither an inferred host nor a newly populated tenant serial is sufficient.
        require(identity.serial_number.casefold() == (device.get("serial") or "").strip().casefold(),
                "F5_PAIRING_UNVERIFIED")
        product = re.findall(r"(?im)^[ \t]*Product[ \t]+(\S+)", text)
        require(not product or product == ["BIG-IP"], "PLATFORM_UNVERIFIED")
        model = info["device_type"].upper().removeprefix("F5 ")
        require(identity.model.upper().removeprefix("F5 ") == model, "F5_PAIRING_UNVERIFIED")
        require(re.findall(r"(?im)^[ \t]*Version[ \t]+(\S+)", text) == [version], "VERSION_INCOMPLETE")
        key = Firmware("F5", "F5 " + model, platform, version)
    else:
        key = cisco(platform, verified_pid(report, device), version, text)
    return key, measured


def project_standard(platform, facts, raw, checks):
    require(raw.status == "ok" and not raw.context.get("truncated"))
    require(all(row.evaluation == EvaluationOutcome.PASS for row in checks))
    values = {row.check: row.values for row in checks}
    model = values.get("model_inventory")
    serial = values.get("serial_inventory")
    require(model and model.state == "matched" and serial and serial.state in {"matched", "populated"})
    pid, sn = cisco_chassis(raw.data.get("show_inventory", ""))
    require(pid and pid == facts.model and sn and sn == facts.serial_number)
    return cisco(PLATFORMS[platform], pid, facts.os_version, raw.data["show_version"]), utc_now()
