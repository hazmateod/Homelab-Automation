from unittest.mock import Mock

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
