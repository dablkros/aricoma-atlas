"""Cross-cutting HTTP request behavior."""

import logging
import time
from typing import Callable

from fastapi import FastAPI, Request, Response

from atlas.api.errors import AtlasError, _error_response
from atlas.api.operator_auth import authenticated_principal
from atlas.api.request_context import assign_request_id


logger = logging.getLogger("atlas.api")


def _require_ingress_session(request: Request) -> None:
    # Nginx overwrites the forwarded scheme. Preserve local CLI and health probes.
    if request.url.scheme != "https" and request.headers.get("x-forwarded-proto") != "https":
        return
    path = request.url.path
    if path in {"/", "/api/auth/login"} or path.startswith("/static/"):
        return
    if authenticated_principal(request) is None:
        raise AtlasError(401, "authentication_required", "Administrator login required")


def install_request_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def request_logging(request: Request, call_next: Callable) -> Response:
        request_id = assign_request_id(request)
        started = time.perf_counter()
        try:
            _require_ingress_session(request)
            response = await call_next(request)
        except AtlasError as exc:
            response = _error_response(
                request, status_code=exc.status_code, code=exc.code, message=exc.message
            )
        except Exception as exc:
            # Exception messages can contain upstream payloads or credentials.
            # Log the type for correlation, while keeping the response and log
            # event free of arbitrary exception text.
            logger.error(
                "request.failed",
                extra={
                    "event": "request.failed",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "error_type": type(exc).__name__,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                },
            )
            raise

        response.headers["X-Request-ID"] = request_id
        principal = getattr(request.state, "principal", None)
        details = {
            "event": "request.completed",
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
        }
        if principal is not None:
            details.update(
                {
                    "actor": principal.username,
                    "actor_role": principal.role,
                    "authentication": principal.authentication,
                }
            )
        logger.info(
            "request.completed",
            extra=details,
        )
        return response
