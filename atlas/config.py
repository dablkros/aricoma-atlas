"""Validated application settings loaded from environment variables."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import AnyHttpUrl, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from atlas import __version__


class Settings(BaseSettings):
    """Atlas API configuration.

    Environment variables use the ``ATLAS_`` prefix. Local development may
    use a repository-root ``.env`` file, which is excluded from Git.
    """

    afi_enabled: bool = False
    afi_discovery_enabled: bool = False
    afi_base_url: str = ""
    afi_ca_file: Path | None = None
    monitoring_config_file: Path = Path(".runtime/monitoring/config.yaml")
    monitoring_jobs_directory: Path = Path(".runtime/monitoring/jobs")
    monitoring_identity_file: Path = Path(".runtime/openbao-monitoring.json")
    credential_writer_identity_file: Path = Path(
        ".runtime/openbao-credential-writer.json"
    )
    vpn_profile_writer_identity_file: Path = Path('.runtime/openbao-vpn-profile-writer.json')
    vpn_worker_url: Optional[AnyHttpUrl] = None
    vpn_collector_url: Optional[AnyHttpUrl] = None
    vpn_worker_token_file: Path = Path('.runtime/vpn/worker-token')
    vpn_worker_timeout: float = Field(default=75.0, gt=5, le=180)
    monitoring_operator_token_file: Path = Path(".runtime/monitoring/operator-token")
    admin_session_ttl_seconds: int = Field(default=3600, ge=300, le=86400)
    app_name: str = Field(default="Aricoma Atlas", min_length=1, max_length=100)
    app_version: str = Field(default=__version__, min_length=1, max_length=50)
    environment: Literal["development", "test", "production"] = "development"
    api_prefix: str = "/api"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    openbao_url: AnyHttpUrl = "http://127.0.0.1:18200"
    openbao_identity_file: Path = Path(".runtime/openbao-backend.json")
    netbox_url: AnyHttpUrl = "http://127.0.0.1:8000"
    oxidized_url: AnyHttpUrl = "http://127.0.0.1:8888"
    zabbix_url: AnyHttpUrl = "http://127.0.0.1:8082/api_jsonrpc.php"
    netbox_ui_url: Optional[AnyHttpUrl] = None
    oxidized_ui_url: Optional[AnyHttpUrl] = None
    zabbix_ui_url: Optional[AnyHttpUrl] = None
    oxidized_enabled: bool = True
    zabbix_enabled: bool = True
    oxidized_inventory_file: Path = Path("/run/atlas/oxidized/router.json")
    prophylaxis_results_file: Path = Path(
        "/run/atlas/prophylaxis/results.sqlite3"
    )
    prophylaxis_runs_directory: Path = Path("/run/atlas/prophylaxis/runs")
    vpn_registry_file: Path = Path("/run/atlas/vpn/connections.sqlite3")
    prophylaxis_concurrency: int = Field(default=4, ge=1, le=32)
    prophylaxis_raw_command_max_bytes: int = Field(
        default=1_048_576,
        ge=4_096,
        le=10_485_760,
    )
    prophylaxis_run_retention: int = Field(default=100, ge=1, le=10_000)
    prophylaxis_result_retention: int = Field(
        default=10_000,
        ge=100,
        le=1_000_000,
    )
    ansible_project_dir: Path = Path("automation")
    ansible_job_timeout: int = Field(default=300, ge=1, le=1800)
    ssh_known_hosts_file: Path = Path("/run/atlas/ssh/known_hosts")
    ssh_strict_host_keys: bool = False
    ssh_connect_timeout: int = Field(default=10, ge=1, le=60)
    # Cisco SMB/Catalyst show commands can return large buffers slowly even
    # after terminal paging is disabled. Keep the per-command timeout below
    # the separate Ansible job timeout, but allow a complete prompt to return.
    ssh_command_timeout: int = Field(default=120, ge=1, le=300)
    fortios_validate_certs: bool = False
    http_connect_timeout: float = Field(default=3.0, gt=0, le=30)
    http_read_timeout: float = Field(default=10.0, gt=0, le=120)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="ATLAS_",
        case_sensitive=False,
        extra="ignore",
        frozen=True,
        validate_default=True,
    )

    @field_validator("api_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        if not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", value):
            raise ValueError(
                "api_prefix must be an absolute path without a trailing slash"
            )
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("openbao_url", "netbox_url", "oxidized_url", "zabbix_url")
    @classmethod
    def validate_dependency_url(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if value.username or value.password or value.query or value.fragment:
            raise ValueError(
                "dependency URLs must not contain credentials, query, or fragment"
            )
        return value

    @field_validator("vpn_worker_url", "vpn_collector_url")
    @classmethod
    def validate_worker_url(cls, value: Optional[AnyHttpUrl]) -> Optional[AnyHttpUrl]:
        if value is None:
            return value
        if value.scheme != "http" or value.username or value.password or value.query or value.fragment:
            raise ValueError("vpn_worker_url must be an internal HTTP origin")
        return value

    @field_validator("netbox_ui_url", "oxidized_ui_url", "zabbix_ui_url")
    @classmethod
    def validate_ui_url(cls, value: Optional[AnyHttpUrl]) -> Optional[AnyHttpUrl]:
        if value is None:
            return value
        if value.scheme != "https" or value.username or value.password:
            raise ValueError("UI URLs must use HTTPS without credentials")
        if value.query or value.fragment or value.path not in {"", "/"}:
            raise ValueError("UI URLs must identify an HTTPS origin")
        return value

    @field_validator(
        "monitoring_config_file",
        "monitoring_identity_file",
        "credential_writer_identity_file",
        "vpn_profile_writer_identity_file",
        "vpn_worker_token_file",
        "monitoring_operator_token_file",
        "openbao_identity_file",
        "oxidized_inventory_file",
        "prophylaxis_results_file",
        "vpn_registry_file",
        "ansible_project_dir",
        "ssh_known_hosts_file",
    )
    @classmethod
    def validate_runtime_file(cls, value: Path) -> Path:
        if not value.name or ".." in value.parts:
            raise ValueError("runtime path must identify a file")
        return value

    @field_validator("monitoring_jobs_directory", "prophylaxis_runs_directory")
    @classmethod
    def validate_runtime_directory(cls, value: Path) -> Path:
        if not value.name or ".." in value.parts:
            raise ValueError("runtime path must identify a directory")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return one immutable settings instance per process."""

    return Settings()
