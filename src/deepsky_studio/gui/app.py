"""GUI 主窗口与首启向导（第五期）。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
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
    build_channels_page,
    build_config_page,
    build_library_page,
    build_plan_page,
    build_reshoot_page,
)

PAGE_TITLES = ("素材整理", "筛片", "计划", "进度通道", "素材库", "补拍清单", "高级", "配置")


class SetupWizard(QWizard):
    """首启向导：站点 → 设备与星表，两步完成。"""

    def __init__(self, facade, parent=None):
        super().__init__(parent)
        self._facade = facade
        self.setWindowTitle("首次运行向导")
        self.resize(460, 320)

        site_page = QWizardPage()
        site_page.setTitle("站点")
        site_form = QFormLayout(site_page)
        self.name_edit = QLineEdit("默认站点")
        self.lat_spin = QDoubleSpinBox()
        self.lat_spin.setRange(-90, 90)
        self.lat_spin.setValue(39.9)
        self.lon_spin = QDoubleSpinBox()
        self.lon_spin.setRange(-180, 180)
        self.lon_spin.setValue(116.4)
        self.tz_edit = QLineEdit("Asia/Shanghai")
        self.bortle_spin = QSpinBox()
        self.bortle_spin.setRange(1, 9)
        self.bortle_spin.setValue(7)
        site_form.addRow("名称", self.name_edit)
        site_form.addRow("纬度", self.lat_spin)
        site_form.addRow("经度", self.lon_spin)
        site_form.addRow("时区", self.tz_edit)
        site_form.addRow("Bortle", self.bortle_spin)
        self.addPage(site_page)

        device_page = QWizardPage()
        device_page.setTitle("设备与星表")
        device_form = QFormLayout(device_page)
        self.device_combo = QComboBox()
        self.device_combo.addItems(["seestar-s50"])
        device_form.addRow("设备", self.device_combo)
        self._catalog_boxes: dict[str, QCheckBox] = {}
        for catalog_id in facade.catalog_ids():
            box = QCheckBox(catalog_id)
            box.setChecked(True)
            self._catalog_boxes[catalog_id] = box
            device_form.addRow("星表", box)
        self.addPage(device_page)
        self.accepted.connect(self._apply)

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
            "计划": build_plan_page(facade),
            "进度通道": build_channels_page(facade),
            "素材库": build_library_page(facade),
            "补拍清单": build_reshoot_page(facade),
            "高级": AdvancedPage(facade),
            "配置": build_config_page(facade),
        }
        self.tabs = QTabWidget()
        for title in PAGE_TITLES:
            self.tabs.addTab(self.pages[title], title)
        self.setCentralWidget(self.tabs)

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
    window.setAttribute(window.WA_DeleteOnClose, True)
    window.show()
    return int(app.exec())
