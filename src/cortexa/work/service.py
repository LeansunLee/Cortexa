"""State transitions and participant authorization; all mutations lock the parent row."""

import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import and_, inspect, or_, select

from cortexa.security.access import actor_required, require_agent_use
from cortexa.security.models import Membership, User

from .models import Work, WorkActivity

STORAGE = Path(os.environ.get("WORK_STORAGE_DIR", Path(__file__).resolve().parents[3] / "data" / "works"))
CLOSED = {"completed", "cancelled"}


def actor():
    a = actor_required()
    if a.workspace_id not in a.memberships:
        raise HTTPException(403, "请先加入并选择工作空间")
    return a


def visibility(a):
    scope = Work.workspace_id == a.workspace_id
    if a.has("workspace.manage"):
        return scope
    return and_(
        scope,
        or_(
            Work.creator_id == a.user_id,
            Work.reviewer_id == a.user_id,
            and_(Work.assignee_type == "human", Work.assignee_id == a.user_id),
        ),
    )


def permissions(w, a):
    assignee = w.assignee_type == "human" and w.assignee_id == a.user_id
    manager = w.creator_id == a.user_id or a.has("workspace.manage")
    # 负责人默认不能审批自己的工作；仅当工作显式指定负责人兼验收人（同一人）时放行，
    # 否则这类工作会永远停在待验收（approve 是 review → completed 的唯一出口）。
    double_hatted = w.assignee_type == "human" and w.assignee_id == w.reviewer_id
    reviewer = (w.creator_id == a.user_id or w.reviewer_id == a.user_id or a.has("workspace.manage")) and (
        not assignee or double_hatted
    )
    return {
        "log": assignee or manager or w.reviewer_id == a.user_id,
        "edit": manager and w.status in {"draft", "pending", "todo"},
        "start": assignee and w.status in {"todo", "rejected"},
        "submit": assignee and w.status == "in_progress",
        "approve": reviewer and w.status == "review",
        "reject": reviewer and w.status == "review",
        "cancel": manager and w.status not in CLOSED,
        "delete": manager and w.status == "cancelled",
        "knowledge": reviewer and w.status == "completed" and a.has("knowledge.manage"),
        "memory": reviewer and w.status == "completed" and a.has("memory.manage"),
    }


def allowed(w, action):
    if not permissions(w, actor()).get(action):
        raise HTTPException(403, "当前身份或工作状态不允许此操作")


async def get_work(db, ident, lock=False):
    q = select(Work).where(Work.id == ident, visibility(actor()))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    w = (await db.execute(q)).scalar_one_or_none()
    if w is None:
        raise HTTPException(404, "工作不存在或无权访问")
    return w


async def member(db, ident):
    row = (
        await db.execute(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.workspace_id == actor().workspace_id, User.id == ident, User.status == "active")
        )
    ).scalar_one_or_none()
    if not row:
        raise HTTPException(422, "负责人和验收人必须是当前空间的有效成员")
    return row


async def validate_people(db, data, existing_project=None):
    if data.get("project_id"):
        from cortexa.projects.service import get
        await get(db, data["project_id"], active=data["project_id"] != existing_project, lock=True)
    if data["assignee_type"] == "human":
        await member(db, data["assignee_id"])
    else:
        await require_agent_use(db, data["assignee_id"])
    await member(db, data["reviewer_id"])


async def event(db, w, action, data=None):
    a = actor()
    db.add(
        WorkActivity(workspace_id=w.workspace_id, work_id=w.id, actor_id=a.user_id, action=action, data_json=data or {})
    )
    w.updated_at = datetime.now(timezone.utc)
    await db.flush()


async def create(db, payload, source=None):
    a = actor()
    data = payload.model_dump()
    reviewer_mode = data.pop("reviewer_mode", "user")
    supervisor = None
    if reviewer_mode == "supervisor":
        from cortexa.organization.service import supervisor_for

        supervisor = await supervisor_for(db, data["assignee_id"])
        data["reviewer_id"] = supervisor["reviewer_id"]
    else:
        data["reviewer_id"] = data["reviewer_id"] or a.user_id
    await validate_people(db, data)
    # Agent assignment is reserved and awaits a future runtime; never pretend execution started.
    w = Work(
        **data,
        workspace_id=a.workspace_id,
        creator_id=a.user_id,
        status="pending" if data["assignee_type"] == "agent" else "todo",
        **(source or {}),
    )
    db.add(w)
    await db.flush()
    created_meta = {"reviewer_mode": reviewer_mode}
    if supervisor:
        created_meta["reviewer_source"] = {
            "self_review": supervisor["self_review"],
            "department": supervisor["department_name"],
            "reason": supervisor["reason"],
        }
    await event(db, w, "created", created_meta)
    await event(db, w, "dispatched", {"assignee_type": w.assignee_type, "assignee_id": str(w.assignee_id)})
    if w.project_id:
        from cortexa.projects.service import get, activity
        await activity(db, await get(db,w.project_id), "work_changed", {"work_id":str(w.id),"title":w.title})
    return w


async def transition(db, w, action, comment=""):
    allowed(w, action)
    if action == "reject" and not comment.strip():
        raise HTTPException(422, "请填写退回修改原因")
    w.status = {"start": "in_progress", "approve": "completed", "reject": "in_progress", "cancel": "cancelled"}[action]
    if action == "approve":
        w.completed_at = datetime.now(timezone.utc)
        w.completion_note = comment.strip()
    await event(
        db,
        w,
        {"start": "started", "approve": "approved", "reject": "rejected", "cancel": "cancelled"}[action],
        {"comment": comment.strip()},
    )
    return w


def serialize(row):
    return {c.key: getattr(row, c.key) for c in inspect(type(row)).columns}


async def output(db, w):
    data = serialize(w)
    data["project_name"] = None
    if w.project_id:
        from cortexa.projects.service import get
        try:
            data["project_name"] = (await get(db, w.project_id)).title
        except HTTPException:
            data["project_id"] = None
    data["permissions"] = permissions(w, actor())
    data["permissions"]["project"] = w.creator_id == actor().user_id or actor().has("workspace.manage")
    ids = {w.creator_id, w.reviewer_id}
    if w.assignee_type == "human":
        ids.add(w.assignee_id)
    users = (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()
    names = {u.id: u.display_name for u in users}
    for field in ("creator", "reviewer", "assignee"):
        data[field + "_name"] = names.get(
            getattr(w, field + "_id"), "Agent（待接入执行）" if field == "assignee" else "已停用成员"
        )
    if w.source_id and w.source_type == "conversation":
        from cortexa.db.models import Conversation

        conv = (
            await db.execute(
                select(Conversation).where(
                    Conversation.id == w.source_id, Conversation.owner_user_id == actor().user_id
                )
            )
        ).scalar_one_or_none()
        data["can_view_source"] = conv is not None and actor().has("agent.use")
    else:
        data["can_view_source"] = False
    return data


def blob_path(ident):
    return STORAGE / str(ident)
