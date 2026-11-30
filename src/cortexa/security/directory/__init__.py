"""目录同步：适配器注册表 + 通用引擎。

新增三方系统时，在本模块导入其适配器并注册即可，引擎无需改动。
"""

from .base import (
    DirectoryAccount,
    DirectoryDepartment,
    DirectoryScope,
    get_adapter,
    register_adapter,
    registered_codes,
)
from .dms import DmsDirectoryAdapter
from .sync import (
    ensure_provider_membership,
    list_sync_runs,
    resolve_workspace_binding,
    sync_departments,
    sync_provider,
)

register_adapter(DmsDirectoryAdapter())

__all__ = [
    "DirectoryAccount",
    "DirectoryDepartment",
    "DirectoryScope",
    "get_adapter",
    "register_adapter",
    "registered_codes",
    "ensure_provider_membership",
    "resolve_workspace_binding",
    "sync_departments",
    "sync_provider",
    "list_sync_runs",
]
