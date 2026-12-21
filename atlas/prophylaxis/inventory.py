"""Identity evidence shared by raw and normalized inventory checks."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class InventoryIdentity:
    hostname: str | None
    model: str | None
    serial_number: str | None
    conflicting_names: bool = False


def valid_serial(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{1,49}", value):
        return None
    if value.casefold() in {"unknown", "none", "null", "n/a", "na", "notset", "undefined",
                            "unavailable", "default", "redacted", "tbd", "notavailable"}:
        return None
    if re.fullmatch(r"[0.:-]+|[xX]+", value):
        return None
    return value


def hostname_matches(left, right):
    left, right = (value.rstrip(".").casefold() for value in (left, right))
    if "." in left and "." in right:
        return left == right
    return left.split(".", 1)[0] == right.split(".", 1)[0]


def model_matches(platform, collected, stored):
    model, expected = collected.upper(), stored.upper()
    if platform == "cisco-nxos":
        def nexus_name(value):
            return re.sub(r"^(?:N[39]K-C|NEXUS |C)(?=\d)", "", value)
        if model.startswith(("N9K-", "N3K-")) and expected.startswith(("N9K-", "N3K-")):
            return model == expected
        return nexus_name(model) == nexus_name(expected)
    if platform == "fortios":
        return model.replace("FORTIGATE-", "FORTIGATE ") == expected.replace("FORTIGATE-", "FORTIGATE ")
    if platform == "checkpoint-gaia":
        return re.sub(r"^CHECK POINT (?=\d)", "SG", model) == re.sub(r"^CHECK POINT (?=\d)", "SG", expected)
    return model == expected


def cisco_chassis(text):
    """Require one chassis, including for stacks with numbered members."""
    entries = re.split(
        r'^[ \t]*NAME:[ \t]*"(?:(?:Chassis|System|Switch)(?: \d+)?|\d+)"[^\n]*\n',
        text, maxsplit=2, flags=re.I | re.M,
    )
    if len(entries) != 2:
        return None, None
    match = re.match(
        r'[ \t]*PID:[ \t]*([^,\s]*)[^\n]*?\bSN:[ \t]*([^,\s]*)[ \t]*,?\r?(?:\n|$)',
        entries[1], re.I,
    )
    if not match:
        return None, None
    pid, serial = match.groups()
    return pid or None, valid_serial(serial)


def raw_identity(report):
    # A display fallback (e.g. Processor Board ID) is not chassis evidence.
    from atlas.prophylaxis.overview import overview

    platform = report["device"]["platform"]
    facts, _ = overview(report)
    hostname = facts.get("hostname")
    model = serial = None
    conflicting_names = False

    def complete(command):
        item = report["outputs"].get(command, {})
        if item.get("status") != "success" or item.get("truncated"):
            return ""
        return item.get("stdout") or ""

    def single(text, label):
        values = re.findall(rf"^[ \t]*(?:{label})[ \t:]+([^\r\n]+)", text, re.M | re.I)
        return values[0].strip() if len(values) == 1 else None

    if platform.startswith("cisco-"):
        model, serial = cisco_chassis(complete("show inventory"))
        if platform == "cisco-nxos":
            version_host = single(complete("show version"), "Device name:")
            conflicting_names = bool(version_host and hostname and not hostname_matches(version_host, hostname))
    elif platform == "f5-big-ip-tmos":
        text = complete("show sys hardware")
        serial = single(text, r"Chassis Serial(?: Number)?")
        model = single(text, r"Chassis Model")
    elif platform == "fortios":
        text = complete("get system status")
        serial = single(text, "Serial-Number:")
        version = single(text, "Version:") or ""
        match = re.match(r"(Forti\S+)\s+v\d", version, re.I)
        model = match[1] if match else None
    elif platform == "checkpoint-gaia":
        text = complete("show asset all")
        serial = single(text, r"Serial(?: Number)?[ \t]*:")
        model = single(text, r"(?:Appliance )?Model[ \t]*:")
    return InventoryIdentity(hostname, model, valid_serial(serial), conflicting_names)
