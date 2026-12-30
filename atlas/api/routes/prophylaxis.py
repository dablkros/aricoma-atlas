"""HTTP boundary for explicit Profylaxia checks and local history."""

import json
import tempfile
import zipfile
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from atlas.api.errors import AtlasError
from atlas.api.operator_auth import require_operator
from atlas.api.schemas.prophylaxis import ProphylaxisDeviceResponse
from atlas.prophylaxis.cisco_raw import NXOS_LONG_OUTPUT_BYTES
from atlas.prophylaxis.nxos_health import nxos_health
from atlas.prophylaxis.nxos_logs import nxos_manifest
from atlas.prophylaxis.f5_logs import build_manifest
from atlas.prophylaxis.models import StoredCPUCheckResult
from atlas.prophylaxis.f5_health import health
from atlas.prophylaxis.overview import overview
from atlas.prophylaxis.raw_export import export_device, site_export
from atlas.prophylaxis.run_models import ProphylaxisRun
from atlas.prophylaxis.run_store import RunNotFoundError, RunStoreError
from atlas.prophylaxis.store import ResultStoreError
from atlas.services.errors import DependencyError


router = APIRouter(prefix="/prophylaxis", tags=["prophylaxis"])


def _report(request: Request, run_id: UUID, artifact: str) -> dict:
    try:
        return request.app.state.dependencies.prophylaxis_runs.store.read_site_report(
            run_id, artifact
        )
    except RunNotFoundError:
        raise AtlasError(404, "prophylaxis_report_not_found", "The report does not exist") from None
    except RunStoreError:
        raise AtlasError(500, "prophylaxis_run_store_unavailable", "The report is unavailable") from None


def _report_device(payload: dict, device_id: int) -> dict:
    for report in payload.get("devices", []):
        identity = report.get("device") if isinstance(report, dict) else None
        if isinstance(identity, dict) and identity.get("netbox_id") == device_id:
            return report
    raise AtlasError(404, "prophylaxis_device_report_not_found", "The device report does not exist")


def _report_summary(payload: dict) -> dict:
    devices = payload.get("devices", [])
    counters = {
        "devices_total": len(devices), "devices_successful": 0,
        "devices_partial": 0, "devices_failed": 0,
        "commands_attempted": 0, "commands_successful": 0, "commands_unsupported": 0,
        "commands_failed": 0, "commands_skipped": 0, "parsing_successful": 0,
        "parsing_failed": 0, "parsing_unavailable": 0,
    }
    summaries = []
    for report in devices:
        collection = report.get("collection") or {}
        _, outputs = overview(report)
        collection_status = collection.get("status")
        if collection_status == "completed":
            counters["devices_successful"] += 1
        elif collection_status == "failed":
            counters["devices_failed"] += 1
        else:
            counters["devices_partial"] += 1
        counters["commands_attempted"] += int(collection.get("attempted", collection.get("total_commands")) or 0)
        counters["commands_successful"] += int(collection.get("successful") or 0)
        counters["commands_unsupported"] += int(collection.get("unsupported") or 0)
        counters["commands_failed"] += sum(int(collection.get(key) or 0) for key in ("permission_denied", "timeout", "error"))
        if report.get("f5_window") or report.get("nxos_window"):
            skipped = sum(
                row.get("reason_code") == "not_executed" or
                (bool((report.get("nxos_window") or {}).get("error")) and row.get("command") == "show logging logfile") or
                (bool((report.get("f5_window") or {}).get("error")) and row.get("command", "").startswith("show sys log "))
                for row in report.get("ignored_commands", [])
            )
            counters["commands_skipped"] += skipped
            counters["commands_failed"] += (
                int(collection.get("truncated") or 0) + int(collection.get("empty") or 0) - skipped
            )
        counters["parsing_successful"] += sum(item.get("parsing_status") == "success" for item in outputs.values())
        counters["parsing_failed"] += sum(item.get("parsing_status") in {"parse_error", "empty_result"} for item in outputs.values())
        counters["parsing_unavailable"] += sum(item.get("parsing_status") == "no_parser" for item in outputs.values())
        identity = report.get("device") or {}
        summaries.append({
            "netbox_id": identity.get("netbox_id"),
            "hostname": identity.get("hostname"),
            "management_ip": identity.get("management_ip"),
            "platform": identity.get("platform"),
            "device_type": identity.get("device_type"),
            "collection_status": collection.get("status"),
            "commands": len(outputs) + len(report.get("ignored_commands") or []),
        })
    return {
        "schema_version": payload.get("schema_version"),
        "run_id": payload.get("run_id"),
        "tenant": payload.get("tenant"), "site": payload.get("site"),
        "started_at": payload.get("started_at"), "generated_at": payload.get("generated_at"),
        **counters, "devices": summaries,
    }


def run_authorized(request: Request) -> None:
    require_operator(request, scope="prophylaxis")


def _dependency_error(exc: DependencyError) -> AtlasError:
    code = (
        "netbox_authentication_failed"
        if exc.reason == "authentication_failed"
        else "netbox_unavailable"
    )
    return AtlasError(503, code, "NetBox is unavailable")


@router.get(
    "/devices",
    response_model=list[ProphylaxisDeviceResponse],
    status_code=status.HTTP_200_OK,
    summary="List devices eligible for the CPU utilization check",
)
def prophylaxis_devices(request: Request) -> list[ProphylaxisDeviceResponse]:
    try:
        devices = request.app.state.dependencies.prophylaxis.list_devices()
    except DependencyError as exc:
        raise _dependency_error(exc) from None
    return [
        ProphylaxisDeviceResponse(
            id=item.id,
            name=item.name,
            ip=item.ip,
            platform=item.platform,
        )
        for item in devices
    ]


@router.post(
    "/devices/{device_id}/checks/cpu",
    response_model=StoredCPUCheckResult,
    status_code=status.HTTP_200_OK,
    summary="Run and persist one CPU utilization check",
)
def run_cpu_check(device_id: int, request: Request) -> StoredCPUCheckResult:
    try:
        return request.app.state.dependencies.prophylaxis.run_cpu_check(device_id)
    except ResultStoreError:
        raise AtlasError(
            500,
            "result_store_unavailable",
            "The Profylaxia result could not be stored",
        ) from None


@router.get(
    "/results",
    response_model=list[StoredCPUCheckResult],
    status_code=status.HTTP_200_OK,
    summary="List recent locally stored Profylaxia results",
)
def prophylaxis_results(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[StoredCPUCheckResult]:
    try:
        return request.app.state.dependencies.prophylaxis.result_history(limit)
    except ResultStoreError:
        raise AtlasError(
            500,
            "result_store_unavailable",
            "The Profylaxia result history is unavailable",
        ) from None


@router.get("/tenants", dependencies=[Depends(run_authorized)])
def prophylaxis_tenants(request: Request) -> list[dict]:
    """Tenants with active, enabled devices, without device or credential details."""
    try:
        return request.app.state.dependencies.prophylaxis_runs.tenant_options()
    except DependencyError as exc:
        raise _dependency_error(exc) from None


@router.post(
    "/tenants/{tenant_id}/runs",
    response_model=ProphylaxisRun,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Launch selected checks for one NetBox tenant",
    dependencies=[Depends(run_authorized)],
)
def launch_tenant_run(
    tenant_id: Annotated[int, Path(gt=0)], request: Request, background: BackgroundTasks,
) -> ProphylaxisRun:
    return _launch_run(request, background, tenant_id)


@router.post(
    "/runs",
    response_model=ProphylaxisRun,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Launch checks selected in NetBox",
    dependencies=[Depends(run_authorized)],
)
def launch_device_facts_run(
    request: Request,
    background: BackgroundTasks,
) -> ProphylaxisRun:
    return _launch_run(request, background, None)


def _launch_run(request: Request, background: BackgroundTasks, tenant_id: int | None) -> ProphylaxisRun:
    service = request.app.state.dependencies.prophylaxis_runs
    try:
        run = service.submit(tenant_id=tenant_id)
    except RunStoreError:
        raise AtlasError(
            500,
            "prophylaxis_run_store_unavailable",
            "The Profylaxia run could not be created",
        ) from None
    from atlas.vpn.interactive import identity, owned_run
    import os
    origin = os.environ.get("ATLAS_CHECKPOINT_ORIGIN")
    user = identity(request) if origin and request.headers.get("origin") == origin else None
    if user:
        background.add_task(owned_run, service, run.run_id, user)
    else:
        background.add_task(service.run, run.run_id)
    return run


@router.get(
    "/runs",
    response_model=list[ProphylaxisRun],
    dependencies=[Depends(run_authorized)],
    summary="List recent Profylaxia collection runs",
)
def list_device_facts_runs(
    request: Request, limit: int = Query(default=20, ge=1, le=100),
) -> tuple[ProphylaxisRun, ...]:
    try:
        return request.app.state.dependencies.prophylaxis_runs.list_runs(limit)
    except RunStoreError:
        raise AtlasError(500, "prophylaxis_run_store_unavailable", "The run history is unavailable") from None


@router.get(
    "/runs/{run_id}",
    response_model=ProphylaxisRun,
    status_code=status.HTTP_200_OK,
    summary="Read selected-check execution status and summary",
    dependencies=[Depends(run_authorized)],
)
def device_facts_run(run_id: UUID, request: Request) -> ProphylaxisRun:
    try:
        return request.app.state.dependencies.prophylaxis_runs.get(run_id)
    except RunNotFoundError:
        raise AtlasError(
            404,
            "prophylaxis_run_not_found",
            "The Profylaxia run does not exist",
        ) from None
    except RunStoreError:
        raise AtlasError(
            500,
            "prophylaxis_run_store_unavailable",
            "The Profylaxia run status is unavailable",
        ) from None


@router.get(
    "/runs/{run_id}/charts/{artifact}",
    response_class=FileResponse,
    dependencies=[Depends(run_authorized)],
    summary="Read one generated Profylaxia chart",
)
def prophylaxis_chart(
    run_id: UUID,
    artifact: str,
    request: Request,
) -> FileResponse:
    try:
        path = request.app.state.dependencies.prophylaxis_runs.store.chart_path(
            run_id, artifact
        )
    except RunNotFoundError:
        raise AtlasError(
            404,
            "prophylaxis_chart_not_found",
            "The Profylaxia chart does not exist",
        ) from None
    except RunStoreError:
        raise AtlasError(
            500,
            "prophylaxis_run_store_unavailable",
            "The Profylaxia chart is unavailable",
        ) from None
    return FileResponse(
        path,
        media_type="image/svg+xml",
        filename=artifact,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/runs/{run_id}/reports/{artifact}",
    dependencies=[Depends(run_authorized)],
    summary="Read a bounded site-report summary",
)
def prophylaxis_report_summary(run_id: UUID, artifact: str, request: Request) -> dict:
    return _report_summary(_report(request, run_id, artifact))


@router.get(
    "/runs/{run_id}/reports/{artifact}/devices/{device_id}",
    dependencies=[Depends(run_authorized)],
    summary="Read one device report without raw command output",
)
def prophylaxis_report_device(
    run_id: UUID, artifact: str, device_id: int, request: Request,
) -> dict:
    report = _report_device(_report(request, run_id, artifact), device_id)
    facts, projected = overview(report)
    f5 = health(report, facts)
    nexus = nxos_health(report, facts)
    outputs = []
    for command, item in projected.items():
        outputs.append({key: value for key, value in item.items() if key != "stdout"} | {"command": command})
    return {
        **{key: value for key, value in report.items() if key != "outputs"},
        "outputs": outputs,
        "identity": facts,
        **({"nxos_health": nexus} if nexus else {}),
        **({"f5_health": f5} if f5 else {}),
        **({"weekly_logs": nxos_manifest(report, export_device(report))} if report.get("nxos_window") else {}),
        **({"weekly_logs": build_manifest(report, export_device(report))} if report.get("f5_window") else {}),
    }


@router.get(
    "/runs/{run_id}/reports/{artifact}/devices/{device_id}/commands/{command_id}",
    dependencies=[Depends(run_authorized)],
    summary="Read one bounded raw command result",
)
def prophylaxis_report_command(
    run_id: UUID, artifact: str, device_id: int, command_id: str, request: Request,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=32768, ge=1, le=65536),
    full: bool = False,
) -> dict:
    report = _report_device(_report(request, run_id, artifact), device_id)
    _, projected = overview(report)
    for command, item in projected.items():
        if item.get("command_id") != command_id:
            continue
        raw = str(item.get("stdout") or "")
        if full and report.get("nxos_window"):
            # Avoid repeatedly reading a large site report for each 64 KiB slice.
            limit = NXOS_LONG_OUTPUT_BYTES
        return {
            **{key: value for key, value in item.items() if key != "stdout"},
            "command": command, "raw_output": raw[offset:offset + limit],
            "raw_offset": offset, "raw_total_characters": len(raw),
            "raw_response_truncated": offset + limit < len(raw),
        }
    raise AtlasError(404, "prophylaxis_command_not_found", "The command result does not exist")


@router.get(
    "/runs/{run_id}/reports/{artifact}/devices/{device_id}/logs/{filename}",
    dependencies=[Depends(run_authorized)],
    summary="Download a device weekly log, manifest or ZIP",
)
def weekly_log_download(run_id: UUID, artifact: str, device_id: int, filename: str,
                        request: Request) -> Response:
    store = request.app.state.dependencies.prophylaxis_runs.store
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    try:
        files = store.log_files(run_id, artifact, device_id)
        if filename == "logs.zip":
            archive = tempfile.TemporaryFile()
            try:
                with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
                    for name, path in files.items():
                        bundle.write(path, name)
                archive.seek(0)
            except Exception:
                archive.close()
                raise

            def chunks():
                with archive:
                    while block := archive.read(65536):
                        yield block

            headers["Content-Disposition"] = f'attachment; filename="{device_id}-logs.zip"'
            return StreamingResponse(chunks(), media_type="application/zip", headers=headers)
        if filename not in files:
            raise RunNotFoundError()
        mime = "application/json" if filename == "manifest.json" else "text/plain"
        return FileResponse(files[filename], media_type=mime, filename=filename, headers=headers)
    except RunNotFoundError:
        raise AtlasError(404, "prophylaxis_log_not_found", "The log is unavailable") from None
    except (OSError, RunStoreError):
        raise AtlasError(500, "prophylaxis_run_store_unavailable", "The report is unavailable") from None


@router.get(
    "/runs/{run_id}/reports/{artifact}/download",
    response_class=JSONResponse,
    dependencies=[Depends(run_authorized)],
    summary="Download Atlas 1.0 raw CLI JSON for a site",
)
def prophylaxis_report_download(
    run_id: UUID, artifact: str, request: Request, f5: bool = False,
) -> Response:
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if not f5:
        # Read through the same ownership, path and size checks as the explorer.
        site = _report(request, run_id, artifact)
        try:
            payload = site_export(site)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise AtlasError(500, "prophylaxis_run_store_unavailable", "The report is unavailable") from None
        headers["Content-Disposition"] = f'attachment; filename="{artifact}"'
        if any(report.get("f5_window") or report.get("nxos_window") for report in site["devices"]):
            def encoded():
                encoder = json.JSONEncoder(ensure_ascii=False, indent=2, allow_nan=False)
                buffer = bytearray()
                for part in encoder.iterencode(payload):
                    buffer.extend(part.encode("utf-8"))
                    if len(buffer) >= 65536:
                        yield bytes(buffer)
                        buffer.clear()
                yield bytes(buffer) + b"\n"

            return StreamingResponse(encoded(), media_type="application/json", headers=headers)
        return Response(
            content=json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            media_type="application/json",
            headers=headers,
        )
    try:
        store = request.app.state.dependencies.prophylaxis_runs.store
        path = store.site_report_path(run_id, artifact, f5=True)
    except RunNotFoundError:
        raise AtlasError(404, "prophylaxis_report_not_found", "The report does not exist") from None
    except RunStoreError:
        raise AtlasError(500, "prophylaxis_run_store_unavailable", "The report is unavailable") from None
    return FileResponse(path, media_type="application/json", filename=artifact, headers=headers)


@router.get(
    "/runs/{run_id}/report.txt",
    response_class=FileResponse,
    dependencies=[Depends(run_authorized)],
    summary="Download the existing readable text report",
)
def prophylaxis_text_report(run_id: UUID, request: Request) -> FileResponse:
    try:
        path = request.app.state.dependencies.prophylaxis_runs.store.text_report_path(run_id)
    except RunNotFoundError:
        raise AtlasError(404, "prophylaxis_report_not_found", "The report does not exist") from None
    except RunStoreError:
        raise AtlasError(500, "prophylaxis_run_store_unavailable", "The report is unavailable") from None
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename=f"{run_id}.txt", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


__all__ = ["router"]
