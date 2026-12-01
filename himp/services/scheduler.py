"""
Scheduler Service.

Provides HIMP automation schedule configuration,
validation, and due-task evaluation.
"""

from datetime import UTC, datetime, timedelta

from himp.database.automation_executions import (
    AutomationExecutionRepository,
)
from himp.database.scheduler import SchedulerRepository


class SchedulerService:
    """
    Provides scheduler configuration and execution
    decision operations.
    """

    INTERVALS = {"every_5_minutes": 5, "every_30_minutes": 30, "every_4_hours": 240}
    FREQUENCIES = {
        *INTERVALS,
        "manual",
        "hourly",
        "daily",
        "weekly",
        "monthly",
    }

    def __init__(self):
        self.repository = SchedulerRepository()
        self.execution_repository = (
            AutomationExecutionRepository()
        )

    def all(self):
        return self.repository.all()

    def find(
        self,
        task_id,
    ):
        schedule = self.repository.find(
            task_id
        )

        if schedule is None:
            raise ValueError(
                f"Automation task does not exist: {task_id}"
            )

        return schedule

    def update(
        self,
        task_id,
        enabled,
        frequency,
        schedule_time=None,
        day_of_week=None,
        day_of_month=None,
    ):
        self.find(task_id)

        self._validate_frequency(
            frequency
        )

        self._validate_time(
            frequency,
            schedule_time,
        )

        self._validate_day(
            frequency,
            day_of_week,
        )

        self._validate_day_of_month(
            frequency,
            day_of_month,
        )

        return self.repository.update(
            task_id=task_id,
            enabled=enabled,
            frequency=frequency,
            schedule_time=schedule_time,
            day_of_week=day_of_week,
            day_of_month=day_of_month,
        )

    def record_run(
        self,
        task_id,
    ):
        self.find(task_id)

        return self.repository.record_run(
            task_id
        )

    def execution_status(
        self,
        task_id,
    ):
        schedule = self.find(
            task_id
        )

        next_run = self.next_run(
            schedule
        )

        execution = self.execution_repository.latest(
            task_id
        )

        status = {
            "task_id": task_id,
            "schedule": dict(schedule),
            "next_run": (
                next_run.isoformat()
                if next_run is not None
                else None
            ),
            "last_execution": execution,
        }

        if execution is None:
            status.update(
                {
                    "last_execution_success": None,
                    "last_execution_at": None,
                    "last_execution_elapsed": None,
                    "last_execution_error": None,
                    "last_execution_return_code": None,
                }
            )

            return status

        result = execution.get(
            "result",
            {}
        )

        error = None
        return_code = None

        if isinstance(result, dict):
            nested_result = result.get(
                "result",
                {}
            )

            if isinstance(nested_result, dict):
                error = nested_result.get(
                    "error"
                )
                return_code = nested_result.get(
                    "return_code"
                )

                if (
                    error is None
                    and not execution["success"]
                ):
                    error = nested_result.get(
                        "stderr"
                    )

        status.update(
            {
                "last_execution_success": bool(
                    execution["success"]
                ),
                "last_execution_at": execution[
                    "executed_at"
                ],
                "last_execution_elapsed": execution[
                    "elapsed"
                ],
                "last_execution_error": error,
                "last_execution_return_code": return_code,
            }
        )

        return status

    def _localize_last_run(
        self,
        last_run,
    ):
        if last_run is None:
            return None

        if isinstance(last_run, str):
            try:
                last_run = datetime.fromisoformat(
                    last_run
                )
            except ValueError:
                return None

        if last_run.tzinfo is None:
            from datetime import UTC

            last_run = last_run.replace(
                tzinfo=UTC,
            )

        return last_run.astimezone().replace(
            tzinfo=None,
        )

    def _interval_deadline(self, schedule):
        last_run = schedule["last_run"]
        if isinstance(last_run, str):
            try:
                last_run = datetime.fromisoformat(last_run)
            except ValueError:
                return None
        if last_run is None:
            return None
        if last_run.tzinfo is None:
            last_run = last_run.replace(tzinfo=UTC)
        return last_run.astimezone(UTC) + timedelta(minutes=self.INTERVALS[schedule["frequency"]])

    def due(
        self,
        schedule,
        now=None,
    ):
        if not schedule["enabled"]:
            return False

        frequency = schedule["frequency"]

        if frequency == "manual":
            return False

        if now is None:
            now = datetime.now()

        if frequency in self.INTERVALS:
            deadline = self._interval_deadline(schedule)
            return deadline is None or deadline <= now.astimezone(UTC)

        schedule_time = schedule["schedule_time"]

        if schedule_time is None:
            return False

        hour, minute = (
            int(value)
            for value in schedule_time.split(":")
        )

        if frequency == "hourly":
            occurrence = now.replace(
                minute=minute,
                second=0,
                microsecond=0,
            )

        elif frequency == "daily":
            occurrence = now.replace(
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )

        elif frequency == "weekly":
            sunday_based_weekday = (
                now.weekday() + 1
            ) % 7

            days_since_schedule = (
                sunday_based_weekday
                - schedule["day_of_week"]
            ) % 7

            occurrence = now.replace(
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )


            occurrence = occurrence - timedelta(
                days=days_since_schedule,
            )

        elif frequency == "monthly":
            from calendar import monthrange

            day = schedule["day_of_month"]

            if day is None:
                return False

            if day > monthrange(
                now.year,
                now.month,
            )[1]:
                return False

            occurrence = now.replace(
                day=day,
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )

        else:
            return False

        if occurrence > now:
            return False

        last_run = self._localize_last_run(
            schedule["last_run"]
        )

        if last_run is None:
            return True

        if frequency == "hourly":
            last_occurrence = last_run.replace(
                minute=minute,
                second=0,
                microsecond=0,
            )

        elif frequency == "daily":
            last_occurrence = last_run.replace(
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )

        elif frequency == "weekly":
            last_occurrence = last_run.replace(
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )

            last_sunday_based_weekday = (
                last_run.weekday() + 1
            ) % 7

            days_since_schedule = (
                last_sunday_based_weekday
                - schedule["day_of_week"]
            ) % 7


            last_occurrence = (
                last_occurrence
                - timedelta(
                    days=days_since_schedule,
                )
            )

        elif frequency == "monthly":
            last_occurrence = last_run.replace(
                day=1,
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )

            from calendar import monthrange

            if schedule["day_of_month"] <= monthrange(
                last_run.year,
                last_run.month,
            )[1]:
                last_occurrence = last_occurrence.replace(
                    day=schedule["day_of_month"],
                )
            else:
                last_occurrence = None

        else:
            return False

        if last_occurrence is None:
            return True

        return last_occurrence < occurrence

    def next_run(
        self,
        schedule,
        now=None,
    ):
        if not schedule["enabled"]:
            return None

        frequency = schedule["frequency"]

        if frequency == "manual":
            return None

        if now is None:
            now = datetime.now()

        if frequency in self.INTERVALS:
            deadline = self._interval_deadline(schedule) or now
            return deadline.astimezone().replace(tzinfo=None)

        schedule_time = schedule["schedule_time"]

        if schedule_time is None:
            return None

        hour, minute = (
            int(value)
            for value in schedule_time.split(":")
        )

        if frequency == "hourly":
            candidate = now.replace(
                minute=minute,
                second=0,
                microsecond=0,
            )

            if candidate <= now:
                candidate = candidate.replace(
                    hour=(candidate.hour + 1) % 24,
                )

                if candidate.hour == 0:

                    candidate = candidate + timedelta(
                        days=1,
                    )

            return candidate

        if frequency == "daily":
            candidate = now.replace(
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )

            if candidate <= now:

                candidate = candidate + timedelta(
                    days=1,
                )

            return candidate

        if frequency == "weekly":
            sunday_based_weekday = (
                now.weekday() + 1
            ) % 7

            days_ahead = (
                schedule["day_of_week"]
                - sunday_based_weekday
            ) % 7

            candidate = now.replace(
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )


            candidate = candidate + timedelta(
                days=days_ahead,
            )

            if candidate <= now:
                candidate = candidate + timedelta(
                    days=7,
                )

            return candidate

        if frequency == "monthly":
            from calendar import monthrange

            day = schedule["day_of_month"]

            if day is None:
                return None

            year = now.year
            month = now.month

            while True:
                last_day = monthrange(
                    year,
                    month,
                )[1]

                if day <= last_day:
                    candidate = now.replace(
                        year=year,
                        month=month,
                        day=day,
                        hour=hour,
                        minute=minute,
                        second=0,
                        microsecond=0,
                    )

                    if candidate > now:
                        return candidate

                if month == 12:
                    year += 1
                    month = 1
                else:
                    month += 1

        return None

    def due_tasks(
        self,
        now=None,
    ):
        if now is None:
            now = datetime.now()

        return [
            schedule
            for schedule in self.all()
            if self.due(
                schedule,
                now,
            )
        ]

    def _validate_frequency(
        self,
        frequency,
    ):
        if frequency not in self.FREQUENCIES:
            raise ValueError(
                "Invalid schedule frequency: "
                f"{frequency}"
            )

    def _validate_time(
        self,
        frequency,
        schedule_time,
    ):
        if frequency == "manual" or frequency in self.INTERVALS:
            if schedule_time is not None:
                raise ValueError(
                    "Manual and interval schedules cannot specify a time"
                )

            return

        if schedule_time is None:
            raise ValueError(
                f"{frequency.capitalize()} schedules require a time"
            )

        try:
            datetime.strptime(
                schedule_time,
                "%H:%M",
            )
        except ValueError as exc:
            raise ValueError(
                "Schedule time must use HH:MM format"
            ) from exc

    def _validate_day(
        self,
        frequency,
        day_of_week,
    ):
        if frequency != "weekly":
            if day_of_week is not None:
                raise ValueError(
                    "Day of week is only valid for weekly schedules"
                )

            return

        if day_of_week is None:
            raise ValueError(
                "Weekly schedules require a day of week"
            )

        if not isinstance(
            day_of_week,
            int,
        ):
            raise ValueError(
                "Day of week must be an integer from 0 to 6"
            )

        if day_of_week < 0 or day_of_week > 6:
            raise ValueError(
                "Day of week must be an integer from 0 to 6"
            )


    def _validate_day_of_month(
        self,
        frequency,
        day_of_month,
    ):
        if frequency != "monthly":
            if day_of_month is not None:
                raise ValueError(
                    "Day of month is only valid for monthly schedules"
                )

            return

        if day_of_month is None:
            raise ValueError(
                "Monthly schedules require a day of month"
            )

        if not isinstance(
            day_of_month,
            int,
        ):
            raise ValueError(
                "Day of month must be an integer from 1 to 31"
            )

        if day_of_month < 1 or day_of_month > 31:
            raise ValueError(
                "Day of month must be an integer from 1 to 31"
            )
