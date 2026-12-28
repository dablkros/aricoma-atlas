"""Asynchronous orchestration for NetBox-selected Profylaxia groups."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import logging
import re
import threading

from atlas.device_credentials import DeviceValidationError
from atlas.integrations.cisco_support import CiscoEoxRecord, CiscoSupportAPIError
from atlas.prophylaxis.afi import AfiError
from atlas.prophylaxis.afi_evidence import PLATFORMS, project_raw, project_standard
from atlas.prophylaxis.collectors import (
    CollectionPlan,
    CollectorRegistry,
    CollectorTask,
    DEVICE_FACTS_COLLECTOR,
)
from atlas.prophylaxis.errors import (
    DeviceResolutionError,
    ProphylaxisExecutionError,
    UnsupportedPlatformError,
)
from atlas.prophylaxis.evaluation import evaluate_uptime
from atlas.prophylaxis.inventory import (
    InventoryIdentity, hostname_matches, model_matches, raw_identity, valid_serial,
)
from atlas.prophylaxis.nxos_logs import nxos_commands
from atlas.prophylaxis.f5_logs import collection_window, planned_logs
from atlas.prophylaxis.models import (
    CheckId,
    CollectionStatus,
    CollectorId,
    CPUUtilizationValues,
    DeviceFactsValues,
    DiagnosticValues,
    EolStatusValues,
    EoxLifecycleRecord,
    EvaluationOutcome,
    FirmwareRecommendationValues,
    OSVersionValues,
    RawCollectorResult,
    SystemMetricValues,
    UptimeValues,
    expand_check_selection,
)
from atlas.prophylaxis.charts import render_metric_svg
from atlas.prophylaxis.cisco_raw import (
    CISCO_RAW_PLATFORMS,
    CISCO_COMMAND_REGISTRY,
    NXOS_BASE,
    NXOS_LONG_OUTPUT_BYTES,
    CISCO_RAW_SCHEMA_VERSION,
    CiscoRawDeviceReport,
    cisco_raw_commands,
    classify_command_record,
    parse_command_output,
    site_artifact_name,
)
from atlas.prophylaxis.cisco_report import (
    eox_summary, installed_release, suggestion_summary, verified_pid,
)
from atlas.prophylaxis.cisco_logs import enrich_cisco_log_results
from automation.library import atlas_f5_tmsh as f5_tmsh
from atlas.prophylaxis.checkpoint_raw import (
    CHECKPOINT_RAW_PLATFORMS,
    checkpoint_raw_commands,
    parse_checkpoint_command_output,
)
from atlas.prophylaxis.checkpoint_registry import (
    CheckPointProfileError,
    resolve_checkpoint_collection_profile,
)
from atlas.prophylaxis.fortios_raw import (
    FORTIOS_FULL_COMMANDS,
    FORTIOS_IDENTITY_COMMANDS,
    FORTIOS_INTERFACE_NAME,
    FORTIOS_MAX_DISCOVERED_INTERFACES,
    FORTIOS_RAW_PLATFORMS,
    is_allowed_fortios_result_command,
)
from atlas.prophylaxis.platforms import (
    AnsiblePlatformRegistry,
    FORTIOS_SSH_PROFILE,
)
from atlas.prophylaxis.run_models import (
    ModelInventoryValues,
    ProphylaxisChart,
    ProphylaxisCheckResult,
    ProphylaxisRun,
    RunSummary,
    SerialInventoryValues,
    utc_now,
)
from atlas.prophylaxis.run_store import RunStoreError
from atlas.prophylaxis.service import (
    device_target,
    resolve_execution_profile,
    resolve_service_port,
    selected_check_values,
)
from atlas.services.errors import DependencyError


logger = logging.getLogger("atlas.prophylaxis.runs")
OPERATION = "selected_checks"
SERIAL_INVENTORY_CHECK = CheckId.SERIAL_INVENTORY.value
MODEL_INVENTORY_CHECK = CheckId.MODEL_INVENTORY.value
HOSTNAME_INVENTORY_CHECK = "hostname_inventory"
INVENTORY_CHECKS = (SERIAL_INVENTORY_CHECK, MODEL_INVENTORY_CHECK, HOSTNAME_INVENTORY_CHECK)
EXTERNAL_LIFECYCLE_CHECKS = frozenset({
    CheckId.FIRMWARE_RECOMMENDATION,
    CheckId.EOL_STATUS,
})
CISCO_LIFECYCLE_OS_TYPES = {
    "cisco-ios": "IOS",
    "cisco-ios-xe": "IOS-XE",
    "cisco-cbs": None,
    "cisco-cbs250-350": None,
    "cisco-catalyst-1200": None,
    "cisco-catalyst-1300": None,
    "cisco-nxos": "NX-OS",
    "cisco-asa": "ASA",
}
CISCO_LIFECYCLE_PLATFORMS = frozenset(CISCO_LIFECYCLE_OS_TYPES)
IDENTITY_COLLECTORS = frozenset({
    CollectorId.DEVICE_FACTS,
    CollectorId.IOS_IDENTITY,
})
ZABBIX_CHART_METRICS = {CheckId.CPU_UTILIZATION.value: "cpu"}
ZABBIX_CHART_WINDOW = "1h"
MAX_STORED_EOX_RECORDS = 50


class DeviceFactsRunService:
    """Run selected checks plus inventory identity controls for each device."""

    def __init__(
        self,
        netbox,
        openbao,
        *,
        backend,
        store,
        concurrency: int,
        registry: AnsiblePlatformRegistry | None = None,
        collector_registry: CollectorRegistry | None = None,
        inventory_reconciliation_enabled: bool = False,
        zabbix_monitoring=None,
        oxidized=None,
        afi=None,
        cisco_support=None,
        chart_renderer=render_metric_svg,
        vpn_registry=None,
        vpn_session=None,
        vpn_backend=None,
        raw_command_max_bytes: int = 1_048_576,
    ) -> None:
        self.netbox = netbox
        self.openbao = openbao
        self.backend = backend
        self.store = store
        self.concurrency = concurrency
        self.registry = registry or AnsiblePlatformRegistry()
        self.collector_registry = collector_registry or CollectorRegistry()
        self.inventory_reconciliation_enabled = inventory_reconciliation_enabled
        self.zabbix_monitoring = zabbix_monitoring
        self.oxidized = oxidized
        self.afi = afi
        self._afi_samples = {}
        self.cisco_support = cisco_support
        self.chart_renderer = chart_renderer
        self.vpn_registry = vpn_registry
        self.vpn_session = vpn_session
        self.vpn_backend = vpn_backend
        self.raw_command_max_bytes = raw_command_max_bytes
        self._slots = threading.BoundedSemaphore(concurrency)
        self._run_lock = threading.Lock()
        self._oxidized_nodes: dict[str, tuple[dict, ...]] = {}
        self._oxidized_error: str | None = None
        self._raw_report_lock = threading.Lock()
        self._raw_device_reports: list[dict] = []
        self._active_run_id = None
        self._active_run_started_at: datetime | None = None
        self._site_windows = {}

    @staticmethod
    def _tenant(device: dict) -> tuple[int, str] | None:
        tenant = device.get("tenant")
        if not isinstance(tenant, dict):
            return None
        identifier = tenant.get("id")
        if type(identifier) is not int or identifier <= 0:
            return None
        name = tenant.get("name")
        return identifier, name.strip() if isinstance(name, str) and name.strip() else f"Tenant {identifier}"

    def tenant_options(self) -> list[dict]:
        options = {}
        for device in self.netbox.get_prophylaxis_devices():
            tenant = self._tenant(device)
            if tenant:
                identifier, name = tenant
                item = options.setdefault(identifier, {"id": identifier, "name": name, "device_count": 0})
                item["device_count"] += 1
        return sorted(options.values(), key=lambda item: (item["name"].casefold(), item["id"]))

    def submit(self, *, tenant_id: int | None = None) -> ProphylaxisRun:
        return self.store.create(tenant_id=tenant_id)

    def get(self, run_id) -> ProphylaxisRun:
        return self.store.get(run_id)

    def list_runs(self, limit: int = 20) -> tuple[ProphylaxisRun, ...]:
        return self.store.list_runs(limit=limit)

    def run(self, run_id) -> None:
        # The Oxidized snapshot belongs to one run and is shared by that run's
        # per-device workers. Serializing run coordinators prevents snapshots
        # from two API requests from overwriting each other.
        with self._run_lock:
            self._run_serial(run_id)

    def _run_serial(self, run_id) -> None:
        pending = self.store.get(run_id)
        running = pending.model_copy(
            update={"status": "RUNNING", "started_at": utc_now()}
        )
        self.store.save(running)
        with self._raw_report_lock:
            self._raw_device_reports = []
            self._afi_samples = {}
            self._active_run_id = run_id
            self._active_run_started_at = running.started_at
        try:
            if running.tenant_id is None:
                devices = self.netbox.get_prophylaxis_devices()
            else:
                # Check every page locally too, before VPN resolution or any device access.
                candidates = self.netbox.get_prophylaxis_devices(tenant_id=running.tenant_id)
                devices = [
                    device for device in candidates
                    if (tenant := self._tenant(device)) and tenant[0] == running.tenant_id
                ]
                if not devices:
                    self._fail_run(running, "tenant_no_eligible_devices")
                    return
                running = running.model_copy(update={"tenant_name": self._tenant(devices[0])[1]})
                self.store.save(running)
            self._prepare_oxidized_backup_state(devices)
            per_device = self._collect_with_vpn_groups(devices)
            results = tuple(
                result for device_results in per_device for result in device_results
            )
            summary = self._summary(results)
            with self._raw_report_lock:
                raw_device_reports = tuple(self._raw_device_reports)
            raw_reports = self.store.write_site_reports(
                run_id,
                raw_device_reports,
                started_at=running.started_at,
            ) if raw_device_reports else ()
            if (
                summary.failure
                and not summary.success
                and not summary.warning
                and not summary.unknown
            ):
                status = "FAILED"
            elif (
                summary.failure
                or summary.skipped
                or summary.warning
                or summary.unknown
            ):
                status = "PARTIAL"
            else:
                status = "COMPLETED"
            completed = running.model_copy(
                update={
                    "status": status,
                    "finished_at": utc_now(),
                    "summary": summary,
                    "results": results,
                    "charts": self._generate_charts_guarded(run_id, results),
                    "raw_reports": raw_reports,
                }
            )
            enrich = self.afi is not None and status in {"PARTIAL", "COMPLETED"} and any(
                row.platform in PLATFORMS for row in results)
            if enrich:
                completed = completed.model_copy(update={"afi": {"status": "PENDING"}})
            self.store.save(completed)
            if enrich:
                try:
                    self.afi.submit(completed, self._afi_samples.copy(), self.store)
                except Exception:
                    try:
                        self.store.save_afi(run_id, {"status": "UNAVAILABLE", "reason": "QUEUE_ERROR"})
                    except Exception:
                        logger.warning("afi_queue_unavailable")
            logger.info(
                "prophylaxis_run_completed",
                extra={
                    "event": "prophylaxis_run_completed",
                    "run_id": str(run_id),
                    "operation": OPERATION,
                    "status": status,
                    **summary.model_dump(),
                },
            )
        except DependencyError:
            self._fail_run(running, "dependency_unavailable")
        except Exception as exc:
            logger.error(
                "prophylaxis_run_failed",
                extra={
                    "event": "prophylaxis_run_failed",
                    "run_id": str(run_id),
                    "operation": OPERATION,
                    "exception_type": type(exc).__name__,
                },
            )
            self._fail_run(running, "execution_failed")
        finally:
            with self._raw_report_lock:
                self._active_run_id = None
                self._active_run_started_at = None
                self._afi_samples = {}
                self._site_windows.clear()
                for report in self._raw_device_reports:
                    if "_weekly_stream" in report:
                        report["_weekly_stream"].close()
                self._raw_device_reports = []

    def _afi_sample(self, device_id, platform, project, *args):
        if self.afi is None or platform not in PLATFORMS or not device_id:
            return
        try:
            sample = project(*args)
        except AfiError as exc:
            sample = str(exc)
        except Exception:
            sample = "INCOMPLETE_IDENTITY"
        with self._raw_report_lock:
            key = str(device_id)
            self._afi_samples[key] = "AMBIGUOUS_IDENTITY" if key in self._afi_samples else sample

    def _device_failure_results(
        self, device: dict, code: str,
    ) -> tuple[ProphylaxisCheckResult, ...]:
        device_id, name, management_ip, platform = self._identity(device)
        raw_mode = self._selected_raw_mode(device)
        if raw_mode is not None:
            checks = (raw_mode,)
        else:
            known, unknown = self._selected_checks(device)
            checks = tuple(check.value for check in known) + unknown
        return tuple(
            self._check_error(
                device_id, name, management_ip, platform, check,
                "failed", code, log_event=False,
            )
            for check in checks
        )

    def _collect_parallel(
        self, devices: list[dict], *, backend=None,
    ) -> tuple[tuple[ProphylaxisCheckResult, ...], ...]:
        if not devices:
            return ()
        with ThreadPoolExecutor(
            max_workers=self.concurrency,
            thread_name_prefix="atlas-prophylaxis",
        ) as executor:
            return tuple(executor.map(
                lambda device: self._collect_guarded(device, backend=backend),
                devices,
            ))

    def _collect_with_vpn_groups(
        self, devices: list[dict],
    ) -> tuple[tuple[ProphylaxisCheckResult, ...], ...]:
        if self.vpn_registry is None or self.vpn_session is None or self.vpn_backend is None:
            return self._collect_parallel(devices)

        direct: list[dict] = []
        grouped: dict[str, list[dict]] = {}
        collected: list[tuple[ProphylaxisCheckResult, ...]] = []
        for device in devices:
            device_id = device.get("id")
            if isinstance(device_id, bool) or not isinstance(device_id, int):
                collected.append(self._device_failure_results(device, "device_not_found"))
                continue
            try:
                resolved = self.vpn_registry.resolve_for_execution(device_id)
            except Exception as exc:
                collected.append(self._device_failure_results(
                    device, getattr(exc, "code", "vpn_assignment_invalid")
                ))
                continue
            if resolved is None:
                direct.append(device)
            else:
                grouped.setdefault(resolved["connection_id"], []).append(device)

        collected.extend(self._collect_parallel(direct))
        for connection_id, members in grouped.items():
            try:
                connection = self.vpn_registry.get(connection_id)
                target_ips = tuple(
                    management_ip
                    for device in members
                    for management_ip in (self._identity(device)[2],)
                    if management_ip is not None
                )
                if getattr(connection, "driver", None) == "checkpoint-snx":
                    from atlas.vpn.interactive import session
                    if len(target_ips) != len(members):
                        raise ValueError("Missing management target")
                    with session(connection, tuple(dict.fromkeys(target_ips))) as collector:
                        results = self._collect_parallel(members, backend=collector)
                    collected.extend(results)
                    continue
                session_id = self.vpn_session.open(
                    connection,
                    target_ips=tuple(dict.fromkeys(target_ips)),
                )
            except Exception as exc:
                code = getattr(exc, "code", "vpn_connection_failed")
                collected.extend(
                    self._device_failure_results(device, code) for device in members
                )
                continue

            group_results = None
            execution_error = None
            try:
                group_results = self._collect_parallel(
                    members, backend=self.vpn_backend,
                )
            except Exception:
                execution_error = "vpn_collection_failed"
            finally:
                try:
                    self.vpn_session.close(session_id)
                except Exception:
                    execution_error = "vpn_cleanup_failed"
            if execution_error is not None:
                collected.extend(
                    self._device_failure_results(device, execution_error)
                    for device in members
                )
            elif group_results is not None:
                collected.extend(group_results)
        return tuple(collected)

    def _generate_charts_guarded(
        self,
        run_id,
        results: tuple[ProphylaxisCheckResult, ...],
    ) -> tuple[ProphylaxisChart, ...]:
        try:
            return self._generate_charts(run_id, results)
        except Exception as exc:
            logger.warning(
                "prophylaxis_chart_generation_failed",
                extra={
                    "event": "prophylaxis_chart_generation_failed",
                    "run_id": str(run_id),
                    "reason_code": "chart_generation_failed",
                    "exception_type": type(exc).__name__,
                },
            )
            return ()

    def _generate_charts(
        self,
        run_id,
        results: tuple[ProphylaxisCheckResult, ...],
    ) -> tuple[ProphylaxisChart, ...]:
        if self.zabbix_monitoring is None:
            return ()
        candidates = {
            (result.device_id, result.device_name, result.check)
            for result in results
            if result.device_id is not None and result.check in ZABBIX_CHART_METRICS
        }
        if not candidates:
            return ()
        try:
            hosts = {
                self.zabbix_monitoring._tags(host).get("netbox_id"): host
                for host in self.zabbix_monitoring.hosts()
            }
        except DependencyError:
            return tuple(
                self._unavailable_chart(
                    device_id, device_name, check, "zabbix_unavailable"
                )
                for device_id, device_name, check in sorted(candidates)
            )

        charts = []
        for device_id, device_name, check in sorted(candidates):
            metric = ZABBIX_CHART_METRICS[check]
            host = hosts.get(str(device_id))
            if host is None:
                charts.append(
                    self._unavailable_chart(
                        device_id, device_name, check, "monitoring_host_not_found"
                    )
                )
                continue
            try:
                data = self.zabbix_monitoring.metric(
                    str(host["hostid"]), metric, ZABBIX_CHART_WINDOW
                )
                points = list(data["points"])
                if not points:
                    charts.append(
                        self._unavailable_chart(
                            device_id,
                            device_name,
                            check,
                            "metric_history_unavailable",
                        )
                    )
                    continue
                artifact = f"device-{device_id}-{metric}-{ZABBIX_CHART_WINDOW}.svg"
                svg = self.chart_renderer(
                    device_name=device_name,
                    metric=metric,
                    unit=str(data.get("unit") or ""),
                    window=ZABBIX_CHART_WINDOW,
                    points=points,
                )
                self.store.write_chart(run_id, artifact, svg)
                charts.append(
                    ProphylaxisChart(
                        device_id=device_id,
                        device_name=device_name,
                        check=check,
                        metric=metric,
                        window=ZABBIX_CHART_WINDOW,
                        status="generated",
                        artifact=artifact,
                        point_count=len(points),
                    )
                )
            except (
                DependencyError,
                KeyError,
                TypeError,
                ValueError,
                RunStoreError,
            ):
                charts.append(
                    self._unavailable_chart(
                        device_id, device_name, check, "chart_generation_failed"
                    )
                )
        return tuple(charts)

    @staticmethod
    def _unavailable_chart(
        device_id: int,
        device_name: str,
        check: str,
        error: str,
    ) -> ProphylaxisChart:
        return ProphylaxisChart(
            device_id=device_id,
            device_name=device_name,
            check=check,
            metric=ZABBIX_CHART_METRICS[check],
            window=ZABBIX_CHART_WINDOW,
            status="unavailable",
            error=error,
        )

    def _fail_run(self, running: ProphylaxisRun, code: str) -> None:
        self.store.save(
            running.model_copy(
                update={
                    "status": "FAILED",
                    "finished_at": utc_now(),
                    "error": code,
                }
            )
        )

    @staticmethod
    def _selected_checks(
        device: dict,
    ) -> tuple[tuple[CheckId, ...], tuple[str, ...]]:
        fields = device.get("custom_fields")
        fields = fields if isinstance(fields, dict) else {}
        raw_values = selected_check_values(fields.get("profylaxia_checks"))
        platform_data = device.get("platform")
        platform_value = (
            platform_data.get("slug")
            if isinstance(platform_data, dict)
            else None
        )
        platform = platform_value if isinstance(platform_value, str) else None
        return expand_check_selection(raw_values, platform=platform)

    @staticmethod
    def _selected_raw_mode(device: dict) -> str | None:
        fields = device.get("custom_fields")
        fields = fields if isinstance(fields, dict) else {}
        selected = selected_check_values(fields.get("profylaxia_checks"))
        platform_data = device.get("platform")
        platform = platform_data.get("slug") if isinstance(platform_data, dict) else None
        if platform not in (
            CISCO_RAW_PLATFORMS | FORTIOS_RAW_PLATFORMS | CHECKPOINT_RAW_PLATFORMS | {f5_tmsh.PLATFORM}
        ):
            return None
        if CheckId.FULL_COLLECTION.value in selected:
            return CheckId.FULL_COLLECTION.value
        if "identity" in selected:
            return "identity"
        return None

    @staticmethod
    def _raw_identity(device: dict, target=None, collection_profile=None) -> dict:
        device_type = device.get("device_type")
        device_type = device_type if isinstance(device_type, dict) else {}
        manufacturer = device_type.get("manufacturer")
        manufacturer = manufacturer if isinstance(manufacturer, dict) else {}
        tenant = device.get("tenant")
        tenant = tenant if isinstance(tenant, dict) else {}
        site = device.get("site")
        site = site if isinstance(site, dict) else {}
        fields = device.get("custom_fields")
        fields = fields if isinstance(fields, dict) else {}
        device_id, name, management_ip, platform = DeviceFactsRunService._identity(device)
        return {
            "netbox_id": target.id if target is not None else device_id,
            "hostname": target.name if target is not None else name,
            "platform": target.platform if target is not None else platform,
            "manufacturer": manufacturer.get("name") or manufacturer.get("slug"),
            "device_type": device_type.get("model"),
            "management_ip": target.host if target is not None else management_ip,
            "tenant": {
                "id": tenant.get("id"),
                "name": tenant.get("name") or "No tenant",
                "slug": tenant.get("slug") or "no-tenant",
            },
            "site": {
                "id": site.get("id"),
                "name": site.get("name") or "No site",
                "slug": site.get("slug") or "no-site",
            },
            "credential_profile": (
                target.credential_profile if target is not None
                else fields.get("credential_profile")
            ),
            "collection_profile": collection_profile,
        }

    def _append_raw_device_report(self, report: dict) -> None:
        validated = CiscoRawDeviceReport.model_validate(report).model_dump(
            mode="json", exclude_none=True,
        )
        if (validated.get("f5_window") or validated.get("nxos_window")) and self._active_run_id is not None:
            validated = self.store.stage_weekly_report(self._active_run_id, validated)
        with self._raw_report_lock:
            self._raw_device_reports.append(validated)

    def _collect_raw(
        self,
        device: dict,
        mode: str,
        *,
        backend=None,
    ) -> tuple[ProphylaxisCheckResult, ...]:
        started_at = utc_now()
        device_id, name, management_ip, platform = self._identity(device)
        fortios = platform in FORTIOS_RAW_PLATFORMS
        f5 = platform == f5_tmsh.PLATFORM
        checkpoint = platform in CHECKPOINT_RAW_PLATFORMS
        nxos = platform == "cisco-nxos" and mode == "full_collection"
        nxos_specs = CISCO_COMMAND_REGISTRY.resolve(platform, mode) if nxos else ()
        collection_profile = NXOS_BASE.name if nxos else None
        if checkpoint:
            try:
                collection_profile = resolve_checkpoint_collection_profile(device)
            except CheckPointProfileError as exc:
                return (self._check_error(
                    device_id, name, management_ip, platform, mode, "skipped", exc.code,
                ),)
        collector_id = (
            CollectorId.F5_RAW if f5 else
            CollectorId.FORTIOS_RAW if fortios else
            CollectorId.CHECKPOINT_RAW if checkpoint else CollectorId.CISCO_RAW
        )
        window = None
        if (f5 or nxos) and mode == "full_collection":
            site = device.get("site") or {}
            site_id = site.get("id")
            anchor = self._active_run_started_at or started_at
            if type(site_id) is int and self._active_run_id is not None:
                with self._raw_report_lock:
                    if site_id not in self._site_windows:
                        self._site_windows[site_id] = collection_window(self.netbox, device, anchor)
                    window = self._site_windows[site_id]
            else:
                window = collection_window(self.netbox, device, anchor)
        if nxos:
            command_specs = nxos_commands(window.get("range"), plan=True)
        elif f5:
            command_specs = f5_tmsh.PACKS[mode]
            if window:
                window = {**window, "severity_filter": "0-4"}
                command_specs += planned_logs(window)
        elif fortios:
            command_specs = (
                FORTIOS_FULL_COMMANDS
                if mode == CheckId.FULL_COLLECTION.value
                else FORTIOS_IDENTITY_COMMANDS
            )
        elif checkpoint:
            command_specs = checkpoint_raw_commands(collection_profile or "", mode)
        else:
            command_specs = cisco_raw_commands(platform, mode)
        if checkpoint and not command_specs:
            return (self._check_error(
                device_id, name, management_ip, platform, mode, "skipped",
                "unsupported_profile",
            ),)
        commands = tuple(
            item["command"] if isinstance(item, dict) else item
            for item in command_specs
        )
        identity = self._raw_identity(device, collection_profile=collection_profile)
        report = {
            "schema_version": CISCO_RAW_SCHEMA_VERSION,
            "run_id": str(self._active_run_id),
            "mode": mode,
            "device": identity,
            "connection": {"transport": "ssh", "status": "failed"},
            "collection": {
                "status": "failed",
                "total_commands": len(commands),
                "attempted": 0,
                "successful": 0,
                "unsupported": 0,
                "empty": 0,
                "permission_denied": 0,
                "timeout": 0,
                "error": 0,
                "truncated": 0,
            },
            "outputs": {},
            "ignored_commands": [],
            "started_at": started_at.isoformat(),
        }
        if window:
            if nxos:
                report["nxos_window"] = {**window, "pack_version": NXOS_BASE.version,
                                         "severity_filter": "0-4"}
            else:
                report["f5_window"] = window
        stage = "inventory"
        try:
            target = device_target(device)
            identity = self._raw_identity(
                device, target, collection_profile=collection_profile,
            )
            report["device"] = identity
            device_id, name, management_ip, platform = (
                target.id, target.name, target.host, target.platform,
            )
            base_profile = self.registry.resolve(target.platform)
            if fortios:
                # Raw FortiOS collection is intentionally SSH-only. The
                # presence of a fortios-api NetBox service continues to select
                # HTTPS for thematic collectors, but must not redirect this
                # collector or make it depend on an API token.
                profile = FORTIOS_SSH_PROFILE
                resolved_port = FORTIOS_SSH_PROFILE.default_port
            else:
                profile, resolved_port = resolve_execution_profile(
                    self.netbox, target, base_profile,
                )
            if not profile.supports_collector(collector_id):
                raise UnsupportedPlatformError()
            telnet_services = (
                self.netbox.get_device_services(
                    target.id, profile.telnet_fallback_service_name,
                )
                if not fortios and profile.telnet_fallback_service_name else []
            )
            telnet_fallback_port = (
                resolve_service_port(
                    telnet_services, profile.telnet_fallback_default_port,
                ) if telnet_services else None
            )
            stage = "openbao"
            credentials = self.openbao.get_device_credentials(
                target.vendor,
                target.credential_profile,
                authentication=profile.authentication,
                purpose="prophylaxis",
            )
            stage = "collector"
            raw = (backend or self.backend).execute(
                host=target.host,
                port=resolved_port,
                profile=profile,
                collector_id=collector_id,
                check_id=(
                    CheckId.FULL_COLLECTION
                    if mode == CheckId.FULL_COLLECTION.value
                    else CheckId.DEVICE_FACTS
                ),
                credentials=credentials,
                telnet_fallback_port=telnet_fallback_port,
                device_model=target.model,
                raw_mode=mode,
                **({("nxos_log_range" if nxos else "f5_log_range"): window["range"]}
                   if window and window.get("range") else {}),
                collection_profile=collection_profile,
            )
            if raw.status != "ok" or not isinstance(raw.data, dict):
                raise ProphylaxisExecutionError()
            raw_commands = raw.data.get("commands")
            if not isinstance(raw_commands, list):
                raise ProphylaxisExecutionError()

            discovered_interfaces: list[str] = []
            interface_discovery_status = "not_requested"
            if fortios and mode == CheckId.FULL_COLLECTION.value:
                raw_interfaces = raw.data.get("discovered_physical_interfaces")
                raw_discovery_status = raw.data.get("interface_discovery_status")
                if (
                    not isinstance(raw_interfaces, list)
                    or len(raw_interfaces) > FORTIOS_MAX_DISCOVERED_INTERFACES
                    or any(
                        not isinstance(interface, str)
                        or FORTIOS_INTERFACE_NAME.fullmatch(interface) is None
                        for interface in raw_interfaces
                    )
                    or raw_discovery_status
                    not in {"success", "empty", "failed", "limited"}
                ):
                    raise ProphylaxisExecutionError()
                discovered_interfaces = list(dict.fromkeys(raw_interfaces))
                interface_discovery_status = raw_discovery_status

            command_results = []
            secret_values = tuple(
                credentials[key] for key in ("password", "username")
                if isinstance(credentials, dict) and isinstance(credentials.get(key), str)
            ) if f5 else ()
            if nxos and isinstance(credentials, dict):
                secret_values = tuple(
                    credentials[k] for k in ("username", "password", "enable_password")
                    if isinstance(credentials.get(k), str) and credentials[k]
                )
            candidates_by_command = {
                (candidate.get("command"), candidate.get("shell")): candidate
                for candidate in raw_commands
                if isinstance(candidate, dict)
                and isinstance(candidate.get("command"), str)
                and (
                    not fortios
                    or is_allowed_fortios_result_command(candidate.get("command"))
                )
            }
            for index, command in enumerate(commands):
                spec = command_specs[index]
                shell = spec.get("shell") if isinstance(spec, dict) else None
                candidate = candidates_by_command.get((command, shell), {})
                if not candidate:
                    candidate = candidates_by_command.get((command, None), {})
                if not candidate:
                    candidate = {
                        "command": command,
                        "started_at": utc_now().isoformat(),
                        "finished_at": utc_now().isoformat(),
                        "message": "not_executed" if f5 or nxos else "collector did not return a command result",
                        "failed": True,
                    }
                if nxos and nxos_specs[index].category == "logs" and window.get("error"):
                    candidate = {"command": command, "failed": True, "message": window["error"]}
                if f5:
                    if window and window.get("error") and command.startswith("show sys log "):
                        candidate = {"command": command, "failed": True, "message": window["error"]}
                    elif isinstance(candidate.get("stdout"), str):
                        candidate = {**candidate, "stdout": f5_tmsh.sanitize(candidate["stdout"], secret_values)}
                # Long NX-OS reports share the 10 MiB ceiling used for large CLI artifacts.
                limit = self.raw_command_max_bytes
                if nxos and nxos_specs[index].id in NXOS_BASE.paged_commands:
                    limit = NXOS_LONG_OUTPUT_BYTES
                classified = classify_command_record(
                    candidate,
                    max_output_bytes=limit,
                    platform=target.platform,
                    nxos_base=nxos, secrets=secret_values,
                )
                if nxos:
                    spec = nxos_specs[index]
                    parsed = classified.model_copy(update={
                        "command_id": spec.id, "category": spec.category, "parser_engine": "none",
                    })
                elif f5:
                    parsed = classified
                elif checkpoint:
                    parsed = parse_checkpoint_command_output(
                        classified, profile=collection_profile or "", shell=shell or "gaia_clish",
                    )
                else:
                    parsed = parse_command_output(classified, platform=target.platform)
                command_results.append(parsed)
            if fortios:
                base_commands = set(commands)
                for candidate in raw_commands:
                    if not isinstance(candidate, dict):
                        continue
                    command = candidate.get("command")
                    if (
                        command in base_commands
                        or not is_allowed_fortios_result_command(command)
                    ):
                        continue
                    classified = classify_command_record(
                        candidate,
                        max_output_bytes=self.raw_command_max_bytes,
                        platform=target.platform,
                    )
                    command_results.append(parse_command_output(
                        classified, platform=target.platform,
                    ))
            elif target.platform in {"cisco-ios", "cisco-ios-xe"}:
                command_results = list(enrich_cisco_log_results(command_results))

            counts = {
                status: sum(result.status == status for result in command_results)
                for status in (
                    "success", "unsupported", "empty", "permission_denied",
                    "timeout", "error", "truncated",
                )
            }
            outputs = {
                result.command: result.model_dump(
                    mode="json", exclude_none=True,
                )
                for result in command_results
                if result.status in {"success", "truncated"}
            }
            ignored = [
                {
                    "command": result.command,
                    "status": result.status,
                    "reason_code": result.reason_code,
                    "duration_ms": result.duration_ms,
                    "started_at": result.started_at.isoformat(),
                    "finished_at": result.finished_at.isoformat(),
                }
                for result in command_results
                if result.status not in {"success", "truncated"}
            ]
            real_failures = counts["permission_denied"] + counts["timeout"] + counts["error"]
            successful = counts["success"] + counts["truncated"]
            if f5 or nxos:
                successful = counts["success"]
                real_failures = len(command_results) - successful
            finished_at = utc_now()
            report.update({
                "connection": {
                    "transport": raw.context.get("transport", profile.transport),
                    "port": raw.context.get("port", resolved_port),
                    "status": "connected",
                },
                "collection": {
                    "status": ("failed" if (f5 or nxos) and not successful else
                               "completed_with_errors" if real_failures else "completed"),
                    "total_commands": len(command_results),
                    "attempted": len(raw_commands) if f5 or nxos else len(command_results),
                    "successful": successful,
                    "unsupported": counts["unsupported"],
                    "empty": counts["empty"],
                    "permission_denied": counts["permission_denied"],
                    "timeout": counts["timeout"],
                    "error": counts["error"],
                    "truncated": counts["truncated"],
                },
                "outputs": outputs,
                "ignored_commands": ignored,
                "discovered_physical_interfaces": discovered_interfaces,
                "interface_discovery_status": interface_discovery_status,
                "finished_at": finished_at.isoformat(),
            })
            support = {}
            if successful and platform in CISCO_LIFECYCLE_PLATFORMS and self.cisco_support is not None:
                try:
                    support = self._raw_cisco_support(report, device)
                except Exception:
                    # Optional enrichment must not discard a completed CLI collection.
                    logger.warning("cisco_report_enrichment_failed", extra={"device_id": device_id})
                    support = {"status": "Unavailable · cisco_report_enrichment_failed"}
                report["cisco_support"] = support
            self._append_raw_device_report(report)
            if (f5 or nxos) and not successful:
                return (self._check_error(
                    device_id, name, management_ip, platform, mode, "failed", "all_commands_failed",
                ),)
            started = self._active_run_started_at or started_at
            artifact = site_artifact_name(
                identity["tenant"]["slug"], identity["site"]["slug"], started,
            )
            outcome = EvaluationOutcome.WARNING if real_failures else EvaluationOutcome.PASS
            vendor = "F5" if f5 else "FortiOS" if fortios else "Check Point" if checkpoint else "Cisco"
            summary = f"{vendor} raw collection completed"
            log_counts = [item.severity_counts for item in command_results if item.severity_counts]
            log_metrics = {
                f"syslog_{label}": sum(entry[key] for entry in log_counts)
                for key, label in (("0", "emergency"), ("1", "alert"), ("2", "critical"),
                                   ("3", "error"), ("4", "warning"), ("unclassified", "unclassified"))
            } if log_counts else {}
            values = DiagnosticValues(
                outcome=outcome,
                reason_code=("command_errors_present" if real_failures else None),
                context={f"cisco_{key}": value for key, value in support.items()},
                summary=summary + (" with command-level errors" if real_failures else ""),
                metrics={
                    "mode": mode,
                    "connection_status": "connected",
                    "total_commands": len(command_results),
                    "successful": successful,
                    "unsupported": counts["unsupported"],
                    "failed": real_failures,
                    "report_artifact": artifact,
                    "discovered_interfaces": len(discovered_interfaces),
                    **log_metrics,
                },
            )
            result = ProphylaxisCheckResult(
                check=mode,
                device_id=device_id,
                device_name=name,
                management_ip=management_ip,
                platform=platform,
                status="success",
                collection_status=CollectionStatus.COLLECTED,
                evaluation=outcome,
                values=values,
            )
            additional_results: list[ProphylaxisCheckResult] = []
            if self.inventory_reconciliation_enabled and successful:
                try:
                    additional_results.extend(self._reconcile_inventory(
                        device_id, name, management_ip, platform, raw_identity(report), source=device,
                    ))
                except Exception:
                    additional_results.extend(self._inventory_errors(
                        device_id, name, management_ip, platform, "failed", "inventory_reconciliation_failed",
                    ))
            self._afi_sample(device_id, platform, project_raw, report, device, additional_results)
            if fortios and mode == "identity":
                try:
                    status_record = candidates_by_command.get(
                        "get system status", {}
                    )
                    performance_record = candidates_by_command.get(
                        "get system performance status", {}
                    )
                    identity_raw = RawCollectorResult(
                        collector=CollectorId.DEVICE_FACTS,
                        platform=target.platform,
                        status="ok",
                        data={
                            "source_transport": "ssh",
                            "show_system_status": status_record.get("stdout"),
                            "show_performance_status": performance_record.get(
                                "stdout"
                            ),
                        },
                        context={
                            "transport": "ssh",
                            "port": resolved_port,
                            "vdom": "root",
                        },
                    )
                    for check in (
                        CheckId.DEVICE_FACTS,
                        CheckId.OS_VERSION,
                        CheckId.UPTIME,
                    ):
                        normalized = DEVICE_FACTS_COLLECTOR.normalize(
                            check, identity_raw,
                        )
                        additional_results.append(self._success_result(
                            device_id,
                            name,
                            management_ip,
                            platform,
                            check,
                            normalized,
                        ))
                except Exception as exc:
                    normalized_status, normalized_code = self._classify_exception(
                        exc
                    )
                    additional_results.extend(
                        self._check_error(
                            device_id,
                            name,
                            management_ip,
                            platform,
                            check.value,
                            normalized_status,
                            normalized_code,
                        )
                        for check in (
                            CheckId.DEVICE_FACTS,
                            CheckId.OS_VERSION,
                            CheckId.UPTIME,
                        )
                    )
            return (result, *additional_results)
        except Exception as exc:
            finished_at = utc_now()
            candidate_code = getattr(exc, "code", None)
            reason_code = (
                candidate_code
                if isinstance(candidate_code, str)
                and re.fullmatch(r"[a-z0-9_]{1,100}", candidate_code)
                else "raw_collection_failed"
            )
            if nxos and reason_code == "connection_failed":
                reason_code = f"nxos_{stage}_connection_failed"
            report["connection"]["reason_code"] = reason_code
            report["collection"]["reason_code"] = reason_code
            report["finished_at"] = finished_at.isoformat()
            self._append_raw_device_report(report)
            return (
                self._check_error(
                    device_id, name, management_ip, platform, mode,
                    "failed", reason_code,
                ),
            )

    def _prepare_oxidized_backup_state(self, devices: list[dict]) -> None:
        self._oxidized_nodes = {}
        self._oxidized_error = None
        backup_requested = any(
            CheckId.CONFIGURATION_BACKUP in self._selected_checks(device)[0]
            for device in devices
        )
        if not backup_requested:
            return
        if self.oxidized is None:
            self._oxidized_error = "oxidized_not_configured"
            return
        try:
            nodes = self.oxidized.get_nodes()
        except DependencyError:
            self._oxidized_error = "oxidized_unavailable"
            return
        grouped: dict[str, list[dict]] = {}
        for node in nodes:
            name = node.get("name")
            if isinstance(name, str) and name.strip():
                grouped.setdefault(name.strip(), []).append(node)
        self._oxidized_nodes = {
            name: tuple(entries) for name, entries in grouped.items()
        }

    @staticmethod
    def _oxidized_timestamp(value: object) -> datetime | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            try:
                return datetime.fromtimestamp(float(value), tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                return None
        if not isinstance(value, str) or not value.strip():
            return None
        normalized = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            return None
        return (
            parsed.astimezone(timezone.utc)
            if parsed.tzinfo
            else parsed.replace(tzinfo=timezone.utc)
        )

    def _configuration_backup_values(self, device_name: str) -> DiagnosticValues:
        if self._oxidized_error is not None:
            return DiagnosticValues(
                outcome=EvaluationOutcome.UNKNOWN,
                reason_code=self._oxidized_error,
                summary="Oxidized backup state is unavailable",
            )
        nodes = self._oxidized_nodes.get(device_name, ())
        if not nodes:
            return DiagnosticValues(
                outcome=EvaluationOutcome.WARNING,
                reason_code="oxidized_node_or_backup_missing",
                summary="No completed Oxidized backup was found for the device",
                metrics={"manual_backup_required": True},
            )
        if len(nodes) != 1:
            return DiagnosticValues(
                outcome=EvaluationOutcome.UNKNOWN,
                reason_code="oxidized_node_ambiguous",
                summary="Multiple Oxidized nodes have the same device name",
                metrics={"matching_nodes": len(nodes)},
            )
        node = nodes[0]
        last = node.get("last")
        if not isinstance(last, dict):
            return DiagnosticValues(
                outcome=EvaluationOutcome.WARNING,
                reason_code="oxidized_backup_never_completed",
                summary="Oxidized has no completed backup result for the device",
                metrics={"manual_backup_required": True},
            )
        status = last.get("status")
        status_text = status.strip().lower() if isinstance(status, str) else ""
        completed_at = self._oxidized_timestamp(last.get("end"))
        metrics: dict[str, str | int | float | bool | None] = {
            "oxidized_status": status_text or None,
            "last_completed_at": (
                completed_at.isoformat() if completed_at is not None else None
            ),
        }
        if completed_at is not None:
            metrics["age_hours"] = round(
                (datetime.now(timezone.utc) - completed_at).total_seconds() / 3600,
                2,
            )
        if status_text == "success":
            metrics["manual_backup_required"] = False
            return DiagnosticValues(
                outcome=EvaluationOutcome.PASS,
                summary="The most recent Oxidized backup completed successfully",
                metrics=metrics,
            )
        metrics["manual_backup_required"] = True
        return DiagnosticValues(
            outcome=EvaluationOutcome.FAIL,
            reason_code="oxidized_backup_failed",
            summary="The most recent Oxidized backup did not complete successfully",
            metrics=metrics,
        )

    def _collect_guarded(
        self,
        device: dict,
        *,
        backend=None,
    ) -> tuple[ProphylaxisCheckResult, ...]:
        with self._slots:
            try:
                return self._collect(device, backend=backend)
            except Exception as exc:
                device_id, name, management_ip, platform = self._identity(device)
                known, unknown = self._selected_checks(device)
                checks = tuple(check.value for check in known) + unknown
                candidate_code = getattr(exc, "code", None)
                reason_code = (
                    candidate_code
                    if isinstance(candidate_code, str)
                    and re.fullmatch(r"[a-z0-9_]{1,100}", candidate_code)
                    else "unexpected_execution_error"
                )
                logger.warning(
                    "prophylaxis_device_failed",
                    extra={
                        "event": "prophylaxis_device_failed",
                        "device": name,
                        "platform": platform,
                        "operation": OPERATION,
                        "reason_code": reason_code,
                        "exception_type": type(exc).__name__,
                    },
                )
                return tuple(
                    self._check_error(
                        device_id,
                        name,
                        management_ip,
                        platform,
                        check,
                        "failed",
                        reason_code,
                        log_event=False,
                    )
                    for check in checks
                )

    @staticmethod
    def _identity(device: dict) -> tuple[int | None, str, str | None, str | None]:
        device_id = device.get("id")
        if isinstance(device_id, bool) or not isinstance(device_id, int):
            device_id = None
        name = device.get("name")
        if not isinstance(name, str) or not name.strip():
            name = str(device_id or "unknown")
        primary = device.get("primary_ip4") or device.get("primary_ip6") or {}
        address = primary.get("address") if isinstance(primary, dict) else None
        management_ip = (
            address.split("/", 1)[0] if isinstance(address, str) else None
        )
        platform_data = device.get("platform")
        platform = (
            platform_data.get("slug")
            if isinstance(platform_data, dict)
            else None
        )
        return device_id, name.strip(), management_ip, platform

    def _collect(
        self, device: dict, *, backend=None,
    ) -> tuple[ProphylaxisCheckResult, ...]:
        raw_mode = self._selected_raw_mode(device)
        if raw_mode is not None:
            return self._collect_raw(device, raw_mode, backend=backend)
        device_id, name, management_ip, platform = self._identity(device)
        selected_checks, unknown_checks = self._selected_checks(device)
        backup_selected = CheckId.CONFIGURATION_BACKUP in selected_checks
        lifecycle_checks = tuple(
            check
            for check in selected_checks
            if check in EXTERNAL_LIFECYCLE_CHECKS
            and platform in CISCO_LIFECYCLE_PLATFORMS
        )
        known_checks = tuple(
            check
            for check in selected_checks
            if check != CheckId.CONFIGURATION_BACKUP
            and check not in lifecycle_checks
        )
        results = [
            self._check_error(
                device_id, name, management_ip, platform, check,
                "skipped", "unsupported_check",
            )
            for check in unknown_checks
        ]
        if backup_selected:
            backup_values = self._configuration_backup_values(name)
            results.append(
                self._success_result(
                    device_id,
                    name,
                    management_ip,
                    platform,
                    CheckId.CONFIGURATION_BACKUP,
                    backup_values,
                )
            )
        try:
            target = device_target(device)
            device_id, name, management_ip, platform = (
                target.id, target.name, target.host, target.platform,
            )
            base_profile = self.registry.resolve(target.platform)
            profile, resolved_port = resolve_execution_profile(
                self.netbox,
                target,
                base_profile,
            )
            plan = self.collector_registry.plan(known_checks, profile)
        except Exception as exc:
            status, code = self._classify_exception(exc)
            results.extend(
                self._check_error(
                    device_id, name, management_ip, platform, check.value,
                    status, code,
                )
                for check in known_checks + lifecycle_checks
            )
            if self.inventory_reconciliation_enabled:
                results.extend(
                    self._inventory_errors(
                        device_id, name, management_ip, platform, status, code,
                    )
                )
            return tuple(results)

        lifecycle_supported = (
            bool(lifecycle_checks)
            and target.platform in CISCO_LIFECYCLE_PLATFORMS
            and self.cisco_support is not None
        )
        if lifecycle_checks and not lifecycle_supported:
            results.extend(
                self._check_error(
                    device_id,
                    name,
                    management_ip,
                    platform,
                    check.value,
                    "skipped",
                    "unsupported_check",
                )
                for check in lifecycle_checks
            )

        identity_required = (
            self.inventory_reconciliation_enabled or lifecycle_supported
        )
        if (
            identity_required
            and any(
                profile.supports_collector(collector_id)
                for collector_id in IDENTITY_COLLECTORS
            )
        ):
            if not any(
                task.collector.id in IDENTITY_COLLECTORS
                for task in plan.tasks
            ):
                try:
                    facts_collector = self.collector_registry.resolve_check(
                        CheckId.DEVICE_FACTS,
                        profile,
                    )
                except ValueError:
                    results.extend(
                        self._inventory_errors(
                            device_id,
                            name,
                            management_ip,
                            platform,
                            "skipped",
                            "unsupported_check",
                        )
                    )
                else:
                    plan = CollectionPlan(
                        tasks=plan.tasks
                        + (CollectorTask(collector=facts_collector, checks=()),),
                        unsupported_checks=plan.unsupported_checks,
                    )
        elif identity_required:
            results.extend(
                self._inventory_errors(
                    device_id,
                    name,
                    management_ip,
                    platform,
                    "skipped",
                    "unsupported_check",
                )
            )

        results.extend(
            self._check_error(
                device_id, name, management_ip, platform, check.value,
                "skipped", "unsupported_check",
            )
            for check in plan.unsupported_checks
        )
        if not plan.tasks:
            return tuple(results)

        prophylaxis_connection = None
        snmp_credentials = None
        identity_facts: DeviceFactsValues | None = None
        inventory_results: dict[str, ProphylaxisCheckResult] = {}
        for task in plan.tasks:
            try:
                if task.collector.id == CollectorId.SNMP_SYSTEM:
                    execution_profile = profile
                    port = 161
                    telnet_fallback_port = None
                    if snmp_credentials is None:
                        try:
                            snmp_credentials = self.openbao.get_snmp_credentials(
                                target.vendor,
                                target.name,
                            )[0]
                        except DeviceValidationError as exc:
                            if (
                                exc.code != "snmp_credential_not_found"
                                or target.credential_profile == target.name
                            ):
                                raise
                            snmp_credentials = self.openbao.get_snmp_credentials(
                                target.vendor,
                                target.credential_profile,
                            )[0]
                        if snmp_credentials.get("version") != "2c":
                            raise DeviceValidationError(
                                "SNMP version is not supported by this collector",
                                code="unsupported_snmp_version",
                                category="skipped",
                            )
                    credentials = snmp_credentials
                else:
                    if prophylaxis_connection is None:
                        execution_profile, port = profile, resolved_port
                        telnet_services = (
                            self.netbox.get_device_services(
                                target.id,
                                execution_profile.telnet_fallback_service_name,
                            )
                            if execution_profile.telnet_fallback_service_name
                            else []
                        )
                        telnet_fallback_port = (
                            resolve_service_port(
                                telnet_services,
                                execution_profile.telnet_fallback_default_port,
                            )
                            if telnet_services
                            else None
                        )
                        credentials = self.openbao.get_device_credentials(
                            target.vendor,
                            target.credential_profile,
                            authentication=execution_profile.authentication,
                            purpose="prophylaxis",
                        )
                        prophylaxis_connection = (
                            execution_profile,
                            port,
                            telnet_fallback_port,
                            credentials,
                        )
                    (
                        execution_profile,
                        port,
                        telnet_fallback_port,
                        credentials,
                    ) = prophylaxis_connection
                raw = (backend or self.backend).execute(
                    host=target.host,
                    port=port,
                    profile=execution_profile,
                    collector_id=task.collector.id,
                    check_id=(
                        task.checks[0]
                        if task.checks
                        else CheckId.DEVICE_FACTS
                    ),
                    credentials=credentials,
                    telnet_fallback_port=telnet_fallback_port,
                    device_model=target.model,
                )
                if raw.status == "ok":
                    raw = raw.model_copy(update={
                        "context": {
                            "transport": execution_profile.transport,
                            "port": port,
                            "vdom": "root",
                        }
                    })
            except Exception as exc:
                status, code = self._classify_exception(exc)
                results.extend(
                    self._check_error(
                        device_id, name, management_ip, platform, check.value,
                        status, code,
                    )
                    for check in task.checks
                )
                if (
                    identity_required
                    and task.collector.id in IDENTITY_COLLECTORS
                ):
                    results.extend(
                        self._inventory_errors(
                            device_id,
                            name,
                            management_ip,
                            platform,
                            status,
                            code,
                        )
                    )
                continue

            if raw.status != "ok":
                status = "skipped" if raw.status == "unsupported" else "failed"
                results.extend(
                    self._check_error(
                        device_id, name, management_ip, platform, check.value,
                        status, raw.error_code or "execution_failed",
                    )
                    for check in task.checks
                )
                if (
                    identity_required
                    and task.collector.id in IDENTITY_COLLECTORS
                ):
                    results.extend(
                        self._inventory_errors(
                            device_id,
                            name,
                            management_ip,
                            platform,
                            status,
                            raw.error_code or "execution_failed",
                        )
                    )
                continue

            if (
                identity_required
                and task.collector.id in IDENTITY_COLLECTORS
            ):
                try:
                    facts = task.collector.normalize(CheckId.DEVICE_FACTS, raw)
                    if not isinstance(facts, DeviceFactsValues):
                        raise ValueError("collector returned invalid device facts")
                    identity_facts = facts
                    reconciled = self._reconcile_inventory(
                        device_id,
                        name,
                        management_ip,
                        platform,
                        facts, source=device,
                    )
                    results.extend(reconciled)
                    self._afi_sample(device_id, platform, project_standard, platform, facts, raw, reconciled)
                    inventory_results.update({
                        result.check: result for result in reconciled
                    })
                except Exception as exc:
                    status, code = self._classify_exception(exc)
                    results.extend(
                        self._inventory_errors(
                            device_id,
                            name,
                            management_ip,
                            platform,
                            status,
                            code,
                        )
                    )

            for check in task.checks:
                try:
                    values = task.collector.normalize(check, raw)
                    values = self._annotate_fortios_result(
                        target.platform,
                        check,
                        values,
                        raw,
                    )
                    result = self._success_result(
                        device_id, name, management_ip, platform, check, values,
                    )
                except Exception as exc:
                    status, code = self._classify_exception(exc)
                    result = self._check_error(
                        device_id, name, management_ip, platform, check.value,
                        status, code,
                    )
                results.append(result)
        if lifecycle_supported:
            results.extend(self._cisco_lifecycle_results(
                device_id=device_id,
                name=name,
                management_ip=management_ip,
                platform=target.platform,
                checks=lifecycle_checks,
                facts=identity_facts,
                inventory_results=inventory_results,
            ))
        return tuple(results)

    @staticmethod
    def _annotate_fortios_result(
        platform: str,
        check: CheckId,
        values,
        raw,
    ):
        if platform != "fortios":
            return values
        if check in {
            CheckId.ROUTING_PROTOCOL_NEIGHBORS,
        } and isinstance(values, DiagnosticValues):
            summaries = {
                CheckId.ROUTING_PROTOCOL_NEIGHBORS: (
                    "Routing-neighbor inventory collected; expected adjacencies "
                    "are not configured"
                ),
            }
            values = values.model_copy(update={
                "outcome": EvaluationOutcome.UNKNOWN,
                "reason_code": "automatic_evaluation_not_configured",
                "summary": summaries[check],
            })
        if check == CheckId.CPU_UTILIZATION and isinstance(
            values, CPUUtilizationValues
        ):
            values = DiagnosticValues(
                outcome=EvaluationOutcome.UNKNOWN,
                reason_code="automatic_evaluation_not_configured",
                summary="CPU utilization collected for inventory and reporting",
                metrics={
                    "current_percent": values.current_percent,
                    "one_minute_percent": values.one_minute_percent,
                    "five_minute_percent": values.five_minute_percent,
                },
            )
        if isinstance(values, DiagnosticValues):
            context = {
                "transport": raw.context.get("transport"),
                "port": raw.context.get("port"),
                "vdom": raw.context.get("vdom"),
            }
            evidence = tuple(values.affected_items[:10])
            action = {
                EvaluationOutcome.FAIL: "Investigate the reported evidence before remediation.",
                EvaluationOutcome.WARNING: "Plan a review of the reported evidence.",
                EvaluationOutcome.UNKNOWN: "Review the collected values; automatic policy evaluation is not configured.",
                EvaluationOutcome.UNSUPPORTED: "Confirm model and FortiOS command or API support.",
                EvaluationOutcome.NOT_APPLICABLE: "No action unless the declared design differs.",
            }.get(values.outcome)
            values = values.model_copy(update={
                "collected_at": utc_now(),
                "context": context,
                "evidence": evidence,
                "evaluation_rule": values.reason_code or "explicit healthy state",
                "recommended_action": action,
            })
        return values

    @staticmethod
    def _cisco_error_code(exc: Exception) -> str:
        reason = getattr(exc, "reason", "unavailable")
        return {
            "secret_not_found": "cisco_secret_not_found",
            "invalid_credential_schema": "cisco_secret_invalid",
            "authentication_failed": "cisco_authentication_failed",
            "not_authorized": "cisco_api_not_authorized",
            "connection_failed": "cisco_connection_failed",
            "tls_validation_failed": "cisco_tls_validation_failed",
            "invalid_response": "cisco_invalid_response",
            "invalid_request": "cisco_identifier_invalid",
            "request_failed": "cisco_request_rejected",
        }.get(reason, "cisco_api_unavailable")

    @staticmethod
    def _external_unknown(
        reason_code: str,
        summary: str,
        **metrics,
    ) -> DiagnosticValues:
        return DiagnosticValues(
            outcome=EvaluationOutcome.UNKNOWN,
            reason_code=reason_code,
            summary=summary,
            metrics=metrics,
        )

    @staticmethod
    def _verified_inventory_value(
        result: ProphylaxisCheckResult | None,
        expected_type,
        field: str,
    ) -> str | None:
        if (
            result is None
            or not isinstance(result.values, expected_type)
            or result.values.state not in {"matched", "populated"}
        ):
            return None
        return getattr(result.values, field)

    def _raw_cisco_support(self, report, device):
        pid = verified_pid(report, device)
        if not pid:
            return {"status": "Skipped · chassis identity not verified"}
        platform = report["device"]["platform"]
        release = installed_release(report)
        result = {"pid": pid, "installed": release or "Not collected"}

        def software_eox():
            response = self.cisco_support.software_eox(release, CISCO_LIFECYCLE_OS_TYPES[platform])
            if response.guide_url:
                result["guide"] = response.guide_url
            return eox_summary(response)

        lookups = {
            "hardware_eox": lambda: eox_summary(self.cisco_support.hardware_eox_by_pid(pid)),
            "software_eox": software_eox,
            "software_suggestion": lambda: suggestion_summary(
                self._firmware_recommendation_values(pid, release)
            ),
        }
        for key, lookup in lookups.items():
            if not release and key != "hardware_eox":
                result[key] = "Skipped · missing release"
                continue
            try:
                result[key] = lookup()
            except (DependencyError, CiscoSupportAPIError) as exc:
                result[key] = "Unavailable · " + self._cisco_error_code(exc)
                if isinstance(exc, DependencyError):
                    result["status"] = result[key]
                    break
            except (TypeError, ValueError, AttributeError):
                result[key] = "Unavailable · cisco_invalid_response"
        return result

    def _cisco_lifecycle_results(
        self,
        *,
        device_id: int,
        name: str,
        management_ip: str,
        platform: str,
        checks: tuple[CheckId, ...],
        facts: DeviceFactsValues | None,
        inventory_results: dict[str, ProphylaxisCheckResult],
    ) -> tuple[ProphylaxisCheckResult, ...]:
        serial_number = self._verified_inventory_value(
            inventory_results.get(SERIAL_INVENTORY_CHECK),
            SerialInventoryValues,
            "netbox_serial",
        )
        product_id = self._verified_inventory_value(
            inventory_results.get(MODEL_INVENTORY_CHECK),
            ModelInventoryValues,
            "netbox_model",
        )
        installed_release = facts.os_version if facts is not None else None
        missing = tuple(
            name
            for name, value in (
                ("serial", serial_number),
                ("product_id", product_id),
                ("installed_release", installed_release),
            )
            if value is None
        )
        if missing:
            values = self._external_unknown(
                "cisco_identity_not_verified",
                "Cisco lifecycle lookup requires matching NetBox and device identity",
                missing_identity=",".join(missing),
            )
            return tuple(
                self._success_result(
                    device_id,
                    name,
                    management_ip,
                    platform,
                    check,
                    values,
                )
                for check in checks
            )

        results: list[ProphylaxisCheckResult] = []
        if CheckId.FIRMWARE_RECOMMENDATION in checks:
            try:
                values = self._firmware_recommendation_values(
                    product_id,
                    installed_release,
                )
            except (CiscoSupportAPIError, DependencyError) as exc:
                values = self._external_unknown(
                    self._cisco_error_code(exc),
                    "Cisco Software Suggestion could not be evaluated",
                    product_id=product_id,
                    installed_release=installed_release,
                )
            results.append(self._success_result(
                device_id,
                name,
                management_ip,
                platform,
                CheckId.FIRMWARE_RECOMMENDATION,
                values,
            ))

        if CheckId.EOL_STATUS in checks:
            try:
                values = self._eol_status_values(
                    serial_number=serial_number,
                    product_id=product_id,
                    installed_release=installed_release,
                    platform=platform,
                )
            except (CiscoSupportAPIError, DependencyError) as exc:
                values = self._external_unknown(
                    self._cisco_error_code(exc),
                    "Cisco EoX could not be evaluated",
                    serial_number=serial_number,
                    product_id=product_id,
                    installed_release=installed_release,
                )
            results.append(self._success_result(
                device_id,
                name,
                management_ip,
                platform,
                CheckId.EOL_STATUS,
                values,
            ))
        return tuple(results)

    def _firmware_recommendation_values(
        self,
        product_id: str,
        installed_release: str,
    ) -> FirmwareRecommendationValues:
        suggestions = self.cisco_support.software_suggestions(
            product_id,
            installed_release,
        )
        if any(
            item.product_id.casefold() != product_id.casefold()
            for item in suggestions
        ):
            raise CiscoSupportAPIError("invalid_response")
        suggested = tuple(item for item in suggestions if item.suggested)
        releases = tuple(dict.fromkeys(
            value
            for item in suggested
            for value in (item.alternate_release, item.release)
            if value
        ))
        comparable = {value.casefold() for value in releases}
        software_type = next(
            (item.software_type for item in suggestions if item.software_type),
            None,
        )
        if installed_release.casefold() in comparable:
            outcome = EvaluationOutcome.PASS
            reason_code = "installed_release_suggested"
        elif releases:
            outcome = EvaluationOutcome.WARNING
            reason_code = "software_update_available"
        elif suggestions:
            outcome = EvaluationOutcome.UNKNOWN
            reason_code = "cisco_no_suggested_release"
        else:
            outcome = EvaluationOutcome.UNKNOWN
            reason_code = "cisco_pid_not_covered"
        try:
            return FirmwareRecommendationValues(
                outcome=outcome,
                reason_code=reason_code,
                product_id=product_id,
                installed_release=installed_release,
                suggested_releases=releases,
                software_type=software_type,
            )
        except ValueError:
            raise CiscoSupportAPIError("invalid_response") from None

    @staticmethod
    def _iso_date(value: str | None) -> date | None:
        if value is None:
            return None
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise CiscoSupportAPIError("invalid_response") from None

    @classmethod
    def _lifecycle_record(
        cls,
        scope: str,
        record: CiscoEoxRecord,
    ) -> EoxLifecycleRecord:
        try:
            return EoxLifecycleRecord(
                scope=scope,
                product_id=record.product_id,
                description=record.description,
                bulletin_number=record.bulletin_number,
                bulletin_url=record.bulletin_url,
                announcement_date=cls._iso_date(record.announcement_date),
                end_of_sale_date=cls._iso_date(record.end_of_sale_date),
                end_of_software_maintenance_date=cls._iso_date(
                    record.end_of_software_maintenance_date
                ),
                end_of_security_support_date=cls._iso_date(
                    record.end_of_security_support_date
                ),
                last_date_of_support=cls._iso_date(
                    record.last_date_of_support
                ),
                updated_date=cls._iso_date(record.updated_date),
            )
        except ValueError:
            raise CiscoSupportAPIError("invalid_response") from None

    def _eol_status_values(
        self,
        *,
        serial_number: str,
        product_id: str,
        installed_release: str,
        platform: str,
    ) -> EolStatusValues | DiagnosticValues:
        try:
            os_type = CISCO_LIFECYCLE_OS_TYPES[platform]
        except KeyError:
            raise CiscoSupportAPIError("invalid_request") from None
        records: list[EoxLifecycleRecord] = []
        record_counts = {"hardware": 0, "software": 0}
        states = {"hardware": "unavailable", "software": "unavailable"}
        errors: list[str] = []
        for scope, lookup in (
            ("hardware", lambda: self.cisco_support.hardware_eox(serial_number)),
            (
                "software",
                lambda: self.cisco_support.software_eox(
                    installed_release,
                    os_type,
                ),
            ),
        ):
            try:
                response = lookup()
                normalized = tuple(
                    self._lifecycle_record(scope, record)
                    for record in response.records
                )
            except (CiscoSupportAPIError, DependencyError) as exc:
                errors.append(self._cisco_error_code(exc))
                continue
            states[scope] = "record_found" if normalized else "no_record"
            record_counts[scope] = len(normalized)
            records.extend(normalized)

        if states["hardware"] == states["software"] == "unavailable":
            return self._external_unknown(
                errors[0] if errors else "cisco_api_unavailable",
                "Cisco EoX could not be evaluated",
                serial_number=serial_number,
                product_id=product_id,
                installed_release=installed_release,
            )

        today = date.today()
        support_ended = any(
            record.last_date_of_support is not None
            and record.last_date_of_support <= today
            for record in records
        )
        if support_ended:
            outcome = EvaluationOutcome.FAIL
            reason_code = "last_date_of_support_passed"
        elif records:
            outcome = EvaluationOutcome.WARNING
            reason_code = "eox_record_published"
        else:
            outcome = EvaluationOutcome.UNKNOWN
            reason_code = (
                "cisco_eox_partial_data"
                if "unavailable" in states.values()
                else "cisco_eox_record_not_found"
            )
        try:
            return EolStatusValues(
                outcome=outcome,
                reason_code=reason_code,
                serial_number=serial_number,
                product_id=product_id,
                installed_release=installed_release,
                os_type=os_type,
                hardware_state=states["hardware"],
                software_state=states["software"],
                hardware_record_count=record_counts["hardware"],
                software_record_count=record_counts["software"],
                records_truncated=len(records) > MAX_STORED_EOX_RECORDS,
                records=tuple(records[:MAX_STORED_EOX_RECORDS]),
            )
        except ValueError:
            raise CiscoSupportAPIError("invalid_response") from None

    @staticmethod
    def _normalized_inventory_value(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = " ".join(value.split())
        return normalized or None

    def _inventory_errors(
        self,
        device_id: int | None,
        name: str,
        management_ip: str | None,
        platform: str | None,
        status: str,
        code: str,
    ) -> tuple[ProphylaxisCheckResult, ...]:
        return tuple(
            self._check_error(
                device_id,
                name,
                management_ip,
                platform,
                check,
                status,
                code,
            )
            for check in INVENTORY_CHECKS
        )

    def _reconcile_inventory(
        self, device_id: int | None, name: str, management_ip: str | None,
        platform: str | None, facts: DeviceFactsValues | InventoryIdentity, *, source: dict,
    ) -> tuple[ProphylaxisCheckResult, ...]:
        identity = (device_id, name, management_ip, platform)
        if device_id is None:
            return self._inventory_errors(*identity, "failed", "device_not_found")
        try:
            current = self.netbox.get(f"/api/dcim/devices/{device_id}/")
        except DependencyError:
            return tuple(self._check_error(
                *identity, check, "failed", check.replace("_inventory", "_netbox_read_failed"),
            ) for check in INVENTORY_CHECKS)

        # Compare with the fresh record before deciding whether a write is safe.
        current_id, _, current_ip, current_platform = self._identity(current)
        if (current_id != device_id or current_platform != platform
                or current_ip != management_ip
                or (current.get("tenant") or {}).get("id") != (source.get("tenant") or {}).get("id")):
            return self._inventory_errors(*identity, "failed", "netbox_target_changed")
        if isinstance(facts, InventoryIdentity) and facts.conflicting_names:
            return self._inventory_errors(*identity, "failed", "conflicting_device_hostnames")
        comparisons = []
        expected = self._normalized_inventory_value(current.get("name"))
        if expected and facts.hostname:
            match = hostname_matches(facts.hostname, expected)
            outcome = EvaluationOutcome.PASS if match else EvaluationOutcome.WARNING
            comparisons.append(ProphylaxisCheckResult(
                device_id=device_id, device_name=name, management_ip=management_ip, platform=platform,
                check=HOSTNAME_INVENTORY_CHECK, status="success", evaluation=outcome,
                values=DiagnosticValues(
                    outcome=outcome, reason_code=None if match else "hostname_mismatch",
                    summary="Hostname matches NetBox" if match else "Hostname mismatch",
                    metrics={"state": "matched" if match else "mismatch",
                             "netbox_hostname": expected, "collected_hostname": facts.hostname},
                ),
            ))
        kind = current.get("device_type") or {}
        if facts.model and isinstance(kind, dict) and (kind.get("model") or kind.get("part_number")):
            comparisons.append(self._reconcile_model(*identity, facts, current))
        conflict = any(item.evaluation != EvaluationOutcome.PASS for item in comparisons)
        serial = self._reconcile_serial(*identity, facts, current, conflict=conflict)
        return (serial, *comparisons)

    def _reconcile_serial(
        self,
        device_id: int | None,
        name: str,
        management_ip: str | None,
        platform: str | None,
        facts: DeviceFactsValues | InventoryIdentity,
        current: dict,
        *, conflict: bool,
    ) -> ProphylaxisCheckResult:
        def unverified(reason, summary):
            return self._success_result(
                device_id, name, management_ip, platform, CheckId.SERIAL_INVENTORY,
                DiagnosticValues(outcome=EvaluationOutcome.UNKNOWN, reason_code=reason, summary=summary),
            )

        collected = valid_serial(facts.serial_number)
        if collected is None:
            return unverified("serial_not_collected", "No unambiguous chassis serial collected")

        stored = self._normalized_inventory_value(current.get("serial"))
        state = "matched"

        if stored is None:
            if conflict:
                return unverified("serial_identity_conflict", "Serial write blocked by identity mismatch")
            if current.get("serial") not in (None, "") or "serial" not in current:
                return unverified("serial_field_unavailable", "NetBox serial field unavailable")
            if not self.inventory_reconciliation_enabled:
                return unverified("serial_write_disabled", "Inventory updates disabled")
            try:
                updated = self.netbox.patch(
                    f"/api/dcim/devices/{device_id}/",
                    {"serial": collected},
                )
            except DependencyError:
                return self._check_error(
                    device_id,
                    name,
                    management_ip,
                    platform,
                    SERIAL_INVENTORY_CHECK,
                    "failed",
                    "serial_netbox_update_failed",
                )
            stored = self._normalized_inventory_value(updated.get("serial"))
            if stored is None:
                return self._check_error(
                    device_id,
                    name,
                    management_ip,
                    platform,
                    SERIAL_INVENTORY_CHECK,
                    "failed",
                    "serial_netbox_update_failed",
                )
            state = "populated"

        matches = stored.casefold() == collected.casefold()
        if not matches:
            state = "mismatch"

        outcome = (
            EvaluationOutcome.FAIL
            if state == "mismatch"
            else EvaluationOutcome.PASS
        )
        status = "failed" if state == "mismatch" else "success"
        log = logger.warning if state == "mismatch" else logger.info
        log(
            "prophylaxis_serial_reconciled",
            extra={
                "event": "prophylaxis_serial_reconciled",
                "device": name,
                "platform": platform,
                "operation": OPERATION,
                "check": SERIAL_INVENTORY_CHECK,
                "status": status,
                "state": state,
            },
        )
        return ProphylaxisCheckResult(
            check=SERIAL_INVENTORY_CHECK,
            device_id=device_id,
            device_name=name,
            management_ip=management_ip,
            platform=platform,
            status=status,
            evaluation=outcome,
            values=SerialInventoryValues(
                outcome=outcome,
                state=state,
                collected_serial=collected,
                netbox_serial=stored,
            ),
        )

    def _reconcile_model(
        self,
        device_id: int,
        name: str,
        management_ip: str | None,
        platform: str | None,
        facts: DeviceFactsValues | InventoryIdentity,
        current: dict,
    ) -> ProphylaxisCheckResult:
        collected = self._normalized_inventory_value(facts.model)
        if collected is None:
            return self._check_error(
                device_id,
                name,
                management_ip,
                platform,
                MODEL_INVENTORY_CHECK,
                "incomplete",
                "model_not_collected",
            )

        device_type = current.get("device_type")
        stored = self._normalized_inventory_value(
            (device_type.get("part_number") or device_type.get("model")) if isinstance(device_type, dict) else None
        )
        if stored is None:
            return self._check_error(
                device_id,
                name,
                management_ip,
                platform,
                MODEL_INVENTORY_CHECK,
                "incomplete",
                "model_not_available_in_netbox",
            )

        state = (
            "matched"
            if model_matches(platform, collected, stored)
            else "mismatch"
        )
        outcome = (
            EvaluationOutcome.PASS
            if state == "matched"
            else EvaluationOutcome.FAIL
        )
        status = "success" if state == "matched" else "failed"
        log = logger.info if state == "matched" else logger.warning
        log(
            "prophylaxis_model_reconciled",
            extra={
                "event": "prophylaxis_model_reconciled",
                "device": name,
                "platform": platform,
                "operation": OPERATION,
                "check": MODEL_INVENTORY_CHECK,
                "status": status,
                "state": state,
            },
        )
        return ProphylaxisCheckResult(
            check=MODEL_INVENTORY_CHECK,
            device_id=device_id,
            device_name=name,
            management_ip=management_ip,
            platform=platform,
            status=status,
            evaluation=outcome,
            values=ModelInventoryValues(
                outcome=outcome,
                state=state,
                collected_model=collected,
                netbox_model=stored,
            ),
        )

    @staticmethod
    def _success_result(
        device_id: int | None,
        name: str,
        management_ip: str | None,
        platform: str | None,
        check: CheckId,
        values: (
            CPUUtilizationValues
            | DeviceFactsValues
            | OSVersionValues
            | UptimeValues
            | SystemMetricValues
            | DiagnosticValues
            | FirmwareRecommendationValues
            | EolStatusValues
        ),
    ) -> ProphylaxisCheckResult:
        if check == CheckId.DEVICE_FACTS and isinstance(values, DeviceFactsValues):
            return ProphylaxisCheckResult(
                check=check.value,
                device_id=device_id,
                device_name=name,
                management_ip=management_ip,
                platform=platform,
                status="success",
                collection_status=CollectionStatus.COLLECTED,
                evaluation=EvaluationOutcome.PASS,
                facts=values,
            )
        if isinstance(values, (
            SystemMetricValues,
            DiagnosticValues,
            FirmwareRecommendationValues,
            EolStatusValues,
        )):
            status = {
                EvaluationOutcome.PASS: "success",
                EvaluationOutcome.WARNING: "success",
                EvaluationOutcome.FAIL: "failed",
                EvaluationOutcome.UNKNOWN: "incomplete",
                EvaluationOutcome.NOT_APPLICABLE: "skipped",
                EvaluationOutcome.UNSUPPORTED: "skipped",
            }[values.outcome]
            return ProphylaxisCheckResult(
                check=check.value,
                device_id=device_id,
                device_name=name,
                management_ip=management_ip,
                platform=platform,
                status=status,
                collection_status=CollectionStatus.COLLECTED,
                evaluation=values.outcome,
                values=values,
            )
        if check == CheckId.UPTIME and isinstance(values, UptimeValues):
            if platform == "fortios":
                return ProphylaxisCheckResult(
                    check=check.value,
                    device_id=device_id,
                    device_name=name,
                    management_ip=management_ip,
                    platform=platform,
                    status="incomplete",
                    collection_status=CollectionStatus.COLLECTED,
                    evaluation=EvaluationOutcome.UNKNOWN,
                    values=values.model_copy(update={
                        "reason_code": "automatic_evaluation_not_configured"
                    }),
                )
            outcome, reason_code = evaluate_uptime(values)
            return ProphylaxisCheckResult(
                check=check.value,
                device_id=device_id,
                device_name=name,
                management_ip=management_ip,
                platform=platform,
                status="success",
                collection_status=CollectionStatus.COLLECTED,
                evaluation=outcome,
                values=values.model_copy(
                    update={"reason_code": reason_code}
                ),
            )
        valid_values = (
            check == CheckId.CPU_UTILIZATION
            and isinstance(values, CPUUtilizationValues)
        ) or (
            check == CheckId.OS_VERSION and isinstance(values, OSVersionValues)
        )
        if not valid_values:
            raise ValueError("collector returned an invalid normalized value")
        return ProphylaxisCheckResult(
            check=check.value,
            device_id=device_id,
            device_name=name,
            management_ip=management_ip,
            platform=platform,
            status="success",
            collection_status=CollectionStatus.COLLECTED,
            evaluation=EvaluationOutcome.PASS,
            values=values,
        )

    @staticmethod
    def _classify_exception(exc: Exception) -> tuple[str, str]:
        if isinstance(exc, UnsupportedPlatformError):
            return "skipped", exc.code
        if isinstance(exc, DeviceValidationError):
            status = "skipped" if exc.category == "skipped" else "failed"
            return status, exc.code
        if isinstance(exc, (DeviceResolutionError, ProphylaxisExecutionError)):
            status = "incomplete" if exc.code == "parse_failed" else "failed"
            return status, exc.code
        if isinstance(exc, DependencyError):
            return "failed", "dependency_unavailable"
        if isinstance(exc, ValueError):
            return "incomplete", "incomplete_collector_result"
        raise exc

    @staticmethod
    def _check_error(
        device_id: int | None,
        name: str,
        management_ip: str | None,
        platform: str | None,
        check: str,
        status: str,
        code: str,
        *,
        log_event: bool = True,
    ) -> ProphylaxisCheckResult:
        if log_event:
            event = (
                "prophylaxis_device_skipped"
                if status == "skipped"
                else "prophylaxis_device_failed"
            )
            log = logger.info if status == "skipped" else logger.warning
            log(
                event,
                extra={
                    "event": event,
                    "device": name,
                    "platform": platform,
                    "operation": OPERATION,
                    "check": check,
                    "status": status,
                    "reason_code": code,
                },
            )
        return ProphylaxisCheckResult(
            check=check,
            device_id=device_id,
            device_name=name,
            management_ip=management_ip,
            platform=platform,
            status=status,
            collection_status=(
                CollectionStatus.UNSUPPORTED
                if status == "skipped"
                else CollectionStatus.COLLECTED
                if status == "incomplete"
                else CollectionStatus.FAILED
            ),
            evaluation=(
                EvaluationOutcome.UNSUPPORTED
                if status == "skipped"
                else EvaluationOutcome.UNKNOWN
                if status == "incomplete"
                else EvaluationOutcome.FAIL
            ),
            error=code,
        )

    @staticmethod
    def _summary(results: tuple[ProphylaxisCheckResult, ...]) -> RunSummary:
        success = sum(
            result.evaluation == EvaluationOutcome.PASS
            for result in results
        )
        warning = sum(
            result.evaluation == EvaluationOutcome.WARNING for result in results
        )
        unknown = sum(
            result.evaluation == EvaluationOutcome.UNKNOWN
            and result.values is not None
            and result.error is None
            for result in results
        )
        skipped = sum(result.status == "skipped" for result in results)
        failure = sum(
            result.status == "failed"
            or (result.status == "incomplete" and result.error is not None)
            for result in results
        )
        return RunSummary(
            total=len(results),
            success=success,
            warning=warning,
            unknown=unknown,
            failure=failure,
            skipped=skipped,
        )


__all__ = ["DeviceFactsRunService"]
