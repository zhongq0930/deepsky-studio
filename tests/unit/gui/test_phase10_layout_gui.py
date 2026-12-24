"""第十期：GUI 配置页的旧目录迁移入口（offscreen）。"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")

from deepsky_studio.app.composition import build_container  # noqa: E402
from deepsky_studio.gui import GuiFacade, SetupSpec  # noqa: E402
from deepsky_studio.gui import pages as gui_pages  # noqa: E402
from deepsky_studio.gui.app import MainWindow  # noqa: E402


def make_window(tmp_path):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    container = build_container(tmp_path / "data" / "library.db")
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier",)))
    return app, facade, MainWindow(facade)


def test_config_page_previews_and_migrates_legacy_layout(tmp_path, monkeypatch):
    app, facade, window = make_window(tmp_path)
    try:
        legacy = facade.roots.legacy_session_dir("M42", "2026-12-19", "seestar-s50")
        legacy.mkdir(parents=True)
        (legacy / "a.fit").write_bytes(b"x")
        new = facade.roots.session_dir("M42", "2026-12-19", "seestar-s50")

        page = window.pages["配置"]
        page.reload()
        assert page.layout_button.text() == "迁移旧目录…"
        assert page.layout_undo_button.text() == "撤销迁移"

        monkeypatch.setattr(gui_pages, "_confirm", lambda *args, **kwargs: False)
        page.layout_button.click()
        text = page.roots_status.text()
        assert "待迁移 1 个目录" in text and str(legacy) in text
        assert legacy.is_dir() and not new.exists()

        monkeypatch.setattr(gui_pages, "_confirm", lambda *args, **kwargs: True)
        page.layout_button.click()
        assert "已迁移 1 个目录" in page.roots_status.text()
        assert new.is_dir() and not legacy.exists()

        page.undo_layout()
        assert legacy.is_dir() and not new.exists()
        assert "已回滚 1 个目录" in page.roots_status.text()
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_organize_page_has_layout_entry(tmp_path):
    app, facade, window = make_window(tmp_path)
    try:
        page = window.pages["素材整理"]
        assert page.layout_button.text() == "迁移旧目录…"
    finally:
        window.close()
        facade.close()
        assert app is not None
