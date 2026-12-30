"""Thin, secret-conscious Ansible Runner execution boundary."""

import json
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Callable, Iterable

from atlas.prophylaxis.errors import (
    AnsibleContentError,
    AnsibleExecutionError,
    AuthenticationFailedError,
    ConnectionFailedError,
    ConnectionTimeoutError,
    HostKeyMismatchError,
    HostKeyUnknownError,
    NxosResultStorageError,
    SSH_AUTH_ERRORS,
    SSHNegotiationFailedError,
)
from atlas.prophylaxis.models import CheckId, CollectorId, RawCollectorResult
from atlas.prophylaxis.platforms import AnsiblePlatformProfile
from atlas.prophylaxis.nxos_logs import nxos_commands
from atlas.prophylaxis.cisco_raw import cisco_raw_commands
from atlas.prophylaxis.checkpoint_raw import checkpoint_raw_commands
from atlas.prophylaxis.fortios_raw import (
    FORTIOS_FULL_COMMANDS,
    FORTIOS_IDENTITY_COMMANDS,
)


RESULT_TASK_SUFFIX = "ATLAS_RESULT"
logger = logging.getLogger("atlas.prophylaxis.ansible")


def _ansible_run(**kwargs):
    import ansible_runner

    return ansible_runner.run(**kwargs)


def _failure_result(event: dict | None) -> dict:
    event_data = event.get("event_data", {}) if isinstance(event, dict) else {}
    result = event_data.get("res", {}) if isinstance(event_data, dict) else {}
    return result if isinstance(result, dict) else {}


def _failure_from_event(event: dict | None):
    result = _failure_result(event)
    code = result.get("atlas_error_code")
    if isinstance(code, str) and code in SSH_AUTH_ERRORS:
        return SSH_AUTH_ERRORS[code]()
    message = " ".join(
        str(result.get(key, "")) for key in ("msg", "exception", "stderr")
    ).lower()
    if any(
        phrase in message
        for phrase in (
            "couldn't resolve module/action",
            "could not resolve module/action",
            "the role 'atlas_check' was not found",
            "unable to retrieve file contents",
        )
    ):
        return AnsibleContentError()
    if (
        "remote host identification has changed" in message
        or ("host key for" in message and "has changed" in message)
        or "bad host key" in message
    ):
        return HostKeyMismatchError()
    if any(
        phrase in message
        for phrase in (
            "host key verification failed",
            "host key is unknown",
            "hostkeynotverifiable",
            "not found in known_hosts",
        )
    ):
        return HostKeyUnknownError()
    meta = result.get("meta", {})
    meta = meta if isinstance(meta, dict) else {}
    if meta.get("http_status") in {401, 403} or any(
        phrase in message
        for phrase in (
            "authentication failed",
            "failed to authenticate",
            "access denied",
            "invalid access token",
            "invalid credential",
            "permission denied",
            "unauthorized",
            "wrong credentials",
        )
    ):
        return AuthenticationFailedError()
    if any(
        phrase in message
        for phrase in (
            "ssh negotiation failed",
            "kex error",
            "key exchange failed",
            "no match for method",
            "no matching cipher",
            "no matching host key",
        )
    ):
        return SSHNegotiationFailedError()
    if "timed out" in message or "timeout" in message:
        return ConnectionTimeoutError()
    if (
        event
        and event.get("event") == "runner_on_unreachable"
    ) or any(
        phrase in message
        for phrase in (
            "connection reset by peer",
            "connection refused",
            "could not connect to",
            "network is unreachable",
            "no route to host",
            "name or service not known",
        )
    ):
        return ConnectionFailedError()
    return AnsibleExecutionError()


def _redacted_message(value: object, secrets: Iterable[object]) -> str:
    if not isinstance(value, str) or not value.strip():
        return "not_available"
    message = " ".join(value.split())
    for secret in secrets:
        if isinstance(secret, str) and secret:
            message = message.replace(secret, "[REDACTED]")
    message = re.sub(
        r"(?i)(bearer\s+)[^\s,;]+",
        r"\1[REDACTED]",
        message,
    )
    message = re.sub(
        r"(?i)((?:access[_-]?token|token|password|passwd|secret|authorization)"
        r"\s*[=:]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
        r"\1[REDACTED]",
        message,
    )
    return message[:512]


def _failure_context(
    event: dict | None,
    *,
    secrets: Iterable[object] = (),
) -> dict[str, object]:
    if not isinstance(event, dict):
        return {
            "ansible_event": "not_captured",
            "ansible_task": "unknown",
            "ansible_message": "not_available",
        }
    event_data = event.get("event_data", {})
    event_data = event_data if isinstance(event_data, dict) else {}
    result = _failure_result(event)
    context: dict[str, object] = {
        "ansible_event": str(event.get("event") or "unknown")[:64],
        "ansible_task": str(event_data.get("task") or "unknown")[:160],
        "ansible_message": _redacted_message(result.get("msg"), secrets),
    }
    error_type = result.get("error_type")
    if isinstance(error_type, str) and error_type:
        context["ansible_error_type"] = error_type[:128]
    meta = result.get("meta", {})
    if isinstance(meta, dict):
        http_status = meta.get("http_status")
        if isinstance(http_status, int) and not isinstance(http_status, bool):
            context["ansible_http_status"] = http_status
        api_status = meta.get("status")
        if isinstance(api_status, str) and api_status:
            context["ansible_api_status"] = api_status[:64]
    return context


class AnsibleBackend:
    def __init__(
        self,
        project_dir: Path,
        *,
        known_hosts_file: Path,
        strict_host_keys: bool,
        connect_timeout: int,
        command_timeout: int,
        job_timeout: int,
        fortios_validate_certs: bool,
        raw_command_max_bytes: int = 1_048_576,
        runner: Callable = _ansible_run,
    ) -> None:
        self.project_dir = Path(project_dir)
        self.known_hosts_file = Path(known_hosts_file)
        self.strict_host_keys = strict_host_keys
        self.connect_timeout = connect_timeout
        self.command_timeout = command_timeout
        self.job_timeout = job_timeout
        self.fortios_validate_certs = fortios_validate_certs
        self.runner = runner
        self.raw_command_max_bytes = raw_command_max_bytes

    def _prepare_home(self, private_dir: Path, *, require_keys: bool = False) -> Path:
        home = private_dir / "home"
        ssh = home / ".ssh"
        ssh.mkdir(parents=True, mode=0o700)
        if self.strict_host_keys or require_keys:
            try:
                if self.known_hosts_file.is_symlink() or not self.known_hosts_file.is_file():
                    raise HostKeyUnknownError()
                shutil.copyfile(self.known_hosts_file, ssh / "known_hosts")
                os.chmod(ssh / "known_hosts", 0o600)
            except OSError:
                raise HostKeyUnknownError() from None
        return home

    def _inventory(
        self,
        host: str,
        port: int,
        profile: AnsiblePlatformProfile,
        *,
        transport: str | None = None,
        remote_tmp: str | None = None,
    ) -> dict:
        transport = transport or profile.transport
        local_connection = (
            transport in {"telnet", "snmp"}
            or profile.ansible_connection == "local"
        )
        variables = {
            "ansible_host": host,
            "ansible_connect_timeout": self.connect_timeout,
            "ansible_command_timeout": self.command_timeout,
            "ansible_host_key_checking": self.strict_host_keys or profile.supports_collector(CollectorId.F5_RAW),
        }
        if local_connection and remote_tmp is not None:
            # Local custom modules still use Ansible's remote temporary path.
            # The runtime UID cannot write to the image user's default home.
            variables["ansible_remote_tmp"] = remote_tmp
        if transport == "telnet":
            variables.update(
                {
                    "ansible_connection": "local",
                    "ansible_port": port,
                }
            )
        elif transport == "snmp":
            variables.update(
                {
                    "ansible_connection": "local",
                    "ansible_port": port,
                }
            )
        else:
            variables["ansible_connection"] = profile.ansible_connection
            if profile.ansible_network_os is not None:
                variables["ansible_network_os"] = profile.ansible_network_os
        if transport == "ssh":
            variables.update(
                {
                    "ansible_port": port,
                    "ansible_network_cli_ssh_type": "libssh",
                }
            )
            if profile.slug == "cisco-catalyst-1200":
                # Catalyst 1200 presents an additional interactive login after
                # the SSH transport is established. The upstream ciscosmb
                # terminal plugin does not declare these initial prompts.
                variables.update(
                    {
                        "ansible_terminal_initial_prompt": [
                            r"(?i)(?:^|[\r\n])User Name:\s*$",
                            r"(?i)(?:^|[\r\n])Password:\s*$",
                        ],
                        "ansible_terminal_initial_answer": [
                            "{{ ansible_user }}",
                            "{{ ansible_password }}",
                        ],
                        "ansible_terminal_initial_prompt_checkall": True,
                    }
                )
            if profile.legacy_kex_algorithms:
                variables["ansible_libssh_key_exchange_algorithms"] = (
                    "+" + ",".join(profile.legacy_kex_algorithms)
                )
            # Globally allow legacy RSA host keys.
            # Keep modern algorithms preferred.
            hostkey_algorithms = list(dict.fromkeys(
                ["ssh-rsa", *profile.legacy_hostkey_algorithms]
            ))

            variables["ansible_libssh_hostkeys"] = (
                    "+" + ",".join(hostkey_algorithms)
            )
        if transport == "https":
            variables.update(
                {
                    "ansible_httpapi_use_ssl": True,
                    "ansible_httpapi_validate_certs": self.fortios_validate_certs,
                    "ansible_httpapi_port": port,
                }
            )
        return {"all": {"hosts": {"atlas_target": variables}}}

    @staticmethod
    def _credential_environment(
        profile: AnsiblePlatformProfile,
        credentials: dict,
        collector_id: CollectorId | None,
    ) -> dict[str, str]:
        if collector_id == CollectorId.SNMP_SYSTEM:
            if credentials.get("version") != "2c":
                raise AnsibleExecutionError()
            return {"ATLAS_SNMP_COMMUNITY": credentials["community"]}
        if profile.authentication == "api_token":
            return {"ATLAS_FORTIOS_API_TOKEN": credentials["api_token"]}
        return {
            "ATLAS_DEVICE_USERNAME": credentials["username"],
            "ATLAS_DEVICE_PASSWORD": credentials["password"],
            "ATLAS_DEVICE_ENABLE_PASSWORD": credentials.get("enable_password", ""),
            "ATLAS_DEVICE_EXPERT_PASSWORD": credentials.get("expert_password", ""),
        }

    def execute(
        self,
        *,
        host: str,
        port: int,
        profile: AnsiblePlatformProfile,
        collector_id: CollectorId | None = None,
        check_id: CheckId,
        credentials: dict,
        telnet_fallback_port: int | None = None,
        device_model: str | None = None,
        raw_mode: str | None = None,
        f5_log_range: str = "",
        nxos_log_range: str = "",
        collection_profile: str | None = None,
    ) -> RawCollectorResult:
        if collector_id is None:
            collector_id = (
                CollectorId.DEVICE_FACTS
                if check_id == CheckId.DEVICE_FACTS
                else CollectorId.CPU_USAGE
            )
        if (
            collector_id == CollectorId.CISCO_RAW
            and raw_mode not in {"identity", "full_collection"}
        ):
            raise AnsibleExecutionError()
        if (
            collector_id in {CollectorId.FORTIOS_RAW, CollectorId.CHECKPOINT_RAW, CollectorId.F5_RAW}
            and raw_mode not in {"identity", "full_collection"}
        ):
            raise AnsibleExecutionError()
        if not profile.supports_collector(collector_id):
            return RawCollectorResult(
                collector=collector_id,
                platform=profile.slug,
                status="unsupported",
                error_code="unsupported_check",
            )
        playbook = self.project_dir / "playbooks/run_check.yml"
        if (
            self.project_dir.is_symlink()
            or playbook.is_symlink()
            or not playbook.is_file()
        ):
            raise AnsibleExecutionError()

        captured_result = None
        captured_failure = None

        def event_handler(event: dict) -> bool:
            nonlocal captured_result, captured_failure
            event_data = event.get("event_data", {})
            task = str(event_data.get("task", ""))
            if event.get("event") == "runner_on_ok" and task.endswith(RESULT_TASK_SUFFIX):
                result = event_data.get("res", {})
                facts = result.get("ansible_facts", {}) if isinstance(result, dict) else {}
                candidate = facts.get("atlas_result") if isinstance(facts, dict) else None
                if isinstance(candidate, dict):
                    captured_result = candidate
            elif event.get("event") in {"runner_on_failed", "runner_on_unreachable"}:
                captured_failure = event
            return False

        with tempfile.TemporaryDirectory(prefix="atlas-ansible-") as temporary:
            private_dir = Path(temporary)
            os.chmod(private_dir, 0o700)
            f5 = collector_id == CollectorId.F5_RAW
            nxos = (collector_id == CollectorId.CISCO_RAW and profile.slug == "cisco-nxos"
                    and raw_mode == "full_collection")
            strict = self.strict_host_keys or f5
            home = self._prepare_home(private_dir, require_keys=f5)
            local_tmp = private_dir / "local-tmp"
            local_tmp.mkdir(mode=0o700)
            raw_result_file = private_dir / ("f5-raw-result.json" if f5 else "fortios-raw-result.json")
            if nxos:
                raw_result_file = private_dir / "nxos-raw-result.json"
            ssh_config_file = None
            if profile.legacy_ciphers or profile.legacy_macs:
                ssh_config_file = home / ".ssh" / "config"
                options = ["Host *"]
                if profile.legacy_ciphers:
                    options.append(
                        "  Ciphers +" + ",".join(profile.legacy_ciphers)
                    )
                if profile.legacy_macs:
                    options.append("  MACs +" + ",".join(profile.legacy_macs))
                ssh_config_file.write_text(
                    "\n".join(options) + "\n",
                    encoding="utf-8",
                )
                os.chmod(ssh_config_file, 0o600)
                logger.info(
                    "ansible_legacy_ssh_configured",
                    extra={
                        "event": "ansible_legacy_ssh_configured",
                        "platform": profile.slug,
                        "legacy_ciphers": list(profile.legacy_ciphers),
                        "legacy_macs": list(profile.legacy_macs),
                    },
                )
            environment = {
                "HOME": str(home),
                # The Compose runtime uses the host Atlas UID, which may not
                # have a passwd entry inside the image. Python 3.13 then makes
                # getpass.getuser() fail unless a process identity is present.
                "USER": "atlas",
                "LOGNAME": "atlas",
                "TMPDIR": str(private_dir),
                "ANSIBLE_CONFIG": str(self.project_dir / "ansible.cfg"),
                "ANSIBLE_LOCAL_TEMP": str(local_tmp),
                "ANSIBLE_HOST_KEY_CHECKING": str(strict).lower(),
                "ANSIBLE_HOST_KEY_AUTO_ADD": str(not strict).lower(),
                "SSH_AUTH_SOCK": "",
                **self._credential_environment(profile, credentials, collector_id),
            }
            if ssh_config_file is not None:
                environment["ANSIBLE_LIBSSH_CONFIG_FILE"] = str(ssh_config_file)

            def run_attempt(transport: str, attempt_port: int):
                nonlocal captured_result, captured_failure
                captured_result = None
                captured_failure = None
                try:
                    return self.runner(
                        private_data_dir=str(private_dir),
                        project_dir=str(self.project_dir),
                        playbook="playbooks/run_check.yml",
                        roles_path=[str(self.project_dir / "roles")],
                        inventory=self._inventory(
                            host,
                            attempt_port,
                            profile,
                            transport=transport,
                            remote_tmp=str(local_tmp),
                        ),
                        extravars={
                            "atlas_collector": collector_id.value,
                            "atlas_platform": profile.slug,
                            "atlas_schema_version": 1,
                            "atlas_transport": transport,
                            "atlas_device_model": device_model or "",
                            "atlas_cisco_raw_commands": list(
                                nxos_commands(nxos_log_range) if nxos else
                                cisco_raw_commands(profile.slug, raw_mode or "identity")
                            ) if collector_id == CollectorId.CISCO_RAW else [],
                            "atlas_checkpoint_raw_commands": list(
                                checkpoint_raw_commands(
                                    collection_profile or "", raw_mode or "identity"
                                )
                            ) if collector_id == CollectorId.CHECKPOINT_RAW else [],
                            "atlas_checkpoint_collection_profile": collection_profile or "",
                            "atlas_fortios_raw_commands": list(
                                FORTIOS_FULL_COMMANDS
                                if raw_mode == "full_collection"
                                else FORTIOS_IDENTITY_COMMANDS
                            ) if collector_id == CollectorId.FORTIOS_RAW else [],
                            "atlas_fortios_collect_interface_diagnostics": (
                                collector_id == CollectorId.FORTIOS_RAW
                                and raw_mode == "full_collection"
                            ),
                            **({
                                "atlas_f5_mode": raw_mode,
                                "atlas_f5_log_range": f5_log_range,
                                "atlas_f5_max_bytes": self.raw_command_max_bytes,
                                "ansible_become": False,
                            } if f5 else {}),
                            **({"atlas_nxos_base": True} if nxos else {}),
                            "atlas_raw_result_path": str(raw_result_file),
                        },
                        envvars=environment,
                        suppress_env_files=True,
                        event_handler=event_handler,
                        quiet=True,
                        rotate_artifacts=0,
                        timeout=(
                            max(self.job_timeout, 900)
                            if collector_id in {
                                CollectorId.CISCO_RAW,
                                CollectorId.FORTIOS_RAW,
                                CollectorId.CHECKPOINT_RAW,
                                CollectorId.F5_RAW,
                            }
                            else self.job_timeout
                        ),
                    )
                except Exception as exc:
                    logger.warning(
                        "ansible_runner_failed",
                        extra={
                            "event": "ansible_runner_failed",
                            "platform": profile.slug,
                            "transport": transport,
                            "port": attempt_port,
                            "collector": collector_id.value,
                            "check": check_id.value,
                            "reason_code": "ansible_execution_failed",
                            "exception_type": type(exc).__name__,
                        },
                    )
                    raise AnsibleExecutionError() from None

            transport = (
                "snmp"
                if collector_id == CollectorId.SNMP_SYSTEM
                else profile.transport
            )
            result = run_attempt(transport, port)

            if getattr(result, "status", None) != "successful" or getattr(result, "rc", 1) != 0:
                failure = _failure_from_event(captured_failure)
                # A delegated copy can report localhost as UNREACHABLE even
                # after all switch commands succeeded. Never retry SSH for it.
                task = (captured_failure or {}).get("event_data", {}).get("task", "")
                if nxos and str(task).endswith("Save NX-OS output on the controller outside Runner events"):
                    failure = NxosResultStorageError()
                logger.warning(
                    "ansible_execution_failed",
                    extra={
                        "event": "ansible_execution_failed",
                        "platform": profile.slug,
                        "transport": transport,
                        "port": port,
                        "collector": collector_id.value,
                        "check": check_id.value,
                        "reason_code": failure.code,
                        "runner_status": str(
                            getattr(result, "status", "unknown")
                        )[:32],
                        "runner_rc": getattr(result, "rc", None),
                        **_failure_context(
                            captured_failure,
                            secrets=credentials.values(),
                        ),
                    },
                )
                if (
                    isinstance(failure, SSHNegotiationFailedError)
                    and telnet_fallback_port is not None
                    and profile.telnet_fallback_service_name is not None
                ):
                    logger.warning(
                        "ansible_telnet_fallback_started",
                        extra={
                            "event": "ansible_telnet_fallback_started",
                            "platform": profile.slug,
                            "port": telnet_fallback_port,
                            "collector": collector_id.value,
                            "check": check_id.value,
                            "reason_code": failure.code,
                        },
                    )
                    transport = "telnet"
                    port = telnet_fallback_port
                    result = run_attempt(transport, port)
                    if (
                        getattr(result, "status", None) != "successful"
                        or getattr(result, "rc", 1) != 0
                    ):
                        telnet_failure = _failure_from_event(captured_failure)
                        logger.warning(
                            "ansible_execution_failed",
                            extra={
                                "event": "ansible_execution_failed",
                                "platform": profile.slug,
                                "transport": transport,
                                "port": port,
                                "collector": collector_id.value,
                                "check": check_id.value,
                                "reason_code": telnet_failure.code,
                                "runner_status": str(
                                    getattr(result, "status", "unknown")
                                )[:32],
                                "runner_rc": getattr(result, "rc", None),
                                **_failure_context(
                                    captured_failure,
                                    secrets=credentials.values(),
                                ),
                            },
                        )
                        raise telnet_failure
                else:
                    raise failure
            if captured_result is None:
                raise AnsibleExecutionError()
            if collector_id == CollectorId.FORTIOS_RAW or f5 or nxos:
                try:
                    if raw_result_file.is_symlink() or not raw_result_file.is_file():
                        raise AnsibleExecutionError()
                    if (f5 or nxos) and raw_result_file.stat().st_size > 256 * 1024 * 1024:
                        raise AnsibleExecutionError()
                    if raw_result_file.stat().st_mode & 0o077:
                        raise AnsibleExecutionError()
                    protected_data = json.loads(
                        raw_result_file.read_text(encoding="utf-8")
                    )
                    if not isinstance(protected_data, dict):
                        raise AnsibleExecutionError()
                    captured_result = {
                        **captured_result,
                        "data": protected_data,
                    }
                except (OSError, ValueError, AnsibleExecutionError):
                    if nxos:
                        raise NxosResultStorageError() from None
                    raise AnsibleExecutionError() from None
            if nxos:
                records = protected_data.get("commands")
                if not isinstance(records, list) or not all(isinstance(item, dict) for item in records):
                    raise NxosResultStorageError()
                if records and all(item.get("message") and not item.get("stdout") for item in records):
                    failure = _failure_from_event({"event_data": {"res": {"msg": records[0]["message"]}}})
                    if isinstance(failure, (AuthenticationFailedError, HostKeyUnknownError,
                                            HostKeyMismatchError, ConnectionFailedError, SSHNegotiationFailedError)):
                        raise failure
            if "collector" not in captured_result and "check" in captured_result:
                captured_result = {
                    **captured_result,
                    "collector": collector_id.value,
                }
                captured_result.pop("check", None)
            try:
                raw_result = RawCollectorResult.model_validate(captured_result)
            except ValueError:
                raise AnsibleExecutionError() from None
            if (
                raw_result.collector != collector_id
                or raw_result.platform != profile.slug
            ):
                raise AnsibleExecutionError()
            return raw_result


__all__ = ["AnsibleBackend"]
