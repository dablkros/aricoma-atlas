"""One in-memory grant per active VPN group, bound to the submitting admin session."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import re
import socket
import threading
import time

from fastapi import APIRouter, Request, WebSocket
from atlas.api.errors import AtlasError
from atlas.api.operator_auth import SESSION_COOKIE, authenticated_principal
from atlas.vpn.prophylaxis_client import VPNAnsibleBackend, VPNProphylaxisError

ROOT = Path("/run/atlas-checkpoint")
router = APIRouter(prefix="/prophylaxis/runs")
owner = ContextVar("atlas_run_owner", default=None)
active = {}
lock = threading.Lock()
audit = logging.getLogger("atlas.vpn.interactive")


def identity(request):
    principal = authenticated_principal(request, enforce_csrf=request.scope["type"] == "http")
    cookie = request.cookies.get(SESSION_COOKIE)
    if (cookie and principal and principal.role == "admin" and
            "authorization" not in request.headers):
        return principal.username, hashlib.sha256(cookie.encode()).digest()


def owned_run(service, run_id, user):
    token = owner.set((str(run_id), user))
    try:
        service.run(run_id)
    finally:
        owner.reset(token)


@dataclass
class Grant:
    run: str
    user: tuple = field(repr=False)
    connection: object
    folder: Path
    cancelled: threading.Event = field(default_factory=threading.Event)
    attached: bool = False

    def state(self):
        if self.cancelled.is_set():
            return "CANCELLED"
        if not self.folder.exists() or (self.folder / "failed").exists():
            return "FAILED"
        if (self.folder / "validated").exists() and (self.folder / "collector/http").is_socket():
            return "COLLECTING"
        if (self.folder / "authenticated").exists():
            return "VALIDATING_TUNNEL"
        if self.deadline():
            if self.deadline() <= time.time():
                return "AUTH_TIMEOUT"
            return "AUTHENTICATING" if self.attached else "AUTH_REQUIRED"
        return "CONNECTING"

    def deadline(self):
        try:
            return int((self.folder / "deadline").read_text())
        except (ValueError, OSError):
            return None


class LocalCollector(VPNAnsibleBackend):
    def __init__(self, grant, targets):
        self.grant = grant
        self.targets = targets

    def _request(self, method, path, *, json):
        if (self.grant.state() != "COLLECTING" or json["host"] not in self.targets or
                json["port"] != 22 or json["transport"] != "ssh" or json["telnet_fallback_port"]):
            raise VPNProphylaxisError("checkpoint_target_denied")
        return post(self.grant.folder / "collector/http", json)


def post(path, body):
    conn = http.client.HTTPConnection("localhost")
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.settimeout(310)
    try:
        conn.sock.connect(str(path))
        conn.request("POST", "/execute", json.dumps(body), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise VPNProphylaxisError("vpn_collection_failed")
        return json.load(response)
    finally:
        conn.close()


@contextmanager
def session(connection, targets):
    binding = owner.get()
    if (not binding or not binding[1] or not targets or
            connection.administrative_status != "enabled" or connection.vendor != "checkpoint"
            or connection.protocol != "ipsec" or connection.auth_method != "interactive_saml"
            or not os.environ.get("ATLAS_CHECKPOINT_ORIGIN", "").startswith("https://")):
        raise VPNProphylaxisError("checkpoint_not_authorized")
    run, user = binding
    with socket.socket(socket.AF_UNIX) as control:
        control.settimeout(50)
        control.connect(str(ROOT / "control"))
        control.sendall((json.dumps(dict(profile=connection.connection_id,
            tenant=connection.tenant_id, admin=user[0], targets=targets,
            gateway=connection.gateway_host, port=connection.gateway_port or 443)) + "\n").encode())
        key = control.makefile("rb").readline(34).decode().strip()
        if not re.fullmatch("[0-9a-f]{32}", key):
            raise VPNProphylaxisError("checkpoint_denied")
        grant = Grant(run, user, connection, ROOT / key)
        audit.info("checkpoint opened run=%s admin=%s tenant=%s", run, user[0], connection.tenant_id)
        with lock:
            active[run] = grant
        try:
            end = time.monotonic() + 230
            while time.monotonic() < end:
                state = grant.state()
                if state == "COLLECTING":
                    yield LocalCollector(grant, targets)
                    if grant.state() != "COLLECTING":
                        raise VPNProphylaxisError("checkpoint_lost")
                    return
                if state in {"CANCELLED", "FAILED", "AUTH_TIMEOUT"}:
                    raise VPNProphylaxisError("checkpoint_" + state.lower())
                time.sleep(.25)
            raise VPNProphylaxisError("checkpoint_timeout")
        finally:
            with lock:
                active.pop(run, None)
            audit.info("checkpoint closing run=%s state=%s", run, grant.state())
            try:
                control.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            control.settimeout(60)
            control.recv(1)
            if grant.folder.exists():
                raise VPNProphylaxisError("vpn_cleanup_failed")


def lookup(request, run):
    user = identity(request)
    with lock:
        grant = active.get(run)
        if not user or (grant and grant.user != user):
            raise AtlasError(403, "authentication_denied", "Access denied")
        return grant


@router.get("/{run}/authentication")
def status(request: Request, run: str):
    grant = lookup(request, run)
    if not grant:
        return {"state": "IDLE"}
    c = grant.connection
    return dict(state=grant.state(), customer=c.tenant_slug, profile=c.name,
                deadline=grant.deadline(), provider="Microsoft Entra ID")


@router.delete("/{run}/authentication")
def cancel(request: Request, run: str):
    grant = lookup(request, run)
    if grant and grant.state() not in ("COLLECTING", "VALIDATING_TUNNEL"):
        grant.cancelled.set()
    return {"ok": True}


@router.websocket("/{run}/authentication/view")
async def view(ws: WebSocket, run: str):
    origin = os.environ.get("ATLAS_CHECKPOINT_ORIGIN")
    if not origin or ws.headers.getlist("origin") != [origin] or ws.query_params:
        return await ws.close(code=1008)
    try:
        grant = lookup(ws, run)
    except AtlasError:
        return await ws.close(code=1008)
    with lock:
        allowed = grant is not None and grant.state() == "AUTH_REQUIRED"
        if allowed:
            grant.attached = True
    if not allowed:
        return await ws.close(code=1008)
    tasks = []
    writer = None
    try:
        reader, writer = await asyncio.open_unix_connection(str(grant.folder / "browser/view"))
        await ws.accept(subprotocol="binary" if "binary" in ws.scope["subprotocols"] else None)

        async def send():
            while data := await reader.read(65536):
                await ws.send_bytes(data)

        async def receive():
            while True:
                data = await ws.receive_bytes()
                if len(data) > 65536:
                    return
                writer.write(data)
                await writer.drain()

        async def monitor():
            while grant.state() == "AUTHENTICATING" and lookup(ws, run) is grant:
                await asyncio.sleep(.2)

        tasks = [asyncio.create_task(fn()) for fn in (send, receive, monitor)]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if writer:
            writer.close()
        with lock:
            grant.attached = False
        await ws.close()


@router.post("/checkpoint/discover")
def approved_method(request: Request, profile: str, tenant: int, gateway: str, port: int = 443):
    """Return only the customer-approved method if advertised by the gateway."""
    user = identity(request)
    origin = os.environ.get("ATLAS_CHECKPOINT_ORIGIN")
    if not user or not origin or request.headers.get("origin") != origin:
        raise AtlasError(403, "authentication_denied", "Access denied")
    try:
        with socket.socket(socket.AF_UNIX) as control:
            control.settimeout(45)
            control.connect(str(ROOT / "control"))
            control.sendall((json.dumps(dict(profile=profile, tenant=tenant, gateway=gateway,
                admin=user[0], port=port, discover=True)) + "\n").encode())
            method = control.makefile("rb").readline(150).decode().strip()
            if re.fullmatch(r"vpn_[a-zA-Z0-9_-]{1,120}", method):
                return {"method": method}
    except OSError:
        pass
    raise AtlasError(409, "checkpoint_method_unavailable", "No approved method available")


@router.get("/checkpoint/enabled")
def enabled():
    return {"enabled": bool(os.environ.get("ATLAS_CHECKPOINT_ORIGIN"))}
