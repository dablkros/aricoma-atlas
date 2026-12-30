#!/usr/bin/python
"""Run a small, fixed set of read-only Check Point Gaia Clish commands."""

from __future__ import annotations

import re
import socket
import time
from datetime import datetime, timezone

from ansible.module_utils.basic import AnsibleModule


DOCUMENTATION = r"""
---
module: atlas_gaia_clish
short_description: Run Atlas allow-listed read-only Gaia Clish commands
options:
  host:
    type: str
    required: true
  port:
    type: int
    default: 22
  username:
    type: str
    required: true
  password:
    type: str
    required: true
  commands:
    type: list
    elements: raw
    required: true
  expert_password:
    type: str
    required: false
  connect_timeout:
    type: int
    default: 10
  command_timeout:
    type: int
    default: 30
  host_key_checking:
    type: bool
    default: true
  known_hosts_path:
    type: path
    required: false
"""


ALLOWED_COMMANDS = {
    "show hostname",
    "show asset all",
    "show version all",
    "show uptime",
    "show clock", "show configuration", "show interfaces all",
    "show system memory status", "show route all", "show arp dynamic all",
    "show system disk usage", "show system disk sw-raid status",
    "show backup last-successful", "show license status",
    "show virtual-system all", "show ntp servers", "show sysenv all",
    "show syslog dmesg", "df -h", "netstat -ni", "cpinfo -y all",
    "cpstat os -f multi_cpu", "cpwd_admin list", "cplic print",
    "api status", "cpstat mg", "dmesg", "tail -3000 /var/log/messages",
    "asg stat", "show smo image auto-clone state", "show asset power-supply",
    "ls -lah /var/log/hcp/last/ | grep hcp_report", "hcp --show-last-full",
}
LOCAL_SGM_PROMPT = re.compile(r"\[Local SGM\]\s+[\w.-]+-ch\d+-\d+(?::\d+)?>")
GLOBAL_PROMPT = re.compile(r"\[Global\]\s*[^>\r\n]+>")
EXPERT_PROMPT = re.compile(r"\[Expert@[^\]\r\n]+\][^\r\n]*#")
LEGACY_KEX_ALGORITHMS = (
    "diffie-hellman-group14-sha1",
    "diffie-hellman-group1-sha1",
)
LEGACY_HOST_KEY_ALGORITHMS = ("ssh-rsa",)
PROMPT_PATTERN = re.compile(r"(?m)^[^\r\n]*[>#]\s*$")
PAGER_PATTERN = re.compile(r"(?i)(--more--|press\s+(?:space|any key)|<space>)")


def _receive_until_prompt(channel, timeout, expected_prompt=None):
    deadline = time.monotonic() + timeout
    chunks = []
    while time.monotonic() < deadline:
        if channel.recv_ready():
            chunk = channel.recv(65535)
            if not chunk:
                break
            chunks.append(chunk.decode("utf-8", errors="replace"))
            text = "".join(chunks).replace("\r", "")
            if PAGER_PATTERN.search(text):
                channel.send(" ")
                chunks[-1] = PAGER_PATTERN.sub("", chunks[-1])
                continue
            matches = list(PROMPT_PATTERN.finditer(text))
            if matches:
                prompt = matches[-1].group(0).strip()
                if expected_prompt is None or prompt == expected_prompt:
                    return text, prompt
        else:
            time.sleep(0.05)
    raise TimeoutError("Gaia Clish prompt timeout")


def _receive_until_password_or_prompt(channel, timeout):
    deadline = time.monotonic() + timeout
    chunks = []
    while time.monotonic() < deadline:
        if channel.recv_ready():
            chunk = channel.recv(65535)
            if not chunk:
                break
            chunks.append(chunk.decode("utf-8", errors="replace"))
            text = "".join(chunks).replace("\r", "")
            if "password" in text.casefold():
                return text, None
            matches = list(PROMPT_PATTERN.finditer(text))
            if matches:
                return text, matches[-1].group(0).strip()
        else:
            time.sleep(0.05)
    raise TimeoutError("Gaia Expert prompt timeout")


# Mask Gaia secrets before returning data to Ansible, including scheduled SCP backups.
GAIA_SECRET = re.compile(
    r"(?im)^((?:set|add)[ \t]+(?!password-controls\b)(?:[^\n]*?[ \t]+)?"
    r"(?:[\w-]*password(?:-hash)?|community|secret|shared-secret|passphrase|"
    r"auth-pass-phrase|privacy-pass-phrase|private-key|key))[ \t]+\S[^\n]*$"
)


def _clean_output(text, command, prompt):
    lines = text.replace("\r", "").splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and lines[0].strip() == command:
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and lines[-1].strip() == prompt:
        lines.pop()
    return GAIA_SECRET.sub(r"\1 <redacted>", "\n".join(lines).strip())


def _append_algorithms(current, additions):
    return tuple(dict.fromkeys((*current, *additions)))


def _gaia_transport_factory(paramiko):
    def factory(sock, **kwargs):
        transport = paramiko.Transport(sock, **kwargs)
        security = transport.get_security_options()
        security.kex = _append_algorithms(
            security.kex,
            LEGACY_KEX_ALGORITHMS,
        )
        security.key_types = _append_algorithms(
            security.key_types,
            LEGACY_HOST_KEY_ALGORITHMS,
        )
        return transport

    return factory


def _connect(params):
    import paramiko

    client = paramiko.SSHClient()
    if params["host_key_checking"]:
        path = params.get("known_hosts_path")
        if not path:
            raise RuntimeError("host key verification failed: known_hosts unavailable")
        try:
            client.load_host_keys(path)
        except OSError as exc:
            raise RuntimeError(
                "host key verification failed: known_hosts unavailable"
            ) from exc
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
    else:
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        hostname=params["host"],
        port=params["port"],
        username=params["username"],
        password=params["password"],
        timeout=params["connect_timeout"],
        banner_timeout=params["connect_timeout"],
        auth_timeout=params["connect_timeout"],
        allow_agent=False,
        look_for_keys=False,
        transport_factory=_gaia_transport_factory(paramiko),
    )
    return client


def _command_spec(value, default_timeout):
    if isinstance(value, str):
        value = {"command": value, "shell": "gaia_clish"}
    if not isinstance(value, dict):
        raise ValueError("Invalid Gaia command specification")
    command = value.get("command")
    shell = value.get("shell", "gaia_clish")
    timeout = value.get("timeout_seconds", default_timeout)
    if (
        command not in ALLOWED_COMMANDS
        or shell not in {"gaia_clish", "expert", "gaia_gclish"}
        or not isinstance(timeout, int)
        or timeout < 5
        or timeout > 300
    ):
        raise ValueError("Gaia command is not allow-listed")
    return {**value, "command": command, "shell": shell, "timeout_seconds": timeout}


def _record(spec, *, started, output=None, message=None):
    finished = time.time()
    started_at = datetime.fromtimestamp(started, timezone.utc).isoformat()
    finished_at = datetime.fromtimestamp(finished, timezone.utc).isoformat()
    return {
        "id": spec.get("id"),
        "command": spec["command"],
        "shell": spec["shell"],
        "scope": spec.get("scope"),
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": max(0, round((finished - started) * 1000)),
        "stdout": output,
        "message": message,
        "failed": message is not None,
    }


def main():
    module = AnsibleModule(
        argument_spec={
            "host": {"type": "str", "required": True},
            "port": {"type": "int", "default": 22},
            "username": {"type": "str", "required": True},
            "password": {"type": "str", "required": True, "no_log": True},
            "commands": {"type": "list", "elements": "raw", "required": True},
            "expert_password": {"type": "str", "required": False, "no_log": True},
            "connect_timeout": {"type": "int", "default": 10},
            "command_timeout": {"type": "int", "default": 30},
            "host_key_checking": {"type": "bool", "default": True},
            "known_hosts_path": {"type": "path", "required": False},
        },
        supports_check_mode=True,
    )
    params = module.params
    try:
        commands = [
            _command_spec(command, params["command_timeout"])
            for command in params["commands"]
        ]
    except ValueError as exc:
        module.fail_json(msg=str(exc))
    if not commands:
        module.fail_json(msg="Gaia command list is empty")

    client = None
    try:
        client = _connect(params)
        channel = client.invoke_shell(width=200, height=1000)
        _banner, prompt = _receive_until_prompt(
            channel,
            params["command_timeout"],
        )
        group = all(c["shell"] == "gaia_gclish" and c.get("scope") == "security_group"
                    for c in commands)
        sms = all(c.get("scope") == "sms" for c in commands)
        member = all(c["shell"] == "gaia_clish" and c.get("scope") == "security_group_member"
                     for c in commands)
        if member != bool(LOCAL_SGM_PROMPT.fullmatch(prompt)) or (
            prompt.startswith("[Local SGM]") and not member
        ):
            module.fail_json(msg="Local SGM prompt and collection profile do not match")
        direct_expert = bool(EXPERT_PROMPT.fullmatch(prompt))
        if group and direct_expert:
            channel.send("gclish\n")
            _, prompt = _receive_until_prompt(channel, params["command_timeout"])
        if not group and (GLOBAL_PROMPT.fullmatch(prompt) or
                          (prompt.endswith("#") and not (sms and direct_expert))):
            module.fail_json(msg="Unexpected Gaia shell for collection profile")
        outputs = {}
        records = []
        current_shell = "expert" if direct_expert and sms else "gaia_clish"
        for spec in commands:
            command = spec["command"]
            started = time.time()
            if spec["shell"] == "gaia_gclish" and not (
                group and GLOBAL_PROMPT.fullmatch(prompt)
            ):
                records.append(_record(
                    spec, started=started,
                    message="Gaia gClish execution is not supported without a verified [Global] prompt",
                ))
                continue
            if spec["shell"] == "expert" and current_shell != "expert":
                if not params.get("expert_password"):
                    records.append(_record(
                        spec, started=started,
                        message="Permission denied: Expert password is not configured",
                    ))
                    continue
                channel.send("expert\n")
                challenge, expert_prompt = _receive_until_password_or_prompt(
                    channel, spec["timeout_seconds"],
                )
                if "password" in challenge.casefold():
                    channel.send(params["expert_password"] + "\n")
                    _expert_banner, prompt = _receive_until_prompt(
                        channel, spec["timeout_seconds"], expected_prompt=None,
                    )
                elif expert_prompt:
                    prompt = expert_prompt
                if not EXPERT_PROMPT.fullmatch(prompt):
                    records.append(_record(
                        spec, started=started, message="Expert authentication failed",
                    ))
                    break
                current_shell = "expert"
            wire_command = command
            if current_shell == "expert" and spec["shell"] == "gaia_clish":
                wire_command = f'clish -c "{command}"'
            channel.send(wire_command + "\n")
            try:
                output, returned_prompt = _receive_until_prompt(
                    channel, spec["timeout_seconds"], expected_prompt=prompt,
                )
                clean = _clean_output(output, wire_command, returned_prompt)
                outputs[command] = clean
                records.append(_record(spec, started=started, output=clean))
            except TimeoutError:
                records.append(_record(
                    spec, started=started, message="Gaia command timed out",
                ))
                # The prompt boundary is no longer trustworthy. Do not send a
                # subsequent allow-listed command into an unknown shell state.
                break
        module.exit_json(changed=False, outputs=outputs, commands=records)
    except ModuleNotFoundError:
        module.fail_json(msg="Failed to import the required Python library (paramiko)")
    except Exception as exc:
        try:
            import paramiko

            if isinstance(exc, paramiko.AuthenticationException):
                module.fail_json(msg="Authentication failed for Gaia Clish user")
            if isinstance(exc, paramiko.BadHostKeyException):
                module.fail_json(msg="bad host key for Gaia device")
            if isinstance(exc, paramiko.IncompatiblePeer):
                detail = str(exc).lower()
                if "kex algorithm" in detail:
                    stage = "key exchange"
                elif "host key" in detail:
                    stage = "host key"
                elif "ciphers" in detail:
                    stage = "cipher"
                elif "macs" in detail:
                    stage = "message authentication"
                else:
                    stage = "algorithm selection"
                module.fail_json(
                    msg=f"SSH negotiation failed during {stage}",
                    error_type=type(exc).__name__,
                )
            if isinstance(exc, paramiko.SSHException):
                message = str(exc).lower()
                if "known_hosts" in message or "host key" in message:
                    module.fail_json(msg="host key verification failed")
        except ModuleNotFoundError:
            pass
        if isinstance(exc, (TimeoutError, socket.timeout)):
            module.fail_json(msg="Gaia Clish connection timed out")
        if isinstance(exc, (ConnectionError, socket.gaierror, OSError)):
            module.fail_json(msg="Could not connect to Gaia device")
        module.fail_json(
            msg="Gaia Clish collection failed",
            error_type=type(exc).__name__,
        )
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    main()
