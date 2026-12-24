"""进度与取消协议（第十一期）：CLI 与 GUI 共用同一套 service 回调。

- `ProgressEvent` 只带展示所需字段：phase / processed / total / current_path / message；
- total > 0 表示可预知总量（先预扫描），total == 0 表示不定进度；
- 取消是协作式的：service 每处理一个条目检查一次 `cancel`，当前条目做完才停，
  已写入的 JSONL 日志保持完整，可以撤销。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class ProgressEvent:
    phase: str
    processed: int = 0
    total: int = 0
    current_path: str = ""
    message: str = ""


ProgressCallback = Callable[[ProgressEvent], None]


def report(progress: ProgressCallback | None, phase: str, processed: int,
           total: int, current_path: str | Path | None = "",
           message: str = "") -> None:
    """发一条进度；`progress is None` 时静默（CLI --json / 无 GUI 场景）。"""
    if progress is None:
        return
    progress(ProgressEvent(phase=phase, processed=int(processed), total=int(total),
                           current_path=str(current_path or ""), message=message))


def is_cancelled(cancel) -> bool:
    """兼容三种写法：CancelToken（cancelled()）、带 cancelled 属性的对象、布尔函数。"""
    if cancel is None:
        return False
    value = getattr(cancel, "cancelled", None)
    if value is not None:
        return bool(value() if callable(value) else value)
    if callable(cancel):
        return bool(cancel())
    return False
