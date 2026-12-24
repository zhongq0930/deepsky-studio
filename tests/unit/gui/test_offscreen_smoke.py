"""第五/八期：GUI offscreen 冒烟（无显示环境可跑；未装 PySide6 则跳过）。"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")

from deepsky_studio.app.composition import build_container  # noqa: E402
from deepsky_studio.gui import GuiFacade, SetupSpec  # noqa: E402
from deepsky_studio.gui.app import PAGE_TITLES, MainWindow  # noqa: E402


def make_window(tmp_path):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    container = build_container(tmp_path / "data" / "library.db")
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier",)))
    return app, facade, MainWindow(facade)


def test_main_window_builds_eight_pages_offscreen(tmp_path):
    app, facade, window = make_window(tmp_path)
    try:
        assert window.tabs.count() == 8
        titles = tuple(window.tabs.tabText(i) for i in range(window.tabs.count()))
        assert titles == PAGE_TITLES
        window.refresh_all()
        assert window.pages["计划"].table.rowCount() == 0
        assert window.pages["配置"].table.rowCount() >= 2
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_write_pages_expose_main_chain_buttons(tmp_path):
    app, facade, window = make_window(tmp_path)
    try:
        organize = window.pages["素材整理"]
        assert organize.preview_button.text() == "预览"
        assert organize.apply_button.text() == "确认执行"
        assert organize.undo_button.text() == "撤销上次整理"
        assert organize.index_button.text() == "仅入库/索引"

        screen = window.pages["筛片"]
        assert screen.export_button.text() == "导出筛片清单"
        assert screen.backfill_button.text() == "回填结果 CSV"

        plan = window.pages["计划"]
        assert plan.preview_button.text() == "预览（dry-run）"
        assert plan.apply_button.text() == "应用到计划"
        plan.reload()
        assert plan.device_combo.count() >= 1

        advanced = window.pages["高级"]
        assert advanced.group_button.text() == "分组预览（可选）"
        advanced.group_preview()
        assert "groups=" in advanced.status.text() or "分组预览" in advanced.status.text()
    finally:
        window.close()
        facade.close()
        assert app is not None
