"""Publish verified Technitium critical transitions through HIMP notifications."""

from datetime import UTC, datetime
from fcntl import LOCK_EX, flock

from himp.models.notification import NotificationEvent
from himp.services.notifications import NotificationService


DNS_PROBES = {"local_udp", "local_tcp", "remote_udp", "remote_tcp"}
DNS_FAILURES = {"timeout", "servfail", "refused", "nxdomain", "truncated", "unexpected_answer"}


def conditions(evidence):
    """Yield each condition's confirmed state, omitting unknown evidence."""
    dns = evidence.get("dns", {})
    service = evidence.get("service_state", {})
    dns_failed = any(dns.get(probe) in DNS_FAILURES for probe in DNS_PROBES)
    service_stopped = (
        evidence.get("installed") is True
        and evidence.get("status") == "unknown"
        and service.get("errors") == {}
    )
    if dns_failed or service_stopped:
        yield "dns", True, "DNS service or canary failed. Check the service and UDP/TCP resolution."
    elif (
        evidence.get("status") == "active"
        and all(dns.get(probe) == "ok" for probe in DNS_PROBES)
    ):
        yield "dns", False, "DNS service and all canary probes recovered."

    root = evidence.get("capacity", {}).get("root", {})
    for resource, available, label in (
        ("block", "available_bytes", "disk blocks"),
        ("inode", "available_inodes", "inodes"),
    ):
        severity = root.get(f"{resource}_policy_severity")
        if severity == "critical":
            detail = "exhausted" if root.get(available) == 0 else "at critical utilization"
            yield resource, True, f"Root filesystem {label} are {detail}. Check usage on /."
        elif severity in {"healthy", "warning"}:
            yield resource, False, f"Root filesystem {label} are below critical utilization."


def publish_technitium_alerts(attempts, document, bindings, disabled, *, lock_root=None):
    # Serialize the active-event lookup, publication, and recovery across runner processes.
    with ((lock_root or attempts.root) / ".technitium-alerts.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        attempt = attempts.all().get("technitium", {})
        if attempt.get("status") != "succeeded" or attempt.get("attempt_id") != document["attempt_id"]:
            return

        service = NotificationService()
        for row in document["hosts"]:
            hostname = row.get("hostname")
            binding = bindings.get(hostname)
            if not binding or hostname in disabled:
                continue
            identity = {key: binding[key] for key in ("host_id", "incarnation")}
            if row.get("host_identity") != identity:
                continue
            evidence = row.get("report", {})
            if evidence.get("collection_status"):
                continue
            for condition, critical, message in conditions(evidence):
                source = f'{identity["host_id"]}:{identity["incarnation"]}:{condition}'
                correlation = f"technitium:{source}"
                deduplication = f"TECHNITIUM_CRITICAL:{source}"
                active = service.repository.active_for_deduplication(deduplication)
                if critical == (active is not None):
                    continue
                service.publish(NotificationEvent(
                    event_type="TECHNITIUM_CRITICAL" if critical else "TECHNITIUM_RECOVERED",
                    source_type="technitium_health",
                    source_id=source,
                    severity="CRITICAL" if critical else "RECOVERY",
                    title="Technitium critical" if critical else "Technitium recovered",
                    message=f"{hostname}: {message}",
                    deduplication_key=deduplication if critical else f"TECHNITIUM_RECOVERED:{source}",
                    correlation_key=correlation,
                    occurred_at=datetime.now(UTC),
                    metadata={"hostname": hostname, "condition": condition},
                ))
