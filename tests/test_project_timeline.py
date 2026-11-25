"""项目甘特图 timeline：planned_start_at 校验、started_at 推导、overdue 标记、可见性过滤。"""

import asyncio
import os
import uuid
from datetime import datetime, timedelta, UTC

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from cortexa.api import projects as api
from cortexa.work import service as work
from cortexa.work.models import Work, WorkActivity
from cortexa.work.schemas import WorkInput
from cortexa.projects.models import ProjectMember
from cortexa.security.models import Membership, User
from cortexa.security.access import Actor, current_actor

from test_goal_collaboration import setup

URL = os.getenv("GOAL_TEST_DATABASE_URL")


def test_workinput_planned_start_requires_timezone():
    base = {"title": "t", "goal": "g", "assignee_id": uuid.uuid4()}
    assert WorkInput(**base, planned_start_at="2026-01-01T00:00:00+08:00").planned_start_at is not None
    with pytest.raises(ValidationError):
        WorkInput(**base, planned_start_at="2026-01-01T00:00:00")


@pytest.mark.skipif(not URL, reason="Isolated PostgreSQL required")
def test_project_timeline_endpoint(tmp_path, monkeypatch):
    async def scenario():
        async with setup(tmp_path, monkeypatch) as ctx:
            a = ctx.actor
            ws = a.workspace_id
            now = datetime.now(UTC)

            async with ctx.store.sessions() as db:
                from cortexa.security.models import Membership
                db.add(Membership(user_id=a.user_id, workspace_id=ws))
                await db.flush()
                p = await api.save(db, api.ProjectInput(title="甘特项目", goal="验证时间线", owner_id=a.user_id,
                                                        due_at=now + timedelta(days=30)))
                await db.commit()
                pid = p.id
                # viewer：项目成员但无 workspace.manage——用于验证工作级可见性过滤
                viewer_id = uuid.uuid4()
                db.add(User(id=viewer_id, username="viewer", display_name="查看者", password_hash="test"))
                await db.flush()  # 先落 User，否则 Membership 外键可能先校验
                db.add(Membership(user_id=viewer_id, workspace_id=ws))
                await db.flush()
                from cortexa.projects.models import ProjectMember
                db.add(ProjectMember(workspace_id=ws, project_id=pid, user_id=viewer_id))
                await db.commit()
                # 三个工作（负责人=viewer，关联到项目）：带计划开始并已开始完成；逾期未完成；未设置计划开始
                w1 = await work.create(db, WorkInput(title="已完成任务", goal="g", assignee_id=viewer_id, project_id=pid,
                                                     planned_start_at=now - timedelta(days=10), due_at=now - timedelta(days=2)))
                w2 = await work.create(db, WorkInput(title="逾期任务", goal="g", assignee_id=viewer_id, project_id=pid,
                                                     planned_start_at=now - timedelta(days=6), due_at=now - timedelta(days=1)))
                w3 = await work.create(db, WorkInput(title="未开始任务", goal="g", assignee_id=viewer_id, project_id=pid))
                await db.commit()
                # 转状态须由负责人（viewer）执行：start → submit → approve
                viewer = Actor(user_id=viewer_id, username="viewer", superadmin=False, must_change=False,
                               version=1, workspace_id=ws,
                               memberships={ws: {"permissions": set(), "all_agents": False, "agent_ids": set()}})
                vtoken = current_actor.set(viewer)
                try:
                    from cortexa.api import works as works_api
                    await work.transition(db, await work.get_work(db, w1.id, True), "start")
                    await db.commit()
                    # submit 进入待验收（approve 的前置状态），内部自带提交说明与 commit
                    await works_api.submit(w1.id, "交付说明", None, db)
                finally:
                    current_actor.reset(vtoken)
                # approve 由验收人（a）执行
                await work.transition(db, await work.get_work(db, w1.id, True), "approve", "完成")
                await db.commit()

                # 与 viewer 无 creator/负责人/验收人关系的工作，不应出现在其 timeline
                stranger_id = uuid.uuid4()
                db.add(User(id=stranger_id, username="ghost", display_name="幽灵", password_hash="test"))
                await db.flush()
                db.add(Work(id=uuid.uuid4(), workspace_id=ws, project_id=pid, title="隐藏工作", goal="g",
                            assignee_type="human", assignee_id=stranger_id, creator_id=stranger_id,
                            reviewer_id=stranger_id, status="todo", priority="P2", source_type="manual"))
                await db.commit()

                viewer = Actor(user_id=viewer_id, username="viewer", superadmin=False, must_change=False,
                               version=1, workspace_id=ws,
                               memberships={ws: {"permissions": set(), "all_agents": False, "agent_ids": set()}})
                token = current_actor.set(viewer)
                try:
                    async with ctx.store.sessions() as db:
                        out = await api.timeline(pid, db)
                finally:
                    current_actor.reset(token)
            assert out["project"]["title"] == "甘特项目" and out["project"]["due_at"]
            by_title = {t["title"]: t for t in out["tasks"]}
            assert "隐藏工作" not in by_title
            assert set(by_title) == {"已完成任务", "逾期任务", "未开始任务"}

            t1 = by_title["已完成任务"]
            assert t1["planned_start_at"] and t1["started_at"] and t1["completed_at"]
            # started_at 来自 DB 时钟、completed_at 来自应用时钟，跨机测试容忍秒级偏差
            skew = abs((datetime.fromisoformat(t1["started_at"]) - datetime.fromisoformat(t1["completed_at"])).total_seconds())
            assert skew < 60
            assert t1["overdue"] is False  # 已完成不算逾期
            t2 = by_title["逾期任务"]
            assert t2["overdue"] is True and t2["status"] == "todo"
            assert t2["started_at"] is None  # 未开始 → 无实际开始
            t3 = by_title["未开始任务"]
            assert t3["planned_start_at"] is None and t3["created_at"]  # 前端回退 created_at
            assert out["project"]["due_at"] > t2["due_at"]

            # PATCH 修改计划开始 → edited 活动记录 before/after
            async with ctx.store.sessions() as db:
                w = await work.get_work(db, w3.id, True)
                payload = WorkInput(title=w.title, goal=w.goal, description=w.description,
                                    deliverable_requirement=w.deliverable_requirement, assignee_type="human",
                                    assignee_id=a.user_id, reviewer_id=a.user_id, priority=w.priority,
                                    project_id=pid, planned_start_at=now + timedelta(days=1))
                from cortexa.api import works as works_api
                await works_api.edit(w3.id, payload, db)
                await db.commit()
                act = (await db.scalars(select(WorkActivity).where(
                    WorkActivity.work_id == w3.id, WorkActivity.action == "edited"))).all()
                data = act[-1].data_json
                assert "planned_start_at" in data and data["planned_start_at"]["before"] in ("None",)
            async with ctx.store.sessions() as db:
                out2 = await api.timeline(pid, db)
                t3b = next(t for t in out2["tasks"] if t["title"] == "未开始任务")
                assert t3b["planned_start_at"] is not None

            # 不可见项目 404
            with pytest.raises(HTTPException) as exc:
                async with ctx.store.sessions() as db:
                    await api.timeline(uuid.uuid4(), db)
            assert exc.value.status_code == 404

    asyncio.run(scenario())
