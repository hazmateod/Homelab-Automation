from datetime import UTC, datetime, timedelta

import pytest

from himp.services.scheduler import SchedulerService


@pytest.mark.parametrize(("frequency", "minutes"), [
    ("every_5_minutes", 5), ("every_30_minutes", 30), ("every_4_hours", 240),
])
def test_intervals_are_persisted_and_coalesce_missed_runs(monkeypatch, frequency, minutes):
    monkeypatch.setenv("HIMP_TIERED_MONITORING", "1")
    scheduler = SchedulerService()
    start = datetime.now(UTC)
    local = start.astimezone().replace(tzinfo=None)
    row = {"enabled": True, "frequency": frequency, "last_run": start}
    assert scheduler.next_run(row, local) == local + timedelta(minutes=minutes)
    assert not scheduler.due(row, local + timedelta(minutes=minutes, seconds=-1))
    assert scheduler.due(row, local + timedelta(minutes=minutes))
    assert scheduler.due(row, local + timedelta(days=1))
    expected = {"technitium_dns": "every_5_minutes", "technitium_capacity": "every_30_minutes",
                "health_check": "every_4_hours"}
    assert {name: scheduler.find(name)["frequency"] for name in expected} == expected
    scheduler.record_run("technitium_dns")
    restarted = SchedulerService()
    assert not restarted.due(restarted.find("technitium_dns"))
    monkeypatch.delenv("HIMP_TIERED_MONITORING")
    rolled_back = SchedulerService()
    assert rolled_back.find("technitium_dns")["frequency"] == "manual"
    assert rolled_back.find("health_check")["frequency"] == "daily"


def test_scheduler_prevents_duplicate_evaluation(tmp_path, monkeypatch):
    from fcntl import LOCK_EX, flock
    from unittest.mock import Mock
    from himp.commands import scheduler_run

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HIMP_TIERED_MONITORING", "1")
    evaluate = Mock(return_value=0)
    monkeypatch.setattr(scheduler_run, "_run", evaluate)
    root = tmp_path / "reports" / "health"
    root.mkdir(parents=True)
    with (root / ".scheduler.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        assert scheduler_run.run(None) == 0
        evaluate.assert_not_called()
    assert scheduler_run.run(None) == 0
    evaluate.assert_called_once_with(None)


def test_scheduled_partial_attempts_do_not_append_execution_rows(monkeypatch):
    from unittest.mock import Mock
    from himp.services.automation import AutomationService
    from himp.services.operational_dispatcher import OperationalDispatcher

    monkeypatch.setenv("HIMP_TIERED_MONITORING", "1")
    automation = AutomationService()
    repository = Mock()
    repository.save.return_value = 41
    monkeypatch.setattr(automation, "execution_repository", repository)
    execute = Mock(side_effect=[{"success": True}, {"success": False}, {"success": True}])
    monkeypatch.setattr(automation, "_execute_task", execute)
    dispatcher = OperationalDispatcher(automation)
    assert dispatcher.dispatch("technitium_dns")["result"]["success"]
    assert not dispatcher.dispatch("technitium_dns")["result"]["success"]
    repository.save.assert_not_called()
    assert automation.run("technitium_dns")["id"] == 41
    repository.save.assert_called_once()
