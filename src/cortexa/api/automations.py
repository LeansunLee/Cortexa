"""Automation API: user-owned scheduled work dispatch."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cortexa.automation import service as s
from cortexa.automation.models import Automation, AutomationRun
from cortexa.automation.schemas import AutomationInput
from cortexa.db.engine import get_db_session
from cortexa.security.models import User

router = APIRouter(prefix="/automations", tags=["automations"])


async def owner_name(db: AsyncSession, user_id: uuid.UUID) -> str | None:
    return await db.scalar(select(User.display_name).where(User.id == user_id))


@router.get("")
async def listing(
    search: str = "",
    enabled: str = "",
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
    db: AsyncSession = Depends(get_db_session),
):
    query = (
        select(Automation, User.display_name)
        .outerjoin(User, User.id == Automation.owner_user_id)
        .where(s.visibility(s.actor()))
    )
    if search:
        query = query.where(Automation.name.icontains(search[:120], autoescape=True))
    if enabled in ("true", "false"):
        query = query.where(Automation.enabled.is_(enabled == "true"))
    rows = (
        await db.execute(query.order_by(Automation.created_at.desc()).offset(offset).limit(limit))
    ).all()
    return [s.output(row, name) for row, name in rows]


@router.get("/{ident}")
async def detail(ident: uuid.UUID, db: AsyncSession = Depends(get_db_session)):
    row = await s.get(db, ident)
    return s.output(row, await owner_name(db, row.owner_user_id))


@router.post("", status_code=201)
async def create(data: AutomationInput, db: AsyncSession = Depends(get_db_session)):
    row = await s.save(db, data)
    return s.output(row, await owner_name(db, row.owner_user_id))


@router.patch("/{ident}")
async def edit(ident: uuid.UUID, data: AutomationInput, db: AsyncSession = Depends(get_db_session)):
    row = await s.get(db, ident, lock=True)
    await s.save(db, data, row)
    return s.output(row, await owner_name(db, row.owner_user_id))


@router.delete("/{ident}", status_code=204)
async def remove(ident: uuid.UUID, db: AsyncSession = Depends(get_db_session)):
    row = await s.get(db, ident, lock=True)
    if not s.can_manage(s.actor(), row):
        raise HTTPException(403, "仅创建人或空间管理员可删除")
    await db.delete(row)


@router.post("/{ident}/run")
async def run_now(ident: uuid.UUID, db: AsyncSession = Depends(get_db_session)):
    await s.get(db, ident)
    result = await s.run_automation(ident, "manual", datetime.now(timezone.utc))
    if result["status"] == "missing":
        raise HTTPException(404, "自动化规则不存在")
    return result


@router.get("/{ident}/runs")
async def runs(
    ident: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db_session),
):
    await s.get(db, ident)
    rows = (
        await db.scalars(
            select(AutomationRun)
            .where(AutomationRun.automation_id == ident)
            .order_by(AutomationRun.started_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": row.id,
            "trigger_kind": row.trigger_kind,
            "scheduled_for": row.scheduled_for,
            "started_at": row.started_at,
            "finished_at": row.finished_at,
            "status": row.status,
            "work_id": row.work_id,
            "error": row.error,
        }
        for row in rows
    ]