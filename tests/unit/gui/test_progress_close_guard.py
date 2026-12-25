"""0.5.2：进度框关窗保护、按钮禁用与「只入库本批」接线。"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")

import numpy as np  # noqa: E402
from astropy.io import fits  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from deepsky_studio.app import composition  # noqa: E402
from deepsky_studio.app.composition import build_container  # noqa: E402
from deepsky_studio.gui import GuiFacade, SetupSpec  # noqa: E402
from deepsky_studio.gui import pages as gui_pages  # noqa: E402
from deepsky_studio.gui.app import MainWindow  # noqa: E402
from deepsky_studio.gui.tasks import CancelToken, ProgressDialog  # noqa: E402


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
    hdu.writeto(path, overwrite=True)


def make_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    container = build_container(tmp_path / "data" / "library.db")
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier",)))
    return app, facade, MainWindow(facade)


# --- 关窗保护 ---
def test_close_while_running_requests_cancel_and_keeps_task(qt_app):
    started = threading.Event()
    stopped = threading.Event()

    def task(progress, token):
        started.set()
        for _ in range(500):
            if token.cancelled():
                stopped.set()
                return {"cancelled": True}
            time.sleep(0.01)
        stopped.set()
        return {"cancelled": False}

    dialog = ProgressDialog(title="整理素材")
    dialog.start(task)
    try:
        assert started.wait(2.0)
        dialog.close()
        assert dialog.cancel_requested is True
        assert dialog._thread_running() is True     # 没有被关掉、也没有并行再开一个
        assert stopped.wait(5.0)
        deadline = time.time() + 5.0
        while not dialog.completed and time.time() < deadline:
            qt_app.processEvents()
            time.sleep(0.01)
        dialog.wait_task()
        assert dialog.completed is True
        assert dialog.result_data == {"cancelled": True}
    finally:
        dialog._thread.token.cancel()
        dialog.wait_task()


def test_reject_while_running_does_not_close(qt_app):
    started = threading.Event()
    release = threading.Event()

    def task(progress, token):
        started.set()
        release.wait(5.0)
        return {"cancelled": token.cancelled()}

    dialog = ProgressDialog(title="仅入库/索引")
    dialog.start(task)
    try:
        assert started.wait(2.0)
        dialog.reject()                              # 等价 Esc
        assert dialog.cancel_requested is True
        assert dialog._thread_running() is True
        release.set()
        dialog.wait_task()
    finally:
        release.set()
        dialog._thread.token.cancel()
        dialog.wait_task()


def test_close_after_finish_is_allowed(qt_app):
    dialog = ProgressDialog(title="清理 workspace")
    dialog.start(lambda progress, token: {"deleted": 0})
    dialog.wait_task()
    dialog.result_data = {"deleted": 0}
    dialog.close()                                   # 非运行中：正常关闭
    assert dialog.cancel_requested is False


def test_busy_context_disables_action_buttons(qt_app):
    button = QPushButton("确认执行")
    with gui_pages._busy(button, None):
        assert button.isEnabled() is False
    assert button.isEnabled() is True


# --- 只入库本批 / 后台任务 ---
def test_organize_task_indexes_only_moved_files(tmp_path, monkeypatch):
    app, facade, window = make_window(tmp_path)
    try:
        source = tmp_path / "src"
        write_fits(source / "a.fit")
        real_build = composition.build_container
        recorded: list[str] = []

        def build(*args, **kwargs):
            container = real_build(*args, **kwargs)

            def forbidden(*_a, **_k):
                raise AssertionError("整理后不应 import_tree(roots.targets) 全库重扫")

            container.import_service.import_tree = forbidden
            original = container.import_service.import_files

            def record(paths, **opts):
                recorded.extend(str(p) for p in paths)
                return original(paths, **opts)

            container.import_service.import_files = record
            return container

        monkeypatch.setattr(composition, "build_container", build)
        result = facade.organize_task(str(source), "seestar-s50", index=True)(
            lambda event: None, CancelToken())

        assert result["index"]["new"] == 1
        assert [Path(p).name for p in recorded] == ["a.fit"]
    finally:
        window.close()
        facade.close()
        assert app is not None


def test_index_only_runs_as_background_task(tmp_path, monkeypatch):
    app, facade, window = make_window(tmp_path)
    try:
        source = tmp_path / "src"
        write_fits(source / "a.fit")
        page = window.pages["素材整理"]
        page.source_edit.setText(str(source))

        seen = {}

        def fake_run(parent, title, task):
            seen["title"] = title
            return task(lambda event: None, CancelToken())

        monkeypatch.setattr(gui_pages, "_run_progress", fake_run)
        page.index_only()

        assert seen["title"] == "仅入库/索引"
        assert "入库完成" in page.status.text()
        assert "新 1" in page.status.text()
    finally:
        window.close()
        facade.close()
        assert app is not None
