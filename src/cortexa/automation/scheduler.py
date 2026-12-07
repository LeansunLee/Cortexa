"""In-process schedule sweeper; claims rows atomically so restarts cannot double-dispatch."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from cortexa.automation import service
from cortexa.automation.models import Automation
from cortexa.automation.schedule import Schedule, advance_interval, next_occurrence
from cortexa.db.engine import async_session_factory

log = logging.getLogger(__name__)


def enabled() -> bool:
    """Disable the sweep on a local/dev process that shares the production database."""
    return os.environ.get("AUTOMATION_ENABLED", "1").strip().lower() not in ("0", "false", "no")


def scan_interval() -> int:
    try:
        return max(5, int(os.environ.get("AUTOMATION_SCAN_INTERVAL", "30")))
    except ValueError:
        return 30


def catchup_minutes() -> int:
    try:
        return max(0, int(os.environ.get("AUTOMATION_CATCHUP_MINUTES", "30")))
    except ValueError:
        return 30


@dataclass(frozen=True)
class Due:
    id: uuid.UUID
    workspace_id: uuid.UUID
    due_at: datetime
    schedule: Schedule


async def due_rows(now: datetime) -> list[Due]:
    async with async_session_factory() as db:
        rows = (
            await db.execute(
                select(
                    Automation.id,
                    Automation.workspace_id,
                    Automation.next_run_at,
                    Automation.schedule_kind,
                    Automation.schedule_time,
                    Automation.weekdays,
                    Automation.day_of_month,
                    Automation.interval_minutes,
                    Automation.timezone,
                )
                .where(
                    Automation.enabled.is_(True),
                    Automation.next_run_at.is_not(None),
                    Automation.next_run_at <= now,
                )
                .order_by(Automation.next_run_at)
                .limit(50)
            )
        ).all()
    return [
        Due(
            id=row.id,
            workspace_id=row.workspace_id,
            due_at=row.next_run_at,
            schedule=Schedule(
                kind=row.schedule_kind,
                timezone=row.timezone,
                time=row.schedule_time,
                weekdays=tuple(row.weekdays or ()),
                day_of_month=row.day_of_month,
                interval_minutes=row.interval_minutes,
            ),
        )
        for row in rows
    ]


def following(schedule: Schedule, due: datetime, now: datetime) -> datetime:
    if schedule.kind == "interval":
        return advance_interval(due, schedule.interval_minutes or 1, now)
    return next_occurrence(schedule, now)


async def claim(automation_id: uuid.UUID, due: datetime, following_at: datetime, now: datetime) -> bool:
    async with async_session_factory() as db:
        result = await db.execute(
            update(Automation)
            .where(
                Automation.id == automation_id,
                Automation.enabled.is_(True),
                Automation.next_run_at == due,
            )
            .values(next_run_at=following_at, last_run_at=now)
        )
        await db.commit()
        return result.rowcount == 1


async def sweep_once() -> int:
    now = datetime.now(timezone.utc)
    fired = 0
    for row in await due_rows(now):
        try:
            following_at = following(row.schedule, row.due_at, now)
        except ValueError:
            log.warning("automation %s has an invalid schedule; skipped", row.id, exc_info=True)
            continue
        if not await claim(row.id, row.due_at, following_at, now):
            continue
        if now - row.due_at > timedelta(minutes=catchup_minutes()):
            await service.record_skipped(row.id, row.workspace_id, row.due_at, now)
            continue
        await service.run_automation(row.id, "schedule", row.due_at)
        fired += 1
    return fired


async def run() -> None:
    log.info("automation scheduler started (interval=%ss)", scan_interval())
    while True:
        try:
            await sweep_once()
        except Exception:
            log.warning("automation sweep failed", exc_info=True)
        await asyncio.sleep(scan_interval())