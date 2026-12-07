"""Pure recurrence math for automation rules; no database or request state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

WEEKDAY_LABELS = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}
KINDS = ("daily", "weekly", "monthly", "interval")


@dataclass(frozen=True)
class Schedule:
    kind: str
    timezone: str = "Asia/Shanghai"
    time: str | None = None
    weekdays: tuple[int, ...] = ()
    day_of_month: int | None = None
    interval_minutes: int | None = None

    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def clock(self) -> time:
        if not self.time:
            raise ValueError("调度缺少时间")
        hour, minute = self.time.split(":", 1)
        return time(int(hour), int(minute))


def next_occurrence(schedule: Schedule, after: datetime) -> datetime:
    """First firing strictly after ``after``; returned in UTC."""
    zone = schedule.zone()
    local = after.astimezone(zone)
    if schedule.kind == "interval":
        if not schedule.interval_minutes or schedule.interval_minutes < 1:
            raise ValueError("调度缺少间隔")
        return (after + timedelta(minutes=schedule.interval_minutes)).astimezone(timezone.utc)
    clock = schedule.clock()
    if schedule.kind == "daily":
        candidate = datetime.combine(local.date(), clock, zone)
        if candidate <= local:
            candidate = datetime.combine(local.date() + timedelta(days=1), clock, zone)
        return candidate.astimezone(timezone.utc)
    if schedule.kind == "weekly":
        days = set(schedule.weekdays)
        if not days:
            raise ValueError("调度缺少星期")
        for offset in range(8):
            current = local.date() + timedelta(days=offset)
            if current.isoweekday() not in days:
                continue
            candidate = datetime.combine(current, clock, zone)
            if candidate > local:
                return candidate.astimezone(timezone.utc)
        raise ValueError("调度缺少可用的星期")
    if schedule.kind == "monthly":
        if not schedule.day_of_month:
            raise ValueError("调度缺少日期")
        for offset in range(25):
            month_index = local.month - 1 + offset
            year, month = local.year + month_index // 12, month_index % 12 + 1
            try:
                current = date(year, month, schedule.day_of_month)
            except ValueError:
                continue
            candidate = datetime.combine(current, clock, zone)
            if candidate > local:
                return candidate.astimezone(timezone.utc)
        raise ValueError("调度缺少可用的日期")
    raise ValueError("未知调度类型")


def preview(schedule: Schedule, after: datetime, count: int = 3) -> list[datetime]:
    result: list[datetime] = []
    cursor = after
    for _ in range(count):
        cursor = next_occurrence(schedule, cursor)
        result.append(cursor)
    return result


def advance_interval(due: datetime, minutes: int, now: datetime) -> datetime:
    """Next interval slot strictly after ``now``; skips missed slots without storms."""
    step = timedelta(minutes=minutes)
    if due > now:
        return due
    return due + step * ((now - due) // step + 1)