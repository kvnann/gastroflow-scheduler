"""Pydantic mirror of the ``schedule.generate`` / ``schedule.result`` job contract.

The authoritative definition is the JSON Schema published with ``@kvnann/gastroflow-contracts``
(version pinned in ``pyproject.toml``). ``tests/test_contract.py`` compares both. JSON Schema cannot
express the refinements enforced by the validators below; they follow the package README.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

QUEUE_GENERATE = "schedule.generate"
QUEUE_RESULT = "schedule.result"
JOB_RESULT = "result"
CONTRACT_VERSION = 1

_MAX_SAFE_INTEGER = 9007199254740991
_MAX_PERIOD_DAYS = 42
_DAYS_PER_WEEK = 7
_MONDAY = 0
_SUNDAY = 6

Uuid = Annotated[
    str,
    Field(
        pattern=(
            r"^([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}"
            r"-[0-9a-fA-F]{12}|00000000-0000-0000-0000-000000000000"
            r"|ffffffff-ffff-ffff-ffff-ffffffffffff)$"
        )
    ),
]
IsoDate = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
IsoMonth = Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
ClockTime = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]


def _known_zone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        msg = f"unknown time zone {name}"
        raise ValueError(msg) from error
    return name


Timezone = Annotated[
    str,
    Field(pattern=r"^(UTC|[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){1,2})$"),
    AfterValidator(_known_zone),
]
Minutes = Annotated[int, Field(strict=True, ge=0, le=_MAX_SAFE_INTEGER)]
Count = Annotated[int, Field(strict=True, ge=0, le=_MAX_SAFE_INTEGER)]

EmploymentType = Literal["full_time", "part_time", "minijob", "werkstudent", "apprentice", "other"]
ResultStatus = Literal["optimal", "feasible", "no_solution", "error"]


class _InputModel(BaseModel):
    """Base of request models: camelCase on the wire, unknown keys ignored."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        frozen=True,
        extra="ignore",
    )


class _OutputModel(_InputModel):
    """Base of result models: unknown keys are refused."""

    model_config = ConfigDict(extra="forbid")


class BreakStep(_InputModel):
    """Minimum break for shifts longer than ``after_minutes``."""

    after_minutes: Minutes
    min_break: Minutes


class AdultRestMinutes(_InputModel):
    """Bounds and default of the daily rest period for adults."""

    min: Minutes
    max: Minutes
    default: Minutes


class AdultRules(_InputModel):
    """Labor rules for adults."""

    max_daily_minutes: Minutes
    breaks: Annotated[list[BreakStep], Field(max_length=10)]
    rest_minutes: AdultRestMinutes
    soft_weekly_minutes: Minutes
    free_sundays_per_year: Annotated[int, Field(strict=True, ge=0, le=53)]


class MinorWindow(_InputModel):
    """Allowed working hours of minors, as minutes since midnight."""

    start_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)]
    end_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)]
    relaxed_from_age: Annotated[int, Field(strict=True, ge=1, le=30)]
    relaxed_end_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)]


class MinorRules(_InputModel):
    """Labor rules for minors."""

    max_daily_minutes: Minutes
    max_weekly_minutes: Minutes
    max_days_per_week: Annotated[int, Field(strict=True, ge=1, le=7)]
    rest_minutes: Minutes
    breaks: Annotated[list[BreakStep], Field(max_length=10)]
    window: MinorWindow


class LaborRuleSet(_InputModel):
    """Country rule set the solver applies (the backend sends the one valid for the period)."""

    id: Annotated[str, Field(min_length=1, max_length=40)]
    country: Annotated[str, Field(min_length=2, max_length=2)]
    valid_from: IsoDate
    adult_from_age: Annotated[int, Field(strict=True, ge=1, le=30)]
    adult: AdultRules
    minor: MinorRules


class TimeRange(_InputModel):
    """Wall-clock range; an end at or before the start ends on the next day."""

    start_time: ClockTime
    end_time: ClockTime


class Period(_InputModel):
    """Planning period: whole Monday-to-Sunday weeks, one to six of them."""

    from_: IsoDate = Field(alias="from")
    to: IsoDate

    @model_validator(mode="after")
    def _whole_weeks(self) -> Self:
        start = date.fromisoformat(self.from_)
        end = date.fromisoformat(self.to)
        if start.weekday() != _MONDAY:
            msg = "from must be a Monday"
            raise ValueError(msg)
        if end.weekday() != _SUNDAY:
            msg = "to must be a Sunday"
            raise ValueError(msg)
        days = (end - start).days + 1
        if not _DAYS_PER_WEEK <= days <= _MAX_PERIOD_DAYS:
            msg = f"the period spans 1 to {_MAX_PERIOD_DAYS // _DAYS_PER_WEEK} weeks"
            raise ValueError(msg)
        return self

    def dates(self) -> list[str]:
        """List every ISO date of the period in ascending order.

        Returns:
            The dates from Monday to Sunday of the last week.
        """
        start = date.fromisoformat(self.from_)
        days = (date.fromisoformat(self.to) - start).days + 1
        return [(start + timedelta(days=offset)).isoformat() for offset in range(days)]


class StoreSettings(_InputModel):
    """Shift length and rest limits configured for the store."""

    min_shift_minutes: Minutes
    max_shift_minutes: Minutes
    rest_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)]


class DemandWindow(_InputModel):
    """Headcount the store needs between two wall-clock times."""

    start_time: ClockTime
    end_time: ClockTime
    headcount: Annotated[int, Field(strict=True, ge=1, le=50)]


class DemandDay(_InputModel):
    """Staffing demand of one date; no windows means no demand."""

    date: IsoDate
    windows: Annotated[list[DemandWindow], Field(max_length=24)]


class OpenShiftIn(_InputModel):
    """Open shift that already exists and counts as unassigned coverage."""

    date: IsoDate
    start_time: ClockTime
    end_time: ClockTime
    planned_break_minutes: Annotated[int, Field(strict=True, ge=0, le=240)]


class WeekBudget(_InputModel):
    """Minutes generated shifts may still use in one ISO week (net of breaks)."""

    week_start: IsoDate
    target_minutes: Minutes
    max_minutes: Minutes | None


class MonthBudget(_InputModel):
    """Minutes generated shifts may still use in one calendar month."""

    month: IsoMonth
    max_minutes: Minutes | None


class AvailabilityDay(_InputModel):
    """Ranges a worker can work on one date; a date without an entry means unavailable."""

    date: IsoDate
    ranges: Annotated[list[TimeRange], Field(min_length=1, max_length=3)]


class FixedShift(_InputModel):
    """Existing shift of the worker, possibly in another store."""

    id: Uuid
    store_id: Uuid
    date: IsoDate
    start_time: ClockTime
    end_time: ClockTime
    planned_break_minutes: Annotated[int, Field(strict=True, ge=0, le=240)]
    time_zone: Timezone
    rest_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)]


class PreviousShift(_InputModel):
    """Shift of the previous plan, used to keep the new plan stable."""

    date: IsoDate
    start_time: ClockTime
    end_time: ClockTime


class Worker(_InputModel):
    """Member who can be scheduled, with budgets and availability."""

    member_id: Uuid
    adult_from: IsoDate | None
    relaxed_from: IsoDate | None
    employment_type: EmploymentType
    weeks: Annotated[list[WeekBudget], Field(max_length=6)]
    months: Annotated[list[MonthBudget], Field(max_length=3)]
    availability: Annotated[list[AvailabilityDay], Field(max_length=_MAX_PERIOD_DAYS)]
    fixed_shifts: Annotated[list[FixedShift], Field(max_length=300)]
    previous_shifts: Annotated[list[PreviousShift], Field(max_length=50)]


class SolveOptions(_InputModel):
    """Solver limits chosen by the backend."""

    time_limit_seconds: Annotated[int, Field(strict=True, ge=5, le=60)]
    # OR-Tools takes a 32-bit seed.
    random_seed: Annotated[int, Field(strict=True, ge=0, le=2147483647)]


class ScheduleRequest(_InputModel):
    """Payload of a ``schedule.generate`` job."""

    schema_version: Literal[1]
    run_id: Uuid
    business_id: Uuid
    store_id: Uuid
    timezone: Timezone
    period: Period
    slot_minutes: Literal[15]
    rules: LaborRuleSet
    store: StoreSettings
    demand: Annotated[list[DemandDay], Field(max_length=_MAX_PERIOD_DAYS)]
    existing_open_shifts: Annotated[list[OpenShiftIn], Field(max_length=2000)]
    workers: Annotated[list[Worker], Field(max_length=200)]
    options: SolveOptions

    @model_validator(mode="after")
    def _demand_and_months_cover_the_period(self) -> Self:
        dates = self.period.dates()
        if [day.date for day in self.demand] != dates:
            msg = "demand needs exactly one entry per date of the period, in ascending order"
            raise ValueError(msg)
        months = sorted({day[:7] for day in dates})
        for worker in self.workers:
            listed = {budget.month for budget in worker.months}
            missing = [month for month in months if month not in listed]
            if missing:
                msg = f"months must list every month of the period, missing {', '.join(missing)}"
                raise ValueError(msg)
        return self


class ResultShift(_OutputModel):
    """Generated shift; ``assignee_member_id`` is ``None`` for an open shift."""

    date: IsoDate
    start_time: ClockTime
    end_time: ClockTime
    planned_break_minutes: Minutes
    assignee_member_id: Uuid | None


class UnfilledSlot(_OutputModel):
    """Demand left uncovered before open shifts were added."""

    date: IsoDate
    start_time: ClockTime
    end_time: ClockTime
    missing: Annotated[int, Field(strict=True, ge=1, le=_MAX_SAFE_INTEGER)]


class WorkerSummary(_OutputModel):
    """Planned versus target net minutes of one worker."""

    member_id: Uuid
    planned_minutes: Minutes
    target_minutes: Minutes


class Summary(_OutputModel):
    """Coverage metrics of a plan."""

    demand_minutes: Minutes
    covered_minutes: Minutes
    coverage_permille: Annotated[int, Field(strict=True, ge=0, le=1000)]
    unfilled: Annotated[list[UnfilledSlot], Field(max_length=1000)]
    workers: list[WorkerSummary]


class Legality(_OutputModel):
    """Outcome of the solver's own legality re-check."""

    checked_shift_count: Count
    dropped_assignments: Count


class ResultError(_OutputModel):
    """Why a run produced no plan."""

    code: Literal["INVALID_REQUEST", "UNSUPPORTED_VERSION", "SOLVER_ERROR"]
    message: Annotated[str, Field(max_length=500)]


class ScheduleResult(_OutputModel):
    """Payload of a ``schedule.result`` job."""

    schema_version: Literal[1]
    run_id: Uuid
    business_id: Uuid
    store_id: Uuid
    status: ResultStatus
    error: ResultError | None
    solve_seconds: Annotated[float, Field(ge=0)]
    shifts: Annotated[list[ResultShift], Field(max_length=5000)]
    summary: Summary | None
    legality: Legality

    @model_validator(mode="after")
    def _error_set_exactly_when_status_is_error(self) -> Self:
        if (self.status == "error") != (self.error is not None):
            msg = 'error must be set exactly when status is "error"'
            raise ValueError(msg)
        return self


class ScheduleProgress(_OutputModel):
    """Progress message published on the generate job."""

    run_id: Uuid
    business_id: Uuid
    store_id: Uuid
    phase: Literal["preparing", "solving", "checking"]
    percent: Annotated[int, Field(strict=True, ge=0, le=100)]


class JobReturn(_OutputModel):
    """Return value of a completed ``schedule.generate`` job."""

    run_id: Uuid
    status: ResultStatus
