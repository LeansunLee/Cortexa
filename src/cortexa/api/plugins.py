"""插件 API：按工作空间与角色权限过滤清单，并只读执行清单声明的查询。

清单里的 SQL 来自仓库配置而非用户输入，因此不写 t_data_queries 审计表；
执行仍走数据源的只读通道（SQL 校验、只读事务、语句超时、行数上限）。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cortexa.api.deps import get_current_workspace, get_db
from cortexa.data.adapter import execute_query
from cortexa.db.models import DataCredential, DataSource, Workspace
from cortexa.plugins.registry import Plugin, get_plugin, load_plugins
from cortexa.security.access import actor_required

router = APIRouter(prefix="/plugins", tags=["plugins"])

QUERY_TIMEOUT_SECONDS = 10
RUN_ROW_LIMIT = 50


def _allowed(plugin: Plugin, actor, workspace_name: str) -> bool:
    if plugin.workspaces and workspace_name not in plugin.workspaces:
        return False
    return actor.has(plugin.permission)


async def _context(db: AsyncSession, workspace_id: str):
    workspace = await db.get(Workspace, uuid.UUID(workspace_id))
    if workspace is None:
        raise HTTPException(404, "工作空间不存在")
    rows = (
        await db.execute(select(DataSource).where(DataSource.workspace_id == workspace.id))
    ).scalars().all()
    return workspace, {row.name: row for row in rows}


@router.get("")
async def list_plugins(
    db: AsyncSession = Depends(get_db),
    workspace_id: str | None = Depends(get_current_workspace),
):
    if not workspace_id:
        raise HTTPException(400, "workspace_id required")
    actor = actor_required()
    workspace, sources = await _context(db, workspace_id)
    return [
        plugin.summary()
        for plugin in load_plugins().values()
        if _allowed(plugin, actor, workspace.name)
        and (plugin.source is None or plugin.source in sources)
    ]


@router.get("/{slug}/overview")
async def plugin_overview(
    slug: str,
    db: AsyncSession = Depends(get_db),
    workspace_id: str | None = Depends(get_current_workspace),
):
    if not workspace_id:
        raise HTTPException(400, "workspace_id required")
    actor = actor_required()
    plugin = get_plugin(slug)
    if plugin is None:
        raise HTTPException(404, "插件不存在")
    workspace, sources = await _context(db, workspace_id)
    if not _allowed(plugin, actor, workspace.name):
        raise HTTPException(404, "插件不存在")
    if plugin.source is not None and plugin.source not in sources:
        raise HTTPException(404, "插件不存在")

    source = sources[plugin.source] if plugin.source else None
    credential = None
    if source is not None and source.credential_id:
        row = await db.get(DataCredential, source.credential_id)
        credential = row.encrypted_data if row else None

    async def run(sql: str, row_limit: int) -> dict:
        return await execute_query(
            ds_type=source.type,
            config=source.config,
            encrypted_credential=credential,
            query_template=sql,
            params={},
            row_limit=row_limit,
            timeout_seconds=QUERY_TIMEOUT_SECONDS,
            read_only=True,
        )

    jobs: list[tuple[str, dict, str, int]] = []
    if source is not None:
        for metric in plugin.metrics:
            jobs.append(("metric", metric, metric["sql"], 1))
            if metric["total_sql"]:
                jobs.append(("total", metric, metric["total_sql"], 1))
        if plugin.trend:
            jobs.append(("trend", plugin.trend, plugin.trend["sql"], RUN_ROW_LIMIT))
        if plugin.runs:
            jobs.append(("runs", plugin.runs, plugin.runs["sql"], RUN_ROW_LIMIT))

    results = await asyncio.gather(*[run(sql, limit) for _, _, sql, limit in jobs], return_exceptions=True)

    metrics = {
        metric["id"]: {
            "id": metric["id"],
            "label": metric["label"],
            "display": metric["display"],
            "value": None,
            "total": None,
            "error": None,
        }
        for metric in plugin.metrics
    }
    trend = {"label": plugin.trend["label"], "points": [], "error": None} if plugin.trend else None
    runs = {"label": plugin.runs["label"], "columns": [], "rows": [], "error": None} if plugin.runs else None

    for (kind, spec, _, _), result in zip(jobs, results):
        error = None
        if isinstance(result, BaseException):
            error = str(result)
        elif not result.get("success"):
            error = result.get("error") or "查询失败"
        rows = [] if error else result.get("data") or []

        if kind in ("metric", "total"):
            entry = metrics[spec["id"]]
            if error:
                entry["error"] = error
            else:
                value = next(iter(rows[0].values())) if rows else None
                entry["value" if kind == "metric" else "total"] = value
        elif kind == "trend":
            if error:
                trend["error"] = error
            else:
                for row in rows:
                    values = list(row.values())
                    trend["points"].append({"x": values[0], "y": values[1] if len(values) > 1 else None})
        else:
            if error:
                runs["error"] = error
            else:
                runs["columns"] = result.get("columns") or []
                runs["rows"] = rows

    return {
        "plugin": plugin.summary(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "metrics": list(metrics.values()),
        "trend": trend,
        "runs": runs,
    }
