"""Read-only device identity for the report explorer, including historical reports."""

import re

from pydantic import ValidationError

from atlas.prophylaxis.cisco_raw import (
    CISCO_RAW_PLATFORMS, CiscoRawCommandResult, NXOS_BASE, parse_command_output,
)
from automation.library.atlas_f5_tmsh import PLATFORM as F5


def _value(*values):
    for value in values:
        if isinstance(value, list):
            value = _value(*value)
        if isinstance(value, str):
            value = value.strip()
            if (not value or len(value) > 255 or not value.isprintable()
                    or value.casefold() in {"unknown", "none", "-", "--", "n/a", "null"}
                    or "<redacted" in value):
                continue
            return value
        if type(value) is int and value >= 0:
            return value
    return None


def _match(text, pattern):
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return match.group(1) if match else None


def _inventory_serial(rows, text):
    # A fan, PSU, line card or transceiver can precede the chassis.
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip().lower()
        if name in {"chassis", "switch", "1", "switch 1", "system", "chassis 1"}:
            serial = _value(row.get("serial_number"), row.get("sn"))
            if serial:
                return serial
    return _match(text, r'^NAME:[ \t]*"(?:Chassis|Switch(?: 1)?|1|System)"[^\n]*\n[ \t]*PID:[^\n]*?\bSN:[ \t]*([\w.-]+)')


def _identity_fields(platform, command, item):
    # Identity headers are small. Bound processing even for historical CLI dumps.
    text = (item.get("stdout") or "")[:262144]
    rows = item.get("structured_data") or []
    normalized = item.get("normalized_data") or {}
    fields = rows[0] if rows and isinstance(rows[0], dict) else {}
    facts = {}
    if platform == F5:
        if command == "show sys version":
            facts["os_version"] = _match(text, r"^[ \t]*Version[ \t]+([\d.]+)\b")
            facts["os_build"] = _match(text, r"^[ \t]*Build[ \t]+([\w.-]+)")
        elif command == "show sys hardware":
            facts["serial_number"] = _match(text, r"^[ \t]*Chassis Serial(?: Number)?[ \t:]+([\w.-]+)")
            if facts["serial_number"] == "0":
                return {}
        elif command == "list sys global-settings hostname":
            facts["hostname"] = _match(text, r'^[ \t]*hostname[ \t]+"?([\w.-]+)')
        elif command in {"show sys uptime", "show sys performance system", "show sys clock"}:
            facts["uptime"] = _match(text, r"^[ \t]*(?:System )?Up[ ]?time[ \t:]+(\d[^\r\n]*)")
    elif platform == "fortios":
        if command == "get system status":
            version = _match(text, r"^Version:[ \t]*([^\r\n]+)") or ""
            facts["os_version"] = _match(version, r"\bv(\d+(?:\.\d+)+)")
            facts["os_build"] = _match(version, r"\bbuild[ \t]*(\d+)")
            facts["serial_number"] = _match(text, r"^Serial-Number:[ \t]*([\w.-]+)")
            facts["hostname"] = _match(text, r"^Hostname:[ \t]*([\w.-]+)")
        elif command == "get system performance status":
            facts["uptime"] = _match(text, r"^Uptime:[ \t]*(\d[^\r\n]*)")
    elif platform == "checkpoint-gaia":
        if command == "show version all":
            facts["os_version"] = _value(normalized.get("os_version"), fields.get("version"),
                                         _match(text, r"^Product version Check Point Gaia (R[\w.]+)"))
            facts["os_build"] = _value(normalized.get("os_build"), fields.get("build"),
                                       _match(text, r"^OS build[ \t]+(\d+)"))
        elif command == "show asset all":
            facts["model"] = _value(normalized.get("model"), fields.get("model"),
                                    _match(text, r"^[ \t]*Model[ \t]*:[ \t]*([^\r\n]+)"),
                                    normalized.get("hardware_platform"), fields.get("hardware_platform"))
            facts["serial_number"] = _value(normalized.get("serial_number"), fields.get("serial_number"),
                                             _match(text, r"^[ \t]*Serial Number[ \t]*:[ \t]*([\w.-]+)"))
        elif command == "show uptime":
            facts["uptime_seconds"] = _value(normalized.get("uptime_seconds"), fields.get("uptime_seconds"))
            if facts["uptime_seconds"] is None:
                facts["uptime"] = _match(text, r"^[ \t]*(?:up[ \t]+)?(\d[^\r\n]*)")
        elif command == "show hostname":
            facts["hostname"] = _match(text, r"^(?:Hostname:[ \t]*)?([\w.-]+)[ \t]*$")
    elif platform in CISCO_RAW_PLATFORMS:
        if command == "show version":
            version = _match(text, r"^[ \t]*(?:NXOS|system):[ \t]*version[ \t]+([\w.()-]+)")
            if not version:
                version = _match(text, r"^(?:Cisco (?:IOS[^\n]*?\bVersion|Adaptive Security Appliance Software Version)|[ \t]*Version:)[ \t]+([\w.()-]+)")
            facts["os_version"] = _value(normalized.get("os_version"), version if platform == "cisco-nxos" else None,
                                         fields.get("os"), fields.get("version"),
                                         fields.get("software_version"), fields.get("sw_version"), version)
            facts["os_build"] = _value(normalized.get("os_build"), fields.get("build"))
            if platform == "cisco-nxos":
                facts["os_build"] = _value(facts["os_build"], _match(
                    text, r"^[ \t]*NXOS build(?: ID| number)?:[ \t]*([\w.-]+)"))
                image = _value(fields.get("boot_image"), _match(
                    text, r"^[ \t]*NXOS image file is:[ \t]*(\S+)"))
                if image:
                    facts["boot_image"] = image.rsplit("/", 1)[-1].removeprefix("bootflash:")
            facts["serial_number"] = _value(fields.get("serial"),
                                             _match(text, r"^[ \t]*(?:Processor board ID|Serial Number:)[ \t]+([\w.-]+)"))
            facts["uptime"] = _value(fields.get("uptime"), _match(text, r"^\S+ uptime is (\d[^\r\n]*)"))
            hostname = _match(text, r"^([\w.-]+) uptime is \d")
            device_name = (_match(text, r"^[ \t]*Device name:[ \t]*([\w.-]+)")
                           if platform == "cisco-nxos" else None)
            facts["hostname"] = _value(device_name, fields.get("hostname"), hostname if hostname != "Kernel" else None)
        elif command == "show hostname":
            facts["hostname"] = _match(text.strip(), r"\A(?:Hostname:[ \t]*)?([\w.-]+)\Z")
        elif command == "show inventory":
            facts["serial_number"] = _inventory_serial(normalized.get("items") or rows, text)
        elif command == "show system":
            facts["uptime"] = _value(fields.get("up_time"), _match(text, r"^System Up Time[^\n]*?:[ \t]*(\d+,\d+:\d+:\d+)"))
            facts["hostname"] = _value(fields.get("hostname"), _match(text, r"^System Name:[ \t]*([\w.-]+)"))
    return {key: clean for key, value in facts.items() if (clean := _value(value)) is not None}


def overview(report):
    """Project only complete identity commands. Do not modify the stored report."""
    platform = (report.get("device") or {}).get("platform")
    nxos_base = platform == "cisco-nxos" and report["device"].get("collection_profile") == NXOS_BASE.name
    facts, outputs = {}, {}
    for command, item in (report.get("outputs") or {}).items():
        outputs[command] = item
        if item.get("status", "success") != "success" or item.get("truncated"):
            continue
        if nxos_base:
            # Reuse the identity templates on read, including older raw-only reports.
            if command not in {"show version", "show inventory", "show hostname"}:
                continue
            if (command != "show hostname" and item.get("parsing_status", "skipped") == "skipped" and not item.get("structured_data")
                    and len(item.get("stdout") or "") <= 262144):
                try:
                    record = CiscoRawCommandResult.model_validate({**item, "command": command})
                except ValidationError:
                    pass  # Older reports can lack timing fields. Keep the header fallback.
                else:
                    parsed = parse_command_output(record, platform=platform)
                    item = parsed.model_dump(mode="json", exclude_none=True)
                    outputs[command] = item
        if command not in {
            "show version", "show system", "show inventory", "show sys version", "show sys hardware",
            "show sys clock", "show sys uptime", "show sys performance system", "list sys global-settings hostname",
            "get system status", "get system performance status", "show version all", "show asset all",
            "show uptime", "show hostname",
        }:
            continue
        if (platform == "checkpoint-gaia" and command == "show asset all"
                and report["device"].get("collection_profile") == "checkpoint-security-group"):
            continue  # Member serials do not identify a logical Security Group.
        found = _identity_fields(platform, command, item)
        for key, value in found.items():
            if ((command == "show inventory" and key == "serial_number")
                    or (command == "show hostname" and key == "hostname")):
                facts[key] = value
            else:
                facts.setdefault(key, value)
        if nxos_base and command == "show hostname":
            continue
        if found and item.get("parsing_status") != "success" and not item.get("structured_data"):
            outputs[command] = {
                **item, "command_id": item.get("command_id") or command.replace(" ", "_"),
                "category": item.get("category") or (
                    "hardware_inventory" if command in {"show inventory", "show sys hardware", "show asset all"}
                    else "device_identity"),
                "parser_template": "Atlas identity", "parser_engine": "atlas_custom",
                "parser_status": "parsed", "parser_version": "1.0", "parsing_status": "success",
                "structured_data": [found], "normalized_data": found,
            }
    return facts, outputs
