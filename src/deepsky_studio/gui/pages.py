"""五个页面（第五期）：计划 / 进度通道 / 素材库 / 补拍清单 / 配置。

页面只负责展示与刷新，数据全部来自 GuiFacade。
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


class TablePage(QWidget):
    def __init__(self, title: str, loader, columns: tuple[str, ...], parent=None):
        super().__init__(parent)
        self._loader = loader
        self._columns = columns

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel(title))
        header.addStretch(1)
        self._refresh = QPushButton("刷新")
        self._refresh.clicked.connect(self.reload)
        header.addWidget(self._refresh)
        layout.addLayout(header)

        self._table = QTableWidget(0, len(columns))
        self._table.setHorizontalHeaderLabels(list(columns))
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self._table.verticalHeader().setVisible(False)
        layout.addWidget(self._table)

    @property
    def table(self) -> QTableWidget:
        return self._table

    def reload(self) -> None:
        rows = list(self._loader())
        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column_index, column in enumerate(self._columns):
                value = row.get(column.lower(), "") if isinstance(row, dict) else ""
                self._table.setItem(row_index, column_index,
                                    QTableWidgetItem("" if value is None else str(value)))


def build_plan_page(facade) -> TablePage:
    return TablePage("周计划", lambda: facade.plan_rows(),
                     ("night_date", "start", "end", "target", "filter",
                      "planned_min", "max_alt", "status"))


def build_channels_page(facade) -> TablePage:
    return TablePage("进度通道", lambda: facade.channel_rows(),
                     ("target", "channel", "ideal_h", "accumulated_h",
                      "gap_min", "last_shot"))


def build_library_page(facade) -> TablePage:
    return TablePage("素材库", lambda: facade.library_rows(),
                     ("session_id", "target", "night", "filter",
                      "frames", "accepted", "effective_h"))


def build_reshoot_page(facade) -> TablePage:
    return TablePage("补拍清单", lambda: facade.reshoot_rows(),
                     ("target", "channel", "deficit_h", "gap_min", "last_shot"))


def build_config_page(facade) -> TablePage:
    page = TablePage("配置", lambda: facade.config_rows(),
                     ("kind", "name", "detail", "site"))
    page.layout().addWidget(QLabel(f"数据根：{facade.data_root()}"))
    return page
