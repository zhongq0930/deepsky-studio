"""第十二期 GUI：主链路只用 vault、库路径检查/重新定位入口、无 workspace 走通整理+筛片+回填。"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

import numpy as np  # noqa: E402
from astropy.io import fits  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepsky_studio.app.composition import build_container  # noqa: E402
from deepsky_studio.gui import GuiFacade, SetupSpec  # noqa: E402
from deepsky_studio.gui import pages as gui_pages  # noqa: E402
from deepsky_studio.gui.app import PAGE_TITLES, MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app
    assert app is not None


def write_fits(path: Path, value: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    hdu.header["OBJECT"] = "M42"
    hdu.header["FILTER"] = "HA"
    hdu.header["EXPTIME"] = 600.0
    hdu.header["DATE-OBS"] = "2026-12-19T15:00:00"
    hdu.header["INSTRUME"] = "seestar-s50"
    hdu.header["GAIN"] = 100
    hdu.header["BINNING"] = 2
    hdu.writeto(path, overwrite=True)


def make_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    container = build_container(tmp_path / "data" / "library.db")
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier",)))
    window = MainWindow(facade)
    return app, facade, window


def test_main_pages_are_converged(qt_app, tmp_path):
    app, facade, window = make_window(tmp_path)
    try:
        assert PAGE_TITLES == ("素材整理", "筛片", "进度", "计划", "配置", "高级")
        assert list(window.pages) == list(PAGE_TITLES)
        assert not hasattr(window.pages["素材整理"], "workspace_edit")
        assert not hasattr(window.pages["配置"], "workspace_edit")
        assert window.pages["配置"].path_check_button.text() == "检查库路径"
        assert window.pages["配置"].rebase_button.text() == "重新定位根目录…"
        assert window.pages["素材整理"].path_check_button.text() == "检查库路径"
        assert window.pages["素材整理"].rebase_button.text() == "重新定位根目录…"
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_main_chain_without_workspace(qt_app, tmp_path):
    """只有 源目录 + vault 时，整理 → 导出筛片清单 → 回填 全通。"""
    app, facade, window = make_window(tmp_path)
    try:
        vault = tmp_path / "vault"
        settings = facade.save_vault_root(str(vault))
        assert settings["vault_root"] == str(vault.resolve())
        assert facade.roots.workspace_root == vault.resolve()

        source = tmp_path / "inbox"
        write_fits(source / "a.fit")
        organized = facade.organize_apply(str(source), "seestar-s50", index=True)
        assert organized["moved"] == 1
        group = (vault / "targets" / "M42" / "seestar-s50" / "2026-12-19"
                 / "HA_600s_g100_b2")
        assert (group / "a.fit").is_file()
        assert facade.library_rows()[0]["frames"] == 1

        export = facade.screen_export()
        assert export["rows"] == 1
        assert Path(export["path"]).is_file()

        result_csv = Path(export["path"]).with_name("screen_result.csv")
        result_csv.write_text("File,Status\na.fit,1\n", encoding="utf-8")
        data = facade.screen_backfill(str(result_csv))
        assert data["matched"] == 1 and data["accepted"] == 1
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_config_path_check_reports_missing_vault_without_creating_it(qt_app, tmp_path):
    app, facade, window = make_window(tmp_path)
    try:
        vault = tmp_path / "vault"
        facade.save_vault_root(str(vault))
        page = window.pages["配置"]
        page.reload()
        shutil.rmtree(vault)

        page.path_check_button.click()

        text = page.roots_status.text()
        assert "不存在" in text or "不会自动新建" in text
        assert not vault.exists()        # 检查不得新建 vault
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_config_rebase_button_previews_then_relocates(qt_app, tmp_path, monkeypatch):
    app, facade, window = make_window(tmp_path)
    try:
        old = tmp_path / "vault"
        facade.save_vault_root(str(old))
        new = tmp_path / "vault-new"
        new.mkdir()

        monkeypatch.setattr(gui_pages.QFileDialog, "getExistingDirectory",
                            lambda *args, **kwargs: str(new))
        confirms: list[str] = []

        def fake_confirm(parent, title, text):
            confirms.append(text)
            return True

        monkeypatch.setattr(gui_pages, "_confirm", fake_confirm)
        page = window.pages["配置"]
        page.reload()
        page.rebase_button.click()

        assert confirms and "只替换路径前缀" in confirms[0]
        assert facade.roots.vault_root == new.resolve()
        assert "已更新数据库" in page.roots_status.text()
    finally:
        window.close()
        facade.close()
        assert app is not None
