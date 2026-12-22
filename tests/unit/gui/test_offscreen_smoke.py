"""第五期：GUI offscreen 冒烟（无显示环境可跑；未装 PySide6 则跳过）。"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")

from deepsky_studio.app.composition import build_container  # noqa: E402
from deepsky_studio.gui import GuiFacade, SetupSpec  # noqa: E402
from deepsky_studio.gui.app import PAGE_TITLES, MainWindow  # noqa: E402


def test_main_window_builds_five_pages_offscreen(tmp_path):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    container = build_container(tmp_path / "data" / "library.db")
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier",)))

    window = MainWindow(facade)
    try:
        assert window.tabs.count() == 5
        titles = tuple(window.tabs.tabText(i) for i in range(window.tabs.count()))
        assert titles == PAGE_TITLES
        window.refresh_all()
        assert window.pages["计划"].table.rowCount() == 0
        assert window.pages["配置"].table.rowCount() >= 2
    finally:
        window.close()
        facade.close()
        assert app is not None
