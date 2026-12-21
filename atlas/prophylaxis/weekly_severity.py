"""Keep syslog levels 0 through 4 before Atlas publishes weekly logs."""

import io
import re

from automation.library.atlas_f5_tmsh import LOG_TYPES, no_matching_logs


NXOS_FILTER = ' | include ".*-[0-4]-"'


_NAMES = {
    alias: level
    for level, aliases in enumerate((
        "emerg emergency emergencies panic", "alert alerts", "crit critical",
        "err error errors", "warn warning warnings", "notice notification notifications",
        "info informational information", "debug debugging",
    ))
    for alias in aliases.split()
}
_F5 = re.compile(
    r"^[ \t]*(?:" + "|".join(LOG_TYPES) + r")[ \t]+\d\d-\d\d[ \t]+"
    r"\d\d:\d\d:\d\d(?:\.\d+)?[ \t]+([a-z]+|[0-7])(?=[ \t:]|$)", re.I,
)
_NXOS = re.compile(
    r"^[ \t]*(?:(?:\d{4}[ \t]+)?[A-Za-z]{3}[ \t]+\d{1,2}[ \t]+"
    r"\d\d:\d\d:\d\d(?:\.\d+)?[ \t]+(?:[\w.:-]+[ \t]+){0,2})?"
    r"%[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*?-([0-7])-[A-Za-z0-9_-]+:",
)


def filter_weekly(text: str, *, nxos: bool, limit: int):
    """Match headers only. Preserve line endings and never save a partial line."""
    counts = {str(level): 0 for level in range(8)}
    counts["unclassified"] = 0
    if not nxos and no_matching_logs(text):
        return text, counts, False
    pattern = _NXOS if nxos else _F5
    output = io.StringIO()
    remaining = limit
    clipped = False
    for line in io.StringIO(text, newline=""):
        header = line.rstrip("\r\n")
        if not header.strip():
            continue
        match = pattern.match(header)
        if match:
            name = match[1].lower()
            level = int(name) if name.isdigit() else _NAMES.get(name)
        else:
            level = None
        if level is None:
            if nxos or not (header.strip().lower().startswith("sys::") or not header.strip("- \t")):
                counts["unclassified"] += 1
            continue
        counts[str(level)] += 1
        if level <= 4 and not clipped:
            remaining -= len(line.encode("utf-8"))
            if remaining < 0:
                clipped = True
            else:
                output.write(line)
    return output.getvalue(), counts, clipped


def severity_metadata(report, command, content):
    counts = report.get("outputs", {}).get(command, {}).get("severity_counts")
    if counts is None:
        return {}
    result = {"severity_counts": counts}
    if not content:
        if counts["unclassified"]:
            result["query_result"] = "unclassified"
        elif any(counts.values()):
            result["query_result"] = "filtered_out"
    return result
