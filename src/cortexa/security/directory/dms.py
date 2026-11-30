"""DMS（奔达经销商管理系统）目录适配器。

实测（2026-11）：`getAccountList` 返回 ``{status, code, data:{total, list}}``，
列表项包含 ``pwd`` / ``salt`` / ``openid`` 等敏感字段，必须白名单过滤。
实测 `employed`：参数 1=在职（返回体字段=1）、2=离职（返回体字段=0）。
以服务端筛选结果为准，不拿返回字段反推在职状态。
"""

import asyncio
import secrets
import time

import httpx

from ..dms import dms_configured, dms_settings, dms_sign

_NONCE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
# 只保留同步需要的字段；pwd/salt/openid/avatar 等一律丢弃
_KEEP_FIELDS = (
    "type",
    "employed",
    "status",
    "department_id",
    "distributor_id",
    "store_id",
    "store_name",
    "role_name",
    "update_time",
)


def _truthy(value) -> bool:
    return value is True or str(value).lower() == "true"


class DmsDirectoryAdapter:
    code = "dms"

    async def list_accounts(self, config: dict, scope):
        from .base import DirectoryAccount

        if not dms_configured():
            raise ValueError("DMS 单点登录未配置，无法同步")
        base, key, secret = dms_settings()
        page_size = max(1, min(int(config.get("page_size") or 100), 200))
        interval = max(0.0, float(config.get("interval_ms") or 250) / 1000)
        params = {
            "type": int(scope.get("type", 1)),
            "employed": int(scope.get("employed", 1)),
        }
        accounts: list[DirectoryAccount] = []
        page = 1
        while True:
            payload = await self._call(
                base, key, secret, "getAccountList", {**params, "page": page, "size": page_size}
            )
            rows = payload.get("list") or []
            total = int(payload.get("total") or 0)
            for row in rows:
                account = self._normalize(row)
                if account is not None:
                    accounts.append(account)
            fetched = (page - 1) * page_size + len(rows)
            if not rows or fetched >= total or page >= 200:
                break
            page += 1
            if interval:
                await asyncio.sleep(interval)
        return accounts

    async def list_departments(self, config: dict, scope):
        from .base import DirectoryDepartment

        if not dms_configured():
            raise ValueError("DMS 单点登录未配置，无法同步")
        base, key, secret = dms_settings()
        payload = await self._call(base, key, secret, "getDepartmentList", {"page": 1, "size": 200})
        rows = payload.get("list") or []
        departments: list[DirectoryDepartment] = []
        for row in rows:
            # 只同步平台部门；经销商/门店的部门由 distributor_id/store_id 圈定
            if row.get("distributor_id") or row.get("store_id"):
                continue
            subject = str(row.get("id") or "").strip()
            name = str(row.get("name") or "").strip()
            if not subject or not name:
                continue
            departments.append(
                DirectoryDepartment(
                    subject=subject,
                    name=name,
                    code=str(row.get("code") or "").strip() or None,
                    attributes={"type": row.get("type")} if row.get("type") is not None else {},
                )
            )
        return departments

    async def _call(self, base: str, key: str, secret: str, subm: str, params: dict) -> dict:
        nonce = "".join(secrets.choice(_NONCE_ALPHABET) for _ in range(16))
        timestamp = str(int(time.time()))
        values = [key, nonce, timestamp, secret] + [str(v) for v in params.values()]
        form = {k: str(v) for k, v in params.items()}
        form.update(
            {
                "dmsKey": key,
                "nonceStr": nonce,
                "timeStamp": timestamp,
                "sign": dms_sign(*values),
            }
        )
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
                resp = await client.post(
                    f"{base}?m=api&subm={subm}",
                    data=form,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
        except httpx.HTTPError:
            raise ValueError("DMS 服务暂不可用，请稍后重试") from None
        if resp.status_code != 200:
            raise ValueError(f"DMS 服务返回 HTTP {resp.status_code}")
        try:
            body = resp.json()
        except ValueError:
            raise ValueError("DMS 响应格式异常，请稍后重试") from None
        if not _truthy(body.get("status")):
            code = body.get("code")
            if code == 5001:
                raise ValueError("DMS 接口签名配置有误，请联系管理员")
            raise ValueError(f"DMS 接口失败：{body.get('msg') or code}")
        data = body.get("data")
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _normalize(row: dict):
        from .base import DirectoryAccount

        subject = str(row.get("id") or "").strip()
        name = str(row.get("name") or "").strip()
        if not subject or not name:
            return None
        mobile = str(row.get("mobile") or "").strip() or None
        attributes = {k: row.get(k) for k in _KEEP_FIELDS if row.get(k) is not None}
        return DirectoryAccount(
            subject=subject,
            display_name=name,
            mobile=mobile,
            active=True,  # 由服务端 employed 筛选保证
            attributes=attributes,
        )
