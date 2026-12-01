"""
Scheduler Run Command.

Evaluates recurring HIMP automation schedules and one-time approved
remediation schedules through the existing scheduler process.
"""

from fcntl import LOCK_EX, LOCK_NB, flock
import os
from pathlib import Path
import sys
from datetime import datetime, timezone

from himp.app import HIMP
from himp.database.postgresql import PostgreSQLDatabase
from himp.services.automation import AutomationAlreadyRunningError
from himp.services.inventory_publication import InventoryBusyError
from himp.services.operational_dispatcher import (
    OperationalDispatcher,
)
from himp.services.maintenance_windows import (
    MaintenanceWindowService,
)
from himp.services.remediation_scheduling import (
    RemediationSchedulingService,
)
from himp.services.scheduler import SchedulerService
from himp.services.vulnerability_import import (
    VulnerabilityImportService,
)


def _local_naive(value):
    """
    Normalize a scheduler evaluation datetime to the recurring
    scheduler's established local-time, timezone-naive contract.
    """

    if value.tzinfo is None:
        return value

    return value.astimezone().replace(
        tzinfo=None
    )


def _utc_naive(value):
    """
    Convert a scheduler evaluation datetime to UTC-naive form for
    remediation and maintenance persistence comparisons.

    A naive input represents local scheduler time. An aware input is
    converted from its declared offset to UTC.
    """

    if value.tzinfo is None:
        value = value.astimezone()

    return value.astimezone(
        timezone.utc
    ).replace(
        tzinfo=None
    )


def _run_vulnerability_ingest():
    """
    Import a bounded number of completed vulnerability reports.

    Greenbone is an external integration. Its temporary unavailability
    must not prevent unrelated HIMP scheduler work.
    """
    try:
        result = (
            VulnerabilityImportService()
            .import_new_completed(
                limit=2,
                timeout=60,
            )
        )
    except Exception as exc:
        print(
            "Vulnerability report ingestion warning: "
            f"{type(exc).__name__}: {exc}"
        )

        return {
            "success": False,
            "discovered": 0,
            "imported": 0,
            "remaining": 0,
            "error": str(exc),
        }

    print(
        "Vulnerability reports discovered: "
        f"{result['discovered']}"
    )
    print(
        "Vulnerability reports imported: "
        f"{result['imported']}"
    )
    print(
        "Vulnerability reports remaining: "
        f"{result['remaining']}"
    )

    return {
        "success": True,
        **result,
    }


def run(args):
    if os.getenv("HIMP_TIERED_MONITORING") != "1":
        return _run(args)
    root = Path("reports/health")
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".scheduler.lock").open("a") as lock:
        try:
            flock(lock, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            return 0
        return _run(args)


def _run(args):
    try:
        himp = HIMP()

        scheduler = SchedulerService()

        remediation_scheduling = (
            RemediationSchedulingService()
        )

        maintenance_windows = (
            MaintenanceWindowService()
        )

        dispatcher = OperationalDispatcher(
            automation=himp.automation,
        )

        if args.at:
            try:
                now = datetime.fromisoformat(
                    args.at
                )
            except ValueError:
                print(
                    "Invalid --at value. "
                    "Use ISO format such as "
                    "2026-08-09T03:00:00.",
                    file=sys.stderr,
                )
                return 2
        else:
            now = datetime.now()

        scheduler_now = _local_naive(
            now
        )

        remediation_now = _utc_naive(
            now
        )

        vulnerability_result = (
            _run_vulnerability_ingest()
        )

        due_tasks = scheduler.due_tasks(
            scheduler_now
        )

        due_remediations = (
            remediation_scheduling.due(
                now=remediation_now
            )
        )

        tiered = os.getenv("HIMP_TIERED_MONITORING") == "1"
        if tiered and not due_tasks and not due_remediations:
            return 0

        print(
            f"Scheduler evaluation time: "
            f"{now.isoformat()}"
        )

        print(
            f"Due tasks: {len(due_tasks)}"
        )

        print(
            "Due remediation schedules: "
            f"{len(due_remediations)}"
        )

        if (
            not due_tasks
            and not due_remediations
        ):
            print(
                "No scheduled work is due."
            )
            return 0

        failed = False

        # -------------------------------------------------------------
        # Existing recurring automation schedules
        # -------------------------------------------------------------

        for schedule in due_tasks:
            task_id = schedule[
                "task_id"
            ]

            latest_only = tiered and task_id in {"technitium_dns", "technitium_capacity"}
            if not latest_only:
                print()
                print(f"=== RUNNING {task_id} ===")

            maintenance_window = (
                maintenance_windows.blocking_window(
                    task_id=task_id,
                    now=remediation_now,
                )
            )

            if maintenance_window is not None:
                print(
                    "BLOCKED_BY_MAINTENANCE_WINDOW"
                )

                print(
                    "Window     : "
                    f"{maintenance_window['name']}"
                )

                print(
                    "Reason     : "
                    f"{maintenance_window['reason']}"
                )

                print(
                    "Ends       : "
                    f"{maintenance_window['ends_at']}"
                )

                continue

            dispatch_completed = False
            recording_attempted = False

            try:
                result = dispatcher.dispatch(
                    task_id
                )
                dispatch_completed = True

                task_result = result.get(
                    "result",
                    {},
                )

                if (
                    isinstance(
                        task_result,
                        dict,
                    )
                    and task_result.get(
                        "success",
                        True,
                    ) is False
                ):
                    failed = True

                    print(
                        "Automation task failed."
                    )

                    print(
                        f"Task       : "
                        f"{result['task']}"
                    )

                    print(
                        f"Executed   : "
                        f"{result['executed_at']}"
                    )

                    print(
                        "Error      : "
                        f"{task_result.get(
                            'error',
                            'Unknown error',
                        )}",
                        file=sys.stderr,
                    )

                    recording_attempted = True
                    scheduler.record_run(
                        task_id
                    )

                    continue

                recording_attempted = True
                scheduler.record_run(
                    task_id
                )

                if latest_only:
                    continue

                print(
                    "Automation task completed "
                    "successfully."
                )

                print(
                    f"Task       : "
                    f"{result['task']}"
                )

                print(
                    f"Executed   : "
                    f"{result['executed_at']}"
                )

            except (AutomationAlreadyRunningError, InventoryBusyError) as exc:
                print(f"Automation task deferred: {task_id}: {exc}")
                continue

            except Exception as exc:
                failed = True

                print(
                    "Automation task failed: "
                    f"{exc}",
                    file=sys.stderr,
                )

                if recording_attempted:
                    continue

                if not dispatch_completed:
                    try:
                        scheduler.record_run(
                            task_id
                        )
                    except Exception as record_error:
                        print(
                            "Failed to record scheduled attempt: "
                            f"{record_error}",
                            file=sys.stderr,
                        )

        # -------------------------------------------------------------
        # Phase 13.3 one-time approved remediation schedules
        # -------------------------------------------------------------

        for schedule in due_remediations:
            schedule_id = schedule[
                "id"
            ]

            approval_id = schedule[
                "approval_id"
            ]

            print()

            print(
                "=== RUNNING REMEDIATION "
                f"SCHEDULE {schedule_id} ==="
            )

            print(
                f"Approval   : {approval_id}"
            )

            print(
                "Scheduled  : "
                f"{schedule['scheduled_for']}"
            )

            approval = (
                remediation_scheduling.approvals.find(
                    approval_id
                )
            )

            remediation_task_id = (
                approval["task_id"]
                if approval is not None
                else None
            )

            maintenance_window = (
                maintenance_windows.blocking_window(
                    task_id=remediation_task_id,
                    now=remediation_now,
                )
            )

            if maintenance_window is not None:
                print(
                    "BLOCKED_BY_MAINTENANCE_WINDOW"
                )

                print(
                    "Task       : "
                    f"{remediation_task_id or 'GLOBAL'}"
                )

                print(
                    "Window     : "
                    f"{maintenance_window['name']}"
                )

                print(
                    "Reason     : "
                    f"{maintenance_window['reason']}"
                )

                print(
                    "Ends       : "
                    f"{maintenance_window['ends_at']}"
                )

                continue

            try:
                result = (
                    remediation_scheduling.execute_due(
                        schedule_id=schedule_id,
                        now=remediation_now,
                    )
                )

                if result is None:
                    print(
                        "Remediation schedule was not "
                        "claimable; skipping."
                    )
                    continue

                print(
                    f"Status     : "
                    f"{result['status']}"
                )

                if result[
                    "status"
                ] == "FAILED":
                    failed = True

                    print(
                        "Error      : "
                        f"{result.get(
                            'error',
                            'Unknown error',
                        )}",
                        file=sys.stderr,
                    )

                    continue

                if result[
                    "status"
                ] == "COMPLETED":
                    print(
                        "Remediation completed "
                        "successfully."
                    )

                    if result.get(
                        "audit_id"
                    ) is not None:
                        print(
                            "Audit      : "
                            f"{result['audit_id']}"
                        )

            except Exception as exc:
                failed = True

                print(
                    "Remediation schedule failed: "
                    f"{exc}",
                    file=sys.stderr,
                )

        if failed:
            return 1

        print()

        print(
            "Scheduler run completed "
            "successfully."
        )

        return 0

    finally:
        PostgreSQLDatabase.close_pools()
