"""One in-memory grant per active VPN group, bound to the submitting admin session."""
import asyncio
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
import http.client
from ipaddress import IPv4Address
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import threading
import time

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState
from atlas.api.errors import AtlasError
from atlas.prophylaxis.errors import NxosResultStorageError, SSH_AUTH_ERRORS
from atlas.api.operator_auth import SESSION_COOKIE, authenticated_principal
from atlas.vpn.checkpoint import CheckpointError, Profile, hostname
from fastapi.responses import JSONResponse
from atlas.vpn.models import CheckpointDiagnostics, VPNConnectivityTestResult, VPNMFATestState, public_gateway_ipv4
from atlas.vpn.worker_client import InteractiveTestTarget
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
    folder: Path | None
    cancelled: threading.Event = field(default_factory=threading.Event)
    operator_ready: threading.Event = field(default_factory=threading.Event)
    local_claimed: bool = False
    attached: bool = False
    testing: bool = False
    stability_test: bool = False
    debug_ticket: str | None = field(default=None, repr=False)
    cli_only: bool = False
    debug_command: bytes | None = None
    debug_requested: int = 0
    debug_ssh_requested: bool = False
    closing: bool = False
    cleaned: bool = False
    last_poll: float = field(default_factory=time.monotonic)
    result: VPNConnectivityTestResult | None = None

    def tunnel_status(self):
        if self.folder:
            try:
                mode = (self.folder / "transport").read_text().strip()
                if mode in ("udp", "tcpt", "kernel", "ssl"):
                    return {"transport_type": mode, "tunnel_interface": "snx-xfrm" if mode == "kernel" else "snx-tun"}
            except (OSError, UnicodeError):
                pass
        return {}

    def state(self):
        if self.result is not None:
            return "FINISHED"
        if self.closing:
            return "DISCONNECTING"
        if self.cancelled.is_set():
            return "CANCELLED"
        if self.folder is None:
            return "CONNECTING"
        if not self.folder.exists() or (self.folder / "failed").exists():
            return "FAILED"
        if self.testing and (self.folder / "tested").exists():
            return "TESTED"
        if self.testing and (self.folder / "waiting_keepalive").exists():
            return "WAITING_KEEPALIVE"
        if self.debug_ticket and (self.folder / "debug_ready").is_file():
            return "DEBUG_READY"
        if self.testing and (self.folder / "monitoring").exists():
            return "STABILITY_CHECK"
        if self.testing and (self.folder / "address").exists():
            return "CHECKING_TARGET"
        if (self.folder / "validated").exists() and (self.folder / "collector/http").is_socket():
            return "COLLECTING"
        if (self.folder / "authenticated").exists():
            return "VALIDATING_TUNNEL"
        deadline = self.deadline()
        if getattr(self.connection, "checkpoint_browser", "isolated") == "ssh":
            if deadline and deadline <= time.time():
                return "AUTH_TIMEOUT"
            if self.local_claimed:
                return "SSH_AUTHENTICATING"
            if (self.folder / "local-url").is_socket():
                return "SSH_LINK"
            if (self.folder / "ssh_connected").exists():
                return "SSH_WAITING"
            if (self.folder / "ssh/control").is_socket():
                return "SSH_PAIRED" if (self.folder / "ssh/workstation").is_file() else "SSH_REQUIRED"
            return "CONNECTING"
        if deadline:
            if deadline <= time.time():
                return "AUTH_TIMEOUT"
            return "AUTHENTICATING" if self.attached else "AUTH_REQUIRED"
        if (self.folder / "browser/ready").exists():
            return "AUTHENTICATING" if self.attached else "AUTH_REQUIRED"
        return "CONNECTING"

    def deadline(self):
        if self.folder is None:
            return None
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


# Treat the disposable collector as a separate trust boundary. No upstream
# diagnostic text or arbitrary codes may enter backend logs or reports.
_COLLECTOR_ERRORS = frozenset({
    "execution_failed", "unsupported_platform", "ansible_execution_failed",
    "ansible_content_error", "host_key_unknown", "host_key_mismatch",
    "connection_timeout", "authentication_failed", "connection_failed",
    "ssh_negotiation_failed", "parse_failed", *SSH_AUTH_ERRORS, NxosResultStorageError.code,
})


def _collector_failure(response):
    if response.status == 422:
        return "collector_invalid_request"
    if response.status != 502:
        return "vpn_collection_failed"
    try:
        payload = response.read(1025)
        if len(payload) <= 1024:
            data = json.loads(payload)
            error = data.get("error") if isinstance(data, dict) else None
            code = error.get("code") if isinstance(error, dict) else None
            if isinstance(code, str) and code in _COLLECTOR_ERRORS:
                return code
    except (ValueError, RecursionError, http.client.HTTPException, OSError):
        pass
    return "vpn_collection_failed"


def post(path, body):
    conn = http.client.HTTPConnection("localhost")
    conn.sock = socket.socket(socket.AF_UNIX)
    full_f5 = body.get("collector_id") == "f5_raw" and body.get("raw_mode") == "full_collection"
    conn.sock.settimeout(930 if full_f5 else 310)
    try:
        conn.sock.connect(str(path))
        conn.request("POST", "/execute", json.dumps(body), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise VPNProphylaxisError(_collector_failure(response))
        return json.load(response)
    finally:
        conn.close()


@contextmanager
def _lease(grant, targets):
    """One broker lease for either a connectivity test or collection, never both."""
    connection = grant.connection
    payload = dict(profile=connection.connection_id, tenant=connection.tenant_id,
                   admin=grant.user[0], gateway=connection.gateway_host,
                   port=connection.gateway_port or 443)
    payload["job"] = str(grant.run)
    if grant.testing:
        # A legacy broker requires targets and therefore cannot start a collector for a test.
        payload["test_target"] = targets[0]
        if grant.debug_ticket:
            payload["debug"] = True
            if grant.cli_only:
                payload["cli"] = True
        if grant.stability_test:
            payload["stability_test"] = True
    else:
        payload["targets"] = targets
    with socket.socket(socket.AF_UNIX) as control:
        control.settimeout(50)
        control.connect(str(ROOT / "control"))
        control.sendall((json.dumps(payload) + "\n").encode())
        with control.makefile("rb") as stream:
            key = stream.readline(34).decode().strip()
            if key == "tun_unavailable":
                raise VPNProphylaxisError("checkpoint_tun_unavailable")
            if key == "ssh_unconfigured":
                raise VPNProphylaxisError("checkpoint_ssh_unconfigured")
            if not re.fullmatch("[0-9a-f]{32}", key):
                raise VPNProphylaxisError("checkpoint_denied")
            grant.folder = ROOT / key
            audit.info("checkpoint opened run=%s admin=%s tenant=%s", grant.run, grant.user[0], connection.tenant_id)
            def signal_ready():
                while not grant.closing:
                    if grant.debug_ticket:
                        with lock:
                            command, grant.debug_command = grant.debug_command, None
                        if command:
                            try:
                                control.sendall(command)
                            except OSError:
                                grant.cancelled.set()
                                return
                        time.sleep(.2)
                    elif grant.operator_ready.wait(.2):
                        try:
                            control.sendall(b"ready\n")
                        except OSError:
                            grant.cancelled.set()
                        return
            readiness = threading.Thread(target=signal_ready, daemon=True)
            readiness.start()
            try:
                yield
            finally:
                grant.closing = True
                readiness.join(1)
                try:
                    control.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                control.settimeout(60)
                try:
                    ack = stream.readline(16)
                except OSError:
                    raise VPNProphylaxisError("vpn_cleanup_failed") from None
                if grant.folder.exists() or (grant.testing and ack != b"cleaned\n"):
                    raise VPNProphylaxisError("vpn_cleanup_failed")
                grant.cleaned = True
                audit.info("checkpoint closed run=%s", grant.run)


def _denied_host(folder):
    # The worker is a separate trust boundary. Reject links, devices and oversized data.
    try:
        fd = os.open(folder / "destination_denied", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                return hostname(stream.read(254).decode("ascii"))
    except (OSError, UnicodeError, CheckpointError):
        pass
    return None


def _diagnostics(folder):
    try:
        fd = os.open(folder / "diagnostics", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            meta = os.fstat(fd)
            # Six probes and a session total, with bounded numeric packet counters.
            limit = 32 * 1024
            if stat.S_ISREG(meta.st_mode) and meta.st_size <= limit:
                raw = stream.read(limit + 1)
                if len(raw) <= limit:
                    return CheckpointDiagnostics.model_validate_json(raw)
    except (OSError, ValueError):
        pass
    return None


def _wait_ready(grant):
    end = time.monotonic() + (1050 if grant.stability_test or grant.debug_ticket else (410 if grant.testing else 350))
    while time.monotonic() < end:
        if grant.testing and time.monotonic() - grant.last_poll > 15:
            grant.cancelled.set()
        state = grant.state()
        if state == ("TESTED" if grant.testing else "COLLECTING"):
            return
        if state == "FAILED" and grant.testing:
            for marker, reason in _STARTUP_FAILURES.items():
                if (grant.folder / marker).is_file():
                    raise VPNProphylaxisError(reason)
            for kind in ("timeout", "refused", "unreachable"):
                if (grant.folder / ("target_" + kind)).is_file():
                    raise VPNProphylaxisError("checkpoint_target_" + kind)
            if (grant.folder / "target_failed").is_file():
                raise VPNProphylaxisError("checkpoint_target_failed")
            if (grant.folder / "authenticated").exists():
                raise VPNProphylaxisError("checkpoint_tunnel_failed")
            deadline = grant.deadline()
            if deadline:
                if deadline <= time.time():
                    raise VPNProphylaxisError("checkpoint_auth_timeout")
                raise VPNProphylaxisError("checkpoint_auth_failed")
        if state in {"CANCELLED", "FAILED", "AUTH_TIMEOUT"}:
            raise VPNProphylaxisError("checkpoint_" + state.lower())
        time.sleep(.25)
    raise VPNProphylaxisError("checkpoint_timeout")


@contextmanager
def session(connection, targets):
    binding = owner.get()
    if (not binding or not binding[1] or not targets or
            connection.administrative_status != "enabled" or connection.vendor != "checkpoint"
            or connection.protocol not in ("ipsec", "ssl-vpn") or connection.auth_method != "interactive_saml"
            or not os.environ.get("ATLAS_CHECKPOINT_ORIGIN", "").startswith("https://")):
        raise VPNProphylaxisError("checkpoint_not_authorized")
    run, user = binding
    grant = Grant(run, user, connection, None)
    with lock:
        if any(g.result is None for g in active.values()):
            raise VPNProphylaxisError("vpn_test_busy")
        active[run] = grant
    try:
        with _lease(grant, targets):
            _wait_ready(grant)
            yield LocalCollector(grant, targets)
            if grant.state() != "COLLECTING":
                raise VPNProphylaxisError("checkpoint_lost")
    finally:
        with lock:
            active.pop(run, None)


_STARTUP_FAILURES = {
    "debug_expired": "checkpoint_debug_expired",
    "keepalive_failed": "checkpoint_keepalive_failed",
    "tun_unavailable": "checkpoint_tun_unavailable",
    "transport_mismatch": "checkpoint_transport_mismatch",
    "xfrm_sysctl_failed": "checkpoint_xfrm_sysctl_failed",
    "xfrm_link_failed": "checkpoint_xfrm_link_failed",
    "xfrm_policy_failed": "checkpoint_xfrm_policy_failed",
    "ssl_sysctl_failed": "checkpoint_ssl_sysctl_failed",
    "ssl_auth_failed": "checkpoint_ssl_auth_failed",
    "ssl_setup_failed": "checkpoint_ssl_setup_failed",
    "ipsec_setup_failed": "checkpoint_ipsec_setup_failed",
    "ike_denied": "checkpoint_ike_denied",
    "office_mode_failed": "checkpoint_office_mode_failed",
    "ike_exchange_failed": "checkpoint_ike_exchange_failed",
    "ssh_timeout": "checkpoint_ssh_timeout",
    "ssh_lost": "checkpoint_ssh_lost",
    "ssh_no_callback": "checkpoint_ssh_no_callback",
    "ssh_after_callback": "checkpoint_ssh_after_callback",
    "challenge_missing": "checkpoint_challenge_missing",
    "challenge_timeout": "checkpoint_challenge_timeout",
    "destination_denied": "checkpoint_destination_denied",
    "destination_invalid": "checkpoint_destination_invalid",
    "destination_scheme": "checkpoint_destination_scheme",
    "destination_ip": "checkpoint_destination_ip",
    "destination_port": "checkpoint_destination_port",
    "callback_missing": "checkpoint_callback_missing",
    "browser_handoff_failed": "checkpoint_browser_handoff_failed",
    "browser/chromium_exited": "checkpoint_chromium_exited",
    "browser/Xvfb_exited": "checkpoint_display_failed",
    "browser/x11vnc_exited": "checkpoint_viewer_failed",
    "browser/socat_exited": "checkpoint_viewer_failed",
    "browser_launch_failed": "checkpoint_browser_launch_failed",
    "browser/crash": "checkpoint_browser_failed",
    "filter_failed": "checkpoint_filter_failed",
    "discovery_failed": "checkpoint_discovery_failed",
    "discovery_timeout": "checkpoint_discovery_failed",
    "engine_unavailable": "checkpoint_engine_unavailable",
    "method_missing": "checkpoint_method_missing",
}

_TEST_FAILURES = {
    "checkpoint_debug_expired": ("worker", "The ten-minute diagnostic session ended."),
    "checkpoint_keepalive_failed": ("tunnel", "No recent IPsec keepalive reply was confirmed."),
    "checkpoint_tun_unavailable": ("worker", "The worker requires a usable /dev/net/tun. Check Linux TUN support on the Atlas VM."),
    "checkpoint_transport_mismatch": ("tunnel", "The VPN client selected an unexpected transport."),
    "checkpoint_xfrm_sysctl_failed": ("tunnel", "The VPN interface did not inherit the required worker sysctls. Check the installed Runtime Manager."),
    "checkpoint_xfrm_link_failed": ("tunnel", "The IPsec session was negotiated but the worker could not configure the XFRM link."),
    "checkpoint_xfrm_policy_failed": ("tunnel", "The XFRM link was configured but installing IPsec states or policies failed."),
    "checkpoint_ssl_sysctl_failed": ("tunnel", "The SSL TUN interface did not inherit the required worker sysctls."),
    "checkpoint_ssl_auth_failed": ("tunnel", "The VPN client received the browser code but could not establish the SSL session."),
    "checkpoint_ssl_setup_failed": ("tunnel", "The SSL session started but the tunnel interface was not detected."),
    "checkpoint_ipsec_setup_failed": ("tunnel", "The VPN session reached tunnel setup but failed before interface creation."),
    "checkpoint_ike_denied": ("ike", "The gateway explicitly rejected IPsec authentication."),
    "checkpoint_office_mode_failed": ("ike", "The gateway accepted IKE authentication but Office Mode or the subsequent IPsec exchange failed."),
    "checkpoint_ike_exchange_failed": ("ike", "The VPN client received the browser code but did not complete the IPsec exchange."),
    "checkpoint_ssh_unconfigured": ("validation", "Check the workstation registration for this Atlas administrator or the manual SSH configuration."),
    "checkpoint_ssh_no_callback": ("ike", "No browser callback reached the SSH tunnel. Check local network access in the browser and SSH forwarding."),
    "checkpoint_ssh_after_callback": ("ike", "The SSH socket accepted a connection, but the VPN client did not confirm receipt of a browser code."),
    "checkpoint_ssh_timeout": ("worker", "The SSH tunnel was not started in time. Check the paired workstation agent or start the manual SSH profile."),
    "checkpoint_ssh_lost": ("worker", "The SSH session ended before the VPN was ready. Check the workstation connection and start a new sign-in."),
    "checkpoint_challenge_missing": ("ike", "snx-rs returned no SAML sign-in URL. Check the selected login method and VPN gateway."),
    "checkpoint_challenge_timeout": ("ike", "Timed out waiting for the gateway to start SAML sign-in."),
    "checkpoint_destination_denied": ("ike", "The HTTPS sign-in domain is outside the approved profile. Verify the identity provider before adding a domain."),
    "checkpoint_destination_invalid": ("ike", "The gateway returned an invalid sign-in URL. Check the SAML login method and gateway configuration."),
    "checkpoint_destination_scheme": ("ike", "The gateway returned a non-HTTPS sign-in URL. Check the SAML configuration on the gateway."),
    "checkpoint_destination_ip": ("ike", "The sign-in URL uses a literal IP address. The gateway must supply a DNS name for HTTPS sign-in."),
    "checkpoint_destination_port": ("ike", "The sign-in URL uses a port other than HTTPS 443. Check the identity provider configuration."),
    "checkpoint_callback_missing": ("ike", "The VPN client did not start its local SAML callback listener."),
    "checkpoint_browser_handoff_failed": ("worker", "The sign-in link could not be delivered to the isolated browser."),
    "checkpoint_chromium_exited": ("worker", "Chromium exited. Run the offline browser check on the Atlas host to verify sandbox support."),
    "checkpoint_browser_launch_failed": ("worker", "Docker could not launch the isolated browser. Check the Runtime Manager journal."),
    "checkpoint_display_failed": ("worker", "The virtual display stopped before sign-in completed."),
    "checkpoint_viewer_failed": ("worker", "The private browser viewer stopped before sign-in completed."),
    "checkpoint_browser_failed": ("worker", "The isolated browser stopped before sign-in completed."),
    "checkpoint_filter_failed": ("worker", "The worker could not install its network isolation rules."),
    "checkpoint_discovery_failed": ("worker", "The worker could not refresh gateway authentication methods."),
    "checkpoint_engine_unavailable": ("worker", "The worker could not start snx-rs."),
    "checkpoint_method_missing": ("validation", "The saved SAML method is no longer available. Repeat discovery."),
    "checkpoint_cancelled": ("worker", "The test was cancelled."),
    "checkpoint_denied": ("validation", "Check the saved profile, SAML method, customer and Site assignment."),
    "checkpoint_timeout": ("worker", "The Check Point worker timed out."),
    "checkpoint_auth_timeout": ("ike", "Sign-in expired. Start a new test to try again."),
    "checkpoint_auth_failed": ("ike", "Sign-in or tunnel authentication failed."),
    "checkpoint_tunnel_failed": ("tunnel", "Could not verify the tunnel interface, address or route."),
    "checkpoint_target_timeout": ("target", "The last TCP connection to port 22 timed out after 6 seconds."),
    "checkpoint_target_refused": ("target", "The last TCP connection to port 22 was refused."),
    "checkpoint_target_unreachable": ("target", "The network or host was unreachable on the last TCP attempt."),
    "checkpoint_target_failed": ("target", "The approved device did not answer on TCP port 22."),
    "vpn_cleanup_failed": ("cleanup", "The host did not confirm removal of the temporary VPN resources."),
    "checkpoint_failed": ("worker", "Check the Check Point service, browser and gateway configuration."),
}


def _run_test(grant: Grant, target: InteractiveTestTarget):
    started = time.monotonic()
    address = None
    reachable = False
    reason = "checkpoint_failed"
    denied_host = None
    tunnel = {}
    diagnostics = None
    try:
        with _lease(grant, (target.address,)):
            try:
                _wait_ready(grant)
            finally:
                # Read evidence before the broker removes the lease directory.
                tunnel = grant.tunnel_status()
                diagnostics = _diagnostics(grant.folder)
                denied_host = _denied_host(grant.folder)
                try:
                    address = str(IPv4Address((grant.folder / "address").read_text().strip()))
                except (OSError, ValueError):
                    pass
            if not address or grant.state() != "TESTED":
                raise VPNProphylaxisError("checkpoint_tunnel_failed")
            reachable = True
        reason = None
    except VPNProphylaxisError as exc:
        reason = exc.code if exc.code in _TEST_FAILURES else "checkpoint_failed"
    except Exception as exc:
        audit.warning("checkpoint test failed type=%s", type(exc).__name__)
    if grant.folder and not grant.cleaned:
        reason = "vpn_cleanup_failed"
    elif grant.cancelled.is_set():
        reason = "checkpoint_cancelled"
    stage, message = _TEST_FAILURES[reason] if reason else (
        None, "The tunnel, assigned address, route and TCP port 22 were verified. No SSH login was attempted."
    )
    if not reason and grant.stability_test:
        message = "Tunnel checks passed for 10 minutes. TCP port 22 responded at the start and end."
    if reason == "checkpoint_destination_denied" and denied_host:
        message = f"Unapproved sign-in domain: {denied_host}"
    result = VPNConnectivityTestResult(
        connection_id=target.connection.connection_id, device_id=target.device_id,
        device_name=target.device_name, target_ip=target.address, target_port=22,
        status="failed" if reason else "passed", tunnel_established=bool(address),
        target_reachable=reachable, assigned_address=address, disconnected=grant.cleaned, **tunnel,
        duration_ms=int(1000 * (time.monotonic() - started)), failure_stage=stage,
        reason_code=reason, message=message, diagnostics=diagnostics,
    )
    status = result.status
    if grant.debug_ticket and grant.cleaned and reason in ("checkpoint_cancelled", "checkpoint_debug_expired"):
        status = "closed"
    audit.info("checkpoint %s finished run=%s status=%s cleaned=%s reason=%s transport=%s interface=%s "
               "duration_ms=%s diagnostics=%s", "debug" if grant.debug_ticket else "test",
               grant.run, status, grant.cleaned, reason,
               result.transport_type, result.tunnel_interface, result.duration_ms,
               diagnostics.model_dump_json(exclude_none=True) if diagnostics else "unavailable")
    with lock:
        grant.result = result

    def expire():
        with lock:
            active.pop(grant.run, None)

    timer = threading.Timer(60, expire)
    timer.daemon = True
    timer.start()


def start_connectivity_test(request: Request, target: InteractiveTestTarget, *, stability_test=False) -> VPNMFATestState:
    user = identity(request)
    origin = os.environ.get("ATLAS_CHECKPOINT_ORIGIN", "")
    if not origin.startswith("https://"):
        raise AtlasError(503, "checkpoint_disabled", "Check Point is disabled on this host")
    if not user or request.headers.getlist("origin") != [origin]:
        raise AtlasError(403, "authentication_denied", "Use the approved HTTPS administrator session")
    return launch_test(user, target, stability_test=stability_test)


def launch_test(user, target, *, stability_test=False, debug=False, cli_only=False):
    grant = Grant(secrets.token_hex(16), user, target.connection, None, testing=True,
                  stability_test=stability_test, cli_only=cli_only, debug_ticket=secrets.token_hex(32) if debug else None)
    with lock:
        if any(g.result is None for g in active.values()):
            raise AtlasError(409, "vpn_test_busy", "Another Check Point session is in progress")
        active[grant.run] = grant
    try:
        threading.Thread(target=_run_test, args=(grant, target), daemon=True).start()
    except RuntimeError:
        with lock:
            active.pop(grant.run, None)
        raise AtlasError(503, "checkpoint_unavailable", "Could not start the test") from None
    return VPNMFATestState(operation_id=grant.run, state="connecting")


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
    grant.last_poll = time.monotonic()
    if grant.result is not None:
        return {"state": "FINISHED", "result": grant.result.model_dump(mode="json")}
    c = grant.connection
    return dict(state=grant.state(), customer=c.tenant_slug, profile=c.name,
                deadline=grant.deadline(), provider="SAML", **grant.tunnel_status())


@router.delete("/{run}/authentication")
def cancel(request: Request, run: str):
    grant = lookup(request, run)
    if grant and grant.testing:
        if request.headers.getlist("origin") != [os.environ.get("ATLAS_CHECKPOINT_ORIGIN")]:
            raise AtlasError(403, "authentication_denied", "Access denied")
        if grant.result is None:
            grant.cancelled.set()
    elif grant and grant.state() not in ("COLLECTING", "VALIDATING_TUNNEL"):
        grant.cancelled.set()
    return {"ok": True}


@router.post("/{run}/authentication/local")
def local_sign_in(request: Request, run: str):
    grant = lookup(request, run)
    if not grant or request.headers.getlist("origin") != [os.environ.get("ATLAS_CHECKPOINT_ORIGIN")]:
        raise AtlasError(403, "authentication_denied", "Access denied")
    return claim_local_link(grant)


def claim_local_link(grant):
    with lock:
        if grant.local_claimed or grant.state() != "SSH_LINK":
            raise AtlasError(409, "link_unavailable", "No pending local sign-in")
        grant.local_claimed = True
    c = grant.connection
    try:
        with socket.socket(socket.AF_UNIX) as channel:
            channel.settimeout(3)
            channel.connect(str(grant.folder / "local-url"))
            with channel.makefile("rb") as stream:
                raw = stream.readline(16386)
        if not raw.endswith(b"\n") or len(raw) > 16385:
            raise ValueError()
        url = raw[:-1].decode("ascii")
        Profile(c.gateway_host, (c.gateway_host, *c.checkpoint_auth_hosts)).validate_destination(url)
        if grant.state() != "SSH_AUTHENTICATING":
            raise ValueError()
    except (OSError, ValueError, CheckpointError):
        grant.cancelled.set()
        raise AtlasError(409, "link_unavailable", "Cannot start local sign-in") from None
    return JSONResponse({"url": url}, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.post("/{run}/authentication/ready")
def viewer_ready(request: Request, run: str):
    grant = lookup(request, run)
    if not grant or request.headers.getlist("origin") != [os.environ.get("ATLAS_CHECKPOINT_ORIGIN")]:
        raise AtlasError(403, "authentication_denied", "Access denied")
    with lock:
        if not grant.attached or grant.state() != "AUTHENTICATING":
            raise AtlasError(409, "viewer_not_connected", "Connect the authentication viewer first")
        grant.operator_ready.set()
    return {"ok": True}


@router.websocket("/{run}/authentication/view")
async def view(ws: WebSocket, run: str):
    origin = os.environ.get("ATLAS_CHECKPOINT_ORIGIN")
    if not origin or not origin.startswith("https://") or ws.headers.getlist("origin") != [origin] or ws.query_params:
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
            try:
                while grant.state() == "AUTHENTICATING" and lookup(ws, run) is grant:
                    await asyncio.sleep(.2)
            except AtlasError:
                grant.cancelled.set()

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
        # A browser may have closed the transport before the relay finished.
        if ws.application_state != WebSocketState.DISCONNECTED:
            with suppress(WebSocketDisconnect):
                await ws.close()


DISCOVERY_ERRORS = {
    "dns_failed": "The Atlas host could not resolve the gateway IPv4 address. Check the FQDN and DNS or enter the approved gateway IPv4 address.",
    "gateway_denied": "The gateway must resolve only to public unicast IPv4 addresses.",
    "image_missing": "The Check Point worker image is missing. Run atlasctl deploy.",
    "launch_failed": "Docker could not start the Check Point worker. Check the Runtime Manager journal.",
    "worker_exited": "The Check Point worker stopped before returning a result.",
    "worker_failed": "The Check Point worker failed during initialization.",
    "filter_failed": "The worker could not install its network isolation rules. Check nftables and NET_ADMIN.",
    "engine_unavailable": "The worker could not start snx-rs.",
    "discovery_failed": "snx-rs could not retrieve gateway information. Check the VPN FQDN, port and TLS trust.",
    "discovery_timeout": "The Check Point gateway did not respond in time.",
    "no_saml": "The gateway returned no supported SAML login methods.",
    "runtime_unavailable": "The Check Point service did not return a valid response. Check its systemd journal.",
    "runtime_timeout": "The Check Point service timed out. Check for an active session.",
}


def discovery_failure(code):
    if not isinstance(code, str) or code not in DISCOVERY_ERRORS:
        code = "runtime_unavailable"
    status = 409 if code == "no_saml" else 503
    raise AtlasError(status, "checkpoint_" + code, DISCOVERY_ERRORS[code])


@router.post("/checkpoint/discover")
def approved_method(request: Request, profile: str, tenant: int, gateway: str, port: int = 443,
                    gateway_ipv4: str | None = None):
    """Discover SAML methods before the customer profile is saved."""
    user = identity(request)
    origin = os.environ.get("ATLAS_CHECKPOINT_ORIGIN")
    if not user or not origin or request.headers.get("origin") != origin:
        raise AtlasError(403, "authentication_denied", "Access denied")
    return discover_methods(request, user[0], profile, tenant, gateway, port, gateway_ipv4)


def discover_methods(request, admin, profile, tenant, gateway, port, gateway_ipv4):
    from atlas.vpn.service import VPNRegistryError
    try:
        request.app.state.dependencies.vpn._tenant(tenant)
    except VPNRegistryError as exc:
        raise AtlasError(exc.status_code, exc.code, "Customer validation failed") from None
    frame = dict(profile=profile, tenant=tenant, gateway=gateway, admin=admin, port=port, discover=True)
    if gateway_ipv4 is not None:
        try:
            frame["gateway_ipv4"] = public_gateway_ipv4(gateway_ipv4)
        except ValueError:
            raise AtlasError(422, "invalid_gateway_ipv4", "Enter a public unicast IPv4 address.") from None
    try:
        with socket.socket(socket.AF_UNIX) as control:
            control.settimeout(45)
            control.connect(str(ROOT / "control"))
            control.sendall((json.dumps(frame) + "\n").encode())
            result = json.loads(control.makefile("rb").readline(16384))
    except TimeoutError:
        discovery_failure("runtime_timeout")
    except (OSError, ValueError, TypeError):
        discovery_failure("runtime_unavailable")
    if not isinstance(result, dict):
        discovery_failure("runtime_unavailable")
    if "error" in result:
        discovery_failure(result["error"])
    methods = result.get("methods")
    if not isinstance(methods, list) or len(methods) > 64 or not all(
        isinstance(value, str) and re.fullmatch(r"vpn_[a-zA-Z0-9_-]{1,120}", value)
        for value in methods
    ):
        discovery_failure("runtime_unavailable")
    if not methods:
        discovery_failure("no_saml")
    return {"methods": methods}


@router.get("/checkpoint/enabled")
def enabled():
    return {"enabled": bool(os.environ.get("ATLAS_CHECKPOINT_ORIGIN")) and (ROOT / "control").is_socket()}
