"""Automation CRUD, work dispatch and run bookkeeping."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cortexa.automation.models import Automation, AutomationRun
from cortexa.automation.schedule import WEEKDAY_LABELS, Schedule, next_occurrence, preview
from cortexa.automation.schemas import AutomationInput, WorkTemplateInput
from cortexa.db.engine import async_session_factory
from cortexa.organization import service as organization
from cortexa.security.access import current_actor, hydrate_actor
from cortexa.security.models import User
from cortexa.work import service as work
from cortexa.work.schemas import WorkInput

log = logging.getLogger(__name__)
PERMANENT = {400, 403, 404, 409, 422}


def actor():
    return work.actor()


def visibility(a):
    scope = Automation.workspace_id == a.workspace_id
    if a.has("workspace.manage"):
        return scope
    return and_(scope, Automation.owner_user_id == a.user_id)


def can_manage(a, row) -> bool:
    return row.owner_user_id == a.user_id or a.has("workspace.manage")


async def get(db: AsyncSession, ident: uuid.UUID, lock: bool = False) -> Automation:
    query = select(Automation).where(Automation.id == ident, visibility(actor()))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(query)
    if row is None:
        raise HTTPException(404, "自动化规则不存在或无权访问")
    return row


def schedule_of(row: Automation) -> Schedule:
    return Schedule(
        kind=row.schedule_kind,
        timezone=row.timezone,
        time=row.schedule_time,
        weekdays=tuple(row.weekdays or ()),
        day_of_month=row.day_of_month,
        interval_minutes=row.interval_minutes,
    )


def next_runs(row: Automation, count: int = 3, after: datetime | None = None) -> list[datetime]:
    if not row.enabled:
        return []
    try:
        return preview(schedule_of(row), after or datetime.now(timezone.utc), count)
    except ValueError:
        return []


def output(row: Automation, owner_name: str | None = None) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "enabled": row.enabled,
        "schedule_kind": row.schedule_kind,
        "schedule_time": row.schedule_time,
        "weekdays": list(row.weekdays or []),
        "day_of_month": row.day_of_month,
        "interval_minutes": row.interval_minutes,
        "timezone": row.timezone,
        "work_template": row.work_template,
        "next_run_at": row.next_run_at,
        "next_runs": next_runs(row),
        "last_run_at": row.last_run_at,
        "last_status": row.last_status,
        "last_error": row.last_error,
        "owner_user_id": row.owner_user_id,
        "owner_name": owner_name,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def validate_template(db: AsyncSession, template: WorkTemplateInput) -> None:
    if template.assignee_id:
        await work.member(db, template.assignee_id)
    else:
        members, invalid, _ = await organization.expand_unit_members(db, template.unit_ids)
        if invalid:
            names = "、".join(item["name"] for item in invalid)
            raise HTTPException(422, f"部门已停用或不存在：{names}")
        if not members:
            raise HTTPException(422, "所选部门（含下级）没有有效成员")
    if template.reviewer_mode == "user" and template.reviewer_id:
        await work.member(db, template.reviewer_id)
    if template.project_id:
        from cortexa.projects.service import get as project_get

        await project_get(db, template.project_id, active=True, lock=True)


async def save(db: AsyncSession, payload: AutomationInput, row: Automation | None = None) -> Automation:
    a = actor()
    await validate_template(db, payload.work_template)
    data = payload.normalized()
    if row is None:
        row = Automation(workspace_id=a.workspace_id, owner_user_id=a.user_id, **data)
        db.add(row)
    else:
        if not can_manage(a, row):
            raise HTTPException(403, "仅创建人或空间管理员可修改")
        for key, value in data.items():
            setattr(row, key, value)
    now = datetime.now(timezone.utc)
    row.updated_at = now
    row.next_run_at = next_occurrence(schedule_of(row), now) if row.enabled else None
    await db.flush()
    return row


def _render(text: str, when: datetime, tz: str) -> str:
    local = when.astimezone(ZoneInfo(tz))
    values = {
        "{date}": local.strftime("%Y-%m-%d"),
        "{datetime}": local.strftime("%Y-%m-%d %H:%M"),
        "{weekday}": WEEKDAY_LABELS[local.isoweekday()],
    }
    for token, replacement in values.items():
        text = text.replace(token, replacement)
    return text


async def _dispatch(db: AsyncSession, row: Automation, when: datetime):
    """Create one work per resolved target; invalid targets are reported as skipped."""
    template = WorkTemplateInput.model_validate(row.work_template)
    reviewer = None
    if template.reviewer_mode == "user":
        reviewer = template.reviewer_id or row.owner_user_id
        if template.reviewer_id:
            await work.member(db, template.reviewer_id)
    if template.project_id:
        from cortexa.projects.service import get as project_get

        await project_get(db, template.project_id, active=True, lock=True)
    skipped: list[dict] = []
    if template.assignee_id:
        try:
            await work.member(db, template.assignee_id)
            members = [{"user_id": template.assignee_id}]
        except HTTPException as exc:
            name = await db.scalar(select(User.display_name).where(User.id == template.assignee_id))
            members = []
            skipped.append({"name": name or "指定成员", "reason": str(exc.detail)})
    else:
        members, invalid, skipped_members = await organization.expand_unit_members(db, template.unit_ids)
        skipped.extend({"name": f"部门「{item['name']}」", "reason": "已停用或不存在"} for item in invalid)
        skipped.extend(skipped_members)
    due_at = when + timedelta(minutes=template.due_offset_minutes) if template.due_offset_minutes else None
    title = _render(template.title, when, row.timezone)[:200]
    works = []
    for member in members:
        payload = WorkInput(
            project_id=template.project_id,
            title=title,
            goal=_render(template.goal, when, row.timezone),
            description=_render(template.description, when, row.timezone),
            deliverable_requirement=_render(template.deliverable_requirement, when, row.timezone),
            assignee_type="human",
            assignee_id=member["user_id"],
            reviewer_mode=template.reviewer_mode,
            reviewer_id=reviewer,
            priority=template.priority,
            due_at=due_at,
        )
        works.append(
            await work.create(
                db,
                payload,
                source={
                    "source_type": "automation",
                    "source_id": row.id,
                    "source_label": f"自动化：{row.name}",
                    "source_excerpt": payload.title[:1000],
                },
            )
        )
    return works, skipped


async def _record_failure(
    automation_id: uuid.UUID, trigger_kind: str, scheduled_for: datetime, message: str, pause: bool
) -> None:
    message = message[:2000]
    async with async_session_factory() as db:
        row = await db.get(Automation, automation_id)
        if row is None:
            return
        now = datetime.now(timezone.utc)
        db.add(
            AutomationRun(
                workspace_id=row.workspace_id,
                automation_id=row.id,
                trigger_kind=trigger_kind,
                scheduled_for=scheduled_for,
                started_at=now,
                finished_at=now,
                status="failed",
                error=message,
            )
        )
        row.last_run_at = now
        row.last_status = "paused" if pause else "failed"
        row.last_error = message
        if pause:
            row.enabled = False
            row.next_run_at = None
        await db.commit()


async def run_automation(
    automation_id: uuid.UUID, trigger_kind: str, scheduled_for: datetime
) -> dict:
    """Dispatch once under the owner's identity; never raises to the caller."""
    now = datetime.now(timezone.utc)
    async with async_session_factory() as db:
        row = await db.get(Automation, automation_id)
        if row is None:
            return {"status": "missing", "error": "自动化规则不存在"}
        user = await db.get(User, row.owner_user_id)
        workspace_id = row.workspace_id
    if user is None or user.status != "active":
        await _record_failure(automation_id, trigger_kind, scheduled_for, "规则创建人账号已停用或不存在", True)
        return {"status": "failed", "error": "规则创建人账号已停用或不存在", "paused": True}
    owner = await hydrate_actor(user)
    if workspace_id not in owner.memberships:
        await _record_failure(automation_id, trigger_kind, scheduled_for, "规则创建人已不在该工作空间", True)
        return {"status": "failed", "error": "规则创建人已不在该工作空间", "paused": True}
    owner.workspace_id = workspace_id
    owner.runtime = True
    token = current_actor.set(owner)
    try:
        async with async_session_factory() as db:
            row = await db.get(Automation, automation_id)
            try:
                created, skipped = await _dispatch(db, row, scheduled_for)
                if not created:
                    await db.rollback()
                    reason = "；".join(f"{item['name']}：{item['reason']}" for item in skipped)
                    message = f"没有可派发的有效对象：{reason}" if reason else "所选部门（含下级）没有有效成员"
                    await _record_failure(automation_id, trigger_kind, scheduled_for, message, False)
                    return {"status": "failed", "error": message, "skipped": skipped}
                finished = datetime.now(timezone.utc)
                for work_row in created:
                    db.add(
                        AutomationRun(
                            workspace_id=row.workspace_id,
                            automation_id=row.id,
                            trigger_kind=trigger_kind,
                            scheduled_for=scheduled_for,
                            started_at=now,
                            finished_at=finished,
                            status="success",
                            work_id=work_row.id,
                        )
                    )
                for item in skipped:
                    db.add(
                        AutomationRun(
                            workspace_id=row.workspace_id,
                            automation_id=row.id,
                            trigger_kind=trigger_kind,
                            scheduled_for=scheduled_for,
                            started_at=now,
                            finished_at=finished,
                            status="skipped",
                            error=f"已跳过 {item['name']}：{item['reason']}",
                        )
                    )
                row.last_run_at = now
                row.last_status = "success"
                if skipped:
                    names = "、".join(item["name"] for item in skipped[:3])
                    suffix = "…" if len(skipped) > 3 else ""
                    row.last_error = f"已跳过 {len(skipped)} 个无效对象：{names}{suffix}"
                else:
                    row.last_error = None
                await db.commit()
                return {"status": "success", "work_ids": [w.id for w in created], "skipped": skipped}
            except Exception:
                await db.rollback()
                raise
    except HTTPException as exc:
        message = str(exc.detail)
        pause = exc.status_code in PERMANENT
        log.warning("automation %s dispatch rejected: %s", automation_id, message)
        await _record_failure(automation_id, trigger_kind, scheduled_for, message, pause)
        return {"status": "failed", "error": message, "paused": pause}
    except Exception as exc:
        message = f"执行失败：{exc}"
        log.exception("automation %s dispatch failed", automation_id)
        await _record_failure(automation_id, trigger_kind, scheduled_for, message, False)
        return {"status": "failed", "error": message, "paused": False}
    finally:
        current_actor.reset(token)


async def record_skipped(
    automation_id: uuid.UUID, workspace_id: uuid.UUID, scheduled_for: datetime, now: datetime
) -> None:
    async with async_session_factory() as db:
        db.add(
            AutomationRun(
                workspace_id=workspace_id,
                automation_id=automation_id,
                trigger_kind="schedule",
                scheduled_for=scheduled_for,
                started_at=now,
                finished_at=now,
                status="skipped",
                error="错过执行窗口，已跳到下一次",
            )
        )
        row = await db.get(Automation, automation_id)
        if row is not None:
            row.last_status = "skipped"
            row.last_error = "错过执行窗口，已跳到下一次"
        await db.commit()