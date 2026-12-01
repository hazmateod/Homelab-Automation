"""Project independent, persisted Technitium observations for BlackWatch."""

from collections import Counter
from datetime import timedelta
import math

from himp.health.attempts import current_evidence
from himp.health.technitium_alerts import DNS_PROBES, conditions
from himp.services.blackwatch_health import (
    SEVERITIES, _pbs_status, _snapshot, empty_summary, timestamp,
)

COMPONENT_TTLS = {"dns": 600, "capacity": 18000, "full": 18000, "pbs": 18000}


def _verified_rows(report, attempt, members, now, source, document_tier):
    if report is None or attempt is None:
        return {}, "missing", None
    if current_evidence(attempt, report) != "current":
        return {}, "stale", None
    document = report.metadata.data
    if (document.get("plugin") != "technitium" or document.get("inventory_group") != "technitium"
            or document.get("tier", "full") != document_tier):
        return {}, "incomplete", None
    started = timestamp(attempt["timestamp"])
    rows = document["hosts"]
    counts = Counter(row.get("hostname") for row in rows)
    inventory = {member["hostname"]: member for member in members}
    verified = {}
    ttl = timedelta(seconds=COMPONENT_TTLS[source])
    expired = False
    for row in rows:
        name = row.get("hostname")
        member = inventory.get(name)
        identity = row.get("host_identity")
        if (not member or member["endpoint_review_required"] or not member["host_id"]
                or counts[name] != 1 or not isinstance(identity, dict)
                or type(identity.get("incarnation")) is not int
                or identity != {"host_id": member["host_id"],
                                "incarnation": member["current_incarnation"]}):
            continue
        evidence = row.get("report", {})
        if not evidence.get("observed_at") or evidence.get("collection_status"):
            continue
        observed = timestamp(evidence["observed_at"])
        if source == "pbs":
            backup = evidence.get("capacity", {}).get("pbs_backup")
            if not isinstance(backup, dict) or _pbs_status(backup, now, observed) == "UNKNOWN":
                continue
            observed = timestamp(backup["collected_at"])
        if not started.replace(microsecond=0) <= observed <= now:
            continue
        if now >= observed + ttl:
            expired = True
            continue
        verified[name] = (evidence, observed, row["health"]["status"])
    state = "current" if members and len(verified) == len(members) else "incomplete"
    if expired and not verified:
        state = "stale"
    return verified, state, attempt.get("completed_at") or attempt["timestamp"]


def _classify(component, evidence, status, now):
    if component == "dns":
        probes = evidence.get("dns", {})
        success = sum(probes.get(probe) == "ok" for probe in DNS_PROBES)
        confirmed = next((critical for kind, critical, _ in conditions(evidence)
                          if kind == "dns"), None)
        if confirmed is True:
            return "CRITICAL", success
        if confirmed is False:
            return "HEALTHY", success
        return "UNKNOWN", None
    if component == "capacity":
        root = evidence.get("capacity", {}).get("root", {})
        percent = root.get("used_percent")
        severity = root.get("severity", "unknown").upper()
        verified = (type(percent) in (int, float) and math.isfinite(percent)
                    and 0 <= percent <= 100
                    and root.get("block_severity") in {"healthy", "warning", "critical"})
        return severity if severity in SEVERITIES else "UNKNOWN", percent if verified else None
    if component == "pbs":
        backup = evidence["capacity"]["pbs_backup"]
        status = backup["status"]
        if status != "NOT_CONFIGURED":
            age = now - timestamp(backup["snapshot"])
            for level, hours in (("CRITICAL", backup.get("critical_hours", 48)),
                                 ("WARNING", backup.get("warning_hours", 36))):
                if age >= timedelta(hours=hours):
                    status = max((status, level), key=SEVERITIES.index)
        return status, None
    return status if status in SEVERITIES else "UNKNOWN", None


def read_tiered_summary(root, members, now):
    full = _snapshot(root)
    snapshots = {"full": full, "pbs": full, "dns": _snapshot(root / "dns"),
                 "capacity": _snapshot(root / "capacity")}
    summary = empty_summary(len(members))
    components = {}
    findings = {}
    deadlines = []
    collection_times = []
    for component, (report, attempt) in snapshots.items():
        rows, state, collected = _verified_rows(
            report, attempt, members, now, component, "full" if component == "pbs" else component,
        )
        classified = {name: _classify(component, evidence, status, now)
                      for name, (evidence, _, status) in rows.items()}
        statuses = [status for status, _ in classified.values()]
        if "UNKNOWN" in statuses:
            state = "incomplete"
        for name, (status, _) in classified.items():
            if status in SEVERITIES:
                findings[name] = max((findings.get(name, "HEALTHY"), status), key=SEVERITIES.index)
        observed = [entry[1] for entry in rows.values()]
        expires = min(observed) + timedelta(seconds=COMPONENT_TTLS[component]) if observed else None
        critical_until = max(
            (rows[name][1] + timedelta(seconds=COMPONENT_TTLS[component])
             for name, (status, _) in classified.items() if status == "CRITICAL"),
            default=None,
        )
        if expires:
            deadlines.append(expires)
        if collected and observed:
            collection_times.append(timestamp(collected))
        components[component] = {
            "state": state,
            "ttl_seconds": COMPONENT_TTLS[component],
            "last_collection": collected,
            "last_observation": max(observed).isoformat() if observed else None,
            "expires_at": expires.isoformat() if expires else None,
            "critical_until": critical_until.isoformat() if critical_until else None,
        }
        if component == "dns" and state == "current":
            summary["dns_healthy"] = statuses.count("HEALTHY")
            summary["dns_probes_successful"] = sum(value for _, value in classified.values())
        if component == "capacity" and state == "current":
            values = [value for _, value in classified.values()]
            if None in values:
                components[component]["state"] = "incomplete"
            else:
                summary["disk_highest_percent"] = max(values)
        if component == "pbs" and state == "current":
            enrolled = [status for status in statuses if status != "NOT_CONFIGURED"]
            summary["pbs_health"] = max(enrolled, key=SEVERITIES.index, default="NOT_CONFIGURED")

    complete = all(component["state"] == "current" for component in components.values())
    counts = Counter(findings.values())
    summary.update(
        schema_version=2,
        components=components,
        freshness="current" if complete else "incomplete",
        overall_health=("CRITICAL" if counts["CRITICAL"] else "UNKNOWN" if not complete
                        else "WARNING" if counts["WARNING"] else "HEALTHY"),
        active_warning=counts["WARNING"] if complete else None,
        active_critical=counts["CRITICAL"] if complete else None,
        last_successful_collection=max(collection_times).isoformat() if collection_times else None,
        evidence_expires_at=min(deadlines).isoformat() if deadlines else None,
    )
    return summary
