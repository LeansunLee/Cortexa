"""插件清单加载与校验。清单是仓库根的 plugins.yaml，不落库。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from cortexa.data.sql_drafts import validate_sql
from cortexa.security.catalog import PERMISSIONS

MANIFEST_PATH = Path(__file__).resolve().parents[3] / "plugins.yaml"
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")

_cache: dict[str, Any] = {"mtime": None, "plugins": {}}


@dataclass(frozen=True)
class Plugin:
    slug: str
    name: str
    description: str
    kind: str
    permission: str
    workspaces: tuple[str, ...]
    source: str | None
    metrics: tuple[dict, ...]
    trend: dict | None
    runs: dict | None
    embed: dict | None

    def summary(self) -> dict:
        return {
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "permission": self.permission,
            "source": self.source,
            "embed": self.embed,
        }


def _query(sql: str, where: str) -> str:
    try:
        cleaned, _ = validate_sql(sql)
    except ValueError as exc:
        raise ValueError(f"plugins.yaml {where}: {exc}") from exc
    return cleaned


def _block(raw: dict | None, slug: str, key: str) -> dict | None:
    if not raw:
        return None
    return {
        "label": str(raw.get("label", "")),
        "sql": _query(str(raw.get("sql", "")), f"{slug}.{key}"),
    }


def _parse(raw: dict) -> Plugin:
    slug = str(raw.get("slug", ""))
    if not SLUG_PATTERN.fullmatch(slug):
        raise ValueError(f"plugins.yaml 插件 slug 非法：{slug!r}")
    permission = str(raw.get("permission", ""))
    if permission not in PERMISSIONS:
        raise ValueError(f"plugins.yaml {slug}：未知权限码 {permission!r}")

    metrics: list[dict] = []
    seen: set[str] = set()
    for item in raw.get("metrics") or []:
        metric_id = str(item.get("id", ""))
        if not metric_id or metric_id in seen:
            raise ValueError(f"plugins.yaml {slug}：指标 id 缺失或重复：{metric_id!r}")
        seen.add(metric_id)
        metric = {
            "id": metric_id,
            "label": str(item.get("label", metric_id)),
            "display": str(item.get("display", "number")),
            "sql": _query(str(item.get("sql", "")), f"{slug}.metrics.{metric_id}"),
            "total_sql": None,
        }
        if item.get("total_sql"):
            metric["total_sql"] = _query(str(item["total_sql"]), f"{slug}.metrics.{metric_id}.total_sql")
        metrics.append(metric)

    embed = None
    if raw.get("embed"):
        url = str(raw["embed"].get("url", ""))
        if not url.startswith(("https://", "http://")):
            raise ValueError(f"plugins.yaml {slug}：embed.url 必须是 http(s) 地址")
        embed = {"url": url, "label": str(raw["embed"].get("label", "外部页面"))}

    return Plugin(
        slug=slug,
        name=str(raw.get("name", slug)),
        description=str(raw.get("description", "")),
        kind=str(raw.get("kind", "generic")),
        permission=permission,
        workspaces=tuple(str(name) for name in raw.get("workspaces") or []),
        source=str(raw["source"]) if raw.get("source") else None,
        metrics=tuple(metrics),
        trend=_block(raw.get("trend"), slug, "trend"),
        runs=_block(raw.get("runs"), slug, "runs"),
        embed=embed,
    )


def load_plugins() -> dict[str, Plugin]:
    try:
        mtime = MANIFEST_PATH.stat().st_mtime
    except FileNotFoundError:
        _cache.update(mtime=None, plugins={})
        return {}
    if _cache["mtime"] != mtime:
        data = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")) or {}
        plugins: dict[str, Plugin] = {}
        for raw in data.get("plugins") or []:
            plugin = _parse(raw)
            if plugin.slug in plugins:
                raise ValueError(f"plugins.yaml 插件 slug 重复：{plugin.slug}")
            plugins[plugin.slug] = plugin
        _cache.update(mtime=mtime, plugins=plugins)
    return _cache["plugins"]


def get_plugin(slug: str) -> Plugin | None:
    return load_plugins().get(slug)
