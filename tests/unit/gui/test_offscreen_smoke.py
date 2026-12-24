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


def test_main_window_builds_main_pages_offscreen(tmp_path):
    app, facade, window = make_window(tmp_path)
    try:
        assert window.tabs.count() == 6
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
        assert facade.storage_configured() is False
        organize = window.pages["素材整理"]
        assert organize.preview_button.text() == "预览"
        assert organize.apply_button.text() == "确认执行"
        assert organize.undo_button.text() == "撤销上次整理"
        assert organize.index_button.text() == "仅入库/索引"
        assert "尚未配置" in organize.status.text()

        screen = window.pages["筛片"]
        assert screen.export_button.text() == "导出筛片清单"
        assert screen.backfill_button.text() == "回填结果 CSV"

        plan = window.pages["计划"]
        assert plan.preview_button.text() == "预览（dry-run）"
        assert plan.apply_button.text() == "应用到计划"
        plan.reload()
        assert plan.device_combo.count() >= 1

        advanced = window.pages["高级"]
        assert advanced.batch_button.text() == "WBPP 批量筛片（可选）"
        advanced.pi_preview()
        assert "WBPP 账本" in advanced.status.text() or "没有可用" in advanced.status.text()
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_organize_page_saves_roots_and_shows_preflight_paths(tmp_path):
    import numpy as np
    from astropy.io import fits

    app, facade, window = make_window(tmp_path)
    try:
        page = window.pages["素材整理"]
        vault = tmp_path / "vault"
        page.vault_edit.setText(str(vault))
        page.save_roots_button.click()
        assert facade.roots.vault_root == vault.resolve()
        # 主链路不再有独立 workspace：workspace 与 vault 同根
        assert facade.roots.workspace_root == vault.resolve()
        assert "已保存" in page.status.text()

        config = window.pages["配置"]
        config.reload()
        assert config.vault_edit.text() == str(vault.resolve())

        # 源目录 = vault：应给出带路径的阻止提示
        source = tmp_path / "shots"
        source.mkdir()
        hdu = fits.PrimaryHDU(data=np.zeros((4, 4), dtype=np.int16))
        hdu.header["OBJECT"] = "M42"
        hdu.writeto(source / "a.fit")
        page.vault_edit.setText(str(source))
        page.save_roots_button.click()
        page.source_edit.setText(str(source))
        page.preview()

        text = page.status.text()
        assert "预检结果" in text
        assert str(source.resolve()) in text
        assert "仅入库/索引" in text
    finally:
        window.close()
        facade.close()
        assert app is not None
