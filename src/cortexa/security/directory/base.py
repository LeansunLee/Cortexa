"""目录同步（Directory Sync）通用契约。

适配器只负责「把三方系统的账号目录拉成统一结构」，同步策略（匹配、建号、
授权、停用、报告）全部由 `sync.py` 的引擎实现。新增一个三方系统时，只需
实现 `DirectoryAdapter` 并注册，无需改引擎。
"""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class DirectoryAccount:
    """统一后的目录账号。只保留同步需要的白名单字段。

    适配器禁止把口令、盐、openid 等敏感字段放进 attributes。
    """

    subject: str
    display_name: str
    mobile: str | None = None
    email: str | None = None
    active: bool = True
    attributes: dict = field(default_factory=dict)


@dataclass
class DirectoryScope:
    """同步范围。语义由适配器解释，未识别的键应被忽略而不是报错。"""

    values: dict = field(default_factory=dict)

    def get(self, key: str, default=None):
        return self.values.get(key, default)


@dataclass
class DirectoryDepartment:
    """统一后的目录部门。subject 是三方系统里的部门 ID。"""

    subject: str
    name: str
    code: str | None = None
    attributes: dict = field(default_factory=dict)


class DirectoryAdapter(Protocol):
    code: str

    async def list_accounts(self, config: dict, scope: DirectoryScope) -> list[DirectoryAccount]:
        """拉取范围内的全部账号（包含内部分页与限速）。"""
        ...

    async def list_departments(self, config: dict, scope: DirectoryScope) -> list[DirectoryDepartment]:
        """拉取部门目录；不支持的组织型身份源可返回空列表。"""
        ...


_ADAPTERS: dict[str, DirectoryAdapter] = {}


def register_adapter(adapter: DirectoryAdapter) -> DirectoryAdapter:
    _ADAPTERS[adapter.code] = adapter
    return adapter


def get_adapter(code: str) -> DirectoryAdapter | None:
    return _ADAPTERS.get(code)


def registered_codes() -> list[str]:
    return sorted(_ADAPTERS)
