"""GUI 测试统一前置：未安装 PySide6 时整目录跳过，核心（非 GUI）测试仍可运行。

0.6.1：PySide6 不再是安装依赖，`deepsky` 发布物也不含 GUI。
"""
from __future__ import annotations

import importlib.util

try:
    _has_pyside = importlib.util.find_spec("PySide6") is not None
except ImportError:      # 安装损坏或导入被策略拦截：同样按“没有 GUI”处理
    _has_pyside = False

if not _has_pyside:      # pragma: no cover - 取决于环境
    collect_ignore_glob = ["*.py"]
