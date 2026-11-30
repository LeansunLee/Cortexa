"""通用目录同步引擎。

与厂商无关：适配器只提供账号列表，本模块负责匹配、建号、授权、停用、
恢复与报告。所有写操作都只在 apply 阶段发生，dry-run 只读。
"""

import os
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    AuditLog,
    ExternalIdentity,
    LoginSession,
    Membership,
    MemberRole,
    Role,
    User,
)
from ...db.models import Workspace
from ...organization.models import MemberProfile, OrgUnit
from .base import DirectoryAccount, DirectoryScope, get_adapter

DEFAULT_SCOPE = {"type": 1, "employed": 1}  # 仅平台用户；DMS 实测 employed=1 为在职、2 为离职
MAX_ITEMS_IN_REPORT = 50

# 进程内互斥：同一身份源同时只允许一次同步
_INFLIGHT: set[uuid.UUID] = set()


def _sso_workspace_name() -> str:
    return os.getenv("DMS_SSO_WORKSPACE_NAME", "DMS 接入").strip() or "DMS 接入"


def _sso_all_agents() -> bool:
    return os.getenv("DMS_SSO_ALL_AGENTS", "").strip().lower() in {"1", "true", "yes", "on"}


async def resolve_workspace_binding(db: AsyncSession, provider) -> tuple[uuid.UUID | None, bool, str]:
    """解析身份源绑定的工作空间，返回 (空间ID, 是否授权全部 Agent, 空间名)。"""
    cfg = ((provider.field_mapping or {}).get("sso") or {}) if isinstance(provider.field_mapping, dict) else {}
    raw_id = cfg.get("workspace_id")
    if raw_id:
        try:
            ws_id = uuid.UUID(str(raw_id))
        except ValueError:
            raise HTTPException(409, "身份源绑定的工作空间无效，请在权限管理中重新配置") from None
        ws = await db.get(Workspace, ws_id)
        if ws is None or ws.status != "active":
            raise HTTPException(409, "身份源绑定的工作空间不存在或已归档，请在权限管理中重新配置")
        return ws.id, bool(cfg.get("all_agents")), ws.name
    return None, _sso_all_agents(), _sso_workspace_name()


async def ensure_provider_membership(db: AsyncSession, user_id: uuid.UUID, provider) -> None:
    """把身份源用户放入绑定空间并挂普通成员角色（幂等）。"""
    ws_id, all_agents, ws_name = await resolve_workspace_binding(db, provider)
    ws = await db.get(Workspace, ws_id) if ws_id else None
    if ws is None:
        ws = (
            await db.execute(select(Workspace).where(Workspace.name == ws_name, Workspace.status == "active"))
        ).scalar_one_or_none()
    if ws is None:
        ws = Workspace(name=ws_name, description="单点登录用户的工作空间（自动创建）")
        db.add(ws)
        await db.flush()
    member = (
        await db.execute(select(Membership).where(Membership.user_id == user_id, Membership.workspace_id == ws.id))
    ).scalar_one_or_none()
    if member is None:
        member = Membership(user_id=user_id, workspace_id=ws.id, all_agents=all_agents)
        db.add(member)
        await db.flush()
        role = (await db.execute(select(Role).where(Role.code == "member"))).scalar_one_or_none()
        if role is not None:
            db.add(MemberRole(member_id=member.id, role_id=role.id))
    elif all_agents and not member.all_agents:
        member.all_agents = True


def _diff(user: User, account: DirectoryAccount) -> dict:
    changes = {}
    if account.display_name and user.display_name != account.display_name:
        changes["display_name"] = account.display_name
    if account.mobile and user.phone != account.mobile:
        changes["phone"] = account.mobile
    if account.email and user.email != account.email:
        changes["email"] = account.email
    return changes


async def sync_provider(db: AsyncSession, provider, *, dry_run: bool, actor_id: uuid.UUID | None) -> dict:
    adapter = get_adapter(provider.code)
    if adapter is None:
        raise HTTPException(400, f"身份源 {provider.code} 未配置目录同步适配器")
    if provider.id in _INFLIGHT:
        raise HTTPException(409, "该身份源正在同步中，请稍后再试")

    mapping = provider.field_mapping if isinstance(provider.field_mapping, dict) else {}
    config = mapping.get("directory") or {}
    scope = DirectoryScope({**DEFAULT_SCOPE, **(config.get("scope") or {})})

    started = datetime.now(timezone.utc)
    _INFLIGHT.add(provider.id)
    try:
        try:
            accounts = await adapter.list_accounts(config, scope)
        except ValueError as reason:
            raise HTTPException(502, reason.args[0]) from None

        subjects = [a.subject for a in accounts]
        seen = set(subjects)
        identities = (
            (
                await db.execute(
                    select(ExternalIdentity).where(
                        ExternalIdentity.provider_id == provider.id, ExternalIdentity.subject.in_(subjects)
                    )
                )
            )
            .scalars()
            .all()
            if subjects
            else []
        )
        by_subject = {i.subject: i for i in identities}
        user_ids = [i.user_id for i in identities]
        users = (
            {u.id: u for u in (await db.scalars(select(User).where(User.id.in_(user_ids))))} if user_ids else {}
        )
        unmatched = [s for s in subjects if s not in by_subject]
        shadow_names = [f"{provider.code}_{s}" for s in unmatched]
        shadows = (
            {
                u.username: u
                for u in (await db.scalars(select(User).where(User.username.in_(shadow_names))))
            }
            if shadow_names
            else {}
        )

        plan: list[dict] = []
        conflicts: list[dict] = []
        for account in accounts:
            identity = by_subject.get(account.subject)
            user = users.get(identity.user_id) if identity else None
            if user is None:
                shadow = shadows.get(f"{provider.code}_{account.subject}")
                if shadow is not None:
                    if shadow.source == provider.code:
                        user = shadow
                    else:
                        conflicts.append(
                            {
                                "subject": account.subject,
                                "display_name": account.display_name,
                                "reason": f"用户名 {shadow.username} 已被本地账号占用",
                            }
                        )
                        continue
            if user is None:
                plan.append({"action": "create", "account": account})
                continue
            if (
                user.status == "disabled"
                and identity is not None
                and (identity.profile or {}).get("deactivated_by_sync")
            ):
                plan.append({"action": "reactivate", "account": account, "user": user, "identity": identity})
                continue
            changes = _diff(user, account)
            if changes or (identity is not None and (identity.profile or {}) != account.attributes):
                plan.append(
                    {
                        "action": "update",
                        "account": account,
                        "user": user,
                        "identity": identity,
                        "changes": changes,
                    }
                )
            else:
                plan.append({"action": "unchanged", "account": account, "user": user, "identity": identity})

        stale = (
            (
                await db.execute(
                    select(ExternalIdentity).where(
                        ExternalIdentity.provider_id == provider.id,
                        ExternalIdentity.last_synced_at < started,
                    )
                )
            )
            .scalars()
            .all()
        )
        stale = [i for i in stale if i.subject not in seen]
        stale_users = (
            {u.id: u for u in (await db.scalars(select(User).where(User.id.in_([i.user_id for i in stale]))))}
            if stale
            else {}
        )
        deactivated: list[dict] = []
        for identity in stale:
            user = stale_users.get(identity.user_id)
            if user is None:
                continue
            if user.status != "active" or user.is_superadmin or user.source != provider.code:
                continue
            deactivated.append({"subject": identity.subject, "username": user.username, "name": user.display_name})

        counts = {"create": 0, "update": 0, "reactivate": 0, "unchanged": 0}
        for item in plan:
            counts[item["action"]] += 1

        now = datetime.now(timezone.utc)
        if not dry_run:
            for item in plan:
                account = item["account"]
                action = item["action"]
                if action == "create":
                    user = User(
                        username=f"{provider.code}_{account.subject}",
                        display_name=account.display_name,
                        phone=account.mobile,
                        email=account.email,
                        password_hash=None,
                        must_change_password=False,
                        source=provider.code,
                    )
                    db.add(user)
                    await db.flush()
                    db.add(
                        ExternalIdentity(
                            user_id=user.id,
                            provider_id=provider.id,
                            tenant_id="",
                            subject=account.subject,
                            profile=account.attributes,
                            last_synced_at=now,
                        )
                    )
                    await ensure_provider_membership(db, user.id, provider)
                    continue
                user = item["user"]
                identity = item["identity"]
                if action == "reactivate":
                    user.status = "active"
                    identity.profile = {**(identity.profile or {}), **account.attributes}
                    identity.profile.pop("deactivated_by_sync", None)
                elif action == "update":
                    for field, value in item["changes"].items():
                        setattr(user, field, value)
                    if identity is not None:
                        identity.profile = account.attributes
                elif identity is not None:
                    identity.profile = account.attributes
                if identity is not None:
                    identity.last_synced_at = now

            for entry in deactivated:
                identity = next((i for i in stale if i.subject == entry["subject"]), None)
                user = stale_users.get(identity.user_id) if identity else None
                if user is None:
                    continue
                user.status = "disabled"
                user.auth_version += 1
                await db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
                identity.profile = {**(identity.profile or {}), "deactivated_by_sync": True}
                identity.last_synced_at = now
            await db.commit()

        finished = datetime.now(timezone.utc)
        report = {
            "provider": provider.code,
            "dry_run": dry_run,
            "scope": scope.values,
            "fetched": len(accounts),
            "created": counts["create"],
            "updated": counts["update"],
            "reactivated": counts["reactivate"],
            "unchanged": counts["unchanged"],
            "deactivated": len(deactivated),
            "conflicts": conflicts[:MAX_ITEMS_IN_REPORT],
            "deactivated_samples": deactivated[:MAX_ITEMS_IN_REPORT],
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "duration_ms": int((finished - started).total_seconds() * 1000),
        }
        db.add(
            AuditLog(
                actor_id=actor_id,
                action="identity.sync.preview" if dry_run else "identity.sync.run",
                target=provider.code,
                detail={
                    k: report[k]
                    for k in (
                        "scope",
                        "fetched",
                        "created",
                        "updated",
                        "reactivated",
                        "unchanged",
                        "deactivated",
                        "duration_ms",
                    )
                }
                | {"conflicts": len(conflicts)},
            )
        )
        # dry-run 不改任何账号，提交只为保留本条审计记录
        await db.commit()
        return report
    finally:
        _INFLIGHT.discard(provider.id)


async def sync_departments(db: AsyncSession, provider, *, dry_run: bool, actor_id: uuid.UUID | None) -> dict:
    """从身份源同步部门到绑定空间。

    设计原则（用户无感）：
    - 只创建 / 改名 / 挂成员归属，**不停用、不删除**任何部门或账号——部门
      没有“离职”语义，且接口异常时绝不能误伤现有数据。
    - 映射约定：OrgUnit.code = "<provider_code>:<subject>"；只触碰带此前缀
      的行，管理员手建的部门（无此前缀）一律不动。
    - 成员归属只填充空值，不覆盖管理员已调整过的部门。
    """
    if provider.id in _INFLIGHT:
        raise HTTPException(409, "该身份源正在同步中，请稍后再试")
    adapter = get_adapter(provider.code)
    if adapter is None or not hasattr(adapter, "list_departments"):
        raise HTTPException(400, f"身份源 {provider.code} 未配置部门同步适配器")

    ws_id, _all_agents, ws_name = await resolve_workspace_binding(db, provider)
    ws = await db.get(Workspace, ws_id) if ws_id else None
    if ws is None:
        ws = (
            await db.execute(select(Workspace).where(Workspace.name == ws_name, Workspace.status == "active"))
        ).scalar_one_or_none()
    if ws is None:
        raise HTTPException(409, "接入空间不存在或已归档，无法同步部门")

    started = datetime.now(timezone.utc)
    _INFLIGHT.add(provider.id)
    try:
        try:
            departments = await adapter.list_departments({}, DirectoryScope({}))
        except ValueError as reason:
            raise HTTPException(502, reason.args[0]) from None

        code_prefix = f"{provider.code}:"
        subjects = [d.subject for d in departments]
        existing = (
            (
                await db.execute(
                    select(OrgUnit).where(
                        OrgUnit.workspace_id == ws.id,
                        OrgUnit.code.in_([code_prefix + s for s in subjects]),
                    )
                )
            )
            .scalars()
            .all()
            if subjects
            else []
        )
        by_code = {u.code: u for u in existing}

        plan: list[dict] = []
        for dept in departments:
            code = code_prefix + dept.subject
            unit = by_code.get(code)
            if unit is None:
                plan.append({"action": "create", "dept": dept, "code": code})
                continue
            if unit.name != dept.name:
                plan.append({"action": "rename", "dept": dept, "unit": unit, "name": dept.name})
            else:
                plan.append({"action": "unchanged", "dept": dept, "unit": unit})

        # 同名冲突：绑定空间里已有同名 active 部门但不是本身份源建的（预览与执行同规则）
        names = {d.name for d in departments}
        conflicts: list[dict] = []
        if names:
            foreign = await db.execute(
                select(OrgUnit).where(
                    OrgUnit.workspace_id == ws.id,
                    OrgUnit.status == "active",
                    OrgUnit.name.in_(names),
                    OrgUnit.code.is_(None) | (~OrgUnit.code.like(code_prefix + "%")),
                )
            )
            for unit in foreign.scalars():
                conflicts.append({"name": unit.name, "reason": "已存在同名部门（手工创建），跳过以避免重复"})
        conflict_names = {c["name"] for c in conflicts}
        plan = [item for item in plan if item["action"] != "create" or item["dept"].name not in conflict_names]

        # 成员归属：把已同步用户按 DMS department_id 挂到对应部门（只填空，不覆盖）
        memberships = (
            (
                await db.execute(
                    select(Membership, ExternalIdentity).where(
                        Membership.user_id == ExternalIdentity.user_id,
                        Membership.workspace_id == ws.id,
                        ExternalIdentity.provider_id == provider.id,
                    )
                )
            )
            .all()
        )
        profiles = {
            p.user_id: p
            for p in (
                await db.execute(
                    select(MemberProfile).where(
                        MemberProfile.workspace_id == ws.id,
                        MemberProfile.user_id.in_([m.user_id for m, _ in memberships]),
                    )
                )
            )
            .scalars()
            .all()
        }
        dept_units = {item["dept"].subject: item.get("unit") for item in plan if item.get("unit")}
        assignment_plan: list[dict] = []
        for membership, identity in memberships:
            dept_id = str((identity.profile or {}).get("department_id") or "").strip()
            if not dept_id or dept_id not in {d.subject for d in departments}:
                continue
            profile = profiles.get(membership.user_id)
            if profile is not None and profile.org_unit_id is not None:
                continue  # 已有归属（管理员可能调过），不覆盖
            unit = dept_units.get(dept_id)
            assignment_plan.append({"user_id": membership.user_id, "dept_subject": dept_id, "profile": profile})

        if not dry_run:
            # 先建/改部门
            for item in plan:
                if item["action"] == "create":
                    unit = OrgUnit(
                        workspace_id=ws.id,
                        name=item["dept"].name,
                        code=item["code"],
                        type="department",
                        status="active",
                    )
                    db.add(unit)
                    await db.flush()
                    item["unit"] = unit
                elif item["action"] == "rename":
                    item["unit"].name = item["name"]
            # 再挂成员归属（含本轮新建部门）
            unit_by_subject = {}
            for item in plan:
                if item.get("unit") is not None:
                    unit_by_subject[item["dept"].subject] = item["unit"]
            for entry in assignment_plan:
                unit = unit_by_subject.get(entry["dept_subject"])
                if unit is None:
                    continue
                profile = entry["profile"]
                if profile is None:
                    profile = MemberProfile(workspace_id=ws.id, user_id=entry["user_id"], org_unit_id=unit.id)
                    db.add(profile)
                else:
                    profile.org_unit_id = unit.id

            await db.flush()
            await db.commit()
        else:
            await db.commit()  # 仅保留审计

        finished = datetime.now(timezone.utc)
        counts = {"create": 0, "rename": 0, "unchanged": 0}
        for item in plan:
            counts[item["action"]] += 1
        assigned = 0 if dry_run else len(assignment_plan)
        assignable = len(assignment_plan)
        report = {
            "provider": provider.code,
            "dry_run": dry_run,
            "workspace": ws.name,
            "fetched": len(departments),
            "created": counts["create"],
            "renamed": counts["rename"],
            "unchanged": counts["unchanged"],
            "conflicts": conflicts[:MAX_ITEMS_IN_REPORT],
            "members_assignable": assignable,
            "members_assigned": assigned,
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "duration_ms": int((finished - started).total_seconds() * 1000),
        }
        db.add(
            AuditLog(
                actor_id=actor_id,
                action="identity.sync.departments.preview" if dry_run else "identity.sync.departments",
                target=provider.code,
                detail={
                    k: report[k]
                    for k in ("workspace", "fetched", "created", "renamed", "unchanged", "members_assignable", "members_assigned", "duration_ms")
                }
                | {"conflicts": len(conflicts), "dry_run": dry_run},
            )
        )
        await db.commit()
        return report
    finally:
        _INFLIGHT.discard(provider.id)


async def list_sync_runs(db: AsyncSession, provider, limit: int = 10) -> list[dict]:
    rows = (
        (
            await db.execute(
                select(AuditLog)
                .where(AuditLog.action == "identity.sync.run", AuditLog.target == provider.code)
                .order_by(AuditLog.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(row.id),
            "at": row.created_at.isoformat() if row.created_at else None,
            "actor_id": str(row.actor_id) if row.actor_id else None,
            "detail": row.detail or {},
        }
        for row in rows
    ]
