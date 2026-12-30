"""Optional AFI enrichment. Never run network I/O on a device worker."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import logging
from threading import BoundedSemaphore, Timer

from atlas.prophylaxis.afi import AfiClient, AfiError
from atlas.prophylaxis.afi_evidence import PLATFORMS, TenantLookup
from atlas.prophylaxis.run_models import utc_now


logger = logging.getLogger(__name__)


def evaluation_fields(evaluation):
    match = evaluation["matches_recommendation"]
    fields = {
        "Firmware assessment": evaluation["status"],
        "Reason": evaluation["reason"],
    }
    if evaluation["reason"] == "stale_inventory":
        fields["Inventory warning"] = "Stale catalog. Versions are for information only."
    elif evaluation["status"] == "UPDATE_AVAILABLE":
        fields["Upgrade path"] = "Verify the upgrade path before updating."
    fields.update({
        "Installed (normalized)": evaluation["normalized_installed"] or "Unknown",
        "Compatibility (normalized)": evaluation["compatibility"],
        "Installed train": evaluation["train"] or "Unknown",
        "Latest in train": evaluation["latest_in_train"] or "Unknown",
        "Recommended in train": evaluation["recommended"] or "Unknown",
        "Recommendation source": evaluation["recommendation_source"] or "Unknown",
        "Recommendation match (normalized)": "Unknown" if match is None else "Yes" if match else "No",
        "Suggested in train": ", ".join(evaluation["suggested_in_train"]) or "Unknown",
        "Vendor suggestions (all trains)": ", ".join(evaluation["vendor_suggested"]) or "Unknown",
    })
    return fields


def describe(row):
    """One safe display projection shared by the report explorer and TXT."""
    fields = {"Platform": row["platform"]}
    if row.get("deployment") == "Tenant":
        fields["Deployment"] = "BIG-IP Tenant"
        fields["Hardware platform"] = row["model"]
        fields["Identity warning"] = "Catalog lookup only. Tenant data does not verify chassis identity."
    if "reason" in row:
        fields["Skipped"] = row["reason"]
        return fields
    if "Hardware platform" not in fields:
        fields["Model"] = row["model"]
    fields.update({"Installed": row["installed"], "Measured": row["measured"]})
    fields["Discovery"] = row["discovery"]
    if records := row.get("registrations"):
        last = records[-1]
        fields["Registration"] = (
            f"ID {last['model_id']} · managed {last['managed']} · review needed {last['review_needed']}"
            f" · first {last['first_seen']} · last {last['last_seen']}")
    for label in ("lookup", "followup"):
        if label not in row:
            continue
        entry = row[label]
        prefix = "" if label == "lookup" else "Follow-up · "
        status = entry["status"]
        if status == "NO_DATA":
            status = "údaje zatiaľ nedostupné"
        fields[prefix + "Lookup"] = f"{status} · {entry['at']}"
        if "data" not in entry:
            continue
        data = entry["data"]
        inv = data["release_inventory"]
        evaluation = data.get("evaluation")
        if evaluation:
            fields.update({prefix + key: value for key, value in evaluation_fields(evaluation).items()})
        fields[prefix + "AFI model ID"] = str(data["model"]["id"])
        exact = "Installed compatibility (exact)" if evaluation else "Installed compatibility"
        fields[prefix + exact] = data["installed_compatibility"]
        latest = "Latest known (all trains)" if evaluation else "Latest known"
        fields[prefix + latest] = inv["latest_known"] or "Unknown"
        fields[prefix + "Basis / coverage"] = f"{inv['basis'] or 'Unknown'} / {inv['coverage']}"
        if row["platform"] == "BIG-IP":
            fields[prefix + "BIG-IP"] = "Tenant publications do not confirm pairing or recommend an upgrade."
        fields[prefix + "Trains"] = ", ".join(
            f"{t['name']} ({t['latest_known'] or 'Unknown'})" for t in inv["trains"]) or "Unknown"
        for kind in ("vendor", "aricoma"):
            rec = data["recommendations"].get(kind)
            fields[prefix + kind.title() + " recommendation"] = (
                ("Historical only · " if rec["historical_only"] else "")
                + f"{rec['version']} · {rec['source']} · "
                + ("exact " if evaluation else "") + f"matches {rec['matches']}"
                + f" · historical_only {rec['historical_only']}" if rec else "Unknown")
        for evidence in data["observations"]:
            fields[prefix + evidence["source"]] = (
                f"Sync {evidence['finished_at']} · stale {evidence['stale']}"
                + "".join(" · " + ", ".join(f"{k} {v}" for k, v in dates.items())
                          for dates in evidence.get("milestones", [])))
    return fields


class AfiService:
    def __init__(self, settings, vault):
        self.settings = settings
        self.vault = vault
        self.enabled = settings.afi_enabled
        self.discovery = self.enabled and settings.afi_discovery_enabled
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="atlas-afi")
        self.slots = BoundedSemaphore(16)
        self.delayed = BoundedSemaphore(32)

    def connect(self):
        client = AfiClient(self.settings.afi_base_url, self.settings.afi_ca_file)
        client.health()
        return client

    def _credentials(self, client, *, include_writer):
        """Prefer a dedicated reader. Discovery clients also have catalog access."""
        reader = writer = None
        read_status = "OK"
        write_status = "OFF"
        try:
            reader = client.credential(self.vault, "read")
        except AfiError as exc:
            read_status = str(exc)
        fallback = read_status in {"SECRET_NOT_FOUND", "HTTP_401"}
        if include_writer or fallback:
            try:
                token = client.credential(self.vault, "discovery")
                if include_writer:
                    writer, write_status = token, "OK"
                if fallback:
                    reader, read_status = token, "OK"
            except AfiError as exc:
                if include_writer:
                    write_status = str(exc)
                if fallback and str(exc) != "SECRET_NOT_FOUND":
                    read_status = str(exc)
        return reader, writer, read_status, write_status

    def test_access(self):
        result = {"enabled": self.enabled, "discovery_enabled": self.discovery,
                  "health": "NOT_TESTED", "read": "NOT_TESTED", "discovery": "NOT_TESTED"}
        if not self.enabled:
            return result
        try:
            client = self.connect()
            result.update(health="OK", version=client.health_version, origin=client.url.netloc)
        except AfiError as exc:
            result["health"] = str(exc)
            return result
        _, _, result["read"], result["discovery"] = self._credentials(
            client, include_writer=self.discovery
        )
        return result

    def submit(self, run, observations, store):
        if not self.enabled:
            return
        # Do not pass the run (including IPs, serials and hostnames) to the worker.
        targets = {str(r.device_id): PLATFORMS[r.platform] for r in run.results
                   if r.device_id and r.platform in PLATFORMS}
        self.enqueue(self.process, run.run_id, targets, observations, store)

    def enqueue(self, function, *args):
        if not self.slots.acquire(blocking=False):
            raise AfiError("QUEUE_FULL")
        try:
            future = self.pool.submit(function, *args)
        except Exception:
            self.slots.release()
            raise
        future.add_done_callback(lambda _: self.slots.release())

    def process(self, run_id, targets, observations, store):
        try:
            rows, groups = {}, defaultdict(list)
            for device, platform in targets.items():
                sample = observations.get(device, "INCOMPLETE_IDENTITY")
                if isinstance(sample, str):
                    rows[device] = {"platform": platform, "reason": sample}
                else:
                    key, measured = sample
                    groups[key, isinstance(sample, TenantLookup)].append((device, measured))
            retry = {}
            if groups:
                client = self.connect()
                reader, writer, read_status, discovery = self._credentials(
                    client, include_writer=self.discovery
                )
                if reader is None:
                    raise AfiError(read_status)
                for (key, tenant), samples in groups.items():
                    times = [stamp for _, stamp in samples]
                    if tenant:
                        result = self.evaluate(client, reader, None, "READ_ONLY", key, times)
                        result["deployment"] = "Tenant"
                    else:
                        result = self.evaluate(client, reader, writer, discovery, key, times)
                    for device, measured in samples:
                        rows[device] = {**asdict(key), **result, "measured": measured.isoformat()}
                    if result["lookup"]["status"] == "NO_DATA":
                        retry[key, tenant] = [device for device, _ in samples]
            self.save(store, run_id, rows, "RECHECK_SCHEDULED" if retry else "DONE")
            if retry:
                # Bound pending timers while waiting. Do not retain response
                # payloads or credentials in the timer.
                if not self.delayed.acquire(blocking=False):
                    self.save(store, run_id, rows, "RECHECK_UNAVAILABLE")
                    return
                try:
                    timer = Timer(900, self.schedule_followup, args=(store, run_id, retry))
                    timer.daemon = True
                    timer.start()
                except Exception:
                    self.delayed.release()
                    self.save(store, run_id, rows, "RECHECK_UNAVAILABLE")
        except Exception as exc:
            self.unavailable(store, run_id, exc)

    @staticmethod
    def unavailable(store, run_id, exc):
        try:
            store.save_afi(run_id, {"status": "UNAVAILABLE",
                                     "reason": str(exc) if isinstance(exc, AfiError) else "WORKER_ERROR"})
        except Exception:
            logger.warning("afi_snapshot_unavailable")

    @staticmethod
    def save(store, run_id, rows, status):
        for row in rows.values():
            row["display"] = describe(row)
        if status == "DONE":
            outcomes = [r.get("followup", r["lookup"])["status"] for r in rows.values() if "lookup" in r]
            if outcomes and all(value not in {"OK", "NO_DATA"} for value in outcomes):
                status = "UNAVAILABLE"
        store.save_afi(run_id, {"status": status, "devices": rows})

    def evaluate(self, client, reader, writer, discovery, key, times):
        registrations = []
        mid = None
        if writer:
            try:
                for measured in sorted({min(times), max(times)}):
                    record = client.register(writer, key, measured)
                    if mid is not None and record.model_id != mid:
                        raise AfiError("IDENTITY_MISMATCH")
                    mid = record.model_id
                    registrations.append(record.model_dump(mode="json"))
            except AfiError as exc:
                discovery = str(exc)
        if discovery in {"IDENTITY_MISMATCH", "HTTP_409", "INVALID_RESPONSE"}:
            lookup = {"status": "IDENTITY_UNVERIFIED", "at": utc_now().isoformat()}
        else:
            lookup = self.read(client, reader, key, mid)
        return {"discovery": discovery, "registrations": registrations, "lookup": lookup}

    @staticmethod
    def read(client, reader, key, mid):
        entry = {}
        try:
            data = client.lookup(reader, key, mid)
            entry["data"] = data
            entry["status"] = "OK" if data["release_inventory"]["trains"] else "NO_DATA"
        except AfiError as exc:
            entry["status"] = "NO_DATA" if str(exc) == "HTTP_404" else str(exc)
        entry["at"] = utc_now().isoformat()
        return entry

    def schedule_followup(self, store, run_id, retry):
        self.delayed.release()
        try:
            self.enqueue(self.followup, store, run_id, retry)
        except Exception:
            try:
                self.save(store, run_id, store.get(run_id).afi["devices"], "RECHECK_UNAVAILABLE")
            except Exception:
                logger.warning("afi_followup_unavailable")

    def followup(self, store, run_id, retry):
        # One later read only. Keep the original result and timestamps intact.
        try:
            rows = store.get(run_id).afi["devices"]
        except Exception:
            return  # run pruned
        try:
            client = self.connect()
            reader, _, read_status, _ = self._credentials(client, include_writer=False)
            if reader is None:
                raise AfiError(read_status)
            for (key, _tenant), devices in retry.items():
                row = rows[devices[0]]
                records = row["registrations"]
                mid = (records[-1]["model_id"] if records else
                       row["lookup"].get("data", {}).get("model", {}).get("id"))
                result = self.read(client, reader, key, mid)
                for device in devices:
                    rows[device]["followup"] = result
            self.save(store, run_id, rows, "DONE")
        except Exception:
            self.save(store, run_id, rows, "RECHECK_UNAVAILABLE")
