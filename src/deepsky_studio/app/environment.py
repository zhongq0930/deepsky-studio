"""运行环境检查（0.5.2）：Python 位数与 64 位提示。

背景：4K 帧（3840×2160 uint16 ≈ 15.8MiB）批量入库需要给单帧像素留缓冲，
32 位进程地址空间只有 ~2GB，必然 `MemoryError`。发布包与 `deepsky verify`
都要明确提示“必须 64 位”。
"""
from __future__ import annotations

import platform
import sys

MIN_BITS = 64


def python_bits() -> int:
    """解释器位数：32 或 64。"""
    return 64 if sys.maxsize > 2**32 else 32


def is_64bit() -> bool:
    return python_bits() >= MIN_BITS


def bitness_warning() -> str:
    """32 位时返回给用户看的明确警告，64 位返回空串。"""
    if is_64bit():
        return ""
    return (
        f"当前是 32 位 Python（{platform.machine() or 'unknown'}），单进程只能用约 2GB 内存，"
        "批量入库 4K 帧会触发 MemoryError；请改用 64 位 Python 或 64 位发布包。"
    )


def describe() -> dict:
    """verify 用的一行环境摘要。"""
    return {
        "python_bits": python_bits(),
        "machine": platform.machine(),
        "platform": platform.platform(),
        "warning": bitness_warning(),
    }
