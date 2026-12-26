"""网盘工具（可选依赖 `cloud`）。

`deepsky cloud <网盘> <命令>` 把 pan-cleaner 的 Provider 收进单一入口；
本包导入时不加载 `requests`，未安装 cloud 组只影响 `deepsky cloud`。
"""
from __future__ import annotations

from .errors import CloudDependencyError, INSTALL_HINT, require_module
from .providers import available, load

__all__ = [
    "CloudDependencyError",
    "INSTALL_HINT",
    "available",
    "load_provider",
    "require_module",
]


def load_provider(name: str):
    """导入网盘模块并检查它的可选依赖；未知网盘抛 KeyError。"""
    module = load(name)
    for dependency in getattr(module, "REQUIRES", ()):
        require_module(dependency)
    return module
