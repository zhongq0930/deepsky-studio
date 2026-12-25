"""0.5.1：首启向导可读性（对比度/像素）与可编辑性。"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QLabel,
    QLineEdit,
)

from deepsky_studio.app.composition import build_container  # noqa: E402
from deepsky_studio.gui.app import SetupWizard  # noqa: E402
from deepsky_studio.gui.facade import GuiFacade, SetupSpec  # noqa: E402
from deepsky_studio.gui.theme import (  # noqa: E402
    DARK,
    LIGHT,
    contrast_ratio,
    relative_luminance,
)


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app
    assert app is not None


@pytest.fixture()
def wizard(tmp_path, qt_app, monkeypatch):
    monkeypatch.setenv("DEEPSKY_GUI_CONFIG", str(tmp_path / "gui-config"))
    container = build_container(tmp_path / "data" / "library.db")
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier", "ngc")))
    wiz = SetupWizard(facade)
    yield wiz
    wiz.close()
    facade.close()


def dark_palette() -> QPalette:
    palette = QPalette()
    for role, value in (
        (QPalette.ColorRole.Window, "#202020"),
        (QPalette.ColorRole.WindowText, "#ffffff"),
        (QPalette.ColorRole.Base, "#202020"),
        (QPalette.ColorRole.Text, "#ffffff"),
        (QPalette.ColorRole.Button, "#2a2a2a"),
        (QPalette.ColorRole.ButtonText, "#ffffff"),
    ):
        palette.setColor(role, QColor(value))
    return palette


def pixel_stats(widget) -> dict:
    widget.ensurePolished()
    image = widget.grab().toImage()
    dark = bright = total = 0
    unique: set[str] = set()
    for y in range(0, image.height(), 2):
        for x in range(0, image.width(), 2):
            color = image.pixelColor(x, y)
            unique.add(color.name())
            total += 1
            luminance = relative_luminance(color)
            if luminance < 0.2:
                dark += 1
            elif luminance > 0.8:
                bright += 1
    return {"dark": dark, "bright": bright, "total": total, "unique": len(unique)}


def test_wizard_pages_build_with_non_empty_text(wizard):
    assert wizard.site_page.title() == "站点"
    assert wizard.device_page.title() == "设备与星表"
    labels = [label.text() for label in wizard.site_page.findChildren(QLabel)
              if label.text().strip()]
    assert "名称" in labels and "时区" in labels
    device_texts = [label.text() for label in wizard.device_page.findChildren(QLabel)
                    if label.text().strip()]
    assert any("星表" in text for text in device_texts)
    assert wizard._catalog_boxes      # 星表页有可勾选列表


def test_site_inputs_are_editable_and_accept_text(wizard):
    for edit in (wizard.name_edit, wizard.tz_edit):
        assert edit.isReadOnly() is False
        assert edit.isEnabled() is True
    assert wizard.lat_spin.isEnabled() and wizard.lat_spin.lineEdit().isReadOnly() is False
    assert wizard.lon_spin.isEnabled() and wizard.lon_spin.lineEdit().isReadOnly() is False
    assert wizard.bortle_spin.isEnabled()

    wizard.name_edit.setText("临时测试站点")
    wizard.tz_edit.setText("Asia/Shanghai")
    wizard.lat_spin.setValue(31.2304)
    wizard.lon_spin.setValue(121.4737)
    wizard.bortle_spin.setValue(8)
    assert wizard.name_edit.text() == "临时测试站点"
    assert wizard.lat_spin.value() == pytest.approx(31.2304)
    assert wizard.bortle_spin.value() == 8


def test_star_page_controls_enabled_and_toggleable(wizard):
    assert wizard.device_combo.isEnabled()
    for catalog_id, box in wizard._catalog_boxes.items():
        assert box.isEnabled(), catalog_id
        box.setChecked(False)
        assert box.isChecked() is False
        box.setChecked(True)


def test_wizard_rejects_empty_site_name_or_timezone(wizard):
    wizard.setCurrentId(0)
    wizard.name_edit.setText("   ")
    assert wizard.validateCurrentPage() is False
    assert "站点名" in wizard.site_error.text()

    wizard.name_edit.setText("北京")
    wizard.tz_edit.setText("")
    assert wizard.validateCurrentPage() is False
    assert "时区" in wizard.site_error.text()

    wizard.tz_edit.setText("Asia/Shanghai")
    assert wizard.validateCurrentPage() is True
    assert wizard.site_error.text() == ""


def _label_contrast(page) -> list[float]:
    page.ensurePolished()
    page.grab()
    ratios = []
    for label in page.findChildren(QLabel):
        palette = label.palette()
        ratios.append(contrast_ratio(palette.color(QPalette.ColorRole.WindowText),
                                     palette.color(QPalette.ColorRole.Window)))
    return ratios


def test_wizard_labels_have_contrast_in_light_and_dark(wizard, qt_app, tmp_path):
    original = qt_app.palette()
    try:
        for index, (palette, theme) in enumerate(((original, LIGHT),
                                                  (dark_palette(), DARK))):
            qt_app.setPalette(palette)
            container = build_container(tmp_path / f"contrast-{index}.db")
            try:
                facade = GuiFacade(container)
                facade.setup(SetupSpec(catalogs=("messier",)))
                wiz = SetupWizard(facade)
                try:
                    wiz.show()
                    for page in (wiz.site_page, wiz.device_page):
                        ratios = _label_contrast(page)
                        assert ratios and min(ratios) >= 4.5, (theme.name, min(ratios))
                    edit = wiz.name_edit
                    edit.ensurePolished()
                    pair = contrast_ratio(
                        edit.palette().color(QPalette.ColorRole.Text),
                        edit.palette().color(QPalette.ColorRole.Base))
                    assert pair >= 4.5, (theme.name, pair)
                finally:
                    wiz.close()
            finally:
                facade.close()
    finally:
        qt_app.setPalette(original)


def test_wizard_render_is_not_blank_in_light_and_dark(wizard, qt_app, tmp_path):
    original = qt_app.palette()
    try:
        for index, palette in enumerate((original, dark_palette())):
            qt_app.setPalette(palette)
            container = build_container(tmp_path / f"render-{index}.db")
            try:
                facade = GuiFacade(container)
                facade.setup(SetupSpec(catalogs=("messier",)))
                wiz = SetupWizard(facade)
                try:
                    wiz.show()
                    for page in (wiz.site_page, wiz.device_page):
                        stats = pixel_stats(page)
                        assert stats["unique"] >= 5
                        # 有文字像素（浅色主题下是深色像素，深色主题下是亮色像素）
                        assert max(stats["dark"], stats["bright"]) > 100, stats
                        # 整页不能只有一种颜色（纯白/纯黑）
                        assert stats["unique"] > 2, stats
                finally:
                    wiz.close()
            finally:
                facade.close()
    finally:
        qt_app.setPalette(original)


def test_gui_config_env_selects_data_root(tmp_path, monkeypatch):
    from deepsky_studio.gui import __main__ as gui_main

    config_root = tmp_path / "gui-config"
    monkeypatch.setenv("DEEPSKY_GUI_CONFIG", str(config_root))
    captured = {}

    def fake_run_gui(container):
        captured["db"] = str(container.db.path)
        captured["root"] = str(container.roots.root)
        return 0

    monkeypatch.setattr("deepsky_studio.gui.app.run_gui", fake_run_gui)

    assert gui_main.main([]) == 0
    assert captured["root"] == str(config_root.resolve())
    assert captured["db"].startswith(str(config_root.resolve()))
    assert (config_root / "library.db").is_file()
