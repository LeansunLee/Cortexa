"""Automation rules and run history; schedule state must survive restarts."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from cortexa.db.engine import Base


class Automation(Base):
    __tablename__ = "t_automations"
    __table_args__ = (
        CheckConstraint("trigger_type IN ('schedule')"),
        CheckConstraint("schedule_kind IN ('daily','weekly','monthly','interval')"),
        CheckConstraint("action_type IN ('dispatch_work')"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("t_workspaces.id"), index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("t_users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    enabled: Mapped[bool] = mapped_column(default=True)

    trigger_type: Mapped[str] = mapped_column(String(16), default="schedule")
    schedule_kind: Mapped[str] = mapped_column(String(16))
    schedule_time: Mapped[str | None] = mapped_column(String(5))
    weekdays: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    day_of_month: Mapped[int | None] = mapped_column(Integer)
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai")

    action_type: Mapped[str] = mapped_column(String(24), default="dispatch_work")
    work_template: Mapped[dict] = mapped_column(JSONB, default=dict)

    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AutomationRun(Base):
    __tablename__ = "t_automation_runs"
    __table_args__ = (
        CheckConstraint("trigger_kind IN ('schedule','manual')"),
        CheckConstraint("status IN ('success','failed','skipped')"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("t_workspaces.id"), index=True)
    automation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("t_automations.id", ondelete="CASCADE"), index=True
    )
    trigger_kind: Mapped[str] = mapped_column(String(16))
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    work_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("t_works.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)