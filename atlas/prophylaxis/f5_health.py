"""Read-only projections for BIG-IP Full Collection, including stored reports."""

from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import re

from atlas.prophylaxis.report_health import certificate_summary, complete
from automation.library.atlas_f5_tmsh import LTM_POLICY, PLATFORM, sanitize

CERTS = "cd /; list sys file ssl-cert recursive"
_LIMIT = 500
_LOG = re.compile(r"^\s*(\w+)\s+(\d\d-\d\d \d\d:\d\d:\d\d)\s+(\w+)\s+(.*)")
_POOL = re.compile(r"\bPool (\S+)(?: member (\S+))? (?:monitor )?status (up|down)\b", re.I)
_RESTORED = re.compile(r"\bPool (\S+) now has available members", re.I)
_EMPTY = re.compile(r"No members available for pool (\S+)", re.I)


def _field(text, label):
    match = re.search(r"(?m)^[ \t]*" + label + r"[ \t]+([^\r\n]+)", text)
    return match[1].strip()[:160] if match else None


def _system(report, identity):
    perf = complete(report, "show sys performance system")
    ntp = complete(report, "list sys ntp")
    servers = re.search(r"\bservers\s*\{([^{}]*)\}", ntp)
    data = {"Uptime": identity.get("uptime"), "Disk usage": None,
            "NTP servers configured": len(servers[1].split()) if servers else None,
            "NTP synchronization": "Unverified", "Time zone": _field(ntp, "timezone")}
    for label, key in (("Utilization", "CPU"), ("TMM Memory Used", "TMM memory"),
                       ("Other Memory Used", "Other memory"), ("Swap Used", "Swap")):
        current = (_field(perf, label) or "").split()
        data[key] = current[0] + "%" if current and current[0].isdigit() else None
    return data


def _ha(report):
    failover = complete(report, "show cm failover-status")
    sync = complete(report, "show cm sync-status")
    role, state = _field(failover, "Status"), _field(sync, "Status")
    groups = []
    for line in complete(report, "show cm traffic-group").splitlines():
        fields = line.split()
        if len(fields) >= 5 and fields[2].lower() in {"active", "standby", "offline", "forced-offline"}:
            groups.append(dict(zip(("group", "device", "state", "next", "previous"), fields[:5])))
    return {"Role": role, "Failover": _field(failover, "Summary"), "ConfigSync": state,
            "Mode": _field(sync, "Mode"),
            "Assessment": ("Review" if (role and role.upper() not in {"ACTIVE", "STANDBY"})
                           or (state and state.lower() != "in sync") else
                           "In sync" if role and state else "Unverified"),
            "groups": groups[:_LIMIT], "total": len(groups)}


def _certificates(report):
    rows = []
    blocks = re.split(r"(?m)(?=^sys file ssl-cert )", complete(report, CERTS))
    for section in blocks:
        block = re.match(r"(?ms)^sys file ssl-cert (\S+) \{(.*?)^\}", section)
        if not block:
            continue
        epoch = _field(block[2], "expiration-date")
        expiry = None
        if epoch and re.fullmatch(r"[1-9]\d{0,11}", epoch) and int(epoch) < 253402300800:
            expiry = datetime.fromtimestamp(int(epoch), timezone.utc)
        rows.append({"name": block[1][:256], "expiry": expiry, "bundle": _field(block[2], "is-bundle")})
    return certificate_summary(report, rows)


def _events(report):
    window = report.get("f5_window") or {}
    groups, members = {}, {}
    limited = False
    observed = syncs = 0
    # TMSH labels omit the year. A December/January window sorts December first.
    rollover = str(window.get("end"))[5:7] == "01"

    def order(stamp):
        return (0 if rollover and stamp.startswith("12-") else 1, stamp)

    for command, item in report.get("outputs", {}).items():
        if not command.startswith("show sys log "):
            continue
        for line in StringIO(item.get("stdout") or ""):
            event = _LOG.match(line)
            if not event:
                continue
            kind, stamp, level, body = event.groups()
            if len(level) > 24 or len(kind) > 24:
                continue
            observed += 1
            body = sanitize(body.strip()) if "cookie" in body.lower() else body.strip()
            key = (kind, level, sha256(body.encode()).digest())
            if key not in groups and len(groups) >= 20000:
                limited = True
            else:
                if key not in groups:
                    # Expose only labels, never arbitrary log payloads in the summary API.
                    source = re.match(r"\S+ ([\w.-]+)(?:\[\d+\])?:", body)
                    code = re.search(r"\b([0-9a-f]{8}:\d+):", body)
                    label = next((name for name in ("Cannot add dependency job", "AUTHCACHE",
                                  "No members available for pool", "no matching mac found",
                                  "monitor status down", "monitor status up") if name in body), None)
                    groups[key] = {"log": kind, "level": level, "first": stamp, "last": stamp,
                                   "source": source[1][:80] if source else None, "count": 0,
                                   "event": label or (code[1] if code else "Other")}
                row = groups[key]
                row["count"] += 1
                row["first"] = min(row["first"], stamp, key=order)
                row["last"] = max(row["last"], stamp, key=order)
            if kind != "ltm":
                continue
            if re.search(r"\b(?:Incremental|Full) sync complete:", body, re.I):
                syncs += 1
            match = _POOL.search(body)
            empty = _EMPTY.search(body) if not match else None
            restored = _RESTORED.search(body)
            if not match and not empty and not restored:
                continue
            target = (match[1], match[2]) if match else ((empty or restored)[1], None)
            if target not in members and len(members) >= 10000:
                limited = True
                continue
            row = members.setdefault(target, {"pool": target[0][:256], "member": (target[1] or "")[:256],
                                              "up": 0, "down": 0, "empty": 0, "restored": 0, "first": stamp, "last": stamp})
            row[match[3].lower() if match else "empty" if empty else "restored"] += 1
            row["first"] = min(row["first"], stamp, key=order)
            row["last"] = max(row["last"], stamp, key=order)
    pools = sorted(members.values(), key=lambda r: -(r["down"] + r["up"] + r["empty"] + r["restored"]))
    for row in pools:
        row["repeated"] = min(row["up"], row["down"]) >= 2
    repeated = sorted((g for g in groups.values() if g["count"] > 1), key=lambda r: -r["count"])
    ltm = next((v for k, v in report.get("outputs", {}).items() if k.startswith("show sys log ltm ")), {})
    return {"restored": sum(r["restored"] for r in pools), "syncs": syncs,
            "rows": pools[:_LIMIT], "total": len(pools), "flapping": sum(r["repeated"] for r in pools),
            "up": sum(r["up"] for r in pools), "down": sum(r["down"] for r in pools),
            "empty": sum(r["empty"] for r in pools), "limited": limited,
            "events_enabled": window.get("severity_filter") == LTM_POLICY,
            "ltm_status": ltm.get("status", "Unavailable"), "observed": observed,
            "duplicates": repeated[:100], "duplicate_groups": len(repeated)}


def health(report, identity):
    if report.get("device", {}).get("platform") != PLATFORM or report.get("mode") != "full_collection":
        return {}
    return {"system": _system(report, identity), "ha": _ha(report),
            "certificates": _certificates(report), "pools": _events(report)}


def health_metrics(report, identity):
    data = health(report, identity)
    if not data:
        return {}
    ha, certs, pools = data["ha"], data["certificates"], data["pools"]
    metrics = {"ha_role": ha["Role"], "config_sync": ha["ConfigSync"], "ha_assessment": ha["Assessment"],
               "certificates": certs["total"], "cert_expired": certs["expired"], "cert_due_90d": certs["due"],
               "ltm_status": pools["ltm_status"], "pool_down_events": pools["down"],
               "pool_up_events": pools["up"], "no_member_events": pools["empty"],
               "pool_recovery_events": pools["restored"], "sync_complete_events": pools["syncs"],
               "possible_flaps": pools["flapping"], "repeated_groups": pools["duplicate_groups"],
               "aggregation_limited": pools["limited"]}
    if not certs["total"]:
        metrics.update(certificates="Unverified", cert_expired="Unverified", cert_due_90d="Unverified")
    if pools["ltm_status"] == "Unavailable":
        for key in ("pool_down_events", "pool_up_events", "no_member_events", "possible_flaps",
                    "pool_recovery_events", "sync_complete_events"):
            metrics[key] = "Unverified"
    metrics.update({k.lower().replace(" ", "_"): v if v is not None else "Unverified" for k, v in data["system"].items()})
    return metrics
