"""Read the published Technitium evidence for the BlackWatch health contract."""

from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
import json
import math
import os
import sqlite3

from himp.database.config import DatabaseConfig
from himp.database.postgresql import PostgreSQLDatabase
from himp.health.attempts import HealthAttempts, current_evidence
from himp.health.parser import HealthArtifactParser
from himp.health.repository import HealthRepository
from himp.health.technitium_alerts import DNS_FAILURES, DNS_PROBES
from himp.health.technitium_fleet import project_fleet
from himp.health.technitium_pbs import SCOPE_FIELDS

MAX_HOSTS = 256
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
TTL_SECONDS = 900
SEVERITIES = ("HEALTHY", "WARNING", "UNKNOWN", "CRITICAL")


def fleet_members():
    # Include inventory entries with missing identities so they cannot silently
    # disappear from the expected denominator. No repository DDL on this path.
    sql = """
        SELECT h.hostname, h.group_name, i.host_id, i.current_incarnation,
               EXISTS (SELECT 1 FROM inventory_endpoint_reviews r
                       WHERE r.inventory_id=h.id) AS endpoint_review_required
        FROM inventory_hosts h
        LEFT JOIN host_identities i ON i.inventory_id=h.id
        WHERE h.active=1 AND h.group_name='technitium'
          AND NOT EXISTS (SELECT 1 FROM host_automation_policies p
                          WHERE p.hostname=h.hostname AND p.enabled=0)
        ORDER BY h.hostname
        LIMIT ?
    """
    config = DatabaseConfig.from_environment()
    if config.is_postgresql:
        return PostgreSQLDatabase(config).query(sql, (MAX_HOSTS + 1,))
    with closing(sqlite3.connect(
        config.sqlite_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1
    )) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(sql, (MAX_HOSTS + 1,)).fetchall()


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Expected an aware timestamp")
    return parsed.astimezone(UTC)


def empty_summary(expected, freshness="missing", last_success=None):
    return {
        "schema_version": 1,
        "overall_health": "UNAVAILABLE" if freshness == "unavailable" else "UNKNOWN",
        "freshness": freshness,
        "ttl_seconds": TTL_SECONDS,
        "last_successful_collection": last_success,
        "evidence_expires_at": None,
        "dns_healthy": None,
        "dns_expected": expected,
        "dns_probes_successful": None,
        "dns_probes_expected": expected * len(DNS_PROBES) if expected is not None else None,
        "disk_highest_percent": None,
        "pbs_health": "UNKNOWN",
        "active_critical": None,
        "active_warning": None,
    }


def _snapshot(root):
    artifact = root / "technitium.json"
    if not artifact.exists():
        return None, None
    # Parse the same open file that was size-checked across atomic replacements.
    with artifact.open("rb") as stream:
        payload = stream.read(MAX_ARTIFACT_BYTES + 1)
        if len(payload) > MAX_ARTIFACT_BYTES:
            raise ValueError("Oversized health artifact")
    document = json.loads(payload)
    if not isinstance(document["hosts"], list) or len(document["hosts"]) > MAX_HOSTS:
        raise ValueError("Invalid health artifact host count")
    report = HealthArtifactParser().parse_document(document, "technitium")
    attempt = HealthAttempts(root).read("technitium")
    return report, attempt


def _pbs_status(backup, now, observed):
    status = backup.get("status")
    if status == "NOT_CONFIGURED" and backup.get("reason") == "verified_policy_absence":
        return status
    if status not in {"HEALTHY", "WARNING", "CRITICAL"} or backup.get("reason") != "snapshot_age":
        return "UNKNOWN"
    scope = backup.get("scope", {})
    if not all(isinstance(scope.get(field), str) and (scope[field] or field == "namespace")
               for field in SCOPE_FIELDS):
        return "UNKNOWN"
    collected = timestamp(backup["collected_at"])
    snapshot = timestamp(backup["snapshot"])
    if not (observed <= collected <= now and snapshot <= collected):
        return "UNKNOWN"
    return status


def read_blackwatch_health(root=None, now=None):
    now = now or datetime.now(UTC)
    root = root if root is not None else HealthRepository.REPORT_DIR
    members = [dict(row) for row in fleet_members()]
    if len(members) > MAX_HOSTS:
        raise ValueError("Fleet exceeds integration limit")
    if os.getenv("HIMP_TIERED_MONITORING") == "1":
        from himp.services.blackwatch_tiers import read_tiered_summary

        return read_tiered_summary(root, members, now)
    expected = len(members)
    report, attempt = _snapshot(root)
    if report is None:
        return empty_summary(expected)
    data = report.metadata.data
    if data.get("plugin") != "technitium" or data.get("inventory_group") != "technitium":
        raise ValueError("Unexpected artifact scope")
    current = current_evidence(attempt, report) == "current"
    started = timestamp(attempt["timestamp"]) if current else None
    observations = {
        row["hostname"]: row for row in data["hosts"] if row.get("hostname")
    }
    fleet = project_fleet(report, members, set(), "current" if current else "stale", {})
    verified = {
        row["hostname"]: row for row in fleet.metadata.data["hosts"]
        if "host_identity" in row
    }
    statuses = Counter()
    backups = []
    disk = []
    observed_times = []
    dns_healthy = dns_successful = 0
    complete = bool(expected and current and started <= now)
    for member in members:
        name = member["hostname"]
        row = verified.get(name, {})
        if not member["host_id"] or not row:
            complete = False
            continue
        evidence = observations[name]["report"]
        observed = timestamp(evidence["observed_at"])
        if not started.replace(microsecond=0) <= observed <= now:
            complete = False
            continue
        observed_times.append(observed)
        probes = evidence.get("dns", {})
        outcomes = [probes.get(probe) for probe in DNS_PROBES]
        successful = outcomes.count("ok")
        dns_successful += successful
        dns_healthy += successful == len(DNS_PROBES) and evidence.get("status") == "active"
        capacity = evidence.get("capacity", {})
        root_usage = capacity.get("root", {})
        percent = root_usage.get("used_percent")
        block_verified = (
            root_usage.get("block_severity") in {"healthy", "warning", "critical"}
            and type(percent) in {int, float} and math.isfinite(percent) and 0 <= percent <= 100
        )
        if block_verified:
            disk.append(percent)
        pbs = _pbs_status(capacity.get("pbs_backup") or {}, now, observed) if isinstance(
            capacity.get("pbs_backup"), dict
        ) else "UNKNOWN"
        backups.append(pbs)
        health = row["health"]["status"]
        if root_usage.get("severity") == "critical" or any(
            outcome in DNS_FAILURES for outcome in outcomes
        ) or pbs == "CRITICAL":
            health = "CRITICAL"
        elif health == "HEALTHY" and (
            root_usage.get("severity") == "warning" or pbs == "WARNING"
        ):
            health = "WARNING"
        if health in SEVERITIES:
            statuses[health] += 1
        complete &= (
            all(outcome == "ok" or outcome in DNS_FAILURES for outcome in outcomes)
            and evidence.get("status") in {"active", "unknown"}
            and (evidence.get("status") == "active" or health != "HEALTHY")
            and block_verified
            and root_usage.get("severity") in {"healthy", "warning", "critical"}
            and root_usage.get("inode_severity") in {"healthy", "warning", "critical"}
            and pbs != "UNKNOWN"
            and health in {"HEALTHY", "WARNING", "CRITICAL"}
            and (health != "HEALTHY" or (successful == len(DNS_PROBES) and evidence.get("status") == "active"))
        )

    last_success = max(observed_times).isoformat() if observed_times else None
    expires = min(observed_times) + timedelta(seconds=TTL_SECONDS) if observed_times else None
    if expires is not None and now >= expires:
        return empty_summary(expected, "stale", last_success)
    if not current:
        return empty_summary(expected, "stale")
    summary = empty_summary(expected, "current" if complete else "incomplete", last_success)
    covered = len(observed_times) == expected and expected > 0
    pbs_status = max((status for status in backups if status != "NOT_CONFIGURED"),
                     key=SEVERITIES.index, default="NOT_CONFIGURED") if covered else "UNKNOWN"
    overall = (
        "CRITICAL" if statuses["CRITICAL"] or "CRITICAL" in backups else
        "UNKNOWN" if not complete else
        "WARNING" if statuses["WARNING"] or "WARNING" in backups else "HEALTHY"
    )
    summary.update(
        overall_health=overall,
        evidence_expires_at=expires.isoformat() if expires else None,
        dns_healthy=dns_healthy if covered else None,
        dns_probes_successful=dns_successful if covered else None,
        disk_highest_percent=max(disk) if disk else None,
        pbs_health=pbs_status,
        active_critical=statuses["CRITICAL"] if covered else None,
        active_warning=statuses["WARNING"] if covered else None,
    )
    return summary
