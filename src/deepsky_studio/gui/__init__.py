"""GUI 层：PySide6 八页 + 首启向导（第八期起支持写操作主链路）。

Qt 只在 gui.app / gui.pages 里 import，门面可脱离 Qt 单测。
"""
from .facade import GuiFacade, SetupSpec

__all__ = ["GuiFacade", "SetupSpec"]
