"""
截图翻译 / 框选翻译 的界面部分。

- 截图翻译：像常见翻译软件那样，按快捷键（默认 Ctrl+Alt+D，Windows 下全局有效）后
  框选屏幕任意位置，离线识字再离线翻译，结果显示在框选区域旁边的小窗里；
  勾选“实时”后，小窗会持续盯着这块区域，内容一变就重新翻译。
- 框选翻译：在 PDF 页面上框一块区域，直接读出 PDF 里的原文（不经过识字，不会认错字），
  扫描件没有文字时再自动识字。
"""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PyQt6.QtCore import (
    QBuffer, QByteArray, QIODevice, QObject, QPoint,
    QRect, QRectF, Qt, QThread, QTimer, pyqtSignal,
)
from PyQt6.QtGui import (
    QColor, QGuiApplication, QPainter, QPen, QPixmap, QScreen,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QProgressBar, QProgressDialog, QPushButton, QVBoxLayout, QWidget,
)

from ..core import offline_translate as ot

logger = logging.getLogger(__name__)

SCREEN_HOTKEY = "Ctrl+Alt+D"


def pixmap_to_png(pix: QPixmap) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    buf.close()
    return bytes(data)


# ----------------------------------------------------------------------
# 后台任务
# ----------------------------------------------------------------------
class _TranslateJob(QThread):
    recognized = pyqtSignal(str)                # 识字结果（只在传入图片时发出）
    finished_ok = pyqtSignal(str, str, str)     # 原文, 译文, 方向
    failed = pyqtSignal(str, object)            # 提示, 缺的模型语言对(或 None)

    def __init__(self, text: Optional[str], png: Optional[bytes], target: Optional[str], parent=None):
        super().__init__(parent)
        self._text = text
        self._png = png
        self._target = target

    def run(self):
        try:
            text = self._text
            if text is None and self._png is not None:
                text = ot.ocr_png(self._png)
                self.recognized.emit(text)
            if not (text or "").strip():
                self.failed.emit("没有识别到文字", None)
                return
            clean, translated, direction = ot.translate(text, self._target)
            self.finished_ok.emit(clean, translated, direction)
        except ot.ModelMissing as e:
            self.failed.emit(str(e), e.pair)
        except ot.TranslateError as e:
            self.failed.emit(str(e), None)
        except Exception as e:  # pragma: no cover - 兜底
            logger.exception("翻译失败")
            self.failed.emit(f"翻译失败：{e}", None)


class _OcrJob(QThread):
    """实时模式下只识字，用来判断区域里的文字有没有变。"""
    done = pyqtSignal(str)

    def __init__(self, png: bytes, parent=None):
        super().__init__(parent)
        self._png = png

    def run(self):
        try:
            self.done.emit(ot.ocr_png(self._png))
        except Exception:
            self.done.emit("")


# ----------------------------------------------------------------------
# 模型下载 / 导入（后台进行，不弹出会挡住界面的模态对话框）
# ----------------------------------------------------------------------
def pair_name(pair: Tuple[str, str]) -> str:
    return f"{ot.LANG_NAMES[pair[0]]}→{ot.LANG_NAMES[pair[1]]}"


def warm_up_async(ocr: bool = False):
    """在后台预先加载翻译模型（和识字模型），第一次翻译不用干等。"""
    def run():
        try:
            ot.warm_up()
            if ocr:
                ot._load_ocr()
        except Exception:
            logger.debug("预加载失败", exc_info=True)
    threading.Thread(target=run, name="TranslateWarmUp", daemon=True).start()


class ModelDownloads(QObject):
    """下载 / 导入离线翻译模型。在后台线程里做（守护线程，退出程序时不会卡住），
    通过信号回到界面线程。翻译小窗和“离线翻译模型”菜单共用同一份下载。"""

    progress = pyqtSignal(object, int, int)     # 语言对, 已下载字节, 总字节(未知为 0)
    finished = pyqtSignal(object, str)          # 语言对, 空串=成功，否则是错误提示

    def __init__(self):
        super().__init__()
        self._running: dict = {}                # 语言对 → 取消标记（threading.Event）
        # 先于其他接收者处理：它们收到“完成”时，这个语言对已经不算在下载中了
        self.finished.connect(self._forget)

    def is_running(self, pair) -> bool:
        return tuple(pair) in self._running

    def start(self, pair: Tuple[str, str]):
        pair = tuple(pair)
        if pair in self._running:
            return
        cancel = threading.Event()
        self._running[pair] = cancel

        def cb(done, total):
            self.progress.emit(pair, int(done), int(total))
            return not cancel.is_set()

        def run():
            msg = ""
            try:
                ot.download_package(pair, cb)
            except ot.TranslateError as e:
                msg = str(e)
            except Exception as e:  # pragma: no cover - 兜底
                msg = f"下载失败：{e}"
            self.finished.emit(pair, msg)

        threading.Thread(target=run, name=f"ModelDownload-{pair[0]}_{pair[1]}", daemon=True).start()

    def cancel(self, pair):
        ev = self._running.get(tuple(pair))
        if ev is not None:
            ev.set()

    def _forget(self, pair, msg):
        self._running.pop(tuple(pair), None)
        if not msg:
            warm_up_async()

    def import_file(self, path: str, done: Callable[[Optional[Tuple[str, str]], str], None]):
        """在后台解压安装模型文件，装完在界面线程调用 done(语言对或 None, 错误提示)。"""
        relay = _Relay(self)
        relay.done.connect(lambda pair, msg: (done(pair, msg), relay.deleteLater()))

        def run():
            try:
                pair = ot.install_package(Path(path))
                relay.done.emit(pair, "")
            except ot.TranslateError as e:
                relay.done.emit(None, str(e))
            except Exception as e:  # pragma: no cover
                relay.done.emit(None, f"导入失败：{e}")
        threading.Thread(target=run, name="ModelImport", daemon=True).start()


class _Relay(QObject):
    done = pyqtSignal(object, str)


_downloads: Optional[ModelDownloads] = None


def downloads() -> ModelDownloads:
    global _downloads
    if _downloads is None:
        _downloads = ModelDownloads()
    return _downloads


def choose_model_file(parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "导入离线翻译模型", "",
                                          "Argos 模型 (*.argosmodel *.zip);;所有文件 (*)")
    return path


def import_model(parent: QWidget) -> bool:
    """选择模型文件并导入（“离线翻译模型”菜单用）。"""
    path = choose_model_file(parent)
    if not path:
        return False
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        pair = ot.install_package(Path(path))
    except ot.TranslateError as e:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(parent, "导入失败", str(e))
        return False
    QApplication.restoreOverrideCursor()
    warm_up_async()
    QMessageBox.information(parent, "导入完成", f"已导入{pair_name(pair)}离线翻译模型。")
    return True


def download_model(parent: QWidget, pair: Tuple[str, str]) -> bool:
    """在主窗口里下载模型（带进度的对话框，可取消）。成功返回 True。"""
    pair = tuple(pair)
    name = pair_name(pair)
    mgr = downloads()
    dlg = QProgressDialog(f"正在下载{name}离线翻译模型…", "取消", 0, 0, parent)
    dlg.setWindowTitle("下载模型")
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(0)
    outcome = {"msg": None}

    def on_progress(p, done, total):
        if p != pair:
            return
        if total > 0:
            dlg.setMaximum(1000)
            dlg.setValue(int(done * 1000 / total))
            dlg.setLabelText(f"正在下载{name}离线翻译模型… {done / 1048576:.1f} / {total / 1048576:.1f} MB")
        else:
            dlg.setLabelText(f"正在下载{name}离线翻译模型… {done / 1048576:.1f} MB")

    def on_finished(p, msg):
        if p != pair:
            return
        outcome["msg"] = msg
        dlg.reset()
        dlg.close()

    mgr.progress.connect(on_progress)
    mgr.finished.connect(on_finished)
    dlg.canceled.connect(lambda: mgr.cancel(pair))
    mgr.start(pair)
    if outcome["msg"] is None:
        dlg.exec()
    mgr.progress.disconnect(on_progress)
    mgr.finished.disconnect(on_finished)
    if outcome["msg"] is None:
        outcome["msg"] = "已取消下载"
    if outcome["msg"]:
        QMessageBox.warning(parent, "没有装好模型",
                            outcome["msg"] + "\n\n网络不通时，可以在别处下载 .argosmodel 文件后用“从文件导入”。")
        return False
    return True


class _ModelPanel(QFrame):
    """翻译小窗里的“缺少模型”提示条：直接在小窗里下载或导入，带进度条和取消按钮。"""

    installed = pyqtSignal(object)      # 装好了某个语言对

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("modelPanel")
        self.setStyleSheet("#modelPanel{background:#fff8e1;border:1px solid #f0d58c;border-radius:4px;}")
        self._pair: Optional[Tuple[str, str]] = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)
        self._msg = QLabel()
        self._msg.setWordWrap(True)
        lay.addWidget(self._msg)
        self._bar = QProgressBar()
        self._bar.setTextVisible(True)
        self._bar.hide()
        lay.addWidget(self._bar)
        row = QHBoxLayout()
        self.download_btn = QPushButton("下载模型")
        self.download_btn.setDefault(True)
        self.download_btn.clicked.connect(self._download)
        self.import_btn = QPushButton("从文件导入…")
        self.import_btn.clicked.connect(self._import)
        self.cancel_btn = QPushButton("取消下载")
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.hide()
        row.addWidget(self.download_btn)
        row.addWidget(self.import_btn)
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        lay.addLayout(row)
        mgr = downloads()
        mgr.progress.connect(self._on_progress)
        mgr.finished.connect(self._on_finished)
        self.hide()

    @property
    def pair(self):
        return self._pair

    def show_for(self, pair: Tuple[str, str], note: str = ""):
        self._pair = tuple(pair)
        busy = downloads().is_running(self._pair)
        self._set_busy(busy)
        if not busy:
            self._msg.setText(note or (
                f"第一次使用{pair_name(self._pair)}翻译，需要先下载离线翻译模型（约 70 MB）。"
                "只需下载一次，以后不联网也能翻译。"))
        self.show()

    def _set_busy(self, busy: bool, text: str = ""):
        self.download_btn.setEnabled(not busy)
        self.import_btn.setEnabled(not busy)
        self.cancel_btn.setVisible(busy)
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setText("取消下载")
        self._bar.setVisible(busy)
        if busy:
            self._bar.setRange(0, 0)
            self._msg.setText(text or f"正在下载{pair_name(self._pair)}离线翻译模型…")

    def _download(self):
        if self._pair is None:
            return
        self._set_busy(True)
        downloads().start(self._pair)

    def _cancel(self):
        if self._pair is not None:
            downloads().cancel(self._pair)
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText("正在取消…")

    def _import(self):
        path = choose_model_file(self.window())
        if not path:
            return
        self._set_busy(True, "正在导入模型文件…")
        self.cancel_btn.hide()
        downloads().import_file(path, self._on_imported)

    def _on_imported(self, pair, msg):
        if msg:
            self._set_busy(False)
            self._msg.setText(f"导入没有成功：{msg}")
            return
        warm_up_async()
        self._done(tuple(pair))

    def _on_progress(self, pair, done, total):
        if pair != self._pair:
            return
        if total > 0:
            self._bar.setRange(0, 1000)
            self._bar.setValue(int(done * 1000 / total))
            self._bar.setFormat(f"{done / 1048576:.1f} / {total / 1048576:.1f} MB")
        else:
            self._bar.setFormat(f"{done / 1048576:.1f} MB")

    def _on_finished(self, pair, msg):
        if pair != self._pair:
            return
        if msg:
            self._set_busy(False)
            self._msg.setText(f"下载没有完成：{msg}\n可以再试一次；网络不通时，可以在别处下载"
                              " .argosmodel 文件后点“从文件导入”。")
            return
        self._done(pair)

    def _done(self, pair):
        self._set_busy(False)
        if self._pair == pair or self._pair is None:
            self.hide()
        self.installed.emit(pair)


# ----------------------------------------------------------------------
# 结果小窗
# ----------------------------------------------------------------------
class TranslationPopup(QWidget):
    """显示原文和译文的小窗。原文可以改，改完点“重新翻译”。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("翻译")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.resize(420, 320)
        self._job: Optional[_TranslateJob] = None
        self._ocr_job: Optional[_OcrJob] = None
        self._pending: Optional[Tuple[Optional[str], Optional[bytes]]] = None
        self._grabber: Optional[Callable[[], Optional[bytes]]] = None
        self._last_ocr = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        top = QHBoxLayout()
        self._dir = QComboBox()
        self._dir.addItems(["自动", "译成中文", "译成英文"])
        self._dir.setToolTip("中文默认译成英文，其他语言默认译成中文")
        self._dir.currentIndexChanged.connect(lambda _i: self.retranslate())
        top.addWidget(QLabel("方向:"))
        top.addWidget(self._dir)
        top.addStretch(1)
        self._live = QCheckBox("实时")
        self._live.setToolTip("持续盯着框选的屏幕区域，文字变了就重新翻译")
        self._live.toggled.connect(self._on_live_toggled)
        self._live.hide()
        top.addWidget(self._live)
        self._status = QLabel("")
        self._status.setStyleSheet("color:#888")
        self._status.setMinimumWidth(self._status.fontMetrics().horizontalAdvance("英文→中文模型已装好") + 6)
        top.addWidget(self._status)
        lay.addLayout(top)

        # 缺少模型时显示在小窗里的下载 / 导入提示（不弹模态对话框，
        # 免得提示框被置顶的小窗挡住、整个程序又在等它而点不动）
        self._model = _ModelPanel(self)
        self._model.installed.connect(self._on_model_installed)
        lay.addWidget(self._model)

        self._src = QPlainTextEdit()
        self._src.setPlaceholderText("原文")
        self._dst = QPlainTextEdit()
        self._dst.setReadOnly(True)
        self._dst.setPlaceholderText("译文")
        self._dst.setStyleSheet("QPlainTextEdit{background:#f6f9fe}")
        lay.addWidget(self._src, 2)
        lay.addWidget(self._dst, 3)

        btns = QHBoxLayout()
        again = QPushButton("重新翻译")
        again.clicked.connect(self.retranslate)
        copy_src = QPushButton("复制原文")
        copy_src.clicked.connect(lambda: QApplication.clipboard().setText(self._src.toPlainText()))
        copy_dst = QPushButton("复制译文")
        copy_dst.setDefault(True)
        copy_dst.clicked.connect(lambda: QApplication.clipboard().setText(self._dst.toPlainText()))
        btns.addWidget(again)
        btns.addStretch(1)
        btns.addWidget(copy_src)
        btns.addWidget(copy_dst)
        lay.addLayout(btns)

        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self._poll_live)

    # -- 外部调用 --
    def translate_text(self, text: str):
        self._set_grabber(None)
        self._src.setPlainText(text)
        self._run(text, None)

    def translate_image(self, png: bytes, grabber: Optional[Callable[[], Optional[bytes]]] = None):
        self._set_grabber(grabber)
        self._src.setPlainText("")
        self._run(None, png)

    def retranslate(self):
        text = self._src.toPlainText()
        if text.strip():
            self._run(text, None)

    def place_near(self, global_rect: QRect):
        """放在框选区域的右侧或下方，尽量不挡住被翻译的内容。"""
        screen = QGuiApplication.screenAt(global_rect.center()) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        w, h = self.width(), self.height()
        x, y = global_rect.right() + 12, global_rect.top()
        if x + w > avail.right():
            x = global_rect.left() - w - 12
        if x < avail.left():
            x = max(avail.left(), min(global_rect.left(), avail.right() - w))
            y = global_rect.bottom() + 12
            if y + h > avail.bottom():
                y = global_rect.top() - h - 12
        y = max(avail.top(), min(y, avail.bottom() - h))
        self.move(x, y)

    def closeEvent(self, event):
        self._live.setChecked(False)
        self._timer.stop()
        super().closeEvent(event)

    def stop_live(self):
        self._live.setChecked(False)
        self._timer.stop()

    def shutdown(self):
        """退出程序前调用：停掉实时刷新，等后台识字/翻译线程结束，避免线程没结束就被销毁。"""
        self.stop_live()
        self._pending = None
        for job in (self._job, self._ocr_job):
            if job is not None and job.isRunning():
                job.wait()
        self.close()

    # -- 内部 --
    def _target(self) -> Optional[str]:
        return {1: "zh", 2: "en"}.get(self._dir.currentIndex())

    def _set_grabber(self, grabber):
        self._grabber = grabber
        self._last_ocr = ""
        self._live.setVisible(grabber is not None)
        if grabber is None:
            self._live.setChecked(False)

    def _run(self, text: Optional[str], png: Optional[bytes]):
        if self._job is not None and self._job.isRunning():
            self._pending = (text, png)
            return
        self._status.setText("识字中…" if text is None else "翻译中…")
        job = _TranslateJob(text, png, self._target(), self)
        job.recognized.connect(self._on_recognized)
        job.finished_ok.connect(self._on_done)
        job.failed.connect(self._on_failed)
        job.finished.connect(lambda j=job: self._job_done(j))
        self._job = job
        job.start()

    def _job_done(self, job):
        if self._job is job:
            self._job = None
        job.deleteLater()
        self._next()

    def _next(self):
        if self._pending is not None:
            text, png = self._pending
            self._pending = None
            self._run(text, png)

    def _on_recognized(self, text: str):
        self._last_ocr = text
        self._src.setPlainText(text)
        self._status.setText("翻译中…")

    def _on_done(self, original: str, translated: str, direction: str):
        # 翻译成功了，缺模型的提示就不再需要（还在下载时留着，好看到进度）
        if self._model.isVisible() and not downloads().is_running(self._model.pair or ()):
            self._model.hide()
        if not self._src.hasFocus():
            self._src.setPlainText(original)
        self._dst.setPlainText(translated)
        a, b = direction.split("→")
        self._status.setText(f"{ot.LANG_NAMES.get(a, a)}→{ot.LANG_NAMES.get(b, b)}")

    def _on_failed(self, msg: str, pair):
        self._status.setText("")
        if pair is not None:
            self._live.setChecked(False)
            self._dst.setPlainText("")
            self._model.show_for(tuple(pair))
            self.raise_()
            self.activateWindow()
            return
        self._dst.setPlainText(msg)

    def _on_model_installed(self, pair):
        self._status.setText(f"{pair_name(tuple(pair))}模型已装好")
        self.retranslate()

    def _on_live_toggled(self, on: bool):
        if on and self._grabber is not None:
            self._timer.start()
            self._status.setText("实时翻译中")
        else:
            self._timer.stop()

    def _poll_live(self):
        if self._grabber is None or (self._ocr_job is not None and self._ocr_job.isRunning()):
            return
        if self._job is not None and self._job.isRunning():
            return
        png = self._grabber()
        if not png:
            return
        job = _OcrJob(png, self)
        job.done.connect(self._on_live_text)
        job.finished.connect(lambda j=job: self._ocr_done(j))
        self._ocr_job = job
        job.start()

    def _ocr_done(self, job):
        if self._ocr_job is job:
            self._ocr_job = None
        job.deleteLater()

    def _on_live_text(self, text: str):
        norm = " ".join(text.split())
        if not norm or norm == " ".join(self._last_ocr.split()):
            return
        self._last_ocr = text
        self._src.setPlainText(text)
        self._run(text, None)


# ----------------------------------------------------------------------
# 屏幕框选
# ----------------------------------------------------------------------
class _ScreenOverlay(QWidget):
    selected = pyqtSignal(object, QRect)     # (QScreen, 屏幕内逻辑坐标)
    cancelled = pyqtSignal()

    def __init__(self, screen: QScreen, shot: QPixmap):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._screen = screen
        self._shot = shot
        self._start: Optional[QPoint] = None
        self._end: Optional[QPoint] = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(screen.geometry())

    def _rect(self) -> QRect:
        if self._start is None or self._end is None:
            return QRect()
        return QRect(self._start, self._end).normalized()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.drawPixmap(self.rect(), self._shot)
        p.fillRect(self.rect(), QColor(0, 0, 0, 90))
        r = self._rect()
        if not r.isEmpty():
            dpr = self._shot.devicePixelRatio() or 1.0
            src = QRectF(r.x() * dpr, r.y() * dpr, r.width() * dpr, r.height() * dpr)
            p.drawPixmap(QRectF(r), self._shot, src)
            p.setPen(QPen(QColor(31, 95, 191), 2))
            p.drawRect(r)
            p.setPen(QColor(255, 255, 255))
            p.drawText(r.adjusted(0, -20, 0, 0).topLeft() + QPoint(2, 14), f"{r.width()} × {r.height()}")
        else:
            p.setPen(QColor(255, 255, 255))
            p.drawText(self.rect().adjusted(0, 40, 0, 0),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       "拖动鼠标框选要翻译的区域，右键或 Esc 取消")
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            return
        self._start = self._end = e.position().toPoint()
        self.update()

    def mouseMoveEvent(self, e):
        if self._start is not None:
            self._end = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self._start is None:
            return
        self._end = e.position().toPoint()
        r = self._rect()
        if r.width() < 6 or r.height() < 6:
            self._start = self._end = None
            self.update()
            return
        self.selected.emit(self._screen, r)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()


def _crop(shot: QPixmap, r: QRect) -> QPixmap:
    dpr = shot.devicePixelRatio() or 1.0
    return shot.copy(QRect(round(r.x() * dpr), round(r.y() * dpr),
                           round(r.width() * dpr), round(r.height() * dpr)))


class ScreenTranslator(QObject):
    """管理截图翻译：框选屏幕 → 识字 → 翻译 → 小窗显示。"""

    def __init__(self, parent_widget: QWidget):
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._overlays: List[_ScreenOverlay] = []
        self._shots = {}
        # 小窗不挂在主窗口下：编辑器最小化时，截图翻译的结果照样能显示
        self.popup = TranslationPopup(None)

    def start(self):
        if self._overlays:
            return
        self._popup_was_visible = self.popup.isVisible()
        self.popup.stop_live()
        self.popup.hide()
        # 先让小窗真正消失再截屏
        QTimer.singleShot(120, self._grab_and_show)

    def _grab_and_show(self):
        # 用户框选的这一两秒里先把识字、翻译模型加载好
        warm_up_async(ocr=True)
        for screen in QGuiApplication.screens():
            try:
                shot = screen.grabWindow(0)
            except Exception:
                logger.exception("截屏失败")
                continue
            ov = _ScreenOverlay(screen, shot)
            ov.selected.connect(self._on_selected)
            ov.cancelled.connect(self._on_cancelled)
            self._overlays.append(ov)
            self._shots[id(screen)] = shot
            ov.show()
            ov.raise_()
            ov.activateWindow()

    def _close_overlays(self):
        for ov in self._overlays:
            ov.close()
        self._overlays = []
        self._shots = {}

    def _on_cancelled(self):
        self._close_overlays()
        if getattr(self, "_popup_was_visible", False):
            self.popup.show()

    def _on_selected(self, screen: QScreen, r: QRect):
        shot = self._shots.get(id(screen))
        self._close_overlays()
        if shot is None:
            return
        png = pixmap_to_png(_crop(shot, r))

        def grab_again() -> Optional[bytes]:
            try:
                return pixmap_to_png(_crop(screen.grabWindow(0), r))
            except Exception:
                return None

        global_rect = r.translated(screen.geometry().topLeft())
        self.popup.place_near(global_rect)
        self.popup.show()
        self.popup.raise_()
        self.popup.translate_image(png, grab_again)

    def translate_text(self, text: str, near: Optional[QRect] = None):
        if near is not None:
            self.popup.place_near(near)
        self.popup.show()
        self.popup.raise_()
        self.popup.translate_text(text)

    def translate_png(self, png: bytes, near: Optional[QRect] = None):
        if near is not None:
            self.popup.place_near(near)
        self.popup.show()
        self.popup.raise_()
        self.popup.translate_image(png, None)


# ----------------------------------------------------------------------
# Windows 全局快捷键
# ----------------------------------------------------------------------
class GlobalHotkey(QObject):
    """在 Windows 上注册系统级快捷键（编辑器不在前台也能用）。其他系统不做任何事。

    用一个单独的线程注册快捷键并收消息，收到后通过 Qt 信号回到界面线程，
    不需要改动 Qt 自己的消息处理。"""

    triggered = pyqtSignal()

    _MOD = {"ctrl": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008}
    _WM_HOTKEY = 0x0312
    _WM_QUIT = 0x0012
    _ID = 0xB0D1

    def __init__(self, sequence: str, callback: Callable[[], None]):
        super().__init__()
        self.ok = False
        self._thread_id = 0
        self._thread: Optional[threading.Thread] = None
        if sys.platform != "win32":
            return
        parts = [p.strip().lower() for p in sequence.split("+")]
        mods = 0x4000  # MOD_NOREPEAT
        key = 0
        for p in parts:
            if p in self._MOD:
                mods |= self._MOD[p]
            elif len(p) == 1:
                key = ord(p.upper())
        if not key:
            return
        self.triggered.connect(callback, Qt.ConnectionType.QueuedConnection)
        ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(mods, key, sequence, ready),
                                        name="GlobalHotkey", daemon=True)
        self._thread.start()
        ready.wait(2.0)

    def _loop(self, mods: int, key: int, sequence: str, ready: threading.Event):
        try:
            import ctypes
            import ctypes.wintypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            self._thread_id = kernel32.GetCurrentThreadId()
            self.ok = bool(user32.RegisterHotKey(None, self._ID, mods, key))
            ready.set()
            if not self.ok:
                logger.info("全局快捷键 %s 已被其他程序占用，只在编辑器内有效", sequence)
                return
            msg = ctypes.wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self._WM_HOTKEY and msg.wParam == self._ID:
                    self.triggered.emit()
            user32.UnregisterHotKey(None, self._ID)
        except Exception:
            logger.debug("全局快捷键线程出错", exc_info=True)
        finally:
            ready.set()

    def unregister(self):
        if not self.ok or not self._thread_id:
            return
        try:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, self._WM_QUIT, 0, 0)
        except Exception:
            pass
        self.ok = False
