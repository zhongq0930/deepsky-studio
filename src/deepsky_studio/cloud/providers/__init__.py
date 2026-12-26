"""网盘 Provider 注册表（pan-cleaner 合并后的单入口）。

约定：
1. 每个网盘一个模块（`baidu` / `local` / `115`），实现 `configure(data_dir)` 与
   `main(argv)`；`argv` 是去掉 `deepsky cloud <网盘>` 之后的参数。
2. 模块按需导入：`from deepsky_studio.cloud.providers import baidu` 仍然可用，
   但包导入本身不会加载 `requests` 等可选依赖。
3. 网盘数据统一落在 `<数据根>/cloud/<网盘>/`，由 CLI 在调用前 `configure`。

新增网盘：在本目录新建 `<name>.py`，在 `_MODULES` 注册，并让模块暴露
`REQUIRES`（可选依赖名元组）与 `configure(data_dir)`。
"""
from __future__ import annotations

import importlib

_MODULES = {
    "baidu": ".baidu",
    "local": ".local",
    "115": ".p115",   # 预留：尚未实现（按文件名去重，非 md5）
}


def available() -> tuple[str, ...]:
    return tuple(_MODULES)


def load(name: str):
    """按名字导入网盘模块（不检查可选依赖）。"""
    if name not in _MODULES:
        raise KeyError(name)
    return importlib.import_module(_MODULES[name], __name__)


def __getattr__(name: str):
    for module_name in _MODULES.values():
        if name == module_name.lstrip("."):
            return importlib.import_module(module_name, __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["available", "load"]
