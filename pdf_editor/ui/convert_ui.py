"""
“转换”功能区：PDF 转 Word / 图片 / 文本，图片转 PDF，压缩 PDF，文字识别（OCR）。

用法（在主窗口 _build_ribbon 里、r.finish() 之前或之后都可以）::

    from .convert_ui import add_convert_ribbon_page, set_convert_actions_enabled
    self.convert_actions = add_convert_ribbon_page(self, r)
    # 在 _update_actions_state 里：
    set_convert_actions_enabled(self.convert_actions, self.document is not None)

转换的是编辑器里当前的内容（包括还没保存的修改）：先在内存里按保存的流程生成一份
完整 PDF，再交给后台线程转换，原文件和编辑状态都不受影响。
"""

from __future__ import annotations

import importlib.util
import logging
import os
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QProgressDialog, QPushButton, QRadioButton, QVBoxLayout, QWidget,
)

from ..core import convert as cv
from .ribbon import load_icon

logger = logging.getLogger(__name__)

_NEEDS_DOC = "convert_needs_document"


# ----------------------------------------------------------------------
# 入口
# ----------------------------------------------------------------------
def add_convert_ribbon_page(main_window, ribbon) -> List[QAction]:
    """在功能区加一个“转换”标签页，返回新建的动作列表（便于统一启用 / 禁用）。"""
    ctl = ConvertController(main_window)
    # 控制器挂在主窗口上，避免被回收
    main_window._convert_controller = ctl

    def make(text: str, tip: str, slot: Callable, needs_doc: bool, icon: str) -> QAction:
        act = QAction(load_icon(icon), text, main_window)
        act.setToolTip(tip)
        act.setStatusTip(tip)
        act.setProperty(_NEEDS_DOC, needs_doc)
        act.triggered.connect(lambda _checked=False: slot())
        return act

    a_word = make("PDF转DOCX", "把 PDF 转成可编辑的 DOCX 文档（.docx）", ctl.to_word, True, "convert_word")
    a_img = make("PDF转图片", "把每一页导出成一张图片（PNG / JPG）", ctl.to_images, True, "convert_image")
    a_txt = make("PDF转文本", "提取文档里的文字，保存为纯文本（.txt）", ctl.to_text, True, "convert_text")
    a_i2p = make("图片转PDF", "把多张图片合成一个 PDF，每张一页", ctl.images_to_pdf, False, "image_to_pdf")
    a_cmp = make("压缩PDF", "减小 PDF 文件大小，另存为新文件", ctl.compress, True, "compress")
    a_ocr = make("文字识别", "识别扫描件里的文字，另存一份可搜索、可复制文字的 PDF", ctl.ocr, True, "ocr")

    page = ribbon.add_page("转换")
    g = page.add_group("PDF转出")
    g.add_large(a_word, "convert_word")
    g.add_large(a_img, "convert_image")
    g.add_large(a_txt, "convert_text")
    g = page.add_group("转成PDF")
    g.add_large(a_i2p, "image_to_pdf")
    g = page.add_group("优化")
    g.add_large(a_cmp, "compress")
    g.add_large(a_ocr, "ocr")
    page.finish()

    actions = [a_word, a_img, a_txt, a_i2p, a_cmp, a_ocr]
    set_convert_actions_enabled(actions, getattr(main_window, "document", None) is not None)
    return actions


def set_convert_actions_enabled(actions: List[QAction], has_document: bool) -> None:
    """需要打开文档的动作随文档状态启用 / 禁用；“图片转PDF”始终可用。"""
    for act in actions:
        if act.property(_NEEDS_DOC):
            act.setEnabled(bool(has_document))
        else:
            act.setEnabled(True)


# ----------------------------------------------------------------------
# 后台任务
# ----------------------------------------------------------------------
class _ConvertJob(QThread):
    progress = pyqtSignal(int, int)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)          # 空串表示用户取消

    def __init__(self, fn: Callable[[Callable], object], parent=None):
        super().__init__(parent)
        self._fn = fn
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _callback(self, done: int, total: int) -> bool:
        self.progress.emit(int(done), int(total))
        return not self._cancel

    def run(self):
        try:
            self.succeeded.emit(self._fn(self._callback))
        except cv.ConvertCancelled:
            self.failed.emit("")
        except cv.ConvertError as e:
            self.failed.emit(str(e))
        except MemoryError:
            self.failed.emit("内存不足。可以试试只转换部分页面，或调低分辨率。")
        except Exception as e:  # pragma: no cover - 兜底
            logger.exception("转换失败")
            self.failed.emit(f"转换失败：{e}")


def run_job(main_window, title: str, label: str, fn: Callable[[Callable], object]
            ) -> Tuple[str, object]:
    """显示进度框并在后台线程执行 fn(callback)。

    返回 ("ok", 结果) / ("error", 提示) / ("cancelled", None)。
    取消后会等后台线程真正停下（每页都会检查取消，通常很快），不留半截文件。
    """
    dlg = QProgressDialog(label, "取消", 0, 0, main_window)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setMinimumWidth(360)
    job = _ConvertJob(fn)
    outcome: Dict[str, object] = {"status": "cancelled", "value": None}

    def on_progress(done: int, total: int):
        if total > 0:
            if dlg.maximum() != total:
                dlg.setMaximum(total)
            dlg.setValue(min(done, total))
            dlg.setLabelText(f"{label}  {int(done * 100 / total)}%")

    def on_ok(value):
        outcome["status"], outcome["value"] = "ok", value

    def on_fail(msg: str):
        if msg:
            outcome["status"], outcome["value"] = "error", msg
        else:
            outcome["status"], outcome["value"] = "cancelled", None

    job.progress.connect(on_progress)
    job.succeeded.connect(on_ok)
    job.failed.connect(on_fail)
    job.finished.connect(dlg.close)
    dlg.canceled.connect(job.cancel)

    # PyMuPDF 不保证多线程同时使用安全：转换期间暂停画布和缩略图的重绘
    paused = _pause_rendering(main_window)
    try:
        job.start()
        dlg.exec()
        if job.isRunning():
            job.cancel()
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                if outcome["status"] == "cancelled":
                    _status(main_window, "正在取消…")
                while not job.wait(100):
                    QApplication.processEvents()
            finally:
                QApplication.restoreOverrideCursor()
        QApplication.processEvents()   # 让排队中的结果信号送达
    finally:
        _resume_rendering(paused)
        job.deleteLater()
        dlg.deleteLater()
    return str(outcome["status"]), outcome["value"]


def _pause_rendering(main_window) -> List[QWidget]:
    paused = []
    for name in ("canvas", "thumbnails_widget"):
        w = getattr(main_window, name, None)
        if isinstance(w, QWidget) and w.updatesEnabled():
            w.setUpdatesEnabled(False)
            paused.append(w)
    return paused


def _resume_rendering(widgets: List[QWidget]) -> None:
    for w in widgets:
        try:
            w.setUpdatesEnabled(True)
            w.update()
        except RuntimeError:
            pass


def _status(main_window, text: str, timeout: int = 5000) -> None:
    bar = getattr(main_window, "status", None)
    if bar is None and hasattr(main_window, "statusBar"):
        bar = main_window.statusBar()
    if bar is not None:
        bar.showMessage(text, timeout)


# ----------------------------------------------------------------------
# 当前文档 → 待转换的 PDF
# ----------------------------------------------------------------------
@dataclass
class _Source:
    data: Optional[bytes] = None        # 含未保存修改的完整 PDF（在内存里）
    path: Optional[str] = None          # 或者直接用磁盘上的文件（没有修改时）
    stem: str = "未命名"
    folder: str = ""
    page_count: int = 0
    current_page: int = 0
    note: str = ""                      # 需要提醒用户的话
    save_kwargs: Dict = field(default_factory=dict)   # 压缩时保留原加密

    def open(self):
        return cv.open_source(self.data if self.data is not None else self.path)


def _same_file(a: Optional[str], b: Optional[str]) -> bool:
    if not a or not b:
        return False
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _is_encrypted(document) -> bool:
    settings = getattr(document, "security_settings", None)
    if settings is not None and getattr(settings, "enabled", False):
        return True
    fd = getattr(document, "_fitz_doc", None)
    if fd is not None and (getattr(fd, "is_encrypted", False) or getattr(fd, "needs_pass", False)):
        return True
    pdf = getattr(document, "pdf", None)
    return bool(pdf is not None and getattr(pdf, "is_encrypted", False))


def _default_folder(document) -> str:
    fp = getattr(document, "file_path", None) if document is not None else None
    if fp:
        return os.path.dirname(os.path.abspath(str(fp)))
    try:
        from .recent_files import RecentFilesManager
        d = RecentFilesManager.instance().most_recent_dir()
        if d and os.path.isdir(d):
            return d
    except Exception:
        pass
    return os.path.expanduser("~")


# ----------------------------------------------------------------------
# 选项对话框
# ----------------------------------------------------------------------
class _OptionsDialog(QDialog):
    """输出位置 + 页面范围 + 若干下拉选项的通用小对话框。"""

    def __init__(self, parent, title: str, intro: str, *, output: str, pick_dir: bool = False,
                 file_filter: str = "", page_count: int = 0, current_page: int = 0,
                 show_pages: bool = True, note: str = "", open_file: Optional[str] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        self._pick_dir = pick_dir
        self._filter = file_filter
        self._page_count = page_count
        self._current = current_page
        self._open_file = open_file
        self.pages: Optional[List[int]] = None
        self._combos: Dict[str, QComboBox] = {}

        lay = QVBoxLayout(self)
        if intro:
            lab = QLabel(intro)
            lab.setWordWrap(True)
            lab.setStyleSheet("color:#555;")
            lay.addWidget(lab)
        self.form = QFormLayout()
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        lay.addLayout(self.form)

        row = QHBoxLayout()
        self.out_edit = QLineEdit(output)
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.out_edit, 1)
        row.addWidget(browse)
        self.form.addRow("保存到文件夹：" if pick_dir else "保存为：", row)

        self._page_widgets = None
        if show_pages and page_count > 0:
            box = QWidget()
            pl = QVBoxLayout(box)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.setSpacing(2)
            self.r_all = QRadioButton(f"全部页面（共 {page_count} 页）")
            self.r_cur = QRadioButton(f"当前页（第 {current_page + 1} 页）")
            self.r_custom = QRadioButton("指定页面：")
            self.range_edit = QLineEdit()
            self.range_edit.setPlaceholderText("例如 1-3,5")
            self.range_edit.textEdited.connect(lambda _t: self.r_custom.setChecked(True))
            grp = QButtonGroup(self)
            for r in (self.r_all, self.r_cur, self.r_custom):
                grp.addButton(r)
            self.r_all.setChecked(True)
            crow = QHBoxLayout()
            crow.addWidget(self.r_custom)
            crow.addWidget(self.range_edit, 1)
            pl.addWidget(self.r_all)
            pl.addWidget(self.r_cur)
            pl.addLayout(crow)
            self.form.addRow("页面范围：", box)
            self._page_widgets = box

        self._note = QLabel(note)
        self._note.setWordWrap(True)
        self._note.setStyleSheet("color:#b26a00;")
        self._note.setVisible(bool(note))
        self._extra_layout = QVBoxLayout()
        lay.addLayout(self._extra_layout)
        lay.addWidget(self._note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("开始")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    # 选项
    def add_combo(self, key: str, label: str, items: List[Tuple[str, object]], default: int = 0,
                  hint: Optional[Callable[[object], str]] = None) -> QComboBox:
        combo = QComboBox()
        for text, data in items:
            combo.addItem(text, data)
        combo.setCurrentIndex(default)
        self._combos[key] = combo
        if hint is None:
            self.form.addRow(label, combo)
            return combo
        holder = QWidget()
        vl = QVBoxLayout(holder)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(2)
        tip = QLabel()
        tip.setStyleSheet("color:#777;")
        tip.setWordWrap(True)
        vl.addWidget(combo)
        vl.addWidget(tip)

        def refresh(_i=None):
            tip.setText(hint(combo.currentData()))
        combo.currentIndexChanged.connect(refresh)
        refresh()
        self.form.addRow(label, holder)
        return combo

    def value(self, key: str):
        return self._combos[key].currentData()

    def add_info(self, text: str) -> None:
        lab = QLabel(text)
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#555;")
        self._extra_layout.addWidget(lab)

    @property
    def output(self) -> str:
        return os.path.abspath(os.path.expanduser(self.out_edit.text().strip()))

    def _browse(self):
        cur = self.out_edit.text().strip()
        if self._pick_dir:
            d = QFileDialog.getExistingDirectory(self, "选择保存位置", cur or os.path.expanduser("~"))
            if d:
                self.out_edit.setText(d)
        else:
            path, _ = QFileDialog.getSaveFileName(self, "保存为", cur, self._filter)
            if path:
                ext = _first_ext(self._filter)
                if ext and not path.lower().endswith(ext):
                    path += ext
                self.out_edit.setText(path)

    def _on_accept(self):
        text = self.out_edit.text().strip()
        if not text:
            QMessageBox.warning(self, "请选择保存位置", "还没有填写保存位置。")
            return
        out = self.output
        if not self._pick_dir:
            ext = _first_ext(self._filter)
            if ext and not out.lower().endswith(ext):
                out += ext
                self.out_edit.setText(out)
            if _same_file(out, self._open_file):
                QMessageBox.warning(self, "换个文件名", "不能覆盖正在编辑的文件，请换一个文件名。")
                return
            if os.path.isdir(out):
                QMessageBox.warning(self, "换个文件名", "这里填的是一个文件夹，请填写文件名。")
                return
            if os.path.exists(out):
                ans = QMessageBox.question(self, "文件已存在",
                                           f"{os.path.basename(out)} 已经存在，要覆盖它吗？")
                if ans != QMessageBox.StandardButton.Yes:
                    return
        # 页面范围
        if self._page_widgets is not None:
            if self.r_all.isChecked():
                self.pages = None
            elif self.r_cur.isChecked():
                self.pages = [self._current]
            else:
                if not self.range_edit.text().strip():
                    QMessageBox.warning(self, "页面范围", "请填写要处理的页码，例如 1-3,5")
                    return
                try:
                    self.pages = cv.parse_page_range(self.range_edit.text(), self._page_count)
                except ValueError as e:
                    QMessageBox.warning(self, "页面范围", str(e))
                    return
        self.accept()


def _first_ext(file_filter: str) -> str:
    """从“DOCX 文档 (*.docx)”这样的过滤器里取出 .docx。"""
    i = file_filter.find("*.")
    if i < 0:
        return ""
    j = i + 1
    while j < len(file_filter) and (file_filter[j].isalnum() or file_filter[j] == "."):
        j += 1
    return file_filter[i + 1:j].lower()


class _ImagesDialog(QDialog):
    """图片转 PDF：图片列表（可调整顺序）+ 页面大小 + 输出文件。"""

    def __init__(self, parent, images: List[str], output: str):
        super().__init__(parent)
        self.setWindowTitle("图片转PDF")
        self.setMinimumSize(480, 420)
        lay = QVBoxLayout(self)
        tip = QLabel("每张图片占一页，按下面的顺序排列。可以拖动调整顺序。")
        tip.setStyleSheet("color:#555;")
        lay.addWidget(tip)

        row = QHBoxLayout()
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        row.addWidget(self.list, 1)
        side = QVBoxLayout()
        for text, slot in (("添加图片…", self._add), ("移除", self._remove),
                           ("上移", lambda: self._move(-1)), ("下移", lambda: self._move(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            side.addWidget(b)
        side.addStretch(1)
        row.addLayout(side)
        lay.addLayout(row, 1)
        self._add_paths(images)

        form = QFormLayout()
        self.size_combo = QComboBox()
        self.size_combo.addItem("A4 纸（图片按比例居中）", "A4")
        self.size_combo.addItem("和图片一样大", "fit")
        form.addRow("页面大小：", self.size_combo)
        orow = QHBoxLayout()
        self.out_edit = QLineEdit(output)
        b = QPushButton("浏览…")
        b.clicked.connect(self._browse)
        orow.addWidget(self.out_edit, 1)
        orow.addWidget(b)
        form.addRow("保存为：", orow)
        lay.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("开始")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    @property
    def images(self) -> List[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    @property
    def output(self) -> str:
        out = os.path.abspath(os.path.expanduser(self.out_edit.text().strip()))
        return out if out.lower().endswith(".pdf") else out + ".pdf"

    def _add_paths(self, paths: List[str]):
        for p in paths:
            it = QListWidgetItem(os.path.basename(p))
            it.setToolTip(p)
            it.setData(Qt.ItemDataRole.UserRole, p)
            self.list.addItem(it)

    def _add(self):
        start = os.path.dirname(self.images[-1]) if self.images else os.path.expanduser("~")
        paths, _ = QFileDialog.getOpenFileNames(self, "添加图片", start, _IMAGE_FILTER)
        self._add_paths(paths)

    def _remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))

    def _move(self, step: int):
        row = self.list.currentRow()
        new = row + step
        if row < 0 or not (0 <= new < self.list.count()):
            return
        it = self.list.takeItem(row)
        self.list.insertItem(new, it)
        self.list.setCurrentRow(new)

    def _browse(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存为", self.out_edit.text(), "PDF 文件 (*.pdf)")
        if path:
            self.out_edit.setText(path if path.lower().endswith(".pdf") else path + ".pdf")

    def _on_accept(self):
        if not self.images:
            QMessageBox.warning(self, "图片转PDF", "请先添加图片。")
            return
        if not self.out_edit.text().strip():
            QMessageBox.warning(self, "图片转PDF", "还没有填写保存位置。")
            return
        out = self.output
        parent = self.parent()
        doc = getattr(parent, "document", None)
        if doc is not None and _same_file(out, str(getattr(doc, "file_path", "") or "")):
            QMessageBox.warning(self, "换个文件名", "不能覆盖正在编辑的文件，请换一个文件名。")
            return
        if os.path.exists(out):
            ans = QMessageBox.question(self, "文件已存在", f"{os.path.basename(out)} 已经存在，要覆盖它吗？")
            if ans != QMessageBox.StandardButton.Yes:
                return
        self.accept()


_IMAGE_FILTER = ("图片 (" + " ".join("*" + e for e in cv.IMAGE_EXTENSIONS) + ");;所有文件 (*)")


# ----------------------------------------------------------------------
# 结果提示
# ----------------------------------------------------------------------
def _show_result(main_window, title: str, text: str, path: str, *, is_dir: bool = False,
                 open_in_editor: bool = False) -> None:
    box = QMessageBox(main_window)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(title)
    box.setText(text)
    box.setInformativeText(path)
    b_editor = box.addButton("在编辑器中打开", QMessageBox.ButtonRole.AcceptRole) if open_in_editor else None
    b_file = None if is_dir else box.addButton("打开文件", QMessageBox.ButtonRole.ActionRole)
    b_dir = box.addButton("打开所在文件夹", QMessageBox.ButtonRole.ActionRole)
    box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    clicked = box.clickedButton()
    if b_editor is not None and clicked is b_editor:
        maybe_save = getattr(main_window, "_maybe_save", None)
        if callable(maybe_save) and not maybe_save():
            return
        opener = getattr(main_window, "open_document", None)
        if callable(opener):
            opener(path)
    elif b_file is not None and clicked is b_file:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
    elif clicked is b_dir:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path if is_dir else os.path.dirname(path)))


def _report_failure(main_window, title: str, status: str, value) -> bool:
    """处理失败 / 取消。返回 True 表示已处理（调用方不必再显示结果）。"""
    if status == "ok":
        return False
    if status == "cancelled":
        _status(main_window, "已取消")
    else:
        QMessageBox.warning(main_window, title, str(value))
    return True


def _has_module(*names: str) -> bool:
    for name in names:
        try:
            if importlib.util.find_spec(name) is not None:
                return True
        except (ImportError, ValueError):
            continue
    return False


# ----------------------------------------------------------------------
# 各项功能
# ----------------------------------------------------------------------
class ConvertController:
    def __init__(self, main_window):
        self.mw = main_window

    # 准备当前文档 -------------------------------------------------------
    def _source(self) -> Optional[_Source]:
        mw = self.mw
        doc = getattr(mw, "document", None)
        if doc is None:
            QMessageBox.information(mw, "转换", "请先打开一个 PDF 文档。")
            return None
        canvas = getattr(mw, "canvas", None)
        finish = getattr(canvas, "_finish_inline_edit", None)
        if callable(finish):
            try:
                finish()   # 正在输入的文字先提交
            except Exception:
                logger.debug("提交正在编辑的文字失败", exc_info=True)

        fp = str(doc.file_path) if getattr(doc, "file_path", None) else None
        src = _Source(
            stem=os.path.splitext(os.path.basename(fp))[0] if fp else "未命名",
            folder=_default_folder(doc),
            page_count=int(getattr(doc, "page_count", 0) or 0),
            current_page=int(getattr(canvas, "_current_page_index", 0) or 0),
        )
        src.current_page = max(0, min(src.current_page, max(0, src.page_count - 1)))
        encrypted = _is_encrypted(doc)
        on_disk = bool(fp and os.path.isfile(fp))

        # 没改过、也没加密：直接用磁盘上的原文件，最完整也最快
        if on_disk and not getattr(doc, "modified", True) and not encrypted:
            src.path = fp
            return src

        # 有修改（或加密）：按保存的流程在内存里生成一份完整 PDF
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            from ..core import fitz_saver
            out = fitz_saver.build_output(doc)
            try:
                src.data = out.tobytes(garbage=3, deflate=True)
                try:
                    src.page_count = out.page_count
                except Exception:
                    pass
            finally:
                out.close()
            enc = getattr(fitz_saver, "_encryption_kwargs", None)
            if callable(enc):
                try:
                    src.save_kwargs = dict(enc(doc) or {})
                except Exception:
                    src.save_kwargs = {}
            return src
        except Exception as e:
            logger.exception("生成转换用的 PDF 失败")
            if on_disk and not encrypted:
                src.path = fp
                src.note = "注意：当前的修改没能一起转换，将按上次保存的文件转换。"
                return src
            QMessageBox.critical(mw, "转换", f"无法读取当前文档内容。\n\n原因：{e}")
            return None
        finally:
            QApplication.restoreOverrideCursor()

    def _open_file(self) -> Optional[str]:
        doc = getattr(self.mw, "document", None)
        fp = getattr(doc, "file_path", None) if doc is not None else None
        return str(fp) if fp else None

    # PDF 转 Word -------------------------------------------------------
    def to_word(self):
        mw = self.mw
        if not _has_module("pdf2docx"):
            QMessageBox.information(
                mw, "PDF转DOCX",
                "PDF 转 DOCX 需要先安装 pdf2docx 组件。\n\n"
                "安装方法：在命令行运行\npip install pdf2docx\n\n装好后重新打开本软件即可。")
            return
        src = self._source()
        if src is None:
            return
        dlg = _OptionsDialog(
            mw, "PDF转DOCX", "把 PDF 转成可以编辑的 DOCX 文档。排版复杂的页面可能会有些出入。",
            output=os.path.join(src.folder, src.stem + ".docx"), file_filter="DOCX 文档 (*.docx)",
            page_count=src.page_count, current_page=src.current_page, note=src.note,
            open_file=self._open_file())
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        out, pages = dlg.output, dlg.pages

        def work(cb):
            tmp = None
            try:
                path = src.path
                if path is None:
                    tmp = cv.write_temp_pdf(src.data)
                    path = tmp
                return cv.export_word(path, out, pages=pages, callback=cb)
            finally:
                if tmp:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass

        status, value = run_job(mw, "PDF转DOCX", "正在转换为 DOCX 文档…", work)
        if _report_failure(mw, "PDF转DOCX", status, value):
            return
        _status(mw, f"已转换为 {os.path.basename(out)}")
        _show_result(mw, "PDF转DOCX", "已转换完成。", out)

    # PDF 转图片 --------------------------------------------------------
    def to_images(self):
        mw = self.mw
        src = self._source()
        if src is None:
            return
        dlg = _OptionsDialog(
            mw, "PDF转图片", "每一页保存成一张图片。",
            output=os.path.join(src.folder, src.stem + "_图片"), pick_dir=True,
            page_count=src.page_count, current_page=src.current_page, note=src.note)
        dlg.add_combo("fmt", "图片格式：", [("PNG（清晰，文件较大）", "png"),
                                         ("JPG（文件小）", "jpg")])
        dlg.add_combo("dpi", "清晰度：", [("72 DPI（屏幕预览）", 72), ("96 DPI", 96),
                                       ("150 DPI（推荐）", 150), ("200 DPI", 200),
                                       ("300 DPI（打印）", 300), ("600 DPI（很清晰，很慢）", 600)],
                      default=2)
        while True:
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            out_dir, pages = dlg.output, dlg.pages
            fmt, dpi = dlg.value("fmt"), int(dlg.value("dpi"))
            prefix = src.stem
            todo = pages if pages is not None else list(range(src.page_count))
            width = max(3, len(str(src.page_count)))
            clash = [p for p in todo
                     if os.path.exists(os.path.join(out_dir, f"{prefix}_{p + 1:0{width}d}.{fmt}"))]
            if clash:
                ans = QMessageBox.question(mw, "PDF转图片",
                                           f"这个文件夹里已经有 {len(clash)} 张同名图片，要覆盖吗？")
                if ans != QMessageBox.StandardButton.Yes:
                    continue
            break

        def work(cb):
            doc = src.open()
            try:
                return cv.export_images(doc, out_dir, dpi=dpi, fmt=fmt, pages=pages,
                                        callback=cb, name_prefix=prefix)
            finally:
                doc.close()

        status, value = run_job(mw, "PDF转图片", "正在导出图片…", work)
        if status == "cancelled":
            _status(mw, "已取消，已导出的图片保留在文件夹里")
            return
        if _report_failure(mw, "PDF转图片", status, value):
            return
        n = len(value or [])
        _status(mw, f"已导出 {n} 张图片")
        _show_result(mw, "PDF转图片", f"已导出 {n} 张图片。", out_dir, is_dir=True)

    # PDF 转文本 --------------------------------------------------------
    def to_text(self):
        mw = self.mw
        src = self._source()
        if src is None:
            return
        dlg = _OptionsDialog(
            mw, "PDF转文本", "提取文档里的文字，保存为纯文本文件。扫描件没有文字，请先用“文字识别”。",
            output=os.path.join(src.folder, src.stem + ".txt"), file_filter="文本文件 (*.txt)",
            page_count=src.page_count, current_page=src.current_page, note=src.note,
            open_file=self._open_file())
        dlg.add_combo("breaks", "分页：", [("每页前标出“第 N 页”", True), ("不标出", False)])
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        out, pages, breaks = dlg.output, dlg.pages, bool(dlg.value("breaks"))

        def work(cb):
            doc = src.open()
            try:
                return cv.export_text(doc, out, pages=pages, callback=cb, page_breaks=breaks)
            finally:
                doc.close()

        status, value = run_job(mw, "PDF转文本", "正在提取文字…", work)
        if _report_failure(mw, "PDF转文本", status, value):
            return
        _status(mw, f"已保存 {os.path.basename(out)}")
        _show_result(mw, "PDF转文本", "文字已提取完成。", out)

    # 图片转 PDF --------------------------------------------------------
    def images_to_pdf(self):
        mw = self.mw
        doc = getattr(mw, "document", None)
        start = _default_folder(doc)
        paths, _ = QFileDialog.getOpenFileNames(mw, "选择图片", start, _IMAGE_FILTER)
        if not paths:
            return
        first = os.path.splitext(os.path.basename(paths[0]))[0]
        dlg = _ImagesDialog(mw, paths, os.path.join(os.path.dirname(paths[0]), first + ".pdf"))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        images, out, size = dlg.images, dlg.output, dlg.size_combo.currentData()

        def work(cb):
            return cv.images_to_pdf(images, out, page_size=size, callback=cb)

        status, value = run_job(mw, "图片转PDF", "正在生成 PDF…", work)
        if _report_failure(mw, "图片转PDF", status, value):
            return
        _status(mw, f"已生成 {os.path.basename(out)}")
        _show_result(mw, "图片转PDF", f"已生成 PDF，共 {value} 页。", out, open_in_editor=True)

    # 压缩 PDF ---------------------------------------------------------
    def compress(self):
        mw = self.mw
        src = self._source()
        if src is None:
            return
        intro = "压缩后另存为新文件，原文件不变。"
        if src.data is not None:
            intro += "压缩的是当前看到的内容（包括还没保存的修改）。"
        dlg = _OptionsDialog(
            mw, "压缩PDF", intro,
            output=os.path.join(src.folder, src.stem + "_压缩.pdf"), file_filter="PDF 文件 (*.pdf)",
            page_count=src.page_count, show_pages=False, note=src.note, open_file=self._open_file())
        levels = [(name, name) for name in cv.COMPRESS_LEVEL_NAMES]
        dlg.add_combo("level", "压缩程度：", levels, default=1,
                      hint=lambda name: cv.COMPRESS_LEVELS.get(name, {}).get("desc", ""))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        out, level = dlg.output, dlg.value("level")
        source = src.data if src.data is not None else src.path
        extra = src.save_kwargs or None

        def work(cb):
            return cv.compress_pdf(source, out, level=level, callback=cb, save_kwargs=extra)

        status, value = run_job(mw, "压缩PDF", "正在压缩…", work)
        if _report_failure(mw, "压缩PDF", status, value):
            return
        old, new = value
        if new < old:
            pct = (old - new) * 100.0 / old if old else 0
            text = (f"压缩完成。\n\n原大小：{cv.format_size(old)}\n压缩后：{cv.format_size(new)}"
                    f"\n减少了 {pct:.0f}%")
        else:
            text = f"这个文件已经很精简，没能再缩小。\n\n大小：{cv.format_size(new)}"
            if level != cv.COMPRESS_LEVEL_NAMES[-1]:
                text += "\n可以试试更强的压缩程度。"
        _status(mw, f"已压缩：{cv.format_size(old)} → {cv.format_size(new)}")
        _show_result(mw, "压缩PDF", text, out, open_in_editor=True)

    # 文字识别 ---------------------------------------------------------
    def ocr(self):
        mw = self.mw
        if not _has_module("rapidocr_onnxruntime", "rapidocr"):
            QMessageBox.information(
                mw, "文字识别",
                "文字识别需要先安装离线识字组件。\n\n"
                "安装方法：在命令行运行\npip install rapidocr_onnxruntime\n\n装好后重新打开本软件即可。")
            return
        src = self._source()
        if src is None:
            return
        dlg = _OptionsDialog(
            mw, "文字识别（OCR）",
            "识别扫描件、图片页里的文字，另存一份可以搜索、可以选中复制文字的 PDF。"
            "页面外观不变；已经有文字的页面会自动跳过。全程离线。",
            output=os.path.join(src.folder, src.stem + "_可搜索.pdf"), file_filter="PDF 文件 (*.pdf)",
            page_count=src.page_count, current_page=src.current_page, note=src.note,
            open_file=self._open_file())
        dlg.add_combo("dpi", "识别精度：", [("快速（200 DPI）", 200), ("标准（300 DPI）", 300),
                                         ("精细（400 DPI，较慢）", 400)], default=1)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        out, pages, dpi = dlg.output, dlg.pages, int(dlg.value("dpi"))

        def work(cb):
            doc = src.open()
            try:
                return cv.ocr_searchable(doc, out, pages=pages, dpi=dpi, callback=cb, in_place=True)
            finally:
                doc.close()

        status, value = run_job(mw, "文字识别", "正在识别文字…（第一次使用需要加载识字模型）", work)
        if _report_failure(mw, "文字识别", status, value):
            return
        stats = value or {}
        done, skipped, lines = stats.get("pages", 0), stats.get("skipped", 0), stats.get("lines", 0)
        if done == 0:
            text = "所选页面都已经有文字，不需要识别。已照原样另存了一份。"
        else:
            text = f"识别完成：识别了 {done} 页，共 {lines} 行文字。"
            if skipped:
                text += f"\n另有 {skipped} 页本来就有文字，已跳过。"
            if lines == 0:
                text += "\n没有认出文字，可能是图片太模糊，可以试试“精细”精度。"
        _status(mw, f"文字识别完成：{done} 页")
        _show_result(mw, "文字识别", text, out, open_in_editor=True)
