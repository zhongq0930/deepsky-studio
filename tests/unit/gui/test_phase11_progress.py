"""第十一期：GUI 真实进度对话框（可注入假线程）、取消语义与删除确认文案。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")

import numpy as np  # noqa: E402
from astropy.io import fits  # noqa: E402
from PySide6.QtCore import QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from deepsky_studio.app.composition import build_container  # noqa: E402
from deepsky_studio.app.paths import DataRoots  # noqa: E402
from deepsky_studio.gui import GuiFacade, SetupSpec  # noqa: E402
from deepsky_studio.gui import pages as gui_pages  # noqa: E402
from deepsky_studio.gui.app import MainWindow  # noqa: E402
from deepsky_studio.gui.tasks import CancelToken, ProgressDialog  # noqa: E402
from deepsky_studio.services.progress import ProgressEvent  # noqa: E402


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app
    assert app is not None


class FakeThread(QObject):
    """同步假线程：start 后用事件循环跑 task，避免在 start() 里直接 emit。

    接口与 TaskThread 一致（progress / finished_ok / failed / start / wait / token）。
    """

    progress = Signal(object)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, task, token=None):
        super().__init__()
        self._task = task
        self.token = token or CancelToken()

    def start(self) -> None:
        QTimer.singleShot(0, self._run)

    def _run(self) -> None:
        try:
            result = self._task(self.progress.emit, self.token)
        except Exception as exc:  # noqa: BLE001 - 与 TaskThread 行为一致
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.finished_ok.emit(result)

    def wait(self, *args):
        return True


def write_fits(path: Path, value: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    hdu.header["OBJECT"] = "M42"
    hdu.header["FILTER"] = "HA"
    hdu.header["EXPTIME"] = 600.0
    hdu.header["DATE-OBS"] = "2026-12-19T15:00:00"
    hdu.header["INSTRUME"] = "seestar-s50"
    hdu.writeto(path, overwrite=True)


def make_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    container = build_container(tmp_path / "data" / "library.db")
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier",)))
    return app, facade, MainWindow(facade)


# --- 进度对话框 ---
def test_progress_dialog_shows_range_value_and_current_file(qt_app):
    def task(progress, token):
        for index, name in enumerate(("a.fit", "b.fit", "c.fit"), 1):
            progress(ProgressEvent("organize", index, 3, f"/raw/{name}", "已移动"))
        return {"moved": 3, "cancelled": False}

    dialog = ProgressDialog(thread_cls=FakeThread, title="整理素材")
    dialog.start(task)
    dialog.exec()

    assert dialog.bar.maximum() == 3 and dialog.bar.value() == 3
    assert "已处理 3 / 3" in dialog.counter_label.text()
    assert dialog.path_label.text().endswith("c.fit")
    assert "organize" in dialog.phase_label.text()
    assert dialog.result_data["moved"] == 3
    assert dialog.was_cancelled is False


def test_progress_dialog_is_indeterminate_without_total(qt_app):
    def task(progress, token):
        progress(ProgressEvent("clean", 2, 0, "/ws/junk.bin", "已删除"))
        return {"deleted": 2}

    dialog = ProgressDialog(thread_cls=FakeThread, title="清理 workspace")
    dialog.start(task)
    dialog.exec()

    assert dialog.bar.minimum() == 0 and dialog.bar.maximum() == 0
    assert "总量未知" in dialog.counter_label.text()


def test_cancel_button_sets_token_and_marks_cancelled(qt_app):
    def task(progress, token):
        progress(ProgressEvent("organize", 0, 2, "", "开始整理"))
        if token.cancelled():
            return {"moved": 0, "cancelled": True}
        return {"moved": 2, "cancelled": False}

    dialog = ProgressDialog(thread_cls=FakeThread, title="整理素材")
    dialog.start(task)
    dialog.request_cancel()
    assert dialog._thread.token.cancelled() is True
    assert dialog.cancel_button.text() == "正在取消…"
    assert dialog.cancel_button.isEnabled() is False

    dialog.exec()
    assert dialog.was_cancelled is True
    assert dialog.result_data["cancelled"] is True


# --- 删除确认文案 ---
class StubFacade:
    """只实现筛片页需要的门面方法，用于纯文案/流程测试。"""

    def __init__(self, roots):
        self.roots = roots

    def screen_backfill(self, report, delete_rejected=False, confirm=False):
        return {"planned_deletes": ["/vault/targets/M42/seestar-s50/night/b.fit"],
                "deleted": 0}

    def cull_task(self, report, delete_rejected=False, confirm=False):
        def task(progress, token):
            progress(ProgressEvent("cull", 1, 1, "/vault/targets/M42/b.fit",
                                   "已删除判废帧"))
            return {"matched": 1, "reported": 1, "accepted": 0, "rejected": 1,
                    "deleted": 1, "unmatched": 0, "planned_deletes": [],
                    "log": None, "cancelled": False}

        return task


def test_delete_confirm_mentions_irreversible(qt_app, tmp_path, monkeypatch):
    facade = StubFacade(DataRoots.resolve(tmp_path / "data"))
    page = gui_pages.ScreenPage(facade)
    page.result_edit.setText(str(tmp_path / "screen_result.csv"))
    page.delete_check.setChecked(True)

    seen: list[str] = []

    def fake_confirm(parent, title, text):
        seen.append(text)
        return True

    monkeypatch.setattr(gui_pages, "_confirm", fake_confirm)
    monkeypatch.setattr(gui_pages, "_run_progress",
                        lambda parent, title, task: task(lambda event: None,
                                                         CancelToken()))
    page.backfill()

    assert seen and "已删除不可恢复" in seen[0]
    assert gui_pages.DELETE_WARNING in seen[0]
    assert "删除 1" in page.status.text()


# --- 后台任务接线 ---
def test_organize_task_runs_in_worker_connection_with_progress(tmp_path):
    app, facade, window = make_window(tmp_path)
    try:
        source = tmp_path / "src"
        write_fits(source / "a.fit")
        events = []
        result = facade.organize_task(str(source), "seestar-s50", index=True)(
            events.append, CancelToken())

        assert result["moved"] == 1 and result["cancelled"] is False
        phases = [event.phase for event in events]
        assert phases[0] == "organize" and "index" in phases
        totals = {event.phase: event.total for event in events}
        assert totals["organize"] == 1 and totals["index"] == 1
        assert facade.library_rows()  # 后台线程新连接写入后主线程可读
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_config_page_clean_workspace_button_reports_deleted(tmp_path, monkeypatch):
    app, facade, window = make_window(tmp_path)
    try:
        junk = facade.roots.deliver / "grouped" / "junk.bin"
        junk.parent.mkdir(parents=True, exist_ok=True)
        junk.write_bytes(b"x" * 8)

        page = window.pages["配置"]
        page.reload()
        assert page.clean_button.text() == "清理 workspace…"

        monkeypatch.setattr(gui_pages, "_confirm", lambda *args, **kwargs: True)
        page.clean_button.click()

        assert not junk.exists()
        assert "已删除 1 / 1 个文件" in page.roots_status.text()
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_gui_pages_never_fake_responsiveness_with_process_events():
    source = Path(gui_pages.__file__).read_text(encoding="utf-8")
    assert "processEvents" not in source
