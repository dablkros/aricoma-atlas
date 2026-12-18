#!/usr/bin/python
"""One native TMSH exec channel per command, in a local Ansible module."""

from datetime import datetime, timezone
import json
import os
import re
import threading
import time

PLATFORM = "f5-big-ip-tmos"
IDENTITY = (
    "show sys version",
    "list sys global-settings hostname",
    "show sys clock",
    "show sys hardware",
)
FULL = IDENTITY + (
    "show sys provision",
    "show sys performance system",
    "show cm failover-status",
    "show cm sync-status",
    "show net interface",
    "list auth partition",
    "cd /; list sys file ssl-cert recursive",
)
PACKS = {"identity": IDENTITY, "full_collection": FULL}
PAGER = re.compile(rb"(?i)--+\s*more\s*--+|press\s+(?:any key|enter|return|space|<space>)|\(END\)\s*$|more:\s*<space>")
DENIED = re.compile(r"(?i)permission denied|access denied|not authorized|not permitted|insufficient (?:access|privilege)|does not have (?:access|permission)|authorization failed")
ERROR = re.compile(
    r"(?im)^\s*(?:syntax error|unexpected argument|invalid command|unknown command|"
    r"error:|[0-9a-f]{8}:\d+:)"
)
TRUNCATED = re.compile(r"(?i)output (?:was |has been )?truncated|truncated output")


def now():
    return datetime.now(timezone.utc).isoformat()


def drain(channel, limit, deadline):
    streams = (bytearray(), bytearray())
    readers = ((channel.recv_ready, channel.recv),
               (channel.recv_stderr_ready, channel.recv_stderr))
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError
        done = channel.exit_status_ready() and (channel.eof_received or channel.closed)
        received = False
        for buf, (ready, read) in zip(streams, readers):
            if ready():
                block = read(min(32768, limit + 1 - len(buf)))
                if not block:
                    return {"message": "incomplete_output"}
                received = True
                start = max(0, len(buf) - 128)
                buf.extend(block)
                if PAGER.search(buf, start):
                    return {"message": "interactive_pagination"}
                if len(buf) > limit:
                    return {"message": "output_limit_exceeded"}
        if received:
            continue
        if done:
            break
        time.sleep(0.01)

    rc = channel.recv_exit_status()
    stdout, stderr = (buf.decode("utf-8") for buf in streams)
    evidence = stdout + "\n" + stderr
    if DENIED.search(evidence):
        return {"message": "permission denied"}
    if TRUNCATED.search(evidence):
        return {"message": "incomplete_output"}
    if ERROR.search(evidence):
        return {"message": "tmsh_error"}
    if rc == -1 or not channel.eof_received:
        return {"message": "incomplete_output"}
    if rc or stderr.strip():
        return {"message": "command_execution_error"}
    return {"stdout": stdout}


def execute(transport, command, timeout, limit, secrets):
    import paramiko

    record = {"command": command, "started_at": now()}
    deadline = time.monotonic() + timeout
    try:
        with transport.open_session(timeout=timeout) as channel:
            # Paramiko 4's exec acknowledgement waits independently of recv timeout.
            expired = threading.Event()

            def abort():
                expired.set()
                channel.close()

            timer = threading.Timer(max(0, deadline - time.monotonic()), abort)
            timer.start()
            try:
                channel.exec_command(command)
                record.update(drain(channel, limit, deadline))
            finally:
                timer.cancel()
                timer.join()
                if expired.is_set():
                    raise TimeoutError
    except TimeoutError:
        record["message"] = "command timeout"
    except UnicodeError:
        record["message"] = "incomplete_output"
    except (OSError, EOFError, paramiko.SSHException):
        record["message"] = "command timeout" if time.monotonic() >= deadline else "ssh_channel_failed"
    if "message" in record:
        record.pop("stdout", None)
        record["failed"] = True
    else:
        for secret in sorted(filter(None, secrets), key=len, reverse=True):
            record["stdout"] = record["stdout"].replace(secret, "<redacted>")
    record["finished_at"] = now()
    return record


def collect(p):
    import paramiko

    with paramiko.SSHClient() as client:
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            client.load_host_keys(p["known_hosts_path"])
        except (OSError, ValueError, paramiko.SSHException):
            raise ValueError("host key verification failed") from None
        timeout = p["connect_timeout"]
        client.connect(
            p["host"], port=p["port"], username=p["username"], password=p["password"],
            allow_agent=False, look_for_keys=False, timeout=timeout,
            auth_timeout=timeout, banner_timeout=timeout,
        )
        transport = client.get_transport()
        if transport is None or not transport.is_active():
            raise EOFError()
        if not transport.is_authenticated():
            # SSHClient.connect may return after partial password authentication.
            raise paramiko.ssh_exception.PartialAuthentication([])
        records = []
        for command in PACKS[p["mode"]]:
            if not transport.is_active():
                break
            records.append(execute(transport, command, p["command_timeout"],
                                   p["max_bytes"], (p["password"], p["username"])))
        return records


def auth_error_code(exc):
    import paramiko

    if isinstance(exc, paramiko.BadAuthenticationType):
        return "ssh_auth_method_unsupported"
    if isinstance(exc, paramiko.ssh_exception.PartialAuthentication):
        return "ssh_auth_incomplete"
    # Paramiko 4.0 AuthHandler.wait_for_response uses the same exception
    # class for these conditions. Never forward arbitrary exception text.
    return {
        "Authentication timeout.": "ssh_auth_timeout",
        "Authentication failed: transport shut down or saw EOF": "ssh_auth_interrupted",
    }.get(str(exc), "authentication_failed")


def main():
    from ansible.module_utils.basic import AnsibleModule
    import paramiko

    module = AnsibleModule(argument_spec={
        "host": {"required": True}, "port": {"type": "int", "required": True},
        "username": {"required": True, "no_log": True},
        "password": {"required": True, "no_log": True},
        "known_hosts_path": {"type": "path", "required": True},
        "mode": {"choices": list(PACKS), "required": True},
        "connect_timeout": {"type": "int", "required": True},
        "command_timeout": {"type": "int", "required": True},
        "max_bytes": {"type": "int", "required": True},
        "result_path": {"type": "path", "required": True},
    })
    try:
        records = collect(module.params)
    except paramiko.BadHostKeyException:
        module.fail_json(msg="bad host key")
    except paramiko.AuthenticationException as exc:
        module.fail_json(msg="authentication failed", atlas_error_code=auth_error_code(exc))
    except TimeoutError:
        module.fail_json(msg="connection timeout")
    except (ValueError, paramiko.SSHException) as exc:
        unknown = "known_hosts" in str(exc) or "host key verification failed" in str(exc)
        module.fail_json(msg="host key verification failed" if unknown else "ssh negotiation failed")
    except (OSError, EOFError):
        module.fail_json(msg="could not connect to device")
    fd = os.open(module.params["result_path"], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"commands": records}, handle)
    module.exit_json(changed=False, result_file_written=True)


if __name__ == "__main__":
    main()
