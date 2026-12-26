"""云端可选依赖错误。

`cloud` 是可选的依赖组（目前只有 `requests`）：不安装时其余命令照常可用，
`deepsky cloud ...` 必须给出可执行的安装提示，而不是抛裸的 ImportError。
"""
from __future__ import annotations

import importlib

INSTALL_HINT = 'pip install -e ".[cloud]"'


class CloudDependencyError(RuntimeError):
    """可选依赖缺失或网盘命令不可用。"""


def require_module(name: str):
    """导入可选依赖；缺失时抛带安装提示的 CloudDependencyError。"""
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        missing = getattr(exc, "name", "") or ""
        if not missing or missing == name or missing.startswith(name + "."):
            raise CloudDependencyError(
                f"缺少可选依赖 {name}；请先安装 cloud 组：{INSTALL_HINT}"
            ) from exc
        raise
