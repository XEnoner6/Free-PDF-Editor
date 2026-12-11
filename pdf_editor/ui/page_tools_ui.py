"""
“页面”标签里的 WPS 式页面工具：裁剪页面、从文件插入页面、插入空白页、替换页面。

主窗口在 _create_actions 里调用 create_page_tool_actions(self)，动作挂在主窗口上
（crop_page_action 等），功能区和快捷键直接使用。所有修改都通过 CommandHistory，可撤销。
"""

from __future__ import annotations

import logging
import os
from typing import List, Optional, Sequence, Tuple

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMessageBox, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..core import page_geometry as pg

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 对话框
# ----------------------------------------------------------------------
class _ScopeWidget(QWidget):
    """应用范围：当前页 / 全部页面 / 指定页码。"""

    def __init__(self, total: int, current: int, parent=None):
        super().__init__(parent)
        self._total = total
        self._current = current
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.cur_radio = QRadioButton("当前页")
        self.all_radio = QRadioButton("全部页面")
        self.range_radio = QRadioButton("页码：")
        self.range_edit = QLineEdit(str(current + 1))
        self.range_edit.setPlaceholderText("例如 1-3,5")
        self.range_edit.setFixedWidth(110)
        self.range_edit.setEnabled(False)
        group = QButtonGroup(self)
        for b in (self.cur_radio, self.all_radio, self.range_radio):
            group.addButton(b)
            lay.addWidget(b)
        lay.addWidget(self.range_edit)
        lay.addStretch(1)
        self.cur_radio.setChecked(True)
        self.range_radio.toggled.connect(self.range_edit.setEnabled)

    def indices(self) -> List[int]:
        if self.all_radio.isChecked():
            return list(range(self._total))
        if self.range_radio.isChecked():
            return pg.parse_page_range(self.range_edit.text(), self._total)
        return [self._current]


class CropDialog(QDialog):
    """裁剪页面：按上下左右边距（毫米）裁剪，可应用于当前页、全部或指定页码。"""

    def __init__(self, total: int, current: int, margins_pt: Sequence[float],
                 from_drag: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("裁剪页面")
        lay = QVBoxLayout(self)
        tip = ("已按你框出的区域算好四边要裁掉的宽度，可以再调整。" if from_drag else
               "填写四边各裁掉多少。也可以点“裁剪页面”后直接在页面上框出要保留的区域。")
        hint = QLabel(tip + "\n裁剪只隐藏页面边缘，不会删除内容；四边都填 0 就是恢复整页。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555;")
        lay.addWidget(hint)

        grid = QGridLayout()
        self._spins = {}
        for row, col, key, text in [(0, 0, "top", "上"), (0, 2, "bottom", "下"),
                                    (1, 0, "left", "左"), (1, 2, "right", "右")]:
            spin = QDoubleSpinBox()
            spin.setRange(0.0, 2000.0)
            spin.setDecimals(1)
            spin.setSingleStep(1.0)
            spin.setSuffix(" 毫米")
            self._spins[key] = spin
            grid.addWidget(QLabel(text + "："), row, col)
            grid.addWidget(spin, row, col + 1)
        lay.addLayout(grid)
        top, right, bottom, left = margins_pt
        for key, v in (("top", top), ("right", right), ("bottom", bottom), ("left", left)):
            self._spins[key].setValue(round(float(v) / pg.PT_PER_MM, 1))

        form = QFormLayout()
        self.scope = _ScopeWidget(total, current)
        form.addRow("应用于：", self.scope)
        lay.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        reset = QPushButton("恢复整页")
        reset.setToolTip("四边都设为 0，确定后取消裁剪")
        reset.clicked.connect(lambda: [s.setValue(0.0) for s in self._spins.values()])
        buttons.addButton(reset, QDialogButtonBox.ButtonRole.ResetRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def margins_pt(self) -> Tuple[float, float, float, float]:
        """上、右、下、左（磅）。"""
        s = self._spins
        return tuple(s[k].value() * pg.PT_PER_MM for k in ("top", "right", "bottom", "left"))  # type: ignore


_POSITIONS = [("after", "当前页之后"), ("before", "当前页之前"), ("start", "文档开头"), ("end", "文档末尾")]


def _position_combo() -> QComboBox:
    combo = QComboBox()
    for key, text in _POSITIONS:
        combo.addItem(text, key)
    return combo


def _insert_index(position: str, current: int, total: int) -> int:
    return {"after": current + 1, "before": current, "start": 0}.get(position, total)


def _ok_cancel(dialog: QDialog) -> QDialogButtonBox:
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class InsertFromFileDialog(QDialog):
    def __init__(self, file_name: str, source_total: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("从文件插入页面")
        self._total = source_total
        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow("文件：", QLabel(f"{file_name}（共 {source_total} 页）"))
        self.range_edit = QLineEdit(f"1-{source_total}" if source_total > 1 else "1")
        self.range_edit.setPlaceholderText("例如 1-3,5")
        form.addRow("要插入的页：", self.range_edit)
        self.pos_combo = _position_combo()
        form.addRow("插入到：", self.pos_combo)
        lay.addLayout(form)
        lay.addWidget(_ok_cancel(self))

    def source_indices(self) -> List[int]:
        return pg.parse_page_range(self.range_edit.text(), self._total)

    def position(self) -> str:
        return self.pos_combo.currentData()


class BlankPageDialog(QDialog):
    def __init__(self, current_size: Tuple[float, float], parent=None):
        super().__init__(parent)
        self.setWindowTitle("插入空白页")
        self._current_size = current_size
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.size_combo = QComboBox()
        w_mm = current_size[0] / pg.PT_PER_MM
        h_mm = current_size[1] / pg.PT_PER_MM
        self.size_combo.addItem(f"与当前页相同（{w_mm:.0f} × {h_mm:.0f} 毫米）", "same")
        self.size_combo.addItem("A4（210 × 297 毫米）", "A4")
        self.size_combo.addItem("A3（297 × 420 毫米）", "A3")
        self.size_combo.addItem("Letter（216 × 279 毫米）", "Letter")
        form.addRow("页面大小：", self.size_combo)
        orient = QWidget()
        ol = QHBoxLayout(orient)
        ol.setContentsMargins(0, 0, 0, 0)
        self.portrait = QRadioButton("纵向")
        self.landscape = QRadioButton("横向")
        group = QButtonGroup(orient)
        for b in (self.portrait, self.landscape):
            group.addButton(b)
            ol.addWidget(b)
        ol.addStretch(1)
        form.addRow("方向：", orient)
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 200)
        self.count_spin.setValue(1)
        form.addRow("页数：", self.count_spin)
        self.pos_combo = _position_combo()
        form.addRow("插入到：", self.pos_combo)
        lay.addLayout(form)
        lay.addWidget(_ok_cancel(self))
        self._sync_orientation()
        self.size_combo.currentIndexChanged.connect(lambda _i: self._sync_orientation())

    def _sync_orientation(self):
        # 选“与当前页相同”时方向默认跟当前页一致，其他纸张默认纵向
        if self.size_combo.currentData() == "same":
            w, h = self._current_size
            (self.landscape if w > h else self.portrait).setChecked(True)
        else:
            self.portrait.setChecked(True)

    def page_size(self) -> Tuple[float, float]:
        return pg.blank_page_size(self.size_combo.currentData(), self.landscape.isChecked(),
                                  self._current_size)

    def count(self) -> int:
        return self.count_spin.value()

    def position(self) -> str:
        return self.pos_combo.currentData()


class ReplacePagesDialog(QDialog):
    def __init__(self, file_name: str, source_total: int, total: int, current: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("替换页面")
        self._source_total = source_total
        self._total = total
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.target_edit = QLineEdit(str(current + 1))
        self.target_edit.setPlaceholderText("例如 3-5")
        form.addRow(f"替换本文档的页（共 {total} 页）：", self.target_edit)
        form.addRow("用这个文件：", QLabel(f"{file_name}（共 {source_total} 页）"))
        self.source_edit = QLineEdit("1")
        self.source_edit.setPlaceholderText("例如 1-3")
        form.addRow("中的页：", self.source_edit)
        lay.addLayout(form)
        hint = QLabel("页数相同时逐页替换；页数不同时，要替换的页必须是连续的一段，整段换成新页面。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555;")
        lay.addWidget(hint)
        lay.addWidget(_ok_cancel(self))

    def target_indices(self) -> List[int]:
        return pg.parse_page_range(self.target_edit.text(), self._total)

    def source_indices(self) -> List[int]:
        return pg.parse_page_range(self.source_edit.text(), self._source_total)


# ----------------------------------------------------------------------
# 控制器
# ----------------------------------------------------------------------
class PageToolsController:
    def __init__(self, main_window):
        self.mw = main_window

    # 公共
    def _ready(self) -> bool:
        mw = self.mw
        if mw.document is None or not mw.document.pages:
            return False
        mw.canvas._finish_inline_edit()
        return True

    def _current(self) -> int:
        mw = self.mw
        return max(0, min(mw.canvas._current_page_index, mw.document.page_count - 1))

    def _rotation_of(self, page) -> int:
        return self.mw.page_renderer.extra_rotation(page)

    def _after_pages_changed(self, target: Optional[int] = None, message: str = ""):
        """页面结构或尺寸变了：刷新画布、缩略图、书签、状态栏（与其他页面操作相同的流程）。"""
        mw = self.mw
        mw.document.modified = True
        mw.canvas._selection.clear_selection()
        mw.property_panel.clear_items()
        mw.canvas._page_images_dirty = True
        mw.canvas.update_view()
        mw._refresh_thumbnails_after_edit()
        if target is not None:
            mw.canvas.go_to_page(max(0, min(target, mw.document.page_count - 1)))
        panel = getattr(mw, "outline_panel", None)
        if panel is not None:
            panel.schedule_refresh()
        mw._update_title()
        mw._update_actions_state()
        mw._update_page_label()
        if message:
            mw.status.showMessage(message, 5000)

    def _pick_source(self, title: str):
        """选一个 PDF 并打开（加密文件会要密码）。返回 (来源文档, 文件名) 或 None。"""
        from ..core.document import PasswordRequiredError
        from ..core.page_tools import open_source_document
        from .recent_files import RecentFilesManager
        mw = self.mw
        if mw.document.file_path:
            start = str(mw.document.file_path.parent)
        else:
            start = RecentFilesManager.instance().most_recent_dir() or os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(mw, title, start, "PDF 文件 (*.pdf);;所有文件 (*)")
        if not path:
            return None
        password = None
        while True:
            try:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    src = open_source_document(path, password)
                finally:
                    QApplication.restoreOverrideCursor()
                break
            except PasswordRequiredError:
                prompt = "此文档已加密，请输入打开密码：" if password is None else "密码不正确，请重新输入："
                password, ok = QInputDialog.getText(
                    mw, "需要密码", f"{os.path.basename(path)}\n\n{prompt}", QLineEdit.EchoMode.Password)
                if not ok:
                    return None
            except Exception as e:
                logger.exception("打开文件失败")
                QMessageBox.critical(mw, title, f"无法打开文件：\n{path}\n\n原因：{e}")
                return None
        if not src.pages:
            from ..core.page_tools import discard_source
            discard_source(src)
            QMessageBox.information(mw, title, "这个文件没有页面。")
            return None
        return src, os.path.basename(path)

    # ── 裁剪 ──
    def toggle_crop_mode(self, checked: bool):
        mw = self.mw
        if not checked:
            mw.canvas.deactivate_crop_mode()
            return
        if mw.document is None:
            mw.crop_page_action.setChecked(False)
            return
        mw._leave_other_modes(keep="crop")
        mw.canvas.activate_crop_mode()
        mw.status.showMessage("裁剪页面：在页面上拖出要保留的区域，松开后确认；按 Esc 退出")

    def on_crop_box_drawn(self, page_index: int, margins):
        self.crop_dialog(margins=margins, page_index=page_index)

    def crop_dialog(self, margins=None, page_index: Optional[int] = None):
        if not self._ready():
            return
        mw = self.mw
        doc = mw.document
        cur = self._current() if page_index is None else page_index
        page = doc.pages[cur]
        from_drag = margins is not None
        if margins is None:
            margins = pg.crop_to_margins(pg.full_box(page), getattr(page, "view_crop", None),
                                         self._rotation_of(page))
        dlg = CropDialog(doc.page_count, cur, margins, from_drag, mw)
        applied = False
        while dlg.exec() == QDialog.DialogCode.Accepted:
            try:
                indices = dlg.scope.indices()
                from ..core.page_tools import build_crop_command
                cmd = build_crop_command(doc, indices, dlg.margins_pt(), self._rotation_of)
            except ValueError as e:
                QMessageBox.warning(mw, "裁剪页面", str(e))
                continue
            mw.history.execute(cmd)
            cleared = all(c is None for c in cmd.crops)
            n = len(indices)
            msg = (f"已恢复 {n} 页的整页显示" if cleared else f"已裁剪 {n} 页（保存后生效，可撤销）")
            self._after_pages_changed(cur, msg)
            applied = True
            break
        # 拖框裁剪完成后回到选择状态；取消时留在裁剪状态，可以重新框选
        if applied and mw.crop_page_action.isChecked():
            mw.crop_page_action.setChecked(False)
            mw.canvas.deactivate_crop_mode()
            mw.main_toolbar.set_active_mode("select")

    # ── 从文件插入 ──
    def insert_from_file(self):
        if not self._ready():
            return
        mw = self.mw
        picked = self._pick_source("从文件插入页面")
        if picked is None:
            return
        src, name = picked
        from ..core.page_tools import (SetPagesCommand, copy_source_pages, discard_source,
                                       keep_source_alive)
        dlg = InsertFromFileDialog(name, src.page_count, mw)
        while True:
            if dlg.exec() != QDialog.DialogCode.Accepted:
                discard_source(src)
                return
            try:
                indices = dlg.source_indices()
                break
            except ValueError as e:
                QMessageBox.warning(mw, "从文件插入页面", str(e))
        doc = mw.document
        at = _insert_index(dlg.position(), self._current(), doc.page_count)
        new_pages = copy_source_pages(src, indices)
        keep_source_alive(doc, src)
        mw.history.execute(SetPagesCommand(doc, pg.insert_pages(doc.pages, new_pages, at), "插入页面"))
        self._after_pages_changed(at, f"已从 {name} 插入 {len(new_pages)} 页（可撤销）")

    # ── 空白页 ──
    def insert_blank(self):
        if not self._ready():
            return
        mw = self.mw
        doc = mw.document
        cur = self._current()
        size = pg.box_size(pg.display_box(doc.pages[cur]))
        size = pg.rotated_size(size[0], size[1], self._rotation_of(doc.pages[cur]))
        dlg = BlankPageDialog(size, mw)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        from ..core.page_tools import SetPagesCommand, blank_page
        w, h = dlg.page_size()
        new_pages = [blank_page(w, h) for _ in range(dlg.count())]
        at = _insert_index(dlg.position(), cur, doc.page_count)
        mw.history.execute(SetPagesCommand(doc, pg.insert_pages(doc.pages, new_pages, at), "插入空白页"))
        self._after_pages_changed(at, f"已插入 {len(new_pages)} 页空白页（可撤销）")

    # ── 替换 ──
    def replace_pages(self):
        if not self._ready():
            return
        mw = self.mw
        picked = self._pick_source("替换页面")
        if picked is None:
            return
        src, name = picked
        from ..core.page_tools import (SetPagesCommand, copy_source_pages, discard_source,
                                       keep_source_alive)
        doc = mw.document
        dlg = ReplacePagesDialog(name, src.page_count, doc.page_count, self._current(), mw)
        while True:
            if dlg.exec() != QDialog.DialogCode.Accepted:
                discard_source(src)
                return
            try:
                targets = dlg.target_indices()
                new_pages = copy_source_pages(src, dlg.source_indices())
                pages, first = pg.replace_pages(doc.pages, targets, new_pages)
                break
            except ValueError as e:
                QMessageBox.warning(mw, "替换页面", str(e))
        keep_source_alive(doc, src)
        mw.history.execute(SetPagesCommand(doc, pages, "替换页面"))
        self._after_pages_changed(first, f"已用 {name} 的 {len(new_pages)} 页替换 {len(targets)} 页（可撤销）")


def create_page_tool_actions(mw) -> PageToolsController:
    """创建页面工具的动作，挂到主窗口上（crop_page_action 等）。"""
    ctl = PageToolsController(mw)
    mw._page_tools = ctl

    mw.crop_page_action = QAction("裁剪页面", mw, checkable=True)
    mw.crop_page_action.setToolTip("裁剪页面：在页面上拖出要保留的区域，可应用到当前页、全部或指定页。按 Esc 退出")
    mw.crop_page_action.triggered.connect(ctl.toggle_crop_mode)

    mw.crop_margins_action = QAction("按边距裁剪...", mw)
    mw.crop_margins_action.setToolTip("填写上下左右要裁掉的宽度来裁剪页面；四边填 0 可恢复整页")
    mw.crop_margins_action.triggered.connect(lambda _c=False: ctl.crop_dialog())

    mw.insert_from_file_action = QAction("从文件插入...", mw)
    mw.insert_from_file_action.setToolTip("把另一个 PDF 里的页面插入到当前文档")
    mw.insert_from_file_action.triggered.connect(lambda _c=False: ctl.insert_from_file())

    mw.insert_blank_action = QAction("插入空白页...", mw)
    mw.insert_blank_action.setToolTip("插入空白页，可选择大小（A4、A3、Letter 或与当前页相同）和方向")
    mw.insert_blank_action.triggered.connect(lambda _c=False: ctl.insert_blank())

    mw.replace_page_action = QAction("替换页面...", mw)
    mw.replace_page_action.setToolTip("用另一个 PDF 里的页面替换当前文档中的页面")
    mw.replace_page_action.triggered.connect(lambda _c=False: ctl.replace_pages())
    return ctl


PAGE_TOOL_ACTION_NAMES = ("crop_page_action", "crop_margins_action", "insert_from_file_action",
                          "insert_blank_action", "replace_page_action")
