"""AFI HTTPS boundary. Only model-level evidence crosses this boundary."""

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import http.client
import json
import re
import ssl
import time
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, Field, StrictBool, StringConstraints, ValidationError

from atlas.services.errors import DependencyError


class AfiError(Exception):
    """Only fixed diagnostic codes, never an upstream message or credential."""


def origin(value):
    try:
        url = urlsplit(value)
        if (re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?", value)
                and url.hostname and url.port != 0):
            return url
    except (ValueError, TypeError):
        pass
    raise AfiError("INVALID_URL")


@dataclass(frozen=True)
class Firmware:
    manufacturer: str
    model: str
    platform: str
    installed: str

    def __post_init__(self):
        if self.manufacturer == "Cisco" and self.platform in ("IOS-XE", "NX-OS"):
            valid = re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{1,63}", self.model)
        elif self.manufacturer == "F5" and self.platform in ("BIG-IP", "F5OS-A"):
            valid = re.fullmatch(r"F5 [A-Z][0-9]{2,5}[A-Z]?", self.model)
        else:
            valid = False
        if not valid or not re.fullmatch(r"[0-9]+\.[0-9][A-Za-z0-9._()+-]{0,60}", self.installed):
            raise AfiError("INVALID_IDENTITY")


Label = Annotated[str, StringConstraints(pattern=r"^[^\x00-\x1f\x7f]+$", max_length=256)]
Identifier = Annotated[int, Field(gt=0, strict=True)]


class Registration(BaseModel):
    model_id: Identifier
    managed: StrictBool
    created: StrictBool
    activated: StrictBool
    changed: StrictBool
    review_needed: StrictBool
    first_seen: AwareDatetime
    last_seen: AwareDatetime


class Model(BaseModel):
    id: Identifier
    name: Label
    pid: Label | None


class Train(BaseModel):
    name: Label
    latest_known: Label | None


class Inventory(BaseModel):
    latest_known: Label | None
    basis: Label | None
    coverage: Label
    trains: list[Train]


class Recommendation(BaseModel):
    version: Label
    source: Label
    matches: StrictBool
    historical_only: StrictBool


class Evidence(BaseModel):
    model_id: Identifier
    source: Label
    finished_at: AwareDatetime
    stale: StrictBool
    details: dict = Field(default_factory=dict)


class FirmwareEvaluation(BaseModel):
    """AFI compares normalized versions. Lookup still checks the exact CLI text."""

    status: Literal["RECOMMENDED", "UP_TO_DATE", "UPDATE_AVAILABLE", "UNKNOWN"]
    reason: Label
    compatibility: Literal["CONFIRMED", "UNKNOWN"]
    normalized_installed: Label | None = None
    train: Label | None = None
    latest_known: Label | None = None
    latest_in_train: Label | None = None
    vendor_suggested: list[Label]
    suggested_in_train: list[Label]
    recommended: Label | None = None
    recommendation_source: Label | None = None
    matches_recommendation: StrictBool | None = None


class Lookup(BaseModel):
    model: Model
    platform: Label
    installed: Label
    installed_compatibility: Literal["CONFIRMED", "UNKNOWN"]
    release_inventory: Inventory
    recommendations: dict[Literal["vendor", "aricoma"], Recommendation]
    observations: list[Evidence]
    evaluation: FirmwareEvaluation | None = None


def retry_delay(value, attempt):
    delay = 2 ** attempt
    if value:
        try:
            delay = max(delay, int(value) if value.isdecimal() else
                        parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            pass
    return delay


class AfiClient:
    def __init__(self, base_url, ca_file=None):
        self.url = origin(base_url)
        try:
            self.context = ssl.create_default_context(cafile=ca_file)
        except (OSError, ValueError):
            raise AfiError("TLS_VALIDATION_FAILED") from None

    def call(self, endpoint, token=None, body=None):
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        payload = json.dumps(body) if body is not None else None
        for attempt in range(3):
            conn = http.client.HTTPSConnection(self.url.hostname, self.url.port,
                                               timeout=3, context=self.context)
            delay = 2 ** attempt
            try:
                conn.connect()
                conn.sock.settimeout(10)
                conn.request("POST" if payload else "GET", "/api/v1/" + endpoint, payload, headers)
                response = conn.getresponse()
                code = response.status
                if code == 200:
                    raw = response.read(4_000_001)
                    if len(raw) > 4_000_000 or (token and token.encode() in raw):
                        raise AfiError("INVALID_RESPONSE")
                    data = json.loads(raw)
                    if not isinstance(data, dict):
                        raise AfiError("INVALID_RESPONSE")
                    return data
                error = f"HTTP_{code}"
                if code != 429 and not 500 <= code < 600:
                    raise AfiError(error)
                delay = retry_delay(response.getheader("Retry-After"), attempt)
            except ssl.SSLError:
                raise AfiError("TLS_VALIDATION_FAILED") from None
            except TimeoutError:
                error = "TIMEOUT"
            except (OSError, http.client.HTTPException):
                error = "CONNECTION_FAILED"
            except (ValueError, RecursionError):
                raise AfiError("INVALID_RESPONSE") from None
            finally:
                conn.close()
            # Never retry sooner than instructed, or monopolize a worker for a long pause.
            if attempt == 2 or delay > 30:
                raise AfiError(error)
            time.sleep(delay)

    def health(self):
        data = self.call("health")
        version = data.get("version")
        # Atlas and AFI are released together. Health is a liveness check here.
        # Endpoint-specific Pydantic validation remains the compatibility guard.
        if data.get("status") != "ok":
            raise AfiError("HEALTH_OR_VERSION_MISMATCH")
        self.health_version = version if isinstance(version, str) else "unknown"

    def verify(self, token, write):
        if not isinstance(token, str) or not re.fullmatch(r"afi_[A-Za-z0-9_-]{43}", token):
            raise AfiError("INVALID_TOKEN")
        me = self.call("me", token)
        if me.get("kind") != "client" or me.get("discovery_write") is not write:
            raise AfiError("WRONG_CLIENT_SCOPE")
        return token

    def credential(self, vault, role):
        try:
            secret = vault.read_secret("integrations/afi/" + role)
        except DependencyError as exc:
            raise AfiError("SECRET_NOT_FOUND" if exc.reason == "secret_not_found"
                           else "VAULT_UNAVAILABLE") from None
        if not isinstance(secret, dict) or not secret.get("token"):
            raise AfiError("SECRET_NOT_FOUND")
        if secret.get("origin") != self.url.netloc:
            raise AfiError("TOKEN_ORIGIN_MISMATCH")
        return self.verify(secret["token"], role == "discovery")

    def register(self, token, key, measured):
        if measured.utcoffset() is None:
            raise AfiError("INVALID_TIME")
        data = self.call("discovery/observations", token, {
            "source": "atlas", "manufacturer": key.manufacturer, "model": key.model,
            "platform": key.platform, "installed_version": key.installed,
            "observed_at": measured.astimezone(timezone.utc).isoformat(),
        })
        try:
            record = Registration.model_validate(data)
        except ValidationError:
            raise AfiError("INVALID_RESPONSE") from None
        if not record.first_seen <= measured <= record.last_seen:
            raise AfiError("INVALID_RESPONSE")
        return record

    def lookup(self, token, key, model_id=None):
        data = self.call("catalog/lookup", token, {
            "manufacturer": key.manufacturer, "product": key.model,
            "platform": key.platform, "installed": key.installed,
        })
        try:
            result = Lookup.model_validate(data)
        except ValidationError:
            raise AfiError("INVALID_RESPONSE") from None
        if (key.model not in (result.model.pid, result.model.name)
                or model_id is not None and result.model.id != model_id
                or key.platform != result.platform or key.installed != result.installed
                or any(row.model_id != result.model.id for row in result.observations)
                or any(r.matches != (r.version == key.installed) for r in result.recommendations.values())):
            raise AfiError("IDENTITY_MISMATCH")
        # AFI may return hundreds of releases per sync. Keep the sync and EoX
        # milestones, never arbitrary upstream details, URLs or response bodies.
        sources = {}
        for row in result.observations:
            sync = (row.source, row.finished_at, row.stale)
            item = sources.setdefault(sync, row.model_dump(mode="json", exclude={"details", "model_id"}))
            if row.source == "cisco-eox":
                dates = {k: v for k, v in row.details.items() if k in (
                    "EOXExternalAnnouncementDate", "EndOfSaleDate", "EndOfSWMaintenanceReleases",
                    "EndOfSecurityVulSupportDate", "LastDateOfSupport",
                ) and isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v)}
                if dates:
                    item.setdefault("milestones", []).append(dates)
        snapshot = result.model_dump(mode="json", exclude={"observations"})
        if result.evaluation is None:
            snapshot.pop("evaluation")
        snapshot["observations"] = list(sources.values())
        if token in json.dumps(snapshot):
            raise AfiError("INVALID_RESPONSE")
        return snapshot
