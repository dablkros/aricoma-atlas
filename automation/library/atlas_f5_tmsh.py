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
    "show sys license",
    "show sys software status",
    "list sys provision",
    "show sys performance all-stats historical",
    "list sys ntp",
    "list sys dns",
    "show net trunk",
    "list net trunk",
    "show net route",
    "show net arp",
    "list sys management-ip",
    "list sys management-route",
    "cd /; list net vlan recursive",
    "cd /; list net self recursive",
    "cd /; list net route-domain recursive",
    "show cm device",
    "list cm device-group",
    "show cm device-group",
    "list cm traffic-group",
    "show cm traffic-group",
    "show cm traffic-group details",
    "show cm traffic-group failover-objects",
    "show sys ha-status",
    "cd /; show ltm virtual recursive",
    "cd /; show ltm virtual-address recursive",
    "cd /; show ltm pool recursive members",
    "cd /; show ltm node recursive",
    "cd /; list ltm virtual recursive",
    "cd /; list ltm pool recursive",
    "cd /; list ltm node recursive",
    "cd /; list ltm profile client-ssl recursive",
    "cd /; list ltm profile server-ssl recursive",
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


LOG_TYPES = ("ltm", "messages", "kernel", "tmm", "daemon", "audit", "security")
LOG_LIMIT = 10 * 1024 * 1024
NO_MATCH = "No log message found that matches query. File may be empty"
UNSUPPORTED = re.compile(r"(?im)^[ \t]*(?:unsupported command|command not supported|unrecognized command|invalid input)\b")


# Only an explicit rejection of the pipe, grep or its pattern permits a retry.
FILTER_REJECTED = re.compile(
    r"(?im)^[ \t]*(?:usage: grep\b|grep:[ \t]*(?:invalid|illegal|unknown|unrecognized|"
    r"unsupported|bad|unmatched|conflicting|missing)\b|"
    r"(?:syntax error|unexpected argument|invalid command|unknown command|unsupported command|"
    r"invalid input|unrecognized command|error:)(?:(?!show[ \t]+sys[ \t]+log)[^\r\n])*?"
    r"(?:\bgrep\b|\||(?<!\w)-E\b|\^\[ \]\*))"
)


def no_matching_logs(text):
    # TMSH can include its section heading. Never match a historical event
    # merely containing the message or a response with additional diagnostics.
    if not text or len(text) > 1024:
        return False
    lines = [line.strip() for line in text.splitlines() if line.strip() and line.strip("- \t")]
    if lines and lines[0].lower() in {f"sys::{kind}" for kind in LOG_TYPES}:
        lines.pop(0)
    return lines == [NO_MATCH]


RANGE_PART = r"[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}:[0-9]{2}:[0-9]{2}:[0-9]{2}"
PRIVATE = re.compile(r"-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|\Z)", re.S)
SECRET = re.compile(
    r"(?im)(\b(?:cookie|passphrase|password|passwd|secret|registration[ \t]+key|"
    r"authorization|api[-_]key|access[-_]token|token)\b[\x22']?[ \t]*(?:[:=][ \t]*|[ \t]+))[^\r\n]+"
)


def sanitize(text, secrets=()):
    text = PRIVATE.sub("<redacted-private-key>", text)
    text = SECRET.sub(r"\1<redacted>", text)
    for value in sorted(filter(None, secrets), key=len, reverse=True):
        text = text.replace(value, "<redacted>")
    return text


LTM_POLICY = "0-4+ltm-events"
LTM_NOTICE = r"notice .*(Pool |Node |monitor status|[Ff]ailover|[Cc]onfig[Ss]ync|sync |[Ss]tandby|[Aa]ctive)"


def log_commands(date_range, *, events=True):
    if not date_range:
        return ()
    if not re.fullmatch(RANGE_PART + "--" + RANGE_PART, date_range):
        raise ValueError("invalid log range")
    end, start = [datetime.strptime(part, "%m/%d/%Y:%H:%M:%S") for part in date_range.split("--")]
    if not 165 <= (end - start).total_seconds() / 3600 <= 171:
        raise ValueError("invalid log range")
    # Match the severity column only. An event body may contain "err" at any level.
    commands = []
    for kind in LOG_TYPES:
        prefix = f'show sys log {kind} range {date_range} | grep -E "^[ ]*{kind} +[0-9-]+ +[0-9:]+ +'
        levels = "(emerg|alert|crit|err|warning|warn) "
        if events and kind == "ltm":
            levels = f"({levels}|{LTM_NOTICE})"
        commands.append(prefix + levels + '"')
    return tuple(commands)


def now():
    return datetime.now(timezone.utc).isoformat()


def drain(channel, limit, deadline, *, log=False):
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
                if PAGER.search(buf, start) and (not log or re.search(
                    rb"(?im)^(?:[\x08\x1b\[0-9;Km \t]*)(?:--+\s*more\s*--+|press\s+(?:any key|enter|return|space|<space>)|\(END\)|more:\s*<space>)",
                    buf, 0,
                )):
                    return {"message": "interactive_pagination"}
                if len(buf) > limit:
                    if log and buf is streams[0]:
                        # Omit an unfinished line so a split secret is never published.
                        end = buf.rfind(b"\n", 0, limit) + 1
                        return {"stdout": buf[:end].decode("utf-8"), "truncated": True}
                    return {"message": "output_limit_exceeded"}
        if received:
            continue
        if done:
            break
        time.sleep(0.01)

    rc = channel.recv_exit_status()
    stdout, stderr = (buf.decode("utf-8") for buf in streams)
    diagnostics = {"stderr": stderr} if stderr else {}
    if rc == -1 or not channel.eof_received:
        return {**diagnostics, "message": "incomplete_output"}
    if log and not stdout.strip() and no_matching_logs(stderr):
        return {"stdout": stderr, "stderr": stderr}
    if log and no_matching_logs(stdout) and not stderr.strip():
        return {"stdout": stdout}
    # Historical messages are log data, even when they describe failures.
    evidence = stdout + "\n" + stderr
    if log:
        evidence = stderr + "\n" + "\n".join(
            line for line in stdout.splitlines()
            if re.match(r"(?i)^\s*(?:syntax error|permission denied|access denied|"
                        r"grep:|usage: grep\b|invalid date|unexpected argument|invalid command|unknown command|"
                        r"unsupported command|command not supported|unrecognized command|invalid input|"
                        r"not authorized|not permitted|insufficient (?:access|privilege)|truncated output|"
                        r"output (?:was |has been )?truncated|error:|[0-9a-f]{8}:\d+:)", line)
        )
        if re.search(r"(?im)^\s*(?:syntax error:\s*)?invalid date", evidence):
            return {**diagnostics, "message": "invalid_date_range"}
    if DENIED.search(evidence):
        return {**diagnostics, "message": "permission denied"}
    if TRUNCATED.search(evidence):
        return {**diagnostics, "message": "incomplete_output"}
    if log:
        # Keep command diagnostics separate from the contents of historical logs.
        if FILTER_REJECTED.search(evidence):
            return {**diagnostics, "message": "severity_filter_rejected"}
        if re.search(r"(?im)^[ \t]*grep:", evidence):
            return {**diagnostics, "message": "command_execution_error"}
        if re.search(r"(?im)^[ \t]*(?:syntax error|unexpected argument)", evidence):
            return {**diagnostics, "message": "tmsh_syntax_error"}
        if re.search(r"(?im)^[ \t]*(?:invalid|unknown) command", evidence):
            return {**diagnostics, "message": "unsupported_command"}
        if re.search(r"(?im)^[ \t]*[0-9a-f]{8}:\d+:", evidence):
            return {**diagnostics, "message": "tmsh_system_error"}
    if UNSUPPORTED.search(evidence):
        return {**diagnostics, "message": "unsupported_command"}
    if ERROR.search(evidence):
        return {**diagnostics, "message": "tmsh_error"}
    warnings_only = all(re.match(r"(?i)^warning[: ]", line.strip())
                        for line in stderr.splitlines() if line.strip())
    if rc or not warnings_only:
        return {**diagnostics, "message": "command_execution_error"}
    return {"stdout": stdout, **diagnostics}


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
                record.update(drain(channel, limit, deadline, log=command.startswith("show sys log ")))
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
    if "stderr" in record:
        record["stderr"] = sanitize(record["stderr"], secrets)
    if "message" in record:
        record.pop("stdout", None)
        record["failed"] = True
    else:
        record["stdout"] = sanitize(record["stdout"], secrets)
    record["finished_at"] = now()
    return record


def collect(p, emit=None):
    import paramiko

    commands = PACKS[p["mode"]]
    if p["mode"] == "full_collection":
        commands += log_commands(p.get("log_range"))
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
        for command in commands:
            if not transport.is_active():
                break
            limit = LOG_LIMIT if command.startswith("show sys log ") else min(p["max_bytes"], 1048576)
            record = execute(transport, command, p["command_timeout"], limit,
                             (p["password"], p["username"]))
            if (record.get("message") == "severity_filter_rejected"
                    and command.startswith("show sys log ") and " | grep -E " in command
                    and transport.is_active()):
                # Reuse the validated range, on one new channel, at most once.
                bounded = command.partition(" | ")[0]
                first_start = record["started_at"]
                record = execute(transport, bounded, p["command_timeout"], limit,
                                 (p["password"], p["username"]))
                record["started_at"] = first_start
                record["filter_fallback"] = "severity_filter_rejected"
            if emit is None:
                records.append(record)
            else:
                emit(record)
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
        "log_range": {"type": "str", "default": ""},
        "connect_timeout": {"type": "int", "required": True},
        "command_timeout": {"type": "int", "required": True},
        "max_bytes": {"type": "int", "required": True},
        "result_path": {"type": "path", "required": True},
    })
    try:
        fd = os.open(module.params["result_path"], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write('{"commands":[')
            first = True

            def emit(record):
                nonlocal first
                if not first:
                    handle.write(",")
                json.dump(record, handle, ensure_ascii=False)
                first = False

            collect(module.params, emit)
            handle.write("]}")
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
    module.exit_json(changed=False, result_file_written=True)


if __name__ == "__main__":
    main()
