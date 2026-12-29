"""NX-OS Full Collection projections. Never return free-form log messages."""

from datetime import datetime, timezone
from io import StringIO
import re

from atlas.prophylaxis.report_health import certificate_summary, complete
from atlas.prophylaxis.weekly_severity import NXOS_POLICY

_PORT = re.compile(r"\b(Ethernet|Eth|port-channel|Po)(\d+(?:/\d+)*)\b", re.I)
_EVENT = re.compile(
    r"^\s*(?:(?:\d{4} )?[a-zA-Z]{3} +\d{1,2} +\d\d:\d\d:\d\d(?:\.\d+)?)?"
    r"\s*(?:[\w.:-]+\s+){0,2}%([\w-]+)-(\d)-([\w-]+):\s*(.*)"
)


def _value(text, pattern):
    match = re.search(pattern, text, re.M | re.I)
    return match[1].strip()[:128] if match else None


def _percent(used, total):
    if used and total and int(total) > 0 and int(used) <= int(total):
        return f"{100 * int(used) / int(total):.1f}%"


def _system(report, identity):
    resources = complete(report, "show system resources")
    idle = _value(resources, r"^CPU states[^\n]*?([0-9]{1,3}(?:\.\d+)?)% idle")
    memory = re.search(r"Memory usage:\s+(\d{1,18})K total,\s+(\d{1,18})K used", resources)
    flash = complete(report, "dir bootflash:")
    peers = complete(report, "show ntp peer-status")
    selected = re.search(r"^\s*\*\s*(?!- )\S+ +\S+ +(\d+) +\d+ +(\d+) +", peers, re.M)
    cores = complete(report, "show cores")
    data = {"Uptime": identity.get("uptime"),
            "CPU": f"{100 - float(idle):.2f}%" if idle and float(idle) <= 100 else None,
            "Memory used": _percent(memory[2], memory[1]) if memory else None,
            "Memory status": _value(resources, r"^Current memory status: *(.+)"),
            "Bootflash used": _percent(_value(flash, r"^ *(\d{1,18}) bytes used"),
                                       _value(flash, r"^ *(\d{1,18}) bytes total")),
            "Clock source": _value(complete(report, "show clock"), r"^Time source is (.+)"),
            "NTP peers": _value(peers, r"^Total peers *: *(\d+)"),
            "Selected stratum": selected[1] if selected else None, "Reach": selected[2] if selected else None,
            "Core files": len(re.findall(r"^ *\d+ +\d+ +\d+ ", cores, re.M)) if "Process-name" in cores else None}
    env = complete(report, "show environment")
    sensors = []
    for line in env.splitlines():
        fields = line.split()
        if re.match(r"^Fan(?:\d|_in_PS)", line):
            sensors.append({"component": fields[0], "state": fields[-1]})
        elif re.match(r"^\s*\d+ +\S+ +.+ W +", line):
            sensors.append({"component": "PSU " + fields[0], "state": fields[-1]})
        elif re.fullmatch(r"\s*\d+ +\S+ +-?\d+ +-?\d+ +-?\d+ +\S+\s*", line):
            sensors.append({"component": " ".join(fields[:2]), "state": fields[5],
                            "current_C": fields[4], "minor_C": fields[3], "major_C": fields[2]})
    data["Environment"] = ("Review" if any(r["state"].lower() != "ok" for r in sensors)
                           else "OK" if sensors else None)
    data["Power redundancy"] = _value(env, r"^Power Supply redundancy mode \(operational\) +(.+)")
    modules = complete(report, "show module").partition("Online Diag Status")[2]
    for slot, result in re.findall(r"^ *(\d+) +([a-zA-Z]+)", modules, re.M):
        sensors.append({"component": "Module " + slot + " diagnostics", "state": result})
    license_text = complete(report, "show license usage")
    data["License authorization"] = _value(license_text.partition("(")[0], r"^ *Status: *(.+)")
    for feature, state in re.findall(r"(?ms)^\(([\w.-]+)\):(?:(?!^\().)*?^ +Status: *([^\r\n]+)", license_text):
        sensors.append({"component": feature[:100], "state": state[:80]})
    return data, sensors[:200]


def _vpc(report):
    text = complete(report, "show vpc")
    fields = {k.strip(): v.strip()[:120] for k, _, v in
              (line.partition(":") for line in text.splitlines()) if v}
    expected = {"Peer status": "peer adjacency formed ok", "vPC keep-alive status": "peer is alive",
                "Configuration consistency status": "success", "Per-vlan consistency status": "success",
                "Type-2 consistency status": "success"}
    summary = {k: fields.get(k) for k in ("vPC domain id", "vPC role", *expected, "Number of vPCs configured")}
    links = []
    boundary = re.search(r"(?im)^vPC status[ \t]*\r?$", text)
    for match in re.finditer(r"^ *(\d+) +(Po\d+) +(\S+) +(\S+)", text, re.M):
        peer = boundary is None or match.start() < boundary.start()
        links.append({"id": match[1], "port": match[2], "state": match[3],
                      "consistency": None if peer else match[4], "type": "Peer link" if peer else "vPC"})
    count = summary["Number of vPCs configured"]
    review = any(summary[k] and summary[k].lower() != v for k, v in expected.items()) or any(
        r["state"] != "up" or r["consistency"] not in (None, "success") for r in links)
    verified = (all(summary[k] for k in expected) and any(r["type"] == "Peer link" for r in links)
                and count == str(sum(r["type"] == "vPC" for r in links)))
    summary["Assessment"] = "Review" if review else "OK" if verified else "Unverified"
    return {"summary": summary, "rows": links[:500], "total": len(links)}


def _certificates(report):
    rows = []
    name = None
    for line in complete(report, "show crypto ca certificates").splitlines():
        key = line.strip()
        if key.startswith("Trustpoint:"):
            name = key.partition(":")[2].strip()[:128]
        if re.match(r"(?i)^(?:CA )?certificate(?: \d+)?:", key):
            rows.append({"trustpoint": name, "certificate": key.rstrip(":")[:64], "expiry": None})
        if key.startswith("notAfter=") and rows:
            try:
                rows[-1]["expiry"] = datetime.strptime(key[9:].strip(), "%b %d %H:%M:%S %Y GMT").replace(tzinfo=timezone.utc)
            except ValueError:
                pass
    return certificate_summary(report, rows)


def _ports(report):
    ports = {}
    status = complete(report, "show interface status")
    start = end = None
    for line in status.splitlines():
        if line.startswith("Port ") and "Status" in line and "Vlan" in line:
            start, end = line.index("Status"), line.index("Vlan")
        if start and _PORT.match(line):
            ports[line.split()[0]] = {"status": line[start:end].strip()}
    header = []
    for line in complete(report, "show interface counters errors").splitlines():
        fields = line.split()
        if fields and fields[0] == "Port":
            header = fields[1:]
        elif header and len(fields) == len(header) + 1 and _PORT.match(line):
            row = ports.setdefault(fields[0], {})
            for label, value in zip(header, fields[1:]):
                if value.isdigit() and len(value) <= 20 and int(value):
                    row.setdefault("counters", []).append(f"{label}={value}")
    channel = None
    for line in complete(report, "show port-channel summary").splitlines():
        summary = re.match(r"^\s*\d+ +(Po\d+)\(([A-Za-z]+)\)", line)
        if summary:
            channel = summary[1]
            ports.setdefault(channel, {})["bundle"] = summary[2]
        if channel:
            for member, flag in re.findall(r"\b(Eth\d+(?:/\d+)+)\(([A-Za-z]+)\)", line):
                ports.setdefault(member, {})["bundle"] = f"{channel} ({flag})"
    return ports


def _logs(report, ports):
    groups = {}
    status = "Unavailable"
    limited = False
    for command, item in report.get("outputs", {}).items():
        if not command.startswith("show logging logfile "):
            continue
        status = item.get("status", "Unavailable")
        for line in StringIO(item.get("stdout") or ""):
            event = _EVENT.match(line)
            if not event:
                continue
            facility, level, code, body = event.groups()
            key = (facility[:64], level, code[:96])
            if len(groups) >= 5000 and key not in groups:
                limited = True
                continue
            stamp = _value(line, r"^\s*((?:\d{4} )?[a-zA-Z]{3} +\d{1,2} +[\d:.]+)")
            group = groups.setdefault(key, {"facility": key[0], "level": level, "event": key[2],
                                            "count": 0, "first": stamp})
            group["count"] += 1
            group["last"] = stamp
            if facility == "ETHPORT" and (code == "IF_UP" or code.startswith("IF_DOWN_")):
                transition = "up" if code == "IF_UP" else "down"
            elif facility == "ETH_PORT_CHANNEL" and code in {"PORT_UP", "PORT_DOWN", "PORT_SUSPENDED", "FOP_CHANGED"}:
                transition = {"PORT_UP": "joined", "PORT_DOWN": "left", "PORT_SUSPENDED": "suspended",
                              "FOP_CHANGED": "first_port_changed"}[code]
            else:
                continue
            matches = list(_PORT.finditer(body[:200]))
            if not matches:
                continue
            match = matches[-1] if transition in {"joined", "left", "suspended"} else matches[0]
            port = ("Eth" if match[1].lower().startswith("eth") else "Po") + match[2]
            if len(ports) >= 10000 and port not in ports:
                limited = True
                continue
            row = ports.setdefault(port, {})
            row[transition] = row.get(transition, 0) + 1
            row.setdefault("first", stamp)
            row["last"] = stamp
    grouped = sorted(groups.values(), key=lambda r: -r["count"])
    rows = []
    for port, row in ports.items():
        row["repeated"] = min(row.get("up", 0), row.get("down", 0)) >= 2
        if row.get("counters"):
            row["counters"] = ", ".join(row["counters"])
        rows.append({"port": port, **row})
    rows.sort(key=lambda r: (r["repeated"], bool(r.get("first")), bool(r.get("counters"))), reverse=True)
    enabled = (report.get("nxos_window") or {}).get("severity_filter") == NXOS_POLICY
    return {"enabled": enabled and status in {"success", "truncated"},
            "has_counters": bool(re.search(r"(?m)^Port +", complete(report, "show interface counters errors"))),
            "rows": rows[:500], "total": len(rows), "groups": grouped[:100], "group_count": len(groups),
            "limited": limited, "status": status, "policy": (report.get("nxos_window") or {}).get("severity_filter"),
            "counters": sum(bool(r.get("counters")) for r in rows),
            "flapping": sum(r["repeated"] for r in rows), "up": sum(r.get("up", 0) for r in rows),
            "down": sum(r.get("down", 0) for r in rows)}


def nxos_health(report, identity):
    if report.get("device", {}).get("platform") != "cisco-nxos" or report.get("mode") != "full_collection":
        return {}
    system, sensors = _system(report, identity)
    return {"system": system, "sensors": sensors, "vpc": _vpc(report),
            "certificates": _certificates(report), "ports": _logs(report, _ports(report))}


def nxos_metrics(report, identity):
    data = nxos_health(report, identity)
    if not data:
        return {}
    ports, certs = data["ports"], data["certificates"]
    metrics = {k.lower().replace(" ", "_"): v if v is not None else "Unverified"
               for k, v in data["system"].items()}
    metrics["vpc_assessment"] = data["vpc"]["summary"]["Assessment"]
    metrics["nxos_log_status"] = ports["status"]
    metrics["ports_with_counters"] = ports["counters"] if ports["has_counters"] else "Unverified"
    metrics["event_groups"] = ports["group_count"] if ports["status"] != "Unavailable" else "Unverified"
    for key in ("up", "down", "flapping"):
        metrics["port_" + key] = ports[key] if ports["enabled"] else "Unverified"
    for key in ("expired", "due", "total", "unknown"):
        metrics["cert_" + key] = certs[key] if certs["total"] else "Unverified"
    return metrics
