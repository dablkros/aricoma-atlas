"""Weekly F5 collection metadata. Summarize retained log records."""

import re
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from atlas.prophylaxis.weekly_severity import severity_metadata
from atlas.services.errors import DependencyError
from automation.library.atlas_f5_tmsh import LOG_TYPES, LTM_POLICY, log_commands, no_matching_logs


def collection_window(netbox, device, started_at):
    # Anchor every member to the run start, including jobs queued behind MFA.
    end = started_at.astimezone(timezone.utc).replace(microsecond=0)
    start = end - timedelta(hours=168)
    window = {"start": start.isoformat().replace("+00:00", "Z"),
              "end": end.isoformat().replace("+00:00", "Z"),
              "lookback_hours": 168, "device_timezone": None}
    site = device.get("site") or {}
    name = site.get("time_zone")
    if not name and type(site.get("id")) is int:
        try:
            detail = netbox.get(f"/api/dcim/sites/{site['id']}/")
        except DependencyError:
            detail = None
        if isinstance(detail, dict):
            name = detail.get("time_zone")
    if not isinstance(name, str) or not name.strip():
        return {**window, "error": "missing_device_timezone"}
    try:
        zone = ZoneInfo(name.strip())
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return {**window, "error": "invalid_device_timezone"}
    window["device_timezone"] = zone.key
    dates = []
    for instant in (end, start):
        local = instant.astimezone(zone)
        # TMSH cannot specify an offset for a repeated local hour.
        if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
            return {**window, "error": "ambiguous_log_range"}
        dates.append(f"{local.month}/{local.day}/{local:%Y:%H:%M:%S}")
    date_range = "--".join(dates)
    try:
        log_commands(date_range)
    except ValueError:
        return {**window, "error": "invalid_date_range"}
    return {**window, "range": date_range}


def planned_logs(window):
    if window.get("range"):
        commands = log_commands(window["range"], events=window.get("severity_filter") == LTM_POLICY)
        # Only the rejected categories and historical reports use range-only commands.
        return tuple(
            command if window.get("severity_filter") and not window.get(f"fallback_{kind}")
            else command.partition(" | ")[0]
            for kind, command in zip(LOG_TYPES, commands, strict=True)
        )
    # These are labels for skipped results only. Never pass them to SSH.
    return tuple(f"show sys log {kind}" for kind in LOG_TYPES)


# Observe only timestamp labels, without assigning a year, interpreting events
# or assuming that a date range includes every rotated file.
_LOG_STAMP = re.compile(
    r"(?im)^[ \t]*(?:" + "|".join(LOG_TYPES) + r")[ \t]+"
    r"((?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01]) (?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)\b"
)


def log_observation(item):
    text = item["raw_cli"]
    first = last = None
    if text is not None:
        for match in _LOG_STAMP.finditer(text):
            last = match.group(1)
            if first is None:
                first = last
    result = "unknown"
    if first is not None:
        result = "records_observed"
    elif item["status"] == "success" and not item["truncated"] and text is not None:
        if no_matching_logs(text):
            result = "no_matches"
        elif not text.strip():
            result = "empty_output"
    incomplete = item["truncated"] or item.get("error") in {
        "incomplete_output", "interactive_pagination", "output_limit_exceeded",
    }
    return {
        "query_result": result,
        "first_timestamp_in_output": first,
        "last_timestamp_in_output": last,
        "coverage": "unverified",
        "output_completeness": "incomplete" if incomplete else "unverified",
    }


def build_manifest(report, exported):
    window = report["f5_window"]
    metadata = {k: v for k, v in window.items() if k != "range" and not k.startswith("fallback_")}
    files = []
    results = {item["command"]: item for item in exported["collection_output"]}
    for kind, command in zip(LOG_TYPES, planned_logs(window), strict=True):
        item = results[command]
        content = item["raw_cli"]
        files.append({
            "command": command if window.get("range") else None,
            **({"filter_fallback": window[f"fallback_{kind}"]} if window.get(f"fallback_{kind}") else {}),
            **log_observation(item),
            **severity_metadata(report, command, content),
            "log_type": kind, "filename": f"{kind}.log" if content is not None else None,
            "size_bytes": len(content.encode("utf-8")) if content is not None else 0,
            **{key: item[key] for key in ("status", "timestamp_start", "timestamp_end",
                                          "duration_ms", "truncated", "error")},
        })
    return {"run_id": report["run_id"], "device_id": report["device"]["netbox_id"],
            "hostname": exported["hostname"], "collection_window": metadata, "files": files}
