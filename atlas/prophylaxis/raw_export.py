"""Site export using the supplied Atlas 1.0 raw CLI envelope."""

from datetime import datetime, timezone

from atlas.prophylaxis.nxos_logs import nxos_commands
from atlas.prophylaxis.weekly_severity import NXOS_FILTER, NXOS_LEGACY_FILTER, NXOS_POLICY
from atlas.prophylaxis.f5_logs import planned_logs
from atlas.prophylaxis.platforms import ANSIBLE_PLATFORMS, FORTIOS_SSH_PROFILE
from automation.library.atlas_f5_tmsh import PACKS, PLATFORM


def _utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(
        timezone.utc
    ).isoformat(timespec="seconds").replace("+00:00", "Z")


def _metadata(device):
    platform = device["platform"]
    if platform == PLATFORM:
        return "load-balancer", platform, "f5_bigip"
    if platform in {"cisco-cbs", "cisco-cbs250-350", "cisco-catalyst-1200", "cisco-catalyst-1300"}:
        return "SW", "cisco_smb", "s350"
    if platform == "fortios":
        return "firewall", platform, FORTIOS_SSH_PROFILE.module_family
    profile = ANSIBLE_PLATFORMS.get(platform)
    kind = {"checkpoint-gaia": "firewall", "cisco-asa": "firewall", "cisco-nxos": "SW"}
    driver = (profile.ansible_network_os or profile.module_family) if profile else "unknown"
    if platform == "checkpoint-gaia":
        kind[platform] = {
            "checkpoint-sms": "security-management",
            "checkpoint-orchestrator": "maestro-orchestrator",
            "checkpoint-security-group-member": "security-group-member",
            "checkpoint-security-group": "security-group",
        }.get(device.get("collection_profile"), "firewall")
    return kind.get(platform, "unknown"), platform, driver


def export_device(report):
    device = report["device"]
    kind, platform, driver = _metadata(device)
    results = list(report["outputs"].values()) + list(report["ignored_commands"])
    nxos = platform == "cisco-nxos" and bool(report.get("nxos_window"))
    if nxos:
        driver = "nxos"
        by_command = {item["command"]: item for item in results}
        window = report["nxos_window"]
        commands = nxos_commands(window.get("range"), plan=True)
        if window.get("severity_filter") and window["severity_filter"] != NXOS_POLICY:
            commands = tuple(cmd.replace(NXOS_FILTER, NXOS_LEGACY_FILTER) for cmd in commands)
        if not window.get("severity_filter"):
            # Preserve the command and position for runs predating the device filter.
            commands = tuple(cmd.removesuffix(NXOS_FILTER) for cmd in commands)
        if not window.get("pack_version"):
            # Version 1.0 did not store its plan on connection failure.
            commands = commands[:12] + commands[-2:]
        if by_command:
            results = [by_command.pop(cmd) for cmd in commands if cmd in by_command]
            results.extend(by_command.values())
        else:
            results = [{"command": cmd} for cmd in commands]
    elif platform == PLATFORM:
        # Keep the original F5 order and account for unexecuted commands.
        by_command = {item["command"]: item for item in results}
        commands = PACKS[report["mode"]]
        if not report.get("f5_window") and report["mode"] == "full_collection":
            # Before weekly collection, failed runs only planned the original 11 commands.
            commands = commands[:10] + commands[-1:]
        if report.get("f5_window"):
            commands += planned_logs(report["f5_window"])
        if by_command:
            # Historical runs may have used a different command pack.
            results = [by_command.pop(cmd) for cmd in commands if cmd in by_command]
            results.extend(by_command.values())
        else:
            results = [{"command": cmd} for cmd in commands]
    else:
        results.sort(key=lambda item: item["started_at"])
    output = []
    for item in results:
        command = item["command"]
        status = item.get("status", "error")
        reason = item.get("reason_code") or report["connection"].get("reason_code")
        incomplete = item.get("truncated", False) or reason in {
            "output_limit_exceeded", "interactive_pagination", "incomplete_output",
        }
        if status == "truncated" and (platform == PLATFORM or nxos):
            reason = "output_limit_exceeded"
        attempted = "started_at" in item and reason not in {
            "not_executed", "missing_device_timezone", "invalid_device_timezone", "ambiguous_log_range",
        } and not (command.startswith("show sys log ") and (report.get("f5_window") or {}).get("error"))
        if nxos and command.startswith("show logging ") and report["nxos_window"].get("error"):
            attempted = False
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
    if not output and report["collection"]["status"] == "failed":
        # A connection failure can leave no command records in older reports.
        failed = report["collection"]["total_commands"]
    return {
        "hostname": device["hostname"],
        "ip_address": device["management_ip"],
        "device_type": kind,
        "vendor": device.get("manufacturer") or ("F5" if platform == PLATFORM else "unknown"),
        "model": device.get("device_type"),
        "platform": platform,
        "driver": driver,
        "collection_stats": {
            "status": "completed" if not failed else "partial" if successful else "failed",
            "successful": successful,
            "failed": failed,
        },
        "collection_output": output,
    }


def site_export(site, *, f5_only=False):
    devices = [export_device(report) for report in site["devices"]
               if not f5_only or report["device"].get("platform") == PLATFORM]
    if f5_only and not devices:
        return None
    return {
        "schema_version": "1.0",
        "run_id": site["run_id"],
        "collected_at": _utc(site["generated_at"]),
        "tenant": site["tenant"]["name"],
        "site": site["site"]["name"],
        "devices": devices,
    }
