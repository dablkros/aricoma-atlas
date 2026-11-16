"""Validated Check Point collection-profile command registry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
import yaml


REGISTRY_SCHEMA_VERSION = 1
DEFAULT_REGISTRY_PATH = (
    Path(__file__).resolve().parents[2]
    / "catalog" / "prophylaxis" / "checkpoint_commands.yaml"
)
CHECKPOINT_PLATFORM = "checkpoint-gaia"
CHECKPOINT_PROFILES = frozenset({
    "checkpoint-sms", "checkpoint-orchestrator", "checkpoint-security-group",
    "checkpoint-security-group-member", "checkpoint-gateway",
})
CHECKPOINT_PROFILE_ROLE_MAP = {
    "security-management": "checkpoint-sms",
    "security-management-server": "checkpoint-sms",
    "maestro-orchestrator": "checkpoint-orchestrator",
    "orchestrator": "checkpoint-orchestrator",
    "security-group": "checkpoint-security-group",
    "security-group-member": "checkpoint-security-group-member",
    "security-gateway": "checkpoint-gateway",
}


class CheckPointProfileError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class CheckPointParserSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    engine: Literal["ntc_textfsm", "atlas_custom", "none"]
    platform: str | None = None
    template: str | None = None
    function: str | None = None
    output_fields: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_parser(self):
        if self.engine == "ntc_textfsm":
            if self.platform != "checkpoint_gaia" or not self.template or self.function:
                raise ValueError("Check Point NTC parser requires checkpoint_gaia template")
        elif self.engine == "atlas_custom":
            if not self.function or self.platform or self.template:
                raise ValueError("custom parser requires function only")
        elif self.platform or self.template or self.function or self.output_fields:
            raise ValueError("none parser cannot declare an implementation")
        if len(set(self.output_fields)) != len(self.output_fields):
            raise ValueError("parser output fields must be unique")
        return self


class CheckPointVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    documentation: Literal["verified", "unverified"] = "unverified"
    fixture_tested: bool = False
    device_tested: bool = False
    supported_releases: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()


class CheckPointExecution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    timeout_seconds: int = Field(default=30, ge=5, le=300)
    sensitivity: Literal["normal", "sensitive", "diagnostic"] = "normal"


class CheckPointCommandDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    profiles: tuple[str, ...] = Field(min_length=1)
    shell: Literal["gaia_clish", "expert", "gaia_gclish"]
    command: str = Field(min_length=1, max_length=256)
    category: str = Field(min_length=1, max_length=64)
    priority: int = Field(ge=1, le=999)
    modes: tuple[Literal["identity", "full_collection"], ...] = Field(min_length=1)
    scopes: tuple[Literal[
        "sms", "orchestrator", "security_group", "security_group_member", "gateway"
    ], ...] = Field(min_length=1)
    enabled: bool = True
    parser: CheckPointParserSpec
    verification: CheckPointVerification = CheckPointVerification()
    execution: CheckPointExecution = CheckPointExecution()

    @model_validator(mode="after")
    def validate_definition(self):
        unknown = set(self.profiles) - CHECKPOINT_PROFILES
        if unknown:
            raise ValueError(f"unknown Check Point profiles: {sorted(unknown)}")
        if len(set(self.profiles)) != len(self.profiles):
            raise ValueError("profiles must be unique")
        return self


class CheckPointCommandCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]
    ntc_templates_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    commands: tuple[CheckPointCommandDefinition, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_catalog(self):
        ids = [item.id for item in self.commands]
        if len(set(ids)) != len(ids):
            raise ValueError("Check Point command ids must be unique")
        pairs = [
            (profile, item.command, item.shell)
            for item in self.commands if item.enabled for profile in item.profiles
        ]
        if len(set(pairs)) != len(pairs):
            raise ValueError("duplicate enabled Check Point command")
        return self


@dataclass(frozen=True, slots=True)
class ResolvedCheckPointCommand:
    id: str
    profile: str
    shell: str
    command: str
    category: str
    priority: int
    scope: str
    parser: CheckPointParserSpec
    verification: CheckPointVerification
    execution: CheckPointExecution


PROFILE_SCOPE = {
    "checkpoint-sms": "sms",
    "checkpoint-orchestrator": "orchestrator",
    "checkpoint-security-group": "security_group",
    "checkpoint-security-group-member": "security_group_member",
    "checkpoint-gateway": "gateway",
}

# A Security Group is administered through Gaia gClish, not the ordinary
# per-appliance Clish context. The transport deliberately rejects this shell
# until its entry method is verified on an authorized device; keeping the
# context explicit prevents silent execution in the wrong scope.
PROFILE_SHELL_OVERRIDES = {
    "checkpoint-security-group": {"gaia_clish": "gaia_gclish"},
}


class CheckPointCommandRegistry:
    def __init__(self, catalog: CheckPointCommandCatalog):
        self.catalog = catalog

    def resolve(self, profile: str, mode: str) -> tuple[ResolvedCheckPointCommand, ...]:
        if profile not in CHECKPOINT_PROFILES:
            return ()
        # Member-level SSH is a future opt-in diagnostic. Current collection
        # must use the Security Group management context and must not fan out
        # to physical members automatically.
        if profile == "checkpoint-security-group-member":
            return ()
        scope = PROFILE_SCOPE[profile]
        shell_overrides = PROFILE_SHELL_OVERRIDES.get(profile, {})
        resolved = [
            ResolvedCheckPointCommand(
                id=item.id, profile=profile,
                shell=shell_overrides.get(item.shell, item.shell),
                command=item.command,
                category=item.category, priority=item.priority, scope=scope,
                parser=item.parser, verification=item.verification,
                execution=item.execution,
            )
            for item in self.catalog.commands
            if item.enabled and profile in item.profiles and mode in item.modes
        ]
        return tuple(sorted(resolved, key=lambda item: (item.priority, item.id)))

    def command(self, profile: str, command: str, shell: str) -> ResolvedCheckPointCommand | None:
        for mode in ("identity", "full_collection"):
            for item in self.resolve(profile, mode):
                if item.command == command and item.shell == shell:
                    return item
        return None


def load_checkpoint_command_registry(path: str | Path = DEFAULT_REGISTRY_PATH) -> CheckPointCommandRegistry:
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Check Point command registry must be a mapping")
    return CheckPointCommandRegistry(CheckPointCommandCatalog.model_validate(payload))


def _slug(value: object) -> str | None:
    if isinstance(value, dict):
        value = value.get("slug")
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


def resolve_checkpoint_collection_profile(device: dict) -> str | None:
    """Resolve an explicit or unambiguous Check Point profile without model guessing."""
    fields = device.get("custom_fields")
    fields = fields if isinstance(fields, dict) else {}
    explicit = fields.get("atlas_collection_profile")
    explicit = explicit.get("value") if isinstance(explicit, dict) else explicit
    explicit = explicit.strip() if isinstance(explicit, str) else "auto"
    platform = _slug(device.get("platform"))
    if explicit and explicit != "auto":
        if explicit not in CHECKPOINT_PROFILES:
            raise CheckPointProfileError("unsupported_profile")
        if platform != CHECKPOINT_PLATFORM:
            raise CheckPointProfileError("incompatible_collection_profile")
        return explicit
    if platform != CHECKPOINT_PLATFORM:
        return None
    role = _slug(device.get("role") or device.get("device_role"))
    profile = CHECKPOINT_PROFILE_ROLE_MAP.get(role or "")
    if profile is None:
        raise CheckPointProfileError("unsupported_profile")
    return profile


DEFAULT_CHECKPOINT_COMMAND_REGISTRY = load_checkpoint_command_registry()

