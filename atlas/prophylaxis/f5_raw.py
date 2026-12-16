"""F5 POC export using the supplied Atlas 1.0 raw CLI envelope."""

from datetime import datetime, timezone

from automation.library.atlas_f5_tmsh import PACKS, PLATFORM


def _utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(
        timezone.utc
    ).isoformat(timespec="seconds").replace("+00:00", "Z")


def _device(report):
    device = report["device"]
    results = {item["command"]: item for item in report["ignored_commands"]}
    results.update(report["outputs"])
    output = []
    for command in PACKS[report["mode"]]:
        item = results.get(command, {})
        status = item.get("status", "error")
        reason = item.get("reason_code") or report["connection"].get("reason_code")
        incomplete = item.get("truncated", False) or reason in {
            "output_limit_exceeded", "interactive_pagination", "incomplete_output",
        }
        attempted = item and reason != "not_executed"
        output.append({
            "command": command,
            "status": status,
            "duration_ms": item.get("duration_ms", 0),
            "timestamp_start": _utc(item["started_at"]) if attempted else None,
            "timestamp_end": _utc(item["finished_at"]) if attempted else None,
            "truncated": incomplete,
            "raw_cli": item.get("stdout"),
            "error": None if status == "success" else reason or status,
        })
    successful = sum(item["status"] == "success" for item in output)
    failed = len(output) - successful
    return {
        "hostname": device["hostname"],
        "ip_address": device["management_ip"],
        "device_type": "load-balancer",
        "vendor": device.get("manufacturer") or "F5",
        "model": device.get("device_type"),
        "platform": PLATFORM,
        "driver": "f5_bigip",
        "collection_stats": {
            "status": "completed" if not failed else "partial" if successful else "failed",
            "successful": successful,
            "failed": failed,
        },
        "collection_output": output,
    }


def f5_export(site):
    devices = [_device(report) for report in site["devices"]
               if report["device"].get("platform") == PLATFORM]
    if not devices:
        return None
    return {
        "schema_version": site["schema_version"],
        "run_id": site["run_id"],
        "collected_at": _utc(site["generated_at"]),
        "tenant": site["tenant"]["name"],
        "site": site["site"]["name"],
        "devices": devices,
    }
