#!/usr/bin/env python3
"""Build and deploy the containerized Atlas FastAPI backend."""

import argparse
import copy
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from atlas import __version__  # noqa: E402
from atlas.components import load_components  # noqa: E402
from atlas.openbao_client import (  # noqa: E402
    OpenBaoAuthenticationError,
    OpenBaoClient,
    OpenBaoError,
    OpenBaoNotFound,
)
from atlas.deployment import (  # noqa: E402
    ATLAS_UI_NETWORK,
    NETBOX_NETWORK,
    OPENBAO_NETWORK,
    OXIDIZED_NETWORK,
    ZABBIX_NETWORK,
    compose,
    ensure_network,
    wait_healthy,
    write_yaml,
)
from atlas.proxy import (  # noqa: E402
    load_config as load_proxy_config,
    public_service_urls,
)
from atlas.monitoring.models import (  # noqa: E402
    MonitoringError,
    load_config as load_monitoring_config,
)


CONFIG_FILE = ROOT / "deployment/backend.yaml"
MONITORING_DEFAULT_FILE = ROOT / "deployment/monitoring.default.yaml"
IMAGE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9./_-]*:[A-Za-z0-9][A-Za-z0-9._-]*")
PROJECT_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]*")
LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
OPENBAO_URL = "http://127.0.0.1:18200"
BACKEND_SECRET_PATH = "backend"
OPERATOR_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,256}")
ADMIN_BOOTSTRAP_PATH = Path(".runtime/auth/bootstrap-admin.json")
CHECKPOINT_CLI = Path("/usr/local/lib/atlas-checkpoint/cli-only")
CHECKPOINT_ORIGIN = Path("/etc/atlas/checkpoint-origin")
ADMIN_MARKER_PATH = Path(".runtime/auth/admin-configured")
PPP_DEVICE_PATH = Path("/dev/ppp")
TUN_DEVICE_PATH = Path("/dev/net/tun")


def vpn_ppp_available(path=PPP_DEVICE_PATH):
    path = Path(path)
    return not path.is_symlink() and path.is_char_device()


def vpn_tun_available(path=TUN_DEVICE_PATH):
    path = Path(path)
    return not path.is_symlink() and path.is_char_device()


def _route_probe_address(network):
    network = ipaddress.ip_network(network)
    if network.num_addresses > 2:
        return str(network.network_address + 1)
    return str(network.network_address)


def host_route_source(target, runner=subprocess.run):
    try:
        result = runner(
            ["ip", "route", "get", target],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise RuntimeError("Unable to execute ip route get for monitoring egress validation") from exc
    if result.returncode != 0:
        raise RuntimeError(f"No host route is available for monitoring target {target}")
    match = re.search(r"\bsrc\s+(\S+)", result.stdout)
    if not match:
        raise RuntimeError(f"Host route for monitoring target {target} has no source address")
    try:
        source = ipaddress.ip_address(match.group(1))
    except ValueError as exc:
        raise RuntimeError(f"Host route for monitoring target {target} has an invalid source") from exc
    if source.version != 4:
        raise RuntimeError(f"Host route for monitoring target {target} is not IPv4")
    return str(source)


def validate_monitoring_egress(path, route_source=host_route_source):
    try:
        config = load_monitoring_config(path)
    except MonitoringError as exc:
        raise RuntimeError(f"Invalid monitoring configuration: {exc.code}") from None
    monitoring = config["monitoring"]
    profiles = monitoring.get("egress_profiles")
    checks = []
    if profiles:
        for name, profile in profiles.items():
            if profile.get("proxy_name"):
                continue
            checks.extend(
                (name, network, profile["source_ip"])
                for network in profile["device_networks"]
            )
    elif monitoring.get("source_ip"):
        checks.extend(
            ("legacy-direct", network, monitoring["source_ip"])
            for network in config["allowed_device_networks"]
        )
    for name, network, expected in checks:
        target = _route_probe_address(network)
        actual = route_source(target)
        if actual != expected:
            raise RuntimeError(
                "Monitoring egress profile "
                f"{name} expects source {expected} for {network}, but the host route "
                f"to {target} selects {actual}"
            )
    return config


def load_config(path=CONFIG_FILE):
    try:
        config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RuntimeError(f"Unable to read Atlas backend configuration: {path}") from exc
    return validate_config(config)


def validate_config(raw):
    if not isinstance(raw, dict):
        raise ValueError("Atlas backend configuration must be an object")

    config = copy.deepcopy(raw)
    try:
        backend = config["backend"]
        vpn_worker = config["vpn_worker"]
        runtime = config["runtime"]
        network = config["network"]
    except KeyError as exc:
        raise ValueError(f"Missing Atlas backend configuration section: {exc.args[0]}") from None

    if not all(isinstance(section, dict) for section in (backend, vpn_worker, runtime, network)):
        raise ValueError("Atlas backend configuration sections must be objects")

    for field in ("version", "docker_image", "python_base_image", "dockerfile"):
        if not isinstance(backend.get(field), str) or not backend[field].strip():
            raise ValueError(f"backend.{field} must be a non-empty string")

    if backend["version"] != __version__:
        raise ValueError(
            "backend.version must match the Atlas package version "
            f"({__version__})"
        )

    for field in ("docker_image", "python_base_image"):
        if not IMAGE_PATTERN.fullmatch(backend[field]):
            raise ValueError(f"backend.{field} must use an explicit version tag")

    if backend.get("environment") not in {"development", "test", "production"}:
        raise ValueError("backend.environment is invalid")

    log_level = backend.get("log_level")
    if not isinstance(log_level, str) or log_level.upper() not in LOG_LEVELS:
        raise ValueError("backend.log_level is invalid")
    backend["log_level"] = log_level.upper()

    if not isinstance(backend.get("ssh_strict_host_keys"), bool):
        raise ValueError("backend.ssh_strict_host_keys must be a boolean")

    if not isinstance(backend.get("fortios_validate_certs"), bool):
        raise ValueError("backend.fortios_validate_certs must be a boolean")

    job_timeout = backend.get("ansible_job_timeout")
    if (
        isinstance(job_timeout, bool)
        or not isinstance(job_timeout, int)
        or not 1 <= job_timeout <= 1800
    ):
        raise ValueError(
            "backend.ansible_job_timeout must be an integer from 1 to 1800"
        )

    retention = backend.get("prophylaxis_result_retention")
    if (
        isinstance(retention, bool)
        or not isinstance(retention, int)
        or not 100 <= retention <= 1_000_000
    ):
        raise ValueError(
            "backend.prophylaxis_result_retention must be an integer from 100 to 1000000"
        )

    concurrency = backend.get("prophylaxis_concurrency")
    if (
        isinstance(concurrency, bool)
        or not isinstance(concurrency, int)
        or not 1 <= concurrency <= 32
    ):
        raise ValueError(
            "backend.prophylaxis_concurrency must be an integer from 1 to 32"
        )

    raw_command_max_bytes = backend.get(
        "prophylaxis_raw_command_max_bytes", 1_048_576
    )
    if (
        isinstance(raw_command_max_bytes, bool)
        or not isinstance(raw_command_max_bytes, int)
        or not 4_096 <= raw_command_max_bytes <= 10_485_760
    ):
        raise ValueError(
            "backend.prophylaxis_raw_command_max_bytes must be an integer "
            "from 4096 to 10485760"
        )

    run_retention = backend.get("prophylaxis_run_retention", 100)
    if (
        isinstance(run_retention, bool)
        or not isinstance(run_retention, int)
        or not 1 <= run_retention <= 10_000
    ):
        raise ValueError(
            "backend.prophylaxis_run_retention must be an integer from 1 to 10000"
        )

    dockerfile = Path(backend["dockerfile"])
    if dockerfile.is_absolute() or ".." in dockerfile.parts:
        raise ValueError("backend.dockerfile must be a safe repository-relative path")

    for field in ("docker_image", "dockerfile"):
        if not isinstance(vpn_worker.get(field), str) or not vpn_worker[field].strip():
            raise ValueError(f"vpn_worker.{field} must be a non-empty string")
    if not IMAGE_PATTERN.fullmatch(vpn_worker["docker_image"]):
        raise ValueError("vpn_worker.docker_image must use an explicit version tag")
    worker_dockerfile = Path(vpn_worker["dockerfile"])
    if worker_dockerfile.is_absolute() or ".." in worker_dockerfile.parts:
        raise ValueError("vpn_worker.dockerfile must be a safe repository-relative path")
    for field, minimum, maximum in (
        ("connect_timeout", 10, 120),
        ("mfa_timeout", 30, 300),
        ("target_timeout", 1, 30),
    ):
        value = vpn_worker.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise ValueError(f"vpn_worker.{field} must be an integer from {minimum} to {maximum}")

    runtime_directory = Path(str(runtime.get("directory", "")))
    if (
        runtime_directory.is_absolute()
        or ".." in runtime_directory.parts
        or len(runtime_directory.parts) < 2
        or runtime_directory.parts[0] != ".runtime"
    ):
        raise ValueError("runtime.directory must be below .runtime/")

    project = runtime.get("compose_project")
    if not isinstance(project, str) or not PROJECT_PATTERN.fullmatch(project):
        raise ValueError("runtime.compose_project is invalid")

    timeout = runtime.get("startup_timeout")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise ValueError("runtime.startup_timeout must be a positive integer")

    try:
        address = ipaddress.ip_address(network["listen_address"])
    except (KeyError, ValueError) as exc:
        raise ValueError("network.listen_address must be a valid IP address") from exc
    if not address.is_loopback:
        raise ValueError("Atlas backend may only publish on a loopback address")
    network["listen_address"] = str(address)

    for field in ("host_port", "container_port"):
        port = network.get(field)
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError(f"network.{field} must be an integer from 1 to 65535")

    return config


def runtime_path(config, root=ROOT):
    return Path(root) / config["runtime"]["directory"]


def _validate_operator_token(value):
    if not isinstance(value, str) or not OPERATOR_TOKEN_PATTERN.fullmatch(value):
        raise RuntimeError("Atlas operator token has an invalid format")
    return value


def _read_local_operator_token(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Monitoring operator token is not a regular file")
    try:
        value = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError("Unable to read the monitoring operator token") from exc
    if value.endswith("\n"):
        value = value[:-1]
    return _validate_operator_token(value)


def _materialize_operator_token(path, token):
    token = _validate_operator_token(token)
    if path.exists() and path.is_symlink():
        raise RuntimeError("Monitoring operator token cannot be a symlink")
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def sync_backend_operator_token(root=ROOT, client=None):
    """Reconcile the shared Atlas operator token to its runtime file."""
    root = Path(root).resolve()
    runtime_base = root / ".runtime"
    if runtime_base.is_symlink():
        raise RuntimeError(f"Atlas runtime cannot be a symlink: {runtime_base}")
    monitoring_directory = runtime_base / "monitoring"
    if monitoring_directory.is_symlink():
        raise RuntimeError("Monitoring runtime cannot be a symlink")
    if runtime_base.resolve() not in monitoring_directory.resolve().parents:
        raise RuntimeError("Monitoring runtime escaped the protected runtime directory")
    monitoring_directory.mkdir(parents=True, exist_ok=True)
    os.chmod(monitoring_directory, 0o700)
    token_file = monitoring_directory / "operator-token"
    identity_file = root / ".runtime/openbao-approle.json"
    client = client or OpenBaoClient(
        os.environ.get("OPENBAO_URL", OPENBAO_URL),
        timeout=15,
    )

    try:
        openbao_token = client.login_from_identity(identity_file)
    except OpenBaoError as exc:
        raise RuntimeError(
            "Atlas deployer cannot authenticate to OpenBao while reconciling "
            "the Atlas operator token"
        ) from exc

    try:
        try:
            backend_secret, metadata = client.kv_read_with_metadata(
                openbao_token,
                BACKEND_SECRET_PATH,
                mount="atlas",
            )
        except OpenBaoNotFound:
            backend_secret = None
            metadata = None
        except OpenBaoError as exc:
            raise RuntimeError(
                "Unable to read the Atlas backend secret from OpenBao"
            ) from exc

        if backend_secret is not None and "operator_token" in backend_secret:
            operator_token = _validate_operator_token(
                backend_secret.get("operator_token")
            )
        else:
            if token_file.exists() or token_file.is_symlink():
                operator_token = _read_local_operator_token(token_file)
            else:
                operator_token = secrets.token_urlsafe(32)

            if backend_secret is None:
                updated_secret = {"operator_token": operator_token}
                cas = 0
            else:
                if not isinstance(metadata, dict):
                    raise RuntimeError("OpenBao backend secret metadata is invalid")
                version = metadata.get("version")
                if (
                    isinstance(version, bool)
                    or not isinstance(version, int)
                    or version < 1
                ):
                    raise RuntimeError("OpenBao backend secret version is invalid")
                updated_secret = dict(backend_secret)
                updated_secret["operator_token"] = operator_token
                cas = version

            try:
                client.kv_write(
                    openbao_token,
                    BACKEND_SECRET_PATH,
                    updated_secret,
                    mount="atlas",
                    cas=cas,
                )
            except OpenBaoError as exc:
                raise RuntimeError(
                    "Unable to store the Atlas operator token in OpenBao"
                ) from exc

        _materialize_operator_token(token_file, operator_token)
    finally:
        try:
            client.revoke_self(openbao_token)
        except OpenBaoError as exc:
            raise RuntimeError(
                "Atlas operator token was reconciled, but the OpenBao "
                "deployment token could not be revoked"
            ) from exc

    return token_file


def sync_admin_bootstrap(root=ROOT, client=None):
    """Move one-time administrator login and recovery records into OpenBao."""
    root = Path(root).resolve()
    bootstrap = root / ADMIN_BOOTSTRAP_PATH
    marker = root / ADMIN_MARKER_PATH
    if marker.is_file() and not bootstrap.exists():
        return marker
    if bootstrap.is_symlink():
        raise RuntimeError("Administrator bootstrap cannot be a symlink")
    if not bootstrap.is_file():
        print(
            "[WARN] Atlas administrator is not configured; privileged human login "
            "will remain unavailable until 'sudo atlasctl admin bootstrap' and a "
            "subsequent deploy"
        )
        return None
    try:
        record = json.loads(bootstrap.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("Administrator bootstrap is invalid") from exc
    username = record.get("username") if isinstance(record, dict) else None
    if not isinstance(record, dict) or (
        record.get("schema_version") != 1
        or not isinstance(username, str)
        or not re.fullmatch(r"[a-z][a-z0-9_.-]{2,63}", username)
        or record.get("role") != "admin"
        or record.get("active") is not True
        or not isinstance(record.get("password_hash"), str)
        or not record["password_hash"].startswith("$argon2id$")
        or not isinstance(record.get("recovery_password"), str)
        or len(record["recovery_password"]) < 14
    ):
        raise RuntimeError("Administrator bootstrap schema is invalid")

    login_record = {
        key: value
        for key, value in record.items()
        if key != "recovery_password"
    }
    recovery_record = {
        "schema_version": 1,
        "username": username,
        "password": record["recovery_password"],
    }

    identity_file = root / ".runtime/openbao-approle.json"
    client = client or OpenBaoClient(
        os.environ.get("OPENBAO_URL", OPENBAO_URL), timeout=15
    )
    try:
        token = client.login_from_identity(identity_file)
    except OpenBaoError as exc:
        raise RuntimeError(
            "Atlas deployer cannot authenticate while provisioning the administrator"
        ) from exc
    secret_path = f"auth/local/users/{username}"
    try:
        try:
            existing = client.kv_read(token, secret_path, mount="atlas")
        except OpenBaoNotFound:
            existing = None
        if existing is None:
            client.kv_write(token, secret_path, login_record, mount="atlas", cas=0)
        elif existing != login_record:
            raise RuntimeError(
                f"Administrator '{username}' already exists with different data; "
                "refusing to overwrite it"
            )

        client.kv_write(
            token,
            f"auth/recovery/users/{username}",
            recovery_record,
            mount="atlas",
            cas=0,
        )

        marker.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(marker.parent, 0o700)
        temporary = marker.with_name(f".{marker.name}.{secrets.token_hex(8)}.tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"schema_version": 1, "username": username}) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, marker)
            os.chmod(marker, 0o600)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        bootstrap.unlink()
    except OpenBaoError as exc:
        raise RuntimeError("Unable to store the Atlas administrator in OpenBao") from exc
    finally:
        try:
            client.revoke_self(token)
        except OpenBaoError as exc:
            raise RuntimeError(
                "Administrator was reconciled, but the deployment token could not be revoked"
            ) from exc
    return marker


def verify_admin_backend_access(root=ROOT, client=None):
    """Fail with an actionable message when an upgraded policy is still stale."""
    root = Path(root).resolve()
    marker = root / ADMIN_MARKER_PATH
    if not marker.is_file():
        return
    try:
        marker_data = json.loads(marker.read_text(encoding="utf-8"))
        username = marker_data["username"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise RuntimeError("Administrator configured marker is invalid") from exc
    client = client or OpenBaoClient(
        os.environ.get("OPENBAO_URL", OPENBAO_URL), timeout=15
    )
    identity = root / ".runtime/openbao-backend.json"
    try:
        token = client.login_from_identity(identity)
        client.kv_read(token, f"auth/local/users/{username}", mount="atlas")
    except OpenBaoAuthenticationError as exc:
        raise RuntimeError(
            "Atlas backend policy cannot read administrator identities. Run "
            "'sudo atlasctl openbao', reconcile Atlas backend roles with the "
            "required unseal shares, then deploy again"
        ) from exc
    except OpenBaoError as exc:
        raise RuntimeError("Unable to verify Atlas administrator access") from exc
    finally:
        if "token" in locals():
            try:
                client.revoke_self(token)
            except OpenBaoError as exc:
                raise RuntimeError(
                    "Administrator access was verified, but the backend token "
                    "could not be revoked"
                ) from exc


def afi_settings(root):
    """The optional runtime file contains an address and flags, never tokens."""
    path = root / ".runtime/afi.yaml"
    if path.is_symlink():
        raise ValueError("Invalid AFI configuration path")
    if not path.exists():
        return {}
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if (not isinstance(config, dict) or set(config) - {"ip", "enabled", "discovery_enabled"}
            or any(type(config.get(k, False)) is not bool for k in ("enabled", "discovery_enabled"))):
        raise ValueError("Invalid AFI configuration")
    if not config.get("enabled", True):
        return {}
    address = config.get("ip")
    if not isinstance(address, str) or not re.fullmatch(r"[a-zA-Z0-9.-]+", address):
        raise ValueError("Expected AFI IPv4 address or DNS name")
    if re.fullmatch(r"[0-9.]+", address):
        ipaddress.IPv4Address(address)
    return {
        "ATLAS_AFI_ENABLED": "true",
        "ATLAS_AFI_BASE_URL": "https://" + address,
        "ATLAS_AFI_DISCOVERY_ENABLED": str(config.get("discovery_enabled", False)).lower(),
    }


def prepare_runtime(
    config, root=ROOT, ui_urls=None, selection=None, *, ppp_device_available=None,
    tun_device_available=None,
):
    root = Path(root).resolve()
    backend = config["backend"]
    if ppp_device_available is None:
        ppp_device_available = vpn_ppp_available()
    if not isinstance(ppp_device_available, bool):
        raise ValueError("ppp_device_available must be a boolean")
    if tun_device_available is None:
        tun_device_available = vpn_tun_available()
    if not isinstance(tun_device_available, bool):
        raise ValueError("tun_device_available must be a boolean")
    selection = selection or load_components(root / ".runtime/components.yaml")
    required_ui_urls = set(selection.ingress_services)
    if not isinstance(ui_urls, dict) or set(ui_urls) - {"atlas"} != required_ui_urls:
        raise RuntimeError(
            "Atlas backend UI URLs do not match the selected components"
        )
    if any(
        not isinstance(value, str) or not value.startswith("https://")
        for value in ui_urls.values()
    ):
        raise RuntimeError("Atlas backend UI URLs must use HTTPS")
    runtime_base = root / ".runtime"
    if runtime_base.is_symlink():
        raise RuntimeError(f"Atlas runtime cannot be a symlink: {runtime_base}")
    runtime = runtime_path(config, root)
    if runtime.is_symlink():
        raise RuntimeError(f"Atlas backend runtime cannot be a symlink: {runtime}")
    if runtime_base.resolve() not in runtime.resolve().parents:
        raise RuntimeError("Atlas backend runtime escaped the protected runtime directory")
    runtime.mkdir(parents=True, exist_ok=True)
    os.chmod(runtime, 0o700)

    dockerfile = (root / config["backend"]["dockerfile"]).resolve()
    if root not in dockerfile.parents or not dockerfile.is_file():
        raise RuntimeError(f"Atlas backend Dockerfile not found: {dockerfile}")
    worker_dockerfile = (root / config["vpn_worker"]["dockerfile"]).resolve()
    if root not in worker_dockerfile.parents or not worker_dockerfile.is_file():
        raise RuntimeError(f"Atlas VPN worker Dockerfile not found: {worker_dockerfile}")

    identity_file = root / ".runtime/openbao-backend.json"
    if identity_file.is_symlink() or not identity_file.is_file():
        raise RuntimeError(
            "Atlas backend AppRole identity is missing or is not a regular file"
        )

    monitoring_identity_file = root / ".runtime/openbao-monitoring.json"
    if monitoring_identity_file.is_symlink() or not monitoring_identity_file.is_file():
        raise RuntimeError(
            "Atlas monitoring provisioner AppRole identity is missing or is not a regular file"
        )

    credential_writer_identity_file = (
        root / ".runtime/openbao-credential-writer.json"
    )
    if (
        credential_writer_identity_file.is_symlink()
        or not credential_writer_identity_file.is_file()
    ):
        raise RuntimeError(
            "Atlas credential writer AppRole identity is missing or is not a regular file"
        )

    vpn_profile_writer_identity_file = root / ".runtime/openbao-vpn-profile-writer.json"
    if vpn_profile_writer_identity_file.is_symlink():
        raise RuntimeError("Atlas VPN profile writer AppRole identity cannot be a symlink")

    vpn_worker_identity_file = root / ".runtime/openbao-vpn-worker.json"
    if vpn_worker_identity_file.is_symlink() or not vpn_worker_identity_file.is_file():
        raise RuntimeError("Atlas VPN worker AppRole identity is missing or invalid")
    if vpn_worker_identity_file.stat().st_gid != os.getegid():
        raise RuntimeError("Atlas VPN worker AppRole identity has an unexpected group")
    os.chmod(vpn_worker_identity_file, 0o640)

    monitoring_directory = root / ".runtime/monitoring"
    if monitoring_directory.is_symlink():
        raise RuntimeError("Monitoring runtime cannot be a symlink")
    if runtime_base.resolve() not in monitoring_directory.resolve().parents:
        raise RuntimeError("Monitoring runtime escaped the protected runtime directory")
    monitoring_directory.mkdir(parents=True, exist_ok=True)
    os.chmod(monitoring_directory, 0o700)
    monitoring_jobs = monitoring_directory / "jobs"
    if monitoring_jobs.is_symlink():
        raise RuntimeError("Monitoring jobs directory cannot be a symlink")
    monitoring_jobs.mkdir(parents=True, exist_ok=True)
    os.chmod(monitoring_jobs, 0o700)
    monitoring_trust = monitoring_directory / "trust"
    if monitoring_trust.is_symlink():
        raise RuntimeError("Monitoring trust directory cannot be a symlink")
    monitoring_trust.mkdir(parents=True, exist_ok=True)
    os.chmod(monitoring_trust, 0o700)

    monitoring_config = monitoring_directory / "config.yaml"
    if not monitoring_config.exists():
        if not MONITORING_DEFAULT_FILE.is_file():
            raise RuntimeError("Safe monitoring default configuration is missing")
        monitoring_config.write_text(
            MONITORING_DEFAULT_FILE.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    if monitoring_config.is_symlink() or not monitoring_config.is_file():
        raise RuntimeError("Monitoring configuration is not a regular file")
    os.chmod(monitoring_config, 0o600)
    validate_monitoring_egress(monitoring_config)

    monitoring_operator_token = monitoring_directory / "operator-token"
    if monitoring_operator_token.is_symlink() or not monitoring_operator_token.is_file():
        raise RuntimeError(
            "Monitoring operator token is missing; reconcile it from OpenBao first"
        )
    _read_local_operator_token(monitoring_operator_token)
    os.chmod(monitoring_operator_token, 0o600)

    known_hosts_file = root / ".runtime/oxidized/ssh/known_hosts"
    if (
        backend["ssh_strict_host_keys"]
        and (known_hosts_file.is_symlink() or not known_hosts_file.is_file())
    ):
        raise RuntimeError("Shared SSH known_hosts is not prepared")

    inventory_directory = Path(
        os.environ.get("ATLAS_OXIDIZED_RUN_DIR", "/run/atlas/oxidized")
    )
    if selection.enabled("oxidized"):
        if not inventory_directory.is_absolute():
            raise RuntimeError("ATLAS_OXIDIZED_RUN_DIR must be an absolute path")
        inventory_file = inventory_directory / "router.json"
        if inventory_directory.is_symlink() or not inventory_file.is_file():
            raise RuntimeError("Oxidized runtime inventory is not prepared")

    prophylaxis_directory = root / ".runtime/prophylaxis"
    if prophylaxis_directory.is_symlink():
        raise RuntimeError("Profylaxia runtime cannot be a symlink")
    if runtime_base.resolve() not in prophylaxis_directory.resolve().parents:
        raise RuntimeError("Profylaxia runtime escaped the protected runtime directory")
    prophylaxis_directory.mkdir(parents=True, exist_ok=True)
    os.chmod(prophylaxis_directory, 0o700)

    vpn_directory = root / ".runtime/vpn"
    if vpn_directory.is_symlink():
        raise RuntimeError("VPN registry runtime cannot be a symlink")
    if runtime_base.resolve() not in vpn_directory.resolve().parents:
        raise RuntimeError("VPN registry runtime escaped the protected runtime directory")
    vpn_directory.mkdir(parents=True, exist_ok=True)
    os.chmod(vpn_directory, 0o700)
    vpn_worker_token_file = vpn_directory / "worker-token"
    if vpn_worker_token_file.is_symlink():
        raise RuntimeError("VPN worker token cannot be a symlink")
    if not vpn_worker_token_file.exists():
        _materialize_operator_token(vpn_worker_token_file, secrets.token_urlsafe(48))
    _read_local_operator_token(vpn_worker_token_file)
    if vpn_worker_token_file.stat().st_gid != os.getegid():
        raise RuntimeError("VPN worker token has an unexpected group")
    os.chmod(vpn_worker_token_file, 0o640)

    inventory_config = root / ".runtime/inventory.yaml"
    inventory_device_types = root / ".runtime/inventory/device-types"
    inventory_device_types.mkdir(parents=True, exist_ok=True)
    os.chmod(inventory_device_types, 0o750)

    built_catalog = root / "build"
    built_device_types = built_catalog / "device-types"
    catalog_report = built_catalog / "catalog-report.json"
    upstream_device_types = root / "devicetype-library/device-types"
    if (
        built_catalog.is_symlink()
        or built_device_types.is_symlink()
        or not built_device_types.is_dir()
    ):
        raise RuntimeError("Built Device Type catalog is missing or invalid")
    if catalog_report.is_symlink() or not catalog_report.is_file():
        raise RuntimeError("Device Type catalog report is missing")
    if upstream_device_types.is_symlink() or not upstream_device_types.is_dir():
        raise RuntimeError("Pinned upstream Device Type catalog is missing or invalid")

    runtime_user = os.geteuid()
    runtime_group = os.getegid()
    if runtime_user == 0:
        raise RuntimeError(
            "Atlas backend deployment must run as the Atlas service user"
        )

    network = config["network"]
    healthcheck = (
        "import json,urllib.request; "
        f"response=urllib.request.urlopen('http://127.0.0.1:{network['container_port']}/api/health', timeout=2); "
        "data=json.load(response); "
        "assert response.status == 200 and data.get('status') == 'ok'"
    )
    volumes = [
        f"{identity_file}:/run/secrets/atlas-backend.json:ro",
        f"{monitoring_identity_file}:/run/secrets/atlas-monitoring.json:ro",
        f"{credential_writer_identity_file}:/run/secrets/atlas-credential-writer.json:ro",
        f"{monitoring_config}:/run/secrets/atlas-monitoring-config.yaml:ro",
        f"{monitoring_operator_token}:/run/secrets/atlas-monitoring-operator-token:ro",
        f"{monitoring_jobs}:/run/atlas/monitoring/jobs:rw",
        f"{monitoring_trust}:/run/atlas/monitoring/trust:ro",
        f"{prophylaxis_directory}:/run/atlas/prophylaxis:rw",
        f"{vpn_directory}:/run/atlas/vpn:rw",
        f"{vpn_worker_token_file}:/run/secrets/atlas-vpn-worker-token:ro",
        f"{inventory_device_types}:/run/atlas/inventory/device-types:rw",
        f"{built_catalog}:/app/build:ro",
        f"{upstream_device_types}:/app/devicetype-library/device-types:ro",
    ]
    if vpn_profile_writer_identity_file.is_file():
        volumes.append(f"{vpn_profile_writer_identity_file}:/run/secrets/atlas-vpn-profile-writer.json:ro")
    if inventory_config.is_file():
        volumes.append(f"{inventory_config}:/run/atlas/inventory/config.yaml:ro")
    if selection.enabled("oxidized"):
        volumes.append(f"{inventory_directory}:/run/atlas/oxidized:rw")
    # F5 always verifies its peer, even on mixed deployments with legacy defaults.
    mount_host_keys = known_hosts_file.is_file() and not known_hosts_file.is_symlink()
    if mount_host_keys:
        volumes.append(
            f"{known_hosts_file}:/run/atlas/ssh/known_hosts:ro"
        )

    environment = {
        "ATLAS_APP_VERSION": backend["version"],
        "ATLAS_ENVIRONMENT": backend["environment"],
        "ATLAS_LOG_LEVEL": backend["log_level"],
        "ATLAS_OPENBAO_URL": "http://atlas-openbao:8200",
        "ATLAS_OPENBAO_IDENTITY_FILE": "/run/secrets/atlas-backend.json",
        "ATLAS_MONITORING_IDENTITY_FILE": "/run/secrets/atlas-monitoring.json",
        "ATLAS_CREDENTIAL_WRITER_IDENTITY_FILE": "/run/secrets/atlas-credential-writer.json",
        "ATLAS_VPN_PROFILE_WRITER_IDENTITY_FILE": "/run/secrets/atlas-vpn-profile-writer.json",
        "ATLAS_MONITORING_CONFIG_FILE": "/run/secrets/atlas-monitoring-config.yaml",
        "ATLAS_MONITORING_OPERATOR_TOKEN_FILE": "/run/secrets/atlas-monitoring-operator-token",
        "ATLAS_MONITORING_JOBS_DIRECTORY": "/run/atlas/monitoring/jobs",
        "ATLAS_NETBOX_URL": "http://atlas-netbox:8080",
        "ATLAS_NETBOX_UI_URL": ui_urls["netbox"],
        "ATLAS_INVENTORY_CONFIG": "/run/atlas/inventory/config.yaml",
        "ATLAS_INVENTORY_DEVICE_TYPES": "/run/atlas/inventory/device-types",
        "ATLAS_INVENTORY_TRUST_MOUNTED_CATALOG": "true",
        "ATLAS_OXIDIZED_ENABLED": str(selection.enabled("oxidized")).lower(),
        "ATLAS_ZABBIX_ENABLED": str(selection.enabled("zabbix")).lower(),
        "ATLAS_PROPHYLAXIS_RESULTS_FILE": "/run/atlas/prophylaxis/results.sqlite3",
        "ATLAS_PROPHYLAXIS_RUNS_DIRECTORY": "/run/atlas/prophylaxis/runs",
        "ATLAS_VPN_REGISTRY_FILE": "/run/atlas/vpn/connections.sqlite3",
        "ATLAS_VPN_WORKER_URL": "http://vpn-worker:8090",
        "ATLAS_VPN_COLLECTOR_URL": "http://vpn-worker:8091",
        "ATLAS_VPN_WORKER_TOKEN_FILE": "/run/secrets/atlas-vpn-worker-token",
        "ATLAS_VPN_WORKER_TIMEOUT": str(
            max(
                config["vpn_worker"]["connect_timeout"],
                config["vpn_worker"]["mfa_timeout"],
            )
            + config["vpn_worker"]["target_timeout"]
            + 20
        ),
        "ATLAS_PROPHYLAXIS_RESULT_RETENTION": str(backend["prophylaxis_result_retention"]),
        "ATLAS_PROPHYLAXIS_CONCURRENCY": str(backend["prophylaxis_concurrency"]),
        "ATLAS_PROPHYLAXIS_RAW_COMMAND_MAX_BYTES": str(
            backend.get("prophylaxis_raw_command_max_bytes", 1_048_576)
        ),
        "ATLAS_PROPHYLAXIS_RUN_RETENTION": str(
            backend.get("prophylaxis_run_retention", 100)
        ),
        "ATLAS_ANSIBLE_PROJECT_DIR": "/app/automation",
        "ATLAS_ANSIBLE_JOB_TIMEOUT": str(backend["ansible_job_timeout"]),
        "ATLAS_SSH_KNOWN_HOSTS_FILE": "/run/atlas/ssh/known_hosts",
        "ATLAS_SSH_STRICT_HOST_KEYS": str(backend["ssh_strict_host_keys"]).lower(),
        "ATLAS_FORTIOS_VALIDATE_CERTS": str(backend["fortios_validate_certs"]).lower(),
    }
    afi = afi_settings(root)
    environment.update(afi)
    ca = root / ".runtime/afi-ca.pem"
    if afi and ca.is_symlink():
        raise ValueError("Invalid AFI CA file")
    if afi and ca.is_file():
        volumes.append(f"{ca}:/run/secrets/afi-ca.pem:ro")
        environment["ATLAS_AFI_CA_FILE"] = "/run/secrets/afi-ca.pem"
    if selection.enabled("oxidized"):
        environment.update({
            "ATLAS_OXIDIZED_URL": "http://atlas-oxidized:8888",
            "ATLAS_OXIDIZED_UI_URL": ui_urls["oxidized"],
            "ATLAS_OXIDIZED_INVENTORY_FILE": "/run/atlas/oxidized/router.json",
        })
    if selection.enabled("zabbix"):
        environment.update({
            "ATLAS_ZABBIX_URL": "http://atlas-zabbix-web:8080/api_jsonrpc.php",
            "ATLAS_ZABBIX_UI_URL": ui_urls["zabbix"],
        })
    if CHECKPOINT_ORIGIN.is_file() or "atlas" in ui_urls:
        origin = CHECKPOINT_ORIGIN.read_text().strip() if CHECKPOINT_ORIGIN.is_file() else ui_urls["atlas"].rstrip("/")
        if "atlas" in ui_urls and origin != ui_urls["atlas"].rstrip("/"):
            raise ValueError(f"Set {CHECKPOINT_ORIGIN} to {ui_urls['atlas'].rstrip('/')}")
        if not re.fullmatch(r"https://[a-z0-9.-]+(:[0-9]{1,5})?", origin):
            raise ValueError("Invalid Check Point origin")
        environment["ATLAS_CHECKPOINT_ORIGIN"] = origin
    if CHECKPOINT_CLI.is_file():
        if network["listen_address"] != "127.0.0.1" or network["host_port"] != 8081:
            raise ValueError("Check Point CLI requires the loopback backend at 127.0.0.1:8081")
        environment["ATLAS_CHECKPOINT_CLI"] = "1"
    if "ATLAS_CHECKPOINT_CLI" in environment or "ATLAS_CHECKPOINT_ORIGIN" in environment:
        volumes.append("/run/atlas-checkpoint:/run/atlas-checkpoint:ro")
    service_networks = {"openbao": {}, "netbox": {}, "vpn_control": {}}
    external_networks = {
        "openbao": {"external": True, "name": OPENBAO_NETWORK},
        "netbox": {"external": True, "name": NETBOX_NETWORK},
        "vpn_control": {"internal": True},
    }
    if "atlas" in ui_urls:
        if network["container_port"] != 8000:
            raise ValueError("Atlas HTTPS requires backend container_port 8000")
        service_networks["atlas_ui"] = {"aliases": ["atlas-operations"]}
        external_networks["atlas_ui"] = {"external": True, "name": ATLAS_UI_NETWORK}
    if selection.enabled("oxidized"):
        service_networks["oxidized"] = {}
        external_networks["oxidized"] = {"external": True, "name": OXIDIZED_NETWORK}
    if selection.enabled("zabbix"):
        service_networks["zabbix"] = {}
        external_networks["zabbix"] = {"external": True, "name": ZABBIX_NETWORK}

    compose_file = runtime / "docker-compose.yml"
    write_yaml(
        compose_file,
        {
            "services": {
                "backend": {
                    "image": backend["docker_image"],
                    "build": {
                        "context": str(root),
                        "dockerfile": backend["dockerfile"],
                        "args": {
                            "ATLAS_VERSION": backend["version"],
                            "PYTHON_BASE_IMAGE": backend["python_base_image"],
                        },
                    },
                    "restart": "unless-stopped",
                    "init": True,
                    "environment": environment,
                    "user": f"{runtime_user}:{runtime_group}",
                    "volumes": volumes,
                    "networks": service_networks,
                    "ports": [
                        f"{network['listen_address']}:{network['host_port']}:{network['container_port']}"
                    ],
                    "read_only": True,
                    "tmpfs": ["/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777"],
                    "cap_drop": ["ALL"],
                    "security_opt": ["no-new-privileges:true"],
                    "pids_limit": 256,
                    "healthcheck": {
                        "test": ["CMD", "python", "-c", healthcheck],
                        "interval": "5s",
                        "timeout": "3s",
                        "retries": 20,
                        "start_period": "10s",
                    },
                },
                "vpn-worker": {
                    "image": config["vpn_worker"]["docker_image"],
                    "build": {
                        "context": str(root),
                        "dockerfile": config["vpn_worker"]["dockerfile"],
                    },
                    "restart": "unless-stopped",
                    "init": True,
                    "group_add": [str(runtime_group)],
                    "environment": {
                        "ATLAS_OPENBAO_URL": "http://atlas-openbao:8200",
                        "ATLAS_VPN_WORKER_IDENTITY_FILE": "/run/secrets/atlas-vpn-worker.json",
                        "ATLAS_VPN_WORKER_TOKEN_FILE": "/run/secrets/atlas-vpn-worker-token",
                        "ATLAS_VPN_CONNECT_TIMEOUT": str(config["vpn_worker"]["connect_timeout"]),
                        "ATLAS_VPN_MFA_TIMEOUT": str(config["vpn_worker"]["mfa_timeout"]),
                        "ATLAS_VPN_TARGET_TIMEOUT": str(config["vpn_worker"]["target_timeout"]),
                        "ATLAS_VPN_SESSION_TIMEOUT": "3600",
                    },
                    "volumes": [
                        f"{vpn_worker_identity_file}:/run/secrets/atlas-vpn-worker.json:ro",
                        f"{vpn_worker_token_file}:/run/secrets/atlas-vpn-worker-token:ro",
                    ],
                    **({"devices": [
                        *(["/dev/ppp:/dev/ppp"] if ppp_device_available else []),
                        *(["/dev/net/tun:/dev/net/tun"] if tun_device_available else []),
                    ]} if ppp_device_available or tun_device_available else {}),
                    "networks": {"openbao": {}, "vpn_control": {}},
                    "read_only": True,
                    "tmpfs": ["/run:rw,nosuid,nodev,size=32m,mode=755", "/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777"],
                    "cap_drop": ["ALL"],
                    "cap_add": ["NET_ADMIN", "NET_RAW"],
                    "security_opt": ["no-new-privileges:true"],
                    "pids_limit": 128,
                },
                "vpn-collector": {
                    "image": backend["docker_image"],
                    "restart": "unless-stopped",
                    "init": True,
                    "command": [
                        "python", "-m", "uvicorn", "atlas.vpn.collector_app:app",
                        "--host", "0.0.0.0", "--port", "8091", "--no-access-log",
                    ],
                    "environment": {
                        "ATLAS_VPN_WORKER_TOKEN_FILE": "/run/secrets/atlas-vpn-worker-token",
                        "ATLAS_ANSIBLE_PROJECT_DIR": "/app/automation",
                        "ATLAS_ANSIBLE_JOB_TIMEOUT": str(backend["ansible_job_timeout"]),
                        "ATLAS_PROPHYLAXIS_RAW_COMMAND_MAX_BYTES": environment["ATLAS_PROPHYLAXIS_RAW_COMMAND_MAX_BYTES"],
                        "ATLAS_SSH_KNOWN_HOSTS_FILE": "/run/atlas/ssh/known_hosts",
                        "ATLAS_SSH_STRICT_HOST_KEYS": str(backend["ssh_strict_host_keys"]).lower(),
                        "ATLAS_FORTIOS_VALIDATE_CERTS": str(backend["fortios_validate_certs"]).lower(),
                    },
                    "user": f"{runtime_user}:{runtime_group}",
                    "volumes": [
                        f"{vpn_worker_token_file}:/run/secrets/atlas-vpn-worker-token:ro",
                        *(
                            [f"{known_hosts_file}:/run/atlas/ssh/known_hosts:ro"]
                            if mount_host_keys else []
                        ),
                    ],
                    "network_mode": "service:vpn-worker",
                    "depends_on": {"vpn-worker": {"condition": "service_healthy"}},
                    "read_only": True,
                    "tmpfs": ["/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777"],
                    "cap_drop": ["ALL"],
                    "security_opt": ["no-new-privileges:true"],
                    "pids_limit": 256,
                    "healthcheck": {
                        "test": ["CMD", "python", "-c", "import json,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8091/health',timeout=2); assert json.load(r)['status']=='ok'"],
                        "interval": "5s", "timeout": "3s", "retries": 20,
                        "start_period": "10s",
                    },
                },
            },
            "networks": external_networks,
        },
    )
    os.chmod(compose_file, 0o600)
    return compose_file


def deploy_runtime(config, compose_file):
    project = config["runtime"]["compose_project"]
    compose(compose_file, project, "config", "--quiet")
    compose(compose_file, project, "build", "--pull", "backend", "vpn-worker")
    compose(compose_file, project, "up", "-d", "--force-recreate", "vpn-worker", "vpn-collector", "backend")
    wait_healthy(
        compose_file,
        project,
        "vpn-worker",
        config["runtime"]["startup_timeout"],
    )
    wait_healthy(
        compose_file,
        project,
        "vpn-collector",
        config["runtime"]["startup_timeout"],
    )
    wait_healthy(
        compose_file,
        project,
        "backend",
        config["runtime"]["startup_timeout"],
    )


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="Generate and validate the backend runtime without building or starting it",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    config = load_config()
    proxy_config = load_proxy_config()
    sync_backend_operator_token()
    sync_admin_bootstrap()
    verify_admin_backend_access()
    selection = load_components()
    ppp_device_available = vpn_ppp_available()
    tun_device_available = vpn_tun_available()
    compose_file = prepare_runtime(
        config,
        ui_urls=public_service_urls(proxy_config),
        selection=selection,
        ppp_device_available=ppp_device_available,
        tun_device_available=tun_device_available,
    )

    if not ppp_device_available:
        print(
            "[WARN] /dev/ppp is unavailable; classic SSL-VPN tests are disabled. "
            "IPsec VPN and the Atlas backend remain available."
        )
    if not tun_device_available:
        print(
            "[WARN] /dev/net/tun is unavailable; OpenVPN tests and VPN-backed "
            "prophylaxis are disabled. Other Atlas flows remain available."
        )

    if args.prepare_only:
        print("[OK] Atlas backend runtime prepared; image not built and container not started")
        return

    if "atlas" in proxy_config["services"]:
        ensure_network(ATLAS_UI_NETWORK)
    deploy_runtime(config, compose_file)
    network = config["network"]
    print(
        "[OK] Atlas backend healthy: "
        f"http://{network['listen_address']}:{network['host_port']}/api/health"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"[ERROR] {exc}")
