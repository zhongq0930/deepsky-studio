"""GUI 层（第五期）：PySide6 五页 + 首启向导。

Qt 只在 gui.app / gui.pages 里 import，门面可脱离 Qt 单测。
"""
from .facade import GuiFacade, SetupSpec

__all__ = ["GuiFacade", "SetupSpec"]
