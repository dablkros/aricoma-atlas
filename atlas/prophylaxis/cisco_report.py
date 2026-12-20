"""Cisco Support summaries for raw collections. Never persist vendor payloads."""

from datetime import date
import re

from atlas.integrations.cisco_support import CiscoSupportAPIError
from atlas.prophylaxis.overview import overview


def verified_pid(report, device):
    inventory = report["outputs"].get("show inventory", {})
    if inventory.get("status") != "success" or inventory.get("truncated"):
        return None
    # Match the chassis and its own PID line, never a fan or a transceiver.
    entries = re.findall(
        r'^[ \t]*NAME:[ \t]*"(?:Chassis|System|Switch(?: 1)?|1|Chassis 1)"[^\n]*\n'
        r'[ \t]*PID:[ \t]*([A-Z0-9][A-Z0-9._-]{0,63})[ \t]*,[^\n]*?\bSN:[ \t]*([^,\s]*)',
        (inventory.get("stdout") or "")[:262144], re.I | re.M,
    )
    if len(entries) != 1:
        return None
    pid, serial = (value.upper() for value in entries[0])
    expected = str(device.get("serial") or "").strip().upper()
    if expected and expected != serial:
        return None
    kind = device.get("device_type")
    if not isinstance(kind, dict):
        return None
    model = str(kind.get("part_number") or kind.get("model") or "").strip().upper()
    aliases = {pid}
    nexus = re.fullmatch(r"N[39]K-C(\d[A-Z0-9.-]*)", pid)
    if nexus and report["device"]["platform"] == "cisco-nxos":
        aliases.update({"NEXUS " + nexus[1], "C" + nexus[1]})
    return pid if model in aliases else None


def installed_release(report):
    facts, _ = overview(report)
    release = facts.get("os_version")
    if isinstance(release, str) and re.fullmatch(r"[0-9][a-zA-Z0-9._()+-]{0,63}", release):
        return release
    return None


def suggestion_summary(values):
    if not values.suggested_releases:
        return "Unknown (" + values.reason_code + ")"
    releases = values.suggested_releases
    if any(not re.fullmatch(r"[A-Za-z0-9._()+-]{1,64}", item) for item in releases):
        raise CiscoSupportAPIError("invalid_response")
    status = ("Installed release suggested" if values.reason_code == "installed_release_suggested"
              else "Suggested releases")
    return status + " · " + ", ".join(releases[:20]) + (" …" if len(releases) > 20 else "")


def eox_summary(response):
    if not response.records:
        if response.guide_url:
            return "No dates (SSA_ERR_022)"
        return "No EoX record" + (f" ({response.error_id})" if response.error_id else "")
    items = []
    today = date.today()
    for record in response.records:
        parts = []
        if record.bulletin_number and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", record.bulletin_number):
            parts.append(record.bulletin_number)
        for label, value in (
            ("Announced", record.announcement_date),
            ("End of sale", record.end_of_sale_date),
            ("End of maintenance", record.end_of_software_maintenance_date),
            ("End of security support", record.end_of_security_support_date),
            ("Last support", record.last_date_of_support),
        ):
            if value:
                milestone = date.fromisoformat(value)
                parts.append(f"{label} {milestone}")
        if not parts:
            raise CiscoSupportAPIError("invalid_response")
        if record.last_date_of_support and date.fromisoformat(record.last_date_of_support) < today:
            parts.insert(0, "Support ended")
        items.append(" · ".join(parts))
    return " | ".join(items[:5]) + (" …" if len(items) > 5 else "")
