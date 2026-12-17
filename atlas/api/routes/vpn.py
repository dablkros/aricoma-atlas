"""Authorized REST API for the persistent VPN connection registry."""

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time

from pydantic import BaseModel, ConfigDict, Field
from atlas.api.operator_auth import SESSION_COOKIE, authenticated_principal
from atlas.api.routes.workstations import session as browser_session
from atlas.vpn import interactive

from fastapi import APIRouter, Depends, Query, Request, Response, status

from atlas.api.errors import AtlasError
from atlas.api.operator_auth import require_operator, validated_operator_token
from atlas.api.request_context import get_request_id
from atlas.vpn.models import (
    VPNAssignmentRequest,
    VPNConnectionCreate,
    VPNConnectionPage,
    VPNConnectionPatch,
    VPNConnectionRecord,
    VPNConnectivityTestRequest,
    VPNConnectivityTestResult,
    VPNMFATestState,
    VPNOTPRequest,
    VPNResolutionResult,
    VPNValidationResult,
)
from atlas.vpn.service import VPNRegistryError
from atlas.vpn.worker_client import InteractiveTestTarget, VPNWorkerError
from atlas.vpn.interactive import start_connectivity_test
from atlas.vpn.import_models import ProfileImportRequest, ProfileInspectRequest
from atlas.vpn.import_service import VPNImportError, inspect_profile


router = APIRouter(prefix="/v1/vpn", tags=["vpn"])
logger = logging.getLogger("atlas.vpn")


def authorized(request: Request) -> None:
    require_operator(request, scope="vpn")


def _translate(operation):
    try:
        return operation()
    except VPNRegistryError as exc:
        messages = {
            "connection_not_found": "VPN connection was not found",
            "connection_id_conflict": "VPN connection ID already exists",
            "vpn_registry_unavailable": "VPN registry is unavailable",
            "netbox_unavailable": "NetBox is unavailable",
            "vpn_secret_not_found": "VPN secret reference was not found",
            "vpn_secret_validation_unavailable": "VPN secret validation is unavailable",
        }
        raise AtlasError(
            exc.status_code,
            exc.code,
            messages.get(exc.code, "VPN connection validation failed"),
        ) from None


def _test_translate(operation):
    try:
        return operation()
    except VPNWorkerError as exc:
        messages = {
            "vpn_worker_unavailable": "The isolated VPN worker is unavailable",
            "vpn_worker_invalid_response": "The VPN worker returned an invalid response",
            "vpn_worker_failed": "The VPN worker could not run the test",
            "vpn_worker_authentication_failed": "Atlas could not authenticate to the isolated VPN worker",
            "vpn_worker_request_rejected": "The isolated VPN worker rejected the test request",
            "vpn_worker_identity_unavailable": "The isolated VPN worker identity is unavailable",
            "checkpoint_port_unsupported": "Check Point tests require TCP port 22",
            "checkpoint_ipv4_required": "Select a device with a management IPv4 address",
            "vpn_test_busy": "Another VPN test is already running",
            "vpn_test_target_not_assigned": "The selected device does not use this VPN",
            "vpn_driver_not_testable": "This VPN driver cannot be tested by the current worker",
            "connection_disabled": "The VPN connection is disabled",
            "vpn_mfa_not_configured": "This VPN connection is not configured for interactive MFA",
            "vpn_mfa_operation_not_found": "The MFA operation was not found or has expired",
            "vpn_mfa_not_waiting": "The VPN gateway is not waiting for an authentication code",
        }
        raise AtlasError(
            exc.status_code, exc.code, messages.get(exc.code, "VPN connectivity test failed")
        ) from None
    except VPNRegistryError as exc:
        raise AtlasError(exc.status_code, exc.code, "VPN target validation failed") from None


def _assignment_hash(body: VPNAssignmentRequest, plan: dict, token: str) -> str:
    canonical = json.dumps(
        {
            "request": body.model_dump(exclude={"plan_hash"}, mode="json"),
            "plan": plan,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hmac.new(token.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def _import_hash(body: ProfileImportRequest, plan: dict, token: str) -> str:
    # SecretStr masks JSON serialization; bind the real values without exposing them.
    payload = body.model_dump(exclude={'plan_hash'}, mode='json')
    for name in ('profile_base64', 'username', 'password', 'export_password'):
        value = getattr(body, name)
        payload[name] = value.get_secret_value() if value is not None else None
    canonical = json.dumps({'request': payload, 'plan': plan}, sort_keys=True,
                           separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return hmac.new(token.encode('utf-8'), canonical, hashlib.sha256).hexdigest()


def _import_translate(operation):
    try:
        return operation()
    except VPNImportError as exc:
        raise AtlasError(exc.status_code, exc.code, 'VPN profile import failed') from None
    except VPNRegistryError as exc:
        raise AtlasError(exc.status_code, exc.code, 'VPN profile validation failed') from None


@router.get('/forticlient/options')
def forticlient_options(request: Request) -> dict:
    validated_operator_token(request, scope='vpn')
    return _import_translate(request.app.state.dependencies.vpn_import.options)


@router.post('/forticlient/inspect')
def forticlient_inspect(body: ProfileInspectRequest, request: Request) -> dict:
    validated_operator_token(request, scope='vpn')
    return _import_translate(lambda: inspect_profile(body))


@router.post('/forticlient/plan')
def forticlient_plan(body: ProfileImportRequest, request: Request) -> dict:
    token = validated_operator_token(request, scope='vpn')
    result = _import_translate(lambda: request.app.state.dependencies.vpn_import.plan(body))
    result['plan_hash'] = _import_hash(body, result, token)
    return result


@router.post('/forticlient/apply')
def forticlient_apply(body: ProfileImportRequest, request: Request) -> dict:
    token = validated_operator_token(request, scope='vpn')
    preview = _import_translate(lambda: request.app.state.dependencies.vpn_import.plan(body))
    if body.plan_hash is None or not hmac.compare_digest(body.plan_hash, _import_hash(body, preview, token)):
        raise AtlasError(409, 'vpn_import_plan_stale', 'Create a new import plan')
    return _import_translate(lambda: request.app.state.dependencies.vpn_import.apply(body, preview))


@router.get(
    "/connections",
    response_model=VPNConnectionPage,
    dependencies=[Depends(authorized)],
)
def list_connections(
    request: Request,
    tenant_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> VPNConnectionPage:
    return _translate(
        lambda: request.app.state.dependencies.vpn.list(
            tenant_id=tenant_id, limit=limit, offset=offset,
        )
    )


@router.post(
    "/connections",
    response_model=VPNConnectionRecord,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(authorized)],
)
def create_connection(
    body: VPNConnectionCreate, request: Request,
) -> VPNConnectionRecord:
    result = _translate(lambda: request.app.state.dependencies.vpn.create(body))
    logger.info(
        "vpn.connection_created",
        extra={"event": "vpn.connection_created", "connection_id": result.connection_id,
               "tenant_id": result.tenant_id},
    )
    return result


@router.get(
    "/connections/{connection_id}",
    response_model=VPNConnectionRecord,
    dependencies=[Depends(authorized)],
)
def get_connection(connection_id: str, request: Request) -> VPNConnectionRecord:
    return _translate(lambda: request.app.state.dependencies.vpn.get(connection_id))


@router.patch(
    "/connections/{connection_id}",
    response_model=VPNConnectionRecord,
    dependencies=[Depends(authorized)],
)
def patch_connection(
    connection_id: str, body: VPNConnectionPatch, request: Request,
) -> VPNConnectionRecord:
    result = _translate(
        lambda: request.app.state.dependencies.vpn.patch(connection_id, body)
    )
    logger.info(
        "vpn.connection_updated",
        extra={"event": "vpn.connection_updated", "connection_id": connection_id,
               "tenant_id": result.tenant_id},
    )
    return result


@router.delete(
    "/connections/{connection_id}",
    response_model=VPNConnectionRecord,
    dependencies=[Depends(authorized)],
)
def deactivate_connection(
    connection_id: str, request: Request,
) -> VPNConnectionRecord:
    result = _translate(
        lambda: request.app.state.dependencies.vpn.deactivate(connection_id)
    )
    logger.info(
        "vpn.connection_disabled",
        extra={"event": "vpn.connection_disabled", "connection_id": connection_id,
               "tenant_id": result.tenant_id},
    )
    return result


@router.post(
    "/connections/{connection_id}/validate",
    response_model=VPNValidationResult,
    dependencies=[Depends(authorized)],
)
def validate_connection(connection_id: str, request: Request) -> dict:
    return _translate(
        lambda: request.app.state.dependencies.vpn.validate(connection_id)
    )


class DebugTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_id: int = Field(gt=0)


class DebugClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket: str = Field(pattern=r"^[0-9a-f]{64}$")


def _cli_owner(request):
    principal = authenticated_principal(request)
    bearer = request.headers.get("authorization", "")
    if (not principal or principal.role != "admin" or not bearer.startswith("Bearer ")
            or request.headers.get("x-atlas-cli") != "1" or SESSION_COOKIE in request.cookies
            or "origin" in request.headers):
        raise AtlasError(403, "debug_denied", "Use an authenticated atlasctl administrator session.")
    return principal.username, hashlib.sha256(bearer.encode()).digest()


def _debug_session(request, run):
    owner = _cli_owner(request)
    with interactive.lock:
        grant = interactive.active.get(run)
        if not grant or not grant.debug_ticket or grant.user != owner:
            raise AtlasError(403, "debug_denied", "No diagnostic session for this login.")
        return grant


def _direct_cli_enabled():
    return os.getenv("ATLAS_CHECKPOINT_CLI") == "1"


@router.post("/checkpoint/cli-discover")
def cli_discover(request: Request, profile: str, tenant: int, gateway: str,
                 port: int = 443, gateway_ipv4: str | None = None):
    admin, _ = _cli_owner(request)
    if not (_direct_cli_enabled() or os.getenv("ATLAS_CHECKPOINT_ORIGIN")):
        raise AtlasError(503, "checkpoint_disabled", "Enable the Check Point runtime first.")
    return interactive.discover_methods(request, admin, profile, tenant, gateway, port, gateway_ipv4)


@router.post("/connections/{connection_id}/debug", status_code=202)
def start_debug(connection_id: str, body: DebugTarget, request: Request):
    owner = _cli_owner(request)
    if not _direct_cli_enabled() and not re.fullmatch(r"https://[a-z0-9.-]+(:[0-9]{1,5})?", os.getenv("ATLAS_CHECKPOINT_ORIGIN", "")):
        raise AtlasError(503, "checkpoint_disabled", "Enable Check Point CLI or configure the Atlas HTTPS origin.")
    service = request.app.state.dependencies.vpn_test
    if not service:
        raise AtlasError(503, "vpn_worker_unavailable", "VPN worker unavailable.")
    profile = _translate(lambda: service.registry.get(connection_id))
    if profile.driver != "checkpoint-snx" or profile.checkpoint_browser != "ssh":
        raise AtlasError(422, "debug_profile", "Select an enabled Check Point profile with SSH sign-in.")
    target = _test_translate(lambda: service.run(connection_id, device_id=body.device_id,
                                                target_port=22, checkpoint_only=True,
                                                request_id=get_request_id(request)))
    if not isinstance(target, InteractiveTestTarget) or target.connection.checkpoint_browser != "ssh":
        raise AtlasError(409, "debug_profile", "Refresh the Check Point profile.")
    state = interactive.launch_test(owner, target, debug=True, cli_only=_direct_cli_enabled())
    return {"run": state.operation_id, "target": target.address}


@router.get("/debug/{run}")
def debug_status(run: str, request: Request, response: Response):
    grant = _debug_session(request, run)
    response.headers["Cache-Control"] = "no-store"
    grant.last_poll = time.monotonic()
    state = grant.state()
    data = {"state": state, **grant.tunnel_status()}
    if state == "SSH_LINK" and grant.cli_only:
        data["direct"] = True
    elif state == "SSH_LINK":
        data["signin"] = os.environ["ATLAS_CHECKPOINT_ORIGIN"] + "/#atlas-debug=" + grant.debug_ticket
    if state == "FINISHED":
        data.update(cleaned=grant.cleaned, reason=grant.result.reason_code, message=grant.result.message,
                    diagnostics=grant.result.diagnostics)
    elif state == "DEBUG_READY":
        data["diagnostics"] = interactive._diagnostics(grant.folder)
    return data


@router.post("/debug/{run}/cli-link")
def cli_link(run: str, request: Request):
    grant = _debug_session(request, run)
    if not grant.cli_only or not _direct_cli_enabled():
        raise AtlasError(403, "debug_denied", "Direct sign-in is disabled.")
    return interactive.claim_local_link(grant)


@router.post("/debug/claim")
def claim_debug(body: DebugClaim, request: Request):
    admin, _, _ = browser_session(request)
    with interactive.lock:
        grant = next((g for g in interactive.active.values() if g.debug_ticket and not g.cli_only and g.user[0] == admin
                      and hmac.compare_digest(g.debug_ticket, body.ticket)), None)
    if not grant:
        raise AtlasError(403, "debug_denied", "Check the Atlas administrator and sign-in link.")
    return interactive.claim_local_link(grant)


@router.post("/debug/{run}/probe/{method}")
def debug_probe(run: str, method: str, request: Request, response: Response):
    grant = _debug_session(request, run)
    if method not in ("tcp", "nc", "ssh") or grant.state() != "DEBUG_READY":
        raise AtlasError(409, "debug_not_ready", "Wait for the diagnostic tunnel.")
    diag = interactive._diagnostics(grant.folder)
    with interactive.lock:
        if (not diag or grant.debug_requested != len(diag.attempts) or grant.debug_requested >= 6
                or grant.state() != "DEBUG_READY"):
            raise AtlasError(409, "debug_busy", "Probe pending or six checks already requested.")
        reply = {"attempt": grant.debug_requested + 1}
        if method == "ssh":
            if grant.debug_ssh_requested:
                raise AtlasError(409, "debug_ssh_used", "Only one SSH login check per diagnostic session.")
            ticket = secrets.token_hex(32)
            response.headers["Cache-Control"] = "no-store"
            reply.update(lease=grant.folder.name, ticket=ticket)
            grant.debug_command = b"s" + hashlib.sha256(ticket.encode("ascii")).hexdigest().encode("ascii")
            grant.debug_ssh_requested = True
        else:
            grant.debug_command = b"n" if method == "nc" else b"p"
        grant.debug_requested += 1
        return reply


@router.delete("/debug/{run}")
def stop_debug(run: str, request: Request):
    grant = _debug_session(request, run)
    grant.cancelled.set()
    return {"ok": True}


@router.post(
    "/connections/{connection_id}/test",
    response_model=VPNConnectivityTestResult | VPNMFATestState,
    responses={202: {"model": VPNMFATestState}},
    dependencies=[Depends(authorized)],
)
def test_connection(
    connection_id: str, body: VPNConnectivityTestRequest, request: Request, response: Response,
) -> VPNConnectivityTestResult | VPNMFATestState:
    service = getattr(request.app.state.dependencies, "vpn_test", None)
    if service is None:
        raise AtlasError(503, "vpn_worker_unavailable", "The isolated VPN worker is unavailable")
    if body.stability_test and _translate(lambda: service.registry.get(connection_id)).driver != "checkpoint-snx":
        raise AtlasError(422, "stability_unsupported", "The stability test requires Check Point.")
    logger.info(
        "vpn.connectivity_test_started",
        extra={
            "event": "vpn.connectivity_test_started",
            "connection_id": connection_id,
            "device_id": body.device_id,
            "target_port": body.target_port,
        },
    )
    result = _test_translate(
        lambda: service.run(
            connection_id,
            device_id=body.device_id,
            target_port=body.target_port,
            request_id=get_request_id(request),
        )
    )
    if isinstance(result, InteractiveTestTarget):
        response.status_code = status.HTTP_202_ACCEPTED
        return start_connectivity_test(request, result, stability_test=body.stability_test)
    logger.info(
        "vpn.connectivity_test_finished",
        extra={
            "event": "vpn.connectivity_test_finished",
            "connection_id": connection_id,
            "device_id": body.device_id,
            "status": result.status,
            "failure_stage": result.failure_stage,
            "disconnected": result.disconnected,
        },
    )
    return result


@router.post(
    "/connections/{connection_id}/test/mfa",
    response_model=VPNMFATestState,
    dependencies=[Depends(authorized)],
)
def start_mfa_test(
    connection_id: str, body: VPNConnectivityTestRequest, request: Request,
) -> VPNMFATestState:
    service = getattr(request.app.state.dependencies, "vpn_test", None)
    if service is None:
        raise AtlasError(503, "vpn_worker_unavailable", "The isolated VPN worker is unavailable")
    if body.stability_test:
        raise AtlasError(422, "stability_unsupported", "The stability test requires Check Point.")
    return _test_translate(
        lambda: service.start_mfa(
            connection_id,
            device_id=body.device_id,
            target_port=body.target_port,
            request_id=get_request_id(request),
        )
    )


@router.get(
    "/connections/{connection_id}/test/mfa/{operation_id}",
    response_model=VPNMFATestState,
    dependencies=[Depends(authorized)],
)
def get_mfa_test(
    connection_id: str,
    operation_id: str,
    request: Request,
    device_id: int = Query(gt=0),
    target_port: int = Query(default=22, ge=1, le=65535),
) -> VPNMFATestState:
    service = getattr(request.app.state.dependencies, "vpn_test", None)
    if service is None:
        raise AtlasError(503, "vpn_worker_unavailable", "The isolated VPN worker is unavailable")
    return _test_translate(
        lambda: service.mfa_status(
            connection_id,
            operation_id,
            device_id=device_id,
            target_port=target_port,
            request_id=get_request_id(request),
        )
    )


@router.post(
    "/connections/{connection_id}/test/mfa/{operation_id}/otp",
    response_model=VPNMFATestState,
    dependencies=[Depends(authorized)],
)
def submit_mfa_otp(
    connection_id: str,
    operation_id: str,
    body: VPNOTPRequest,
    request: Request,
    device_id: int = Query(gt=0),
    target_port: int = Query(default=22, ge=1, le=65535),
) -> VPNMFATestState:
    service = getattr(request.app.state.dependencies, "vpn_test", None)
    if service is None:
        raise AtlasError(503, "vpn_worker_unavailable", "The isolated VPN worker is unavailable")
    return _test_translate(
        lambda: service.submit_mfa(
            connection_id,
            operation_id,
            body.code.get_secret_value(),
            device_id=device_id,
            target_port=target_port,
            request_id=get_request_id(request),
        )
    )


@router.get(
    "/devices/{device_id}/resolve",
    response_model=VPNResolutionResult,
    dependencies=[Depends(authorized)],
)
def resolve_device(
    device_id: int,
    request: Request,
    tenant_id: int | None = Query(default=None, gt=0),
) -> dict:
    return _translate(
        lambda: request.app.state.dependencies.vpn.resolve_device(
            device_id, expected_tenant=tenant_id,
        )
    )


@router.get("/assignments/options")
def assignment_options(
    request: Request,
    tenant_id: int = Query(gt=0),
) -> dict:
    validated_operator_token(request, scope="vpn")
    return _translate(
        lambda: request.app.state.dependencies.vpn.assignment_options(tenant_id)
    )


@router.post("/assignments/plan")
def plan_assignment(body: VPNAssignmentRequest, request: Request) -> dict:
    token = validated_operator_token(request, scope="vpn")
    plan = _translate(
        lambda: request.app.state.dependencies.vpn.plan_assignment(
            tenant_id=body.tenant_id,
            connection_id=body.connection_id,
            target_type=body.target_type,
            target_ids=body.target_ids,
        )
    )
    plan["plan_hash"] = _assignment_hash(body, plan, token)
    logger.info(
        "vpn.assignment_planned",
        extra={
            "event": "vpn.assignment_planned",
            "tenant_id": body.tenant_id,
            "connection_id": body.connection_id,
            "target_type": body.target_type,
            "target_count": len(body.target_ids),
        },
    )
    return plan


@router.post("/assignments/apply")
def apply_assignment(body: VPNAssignmentRequest, request: Request) -> dict:
    token = validated_operator_token(request, scope="vpn")
    preview = _translate(
        lambda: request.app.state.dependencies.vpn.plan_assignment(
            tenant_id=body.tenant_id,
            connection_id=body.connection_id,
            target_type=body.target_type,
            target_ids=body.target_ids,
        )
    )
    expected = _assignment_hash(body, preview, token)
    if body.plan_hash is None or not hmac.compare_digest(body.plan_hash, expected):
        raise AtlasError(
            409,
            "vpn_assignment_plan_stale",
            "VPN assignment or dependency state changed; create a new plan",
        )
    result = _translate(
        lambda: request.app.state.dependencies.vpn.apply_assignment(
            expected_plan=preview,
            tenant_id=body.tenant_id,
            connection_id=body.connection_id,
            target_type=body.target_type,
            target_ids=body.target_ids,
        )
    )
    result["plan_hash"] = expected
    logger.info(
        "vpn.assignment_applied",
        extra={
            "event": "vpn.assignment_applied",
            "tenant_id": body.tenant_id,
            "connection_id": body.connection_id,
            "target_type": body.target_type,
            "target_count": len(body.target_ids),
        },
    )
    return result


__all__ = ["router"]
