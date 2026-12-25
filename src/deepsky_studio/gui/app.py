"""GUI 主窗口与首启向导（0.5.1：显式主题，浅色/深色都可读）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMainWindow,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

from .facade import GuiFacade, SetupSpec
from .pages import (
    AdvancedPage,
    OrganizePage,
    ScreenPage,
    build_config_page,
    build_plan_page,
    build_progress_page,
)
from .theme import apply_palette_recursive, apply_theme, build_palette

PAGE_TITLES = ("素材整理", "筛片", "进度", "计划", "配置", "高级")


class SetupWizard(QWizard):
    """首启向导：站点 → 设备与星表，两步完成。

    0.5.1 修复：不再依赖继承的 palette，向导与每页都显式设置成对的前景/背景色；
    输入控件显式保持可编辑，并补齐 tab 顺序与基本校验。
    """

    def __init__(self, facade, parent=None):
        super().__init__(parent)
        self._facade = facade
        self.setWindowTitle("首次运行向导")
        self.resize(480, 360)

        self.site_page = QWizardPage()
        self.site_page.setTitle("站点")
        site_form = QFormLayout(self.site_page)
        self.name_edit = QLineEdit("默认站点")
        self.lat_spin = QDoubleSpinBox()
        self.lat_spin.setRange(-90, 90)
        self.lat_spin.setDecimals(4)
        self.lat_spin.setValue(39.9)
        self.lon_spin = QDoubleSpinBox()
        self.lon_spin.setRange(-180, 180)
        self.lon_spin.setDecimals(4)
        self.lon_spin.setValue(116.4)
        self.tz_edit = QLineEdit("Asia/Shanghai")
        self.bortle_spin = QSpinBox()
        self.bortle_spin.setRange(1, 9)
        self.bortle_spin.setValue(7)
        for widget in (self.name_edit, self.lat_spin, self.lon_spin,
                       self.tz_edit, self.bortle_spin):
            widget.setEnabled(True)
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.name_edit.setReadOnly(False)
        self.tz_edit.setReadOnly(False)
        self.name_edit.setPlaceholderText("例如：北京阳台")
        self.tz_edit.setPlaceholderText("IANA 时区，例如 Asia/Shanghai")
        site_form.addRow("名称", self.name_edit)
        site_form.addRow("纬度", self.lat_spin)
        site_form.addRow("经度", self.lon_spin)
        site_form.addRow("时区", self.tz_edit)
        site_form.addRow("Bortle", self.bortle_spin)
        self.site_error = QLabel("")
        self.site_error.setWordWrap(True)
        site_form.addRow("", self.site_error)
        self.addPage(self.site_page)

        self.device_page = QWizardPage()
        self.device_page.setTitle("设备与星表")
        device_layout = QVBoxLayout(self.device_page)
        device_form = QFormLayout()
        self.device_combo = QComboBox()
        self.device_combo.addItems(["seestar-s50"])
        self.device_combo.setEnabled(True)
        device_form.addRow("设备", self.device_combo)
        device_layout.addLayout(device_form)

        hint = QLabel("勾选要启用的星表；未勾选时只保留设备与站点配置。")
        hint.setWordWrap(True)
        device_layout.addWidget(hint)

        self.catalog_group = QGroupBox("星表")
        catalog_layout = QVBoxLayout(self.catalog_group)
        self._catalog_boxes: dict[str, QCheckBox] = {}
        for catalog_id in facade.catalog_ids():
            box = QCheckBox(catalog_id)
            box.setChecked(True)
            box.setEnabled(True)
            box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self._catalog_boxes[catalog_id] = box
            catalog_layout.addWidget(box)
        if not self._catalog_boxes:
            empty = QLabel("随包没有可用星表；安装资源后可重新运行向导。")
            empty.setWordWrap(True)
            catalog_layout.addWidget(empty)
        device_layout.addWidget(self.catalog_group)
        device_layout.addStretch(1)
        self.addPage(self.device_page)

        # tab 顺序：站点页从名称一路到 Bortle，再进入设备页。
        self.setTabOrder(self.name_edit, self.lat_spin)
        self.setTabOrder(self.lat_spin, self.lon_spin)
        self.setTabOrder(self.lon_spin, self.tz_edit)
        self.setTabOrder(self.tz_edit, self.bortle_spin)
        self.setTabOrder(self.bortle_spin, self.device_combo)

        self.accepted.connect(self._apply)

        # 关键：显式主题（palette + QSS），页面也各自应用，避免白底白字。
        theme = apply_theme(self)
        page_palette = build_palette(theme)
        for page in (self.site_page, self.device_page):
            page.setAutoFillBackground(True)
            apply_palette_recursive(page, page_palette)

    def validateCurrentPage(self) -> bool:  # noqa: N802 - Qt 虚函数
        """基本校验：站点名与时区不能为空。"""
        if self.currentId() == 1:      # 已经在设备与星表页，无需重复校验站点
            return True
        name = self.name_edit.text().strip()
        timezone = self.tz_edit.text().strip()
        problems = []
        if not name:
            problems.append("站点名不能为空")
        if not timezone:
            problems.append("时区不能为空（例如 Asia/Shanghai）")
        if problems:
            self.site_error.setText("；".join(problems))
            return False
        self.site_error.setText("")
        return True

    def _apply(self) -> None:
        catalogs = tuple(cid for cid, box in self._catalog_boxes.items() if box.isChecked())
        self._facade.setup(SetupSpec(
            site_name=self.name_edit.text().strip() or "默认站点",
            lat=self.lat_spin.value(), lon=self.lon_spin.value(),
            timezone=self.tz_edit.text().strip() or "Asia/Shanghai",
            bortle=self.bortle_spin.value(),
            device=self.device_combo.currentText(),
            catalogs=catalogs,
        ))


class MainWindow(QMainWindow):
    def __init__(self, facade, parent=None):
        super().__init__(parent)
        self._facade = facade
        self.setWindowTitle("DeepSky Studio")
        self.resize(980, 620)

        self.pages = {
            "素材整理": OrganizePage(facade),
            "筛片": ScreenPage(facade),
            "进度": build_progress_page(facade),
            "计划": build_plan_page(facade),
            "配置": build_config_page(facade),
            "高级": AdvancedPage(facade),
        }
        self.tabs = QTabWidget()
        for title in PAGE_TITLES:
            self.tabs.addTab(self.pages[title], title)
        self.setCentralWidget(self.tabs)

        theme = apply_theme(self)
        palette = build_palette(theme)
        for page in self.pages.values():
            apply_palette_recursive(page, palette)

        if facade.needs_setup():
            self.open_wizard()
        self.refresh_all()

    def open_wizard(self) -> SetupWizard:
        wizard = SetupWizard(self._facade, self)
        wizard.exec()
        return wizard

    def refresh_all(self) -> None:
        for page in self.pages.values():
            page.reload()


def run_gui(container, argv=None) -> int:
    """启动 GUI（offscreen 冒烟测试也走这里）。"""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(argv or [])
    facade = GuiFacade(container)
    window = MainWindow(facade)
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    window.show()
    return int(app.exec())
