"""
耗时操作期间让窗口保持响应。

保存大文件要几百毫秒到几秒。这段时间里窗口照常重画、可以拖动，状态栏显示
“正在保存…”，不会变成“未响应”；键盘和鼠标的操作先攒着，保存完再处理，
所以保存到一半时内容不会被改动。
"""

import threading
import time
from typing import Callable, Optional

from PyQt6.QtCore import QEventLoop
from PyQt6.QtWidgets import QApplication, QProgressBar, QStatusBar

from ..core.fitz_saver import SaveHooks

# 只处理重画、定时器这些，不处理键盘鼠标（留到之后）
_NO_INPUT = QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents


def pump_events(max_ms: int = 10) -> None:
    """让界面喘口气：重画、走定时器，但不处理用户操作。"""
    QApplication.processEvents(_NO_INPUT, max_ms)


class PageProgress:
    """对很多页逐页做同一件事（每页加水印、加页眉……）时用。

    大文件有几百上千页，每页第一次改动前都要先解析，整个过程可能要好几秒。
    每做完一页调用一次 tick：隔一小会儿让窗口重画一下、在 report 里显示做到第几页，
    窗口不会变成“未响应”；键盘鼠标的操作留到做完再处理。
    """

    def __init__(self, report: Optional[Callable[[int, int], None]] = None, every_ms: int = 60):
        self._report = report
        self._every = every_ms / 1000.0
        self._last = time.monotonic()
        self.shown = False          # 有没有显示过进度（很快做完的就不显示）

    def tick(self, done: int, total: int) -> None:
        now = time.monotonic()
        if now - self._last < self._every:
            return
        self.shown = True
        if self._report is not None:
            self._report(done, total)
        pump_events()
        self._last = time.monotonic()


class UiSaveHooks(SaveHooks):
    """给 Document.save / write_copy 用：不碰 PDF 库的耗时步骤放到后台线程，界面继续响应。"""

    def __init__(self, status_bar: Optional[QStatusBar] = None, text: str = "正在保存…"):
        self._status = status_bar
        self._text = text
        self._bar: Optional[QProgressBar] = None
        self._last_pump = time.monotonic()

    # ------------------------------------------------------------------
    def _show_busy(self) -> None:
        if self._status is None or self._bar is not None:
            return
        bar = QProgressBar()
        bar.setRange(0, 0)              # 来回滚动：不知道还要多久
        bar.setTextVisible(False)
        bar.setFixedSize(120, 12)
        self._status.addWidget(bar)
        self._status.showMessage(self._text)
        self._bar = bar

    def close(self) -> None:
        """操作结束后调用：收起状态栏上的进度条。"""
        if self._bar is not None and self._status is not None:
            self._status.removeWidget(self._bar)
            self._bar.deleteLater()
            self._bar = None
            self._status.clearMessage()

    # ------------------------------------------------------------------
    def run_io(self, fn: Callable[[], object]):
        box = {}
        done = threading.Event()

        def work():
            try:
                box["result"] = fn()
            except BaseException as e:      # 原样带回主线程
                box["error"] = e
            finally:
                done.set()

        threading.Thread(target=work, name="save-io", daemon=True).start()
        if not done.wait(0.06):             # 一眨眼就做完的不用显示进度
            self._show_busy()
            while not done.wait(0.012):
                pump_events(20)
        self._last_pump = time.monotonic()
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def progress(self, done: int, total: int) -> None:
        now = time.monotonic()
        if now - self._last_pump >= 0.05:
            if now - self._last_pump >= 0.3:
                self._show_busy()
            pump_events(5)
            self._last_pump = time.monotonic()


__all__ = ["UiSaveHooks", "pump_events"]
