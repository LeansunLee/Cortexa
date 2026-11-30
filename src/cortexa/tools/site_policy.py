"""联网搜索的站点收敛策略。

配置挂在工具记录上（``t_tools.config.site_policy``），工作空间内所有 Agent
共享一份。策略只作用于**结果级**：请求仍照常发给搜索服务，返回后逐条按
域名过滤。

为什么放在结果级而不是查询语法：实测 searxng 的 ``site:a OR site:b`` 与
``!site:x`` 都不生效（多域名与排除语法会漏），只有单个 ``site:`` 有效；
而各 provider 的返回格式不同，统一的过滤点只能放在结果解析处。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

MODE_UNRESTRICTED = "unrestricted"
MODE_ALLOWLIST = "allowlist"
MODE_BLOCKLIST = "blocklist"
MODES = (MODE_UNRESTRICTED, MODE_ALLOWLIST, MODE_BLOCKLIST)

# 权威新闻 + 摩托车/出行行业站点，作为白名单预设
PRESET_DOMAINS = (
    # 权威新闻
    "sina.com", "163.com", "qq.com", "cctv.com", "people.com.cn",
    "chinanews.com.cn", "xinhuanet.com", "cnr.cn", "thepaper.cn", "yicai.com",
    # 摩托车 / 出行行业
    "36kr.com", "yiche.com", "d1ev.com", "gasgoo.com", "autohome.com.cn",
    "bitauto.com", "xcar.com.cn", "motorcycle.com.cn",
)


@dataclass
class SitePolicy:
    """解析后的站点策略。domains 为空且 mode=allowlist 时退化为 unrestricted。"""

    mode: str = MODE_UNRESTRICTED
    domains: tuple[str, ...] = ()
    include_subdomains: bool = True
    extra: dict = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return self.mode in (MODE_ALLOWLIST, MODE_BLOCKLIST) and bool(self.domains)

    def allows(self, url: str) -> bool:
        """该 URL 是否通过策略。"""
        if not self.active:
            return True
        host = _host_of(url)
        if not host:
            return self.mode == MODE_BLOCKLIST
        hit = _matches(host, self.domains, self.include_subdomains)
        if self.mode == MODE_ALLOWLIST:
            return hit
        return not hit


def _host_of(url: str) -> str:
    try:
        parsed = urlparse(url)
    except ValueError:
        return ""
    host = (parsed.hostname or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _normalize_domain(raw: str) -> str:
    value = (raw or "").strip().lower()
    value = re.sub(r"^https?://", "", value)
    value = value.split("/")[0].split("?")[0].split(":")[0]
    if value.startswith("*."):
        value = value[2:]
    if value.startswith("www."):
        value = value[4:]
    return value.strip(".")


def _matches(host: str, domains, include_subdomains: bool) -> bool:
    """按域名标签边界匹配，避免 sina.com 命中 sina.com.evil.com。"""
    if not host:
        return False
    for raw in domains:
        domain = _normalize_domain(raw)
        if not domain:
            continue
        if host == domain:
            return True
        if include_subdomains and host.endswith("." + domain):
            return True
    return False


def parse_policy(config: dict | None) -> SitePolicy:
    """从 t_tools.config 读取站点策略；缺省或格式异常时为不限。"""
    if not isinstance(config, dict):
        return SitePolicy()
    raw = config.get("site_policy")
    if not isinstance(raw, dict):
        return SitePolicy()
    mode = str(raw.get("mode") or MODE_UNRESTRICTED).strip().lower()
    if mode not in MODES:
        mode = MODE_UNRESTRICTED
    domains = tuple(
        d for d in (dict.fromkeys(_normalize_domain(x) for x in (raw.get("domains") or []))) if d
    )
    include_subdomains = bool(raw.get("include_subdomains", True))
    policy = SitePolicy(mode=mode, domains=domains, include_subdomains=include_subdomains)
    if policy.mode == MODE_ALLOWLIST and not policy.domains:
        # 白名单为空等于没配，退回不限而不是过滤掉全部结果
        policy.mode = MODE_UNRESTRICTED
    return policy


def policy_to_config(policy: SitePolicy) -> dict:
    return {
        "mode": policy.mode,
        "domains": list(policy.domains),
        "include_subdomains": policy.include_subdomains,
    }


def env_policy() -> SitePolicy:
    """环境变量兜底（无工具配置时）：WEB_SEARCH_SITE_MODE / WEB_SEARCH_SITE_DOMAINS。"""
    mode = (os.getenv("WEB_SEARCH_SITE_MODE") or MODE_UNRESTRICTED).strip().lower()
    raw = os.getenv("WEB_SEARCH_SITE_DOMAINS") or ""
    domains = tuple(d for d in (dict.fromkeys(_normalize_domain(x) for x in raw.split(","))) if d)
    policy = SitePolicy(mode=mode, domains=domains, include_subdomains=True)
    if policy.mode == MODE_ALLOWLIST and not policy.domains:
        policy.mode = MODE_UNRESTRICTED
    return policy
