"""Bounded HTTP and schema validation for the BlackWatch sensor platform."""

from datetime import UTC, datetime, timedelta
import json
import math
import re
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientTimeout

ENDPOINT = "/api/v1/integrations/blackwatch/health"
MAX_BYTES = 4096
POLL_SECONDS = 60
TIMEOUT_SECONDS = 5
HEALTH = {"HEALTHY", "WARNING", "CRITICAL", "UNKNOWN"}
COUNTS = (
    "dns_healthy", "dns_expected", "dns_probes_successful", "dns_probes_expected",
    "active_critical", "active_warning",
)


class SnapshotError(Exception):
    """A sanitized error suitable for the Home Assistant log."""


def endpoint(origin):
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.path not in ("", "/") or "?" in origin or "#" in origin):
        raise ValueError("Expected a local HTTPS origin")
    return origin.rstrip("/") + ENDPOINT


def token(value):
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Expected a BlackWatch machine token")
    return value


def _timestamp(value):
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError
    return parsed.astimezone(UTC)


COMPONENT_TTLS = {"dns": 600, "capacity": 18000, "full": 18000, "pbs": 18000}
COMPONENT_FIELDS = {
    "dns": ("dns_healthy", "dns_probes_successful"),
    "capacity": ("disk_highest_percent",),
    "pbs": ("pbs_health",),
    "full": (),
}


def _expire_components(data, now):
    components = data["components"]
    if set(components) != set(COMPONENT_TTLS):
        raise ValueError
    current_critical = False
    expiry_margin = now + timedelta(seconds=POLL_SECONDS + TIMEOUT_SECONDS)
    has_attribution = any("critical_until" in component for component in components.values())
    for name, ttl in COMPONENT_TTLS.items():
        component = components[name]
        state = component["state"]
        observed = _timestamp(component["last_observation"])
        collected = _timestamp(component["last_collection"])
        expires = _timestamp(component["expires_at"])
        if (component["ttl_seconds"] != ttl
                or state not in {"current", "missing", "stale", "incomplete"}
                or (observed is not None and observed > now)
                or (collected is not None and collected > now)
                or (state == "current" and (expires is None or observed is None or collected is None))
                or (expires is not None and (observed is None or expires > observed + timedelta(seconds=ttl)))):
            raise ValueError
        critical_until = _timestamp(component.get("critical_until"))
        if critical_until is not None:
            if (state not in {"current", "incomplete"} or observed is None or expires is None
                    or not expires <= critical_until <= observed + timedelta(seconds=ttl)):
                raise ValueError
            current_critical |= critical_until > expiry_margin
        if expires is not None and expires <= expiry_margin:
            component["state"] = "stale"
        if component["state"] != "current":
            for field in COMPONENT_FIELDS[name]:
                data[field] = "UNKNOWN" if field == "pbs_health" else None
    incomplete = any(component["state"] != "current" for component in components.values())
    if current_critical:
        if data["overall_health"] != "CRITICAL":
            raise ValueError
    elif incomplete or (has_attribution and data["overall_health"] == "CRITICAL"):
        data["overall_health"] = "UNKNOWN"
    if incomplete or data["overall_health"] == "UNKNOWN":
        data.update(freshness="incomplete", active_warning=None, active_critical=None)


def validate(payload, now=None):
    now = now or datetime.now(UTC)
    try:
        data = json.loads(payload)
        if type(data["schema_version"]) is not int or data["schema_version"] not in (1, 2):
            raise ValueError
        tiered = data["schema_version"] == 2
        freshness = data["freshness"]
        overall = data["overall_health"]
        if freshness not in {"current", "missing", "stale", "incomplete"} or overall not in HEALTH:
            raise ValueError
        if data["pbs_health"] not in HEALTH | {"NOT_CONFIGURED"} or data["ttl_seconds"] != 900:
            raise ValueError
        for key in COUNTS:
            value = data[key]
            if value is not None and (type(value) is not int or not 0 <= value <= 1024):
                raise ValueError
        hosts = data["dns_expected"]
        probes = data["dns_probes_expected"]
        if hosts is None or hosts > 256 or probes != hosts * 4:
            raise ValueError
        for key in ("dns_healthy", "active_critical", "active_warning"):
            if data[key] is not None and data[key] > hosts:
                raise ValueError
        if (data["active_critical"] is None) != (data["active_warning"] is None):
            raise ValueError
        if data["dns_probes_successful"] is not None and data["dns_probes_successful"] > probes:
            raise ValueError
        disk = data["disk_highest_percent"]
        if disk is not None and (type(disk) not in (int, float)
                                 or not math.isfinite(disk) or not 0 <= disk <= 100):
            raise ValueError
        updated = _timestamp(data["last_successful_collection"])
        expires = _timestamp(data["evidence_expires_at"])
        if updated is not None and updated > now:
            raise ValueError
        if not tiered and expires is not None and (updated is None or expires > updated + timedelta(seconds=900)):
            raise ValueError
        if freshness == "current" and (
            not hosts or expires is None or updated is None or disk is None
            or any(data[key] is None for key in COUNTS) or data["pbs_health"] == "UNKNOWN"
            or data["active_critical"] + data["active_warning"] > hosts
        ):
            raise ValueError
        if overall == "HEALTHY" and (
            freshness != "current" or data["pbs_health"] not in {"HEALTHY", "NOT_CONFIGURED"}
            or data["active_critical"] or data["active_warning"]
            or data["dns_healthy"] != hosts or data["dns_probes_successful"] != probes
        ):
            raise ValueError
        if tiered:
            _expire_components(data, now)
        elif freshness in {"missing", "stale"} or expires is None or expires <= now + timedelta(
            seconds=POLL_SECONDS + TIMEOUT_SECONDS
        ):
            # Retire the sample before it can cross its TTL between polls.
            for key in ("dns_healthy", "dns_probes_successful", "active_critical",
                        "active_warning", "disk_highest_percent"):
                data[key] = None
            data["overall_health"] = data["pbs_health"] = "UNKNOWN"
            if expires is not None:
                data["freshness"] = "stale"
        data["last_successful_collection"] = updated
        return data
    except (TypeError, ValueError, KeyError, OverflowError, RecursionError):
        raise SnapshotError("Invalid BlackWatch health response") from None


async def fetch(session, url, credential):
    try:
        async with session.get(
            url, headers={"Authorization": f"Bearer {credential}", "Accept": "application/json"},
            timeout=ClientTimeout(total=TIMEOUT_SECONDS), allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise SnapshotError(f"BlackWatch health endpoint returned HTTP {response.status}")
            if response.content_type != "application/json":
                raise SnapshotError("Invalid BlackWatch content type")
            payload = bytearray()
            async for chunk in response.content.iter_chunked(MAX_BYTES):
                payload.extend(chunk)
                if len(payload) > MAX_BYTES:
                    raise SnapshotError("BlackWatch health response exceeds size limit")
    except (ClientError, TimeoutError):
        raise SnapshotError("BlackWatch health endpoint is unreachable") from None
    return validate(payload)
