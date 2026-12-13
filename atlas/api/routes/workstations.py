"""Session-bound pairing. The CLI hands its public key to the authenticated browser."""
import base64
import hashlib
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import socket
import threading
import time
from zipfile import ZipFile

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from atlas.api.errors import AtlasError
from atlas.api.operator_auth import SESSION_COOKIE, authenticated_principal

router = APIRouter(prefix="/workstations")
pending = {}
lock = threading.Lock()
assets = Path(__file__).resolve().parents[3] / "deployment/workstation"
DNS = r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=64)
    host: str = Field(max_length=253, pattern=DNS)
    port: int = Field(ge=1, le=65535)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: str = Field(pattern=r"^ssh-ed25519 [A-Za-z0-9+/]{68}$")
    proof: str = Field(pattern=r"^[a-f0-9]{64}$")


class Approval(BaseModel):
    fingerprint: str = Field(max_length=80)


class Revocation(BaseModel):
    account: str = Field(pattern=r"^atlasws-[a-f0-9]{16}$")


def denied():
    raise AtlasError(409, "pairing_expired", "Invalid or expired pairing. Start a new pairing in Settings.")


def session(request):
    origin = os.environ.get("ATLAS_CHECKPOINT_ORIGIN", "")
    principal = authenticated_principal(request)
    cookie = request.cookies.get(SESSION_COOKIE)
    if (not principal or principal.role != "admin" or not cookie or "authorization" in request.headers
            or (request.url.scheme != "https" and request.headers.get("x-forwarded-proto") != "https")
            or not re.fullmatch(r"https://[a-z0-9.-]+(:[0-9]{1,5})?", origin)
            or (request.method != "GET" and request.headers.getlist("origin") != [origin])):
        raise AtlasError(403, "workstation_denied", "Use the Atlas HTTPS administrator session.")
    return principal.username, hashlib.sha256(cookie.encode()).digest(), origin


def manager(op, admin, **kwargs):
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(20)
            conn.connect("/run/atlas-checkpoint/workstations")
            conn.sendall(json.dumps(dict(op=op, admin=admin, **kwargs)).encode() + b"\n")
            with conn.makefile("rb") as stream:
                result = json.loads(stream.readline(4096))
    except (OSError, ValueError):
        raise AtlasError(503, "workstation_offline", "Check atlas-workstations.socket on the Atlas VM.") from None
    if "error" in result:
        raise AtlasError(409, "workstation_failed", "Check the restricted SSH account policy and refresh the registration.")
    return result


def fingerprint(key):
    raw = base64.b64decode(key.split()[1], validate=True)
    if len(raw) != 51 or raw[:19] != b"\0\0\0\x0bssh-ed25519\0\0\0 ":
        denied()
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")


def current(identity):
    item = pending.get(identity)
    if not item or item["expires"] <= time.monotonic():
        pending.pop(identity, None)
        denied()
    return item


@router.get("/selection")
def selection(request: Request, response: Response):
    admin, _, _ = session(request)
    response.headers["Cache-Control"] = "no-store"
    return manager("selection", admin)


@router.get("")
def status(request: Request, response: Response):
    admin, _, _ = session(request)
    response.headers["Cache-Control"] = "no-store"
    state = manager("status", admin)
    state["fingerprint"] = fingerprint(state.pop("host_key"))
    return state


@router.post("/begin")
def begin(request: Request, response: Response, body: Settings):
    identity = session(request)
    admin, _, origin = identity
    state = manager("status", admin)
    if not state["ready"]:
        raise AtlasError(409, "ssh_policy_missing", "Install the workstation SSH restrictions on the VM first.")
    if not body.name.strip() or not body.name.isprintable():
        raise AtlasError(422, "invalid_name", "Enter a workstation name.")
    info = dict(**body.model_dump(), origin=origin, admin=admin, expected=state["account"],
                nonce=secrets.token_hex(16), host_key=state["host_key"],
                fingerprint=fingerprint(state["host_key"]))
    code = secrets.token_hex(16)
    with lock:
        for key in list(pending):
            if key[0] == admin or pending[key]["expires"] <= time.monotonic():
                pending.pop(key)
        pending[identity] = dict(info=info, code=code, expires=time.monotonic() + 300)
    response.headers["Cache-Control"] = "no-store"
    return {"code": code, "fingerprint": info["fingerprint"]}


@router.get("/installer")
def installer(request: Request):
    identity = session(request)
    with lock:
        info = current(identity)["info"]
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name in ("bridge.py", "mac.py", "setup.py"):
            archive.write(assets / name, name)
        archive.writestr("enrollment.json", json.dumps(info))
    return Response(data.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="Atlas-Workstation.zip"', "Cache-Control": "no-store"})


@router.post("/claim")
def claim(request: Request, body: Claim):
    identity = session(request)
    with lock:
        item = current(identity)
        info = item["info"]
        digest = hmac.new(item.get("code", "").encode(), (info["nonce"] + "\n" + body.key).encode(), hashlib.sha256)
        if "code" not in item or not hmac.compare_digest(digest.hexdigest(), body.proof):
            denied()
        fp = fingerprint(body.key)
        item.pop("code")
        item.update(key=body.key, fingerprint=fp)
        return dict(name=info["name"], fingerprint=fp, host=info["host"], port=info["port"])


@router.post("/approve")
def approve(request: Request, body: Approval):
    identity = session(request)
    with lock:
        item = current(identity)
        if item.get("fingerprint") != body.fingerprint:
            denied()
        pending.pop(identity)
    info = item["info"]
    return manager("approve", identity[0], key=item["key"],
                   **{k: info[k] for k in ("name", "host", "port", "host_key", "expected")})


@router.post("/revoke")
def revoke(request: Request, body: Revocation):
    admin, _, _ = session(request)
    with lock:
        for key in list(pending):
            if key[0] == admin:
                pending.pop(key)
    return manager("revoke", admin, expected=body.account)
