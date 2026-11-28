"""DMS（奔达经销商管理系统）单点登录客户端。

checkLogin 协议对齐生产在跑的 work-item-center（DmsUserClient）：
- POST ``<base-url>?m=api&subm=checkLogin``，application/x-www-form-urlencoded
- 签名：[dmsKey, nonceStr, timeStamp, dmsSecret, 业务参数值] 按字符串序排序后
  直接拼接（不含参数名），SHA1 hex，放入 ``sign`` 字段
- timeStamp 为秒级 epoch；nonceStr 为随机字母数字串
- 成功响应形如 ``{"status": true, "code": 3001, "data": {"userInfo": {...}}}``，
  注意 ``data`` 外层包装，必须先取 ``data`` 再解析

配置走环境变量（/opt/cortexa/.env）：
DMS_SSO_BASE_URL（默认官方网关）、DMS_SSO_KEY、DMS_SSO_SECRET。
"""

import hashlib
import os
import secrets
import time
from typing import Any

import httpx

_DEFAULT_BASE_URL = "https://dms.bendamotor.cn/api.php"
_NONCE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
_SUCCESS_CODE = 3001


def dms_settings() -> tuple[str, str, str]:
    base = os.getenv("DMS_SSO_BASE_URL", _DEFAULT_BASE_URL).strip().rstrip("/")
    key = os.getenv("DMS_SSO_KEY", "").strip()
    secret = os.getenv("DMS_SSO_SECRET", "").strip()
    return base, key, secret


def dms_configured() -> bool:
    _, key, secret = dms_settings()
    return bool(key and secret)


def dms_sign(*values: str) -> str:
    joined = "".join(sorted(values))
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()


async def check_login(token: str) -> dict[str, Any]:
    """用 DMS 登录 token 换取 userInfo 字典。

    失败统一抛 ValueError，message 为可直接展示给用户的文案；
    网络层失败不重试（DMS 网关对高频探测限流）。
    """
    base, key, secret = dms_settings()
    if not (key and secret):
        raise ValueError("DMS 单点登录未配置，请联系管理员")
    nonce = "".join(secrets.choice(_NONCE_ALPHABET) for _ in range(16))
    timestamp = str(int(time.time()))
    sign = dms_sign(key, nonce, timestamp, secret, token)
    form = {
        "dmsKey": key,
        "nonceStr": nonce,
        "timeStamp": timestamp,
        "sign": sign,
        "token": token,
    }
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            resp = await client.post(f"{base}?m=api&subm=checkLogin", data=form)
    except httpx.HTTPError:
        raise ValueError("DMS 服务暂不可用，请稍后从 DMS 重新进入") from None
    if resp.status_code != 200:
        raise ValueError("DMS 服务暂不可用，请稍后从 DMS 重新进入")
    try:
        raw = resp.json()
    except ValueError:
        raise ValueError("DMS 服务响应异常，请稍后重试") from None
    status = raw.get("status")
    ok = status is True or str(status).lower() == "true"
    if not ok and raw.get("code") == 5001:
        # 5001=签名错误：是 Cortexa 侧 key/secret 配置问题，不是用户 token 的锅
        raise ValueError("DMS 单点登录签名配置有误，请联系管理员")
    if not ok or (raw.get("code") is not None and raw.get("code") != _SUCCESS_CODE):
        raise ValueError("DMS 登录已失效，请从 DMS 重新进入")
    user_info = (raw.get("data") or {}).get("userInfo")  # data 外层包装
    if not isinstance(user_info, dict) or not user_info.get("id"):
        raise ValueError("DMS 登录已失效，请从 DMS 重新进入")
    return user_info
