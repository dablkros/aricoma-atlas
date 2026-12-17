"""Validated, secret-free VPN connection contracts."""

from datetime import datetime
from ipaddress import IPv4Address, ip_address, ip_network
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


VPNVendor = Literal["fortinet", "checkpoint", "generic"]
VPNProtocol = Literal["ipsec", "ipsec-ikev2", "ssl-vpn", "wireguard", "openvpn"]
VPNDriver = Literal[
    "strongswan", "openfortivpn", "forticlient", "checkpoint-snx", "wireguard", "openvpn"
]
VPNAuthMethod = Literal[
    "interactive_saml",
    "username_password",
    "certificate",
    "psk",
    "external_mfa",
    "external_mfa_push",
    "external_mfa_otp",
]
VPNAdministrativeStatus = Literal["planned", "enabled", "disabled"]
VPNRuntimeStatus = Literal[
    "not_deployed", "disconnected", "connecting", "connected", "degraded", "error"
]
VPNAssignmentTarget = Literal["site", "device"]


def _gateway(value: str) -> str:
    candidate = value.strip().lower()
    if not candidate or len(candidate) > 253:
        raise ValueError("gateway_host is invalid")
    try:
        return str(ip_address(candidate))
    except ValueError:
        pass
    labels = candidate.rstrip(".").split(".")
    if any(
        not label
        or len(label) > 63
        or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
        for label in labels
    ):
        raise ValueError("gateway_host is invalid")
    return candidate.rstrip(".")


def _prefixes(values: list[str]) -> list[str]:
    normalized: list[str] = []
    for value in values:
        try:
            network = ip_network(value.strip(), strict=True)
        except (AttributeError, ValueError):
            raise ValueError("allowed_prefixes contains an invalid network") from None
        rendered = str(network)
        if rendered not in normalized:
            normalized.append(rendered)
    return normalized


def public_gateway_ipv4(value: str) -> str:
    address = IPv4Address(value)
    if not address.is_global or address.is_multicast:
        raise ValueError("A public unicast gateway IPv4 address is required")
    return str(address)


class VPNConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    connection_id: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )
    name: str = Field(min_length=1, max_length=200)
    tenant_id: int = Field(gt=0)
    vendor: VPNVendor
    protocol: VPNProtocol
    driver: VPNDriver
    tunnel_type: Literal["ipsec", "ssl"] | None = None
    transport_type: Literal["auto", "kernel", "tcpt", "udp"] | None = None
    ike_version: Literal["auto", "1", "2"] | None = None
    checkpoint_browser: Literal["isolated", "ssh"] = "isolated"
    checkpoint_gateway_ipv4: str | None = None
    checkpoint_login: str | None = Field(default=None, pattern=r"^vpn_[a-zA-Z0-9_-]{1,120}$")
    checkpoint_auth_hosts: list[str] = Field(default_factory=list, max_length=64)
    gateway_host: str = Field(min_length=1, max_length=253)
    gateway_port: int | None = Field(default=None, ge=1, le=65535)
    auth_method: VPNAuthMethod
    secret_ref: str = Field(min_length=1, max_length=200)
    management_vrf_id: int = Field(gt=0)
    allowed_prefixes: list[str] = Field(max_length=128)
    administrative_status: VPNAdministrativeStatus = "planned"

    @field_validator("gateway_host")
    @classmethod
    def validate_gateway(cls, value: str) -> str:
        return _gateway(value)

    @field_validator("allowed_prefixes")
    @classmethod
    def validate_prefixes(cls, value: list[str]) -> list[str]:
        return _prefixes(value)

    @model_validator(mode="after")
    def validate_secret_reference(self):
        if self.checkpoint_browser == "ssh" and self.auth_method != "interactive_saml":
            raise ValueError("Local browser requires Check Point SAML")
        if self.checkpoint_gateway_ipv4 is not None:
            if self.driver != "checkpoint-snx" or self.auth_method != "interactive_saml":
                raise ValueError("Gateway IPv4 override requires Check Point SAML")
            public_gateway_ipv4(self.checkpoint_gateway_ipv4)
        if self.driver == "checkpoint-snx" and self.auth_method == "interactive_saml":
            expected_tunnel = {"ipsec": "ipsec", "ssl-vpn": "ssl"}.get(self.protocol)
            if not expected_tunnel or self.tunnel_type not in (None, expected_tunnel):
                raise ValueError("Check Point tunnel and protocol must match")
            self.tunnel_type = expected_tunnel
            if expected_tunnel == "ipsec":
                self.transport_type = self.transport_type or "udp"
                self.ike_version = self.ike_version or "auto"
            elif self.transport_type is not None or self.ike_version is not None:
                raise ValueError("SSL does not use IPsec options")
        elif any(v is not None for v in (self.tunnel_type, self.transport_type, self.ike_version)):
            raise ValueError("Transport settings require Check Point SAML")
        if self.protocol == "ipsec" or self.auth_method == "interactive_saml":
            if (self.vendor, self.driver, self.auth_method) != (
                "checkpoint", "checkpoint-snx", "interactive_saml"
            ):
                raise ValueError("Invalid Check Point profile")
            from atlas.vpn.checkpoint import CheckpointError, hostname
            try:
                for name in self.checkpoint_auth_hosts:
                    hostname(name)
                hostname(self.gateway_host)
            except CheckpointError:
                raise ValueError("Check Point requires a DNS name") from None
        expected = f"vpn/connections/{self.connection_id}"
        if self.secret_ref != expected:
            raise ValueError(f"secret_ref must be {expected}")
        return self


class VPNConnectionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tunnel_type: Literal["ipsec", "ssl"] | None = None
    transport_type: Literal["auto", "kernel", "tcpt", "udp"] | None = None
    ike_version: Literal["auto", "1", "2"] | None = None
    checkpoint_browser: Literal["isolated", "ssh"] | None = None

    checkpoint_gateway_ipv4: str | None = None
    checkpoint_login: str | None = Field(default=None, pattern=r"^vpn_[a-zA-Z0-9_-]{1,120}$")
    checkpoint_auth_hosts: list[str] | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    vendor: VPNVendor | None = None
    protocol: VPNProtocol | None = None
    driver: VPNDriver | None = None
    gateway_host: str | None = Field(default=None, min_length=1, max_length=253)
    gateway_port: int | None = Field(default=None, ge=1, le=65535)
    auth_method: VPNAuthMethod | None = None
    secret_ref: str | None = Field(default=None, min_length=1, max_length=200)
    management_vrf_id: int | None = Field(default=None, gt=0)
    allowed_prefixes: list[str] | None = Field(default=None, max_length=128)
    administrative_status: VPNAdministrativeStatus | None = None

    @field_validator("gateway_host")
    @classmethod
    def validate_gateway(cls, value: str | None) -> str | None:
        return _gateway(value) if value is not None else None

    @field_validator("allowed_prefixes")
    @classmethod
    def validate_prefixes(cls, value: list[str] | None) -> list[str] | None:
        return _prefixes(value) if value is not None else None


class VPNConnectionRecord(VPNConnectionCreate):
    id: UUID
    tenant_slug: str
    runtime_status: VPNRuntimeStatus = "not_deployed"
    created_at: datetime
    updated_at: datetime


class VPNConnectionPage(BaseModel):
    items: list[VPNConnectionRecord]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)


class VPNValidationResult(BaseModel):
    connection_id: str
    tenant_id: int = Field(gt=0)
    management_vrf_id: int = Field(gt=0)
    secret_available: Literal[True] | None
    administrative_status: VPNAdministrativeStatus
    runtime_status: Literal["not_deployed"]
    validation_status: Literal["valid"]


class VPNConnectivityTestRequest(BaseModel):
    """Select one NetBox device as proof that the transient tunnel carries traffic."""

    stability_test: bool = Field(default=False, strict=True)

    model_config = ConfigDict(extra="forbid")

    device_id: int = Field(gt=0)
    target_port: int = Field(default=22, ge=1, le=65535)


class CheckpointCounters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rx_bytes: int | None = Field(default=None, ge=0, lt=2**64)
    tx_bytes: int | None = Field(default=None, ge=0, lt=2**64)
    input_drop: int | None = Field(default=None, ge=0, lt=2**64)
    output_drop: int | None = Field(default=None, ge=0, lt=2**64)
    forward_drop: int | None = Field(default=None, ge=0, lt=2**64)
    tcp_out: int | None = Field(default=None, ge=0, lt=2**64)
    tcp_in: int | None = Field(default=None, ge=0, lt=2**64)
    packets: dict[str, int] | None = None

    @field_validator("packets")
    @classmethod
    def validate_packet_counts(cls, value):
        from atlas.vpn.checkpoint import DEBUG_COUNTERS
        if value is not None and any(k not in DEBUG_COUNTERS or not 0 <= v < 2**64 for k, v in value.items()):
            raise ValueError("Invalid diagnostic packet counter")
        return value


class CheckpointMeasurement(CheckpointCounters):
    method: Literal["tcp", "nc", "ssh"] = "tcp"
    rx_before: int | None = Field(default=None, ge=0, lt=2**64)
    rx_after: int | None = Field(default=None, ge=0, lt=2**64)
    tx_before: int | None = Field(default=None, ge=0, lt=2**64)
    tx_after: int | None = Field(default=None, ge=0, lt=2**64)


class CheckpointRoute(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    interface: Literal["snx-tun", "snx-xfrm"]
    source: IPv4Address
    prefix: int = Field(ge=0, le=32)
    gateway: IPv4Address | None = None
    mtu: int = Field(gt=0, le=65535)


class CheckpointDiagnostics(CheckpointCounters):
    traffic_last_known: bool | None = None
    keepalive: Literal["waiting", "confirmed", "missing", "stale", "not_applicable"]
    attempts: list[Literal["connected", "timeout", "refused", "unreachable", "nc_failed",
                           "ssh_authenticated", "ssh_auth_failed", "ssh_password_unsupported",
                           "ssh_handshake_failed", "ssh_cancelled", "ssh_failed"]] = Field(max_length=6)
    route: CheckpointRoute | None = None
    keepalive_replies: int | None = Field(default=None, ge=0, lt=2**32)
    last_rtt_us: int | None = Field(default=None, ge=0, lt=2**63)
    measurements: list[CheckpointMeasurement] = Field(default_factory=list, max_length=6)


class VPNConnectivityTestResult(BaseModel):
    diagnostics: CheckpointDiagnostics | None = None
    connection_id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    device_id: int = Field(gt=0)
    device_name: str | None = None
    target_ip: str
    target_port: int = Field(ge=1, le=65535)
    status: Literal["passed", "failed"]
    tunnel_established: bool
    transport_type: Literal["kernel", "tcpt", "udp", "ssl"] | None = None
    tunnel_interface: Literal["snx-tun", "snx-xfrm"] | None = None
    target_reachable: bool
    assigned_address: str | None = None
    disconnected: bool
    duration_ms: int = Field(ge=0)
    failure_stage: Literal[
        "validation", "worker", "ike", "child", "tunnel", "target", "cleanup"
    ] | None = None
    reason_code: str | None = Field(
        default=None,
        max_length=80,
        pattern=r"^[a-z0-9]+(?:_[a-z0-9]+)*$",
    )
    message: str = Field(min_length=1, max_length=300)

    @field_validator("target_ip")
    @classmethod
    def validate_target_ip(cls, value: str) -> str:
        try:
            address = ip_address(value)
        except ValueError:
            raise ValueError("target_ip is invalid") from None
        if address.version != 4:
            raise ValueError("target_ip must be IPv4")
        return str(address)


class VPNMFATestState(BaseModel):
    operation_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    state: Literal[
        "connecting", "waiting_for_push", "waiting_for_otp", "authenticating", "finished"
    ]
    result: VPNConnectivityTestResult | None = None


class VPNOTPRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: SecretStr = Field(repr=False)

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[0-9]{4,16}", value.get_secret_value()):
            raise ValueError("code must contain 4 to 16 digits")
        return value


class VPNAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tenant_id: int = Field(gt=0)
    connection_id: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )
    target_type: VPNAssignmentTarget
    target_ids: list[int] = Field(min_length=1, max_length=500)
    plan_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @field_validator("target_ids")
    @classmethod
    def validate_target_ids(cls, values: list[int]) -> list[int]:
        if any(isinstance(value, bool) or value <= 0 for value in values):
            raise ValueError("target_ids must contain positive integers")
        if len(set(values)) != len(values):
            raise ValueError("target_ids contains duplicates")
        return values


class VPNResolutionResult(BaseModel):
    device_id: int = Field(gt=0)
    device_name: str | None = None
    tenant_id: int = Field(gt=0)
    tenant_slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    site_id: int = Field(gt=0)
    management_ip: str
    vrf_id: int = Field(gt=0)
    connection_id: str | None = Field(
        default=None, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
    )
    connection_source: Literal["device", "site"] | None = None
    administrative_status: VPNAdministrativeStatus | None = None
    runtime_status: Literal["not_deployed"]
    resolution_status: Literal["resolved", "unmapped"]
    vendor: VPNVendor | None = None
    protocol: VPNProtocol | None = None
    driver: VPNDriver | None = None
    gateway_host: str | None = None
    gateway_port: int | None = Field(default=None, ge=1, le=65535)

    @field_validator("management_ip")
    @classmethod
    def validate_management_ip(cls, value: str) -> str:
        try:
            return str(ip_address(value))
        except ValueError:
            raise ValueError("management_ip is invalid") from None

    @model_validator(mode="after")
    def validate_resolution(self):
        resolved_values = (
            self.connection_id,
            self.connection_source,
            self.administrative_status,
            self.vendor,
            self.protocol,
            self.driver,
            self.gateway_host,
        )
        if self.resolution_status == "resolved" and any(
            value is None for value in resolved_values
        ):
            raise ValueError("resolved connection metadata is incomplete")
        if self.resolution_status == "unmapped" and any(
            value is not None for value in resolved_values
        ):
            raise ValueError("unmapped result contains connection metadata")
        return self


__all__ = [
    "VPNAssignmentRequest",
    "VPNConnectivityTestRequest",
    "VPNConnectivityTestResult",
    "VPNMFATestState",
    "VPNOTPRequest",
    "VPNConnectionCreate",
    "VPNConnectionPage",
    "VPNConnectionPatch",
    "VPNConnectionRecord",
    "VPNResolutionResult",
    "VPNValidationResult",
]
