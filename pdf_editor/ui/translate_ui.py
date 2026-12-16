"""
截图翻译 / 框选翻译 的界面部分（译文直接显示在原文的位置上，关掉框恢复原样）。

- 截图翻译（实时框选翻译）：按快捷键（默认 Ctrl+Alt+D，Windows 下全局有效）后框选屏幕
  任意位置，框会一直留在那里：离线识字、离线翻译后，译文按原来的段落位置盖在原文上；
  框里的内容一变（滚动、翻页、字幕…）就自动重新翻译；框可以拖动、拉大缩小；
  框外的鼠标操作、框里的点击和滚轮都照常交给下面的程序。
- 框选翻译：在 PDF 页面上框一块区域，读出 PDF 里的原文（不经过识字，不会认错字），
  译文直接盖在页面上（见 translate_overlay.PageTranslateBox）。
"""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PyQt6.QtCore import QObject, QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor, QGuiApplication, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QRegion,
    QScreen,
)
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
    QProgressBar, QProgressDialog, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from ..core import llm_translate as llm
from ..core import offline_translate as ot
from .translate_overlay import ACCENT, TARGET_LABELS, TranslateSession, paint_layouts

logger = logging.getLogger(__name__)

SCREEN_HOTKEY = "Ctrl+Alt+D"
AI = ot.ENGINE_AI          # 下载 / 安装 AI 模型时用的键（快速模型用语言对）


# ----------------------------------------------------------------------
# 模型下载 / 导入（后台进行，不弹出会挡住界面的模态对话框）
# ----------------------------------------------------------------------
def pair_name(pair) -> str:
    if pair == AI:
        return "AI 翻译"
    return f"{ot.LANG_NAMES[pair[0]]}→{ot.LANG_NAMES[pair[1]]}"


def model_name(key) -> str:
    return "AI 翻译模型" if key == AI else f"{pair_name(key)}离线翻译模型"


def fmt_size(n: int) -> str:
    return f"{n / 1073741824:.1f} GB" if n >= 1 << 30 else f"{max(1, round(n / 1048576))} MB"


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

    progress = pyqtSignal(object, int, int)     # 键（语言对或 "ai"）, 已下载字节, 总字节(未知为 0)
    finished = pyqtSignal(object, str)          # 键, 空串=成功，否则是错误提示
    installed = pyqtSignal(object)              # 某个模型装好了（下载或导入）

    def __init__(self):
        super().__init__()
        self._running: dict = {}                # 键 → 取消标记（threading.Event）
        # 先于其他接收者处理：它们收到“完成”时，这个模型已经不算在下载中了
        self.finished.connect(self._forget)

    @staticmethod
    def _key(key):
        return AI if key == AI else tuple(key)

    def is_running(self, key) -> bool:
        return self._key(key) in self._running

    def start(self, key):
        key = self._key(key)
        if key in self._running:
            return
        cancel = threading.Event()
        self._running[key] = cancel

        def cb(done, total):
            self.progress.emit(key, int(done), int(total))
            return not cancel.is_set()

        def run():
            msg = ""
            try:
                if key == AI:
                    llm.download(cb)
                else:
                    ot.download_package(key, cb)
            except (ot.TranslateError, llm.LlmError) as e:
                msg = str(e)
            except Exception as e:  # pragma: no cover - 兜底
                msg = f"下载失败：{e}"
            self.finished.emit(key, msg)

        threading.Thread(target=run, name=f"ModelDownload-{key}", daemon=True).start()

    def cancel(self, key):
        ev = self._running.get(self._key(key))
        if ev is not None:
            ev.set()

    def _forget(self, key, msg):
        self._running.pop(self._key(key), None)
        if not msg:
            warm_up_async()
            self.installed.emit(self._key(key))

    def import_file(self, path: str, done: Callable[[object, str], None]):
        """在后台安装模型文件（快速模型 .argosmodel，或 AI 模型 .gguf / 运行库 .zip），
        装完在界面线程调用 done(键或 None, 提示)。键不为 None 时提示只是补充说明。"""
        relay = _Relay(self)

        def finish(key, msg):
            done(key, msg)
            if key is not None and (key != AI or llm.is_installed()):
                self.installed.emit(key)
            relay.deleteLater()
        relay.done.connect(finish)

        def run():
            try:
                kind = llm.import_file(path)
                if kind is not None:
                    note = "" if llm.is_installed() else (
                        "已导入 AI 模型，还缺运行库（约 27 MB），点“下载 AI 模型”只会下载缺的部分"
                        if kind == "model" else "已导入 AI 运行库，还缺模型文件")
                    relay.done.emit(AI, note)
                    return
                if not str(path).lower().endswith(".argosmodel"):
                    raise ot.TranslateError(
                        f"不认识这个文件。支持：AI 模型 {llm.MODEL.name}、AI 运行库 {llm.RUNTIME.name}，"
                        "或快速模型 .argosmodel")
                pair = ot.install_package(Path(path))
                relay.done.emit(tuple(pair), "")
            except (ot.TranslateError, llm.LlmError) as e:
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
    path, _ = QFileDialog.getOpenFileName(
        parent, "导入翻译模型", "",
        "翻译模型 (*.gguf *.argosmodel *.zip);;AI 翻译模型 (*.gguf);;快速翻译模型 (*.argosmodel *.zip);;所有文件 (*)")
    return path


def import_model(parent: QWidget) -> bool:
    """选择模型文件并导入（“翻译模型”管理里用）。"""
    path = choose_model_file(parent)
    if not path:
        return False
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        kind = llm.import_file(path)
        key = AI if kind is not None else tuple(ot.install_package(Path(path)))
    except (ot.TranslateError, llm.LlmError) as e:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(parent, "导入失败", str(e))
        return False
    QApplication.restoreOverrideCursor()
    if key == AI and not llm.is_installed():
        QMessageBox.information(parent, "导入完成", "已导入。AI 翻译还缺" + (
            "运行库（约 27 MB），点“下载 AI 模型”只会下载缺的部分。" if kind == "model" else "模型文件。"))
        return True
    warm_up_async()
    downloads().installed.emit(key)
    QMessageBox.information(parent, "导入完成", f"已导入{model_name(key)}。")
    return True


def download_model(parent: QWidget, key) -> bool:
    """在主窗口里下载模型（带进度的对话框，可取消）。成功返回 True。"""
    mgr = downloads()
    key = mgr._key(key)
    name = model_name(key)
    dlg = QProgressDialog(f"正在下载{name}…", "取消", 0, 0, parent)
    dlg.setWindowTitle("下载模型")
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(0)
    outcome = {"msg": None}

    def on_progress(p, done, total):
        if p != key:
            return
        if total > 0:
            dlg.setMaximum(1000)
            dlg.setValue(int(done * 1000 / total))
            dlg.setLabelText(f"正在下载{name}… {done / 1048576:.1f} / {total / 1048576:.1f} MB")
        else:
            dlg.setLabelText(f"正在下载{name}… {done / 1048576:.1f} MB")

    def on_finished(p, msg):
        if p != key:
            return
        outcome["msg"] = msg
        dlg.reset()
        dlg.close()

    mgr.progress.connect(on_progress)
    mgr.finished.connect(on_finished)
    dlg.canceled.connect(lambda: mgr.cancel(key))
    mgr.start(key)
    if outcome["msg"] is None:
        dlg.exec()
    mgr.progress.disconnect(on_progress)
    mgr.finished.disconnect(on_finished)
    if outcome["msg"] is None:
        outcome["msg"] = "已取消下载"
    if outcome["msg"]:
        hint = ("网络不通时，可以在别处下载 " + llm.MODEL.name + " 后用“从文件导入”。" if key == AI
                else "网络不通时，可以在别处下载 .argosmodel 文件后用“从文件导入”。")
        QMessageBox.warning(parent, "没有装好模型", outcome["msg"] + "\n\n" + hint)
        return False
    return True


class _ModelPanel(QFrame):
    """“缺少模型”提示条：直接下载或导入，带进度条和取消按钮。
    选的是 AI 翻译时主推 AI 模型，另给一个“先用快速模型”的小下载。"""

    installed = pyqtSignal(object)      # 装好了某个模型（键）

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("modelPanel")
        self.setStyleSheet("#modelPanel{background:#fff8e1;border:1px solid #f0d58c;border-radius:4px;}"
                           "#modelNote{color:#7a6a3a;font-size:11px;}")
        self._pair: Optional[Tuple[str, str]] = None     # 要翻译的语言对（快速模型按语言对下载）
        self._key = None                                 # 主推下载的模型：AI 或语言对
        self._active = None                              # 正在下载 / 导入的模型
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)
        self._msg = QLabel()
        self._msg.setWordWrap(True)
        lay.addWidget(self._msg)
        self._note = QLabel()
        self._note.setObjectName("modelNote")
        self._note.setWordWrap(True)
        lay.addWidget(self._note)
        self._bar = QProgressBar()
        self._bar.setTextVisible(True)
        self._bar.hide()
        lay.addWidget(self._bar)
        row = QHBoxLayout()
        self.download_btn = QPushButton("下载模型")
        self.download_btn.setDefault(True)
        self.download_btn.clicked.connect(self._download)
        self.fast_btn = QPushButton("先用快速模型")
        self.fast_btn.clicked.connect(self._download_fast)
        self.import_btn = QPushButton("从文件导入…")
        self.import_btn.clicked.connect(self._import)
        self.cancel_btn = QPushButton("取消下载")
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.hide()
        for b in (self.download_btn, self.fast_btn, self.import_btn, self.cancel_btn):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        mgr = downloads()
        mgr.progress.connect(self._on_progress)
        mgr.finished.connect(self._on_finished)
        self.hide()

    @property
    def pair(self):
        return self._pair

    def show_for(self, pair: Optional[Tuple[str, str]], note: str = ""):
        self._pair = tuple(pair) if pair else None
        self._key = AI if ot.ai_wanted_but_missing() or self._pair is None else self._pair
        mgr = downloads()
        self._active = next((k for k in (self._key, self._pair) if k is not None and mgr.is_running(k)), None)
        self._set_busy(self._active is not None)
        if self._active is None:
            self._describe(note)
        self.show()

    def _describe(self, note: str = ""):
        fast_ok = self._pair is not None and ot.is_installed(self._pair)
        if self._key == AI:
            need = llm.remaining_download_bytes()
            self._msg.setText(note or (
                f"AI 翻译需要先下载翻译模型和运行库（约 {fmt_size(need)}），只下载一次，"
                "以后不联网也能翻译；专业术语、长句都译得准。"))
            self._note.setText(llm.LICENSE_NOTE + "下载中断了下次会接着下。")
            self._note.show()
            self.download_btn.setText(f"下载 AI 模型（{fmt_size(need)}）")
            self.fast_btn.setVisible(self._pair is not None and not fast_ok)
            self.fast_btn.setToolTip(f"先下载约 70 MB 的{pair_name(self._pair)}快速模型马上能用；"
                                     "AI 模型下好后自动换成 AI 译文" if self._pair else "")
        else:
            self._msg.setText(note or (
                f"第一次使用{pair_name(self._pair)}翻译，需要先下载离线翻译模型（约 70 MB）。"
                "只需下载一次，以后不联网也能翻译。"))
            self._note.hide()
            self.download_btn.setText("下载模型")
            self.fast_btn.hide()

    def _set_busy(self, busy: bool, text: str = ""):
        self.download_btn.setEnabled(not busy)
        self.fast_btn.setEnabled(not busy)
        self.import_btn.setEnabled(not busy)
        self.cancel_btn.setVisible(busy)
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setText("取消下载")
        self._bar.setVisible(busy)
        if busy:
            self._bar.setRange(0, 0)
            self._msg.setText(text or f"正在下载{model_name(self._active)}…")

    def _start(self, key):
        if key is None:
            return
        self._active = key
        self._set_busy(True)
        downloads().start(key)

    def _download(self):
        self._start(self._key)

    def _download_fast(self):
        self._start(self._pair)

    def _cancel(self):
        if self._active is not None:
            downloads().cancel(self._active)
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText("正在取消…")

    def _import(self):
        path = choose_model_file(self.window())
        if not path:
            return
        self._active = "import"
        self._set_busy(True, "正在导入模型文件（AI 模型要先校验，约十几秒）…")
        self.cancel_btn.hide()
        downloads().import_file(path, self._on_imported)

    def _on_imported(self, key, msg):
        self._active = None
        if key is None:
            self._set_busy(False)
            self._msg.setText(f"导入没有成功：{msg}")
            return
        if key == AI and not llm.is_installed():
            self._set_busy(False)
            self._describe(msg)
            return
        warm_up_async()
        self._done(key)

    def _on_progress(self, key, done, total):
        if key != self._active:
            return
        if total > 0:
            self._bar.setRange(0, 1000)
            self._bar.setValue(int(done * 1000 / total))
            self._bar.setFormat(f"{done / 1048576:.1f} / {total / 1048576:.1f} MB")
        else:
            self._bar.setFormat(f"{done / 1048576:.1f} MB")

    def _on_finished(self, key, msg):
        if key != self._active:
            return
        self._active = None
        if msg:
            self._set_busy(False)
            self._describe()
            if msg.startswith("已取消"):
                self._msg.setText(msg if key == AI else "已取消下载。")
                return
            hint = (f"在别处下载 {llm.MODEL.name} 后点“从文件导入”" if key == AI
                    else "在别处下载 .argosmodel 文件后点“从文件导入”")
            self._msg.setText(f"下载没有完成：{msg}\n可以再试一次；网络不通时，可以{hint}。")
            return
        self._done(key)

    def _done(self, key):
        self._set_busy(False)
        self.hide()
        self.installed.emit(key)


# ----------------------------------------------------------------------
# 缺少模型时的提示小窗
# ----------------------------------------------------------------------
def place_near(widget: QWidget, global_rect: QRect):
    """把小窗放在区域的右侧或下方，尽量不挡住区域本身。"""
    screen = QGuiApplication.screenAt(global_rect.center()) or QGuiApplication.primaryScreen()
    avail = screen.availableGeometry()
    w, h = widget.width(), widget.height()
    x, y = global_rect.right() + 12, global_rect.top()
    if x + w > avail.right():
        x = global_rect.left() - w - 12
    if x < avail.left():
        x = max(avail.left(), min(global_rect.left(), avail.right() - w))
        y = global_rect.bottom() + 12
        if y + h > avail.bottom():
            y = global_rect.top() - h - 12
    y = max(avail.top(), min(y, avail.bottom() - h))
    widget.move(x, y)


class ModelPrompt(QWidget):
    """缺少离线模型时显示的小窗（不是模态对话框，不会挡住别的操作）：直接下载或导入。
    装好后各个翻译框会自动重新翻译。"""

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("离线翻译模型")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.panel = _ModelPanel(self)
        self.panel.installed.connect(lambda _p: self.hide())
        lay.addWidget(self.panel)
        self.setMinimumWidth(420)

    def show_for(self, pair: Optional[Tuple[str, str]], near: Optional[QRect] = None, note: str = ""):
        self.panel.show_for(pair, note)
        self.adjustSize()
        if near is not None:
            place_near(self, near)
        self.show()
        self.raise_()


_prompt: Optional[ModelPrompt] = None
_ai_offered = False


def model_prompt() -> ModelPrompt:
    global _prompt
    if _prompt is None:
        _prompt = ModelPrompt()
    return _prompt


def offer_ai(pair, near: Optional[QRect] = None):
    """选了 AI 翻译但还没下载 AI 模型、先用快速模型译出来时：提示一次（每次运行最多一次）。"""
    global _ai_offered
    if _ai_offered or not ot.ai_wanted_but_missing() or downloads().is_running(AI):
        return
    _ai_offered = True
    if _prompt is not None and _prompt.isVisible():
        return
    model_prompt().show_for(pair, near, note=(
        f"现在先用快速模型翻译，专业术语和长句可能译得不准。下载 AI 翻译模型（约 "
        f"{fmt_size(llm.remaining_download_bytes())}）后会自动换成 AI 译文，以后不联网也能用。\n"
        "不想用 AI 翻译，可以在“翻译引擎”里选“快速”。"))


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
            p.setPen(QPen(ACCENT, 2))
            p.drawRect(r)
            p.setPen(QColor(255, 255, 255))
            p.drawText(r.adjusted(0, -20, 0, 0).topLeft() + QPoint(2, 14), f"{r.width()} × {r.height()}")
        else:
            p.setPen(QColor(255, 255, 255))
            p.drawText(self.rect().adjusted(0, 40, 0, 0),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       "拖动鼠标框出要翻译的区域：译文直接显示在原文上，框会一直跟着内容实时翻译。"
                       "右键或 Esc 取消")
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
        if r.width() < 12 or r.height() < 8:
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


# ----------------------------------------------------------------------
# 屏幕上的实时翻译框
# ----------------------------------------------------------------------
def exclude_from_capture(widget: QWidget) -> bool:
    """让窗口不出现在截屏里（Windows 10 2004 起支持）。这样翻译框盖在原文上时，
    照样能截到下面的原文，内容一变就能重新翻译。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        user32.SetWindowDisplayAffinity.restype = ctypes.c_int
        return bool(user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(widget.winId())), 0x11))
    except Exception:
        logger.debug("设置截屏排除失败", exc_info=True)
        return False


def qimage_rgb(img: QImage):
    """QImage → RGB 的 numpy 数组（拷贝一份，后台线程可以放心用）。"""
    import numpy as np
    img = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    ptr = img.constBits()
    ptr.setsize(h * bpl)
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape(h, bpl)[:, :w * 3]
    return arr.reshape(h, w, 3).copy()


def _signature(img: Optional[QImage]):
    """缩小后的灰度图，用来判断框里的内容有没有变。"""
    import numpy as np
    if img is None or img.isNull() or img.width() < 1:
        return None
    w = 160
    h = max(1, round(w * img.height() / img.width()))
    small = img.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio,
                       Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_Grayscale8)
    ptr = small.constBits()
    ptr.setsize(small.height() * small.bytesPerLine())
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape(small.height(), small.bytesPerLine())[:, :w]
    return arr.astype(np.int16)


def _differs(a, b) -> bool:
    if a is None or b is None or a.shape != b.shape:
        return True
    import numpy as np
    d = np.abs(a - b)
    return int((d > 28).sum()) >= 3 or float(d.mean()) > 2.0


class _LayerWindow(QWidget):
    """盖在原文上显示译文的透明窗：鼠标点击、滚轮都穿过去，照常操作下面的程序。"""

    def __init__(self, box: "LiveScreenBox"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._box = box

    def paintEvent(self, _event):
        if not self._box.showing_translation:
            return
        p = QPainter(self)
        paint_layouts(p, self._box.layouts(1.0, 9.0))
        p.end()


class _FrameWindow(QWidget):
    """框的边和工具条：拖边改大小，拖工具条移动。框里面不属于这个窗口（鼠标直接穿过去）。"""

    RING = 6            # 边框可拖动的宽度
    BAR = 30
    MIN_W, MIN_H = 40, 18

    def __init__(self, box: "LiveScreenBox"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self._box = box
        self._inner = QRect()
        self._drag = None

        bar = QFrame(self)
        bar.setObjectName("trBar")
        bar.setStyleSheet(
            "#trBar{background:#ffffff;border:1px solid #9db5dc;border-radius:4px;}"
            "QToolButton{border:none;padding:2px 7px;color:#1f5fbf;border-radius:3px;}"
            "QToolButton:hover{background:#e6eefb;}"
            "QToolButton:checked{background:#d4e2f8;}"
            "QToolButton:disabled{color:#aaa;}"
            "QLabel{color:#666;}")
        row = QHBoxLayout(bar)
        row.setContentsMargins(6, 1, 3, 1)
        row.setSpacing(1)
        grip = QLabel("⠿ 翻译")
        grip.setToolTip("按住拖动可以移动翻译框；拖框的边可以改大小")
        grip.setCursor(Qt.CursorShape.SizeAllCursor)
        row.addWidget(grip)
        self.status = QLabel("")
        self.status.setMinimumWidth(QLabel().fontMetrics().horizontalAdvance("英文→中文") + 14)
        row.addWidget(self.status, 1)

        def button(text: str, tip: str, slot, checkable: bool = False, checked: bool = False) -> QToolButton:
            b = QToolButton(bar)
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setChecked(checked)          # 先设好初始状态再连信号，不会在框还没建好时触发
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            (b.toggled if checkable else b.clicked).connect(slot)
            row.addWidget(b)
            return b

        self.dir_btn = button(TARGET_LABELS[None], "翻译方向：自动 / 译成中文 / 译成英文",
                              lambda: box.cycle_target())
        self.orig_btn = button("原文", "暂时显示原文（再点一次回到译文）", box.set_show_original, True)
        self.live_btn = button("实时", "框里的内容变了（滚动、换页、视频字幕…）就自动重新翻译",
                               box.set_live, True, True)
        button("刷新", "立即重新识别并翻译", lambda: box.capture_now())
        button("复制", "复制译文", lambda: box.copy())
        close = button("✕", "关闭翻译框，恢复原样（Esc）", lambda: box.close())
        close.setStyleSheet("QToolButton{color:#555;}QToolButton:hover{background:#f6d5d1;color:#b3261e;}")
        self.bar = bar

    # -- 位置 --
    def place(self, region: QRect, avail: QRect):
        R, B = self.RING, self.BAR
        bar_w = max(region.width() + 2 * R, self.bar.sizeHint().width())
        if region.top() - R - B >= avail.top():
            frame = QRect(region.left() - R, region.top() - R - B, bar_w, B + region.height() + 2 * R)
            bar_rect = QRect(0, 0, bar_w, B - 2)
            inner = QRect(R, B + R, region.width(), region.height())
        elif region.bottom() + R + B <= avail.bottom():
            frame = QRect(region.left() - R, region.top() - R, bar_w, region.height() + 2 * R + B)
            bar_rect = QRect(0, region.height() + 2 * R + 2, bar_w, B - 2)
            inner = QRect(R, R, region.width(), region.height())
        else:
            # 框几乎占满整个屏幕高度：工具条放在框里面的顶部
            frame = QRect(region.left() - R, region.top() - R, bar_w, region.height() + 2 * R)
            bar_rect = QRect(R, R, min(bar_w, region.width()), B - 2)
            inner = QRect(R, R, region.width(), region.height())
        self._inner = inner
        self.setGeometry(frame)
        self.bar.setGeometry(bar_rect)
        ring = QRegion(inner.adjusted(-R, -R, R, R)).subtracted(QRegion(inner))
        self.setMask(ring.united(QRegion(bar_rect)))
        self.update()

    def set_status(self, text: str, color: str = "#666"):
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{color};")

    # -- 绘制 --
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        inner = QRectF(self._inner)
        R = self.RING
        ring = QPainterPath()
        ring.addRect(inner.adjusted(-R, -R, R, R))
        ring.addRect(inner)              # 奇偶填充：只涂边框，不碰框里面
        p.fillPath(ring, QColor(31, 95, 191, 28))
        p.setPen(QPen(ACCENT, 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(inner.adjusted(-1, -1, 1, 1))
        p.setBrush(QColor(255, 255, 255))
        p.setPen(QPen(ACCENT, 1.2))
        for pt in (inner.topLeft(), inner.topRight(), inner.bottomLeft(), inner.bottomRight()):
            p.drawRect(QRectF(pt.x() - 3.5, pt.y() - 3.5, 7, 7))
        p.end()

    # -- 鼠标：拖边改大小，拖工具条移动 --
    def _edges_at(self, pos: QPoint) -> int:
        r = self._inner
        R = self.RING
        if not r.adjusted(-R, -R, R, R).contains(pos) or r.contains(pos):
            return 0
        edges = 0
        if pos.x() < r.left() + 2:
            edges |= 1
        if pos.x() > r.right() - 2:
            edges |= 4
        if pos.y() < r.top() + 2:
            edges |= 2
        if pos.y() > r.bottom() - 2:
            edges |= 8
        return edges

    _CURSORS = {1: Qt.CursorShape.SizeHorCursor, 4: Qt.CursorShape.SizeHorCursor,
                2: Qt.CursorShape.SizeVerCursor, 8: Qt.CursorShape.SizeVerCursor,
                3: Qt.CursorShape.SizeFDiagCursor, 12: Qt.CursorShape.SizeFDiagCursor,
                6: Qt.CursorShape.SizeBDiagCursor, 9: Qt.CursorShape.SizeBDiagCursor}

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        edges = self._edges_at(e.position().toPoint())
        self._drag = ("resize" if edges else "move", edges, e.globalPosition().toPoint(),
                      QRect(self._box.region))
        self._box.begin_adjust()

    def mouseMoveEvent(self, e):
        if self._drag is None:
            edges = self._edges_at(e.position().toPoint())
            self.setCursor(self._CURSORS.get(edges, Qt.CursorShape.SizeAllCursor if not edges
                                             else Qt.CursorShape.ArrowCursor))
            return
        kind, edges, start, reg = self._drag
        d = e.globalPosition().toPoint() - start
        r = QRect(reg)
        if kind == "move":
            r.translate(d)
        else:
            if edges & 1:
                r.setLeft(min(r.left() + d.x(), r.right() - self.MIN_W))
            if edges & 4:
                r.setRight(max(r.right() + d.x(), r.left() + self.MIN_W))
            if edges & 2:
                r.setTop(min(r.top() + d.y(), r.bottom() - self.MIN_H))
            if edges & 8:
                r.setBottom(max(r.bottom() + d.y(), r.top() + self.MIN_H))
        self._box.set_region(r)

    def mouseReleaseEvent(self, e):
        if self._drag is not None and e.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self._box.end_adjust()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self._box.close()
        elif e.matches(QKeySequence.StandardKey.Copy):
            self._box.copy()
        else:
            super().keyPressEvent(e)


class LiveScreenBox(TranslateSession):
    """屏幕上的实时翻译框：译文直接盖在框选区域的原文上；框里的内容一变（滚动、
    翻页、字幕…）就重新识字翻译；框可以拖动、拉大缩小；关掉框屏幕恢复原样。"""

    POLL_MS = 400
    closed = pyqtSignal()

    def __init__(self, region: QRect, first_shot: Optional[QImage] = None):
        super().__init__(None)
        self.region = QRect(region)
        self.live = True
        self.adjusting = False
        self._stale = False          # 内容变了，新译文还没出来：先不盖旧译文
        self._waiting = False        # 等内容停下来再识字（滚动中不识）
        self._sig = None
        self._closed = False
        self._prompted = False
        self.excluded = False
        self.layer = _LayerWindow(self)
        self.frame = _FrameWindow(self)
        # 两个窗口都不进截屏：截到的永远是下面的原文
        self.excluded = exclude_from_capture(self.layer) and exclude_from_capture(self.frame)
        if not self.excluded:
            self.live = False
            self.frame.live_btn.setChecked(False)
            self.frame.live_btn.setEnabled(False)
            self.frame.live_btn.setToolTip("这台电脑的系统不支持实时跟随（需要 Windows 10 2004 或更新），"
                                           "可以点“刷新”重新翻译")
        self.changed.connect(self._sync)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(self.POLL_MS)
        self._poll_timer.timeout.connect(self._poll)
        self._place()
        self.layer.show()
        self.frame.show()
        self.frame.raise_()
        self.frame.activateWindow()
        if first_shot is not None and not first_shot.isNull():
            self._translate_image(first_shot)
        else:
            self.capture_now()
        if self.live:
            self._poll_timer.start()

    # -- 状态 --
    @property
    def showing_translation(self) -> bool:
        return (self.translation_ready and not self.show_original and not self.adjusting
                and not self._stale)

    def layout_right(self) -> Optional[float]:
        return float(self.region.width() - 1)

    def set_show_original(self, on: bool):
        self.show_original = bool(on)
        self.layer.update()

    def set_live(self, on: bool):
        self.live = bool(on) and self.excluded
        if self.live:
            self._sig = None
            self._poll_timer.start()
        else:
            self._poll_timer.stop()

    def copy(self):
        text = self.translated_text
        if text:
            QApplication.clipboard().setText(text)
            self.frame.set_status("已复制译文", "#1f7a3a")
            QTimer.singleShot(1500, self._update_ui)

    def refresh(self):
        self.capture_now()

    # -- 位置 --
    def set_region(self, r: QRect):
        self.region = QRect(r).normalized()
        self._place()

    def _screen(self):
        return QGuiApplication.screenAt(self.region.center()) or QGuiApplication.primaryScreen()

    def _place(self):
        self.layer.setGeometry(self.region)
        self.frame.place(self.region, self._screen().availableGeometry())

    def begin_adjust(self):
        self.adjusting = True
        self.layer.update()

    def end_adjust(self):
        self.adjusting = False
        self.capture_now()

    # -- 截取、识字 --
    def _grab_now(self) -> Optional[QImage]:
        screen = self._screen()
        sg = screen.geometry()
        r = self.region.intersected(sg)
        if r.width() < 2 or r.height() < 2:
            return None
        try:
            pm = screen.grabWindow(0, r.x() - sg.x(), r.y() - sg.y(), r.width(), r.height())
        except Exception:
            logger.debug("截取框内画面失败", exc_info=True)
            return None
        return None if pm.isNull() else pm.toImage()

    def capture_now(self):
        if self._closed:
            return
        if self.excluded:
            self._translate_image(self._grab_now())
            return
        # 系统不支持把窗口排除在截屏之外：先把译文藏起来再截，避免截到自己
        self.layer.hide()

        def grab():
            img = self._grab_now()
            if not self._closed:
                self.layer.show()
                self._translate_image(img)
        QTimer.singleShot(90, grab)

    def _translate_image(self, img: Optional[QImage]):
        if self._closed:
            return
        if img is None or img.isNull():
            self.state, self.message = "error", "截取屏幕失败"
            self.changed.emit()
            return
        self._sig = _signature(img)
        self._waiting = False
        scale = img.width() / max(1, self.region.width())
        self.run(message="识字中…", image=qimage_rgb(img), ocr=True, origin=(0.0, 0.0), scale=scale)

    def _poll(self):
        if self._closed or not self.live or self.adjusting:
            return
        img = self._grab_now()
        sig = _signature(img)
        if sig is None:
            return
        if _differs(sig, self._sig):
            # 内容在变：先把旧译文拿掉（免得盖在别的文字上），正在翻的也作废，等它停下来再识字
            self._sig = sig
            self._waiting = True
            if self.state == "busy":
                self.cancel_current("内容有变化…")
            if not self._stale:
                self._stale = True
                self.layer.update()
                self.frame.set_status("内容有变化…")
            return
        if self._waiting:
            self._translate_image(img)

    def _sync(self):
        """翻译状态变了（开始、译完一块、全部译完、出错）。"""
        if self._closed:
            return
        # 新内容的译文（哪怕只译完一块）来了，或者确定没有译文：不再藏着
        if self._fresh or self.state in ("empty", "error", "model"):
            self._stale = False
        self._update_ui()

    def _update_ui(self):
        if self._closed:
            return
        colors = {"error": "#b3261e", "model": "#9a6200", "done": "#1f5fbf"}
        self.frame.set_status(self.status_text(), colors.get(self.state, "#666"))
        self.frame.dir_btn.setText(TARGET_LABELS[self.target])
        self.layer.update()
        if self.state == "model" and self.missing_pair and not self._prompted:
            self._prompted = True          # 每次缺模型只弹一次，不在每次状态刷新时都弹
            model_prompt().show_for(self.missing_pair, near=self.region)
        elif self.state != "model":
            self._prompted = False
        if self.fell_back_to_fast:
            offer_ai(self.direction_pair(), self.region)

    # -- 关闭 --
    def suspend(self):
        self._poll_timer.stop()
        self.layer.hide()
        self.frame.hide()

    def resume(self):
        if self._closed:
            return
        self.layer.show()
        self.frame.show()
        if self.live:
            self._poll_timer.start()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._poll_timer.stop()
        self.shutdown()
        self.layer.close()
        self.frame.close()
        self.layer.deleteLater()
        self.frame.deleteLater()
        self.closed.emit()
        self.deleteLater()


class ScreenTranslator(QObject):
    """截图翻译：框选屏幕任意区域 → 在原位显示译文的实时翻译框。

    minimize_editor 为真时，编辑器在最前面的话先把它最小化再截屏（方便翻译它后面的网页、
    软件），关掉翻译框或取消框选后自动还原。编辑器本来就在后面时不动它。"""

    MINIMIZE_WAIT_MS = 400      # 等最小化动画结束再截屏

    def __init__(self, parent_widget: QWidget):
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._overlays: List[_ScreenOverlay] = []
        self._shots = {}
        self._starting = False
        self.box: Optional[LiveScreenBox] = None
        self.minimize_editor = True
        self._minimized: Optional[QWidget] = None
        self._restore_state = Qt.WindowState.WindowNoState

    def start(self):
        if self._overlays or self._starting:
            return
        self._starting = True
        if self.box is not None:
            self.box.suspend()
        delay = 120             # 等翻译框真正消失再截屏
        win = self._parent.window() if self._parent is not None else None
        if (self.minimize_editor and win is not None and win.isVisible() and not win.isMinimized()
                and win.isActiveWindow()):
            self._minimized = win
            self._restore_state = win.windowState()
            win.showMinimized()
            delay = self.MINIMIZE_WAIT_MS
        QTimer.singleShot(delay, self._grab_and_show)

    def _restore_editor(self):
        win, self._minimized = self._minimized, None
        if win is None or not win.isMinimized():
            return          # 用户已经自己把它切回来了
        state = (self._restore_state & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive
        win.setWindowState(state)
        win.show()
        win.raise_()
        win.activateWindow()

    def _grab_and_show(self):
        self._starting = False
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
        if self.box is not None:
            self.box.resume()
        else:
            self._restore_editor()

    def _on_selected(self, screen: QScreen, r: QRect):
        shot = self._shots.get(id(screen))
        self._close_overlays()
        if shot is None:
            self._restore_editor()
            return
        first = _crop(shot, r).toImage()
        self.open_box(r.translated(screen.geometry().topLeft()), first)

    def open_box(self, global_rect: QRect, first_shot: Optional[QImage] = None) -> LiveScreenBox:
        """在屏幕区域 global_rect（逻辑坐标）上打开实时翻译框（同时只有一个）。"""
        old, self.box = self.box, None          # 换框不算“关掉翻译框”，编辑器不还原
        if old is not None:
            old.close()
        box = LiveScreenBox(global_rect, first_shot)
        box.closed.connect(lambda b=box: self._on_box_closed(b))
        self.box = box
        return box

    def _on_box_closed(self, box):
        if self.box is box:
            self.box = None
            self._restore_editor()

    def engine_changed(self):
        if self.box is not None:
            self.box.engine_changed()

    def shutdown(self):
        """退出程序前调用：关掉翻译框，等后台线程结束。"""
        self._close_overlays()
        self._minimized = None
        if self.box is not None:
            self.box.close()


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
