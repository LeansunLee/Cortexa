"""Automation dispatch against an isolated PostgreSQL schema."""

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import cortexa.automation.models  # noqa: F401  registers t_automations
import cortexa.db.models  # noqa: F401  registers security and memory tables
import cortexa.projects.models  # noqa: F401
import cortexa.runtime.models  # noqa: F401
import cortexa.work.models  # noqa: F401
from cortexa.automation import scheduler, service
from cortexa.automation.models import Automation, AutomationRun
from cortexa.automation.schemas import AutomationInput
from cortexa.db.engine import Base
from cortexa.security import access
from cortexa.security.access import Actor, current_actor
from cortexa.security.models import Membership, User
from cortexa.work.models import Work

URL = os.getenv("GOAL_TEST_DATABASE_URL")


@pytest.mark.skipif(not URL, reason="Isolated PostgreSQL required")
def test_scheduled_rule_dispatches_once_and_claims_atomically(monkeypatch):
    async def scenario():
        root = create_async_engine(URL)
        schema = "automation_test_" + uuid.uuid4().hex
        async with root.begin() as db:
            await db.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(URL, connect_args={"server_settings": {"search_path": schema}})
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(service, "async_session_factory", sessions)
        monkeypatch.setattr(scheduler, "async_session_factory", sessions)
        monkeypatch.setattr(access, "async_session_factory", sessions)
        try:
            async with engine.begin() as db:
                await db.run_sync(Base.metadata.create_all)
            workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
            async with sessions() as db:
                db.add(
                    User(
                        id=user_id,
                        username="automation-owner",
                        display_name="自动化测试",
                        password_hash="x",
                        status="active",
                    )
                )
                db.add(_workspace(workspace_id))
                await db.flush()
                db.add(Membership(user_id=user_id, workspace_id=workspace_id))
                await db.commit()

            owner = Actor(
                user_id=user_id,
                username="automation-owner",
                superadmin=False,
                must_change=False,
                version=1,
                workspace_id=workspace_id,
                memberships={workspace_id: {"permissions": set(), "all_agents": True, "agent_ids": set()}},
            )
            token = current_actor.set(owner)
            try:
                async with sessions() as db:
                    schedule_time = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%H:%M")
                    row = await service.save(
                        db,
                        AutomationInput(
                            name="每日日报",
                            schedule_kind="daily",
                            schedule_time=schedule_time,
                            work_template={
                                "title": "日报 {date}",
                                "goal": "整理当日进展",
                                "assignee_id": str(user_id),
                                "reviewer_mode": "supervisor",
                            },
                        ),
                    )
                    await db.commit()
                    automation_id = row.id
            finally:
                current_actor.reset(token)

            result = await service.run_automation(
                automation_id, "manual", datetime.now(timezone.utc)
            )
            assert result["status"] == "success", result

            async with sessions() as db:
                works = (await db.scalars(select(Work))).all()
                assert len(works) == 1
                work = works[0]
                assert work.source_type == "automation"
                assert work.source_id == automation_id
                assert work.status == "todo"
                assert work.reviewer_id == user_id  # no department -> self review
                assert not work.title.endswith("{date}")
                runs = (await db.scalars(select(AutomationRun))).all()
                assert [run.status for run in runs] == ["success"]
                assert runs[0].work_id == work.id
                automation = await db.get(Automation, automation_id)
                assert automation.last_status == "success"

            now = datetime.now(timezone.utc)
            async with sessions() as db:
                automation = await db.get(Automation, automation_id)
                automation.enabled = True
                automation.next_run_at = now - timedelta(minutes=1)
                await db.commit()
                due_at = automation.next_run_at

            due = await scheduler.due_rows(now)
            assert len(due) == 1
            following = scheduler.following(due[0].schedule, due[0].due_at, now)
            assert await scheduler.claim(automation_id, due_at, following, now) is True
            assert await scheduler.claim(automation_id, due_at, following, now) is False

            # Department targeting: one work per active member; removed members are skipped.
            from cortexa.api import works as works_api
            from cortexa.organization.models import MemberProfile, OrgUnit
            from cortexa.work.schemas import WorkBatchInput

            second_user, parent_id, child_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            async with sessions() as db:
                db.add(
                    User(
                        id=second_user,
                        username="automation-member",
                        display_name="部门成员",
                        password_hash="x",
                        status="active",
                    )
                )
                parent_unit = OrgUnit(id=parent_id, workspace_id=workspace_id, name="销售部", status="active")
                child_unit = OrgUnit(
                    id=child_id,
                    workspace_id=workspace_id,
                    parent_id=parent_id,
                    name="华东",
                    status="active",
                )
                db.add_all([parent_unit, child_unit])
                await db.flush()
                parent_unit.manager_user_id = user_id
                child_unit.manager_user_id = second_user
                db.add(Membership(user_id=second_user, workspace_id=workspace_id))
                await db.flush()
                db.add_all(
                    [
                        MemberProfile(workspace_id=workspace_id, user_id=user_id, org_unit_id=child_id),
                        MemberProfile(workspace_id=workspace_id, user_id=second_user, org_unit_id=child_id),
                    ]
                )
                await db.commit()

            token = current_actor.set(owner)
            try:
                async with sessions() as db:
                    batch = await works_api.create_works_batch(
                        WorkBatchInput(
                            title="批量派发",
                            goal="按部门批量派发",
                            unit_ids=[parent_id],
                            reviewer_mode="supervisor",
                        ),
                        db,
                    )
                    await db.commit()
                assert batch["count"] == 2
                assert batch["skipped"] == []
                async with sessions() as db:
                    batch_works = (
                        await db.scalars(select(Work).where(Work.id.in_(batch["work_ids"])))
                    ).all()
                    reviewers = {work.assignee_id: work.reviewer_id for work in batch_works}
                    assert reviewers[user_id] == second_user  # child manager
                    assert reviewers[second_user] == user_id  # manager walks to parent manager
                async with sessions() as db:
                    dept_row = await service.save(
                        db,
                        AutomationInput(
                            name="部门日报",
                            schedule_kind="daily",
                            schedule_time=schedule_time,
                            work_template={
                                "title": "部门日报 {date}",
                                "goal": "部门派发",
                                "unit_ids": [str(parent_id)],
                                "reviewer_mode": "supervisor",
                            },
                        ),
                    )
                    await db.commit()
                    dept_automation_id = dept_row.id
            finally:
                current_actor.reset(token)

            dept_result = await service.run_automation(
                dept_automation_id, "manual", datetime.now(timezone.utc)
            )
            assert dept_result["status"] == "success", dept_result
            assert len(dept_result["work_ids"]) == 2
            async with sessions() as db:
                dept_works = (
                    await db.scalars(select(Work).where(Work.source_id == dept_automation_id))
                ).all()
                reviewers = {work.assignee_id: work.reviewer_id for work in dept_works}
                assert reviewers[user_id] == second_user
                assert reviewers[second_user] == user_id

            async with sessions() as db:
                member_user = await db.get(User, second_user)
                member_user.status = "inactive"
                await db.commit()

            dept_result = await service.run_automation(
                dept_automation_id, "manual", datetime.now(timezone.utc)
            )
            assert dept_result["status"] == "success", dept_result
            assert len(dept_result["work_ids"]) == 1
            assert dept_result["skipped"][0]["name"] == "部门成员"

            async with sessions() as db:
                fallback_work = await db.get(Work, dept_result["work_ids"][0])
                assert fallback_work.assignee_id == user_id
                assert fallback_work.reviewer_id == user_id  # inactive manager -> self review

            async with sessions() as db:
                skipped_runs = (
                    await db.scalars(
                        select(AutomationRun).where(
                            AutomationRun.automation_id == dept_automation_id,
                            AutomationRun.status == "skipped",
                        )
                    )
                ).all()
                assert len(skipped_runs) == 1
                assert "部门成员" in skipped_runs[0].error
                from sqlalchemy import func

                assert await db.scalar(select(func.count()).select_from(Work)) == 6
        finally:
            await engine.dispose()
            async with root.begin() as db:
                await db.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            await root.dispose()

    asyncio.run(scenario())


def _workspace(workspace_id):
    from cortexa.db.models import Workspace

    return Workspace(id=workspace_id, name="自动化测试空间")