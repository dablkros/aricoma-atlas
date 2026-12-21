"""Bounded Nexus log queries. Apply a fixed device filter and verify severity in Atlas."""
from datetime import datetime
import re

from atlas.prophylaxis.cisco_raw import NXOS_BASE, NXOS_LOG, cisco_raw_commands
from atlas.prophylaxis.weekly_severity import NXOS_FILTER, severity_metadata


_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def log_command(date_range):
    # The shared site window uses local end--start. Rebuild the command from
    # validated numbers on both sides of the VPN boundary, never from CLI input.
    part = r"[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}:[0-9]{2}:[0-9]{2}:[0-9]{2}"
    if not re.fullmatch(part + "--" + part, date_range):
        raise ValueError("invalid NX-OS log window")
    end, start = [datetime.strptime(s, "%m/%d/%Y:%H:%M:%S") for s in date_range.split("--")]
    if not 165 <= (end - start).total_seconds() / 3600 <= 171:
        raise ValueError("invalid NX-OS log window")

    def stamp(value):
        return f"{value.year} {_MONTHS[value.month - 1]} {value.day} {value:%H:%M:%S}"

    return f"{NXOS_LOG} start-time {stamp(start)} end-time {stamp(end)}{NXOS_FILTER}"


def nxos_commands(date_range, *, plan=False):
    commands = cisco_raw_commands("cisco-nxos", "full_collection")
    if not date_range:
        return commands if plan else tuple(c for c in commands if c != NXOS_LOG)
    bounded = log_command(date_range)
    return tuple(bounded if c == NXOS_LOG else c for c in commands)


def nxos_manifest(report, device):
    window = report["nxos_window"]
    log = next(item for item in device["collection_output"] if item["command"].startswith(NXOS_LOG))
    content = log["raw_cli"]
    return {
        "run_id": report["run_id"], "device_id": report["device"]["netbox_id"],
        "hostname": device["hostname"], "command_pack": NXOS_BASE.name,
        "command_pack_version": window.get("pack_version", "1.0"),
        "collection_window": {k: v for k, v in window.items() if k not in {"range", "pack_version"}},
        "files": [{
            **{key: value for key, value in log.items() if key != "raw_cli"},
            "log_type": "logging", "filename": "logging.log" if content is not None else None,
            "size_bytes": len((content or "").encode("utf-8")),
            "query_result": ("output_received" if content else
                             "no_matches" if log["status"] == "success" and window.get("severity_filter")
                             else "unknown"),
            **severity_metadata(report, log["command"], content),
            "coverage": "unverified",
            "output_completeness": "incomplete" if log["truncated"] else "unverified",
        }],
    }
