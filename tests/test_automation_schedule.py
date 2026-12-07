"""Schedule math for automation rules; no database required."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from cortexa.automation.schedule import Schedule, advance_interval, next_occurrence, preview

TZ = "Asia/Shanghai"


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def test_daily_rolls_to_next_day_and_handles_timezone():
    schedule = Schedule(kind="daily", timezone=TZ, time="09:00")
    after = datetime(2026, 12, 1, 0, 30, tzinfo=timezone.utc)  # 08:30 Beijing
    assert next_occurrence(schedule, after) == datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
    after = datetime(2026, 12, 1, 1, 30, tzinfo=timezone.utc)  # 09:30 Beijing
    assert next_occurrence(schedule, after) == datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)


def test_weekly_picks_the_next_listed_weekday():
    # 2026-12-01 is a Tuesday; rule runs Monday and Friday at 09:00 Beijing.
    schedule = Schedule(kind="weekly", timezone=TZ, time="09:00", weekdays=(1, 5))
    after = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)  # Tuesday 10:00 Beijing
    assert next_occurrence(schedule, after) == datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)
    after = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc)  # Friday 10:00
    assert next_occurrence(schedule, after) == datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc)


def test_monthly_skips_days_that_do_not_exist_only_if_out_of_range():
    schedule = Schedule(kind="monthly", timezone=TZ, time="08:00", day_of_month=28)
    after = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    assert next_occurrence(schedule, after) == datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    after = datetime(2026, 12, 28, 0, 30, tzinfo=timezone.utc)
    assert next_occurrence(schedule, after) == datetime(2027, 1, 28, 0, 0, tzinfo=timezone.utc)


def test_interval_preview_and_missed_slot_advance():
    schedule = Schedule(kind="interval", timezone=TZ, interval_minutes=90)
    start = utc(2026, 12, 1, 10, 0)
    assert preview(schedule, start, 2) == [utc(2026, 12, 1, 11, 30), utc(2026, 12, 1, 13, 0)]
    due = utc(2026, 12, 1, 10, 0)
    now = utc(2026, 12, 1, 12, 10)
    assert advance_interval(due, 90, now) == utc(2026, 12, 1, 13, 0)


def test_invalid_schedule_fields_raise():
    with pytest.raises(ValueError):
        next_occurrence(Schedule(kind="weekly", timezone=TZ, time="09:00"), utc(2026, 12, 1))
    with pytest.raises(ValueError):
        next_occurrence(Schedule(kind="daily", timezone=TZ), utc(2026, 12, 1))
    with pytest.raises(ValueError):
        next_occurrence(Schedule(kind="monthly", timezone=TZ, time="09:00"), utc(2026, 12, 1))


def test_zone_helper_matches_zoneinfo():
    assert Schedule(kind="daily", timezone=TZ, time="09:00").zone() == ZoneInfo(TZ)