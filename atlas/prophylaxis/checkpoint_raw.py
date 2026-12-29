"""Parser-tolerant Check Point raw collection contract."""

from __future__ import annotations

from importlib.resources import files
import re
from typing import Any

from atlas.prophylaxis.checkpoint_registry import (
    DEFAULT_CHECKPOINT_COMMAND_REGISTRY,
    ResolvedCheckPointCommand,
)
from atlas.prophylaxis.cisco_raw import CiscoRawCommandResult


CHECKPOINT_RAW_PLATFORMS = frozenset({"checkpoint-gaia"})


def checkpoint_raw_definitions(profile: str, mode: str) -> tuple[ResolvedCheckPointCommand, ...]:
    return DEFAULT_CHECKPOINT_COMMAND_REGISTRY.resolve(profile, mode)


def checkpoint_raw_commands(profile: str, mode: str) -> tuple[dict[str, Any], ...]:
    return tuple({
        "id": item.id,
        "command": item.command,
        "shell": item.shell,
        "timeout_seconds": item.execution.timeout_seconds,
        "scope": item.scope,
    } for item in checkpoint_raw_definitions(profile, mode))


def _parse_textfsm(definition: ResolvedCheckPointCommand, text: str) -> list[dict[str, Any]]:
    import textfsm

    template_name = definition.parser.template
    if template_name is None:
        raise ValueError("missing template")
    template = files("ntc_templates").joinpath("templates", template_name)
    if not template.is_file():
        raise FileNotFoundError(template_name)
    with template.open("r", encoding="utf-8") as handle:
        parser = textfsm.TextFSM(handle)
        records = parser.ParseText(text)
    headers = [str(header).casefold() for header in parser.header]
    return [dict(zip(headers, record)) for record in records]


def parse_checkpoint_uptime(text: str) -> list[dict[str, Any]]:
    units = {"day": 86400, "hour": 3600, "minute": 60, "second": 1}
    total = 0
    found = False
    for amount, unit in re.findall(
        r"(?i)(\d+)\s*(days?|hours?|minutes?|seconds?)", text,
    ):
        total += int(amount) * units[unit.casefold().rstrip("s")]
        found = True
    clock = re.search(r"(?<!\d)(\d{1,3}):(\d{2})(?::(\d{2}))?(?!\d)", text)
    if clock:
        total += int(clock.group(1)) * 3600 + int(clock.group(2)) * 60 + int(clock.group(3) or 0)
        found = True
    return [{"uptime_seconds": total}] if found else []


def _label(text: str, label: str) -> str | None:
    match = re.search(rf"(?im)^\s*{re.escape(label)}\s*:\s*(.+?)\s*$", text)
    return match.group(1).strip() if match else None


def _number(value: str | None, cast=float):
    if value is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", "."))
    return cast(float(match.group())) if match else None


def parse_checkpoint_asset_all(text: str) -> list[dict[str, Any]]:
    slots = []
    for _slot, value in re.findall(
        r"(?im)^\s*Memory Slot\s+(\d+)\s+Size\s*:\s*(\d+)\s*MB\s*$", text,
    ):
        slots.append(int(value))
    row = {
        "hardware_platform": _label(text, "Platform"),
        "model": _label(text, "Model"),
        "serial_number": _label(text, "Serial Number"),
        "cpu_model": _label(text, "CPU Model"),
        "cpu_frequency_mhz": _number(_label(text, "CPU Frequency")),
        "cpu_cores": _number(_label(text, "Number of Cores"), int),
        "cpu_hyperthreading": _label(text, "CPU Hyperthreading"),
        "disk_model": _label(text, "Disk Model"),
        "disk_capacity_gb": _number(_label(text, "Disk Capacity")),
        "memory_total_mb": _number(_label(text, "Total Memory"), int),
        "memory_slots_mb": slots,
    }
    return [{key: value for key, value in row.items() if value is not None}]


CUSTOM_PARSERS = {
    "parse_checkpoint_uptime": parse_checkpoint_uptime,
    "parse_checkpoint_asset_all": parse_checkpoint_asset_all,
}


def _normalize(definition: ResolvedCheckPointCommand, rows: list[dict[str, Any]]) -> dict[str, Any]:
    if definition.id == "checkpoint_version":
        first = rows[0]
        return {
            "category": definition.category,
            "os_name": "Check Point Gaia",
            "os_version": first.get("version") or None,
            "os_build": int(first["build"]) if str(first.get("build", "")).isdigit() else first.get("build") or None,
            "kernel_version": first.get("kernel") or None,
            "os_edition": first.get("architecture") or None,
        }
    if definition.id == "checkpoint_asset":
        return {"category": definition.category, **rows[0]}
    if definition.id == "checkpoint_uptime":
        return {"category": definition.category, **rows[0]}
    return {"category": definition.category, "items": rows}


def parse_checkpoint_command_output(
    result: CiscoRawCommandResult, *, profile: str, shell: str,
) -> CiscoRawCommandResult:
    definition = DEFAULT_CHECKPOINT_COMMAND_REGISTRY.command(profile, result.command, shell)
    shell_fields = {
        "shell_context": shell,
        "execution_scope": definition.scope if definition else None,
    }
    if result.status not in {"success", "truncated"} or not result.stdout:
        return result.model_copy(update={**shell_fields, "parsing_status": "skipped"})
    if definition is None:
        return result.model_copy(update={
            **shell_fields, "parser_status": "template_missing", "parsing_status": "no_parser",
        })
    common = {
        **shell_fields,
        "command_id": definition.id,
        "category": definition.category,
        "parser_engine": definition.parser.engine,
        "parser_platform": definition.parser.platform,
        "parser_template": definition.parser.template or (
            f"atlas:{definition.parser.function}/1.0" if definition.parser.function else None
        ),
        "parser_version": (
            DEFAULT_CHECKPOINT_COMMAND_REGISTRY.catalog.ntc_templates_version
            if definition.parser.engine == "ntc_textfsm" else "1.0"
            if definition.parser.engine == "atlas_custom" else None
        ),
    }
    if profile == "checkpoint-security-group" and result.command == "show asset all":
        # Preserve member data verbatim until we have a member-aware parser.
        return result.model_copy(update={
            **common, "parser_engine": "none", "parser_template": None,
            "parser_version": None, "parser_status": "template_missing", "parsing_status": "no_parser",
        })
    if definition.parser.engine == "none":
        return result.model_copy(update={
            **common, "parser_status": "template_missing", "parsing_status": "no_parser",
        })
    try:
        rows = (
            _parse_textfsm(definition, result.stdout)
            if definition.parser.engine == "ntc_textfsm"
            else CUSTOM_PARSERS[definition.parser.function or ""](result.stdout)
        )
    except Exception:
        return result.model_copy(update={
            **common, "parser_status": "failed", "parsing_status": "parse_error",
        })
    if not rows:
        return result.model_copy(update={
            **common, "parser_status": "failed", "parsing_status": "empty_result",
        })
    allowed = set(definition.parser.output_fields)
    if any(set(row) - allowed for row in rows):
        return result.model_copy(update={
            **common, "parser_status": "failed", "parsing_status": "parse_error",
        })
    return result.model_copy(update={
        **common, "parser_status": "parsed", "parsing_status": "success",
        "structured_data": rows, "normalized_data": _normalize(definition, rows),
    })


__all__ = [
    "CHECKPOINT_RAW_PLATFORMS", "checkpoint_raw_commands",
    "checkpoint_raw_definitions", "parse_checkpoint_asset_all",
    "parse_checkpoint_command_output", "parse_checkpoint_uptime",
]
