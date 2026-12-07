"""Validated automation input; schedule fields are explicit rather than a cron string."""

from __future__ import annotations

import uuid
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEDULE_TIME = r"^([01]\d|2[0-3]):[0-5]\d$"


class WorkTemplateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=2000)
    description: str = Field(default="", max_length=4000)
    deliverable_requirement: str = Field(default="", max_length=2000)
    assignee_id: uuid.UUID | None = None
    unit_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    reviewer_mode: Literal["user", "supervisor"] = "user"
    reviewer_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    priority: Literal["P0", "P1", "P2", "P3"] = "P2"
    due_offset_minutes: int | None = Field(default=None, ge=0, le=43200)

    @model_validator(mode="after")
    def one_target_mode(self):
        self.unit_ids = list(dict.fromkeys(self.unit_ids))
        if self.assignee_id and self.unit_ids:
            raise ValueError("指定成员与按部门派发只能二选一")
        if not self.assignee_id and not self.unit_ids:
            raise ValueError("请选择派发对象")
        if self.reviewer_mode == "supervisor" and self.reviewer_id:
            raise ValueError("选择上级验收时不能同时指定验收人")
        return self


class AutomationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    schedule_kind: Literal["daily", "weekly", "monthly", "interval"]
    schedule_time: str | None = Field(default=None, pattern=SCHEDULE_TIME)
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    day_of_month: int | None = Field(default=None, ge=1, le=28)
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    timezone: str = "Asia/Shanghai"
    work_template: WorkTemplateInput

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("未知时区") from error
        return value

    @model_validator(mode="after")
    def fields_match_kind(self):
        if self.schedule_kind in ("daily", "weekly", "monthly") and not self.schedule_time:
            raise ValueError("请选择执行时间")
        if self.schedule_kind == "weekly":
            if not self.weekdays:
                raise ValueError("请选择星期")
            if any(day < 1 or day > 7 for day in self.weekdays) or len(set(self.weekdays)) != len(self.weekdays):
                raise ValueError("星期取值无效")
        if self.schedule_kind == "monthly" and not self.day_of_month:
            raise ValueError("请选择每月日期")
        if self.schedule_kind == "interval" and not self.interval_minutes:
            raise ValueError("请填写执行间隔")
        return self

    def normalized(self) -> dict:
        """Drop fields that do not belong to the selected kind."""
        kind = self.schedule_kind
        return {
            "name": self.name,
            "enabled": self.enabled,
            "schedule_kind": kind,
            "schedule_time": self.schedule_time if kind != "interval" else None,
            "weekdays": sorted(set(self.weekdays)) if kind == "weekly" else None,
            "day_of_month": self.day_of_month if kind == "monthly" else None,
            "interval_minutes": self.interval_minutes if kind == "interval" else None,
            "timezone": self.timezone,
            "work_template": self.work_template.model_dump(mode="json"),
        }


