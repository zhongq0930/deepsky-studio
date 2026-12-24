"""GUI 页面（第八期）：主链路 整理 → 筛片 → 计划/进度/补拍。

页面只做展示与确认，所有判断都来自 GuiFacade / services。
group / pi / mosaic 放在「高级」页，可选，不是主链路的必经步骤。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


class TablePage(QWidget):
    def __init__(self, title: str, loader, columns: tuple[str, ...],
                 parent=None, subtitle: str = ""):
        super().__init__(parent)
        self._loader = loader
        self._columns = columns

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel(title))
        if subtitle:
            header.addWidget(QLabel(subtitle))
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

    def set_rows(self, rows) -> None:
        rows = list(rows)
        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column_index, column in enumerate(self._columns):
                value = row.get(column, "") if isinstance(row, dict) else ""
                if value == "":
                    value = row.get(column.lower(), "") if isinstance(row, dict) else ""
                self._table.setItem(row_index, column_index,
                                    QTableWidgetItem("" if value is None else str(value)))

    def reload(self) -> None:
        self.set_rows(self._loader())


def _pick_directory(parent, target: QLineEdit) -> None:
    chosen = QFileDialog.getExistingDirectory(parent, "选择目录", target.text() or ".")
    if chosen:
        target.setText(chosen)


def _pick_file(parent, target: QLineEdit, caption: str = "选择 CSV 文件") -> None:
    chosen, _ = QFileDialog.getOpenFileName(
        parent, caption, target.text() or ".", "CSV 文件 (*.csv *.txt *.tsv);;所有文件 (*)")
    if chosen:
        target.setText(chosen)


def _confirm(parent, title: str, text: str) -> bool:
    return QMessageBox.question(parent, title, text) == QMessageBox.Yes


def _warn(parent, text: str) -> None:
    QMessageBox.warning(parent, "提示", text)


# 删除类操作的确认文案（测试断言用，含不可恢复提示）。
DELETE_WARNING = ("确认删除判废帧：已删除不可恢复"
                  "（文件会从 vault/workspace 移除，只保留判废记录）。")


def _run_progress(parent, title: str, task) -> dict:
    """在后台线程执行 task，用进度对话框显示；返回结果字典（失败抛 RuntimeError）。

    测试可 monkeypatch 本函数，用同步假线程执行 task。
    """
    from .tasks import run_with_progress

    dialog = run_with_progress(parent, title, task)
    if dialog.error:
        raise RuntimeError(dialog.error)
    data = dict(dialog.result_data or {})
    if dialog.was_cancelled:
        data["cancelled"] = True
    return data


def _migrate_layout(parent, facade, status: QLabel) -> None:
    """旧布局迁移：先预览，再确认执行（执行阶段走后台线程 + 进度条）。"""
    data = facade.layout_preview()
    counts = data["counts"]
    if not counts["move"]:
        status.setText("没有旧布局目录需要迁移。")
        return
    preview = "\n".join(f"  {move['old']} -> {move['new']}"
                        for move in data["moves"][:5])
    status.setText(f"待迁移 {counts['move']} 个目录 / {counts['files']} 个文件；"
                   f"冲突 {counts['conflict']}\n{preview}")
    if not _confirm(parent, "迁移旧目录",
                    f"将把 {counts['move']} 个旧目录迁到 目标/机身/夜 布局，"
                    f"并更新数据库路径。\n继续？"):
        return
    try:
        report = _run_progress(parent, "迁移旧目录", facade.layout_task())
    except RuntimeError as exc:
        status.setText(f"迁移失败：{exc}")
        return
    text = f"已迁移 {report['moved']} 个目录 / {report['files']} 个文件；日志：{report['journal']}"
    if report.get("cancelled"):
        text += "\n已取消（已迁移目录仍可按日志回滚）"
    if report["errors"]:
        text += "\n失败：\n" + "\n".join(
            f"  {error['path']}: {error['reason']}" for error in report["errors"][:5])
    status.setText(text)


# --- 素材整理 ---
class OrganizePage(QWidget):
    def __init__(self, facade, parent=None):
        super().__init__(parent)
        self._facade = facade
        self._last_preflight: dict | None = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("素材整理：下载素材 → 整理到 vault（先预览，再确认执行）"))

        form = QFormLayout()
        self.source_edit = QLineEdit()
        source_row = QHBoxLayout()
        source_row.addWidget(self.source_edit, 1)
        browse = QPushButton("选择…")
        browse.clicked.connect(lambda: _pick_directory(self, self.source_edit))
        source_row.addWidget(browse)
        form.addRow("源目录", source_row)

        self.vault_edit = QLineEdit()
        vault_row = QHBoxLayout()
        vault_row.addWidget(self.vault_edit, 1)
        vault_browse = QPushButton("选择…")
        vault_browse.clicked.connect(lambda: _pick_directory(self, self.vault_edit))
        vault_row.addWidget(vault_browse)
        form.addRow("vault", vault_row)

        self.workspace_edit = QLineEdit()
        workspace_row = QHBoxLayout()
        workspace_row.addWidget(self.workspace_edit, 1)
        workspace_browse = QPushButton("选择…")
        workspace_browse.clicked.connect(lambda: _pick_directory(self, self.workspace_edit))
        workspace_row.addWidget(workspace_browse)
        form.addRow("workspace", workspace_row)

        self.save_roots_button = QPushButton("保存路径到配置")
        self.save_roots_button.clicked.connect(self.save_roots)
        form.addRow("", self.save_roots_button)

        self.device_combo = QComboBox()
        form.addRow("机身", self.device_combo)
        self.index_check = QCheckBox("整理后自动入库/索引（匹配计划槽）")
        self.index_check.setChecked(True)
        form.addRow("", self.index_check)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self.preview_button = QPushButton("预览")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("确认执行")
        self.apply_button.clicked.connect(self.apply)
        self.undo_button = QPushButton("撤销上次整理")
        self.undo_button.clicked.connect(self.undo)
        self.index_button = QPushButton("仅入库/索引")
        self.index_button.clicked.connect(self.index_only)
        self.layout_button = QPushButton("迁移旧目录…")
        self.layout_button.clicked.connect(
            lambda: _migrate_layout(self, self._facade, self.status))
        for button in (self.preview_button, self.apply_button,
                       self.undo_button, self.index_button, self.layout_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.status = QLabel("尚未预览。")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.groups = QTableWidget(0, 4)
        self.groups.setHorizontalHeaderLabels(["目标", "夜", "机身", "帧数"])
        self.groups.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.groups.verticalHeader().setVisible(False)
        layout.addWidget(self.groups)

    def reload(self) -> None:
        current = self.device_combo.currentText()
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        self.device_combo.addItems(self._facade.device_ids())
        if current:
            index = self.device_combo.findText(current)
            if index >= 0:
                self.device_combo.setCurrentIndex(index)
        self.device_combo.blockSignals(False)

        settings = self._facade.storage_settings()
        self.vault_edit.setText(settings["vault_root"])
        self.workspace_edit.setText(settings["workspace_root"])
        if settings["configured"]:
            self.status.setText(
                f"vault：{settings['vault_root']}\n"
                f"workspace：{settings['workspace_root']}\n"
                f"筛片清单目录：{self._facade.roots.screen}")
        else:
            self.status.setText(
                "尚未配置 vault / workspace。\n"
                "请先选择两个目录并点「保存路径到配置」，再执行整理。")

    def save_roots(self) -> None:
        try:
            settings = self._facade.save_storage_roots(
                self.vault_edit.text().strip(), self.workspace_edit.text().strip())
        except (OSError, ValueError) as exc:
            self.status.setText(f"保存路径失败：\n{exc}")
            _warn(self, f"保存路径失败：\n{exc}")
            return
        self.status.setText(f"已保存：vault={settings['vault_root']}\n"
                            f"workspace={settings['workspace_root']}")

    def _device(self) -> str:
        return self.device_combo.currentText()

    def _source(self) -> str:
        return self.source_edit.text().strip()

    def preview(self) -> dict | None:
        try:
            data = self._facade.organize_preview(self._source(), self._device() or None)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"预览失败：{exc}")
            return None
        self._last_preflight = data.get("preflight")
        rows = data["groups"]
        self.groups.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column_index, key in enumerate(("target", "night", "device", "frames")):
                self.groups.setItem(row_index, column_index,
                                    QTableWidgetItem(str(row[key])))
        counts = data["counts"] or {}
        lines = [f"扫描 {data['source']}",
                 f"将移动 {counts.get('move', 0)} 帧；重复 {counts.get('duplicate', 0)}；"
                 f"冲突 {counts.get('conflict', 0)}；跳过 {counts.get('skipped', 0)}"]
        preflight = data.get("preflight") or {}
        if preflight.get("issues"):
            lines.append("")
            lines.append("预检结果：")
            lines.append(preflight.get("errors_text") or "")
        self.status.setText("\n".join(lines))
        return data

    def apply(self) -> None:
        if not self._source():
            _warn(self, "请先选择源目录")
            return
        if not self._facade.storage_configured():
            _warn(self, "尚未配置 vault / workspace，请先在上方选择目录并保存。")
            return
        if not _confirm(self, "确认整理",
                        f"将把素材移动到 vault：\n{self._facade.roots.vault_root}\n继续？"):
            return
        task = self._facade.organize_task(
            self._source(), self._device(), index=self.index_check.isChecked())
        try:
            result = _run_progress(self, "整理素材", task)
        except RuntimeError as exc:
            self.status.setText(f"整理失败：\n{exc}")
            _warn(self, str(exc))
            return
        text = (f"已移动 {result['moved']} 帧；冲突 {result['conflicts']}；"
                f"日志：{result['journal']}")
        if result.get("cancelled"):
            text += "\n已取消（已移动的文件仍可按日志撤销）"
        if result["moved_files"]:
            text += "\n已移动清单：\n" + "\n".join(
                f"  {item['source']} -> {item['destination']}"
                for item in result["moved_files"][:10])
            if len(result["moved_files"]) > 10:
                text += f"\n  …共 {len(result['moved_files'])} 条"
        if result["index"]:
            indexed = result["index"]
            text += (f"\n入库 {indexed['new']} 帧；匹配计划槽 {indexed['matched_slots']} 个")
        if result["errors"]:
            text += (f"\n部分失败（已移动的文件仍可撤销）：\n"
                     + "\n".join(result["errors"][:5]))
        self.status.setText(text)

    def undo(self) -> None:
        if not _confirm(self, "撤销整理", "将按落位日志把文件搬回原目录，继续？"):
            return
        try:
            result = self._facade.organize_undo()
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"撤销失败：{exc}")
            return
        self.status.setText(f"已恢复 {result['restored']} 帧；缺失 {result['missing']}；"
                            f"冲突 {result['conflicts']}")

    def index_only(self) -> None:
        if not self._source():
            _warn(self, "请先选择源目录")
            return
        try:
            result = self._facade.index_material(self._source(), self._device())
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"入库失败：{exc}")
            return
        self.status.setText(
            f"入库完成：扫描 {result['scanned']}；新 {result['new']}；"
            f"重复 {result['duplicate']}；匹配计划槽 {result['matched_slots']}；"
            f"{result['note']}")


# --- 筛片 ---
class ScreenPage(QWidget):
    def __init__(self, facade, parent=None):
        super().__init__(parent)
        self._facade = facade
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "筛片：导出 screen_input.csv → 用 PI SubframeSelector / AstroStack 筛片 → "
            "回填结果 CSV（只标判废，通过帧照常计进度）"))

        form = QFormLayout()
        self.source_edit = QLineEdit(str(facade.roots.targets))
        source_row = QHBoxLayout()
        source_row.addWidget(self.source_edit, 1)
        source_browse = QPushButton("选择…")
        source_browse.clicked.connect(lambda: _pick_directory(self, self.source_edit))
        source_row.addWidget(source_browse)
        form.addRow("素材目录", source_row)

        self.result_edit = QLineEdit()
        result_row = QHBoxLayout()
        result_row.addWidget(self.result_edit, 1)
        result_browse = QPushButton("选择结果 CSV…")
        result_browse.clicked.connect(lambda: _pick_file(self, self.result_edit))
        result_row.addWidget(result_browse)
        form.addRow("筛片结果", result_row)

        self.tool_combo = QComboBox()
        self.tool_combo.addItems(["PI SubframeSelector", "AstroStack"])
        form.addRow("筛片工具", self.tool_combo)
        self.delete_check = QCheckBox("回填时删除判废帧（默认先预演，再二次确认）")
        form.addRow("", self.delete_check)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self.export_button = QPushButton("导出筛片清单")
        self.export_button.clicked.connect(self.export_input)
        self.backfill_button = QPushButton("回填结果 CSV")
        self.backfill_button.clicked.connect(self.backfill)
        self.pi_button = QPushButton("一键批量筛片（需已分组）")
        self.pi_button.clicked.connect(self.pi_batch)
        for button in (self.export_button, self.backfill_button, self.pi_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

    def reload(self) -> None:
        paths = self._facade.screen_paths()
        self.status.setText(f"筛片输入：{paths['input']}\n筛选结果归档：{paths['result']}")

    def export_input(self) -> None:
        try:
            data = self._facade.screen_export(self.source_edit.text().strip() or None)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"导出失败：{exc}")
            return
        self.status.setText(f"已导出 {data['rows']} 帧 → {data['path']}\n"
                            f"跳过已删除帧 {data['skipped_deleted']}；"
                            f"用 {self.tool_combo.currentText()} 筛片后回填结果 CSV。")

    def backfill(self) -> None:
        report = self.result_edit.text().strip()
        if not report:
            _warn(self, "请选择筛片结果 CSV")
            return
        task = None
        data = None
        if self.delete_check.isChecked():
            try:
                preview = self._facade.screen_backfill(report, delete_rejected=True,
                                                       confirm=False)
            except (FileNotFoundError, RuntimeError, ValueError) as exc:
                self.status.setText(f"回填失败：{exc}")
                return
            planned = preview.get("planned_deletes") or []
            if planned and _confirm(
                    self, "删除判废帧",
                    f"{DELETE_WARNING}\n\n将删除 {len(planned)} 个判废文件，确认继续？"):
                task = self._facade.cull_task(report, delete_rejected=True, confirm=True)
            else:
                data = preview
        else:
            task = self._facade.cull_task(report, delete_rejected=False)

        if task is not None:
            try:
                data = _run_progress(self, "回填筛片结果", task)
            except RuntimeError as exc:
                self.status.setText(f"回填失败：{exc}")
                return

        text = (f"回填完成：匹配 {data['matched']}/{data['reported']}；"
                f"通过 {data['accepted']}；判废 {data['rejected']}；"
                f"删除 {data['deleted']}；未匹配 {data['unmatched']}")
        if data.get("cancelled"):
            text += (f"\n已取消：已删除 {data['deleted']} 个判废文件"
                     f"（删除不可恢复，未处理的帧保持原状）")
        if data.get("planned_deletes"):
            text += f"\n预演将删除 {len(data['planned_deletes'])} 个判废文件（未删除）"
        if data.get("log"):
            text += f"\n删除日志：{data['log']}"
        self.status.setText(text)

    def pi_batch(self) -> None:
        try:
            data = self._facade.screen_pi_subframe()
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"批量筛片失败：{exc}")
            return
        if not data["groups"]:
            self.status.setText("没有已分组素材；主链路不需要分组，可用外部筛片后直接回填。")
            return
        self.status.setText(
            f"已生成批量脚本并调用 PI：{data['batch'].get('script')}\n"
            f"组数 {data['batch'].get('groups')}；状态 {data['batch'].get('status')}")


# --- 计划 ---
class PlanPage(QWidget):
    def __init__(self, facade, parent=None):
        super().__init__(parent)
        self._facade = facade
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.device_combo = QComboBox()
        form.addRow("机身", self.device_combo)
        self.start_edit = QDateEdit(QDate.currentDate())
        self.start_edit.setCalendarPopup(True)
        form.addRow("周起始", self.start_edit)
        self.nights_spin = QSpinBox()
        self.nights_spin.setRange(1, 31)
        self.nights_spin.setValue(7)
        form.addRow("晚数", self.nights_spin)
        self.catalog_combo = QComboBox()
        form.addRow("星表", self.catalog_combo)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self.preview_button = QPushButton("预览（dry-run）")
        self.preview_button.clicked.connect(lambda: self.generate(False))
        self.apply_button = QPushButton("应用到计划")
        self.apply_button.clicked.connect(lambda: self.generate(True))
        self.export_button = QPushButton("导出")
        self.export_button.clicked.connect(self.export)
        for button in (self.preview_button, self.apply_button, self.export_button):
            buttons.addWidget(button)
        self.csv_check = QCheckBox("CSV")
        self.csv_check.setChecked(True)
        self.json_check = QCheckBox("JSON")
        self.json_check.setChecked(True)
        self.png_check = QCheckBox("PNG")
        for box in (self.csv_check, self.json_check, self.png_check):
            buttons.addWidget(box)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.status = QLabel("尚未生成计划。")
        layout.addWidget(self.status)

        self._table = QTableWidget(0, 8)
        self._table.setHorizontalHeaderLabels(
            ["night_date", "start", "end", "target", "filter",
             "planned_min", "max_alt", "status"])
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self._table.verticalHeader().setVisible(False)
        layout.addWidget(self._table)

    @property
    def table(self) -> QTableWidget:
        return self._table

    def reload(self) -> None:
        if self.device_combo.count() == 0:
            self.device_combo.addItems(self._facade.device_ids())
            self.catalog_combo.addItem("全部", None)
            for catalog_id in self._facade.catalog_ids():
                self.catalog_combo.addItem(catalog_id, catalog_id)
        self.set_rows(self._facade.plan_rows())

    def set_rows(self, rows) -> None:
        rows = list(rows)
        self._table.setRowCount(len(rows))
        columns = ("night_date", "start", "end", "target", "filter",
                   "planned_min", "max_alt", "status")
        for row_index, row in enumerate(rows):
            for column_index, key in enumerate(columns):
                self._table.setItem(row_index, column_index,
                                    QTableWidgetItem(str(row.get(key, ""))))

    def generate(self, persist: bool) -> None:
        try:
            data = self._facade.generate_plan(
                self.device_combo.currentText(),
                self.start_edit.date().toString("yyyy-MM-dd"),
                self.nights_spin.value(),
                [self.catalog_combo.currentData()] if self.catalog_combo.currentData() else None,
                persist=persist)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"生成失败：{exc}")
            return
        self.set_rows(data["rows"])
        self.status.setText(f"{data['mode']}：{data['nights']} 晚 / {data['slots']} 槽")

    def export(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "选择导出目录", str(Path.cwd()))
        if not directory:
            return
        formats = tuple(name for name, box in (
            ("csv", self.csv_check), ("json", self.json_check), ("png", self.png_check))
            if box.isChecked())
        if not formats:
            _warn(self, "至少选择一种导出格式")
            return
        try:
            data = self._facade.export_plan(self.device_combo.currentText(),
                                            directory, formats)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"导出失败：{exc}")
            return
        self.status.setText("已导出：" + "；".join(
            f"{key}={value}" for key, value in data.items()))


# --- 进度通道 / 素材库 / 补拍 ---
class SummaryTablePage(TablePage):
    def __init__(self, title, loader, columns, summary, subtitle=""):
        super().__init__(title, loader, columns, subtitle=subtitle)
        self._summary = summary
        self.summary_label = QLabel()
        self.layout().addWidget(self.summary_label)

    def reload(self) -> None:
        super().reload()
        data = self._summary()
        self.summary_label.setText("  ".join(f"{key}={value}" for key, value in data.items()))


class ReshootPage(TablePage):
    def __init__(self, facade, parent=None):
        super().__init__("补拍清单", facade.reshoot_rows,
                         ("target", "channel", "deficit_h", "gap_min", "last_shot"),
                         parent=parent)
        self._facade = facade
        controls = QHBoxLayout()
        controls.addWidget(QLabel("最小缺口(分钟)"))
        self.gap_spin = QSpinBox()
        self.gap_spin.setRange(0, 100000)
        self.gap_spin.setValue(30)
        self.gap_spin.valueChanged.connect(self.reload)
        controls.addWidget(self.gap_spin)
        self.apply_button = QPushButton("标记需补拍")
        self.apply_button.clicked.connect(self.apply)
        controls.addWidget(self.apply_button)
        self.status = QLabel()
        controls.addWidget(self.status)
        controls.addStretch(1)
        self.layout().insertLayout(1, controls)

    def reload(self) -> None:
        self.set_rows(self._facade.reshoot_rows(self.gap_spin.value()))

    def apply(self) -> None:
        if not _confirm(self, "标记需补拍", "把清单里的目标标为「需补拍」？"):
            return
        data = self._facade.reshoot_apply()
        self.status.setText(f"已标记 {len(data['changed'])} 个目标（清单 {data['rows']} 行）")


# --- 高级（可选） ---
class AdvancedPage(QWidget):
    def __init__(self, facade, parent=None):
        super().__init__(parent)
        self._facade = facade
        layout = QVBoxLayout(self)
        hint = QLabel(facade.advanced_hint())
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        self.group_button = QPushButton("分组预览（可选）")
        self.group_button.clicked.connect(self.group_preview)
        self.pi_button = QPushButton("WBPP 账本预览（可选）")
        self.pi_button.clicked.connect(self.pi_preview)
        buttons.addWidget(self.group_button)
        buttons.addWidget(self.pi_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.status = QLabel("主链路不需要分组；这里只是可选的高级入口。")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch(1)

    def reload(self) -> None:
        pass

    def group_preview(self) -> None:
        try:
            data = self._facade.advanced_group_preview()
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"分组预览失败：{exc}")
            return
        self.status.setText("分组预览：" + "  ".join(
            f"{key}={value}" for key, value in data.items()))

    def pi_preview(self) -> None:
        try:
            data = self._facade.advanced_pi_preview()
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            self.status.setText(f"PI 账本预览失败：{exc}")
            return
        if not data["devices"]:
            self.status.setText("没有已分组素材，无法生成 WBPP 账本（可选步骤）。")
            return
        self.status.setText("WBPP 账本：" + "；".join(
            f"{device}={info['groups']} 组（PENDING {info['pending']}）"
            for device, info in data["devices"].items()))


# --- 配置 ---
class ConfigPage(TablePage):
    def __init__(self, facade, parent=None):
        super().__init__("配置", facade.config_rows, ("kind", "name", "detail", "site"),
                         parent=parent)
        self._facade = facade
        panel = QWidget()
        form = QFormLayout(panel)
        form.addRow(QLabel(f"数据根：{facade.data_root()}"))

        self.vault_edit = QLineEdit()
        vault_row = QHBoxLayout()
        vault_row.addWidget(self.vault_edit, 1)
        vault_browse = QPushButton("选择…")
        vault_browse.clicked.connect(lambda: _pick_directory(self, self.vault_edit))
        vault_row.addWidget(vault_browse)
        form.addRow("vault", vault_row)

        self.workspace_edit = QLineEdit()
        workspace_row = QHBoxLayout()
        workspace_row.addWidget(self.workspace_edit, 1)
        workspace_browse = QPushButton("选择…")
        workspace_browse.clicked.connect(lambda: _pick_directory(self, self.workspace_edit))
        workspace_row.addWidget(workspace_browse)
        form.addRow("workspace", workspace_row)

        self.save_roots_button = QPushButton("保存路径到配置")
        self.save_roots_button.clicked.connect(self.save_roots)
        form.addRow("", self.save_roots_button)

        migrate_row = QHBoxLayout()
        self.layout_button = QPushButton("迁移旧目录…")
        self.layout_button.clicked.connect(
            lambda: _migrate_layout(self, self._facade, self.roots_status))
        self.layout_undo_button = QPushButton("撤销迁移")
        self.layout_undo_button.clicked.connect(self.undo_layout)
        self.clean_button = QPushButton("清理 workspace…")
        self.clean_button.clicked.connect(self.clean_workspace)
        migrate_row.addWidget(self.layout_button)
        migrate_row.addWidget(self.layout_undo_button)
        migrate_row.addWidget(self.clean_button)
        migrate_row.addStretch(1)
        form.addRow("布局", migrate_row)

        self.roots_status = QLabel()
        self.roots_status.setWordWrap(True)
        form.addRow("", self.roots_status)
        self.layout().insertWidget(1, panel)

    def reload(self) -> None:
        super().reload()
        settings = self._facade.storage_settings()
        self.vault_edit.setText(settings["vault_root"])
        self.workspace_edit.setText(settings["workspace_root"])
        self.roots_status.setText(
            "已配置" if settings["configured"]
            else "尚未配置：请选择 vault/workspace 并保存，整理页才允许执行移动。")

    def save_roots(self) -> None:
        try:
            settings = self._facade.save_storage_roots(
                self.vault_edit.text().strip(), self.workspace_edit.text().strip())
        except (OSError, ValueError) as exc:
            self.roots_status.setText(f"保存失败：\n{exc}")
            _warn(self, f"保存失败：\n{exc}")
            return
        self.roots_status.setText(f"已保存：vault={settings['vault_root']}\n"
                                  f"workspace={settings['workspace_root']}")
        super().reload()

    def undo_layout(self) -> None:
        if not _confirm(self, "撤销迁移", "按最近的布局迁移日志把目录搬回旧布局？"):
            return
        try:
            report = self._facade.layout_undo()
        except (FileNotFoundError, OSError, ValueError) as exc:
            self.roots_status.setText(f"撤销迁移失败：{exc}")
            return
        self.roots_status.setText(f"已回滚 {report['moved']} 个目录；冲突 {report['conflicts']}")

    def clean_workspace(self) -> None:
        root = self._facade.roots.deliver
        if not _confirm(
                self, "清理 workspace",
                f"将删除 {root} 下的全部文件（分组产物 / PI 账本 / 报告）。\n"
                f"这些文件删除后不可恢复；vault 内的素材不受影响。\n继续？"):
            return
        try:
            data = _run_progress(self, "清理 workspace", self._facade.clean_task())
        except RuntimeError as exc:
            self.roots_status.setText(f"清理失败：{exc}")
            return
        size_mb = float(data.get("bytes") or 0) / (1024 * 1024)
        text = (f"已删除 {data.get('deleted', 0)} / {data.get('files', 0)} 个文件，"
                f"{size_mb:.2f} MiB")
        if data.get("cancelled"):
            text += "（已取消，剩余文件保留）"
        if data.get("errors"):
            text += "\n失败：\n" + "\n".join(data["errors"][:5])
        self.roots_status.setText(text)


def build_config_page(facade) -> ConfigPage:
    return ConfigPage(facade)


# --- 页面工厂（MainWindow 用） ---
def build_plan_page(facade) -> PlanPage:
    return PlanPage(facade)


def build_channels_page(facade) -> SummaryTablePage:
    return SummaryTablePage(
        "进度通道", facade.channel_rows,
        ("target", "channel", "ideal_h", "accumulated_h", "gap_min", "last_shot"),
        facade.channel_summary)


def build_library_page(facade) -> TablePage:
    return TablePage("素材库", facade.library_rows,
                     ("session_id", "target", "night", "filter",
                      "frames", "accepted", "effective_h"))


def build_reshoot_page(facade) -> ReshootPage:
    return ReshootPage(facade)
