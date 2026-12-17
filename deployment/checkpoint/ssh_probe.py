"""One device password check. No SSH channels, commands or forwarding."""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import socket

import paramiko


async def with_operator(root, verifier, check):
    writer = None
    path = root / "debug-login"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            listener.listen(1)
            listener.setblocking(False)
            # atlasctl runs as the invoking VM user. Authenticate with the
            # one-use capability issued only to the owner of the debug run.
            path.chmod(0o666)
            try:
                async with asyncio.timeout(8):
                    client, _ = await asyncio.get_running_loop().sock_accept(listener)
            except TimeoutError:
                return "ssh_cancelled"
        with client:
            try:
                async with asyncio.timeout(3):
                    streams = await asyncio.open_connection(sock=client, limit=4096)
                    reader, writer = streams
                    ticket = await reader.readexactly(64)
                    if not hmac.compare_digest(hashlib.sha256(ticket).hexdigest().encode(), verifier):
                        return "ssh_cancelled"
            except (asyncio.IncompleteReadError, OSError):
                return "ssh_cancelled"
            # Only failures from the device connection count as TCP errors.
            return await check(streams)
    finally:
        path.unlink(missing_ok=True)
        if writer is not None:
            writer.close()


async def authenticate(probe, reader, writer):
    log = "atlas.device_ssh_probe"
    logging.getLogger(log).disabled = True
    transport = paramiko.Transport(probe)
    try:
        transport.set_log_channel(log)
        transport.banner_timeout = 6
        transport.auth_timeout = 10
        try:
            await asyncio.to_thread(transport.start_client, timeout=10)
            key = transport.get_remote_server_key()
        except (paramiko.SSHException, OSError, EOFError):
            return "ssh_handshake_failed"
        digest = hashlib.sha256(key.asbytes()).digest()
        fingerprint = "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
        writer.write((fingerprint + "\n").encode())
        await writer.drain()
        try:
            async with asyncio.timeout(90):
                credentials = json.loads(await reader.readline())
            if not isinstance(credentials, list) or len(credentials) != 3:
                return "ssh_cancelled"
            trusted, user, password = credentials
            if (trusted != fingerprint or not isinstance(user, str) or not user.strip()
                    or len(user) > 256 or not isinstance(password, str) or not password):
                return "ssh_cancelled"
        except (TimeoutError, ValueError, RecursionError):
            return "ssh_cancelled"
        try:
            await asyncio.to_thread(transport.auth_password, user, password, fallback=False)
            return "ssh_authenticated" if transport.is_authenticated() else "ssh_auth_failed"
        except paramiko.BadAuthenticationType:
            return "ssh_password_unsupported"
        except paramiko.AuthenticationException:
            return "ssh_auth_failed"
    except Exception:
        # Never pass protocol errors, credentials or banners to diagnostics.
        return "ssh_failed"
    finally:
        transport.close()
