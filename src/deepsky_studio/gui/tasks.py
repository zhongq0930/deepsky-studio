"""后台任务与进度对话框（第十一期）：真实进度、可拖动、可取消。

纪律：
- 耗时操作（整理 / 迁移 / 删除判废 / 清理 workspace）一律在 QThread 后台执行，
  主线程只通过 signal 更新 UI，绝不调用 `processEvents()` 假装响应；
- SQLite 连接不能跨线程，`GuiFacade` 提供的 task 在后台线程内新建容器（新连接）；
- 取消是协作式的：点「取消」只设置令牌，service 处理完当前文件后停下，
  已写 JSONL 日志的步骤仍可撤销，删除类操作返回已删除数量。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)


class CancelToken:
    """线程安全的取消令牌；给 service 传 `cancel=token`。"""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    def cancelled(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)


class TaskThread(QThread):
    """在后台线程执行 `task(progress_cb, cancel_token)`，结果经 signal 回主线程。

    0.5.2：`ProgressDialog` 负责在 `finished` 后 `deleteLater()`，避免任务对象
    泄漏；任务运行期间对话框拒绝关闭，避免 `QThread: Destroyed while running`
    和“关框后任务继续跑、还能再开一个”的双任务叠加。
    """

    progress = Signal(object)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, task, token: CancelToken | None = None, parent=None):
        super().__init__(parent)
        self._task = task
        self.token = token or CancelToken()

    def run(self) -> None:  # noqa: D102 - QThread 入口
        try:
            result = self._task(self.progress.emit, self.token)
        except Exception as exc:  # noqa: BLE001 - 后台异常统一交回主线程展示
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.finished_ok.emit(result)


class ProgressDialog(QDialog):
    """进度对话框：进度条 + 当前文件 + 已处理/总数 + 取消按钮。

    `thread_cls` 可注入（测试用同步假线程），只要提供 start/信号/wait 即可。
    """

    def __init__(self, parent=None, title: str = "执行中…",
                 thread_cls=TaskThread, cancellable: bool = True):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(460)
        self._thread_cls = thread_cls
        self._thread = None
        self.result_data = None
        self.error = ""
        self.cancel_requested = False
        self.completed = False

        layout = QVBoxLayout(self)
        self.phase_label = QLabel("准备中…")
        layout.addWidget(self.phase_label)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setValue(0)
        layout.addWidget(self.bar)

        self.counter_label = QLabel("已处理 0")
        layout.addWidget(self.counter_label)

        self.path_label = QLabel("")
        self.path_label.setWordWrap(True)
        layout.addWidget(self.path_label)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setEnabled(cancellable)
        self.cancel_button.clicked.connect(self.request_cancel)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

    # --- 执行 ---
    def start(self, task):
        self._thread = self._thread_cls(task)
        self._thread.progress.connect(self._on_progress)
        self._thread.finished_ok.connect(self._on_finished)
        self._thread.failed.connect(self._on_failed)
        finished = getattr(self._thread, "finished", None)
        if finished is not None and hasattr(finished, "connect"):
            # run() 真正返回后才清理，避免在线程还在跑时销毁 QThread。
            finished.connect(self._thread.deleteLater)
        self._thread.start()
        return self

    def _thread_running(self) -> bool:
        thread = self._thread
        if thread is None:
            return False
        try:
            return bool(thread.isRunning())
        except (AttributeError, RuntimeError):  # 测试假线程 / 对象已回收
            return False

    def wait_task(self) -> None:
        thread = self._thread
        try:
            wait = getattr(thread, "wait", None)
        except RuntimeError:
            return
        if callable(wait):
            wait()

    @property
    def was_cancelled(self) -> bool:
        if self.cancel_requested:
            return True
        data = self.result_data or {}
        return bool(data.get("cancelled")) if isinstance(data, dict) else False

    # --- 关窗保护（0.5.2）---
    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 虚函数
        """任务运行中不允许关窗：先请求取消并忽略本次关闭。"""
        if self._thread_running():
            self._begin_cancel_on_close()
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self) -> None:
        """Esc/关窗都走这里：运行中先取消，等任务处理完当前文件自己结束。"""
        if self._thread_running():
            self._begin_cancel_on_close()
            return
        super().reject()

    def _begin_cancel_on_close(self) -> None:
        if not self.cancel_requested:
            self.request_cancel()
        self.message_label.setText(
            "任务仍在运行：已请求取消，处理完当前文件后自动关闭。")

    # --- 槽 ---
    def request_cancel(self) -> None:
        self.cancel_requested = True
        if self._thread is not None:
            self._thread.token.cancel()
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("正在取消…")
        self.message_label.setText("正在取消：当前文件处理完即停止。")

    def _on_progress(self, event) -> None:
        phase = getattr(event, "phase", "") or ""
        processed = int(getattr(event, "processed", 0) or 0)
        total = int(getattr(event, "total", 0) or 0)
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(min(processed, total))
            self.counter_label.setText(f"已处理 {processed} / {total}")
        else:
            self.bar.setRange(0, 0)
            self.counter_label.setText(f"已处理 {processed}（总量未知）")
        self.phase_label.setText(f"阶段：{phase or '-'}")
        current = str(getattr(event, "current_path", "") or "")
        if current:
            self.path_label.setText(current)
        message = str(getattr(event, "message", "") or "")
        if message:
            self.message_label.setText(message)

    def _on_finished(self, result) -> None:
        self.result_data = result
        self.completed = True
        self.accept()

    def _on_failed(self, message: str) -> None:
        self.error = message
        self.completed = True
        if self.isVisible():
            QMessageBox.warning(self, "执行失败", message)
        # 此处 run() 可能还没返回，必须绕过“运行中不许关窗”的保护。
        super().reject()


def run_with_progress(parent, title: str, task, thread_cls=TaskThread,
                      cancellable: bool = True) -> ProgressDialog:
    """阻塞直到任务结束（对话框自带事件循环），返回对话框供调用方读取结果。"""
    dialog = ProgressDialog(parent, title=title, thread_cls=thread_cls,
                            cancellable=cancellable)
    dialog.start(task)
    if not dialog.completed:
        dialog.exec()
    dialog.wait_task()
    return dialog
