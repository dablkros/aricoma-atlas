"""Shared projections of complete command outputs and certificate expiry."""

from collections import Counter
from datetime import datetime


def complete(report, command):
    row = report.get("outputs", {}).get(command, {})
    if row.get("status") == "success" and not row.get("truncated"):
        return row.get("stdout") or ""
    return ""


def certificate_summary(report, rows):
    try:
        anchor = datetime.fromisoformat(str(report.get("started_at")).replace("Z", "+00:00"))
        if anchor.tzinfo is None:
            anchor = None
    except ValueError:
        anchor = None
    for row in rows:
        expiry = row.pop("expiry")
        days = None
        status = "Unknown"
        if expiry and anchor:
            seconds = (expiry - anchor).total_seconds()
            days = int(seconds // 86400)
            status = ("Expired" if seconds <= 0 else "Within 30 days" if seconds <= 30 * 86400
                      else "Within 60 days" if seconds <= 60 * 86400 else "Within 90 days"
                      if seconds <= 90 * 86400 else "Over 90 days")
        row.update(expires=expiry.isoformat() if expiry else None, days=days, status=status)
    rows.sort(key=lambda row: row["expires"] or "")
    counts = Counter(row["status"] for row in rows)
    return {"rows": rows[:500], "total": len(rows), "expired": counts["Expired"],
            "unknown": counts["Unknown"], "due": sum(n for k, n in counts.items() if k.startswith("Within"))}
