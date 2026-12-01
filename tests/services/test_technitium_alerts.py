from unittest.mock import Mock

import pytest

from himp.database.config import DatabaseConfig
from himp.database.database import Database
from himp.database.notifications import NotificationRepository
from himp.health.attempts import HealthAttempts
from himp.health import technitium_alerts
from himp.services.notifications import NotificationService


def test_technitium_alerts_track_independent_confirmed_transitions(tmp_path, monkeypatch):
    repository = NotificationRepository(database=Database(
        config=DatabaseConfig(backend="sqlite", sqlite_path=tmp_path / "notifications.db"),
    ))
    delivery = Mock()
    service = NotificationService(repository=repository, delivery=delivery)
    monkeypatch.setattr(technitium_alerts, "NotificationService", lambda: service)

    attempts = HealthAttempts(tmp_path)
    identity = {"host_id": "resolver-id", "incarnation": 1}
    bindings = {"resolver": identity}
    sequence = iter(map(str, range(20)))

    def observe(report, *, disabled=(), binding=identity, superseded=False):
        attempt_id = next(sequence)
        attempts.start("technitium", attempt_id)
        attempts.finish("technitium", attempt_id, None)
        if superseded:
            attempts.start("technitium", "new")
        technitium_alerts.publish_technitium_alerts(attempts, {
            "attempt_id": attempt_id,
            "hosts": [{"hostname": "resolver", "host_identity": binding, "report": report}],
        }, bindings, disabled)

    failure = {
        "installed": True, "status": "unknown", "service_state": {"errors": {}},
        "capacity": {"root": {"block_policy_severity": "critical",
                              "inode_policy_severity": "critical", "available_inodes": 0}},
    }
    observe(failure, binding={**identity, "incarnation": 2})
    observe(failure, disabled=("resolver",))
    observe(failure, superseded=True)
    observe({"dns": {"local_udp": "unknown"}, "capacity": {"root": {"severity": "warning"}}})
    delivery.deliver.assert_not_called()

    observe(failure)
    observe(failure)
    observe({"collection_status": "unreachable"})
    observe(failure)
    assert delivery.deliver.call_count == 3
    assert {call.args[0]["metadata"]["condition"] for call in delivery.deliver.call_args_list} == {
        "dns", "block", "inode",
    }
    assert all(call.args[0]["logical_destinations"] == ["DEFAULT"]
               for call in delivery.deliver.call_args_list)

    healthy = {
        "status": "active", "dns": dict.fromkeys(technitium_alerts.DNS_PROBES, "ok"),
        "capacity": {"root": {"block_policy_severity": "warning",
                              "inode_policy_severity": "healthy"}},
    }
    observe(healthy)
    observe(healthy)
    assert [call.args[0]["severity"] for call in delivery.deliver.call_args_list] == (
        ["CRITICAL"] * 3 + ["RECOVERY"] * 3
    )
    observe({"status": "active", "dns": {"remote_tcp": "servfail"}})
    assert delivery.deliver.call_args.args[0]["severity"] == "CRITICAL"
    assert delivery.deliver.call_count == 7


def test_fast_and_full_share_incident_state_and_lock(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    repository = NotificationRepository(database=Database(
        config=DatabaseConfig(backend="sqlite", sqlite_path=tmp_path / "notifications.db"),
    ))
    delivery = Mock()
    service = NotificationService(repository=repository, delivery=delivery)
    monkeypatch.setattr(technitium_alerts, "NotificationService", lambda: service)
    full = HealthAttempts(tmp_path)
    fast = HealthAttempts(tmp_path / "dns")
    identity = {"host_id": "resolver-id", "incarnation": 1}
    failure = {"dns": {"remote_tcp": "servfail"}}
    unknown = {"collection_status": "unreachable"}
    healthy = {"status": "active", "dns": dict.fromkeys(technitium_alerts.DNS_PROBES, "ok")}

    def observe(journal, report, attempt, *, incarnation=1):
        binding = identity | {"incarnation": incarnation}
        journal.start("technitium", attempt)
        journal.finish("technitium", attempt, None)
        technitium_alerts.publish_technitium_alerts(journal, {
            "attempt_id": attempt,
            "hosts": [{"hostname": "resolver", "host_identity": binding, "report": report}],
        }, {"resolver": binding}, (), lock_root=tmp_path)

    key = "TECHNITIUM_CRITICAL:resolver-id:1:dns"
    observe(fast, failure, "fast-critical")
    observe(full, failure, "full-duplicate")
    assert delivery.deliver.call_count == 1
    observe(fast, unknown | failure, "partial-unreachable")
    assert repository.active_for_deduplication(key)
    observe(full, healthy, "fallback-recovery")
    observe(fast, healthy, "duplicate-recovery")
    assert delivery.deliver.call_count == 2

    observe(full, failure, "fast-disabled", incarnation=3)
    assert repository.active_for_deduplication("TECHNITIUM_CRITICAL:resolver-id:3:dns")
    assert delivery.deliver.call_count == 3

    for attempt in ("fast-failure-one", "fast-failure-two"):
        fast.start("technitium", attempt)
        fast.finish("technitium", attempt, "timeout")
    delivery.deliver.side_effect = RuntimeError("simulated transport failure")
    with pytest.raises(RuntimeError, match="simulated transport"):
        observe(full, failure, "fallback-critical")
    assert repository.active_for_deduplication(key)
    observe(fast, unknown, "fast-unknown")
    assert repository.active_for_deduplication(key)
    observe(full, failure, "no-duplicate-after-transport-error")
    assert delivery.deliver.call_count == 4
    delivery.deliver.side_effect = None

    barrier = Barrier(2)

    def concurrent(journal, name):
        barrier.wait(timeout=5)
        observe(journal, failure, name, incarnation=2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(concurrent, journal, name)
                 for journal, name in ((full, "full-replaced"), (fast, "fast-replaced"))]
        for task in tasks:
            task.result(timeout=10)
    assert delivery.deliver.call_count == 5
    assert repository.active_for_deduplication(key)
    assert repository.active_for_deduplication("TECHNITIUM_CRITICAL:resolver-id:2:dns")
