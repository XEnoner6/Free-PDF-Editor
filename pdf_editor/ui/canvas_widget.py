"""
画布控件：连续多页显示，支持滚动翻页、框选、拖拽编辑。
类似 WPS/Word 的 PDF 编辑体验。
"""

import logging
import math
import time
from collections import OrderedDict
from typing import Optional, Tuple, Dict, Any, List

import fitz  # PyMuPDF (用于截图捕获模式)
from PyQt6.QtCore import Qt, QPointF, QRect, QRectF, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QKeySequence,
    QPainter, QPixmap, QImage, QPen, QBrush, QColor, QFont, QFontMetricsF, QLinearGradient,
    QCursor, QMouseEvent, QWheelEvent, QKeyEvent, QPaintEvent,
    QResizeEvent, QAction
)
from PyQt6.QtWidgets import (
    QWidget, QApplication, QScrollArea, QVBoxLayout, QInputDialog, QMenu,
    QLineEdit, QScrollBar, QPlainTextEdit, QToolTip, QColorDialog
)

from ..core.document import Document
from ..core.page import Page
from ..core.content_items import (
    ContentItem, TextItem, ImageItem, ShapeItem, FormulaItem,
    AnnotationItem, FormFieldItem, LinkItem, TableItem, TextAlignment,
    AnnotationType, TEXT_MARKUP_TYPES,
)
from ..core.operators import CommandHistory
from ..core.text_editor import TextEditor
from ..core.image_editor import ImageEditor
from ..core.shape_editor import ShapeEditor
from ..core.formula_editor import FormulaEditor
from ..core.layer_manager import LayerManager

from ..rendering.page_renderer import PageRenderer
from ..io_utils.mupdf_utils import page_text_dict
from ..rendering.selection import SelectionManager, HandleRole
from ..utils.geometry import Rect, Point
from ..core import page_geometry as pgeo
from .view_layout import ViewLayout, compute_layout, page_at, top_of, group_of, group_pages

logger = logging.getLogger(__name__)

PAGE_GAP = 20  # 页面之间的间距（像素）

# WPS 风格预设缩放级别
WPS_ZOOM_LEVELS = [0.10, 0.25, 0.50, 0.75, 1.00, 1.25, 1.50, 2.00, 3.00, 4.00]

# PDF 以 72 点/英寸计，屏幕逻辑像素以 96 像素/英寸计。
# 与 WPS/Office 一致：显示比例 100% = 纸张实际大小 = 内部缩放 96/72。
ACTUAL_SIZE_ZOOM = 96.0 / 72.0


SCROLLBAR_SIZE = 14

# 页面位图缓存上限（字节）。超出时先丢最久没看的页，屏幕上正显示的页不丢。
PAGE_CACHE_BUDGET = 320 * 1024 * 1024
# 缩放停下多久后再按新倍数重新渲染（毫秒）；缩放过程中先拉伸旧图显示
ZOOM_SETTLE_MS = 150
# 空闲多久后开始预先渲染前后几页（毫秒），以及预渲染前后各几页
PREFETCH_IDLE_MS = 180
PREFETCH_PAGES = 2
# 后台解析其余页面：打开文件多久后开始、画面停下多久后继续（毫秒），每次最多占用多久（秒）
PARSE_START_MS = 400
PARSE_IDLE_MS = 300
PARSE_SLICE_S = 0.008

# 批注工具：画布模式名 → 批注类型
ANNOT_MODES = {
    "annot_highlight": AnnotationType.HIGHLIGHT,
    "annot_underline": AnnotationType.UNDERLINE,
    "annot_strikeout": AnnotationType.STRIKEOUT,
    "annot_note": AnnotationType.NOTE,
    "annot_pen": AnnotationType.FREEHAND,
    "annot_rect": AnnotationType.RECTANGLE,
    "annot_ellipse": AnnotationType.ELLIPSE,
    "annot_arrow": AnnotationType.ARROW,
    "annot_line": AnnotationType.LINE,
}

# 各批注工具的默认颜色（与常见 PDF 阅读器习惯一致：高亮黄、下划线蓝、删除线和图形红）
DEFAULT_ANNOT_COLORS = {
    "annot_highlight": (1.0, 0.92, 0.23),
    "annot_underline": (0.13, 0.45, 0.95),
    "annot_strikeout": (0.90, 0.20, 0.20),
    "annot_note": (1.0, 0.82, 0.20),
    "annot_pen": (0.90, 0.20, 0.20),
    "annot_rect": (0.90, 0.20, 0.20),
    "annot_ellipse": (0.90, 0.20, 0.20),
    "annot_arrow": (0.90, 0.20, 0.20),
    "annot_line": (0.90, 0.20, 0.20),
}

# 表单工具：画布模式名 → 表单域类型（拖出或单击放置新表单域）
FORM_TOOL_MODES = {
    "form_text": "text",
    "form_checkbox": "checkbox",
    "form_radio": "radio",
    "form_combobox": "combobox",
    "form_listbox": "listbox",
}
# 放置手写签名
SIGN_PLACE_MODE = "sign_place"
PLACE_MODES = tuple(FORM_TOOL_MODES) + (SIGN_PLACE_MODE,)

# 这些批注有线宽（高亮 / 下划线 / 删除线 / 便签没有）
_ANNOT_WIDTH_TYPES = (AnnotationType.FREEHAND, AnnotationType.RECTANGLE, AnnotationType.ELLIPSE,
                      AnnotationType.LINE, AnnotationType.ARROW)


class InlineTextEditor(QPlainTextEdit):
    """就地文字编辑框：Enter 确认，Shift+Enter 换行，Esc 取消，点到别处自动确认。"""

    committed = pyqtSignal()
    cancelled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._done = False
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.textChanged.connect(self._fit_to_text)

    def _fit_to_text(self):
        fm = self.fontMetrics()
        lines = self.toPlainText().split("\n") or [""]
        w = max(fm.horizontalAdvance(ln) for ln in lines) + fm.averageCharWidth() * 2 + 12
        h = fm.lineSpacing() * len(lines) + 12
        self.resize(max(self.minimumWidth(), int(w)), max(self.minimumHeight(), int(h)))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._finish(True)
            return
        if event.key() == Qt.Key.Key_Escape:
            self._finish(False)
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._finish(True)

    def _finish(self, ok: bool):
        if self._done:
            return
        self._done = True
        (self.committed if ok else self.cancelled).emit()


class FieldTextEdit(InlineTextEditor):
    """填写多行文本域：大小固定、自动换行；Enter 确认，Shift+Enter 换行，Esc 取消。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.textChanged.disconnect(self._fit_to_text)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def _finish(self, ok: bool, go_next: bool = False):
        super()._finish(ok)


class FieldLineEdit(QLineEdit):
    """填写单行文本域用的输入框：Enter 确认，Tab 确认并跳到下一个域，Esc 取消。"""
    committed = pyqtSignal(bool)   # 参数：是否跳到下一个域
    cancelled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._done = False

    def event(self, ev):
        # Tab 默认会切换焦点，这里拦下来当作“下一个域”
        if ev.type() == ev.Type.KeyPress and ev.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self._finish(True, ev.key() == Qt.Key.Key_Tab)
            return True
        return super().event(ev)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._finish(True, False)
        elif event.key() == Qt.Key.Key_Escape:
            self._finish(False, False)
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._finish(True, False)

    def _finish(self, ok: bool, go_next: bool):
        if self._done:
            return
        self._done = True
        if ok:
            self.committed.emit(go_next)
        else:
            self.cancelled.emit()


class CanvasWidget(QWidget):
    """PDF 连续页面画布，支持编辑与预览。"""

    page_changed = pyqtSignal(int)
    selection_changed = pyqtSignal()
    zoom_changed = pyqtSignal(float)
    # 框选翻译缺少离线模型：(语言对, 翻译框在屏幕上的位置)
    translate_model_missing = pyqtSignal(object, QRect)
    # 格式刷结束（刷完一次，或按 Esc 取消）
    format_painter_finished = pyqtSignal()
    # 裁剪页面：在第几页框出了要保留的区域 → (页面索引, 显示方向的上右下左边距（磅）)
    crop_box_drawn = pyqtSignal(int, object)
    # 放好了一个签名或新表单域（工具用一次就回到选择）
    place_finished = pyqtSignal()

    def __init__(self, main_window=None, parent=None):
        super().__init__(parent)
        self.main_window = main_window

        self._document: Optional[Document] = None
        self._current_page_index: int = 0

        # 视图变换
        self._zoom: float = 1.0
        self._scroll_x: float = 0.0  # 水平滚动位置（文档坐标）
        self._scroll_y: float = 0.0  # 垂直滚动位置（文档坐标）

        # 渲染与选择
        self._renderer: Optional[PageRenderer] = None
        self._selection: SelectionManager = SelectionManager()
        self._dims_cache: Optional[tuple] = None
        self._page_images_dirty: bool = True
        # (id(page), 缩放, 像素比, 着色) → (page, 渲染好的图像)；按最近使用排序，总大小有上限
        self._cached_images: "OrderedDict[tuple, Tuple[Page, Optional[QImage]]]" = OrderedDict()
        # 缩放过程中暂时拉伸显示的旧图：id(page) → 图像
        self._zoom_fallback: Dict[int, QImage] = {}
        self._zoom_settle = QTimer(self)
        self._zoom_settle.setSingleShot(True)
        self._zoom_settle.setInterval(ZOOM_SETTLE_MS)
        self._zoom_settle.timeout.connect(self.update)
        self._prefetch_timer = QTimer(self)
        self._prefetch_timer.setSingleShot(True)
        self._prefetch_timer.setInterval(PREFETCH_IDLE_MS)
        self._prefetch_timer.timeout.connect(self._prefetch_step)
        # 拖动对象时的预览：[(对象, 原位置截图, 原外接框（页面坐标）, 原 rect, 原角度)]
        self._drag_ghosts: Optional[list] = None
        # 打开文件后趁空闲把还没解析的页面逐页解析（每次只占十几毫秒），
        # 之后搜索、全选、填表等要用到整份文档的功能就不用再等
        self._parse_timer = QTimer(self)
        self._parse_timer.setSingleShot(True)
        self._parse_timer.timeout.connect(self._parse_step)
        self._parse_next = 0

        # 编辑器引用
        self.text_editor: Optional[TextEditor] = None
        self.image_editor: Optional[ImageEditor] = None
        self.shape_editor: Optional[ShapeEditor] = None
        self.formula_editor: Optional[FormulaEditor] = None
        self.layer_manager: Optional[LayerManager] = None
        self.history: Optional[CommandHistory] = None

        # 工具模式
        self._current_mode: str = "select"
        self._panning: bool = False
        self._pan_start: QPointF = QPointF()
        self._pan_start_scroll: float = 0.0
        self._pan_start_scroll_x: float = 0.0

        # 拖拽状态
        self._drag_active: bool = False
        self._drag_item: Optional[ContentItem] = None
        self._drag_handle: Optional[HandleRole] = None
        self._drag_start_mouse: QPointF = QPointF()
        self._drag_start_rect: Optional[Rect] = None
        self._drag_page_index: int = 0
        self._drag_rotate_start_angle: float = 0.0
        self._drag_rotate_center: QPointF = QPointF()
        self._drag_start_rotation: float = 0.0

        # 框选
        self._box_selecting: bool = False
        self._box_start: Point = Point(0, 0)
        self._box_end: Point = Point(0, 0)
        self._box_page_index: int = 0

        # 测量
        self._measure_points: list = []
        self._measure_page_index: int = 0

        # 截图/捕获模式
        self._capturing: bool = False
        self._capture_start: Point = Point(0, 0)
        self._capture_end: Point = Point(0, 0)
        self._capture_page_index: int = 0
        # 框选翻译：页面上的翻译框（译文盖在原文上），拖动中的框，鼠标停在哪个按钮上
        self._tr_boxes: list = []
        self._tr_drag: Optional[dict] = None
        self._tr_hover: Optional[tuple] = None
        self._tr_font = QFont()
        self._tr_font.setPixelSize(12)
        # 格式刷
        self._format_source: Optional[dict] = None
        self._format_sticky: bool = False
        # 批注工具：拖动中的状态、各工具颜色、线宽
        self._annot_drag: Optional[dict] = None
        self.annot_colors: Dict[str, tuple] = dict(DEFAULT_ANNOT_COLORS)
        self.annot_line_width: float = 1.5
        # 签名 / 表单：放置时拖出的框、要放的签名图片、鼠标位置（预览用）
        self._place_drag: Optional[dict] = None
        self._sign_png: Optional[bytes] = None
        self._sign_image: Optional[QImage] = None
        self._sign_hover: Optional[Tuple[int, Point]] = None
        # 编辑表单域（设计）：开着时表单域像普通对象一样选中、移动；关着时单击就是填写
        self.form_design: bool = False
        self._fill_editor = None
        self._fill_item: Optional[FormFieldItem] = None

        # 阅读方式（WPS 式）：每行几页、是否连续滚动；页面着色（护眼 / 夜间，只影响显示）
        self._columns: int = 1
        self._continuous: bool = True
        self._tint: str = ""
        self._search_hit = None       # 查找：当前标出的那一处 (页码, 文字对象, 起, 止)
        self._mini_toolbar = None     # 选中文字时浮在旁边的小工具栏
        self._mini_enabled = True
        # 新建文本框用的格式；没选中文字时在格式栏上改的就是它
        self._text_defaults = dict(
            font_name="SimSun", font_size=12.0, font_color=(0.0, 0.0, 0.0), bold=False, italic=False,
            underline=False, strikethrough=False, alignment=TextAlignment.LEFT, line_spacing=1.2)
        self._layout_cache: Optional[Tuple[tuple, ViewLayout]] = None
        self._flip_acc: int = 0

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(200)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

        # 内联文本编辑器（WPS/Word 风格）
        self._inline_editor: Optional[InlineTextEditor] = None
        self._editing_text_item: Optional[TextItem] = None
        self._editing_is_new: bool = False

        # 拖拽中的一组对象（多选时一起移动）：[(item, rect, rotation), ...]
        self._drag_group: list = []
        self._drag_start_page_pos: Point = Point(0, 0)

        # 滚动条（WPS / Office 一样始终可见）
        self._vbar = QScrollBar(Qt.Orientation.Vertical, self)
        self._hbar = QScrollBar(Qt.Orientation.Horizontal, self)
        self._vbar.valueChanged.connect(self._on_vbar)
        self._hbar.valueChanged.connect(self._on_hbar)
        self._hbar.hide()
        self._syncing_bars = False

    # ── 内联文本编辑 ──
    def _page_index_of(self, item) -> int:
        idx = self._find_page_of(item)
        return self._current_page_index if idx is None else idx

    def _find_page_of(self, item) -> Optional[int]:
        """对象所在页的索引，找不到返回 None。先看当前页；只查已经解析过的页面
        （没解析的页面上不可能有选中的对象），不会为了找对象把整份文档解析一遍。"""
        if not self._document:
            return None
        pages = self._document.pages
        cur = self._current_page_index
        if 0 <= cur < len(pages) and item in pages[cur].loaded_items():
            return cur
        for i, page in enumerate(pages):
            if i != cur and item in page.loaded_items():
                return i
        return None

    def _item_view_pos(self, item, page_idx: int) -> QPointF:
        """内容项左上角在视口中的位置。"""
        vx, vy = self._page_origin_view(page_idx)
        return QPointF(vx + item.rect.x * self._zoom, vy + item.rect.y * self._zoom)

    def _start_inline_edit(self, item: TextItem, is_new: bool = False):
        """在文本项上显示就地编辑框（类似 WPS 双击编辑）。"""
        if self._inline_editor:
            self._finish_inline_edit()
        self._editing_text_item = item
        self._editing_is_new = is_new
        page_idx = self._page_index_of(item)
        editor = InlineTextEditor(self)
        # 编辑框里也用原 PDF 的字体，打字时看到的就是保存后的样子
        editor.setFont(self._inline_font(item))
        r, g, b = item.font_color
        editor.setStyleSheet(
            "QPlainTextEdit{border:1px solid #2b79d8;background:rgba(255,255,255,0.97);padding:1px;"
            f"color:rgb({int(r * 255)},{int(g * 255)},{int(b * 255)});}}"
        )
        pos = self._item_view_pos(item, page_idx)
        editor.move(int(pos.x()) - 3, int(pos.y()) - 3)
        editor.setMinimumSize(max(60, int(item.rect.width * self._zoom) + 8),
                              max(20, int(item.rect.height * self._zoom) + 8))
        editor.setPlainText(item.text)
        editor.selectAll()
        editor.committed.connect(self._finish_inline_edit)
        editor.cancelled.connect(self._cancel_inline_edit)
        self._inline_editor = editor
        editor.show()
        editor.setFocus()
        if self.main_window is not None:
            self.main_window.statusBar().showMessage("正在编辑文字：Enter 确认，Shift+Enter 换行，Esc 取消")

    def _close_inline_editor(self):
        if self._inline_editor is not None:
            self._inline_editor.hide()
            self._inline_editor.deleteLater()
        self._inline_editor = None
        self._editing_text_item = None
        self._editing_is_new = False
        self.setFocus()

    def _cancel_inline_edit(self):
        item, is_new = self._editing_text_item, self._editing_is_new
        self._close_inline_editor()
        if item is not None and is_new and not item.text.strip():
            self._remove_item(item)
        self.update_view()

    def _finish_inline_edit(self):
        """提交就地编辑（没有正在编辑的文字时什么也不做）。正在填写的表单域一并提交。"""
        if self._fill_editor is not None:
            self._fill_editor._finish(True, False)
        if not self._inline_editor or not self._editing_text_item:
            return
        item, is_new = self._editing_text_item, self._editing_is_new
        new_text = self._inline_editor.toPlainText()
        self._close_inline_editor()
        if not new_text.strip():
            if is_new:
                self._remove_item(item)
            self.update_view()
            return
        if is_new:
            # 新建的文字框：文字和大小直接设好，不单独占一步撤销（撤销会直接删掉这个框）
            item.text = new_text
            self._update_text_item_rect(item)
            self._page_images_dirty = True
            self._mark_modified()
        elif new_text != item.text:
            self._set_props(item, "编辑文字", text=new_text)
        self._selection.select(item, add_to_selection=False)
        self.selection_changed.emit()
        self.update_view()

    def _remove_item(self, item):
        page_idx = self._page_index_of(item)
        if not self._document or item not in self._document.pages[page_idx].content_items:
            return
        page = self._document.pages[page_idx]
        if self.history is not None:
            from ..core.operators import DeleteContentCommand
            self.history.execute(DeleteContentCommand(page, item))
        else:
            page.remove_item(item)
        self._page_images_dirty = True

    def _update_text_item_rect(self, item: TextItem):
        """根据文字内容重新测量 item.rect（单位 pt，与缩放无关），使选择框贴合文字。"""
        if not item or not item.text:
            return
        from PyQt6.QtGui import QFontMetricsF
        font = QFont(item.font_name)
        font.setPixelSize(max(1, int(round(item.font_size * 10))))
        font.setBold(item.bold)
        font.setItalic(item.italic)
        fm = QFontMetricsF(font)
        lines = item.text.split("\n")
        new_w = max(fm.horizontalAdvance(ln) for ln in lines) / 10.0 + 2
        # 行高和保存时一样：字号 × 行距
        step = float(item.font_size) * float(item.line_spacing or 1.2)
        new_h = (len(lines) - 1) * step + fm.height() / 10.0
        item.rect = Rect(item.rect.x, item.rect.y, new_w, max(new_h, item.font_size * 1.2))

    # ── 公共接口 ──
    def set_document(self, document: Document, keep_view: bool = False):
        """设置要显示的文档。keep_view=True 时保留缩放和滚动位置（保存后重新载入用）。"""
        if self._inline_editor is not None:
            self._close_inline_editor()
        self._close_fill_editor()
        self._place_drag = None
        self.clear_translate_boxes()
        self._document = document
        self._search_hit = None
        self._page_images_dirty = True
        self._cached_images.clear()
        self._zoom_fallback.clear()
        self._layout_cache = None
        self._selection.clear_selection()
        self._drag_active = False
        self._drag_item = None
        self._drag_group = []
        self._drag_ghosts = None
        self._parse_next = 0
        if document is not None:
            self._parse_timer.start(PARSE_START_MS)
        else:
            self._parse_timer.stop()
        if keep_view and document and document.pages:
            self._current_page_index = min(self._current_page_index, len(document.pages) - 1)
            self.update_view()
            return
        self._current_page_index = 0
        self._scroll_x = 0.0
        self._scroll_y = 0.0
        # WPS 风格：默认"适合宽度"（左右各留30px边距；双页时两页一起适合宽度）
        if document and document.pages and self._view_w() > 60:
            self._zoom = self._fit_width_zoom()
            self.zoom_changed.emit(self._zoom)
        self.update_view()

    def set_renderer(self, renderer: PageRenderer):
        self._renderer = renderer
        self._page_images_dirty = True

    def set_editors(self, **kwargs):
        self.text_editor = kwargs.get('text_editor')
        self.image_editor = kwargs.get('image_editor')
        self.shape_editor = kwargs.get('shape_editor')
        self.formula_editor = kwargs.get('formula_editor')
        self.layer_manager = kwargs.get('layer_manager')
        self.history = kwargs.get('history')

    def activate_text_mode(self): self._current_mode = "text"
    def activate_link_mode(self): self._current_mode = "link"

    def activate_capture_mode(self):
        """激活截图模式：框选 PDF 区域捕获为可编辑图片。"""
        self._current_mode = "capture"
        self.setCursor(Qt.CursorShape.CrossCursor)

    def activate_crop_mode(self):
        """裁剪页面：在页面上拖出要保留的区域，松开后弹出裁剪设置。"""
        self._current_mode = "crop"
        self._capturing = False
        if self._selection.selected_items:
            self._selection.clear_selection()
            self.selection_changed.emit()
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.update_view()

    def deactivate_crop_mode(self):
        if self._current_mode == "crop":
            self._current_mode = "select"
        self._capturing = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update_view()

    def _finish_crop_box(self):
        """把拖出的框（页面坐标）换算成相对整页、按显示方向的上右下左边距，交给主窗口确认。"""
        if not self._document:
            return
        r = self._capture_rect()
        idx = self._capture_page_index
        if r is None or not (0 <= idx < len(self._document.pages)):
            return
        page = self._document.pages[idx]
        rot = self._renderer.extra_rotation(page) if self._renderer is not None else 0
        # 页面图像（可能含超出页面的内容、可能已旋转）在基准坐标中的范围
        ox, oy = getattr(page, '_render_origin', (0.0, 0.0))
        dw, dh = self._page_dims(page)
        w, h = pgeo.rotated_size(dw, dh, rot)
        image_box = (ox, oy, ox + w, oy + h)
        x1, y1, x2, y2 = r
        base = pgeo.display_rect_to_base((x1 - ox, y1 - oy, x2 - ox, y2 - oy), rot, image_box)
        base = pgeo.clamp_box(base, pgeo.display_box(page))
        if base is None:
            if self.main_window is not None:
                self.main_window.statusBar().showMessage("框出的区域太小或不在页面上，请重新框选", 4000)
            return
        margins = pgeo.crop_to_margins(pgeo.full_box(page), base, rot)
        self.crop_box_drawn.emit(idx, margins)

    def deactivate_capture_mode(self):
        """退出截图模式。"""
        self._current_mode = "select"
        self._capturing = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update_view()

    def toggle_original_bg(self):
        """切换是否显示原始PDF背景。"""
        if self._renderer:
            self._renderer.show_original_bg = not self._renderer.show_original_bg
            self._page_images_dirty = True
            self.update_view()
            return self._renderer.show_original_bg
        return False

    def set_measure_mode(self, active: bool):
        self._current_mode = "measure" if active else "select"
        self._measure_points.clear()

    @property
    def current_page(self) -> Optional[Page]:
        if self._document and 0 <= self._current_page_index < len(self._document.pages):
            return self._document.pages[self._current_page_index]
        return None

    # ── 缩放 ──
    @property
    def zoom_percent(self) -> float:
        """界面上显示的缩放百分比（100% = 实际大小）。"""
        return self._zoom / ACTUAL_SIZE_ZOOM * 100.0

    def set_zoom_percent(self, percent: float, anchor: Optional[QPointF] = None):
        self.set_zoom(percent / 100.0 * ACTUAL_SIZE_ZOOM, anchor)

    def zoom_in(self):
        """WPS风格：跳到下一个预设缩放级别"""
        for lvl in WPS_ZOOM_LEVELS:
            lvl *= ACTUAL_SIZE_ZOOM
            if lvl > self._zoom + 0.001:
                self.set_zoom(lvl)
                return
        self.set_zoom(min(self._zoom * 1.25, 20.0))

    def zoom_out(self):
        """WPS风格：跳到上一个预设缩放级别"""
        for lvl in reversed(WPS_ZOOM_LEVELS):
            lvl *= ACTUAL_SIZE_ZOOM
            if lvl < self._zoom - 0.001:
                self.set_zoom(lvl)
                return
        self.set_zoom(max(self._zoom * 0.8, 0.05))

    def zoom_by(self, factor: float, anchor: Optional[QPointF] = None):
        """按因子自由缩放（Ctrl+滚轮使用，以鼠标位置为中心）"""
        new_zoom = max(0.05, min(self._zoom * factor, 20.0))
        self.set_zoom(new_zoom, anchor)

    def _fit_pages(self) -> List[Page]:
        """“适合页面 / 适合宽度”要放进窗口的页面：单页为当前页，双页为当前这一组。"""
        pages = self._document.pages
        idx = max(0, min(self._current_page_index, len(pages) - 1))
        return [pages[i] for i in group_pages(idx, self._columns, len(pages))] or [pages[idx]]

    def _fit_width_zoom(self) -> float:
        pages = self._fit_pages()
        total_w = sum(max(self._page_dims(p)[0], 1) for p in pages)
        avail = self._view_w() - 60 - PAGE_GAP * (len(pages) - 1)
        return max(0.05, avail / max(total_w, 1))

    def fit_page(self):
        """适合页面：整页（双页时为这两页）完整显示在窗口内。"""
        if not self._document or not self._document.pages:
            return
        idx = self._current_page_index
        pages = self._fit_pages()
        total_w = sum(max(self._page_dims(p)[0], 1) for p in pages)
        max_h = max(max(self._page_dims(p)[1], 1) for p in pages)
        avail_w = self._view_w() - 40 - PAGE_GAP * (len(pages) - 1)
        z = min(avail_w / total_w, (self._view_h() - 30) / max_h)
        self.set_zoom(max(0.05, z))
        self.go_to_page(idx)

    def fit_width(self):
        """适合宽度：页面宽度 = 视口宽度 - 60px，左右各留30px空白（双页时两页一起算）。"""
        if not self._document or not self._document.pages:
            return
        self.set_zoom(self._fit_width_zoom())

    def set_zoom(self, zoom: float, anchor: Optional[QPointF] = None):
        """设置缩放比例。anchor 为视口中保持不动的点（默认视口中心）。"""
        zoom = max(0.05, min(float(zoom), 20.0))
        old_zoom = self._zoom
        if abs(old_zoom - zoom) < 0.0005:
            return
        ay = anchor.y() if anchor is not None else self._view_h() / 2
        ax = anchor.x() if anchor is not None else self._view_w() / 2
        # 记住锚点落在哪一页的哪个位置，缩放后让它停在屏幕同一处
        # （页间距按像素固定，不能简单地按文档坐标等比换算）
        idx, ppos = self._to_page_coord(QPointF(ax, ay))
        # 连续缩放（Ctrl+滚轮）时先把现有页面图拉伸显示，停下来后再渲染清晰的，
        # 不必每转一格滚轮就把可见页全部重新渲染一遍
        self._remember_zoom_fallback()
        self._zoom_settle.start()
        self._zoom = zoom
        layout = self._layout()
        rect = layout.rect(idx) if idx >= 0 else None
        if rect is not None:
            ox, oy = getattr(self._document.pages[idx], '_render_origin', (0.0, 0.0))
            self._scroll_y = rect[1] + (ppos.y - oy) * zoom - ay
            self._scroll_x = rect[0] + (ppos.x - ox) * zoom - ax
        else:
            self._scroll_y = 0.0
            self._scroll_x = 0.0
        self._clamp_scroll()
        self.update_view()
        self.zoom_changed.emit(self._zoom)

    # ── 页面导航 ──
    def go_to_page(self, index: int):
        if not self._document or index < 0 or index >= len(self._document.pages):
            return
        old = self._current_page_index
        self._current_page_index = index
        # 滚动到该页所在的那一行（不连续阅读时只显示这一组，滚到顶部）
        self._scroll_x = 0.0
        self._scroll_y = top_of(self._layout(), index)
        self._flip_acc = 0
        if old != index:
            self.page_changed.emit(index)
        # 翻页不改变页面内容，已渲染好的页面图像继续使用
        self.update_view()

    def next_page(self):
        if self._document:
            self.go_to_page(min(self._current_page_index + self.page_step(), len(self._document.pages) - 1))

    def prev_page(self):
        self.go_to_page(max(self._current_page_index - self.page_step(), 0))

    # ── 阅读方式：单页 / 双页 / 连续阅读 ──
    @property
    def page_columns(self) -> int:
        return self._columns

    @property
    def continuous(self) -> bool:
        return self._continuous

    def page_step(self) -> int:
        """上一页 / 下一页一次翻几页（双页时两页）。"""
        return self._columns

    def set_page_layout(self, columns: Optional[int] = None, continuous: Optional[bool] = None):
        """切换阅读方式。columns: 1 单页 / 2 双页；continuous: 是否连续滚动。"""
        if columns is not None:
            self._columns = 2 if int(columns) >= 2 else 1
        if continuous is not None:
            self._continuous = bool(continuous)
        self._layout_cache = None
        if self._document and self._document.pages:
            self.go_to_page(self._current_page_index)
        else:
            self.update_view()

    def flip(self, delta: int, to_bottom: bool = False) -> bool:
        """不连续阅读时翻到上一组 / 下一组页面。to_bottom 为 True 时停在新一组的底部。"""
        if not self._document or not self._document.pages:
            return False
        count = len(self._document.pages)
        group = group_of(self._current_page_index, self._columns) + delta
        start = group * self._columns
        if start < 0 or start >= count:
            return False
        self.go_to_page(start)
        if to_bottom:
            self._scroll_y = self._layout().content_h
            self.update_view()
        return True

    # ── 页面着色（护眼 / 夜间）：只改屏幕显示，不影响保存的文件 ──
    @property
    def tint(self) -> str:
        return self._tint

    def set_tint(self, mode: str):
        """mode: "" 正常，"eye" 护眼（暖色纸张），"night" 夜间（黑底浅色字）。"""
        mode = mode if mode in ("eye", "night") else ""
        if mode == self._tint:
            return
        self._tint = mode
        self._cached_images.clear()
        self._zoom_fallback.clear()
        self.update()

    def _apply_tint(self, img: Optional[QImage]) -> Optional[QImage]:
        if not self._tint or img is None or img.isNull():
            return img
        out = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        if out is img:
            out = img.copy()
        if self._tint == "night":
            out.invertPixels()
            # 纯黑白反相对比太强，稍微压暗一点更柔和
            p = QPainter(out)
            p.fillRect(out.rect(), QColor(0, 0, 0, 40))
            p.end()
        else:
            p = QPainter(out)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            p.fillRect(out.rect(), QColor(250, 238, 210))
            p.end()
        return out

    # ── 页面尺寸与排版 ──
    def _page_dims(self, page) -> Tuple[float, float]:
        """返回页面的显示尺寸（pt）。优先使用渲染器计算的扩展尺寸。"""
        rs = getattr(page, '_render_size', None)
        if rs is not None:
            return rs
        w, h = pgeo.box_size(pgeo.display_box(page))
        return pgeo.rotated_size(w, h, pgeo.extra_rotation(page))

    @property
    def _page_images_dirty(self) -> bool:
        return self._images_dirty_flag

    @_page_images_dirty.setter
    def _page_images_dirty(self, value: bool):
        # 页面内容变了，大小也可能变：下次排版重新量
        self._images_dirty_flag = value
        if value:
            self._dims_cache = None

    def _all_page_dims(self) -> tuple:
        """所有页面的显示尺寸。一次事件处理里会排版几十次，几百页的文件逐页去量很慢，
        所以量一次后留到这一轮事件处理结束（页面重新渲染或标记改动时立即作废）。"""
        pages = self._document.pages if self._document else []
        cached = self._dims_cache
        if cached is not None and cached[0] is pages and len(cached[1]) == len(pages):
            return cached[1]
        dims = tuple(self._page_dims(p) for p in pages)
        if cached is None:
            QTimer.singleShot(0, self._drop_dims_cache)
        self._dims_cache = (pages, dims)
        return dims

    def _drop_dims_cache(self):
        self._dims_cache = None

    def _layout(self) -> ViewLayout:
        """当前缩放和阅读方式下所有页面的位置（内容像素）。结果按输入缓存。"""
        dims = self._all_page_dims()
        group = -1 if self._continuous else group_of(self._current_page_index, self._columns)
        key = (round(self._zoom, 6), self._columns, self._continuous, group, dims)
        if self._layout_cache is not None and self._layout_cache[0] == key:
            return self._layout_cache[1]
        z = self._zoom
        layout = compute_layout([(w * z, h * z) for w, h in dims], self._columns,
                                self._continuous, self._current_page_index, PAGE_GAP)
        self._layout_cache = (key, layout)
        return layout

    def _content_offset_x(self, layout: Optional[ViewLayout] = None) -> float:
        """内容区域左边在视口中的位置：比窗口窄时居中，超宽时随水平滚动。"""
        layout = layout or self._layout()
        view_w = self._view_w()
        if layout.content_w <= view_w:
            return (view_w - layout.content_w) / 2.0
        return -self._scroll_x

    def _page_image_pos(self, page_index: int, layout: Optional[ViewLayout] = None) -> Optional[Tuple[float, float]]:
        """页面图像左上角在视口中的位置；该页当前不显示时返回 None。"""
        layout = layout or self._layout()
        r = layout.rect(page_index)
        if r is None:
            return None
        return (self._content_offset_x(layout) + r[0], r[1] - self._scroll_y)

    def _page_origin_view(self, page_index: int) -> Tuple[float, float]:
        """页面坐标原点 (0, 0) 在视口中的位置（已补偿渲染原点偏移）。

        所有“页面坐标 ↔ 视口坐标”的换算都经过这里：
        视口 = 原点 + 页面坐标 × 缩放；页面坐标 = (视口 − 原点) / 缩放。
        """
        pos = self._page_image_pos(page_index)
        if pos is None:
            return (-1e7, -1e7)   # 不显示的页面：画到屏幕外
        ox, oy = getattr(self._document.pages[page_index], '_render_origin', (0.0, 0.0))
        return (pos[0] - ox * self._zoom, pos[1] - oy * self._zoom)

    # ── 视口尺寸（去掉滚动条） ──
    def _view_w(self) -> int:
        return max(1, self.width() - (SCROLLBAR_SIZE if self._vbar.isVisible() else 0))

    def _view_h(self) -> int:
        return max(1, self.height() - (SCROLLBAR_SIZE if self._hbar.isVisible() else 0))

    def _on_vbar(self, value: int):
        if self._syncing_bars:
            return
        self._scroll_y = float(value)
        self.update_view()

    def _on_hbar(self, value: int):
        if self._syncing_bars:
            return
        self._scroll_x = float(value)
        self.update_view()

    def _sync_scrollbars(self):
        self._syncing_bars = True
        try:
            layout = self._layout()
            content_h = int(layout.content_h)
            max_y = max(0, content_h - self._view_h())
            self._vbar.setRange(0, max_y)
            self._vbar.setPageStep(self._view_h())
            self._vbar.setSingleStep(40)
            self._vbar.setValue(int(self._scroll_y))
            self._vbar.setVisible(bool(self._document))
            page_px = int(layout.content_w)
            need_h = page_px > self._view_w()
            self._hbar.setVisible(need_h)
            if need_h:
                self._hbar.setRange(0, max(0, page_px - self._view_w()))
                self._hbar.setPageStep(self._view_w())
                self._hbar.setSingleStep(40)
                self._hbar.setValue(int(self._scroll_x))
            self._layout_scrollbars()
        finally:
            self._syncing_bars = False

    def _layout_scrollbars(self):
        w, h = self.width(), self.height()
        hb = SCROLLBAR_SIZE if self._hbar.isVisible() else 0
        vb = SCROLLBAR_SIZE if self._vbar.isVisible() else 0
        self._vbar.setGeometry(w - SCROLLBAR_SIZE, 0, SCROLLBAR_SIZE, h - hb)
        self._hbar.setGeometry(0, h - SCROLLBAR_SIZE, w - vb, SCROLLBAR_SIZE)

    # ── 坐标转换 ──
    def _to_page_coord(self, view_pos: QPointF) -> Tuple[int, Point]:
        """视口坐标 → (page_index, 页面内坐标)。

        所有工具（选择、文字、截图、批注、格式刷、裁剪……）的命中测试都走这里，
        单页 / 双页 / 连续等排版的差别只在 _layout / _page_origin_view 里处理。
        """
        if not self._document or not self._document.pages:
            return -1, Point(0, 0)
        self._clamp_scroll()  # 确保 _scroll_x 反映实际居中状态
        layout = self._layout()
        idx = page_at(layout, view_pos.x() - self._content_offset_x(layout),
                      view_pos.y() + self._scroll_y)
        if idx < 0:
            return -1, Point(0, 0)
        return idx, self._view_to_page(view_pos, idx)

    # ── 滚动 ──
    def _clamp_scroll(self):
        """限制滚动范围（单位：像素）。"""
        layout = self._layout()
        max_y = max(0.0, layout.content_h - self._view_h())
        self._scroll_y = max(0.0, min(self._scroll_y, max_y))
        if layout.content_w > self._view_w():
            self._scroll_x = max(0.0, min(self._scroll_x, layout.content_w - self._view_w()))
        else:
            self._scroll_x = 0.0

    def update_view(self):
        self._clamp_scroll()
        self._sync_scrollbars()
        if self._mini_toolbar is not None and self._mini_toolbar.isVisible():
            self._update_mini_toolbar()         # 滚动、缩放后跟着文字走
        # 连续阅读时，根据滚动位置更新当前页（视口中线所在的页；同一行里保留原来的当前页）
        if self._document and self._document.pages and self._continuous:
            layout = self._layout()
            new_page = page_at(layout, self._view_w() / 2 - self._content_offset_x(layout),
                               self._scroll_y + self._view_h() / 2)
            cur = self._current_page_index
            same_row = (cur in layout.row_tops and new_page in layout.row_tops
                        and layout.row_tops[cur] == layout.row_tops[new_page])
            if new_page >= 0 and new_page != cur and not same_row:
                self._current_page_index = new_page
                self.page_changed.emit(new_page)
        # 强制重绘以确保居中
        self.update()

    # ── 页面图像缓存 ──
    def _cache_key(self, page) -> tuple:
        # 按屏幕真实像素渲染：Windows 显示缩放 125%/150% 时，
        # 直接以 zoom×缩放倍数 解码原 PDF，不让 Qt 再放大位图（放大会发糊）。
        dpr = max(1.0, float(self.devicePixelRatioF()))
        return (id(page), round(self._zoom, 3), round(dpr, 3), self._tint)

    def _pages_in_view(self, layout: ViewLayout):
        """当前视口里（含上下 50 像素余量）能看到的页面索引。"""
        top, bottom = self._scroll_y - 50, self._scroll_y + self._view_h() + 50
        for i in layout.visible:
            r = layout.rects[i]
            if r[1] + r[3] >= top and r[1] <= bottom:
                yield i

    def _render_to_cache(self, page, key: tuple, keep=()) -> Optional[QImage]:
        """渲染一页并放进缓存（缓存里存 page 本身，保证 id(page) 不会被别的页重复使用）。"""
        try:
            pw, ph = self._page_dims(page)
            # 单页位图上限约 6000 万像素，超大放大倍数时避免内存暴涨
            scale = self._zoom * key[2]
            max_scale = (60e6 / max(1.0, pw * ph)) ** 0.5
            scale = min(scale, max(max_scale, self._zoom))
            rendered = self._renderer.render_page(page, scale, mode=self._renderer.render_mode)
            self._dims_cache = None  # 渲染会更新这页的实际大小
            # 护眼 / 夜间只改屏幕上的图像，保存的文件不受影响
            rendered = self._apply_tint(rendered)
            if rendered is not None and not rendered.isNull():
                rendered.setDevicePixelRatio(scale / self._zoom)
        except Exception as e:
            logger.error("渲染页面失败: %s", e)
            rendered = None
        self._cached_images[key] = (page, rendered)
        self._cached_images.move_to_end(key)
        return rendered

    @staticmethod
    def _image_bytes(img: Optional[QImage]) -> int:
        return img.sizeInBytes() if img is not None and not img.isNull() else 0

    def _trim_cache(self, keep=()):
        """缓存超过上限时丢掉最久没显示的页面图像（keep 里的不丢）。"""
        total = sum(self._image_bytes(e[1]) for e in self._cached_images.values())
        if total <= PAGE_CACHE_BUDGET:
            return
        keep = set(keep)
        for k in list(self._cached_images.keys()):
            if total <= PAGE_CACHE_BUDGET:
                break
            if k not in keep:
                total -= self._image_bytes(self._cached_images.pop(k)[1])

    def _remember_zoom_fallback(self):
        """缩放前记下当前倍数的页面图，缩放过程中拉伸显示。"""
        zoom_key = round(self._zoom, 3)
        for key, (page, img) in self._cached_images.items():
            if key[1] == zoom_key and key[3] == self._tint and img is not None and not img.isNull():
                self._zoom_fallback[key[0]] = img

    def _prefetch_step(self):
        """空闲时渲染一页前后的页面（每次一页，不长时间占住界面）。"""
        if (not self._document or not self._renderer or not self.isVisible()
                or self._drag_active or self._zoom_settle.isActive() or self._page_images_dirty
                or self._inline_editor is not None):
            return
        pages = self._document.pages
        layout = self._layout()
        shown = list(self._pages_in_view(layout))
        if not shown:
            return
        keep = [self._cache_key(pages[i]) for i in shown]
        lo, hi = min(shown), max(shown)
        order = []
        for d in range(1, PREFETCH_PAGES * self._columns + 1):
            order += [hi + d, lo - d]
        for i in order:
            if not 0 <= i < len(pages):
                continue
            key = self._cache_key(pages[i])
            keep.append(key)
            if key in self._cached_images:
                continue
            self._render_to_cache(pages[i], key)
            self._trim_cache(keep)
            if self._layout() is not layout:
                self.update_view()  # 这一页实际大小与估计的不同
            # 还有没渲染的就接着来，但每页之间让出界面处理输入
            self._prefetch_timer.start(30)
            return

    def _parse_pending(self) -> bool:
        return self._document is not None and self._parse_next < len(self._document.pages)

    def _parse_step(self):
        """后台解析还没解析的页面。画面一有变化（滚动、缩放、拖动）就往后推，
        鼠标按着或还在预先渲染前后页时也先等一等，不和操作抢时间。"""
        doc = self._document
        if doc is None:
            return
        if (QApplication.mouseButtons() != Qt.MouseButton.NoButton or self._drag_active
                or self._zoom_settle.isActive() or self._prefetch_timer.isActive()):
            self._parse_timer.start(PARSE_IDLE_MS)
            return
        pages = doc.pages
        deadline = time.perf_counter() + PARSE_SLICE_S
        while self._parse_next < len(pages):
            page = pages[self._parse_next]
            self._parse_next += 1
            if getattr(page, "items_loaded", True):
                continue
            page.content_items  # 解析这一页
            if time.perf_counter() > deadline:
                self._parse_timer.start(10)
                return

    # ── 拖动预览 ──
    def _capture_drag_ghosts(self):
        """开始拖动时从已渲染的页面图上截下被拖对象，拖动中只移动这张截图，
        松开鼠标后才重新渲染页面（不用每动一下就重画整页）。"""
        self._drag_ghosts = None
        if not self._document or not self._drag_group:
            return
        page = self._document.pages[self._drag_page_index]
        if self._renderer is None or self._renderer.extra_rotation(page):
            return
        entry = self._cached_images.get(self._cache_key(page))
        img = entry[1] if entry is not None else None
        if img is None or img.isNull():
            return
        from ..rendering.page_renderer import _item_extent
        ox, oy = getattr(page, "_render_origin", (0.0, 0.0))
        s = img.width() / max(1e-6, self._page_dims(page)[0])  # 每磅几个图像像素
        ghosts = []
        for it, r0, rot0 in self._drag_group:
            x0, y0, x1, y1 = _item_extent(it)
            if isinstance(it, (LinkItem, AnnotationItem)):
                # 链接本身看不见，批注常盖在文字上：截图会把底下的文字一起“拖走”，只画虚线框
                ghosts.append((it, None, QRectF(x0, y0, x1 - x0, y1 - y0),
                               Rect(r0.x, r0.y, r0.width, r0.height), rot0))
                continue
            pad = 1.5
            src = QRect(int(math.floor((x0 - pad - ox) * s)), int(math.floor((y0 - pad - oy) * s)),
                        int(math.ceil((x1 - x0 + 2 * pad) * s)) + 1,
                        int(math.ceil((y1 - y0 + 2 * pad) * s)) + 1).intersected(img.rect())
            if src.isEmpty():
                continue
            crop = img.copy(src)
            crop.setDevicePixelRatio(1.0)
            box = QRectF(ox + src.x() / s, oy + src.y() / s, src.width() / s, src.height() / s)
            ghosts.append((it, crop, box, Rect(r0.x, r0.y, r0.width, r0.height), rot0))
        self._drag_ghosts = ghosts or None

    def _draw_drag_ghosts(self, painter: QPainter):
        if not self._drag_active or not self._drag_ghosts or not self._document:
            return
        origin = self._page_origin_view(self._drag_page_index)
        moved = [g for g in self._drag_ghosts
                 if (g[0].rect.x, g[0].rect.y, g[0].rect.width, g[0].rect.height, g[0].rotation)
                 != (g[3].x, g[3].y, g[3].width, g[3].height, g[4])]
        if not moved:
            return
        painter.save()
        painter.translate(*origin)
        painter.scale(self._zoom, self._zoom)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # 原位置淡化，表示对象已被“拿起”
        veil = QColor(30, 30, 32, 170) if self._tint == "night" else QColor(255, 255, 255, 170)
        for _it, crop, box, _r0, _rot0 in moved:
            if crop is not None:
                painter.fillRect(box, veil)
        painter.setOpacity(0.85)
        outline = QPen(QColor(0, 120, 215), 1.2 / max(self._zoom, 1e-3), Qt.PenStyle.DashLine)
        for it, crop, box, r0, rot0 in moved:
            r1 = it.rect
            painter.save()
            painter.translate(r1.x + r1.width / 2, r1.y + r1.height / 2)
            painter.rotate(it.rotation)
            if crop is None:
                painter.setPen(outline)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(QRectF(-r1.width / 2, -r1.height / 2, r1.width, r1.height))
            else:
                c0x, c0y = r0.x + r0.width / 2, r0.y + r0.height / 2
                sx = r1.width / r0.width if r0.width else 1.0
                sy = r1.height / r0.height if r0.height else 1.0
                painter.scale(sx, sy)
                painter.rotate(-rot0)
                painter.drawImage(QRectF(box.x() - c0x, box.y() - c0y, box.width(), box.height()), crop)
            painter.restore()
        painter.restore()

    # ── 绘制 ──
    def paintEvent(self, event: QPaintEvent):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # WPS风格画布背景：中性灰（夜间模式为深灰）
        painter.fillRect(self.rect(), QColor(40, 40, 44) if self._tint == "night" else QColor(185, 185, 190))

        if not self._document or not self._renderer:
            return

        # 每次重绘前确保滚动位置正确（页面适配视口时强制居中）
        self._clamp_scroll()

        if self._page_images_dirty:
            self._cached_images.clear()
            self._zoom_fallback.clear()
            self._page_images_dirty = False

        # 按当前阅读方式（单页 / 双页 / 连续）排好的页面位置
        settling = self._zoom_settle.isActive()
        layout = self._layout()
        offset_x = self._content_offset_x(layout)
        view_h = self._view_h()
        view_w = self._view_w()
        single_column = self._columns == 1
        shown = []
        for i in self._pages_in_view(layout):
            page = self._document.pages[i]
            rx, ry, rw, rh = layout.rects[i]
            page_top = ry - self._scroll_y
            page_bottom = page_top + rh
            x = offset_x + rx
            key = self._cache_key(page)
            shown.append(key)
            target = None
            entry = self._cached_images.get(key)
            if entry is not None:
                self._cached_images.move_to_end(key)
                img = entry[1]
            elif settling:
                # 缩放还没停：先把旧倍数的图拉伸到新大小，停下来再渲染清晰的
                img = self._zoom_fallback.get(id(page))
                target = QRectF(x, page_top, rw, rh)
            else:
                img = self._render_to_cache(page, key, keep=shown)

            shadow_offset = max(2, int(3 * self._zoom))
            if target is not None:
                painter.fillRect(target.translated(shadow_offset, shadow_offset), QColor(0, 0, 0, 30))
                if img is not None and not img.isNull():
                    painter.drawImage(target, img)
                else:
                    painter.fillRect(target, QColor(30, 30, 32) if self._tint == "night" else Qt.GlobalColor.white)
            elif img is not None and not img.isNull():
                # 图像按物理像素渲染，排版用逻辑尺寸
                img_dpr = img.devicePixelRatio() or 1.0
                # ── WPS风格页面阴影（右下偏移） ──
                painter.fillRect(QRectF(x + shadow_offset, page_top + shadow_offset,
                                        img.width() / img_dpr, img.height() / img_dpr),
                                 QColor(0, 0, 0, 30))
                # ── 绘制页面图像 ──
                painter.drawImage(QPointF(x, page_top), img)

            # ── WPS风格页面间距阴影（渐变效果，单列时） ──
            if single_column and self._tint != "night":
                grad = QLinearGradient(0, page_bottom, 0, page_bottom + PAGE_GAP)
                grad.setColorAt(0.0, QColor(160, 160, 165, 60))
                grad.setColorAt(1.0, QColor(160, 160, 165, 0))
                painter.fillRect(QRectF(0, page_bottom, view_w, PAGE_GAP), QBrush(grad))

        if not settling:
            self._zoom_fallback.clear()
        self._trim_cache(keep=shown)

        # 渲染后页面尺寸可能变了（第一次渲染、内容超出页面等）：按新尺寸再排一次
        if self._layout() is not layout:
            QTimer.singleShot(0, self.update_view)
        elif not settling and not self._drag_active:
            # 空闲时预先渲染前后几页，翻页、滚动到下一页时不用等
            self._prefetch_timer.start(PREFETCH_IDLE_MS)
        if self._parse_pending():
            # 画面还在变（滚动、缩放、拖动），后台解析往后推
            self._parse_timer.start(PARSE_IDLE_MS)

        # 框选翻译：译文盖在原文上
        self._draw_translate_boxes(painter)
        # 拖动对象时的预览（松开鼠标后才真正重新渲染页面）
        self._draw_drag_ghosts(painter)
        self._draw_search_hit(painter)
        # 绘制选择覆盖层
        self._draw_selection_overlay(painter)
        self._draw_box_selection(painter)
        self._draw_capture_overlay(painter)
        self._draw_annot_preview(painter)
        self._draw_place_preview(painter)

    # ── 查找：标出当前找到的这一处 ──
    def show_search_hit(self, page_index: int, item, start: int, end: int):
        """跳到查找结果所在的位置，并把找到的那几个字标出来。"""
        doc = self._document
        if doc is None or not 0 <= page_index < len(doc.pages):
            return
        self._search_hit = (page_index, item, int(start), int(end))
        if self._page_image_pos(page_index) is None or page_index != self._current_page_index:
            self.go_to_page(page_index)
        # 这段文字不在画面里（或贴着边）就滚过去，放在画面上方三分之一处
        vx, vy = self._page_origin_view(page_index)
        r = item.rect
        z = self._zoom
        top, bottom = vy + r.y * z, vy + (r.y + r.height) * z
        left, right = vx + r.x * z, vx + (r.x + r.width) * z
        margin = 24
        if top < margin or bottom > self._view_h() - margin:
            self._scroll_y += top - self._view_h() / 3
        if left < margin or right > self._view_w() - margin:
            self._scroll_x += left - self._view_w() / 3
        self.update_view()

    def clear_search_hit(self):
        if self._search_hit is not None:
            self._search_hit = None
            self.update()

    def _search_hit_rect(self) -> Optional[QRectF]:
        """当前查找结果在页面坐标里的范围：按字宽比例从整段文字的框里截出找到的那几个字。"""
        page_index, item, start, end = self._search_hit
        r = item.rect
        text = item.text or ""
        if not text or r.width <= 0:
            return QRectF(r.x, r.y, r.width, r.height)
        if "\n" in text:
            return QRectF(r.x, r.y, r.width, r.height)     # 多行文字：标出整段
        start = max(0, min(start, len(text)))
        end = max(start, min(end, len(text)))
        from PyQt6.QtGui import QFontMetricsF
        font = QFont(item.font_name)
        font.setPixelSize(max(1, int(round(float(item.font_size or 12) * 10))))
        font.setBold(bool(item.bold))
        font.setItalic(bool(item.italic))
        fm = QFontMetricsF(font)
        total = fm.horizontalAdvance(text)
        if total <= 0:
            return QRectF(r.x, r.y, r.width, r.height)
        x0 = r.x + r.width * fm.horizontalAdvance(text[:start]) / total
        x1 = r.x + r.width * fm.horizontalAdvance(text[:end]) / total
        return QRectF(x0, r.y, max(x1 - x0, 1.0), r.height)

    def _draw_search_hit(self, painter: QPainter):
        hit = self._search_hit
        doc = self._document
        if hit is None or doc is None:
            return
        page_index, item = hit[0], hit[1]
        if not 0 <= page_index < len(doc.pages) or item not in doc.pages[page_index].loaded_items():
            return              # 这段文字已经被删掉，或者页面换过了
        if self._page_image_pos(page_index) is None:
            return
        rect = self._search_hit_rect()
        vx, vy = self._page_origin_view(page_index)
        z = self._zoom
        painter.save()
        try:
            painter.translate(vx, vy)
            painter.scale(z, z)
            rotation = float(getattr(item, "rotation", 0.0) or 0.0)
            if rotation:
                c = item.rect
                cx, cy = c.x + c.width / 2, c.y + c.height / 2
                painter.translate(cx, cy)
                painter.rotate(rotation)
                painter.translate(-cx, -cy)
            painter.setPen(QPen(QColor(255, 140, 0), 1.5 / z))
            painter.setBrush(QColor(255, 196, 0, 90))
            painter.drawRect(rect.adjusted(-1, -1, 1, 1))
        finally:
            painter.restore()

    def _draw_selection_overlay(self, painter: QPainter):
        if not self._selection.has_selection:
            return
        sel_items = self._selection.selected_items
        if not sel_items or not self._document:
            return

        # 查找每个选中项所在的页面并分别绘制
        for item in sel_items:
            page_idx = self._find_page_of(item)
            if page_idx is None:
                continue

            painter.save()
            # 页面坐标原点（已补偿渲染原点偏移，适用于各种排版）
            painter.translate(*self._page_origin_view(page_idx))
            painter.scale(self._zoom, self._zoom)

            # 绘制该项的精确选择框和控制点
            self._draw_single_item_selection(painter, item, self._zoom)

            painter.restore()

        # 多选时额外绘制组合包围盒
        if len(sel_items) > 1:
            bounding = self._selection.get_bounding_rect()
            if bounding:
                page_idx = self._page_index_of(sel_items[0])
                painter.save()
                painter.translate(*self._page_origin_view(page_idx))
                painter.scale(self._zoom, self._zoom)

                pen = QPen(QColor(0, 120, 215, 120), 1.5 / self._zoom, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(QColor(0, 120, 215, 15))
                painter.drawRect(QRectF(bounding.x, bounding.y,
                                        bounding.width, bounding.height))

                # 组合包围盒的 8 个控制点
                handles = self._selection.get_handles()
                SelectionManager.draw_selection_handles(painter, handles, self._zoom, bounding)
                painter.restore()

    def _draw_single_item_selection(self, painter: QPainter, item, zoom: float):
        """为单个内容项绘制精确选择框和控制点。"""
        rect = item.rect
        x, y, w, h = rect.x, rect.y, rect.width, rect.height
        mid_x = x + w / 2
        mid_y = y + h / 2
        hs = 6.0  # handle size in page coords

        # 主选择框 — 蓝色实线
        pen = QPen(QColor(0, 120, 215), 2.0 / zoom, Qt.PenStyle.SolidLine)
        painter.setPen(pen)
        painter.setBrush(QColor(0, 120, 215, 15))
        painter.drawRect(QRectF(x, y, w, h))

        # 8 个缩放控制点（白色填充 + 蓝色边框）
        resize_positions = [
            (x, y), (mid_x, y), (x + w, y),           # top
            (x + w, mid_y),                             # right
            (x + w, y + h), (mid_x, y + h), (x, y + h), # bottom
            (x, mid_y),                                 # left
        ]
        painter.setPen(QPen(QColor(0, 120, 215), 1.5 / zoom))
        for px, py in resize_positions:
            painter.setBrush(QBrush(Qt.GlobalColor.white))
            painter.drawEllipse(QPointF(px, py), hs / zoom, hs / zoom)

        # 绿色移动控制点（顶部中间上方 25pt）
        move_offset = 25.0
        move_y = y - move_offset
        painter.setBrush(QBrush(QColor(0, 200, 0)))
        painter.setPen(QPen(QColor(0, 150, 0), 1.2 / zoom))
        painter.drawEllipse(QPointF(mid_x, move_y), (hs * 1.2) / zoom, (hs * 1.2) / zoom)

        # 绿色旋转控制点（更上方 40pt，带虚线连接线）
        rot_offset = 40.0
        rot_y = y - rot_offset
        painter.setBrush(QBrush(QColor(0, 200, 0)))
        painter.setPen(QPen(QColor(0, 150, 0), 1.2 / zoom))
        painter.drawEllipse(QPointF(mid_x, rot_y), hs / zoom, hs / zoom)

        # 虚线连接线到旋转控制点
        painter.setPen(QPen(QColor(0, 200, 0, 120), 1.0 / zoom, Qt.PenStyle.DotLine))
        painter.drawLine(QPointF(mid_x, y), QPointF(mid_x, rot_y))

    def _draw_box_selection(self, painter: QPainter):
        if not self._box_selecting:
            return
        x1 = min(self._box_start.x, self._box_end.x)
        y1 = min(self._box_start.y, self._box_end.y)
        x2 = max(self._box_start.x, self._box_end.x)
        y2 = max(self._box_start.y, self._box_end.y)
        w, h = x2 - x1, y2 - y1
        if w < 1 and h < 1:
            return

        painter.save()
        painter.translate(*self._page_origin_view(self._box_page_index))
        painter.scale(self._zoom, self._zoom)
        pen = QPen(QColor(0, 120, 215, 200), 1.5, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(0, 120, 215, 30))
        painter.drawRect(QRectF(x1, y1, w, h))
        painter.restore()

    # ── 事件处理 ──
    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._current_mode in ANNOT_MODES:
            return
        idx, pos = self._to_page_coord(event.position())
        if self._document and 0 <= idx < len(self._document.pages):
            page = self._document.pages[idx]
            for item in reversed(page.content_items):
                if item.visible and item.contains_point(pos):
                    if isinstance(item, AnnotationItem) and item.annotation_type in TEXT_MARKUP_TYPES:
                        # 高亮等标记下面有文字时，双击照常改字；批注说明用右键菜单编辑
                        under = next((t for t in reversed(page.content_items)
                                      if isinstance(t, TextItem) and t.visible and t.contains_point(pos)), None)
                        if under is not None:
                            self._start_inline_edit(under)
                        elif not item.locked:
                            self.edit_annotation_text(item)
                    elif isinstance(item, AnnotationItem):
                        if not item.locked:
                            self.edit_annotation_text(item)
                    elif isinstance(item, TextItem):
                        self._start_inline_edit(item)  # WPS 风格：内联编辑
                    return

    def mousePressEvent(self, event: QMouseEvent):
        pos = event.position()
        self.setFocus()
        if self._mini_toolbar is not None:
            self._mini_toolbar.dismiss()        # 点页面 / 开始拖动：先收起，松开后再看要不要显示
        if self._inline_editor or self._fill_editor is not None:
            self._finish_inline_edit()
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = True
            self._pan_start = pos
            self._pan_start_scroll = self._scroll_y
            self._pan_start_scroll_x = self._scroll_x
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() == Qt.MouseButton.LeftButton and self._tr_press(pos):
            return

        if event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(pos)
            return

        idx, page_pos = self._to_page_coord(pos)
        if self._document and 0 <= idx < len(self._document.pages):
            page = self._document.pages[idx]
            if self._current_mode == "crop":
                # 裁剪框按显示方向计算，旋转过的页面也可以裁剪
                if event.button() == Qt.MouseButton.LeftButton:
                    self._start_capture(page_pos, idx)
                    self.update_view()
                return
            if self._renderer is not None and self._renderer.extra_rotation(page):
                # 旋转过的页面坐标与对象坐标不一致，暂不允许直接编辑，避免点错位置
                self._selection.clear_selection()
                self.selection_changed.emit()
                if self.main_window is not None:
                    self.main_window.statusBar().showMessage(
                        "这一页已旋转，保存后生效；要编辑页面上的内容，请先把页面转回原方向", 5000)
                self.update_view()
                return
            if event.button() == Qt.MouseButton.LeftButton:
                if self._current_mode in ("capture", "translate"):
                    self._start_capture(page_pos, idx)
                elif self._current_mode == "format_painter":
                    self._format_painter_press(page_pos, idx, page)
                elif self._current_mode == "select":
                    self._handle_select_press(pos, page_pos, idx, page)
                elif self._current_mode == "text":
                    self._start_create_text(page_pos, idx, page)
                elif self._current_mode == "image":
                    self._insert_image()
                elif self._current_mode == "link":
                    self._start_create_link(page_pos, page)
                elif self._current_mode == "measure":
                    self._add_measure_point(page_pos, idx)
                elif self._current_mode in ANNOT_MODES:
                    self._annot_press(page_pos, idx, page)
                elif self._current_mode in PLACE_MODES:
                    self._place_drag = {"page": idx, "start": page_pos, "end": page_pos}
                self.update_view()

    def mouseMoveEvent(self, event: QMouseEvent):
        pos = event.position()
        if self._panning:
            dy = pos.y() - self._pan_start.y()
            self._scroll_y = self._pan_start_scroll - dy
            self._scroll_x = self._pan_start_scroll_x - (pos.x() - self._pan_start.x())
            self.update_view()
            return

        if self._drag_active and self._drag_item:
            # 按起始页计算：拖过页面边界（或双页时拖到旁边一页）位置也不会跳
            page_pos = self._view_to_page(pos, self._drag_page_index)
            self._handle_drag_move(page_pos)
            self.update_view()
            return

        if self._tr_drag is not None:
            self._tr_drag_move(pos)
            return
        if self._tr_boxes and self._tr_update_hover(pos):
            return

        if self._box_selecting:
            # 拖到别的页面上时仍按起始页计算（双页并排时尤其重要）
            self._box_end = self._view_to_page(pos, self._box_page_index)
            self.update_view()
            return

        if self._capturing:
            self._capture_end = self._view_to_page(pos, self._capture_page_index)
            self.update_view()
            return

        if self._annot_drag is not None:
            self._annot_move(pos)
            return

        if self._place_drag is not None:
            self._place_drag["end"] = self._view_to_page(pos, self._place_drag["page"])
            self.update()
            return
        if self._current_mode == SIGN_PLACE_MODE:
            idx, page_pos = self._to_page_coord(pos)
            self._sign_hover = (idx, page_pos) if idx >= 0 else None
            self.update()

        self._update_hover_cursor(pos)

    _HANDLE_CURSORS = None

    def _update_hover_cursor(self, pos):
        """鼠标悬停时按位置切换光标（控制点、可移动对象、文字）。"""
        if not self._document:
            return
        if self._current_mode == "text":
            self.setCursor(Qt.CursorShape.IBeamCursor)
            return
        if self._current_mode in ("capture", "link", "measure", "translate", "crop") \
                or self._current_mode in PLACE_MODES:
            self.setCursor(Qt.CursorShape.CrossCursor)
            return
        if self._current_mode == "format_painter":
            self.setCursor(self._painter_cursor())
            return
        if self._current_mode in ANNOT_MODES:
            markup = ANNOT_MODES[self._current_mode] in TEXT_MARKUP_TYPES
            self.setCursor(Qt.CursorShape.IBeamCursor if markup else Qt.CursorShape.CrossCursor)
            return
        if self._current_mode != "select":
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        if CanvasWidget._HANDLE_CURSORS is None:
            C = Qt.CursorShape
            CanvasWidget._HANDLE_CURSORS = {
                HandleRole.RESIZE_TOP_LEFT: C.SizeFDiagCursor, HandleRole.RESIZE_BOTTOM_RIGHT: C.SizeFDiagCursor,
                HandleRole.RESIZE_TOP_RIGHT: C.SizeBDiagCursor, HandleRole.RESIZE_BOTTOM_LEFT: C.SizeBDiagCursor,
                HandleRole.RESIZE_TOP: C.SizeVerCursor, HandleRole.RESIZE_BOTTOM: C.SizeVerCursor,
                HandleRole.RESIZE_LEFT: C.SizeHorCursor, HandleRole.RESIZE_RIGHT: C.SizeHorCursor,
                HandleRole.ROTATE: C.CrossCursor, HandleRole.MOVE: C.SizeAllCursor,
            }
        idx, page_pos = self._to_page_coord(pos)
        handle = self._selection.hit_test_handle(page_pos, self._zoom) if self._selection.selected_items else None
        if handle is not None:
            self.setCursor(CanvasWidget._HANDLE_CURSORS.get(handle, Qt.CursorShape.ArrowCursor))
            return
        if 0 <= idx < len(self._document.pages):
            for item in reversed(self._document.pages[idx].content_items):
                if item.visible and item.contains_point(page_pos):
                    if isinstance(item, FormFieldItem) and not self.form_design:
                        # 填写表单：文本类显示输入光标，其它显示手形
                        self.setCursor(Qt.CursorShape.IBeamCursor if item.field_type == "text"
                                       else Qt.CursorShape.PointingHandCursor)
                        tip = item.tooltip or item.field_name
                        if tip:
                            QToolTip.showText(self.mapToGlobal(pos.toPoint()), tip[:200], self)
                        return
                    self.setCursor(Qt.CursorShape.ArrowCursor if item.locked else Qt.CursorShape.SizeAllCursor)
                    # 鼠标停在批注上时显示它的说明文字（与常见 PDF 阅读器一样）
                    if isinstance(item, AnnotationItem) and item.note_text:
                        QToolTip.showText(self.mapToGlobal(pos.toPoint()), item.note_text[:500], self)
                    else:
                        QToolTip.hideText()
                    return
        QToolTip.hideText()
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._mini_toolbar is not None:
            QTimer.singleShot(0, self._update_mini_toolbar)
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        if self._tr_drag is not None and event.button() == Qt.MouseButton.LeftButton:
            self._tr_release()
            return
        if self._drag_active:
            self._handle_drag_release()
            self._drag_active = False
            self.update_view()
            return
        if self._annot_drag is not None and event.button() == Qt.MouseButton.LeftButton:
            self._annot_release()
            self.update_view()
            return
        if self._place_drag is not None and event.button() == Qt.MouseButton.LeftButton:
            self._finish_place()
            self.update_view()
            return
        if self._box_selecting:
            self._box_selecting = False
            self._finish_box_selection()
            self.update_view()
            return

        if self._capturing:
            self._capturing = False
            if self._current_mode == "translate":
                self._finish_translate_capture()
            elif self._current_mode == "crop":
                self._finish_crop_box()
            elif self._current_mode == "format_painter":
                self._finish_format_box()
            else:
                self._finish_capture()
            self.update_view()
            return

    def wheelEvent(self, event: QWheelEvent):
        if self._inline_editor or self._fill_editor is not None:
            self._finish_inline_edit()
        delta = event.angleDelta().y()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if delta:
                factor = 1.1 if delta > 0 else 1 / 1.1
                self.zoom_by(factor, event.position())
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._scroll_x -= event.angleDelta().x() or delta
            self.update_view()
        else:
            # 触控板会同时给出横向和纵向位移，两个方向都要用上
            pd = event.pixelDelta()
            old_y = self._scroll_y
            if not pd.isNull():
                self._scroll_x -= pd.x()
                self._scroll_y -= pd.y()
            else:
                self._scroll_x -= event.angleDelta().x()
                self._scroll_y -= delta
            self.update_view()
            if not self._continuous and delta and abs(self._scroll_y - old_y) < 0.5:
                # 不连续阅读：已经滚到这一页的顶 / 底，再滚就翻页（累计一格滚轮才翻，触控板不会一下翻好几页）
                self._flip_acc += delta
                if abs(self._flip_acc) >= 120:
                    step = -1 if self._flip_acc > 0 else 1
                    self._flip_acc = 0
                    self.flip(step, to_bottom=step < 0)
            else:
                self._flip_acc = 0
        event.accept()

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()
        mods = event.modifiers()
        sel = self._selection.selected_items
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        texts = [it for it in sel if isinstance(it, TextItem) and not it.locked]
        if ctrl and key in (Qt.Key.Key_B, Qt.Key.Key_I, Qt.Key.Key_U) and texts:
            prop, label = {Qt.Key.Key_B: ("bold", "加粗"), Qt.Key.Key_I: ("italic", "倾斜"),
                           Qt.Key.Key_U: ("underline", "下划线")}[key]
            value = not all(getattr(it, prop, False) for it in texts)
            self.apply_text_format(label, **{prop: value})
            return
        if key == Qt.Key.Key_Delete or key == Qt.Key.Key_Backspace:
            self.delete_selected()
        elif key == Qt.Key.Key_Escape:
            if self._current_mode == "format_painter":
                self.stop_format_painter()
                return
            if self._current_mode == "translate" and self._tr_boxes:
                # 先关掉翻译框（恢复原文），再按一次 Esc 才退出框选翻译
                self.clear_translate_boxes()
                self.update()
                return
            self._annot_drag = None
            self._place_drag = None
            self._sign_hover = None
            self._selection.clear_selection()
            self.selection_changed.emit()
            self._current_mode = "select"
            self._measure_points.clear()
            if self.main_window is not None and hasattr(self.main_window, "set_tool_mode"):
                self.main_window.set_tool_mode("select")
            self.update_view()
        elif key in (Qt.Key.Key_F2, Qt.Key.Key_Return, Qt.Key.Key_Enter) and len(sel) == 1 \
                and isinstance(sel[0], TextItem):
            self._start_inline_edit(sel[0])
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down) and sel:
            # 方向键微调：1pt，按住 Shift 为 10pt（与 WPS / Office 一致）
            step = 10.0 if mods & Qt.KeyboardModifier.ShiftModifier else 1.0
            dx = {Qt.Key.Key_Left: -step, Qt.Key.Key_Right: step}.get(key, 0.0)
            dy = {Qt.Key.Key_Up: -step, Qt.Key.Key_Down: step}.get(key, 0.0)
            self._nudge_selection(dx, dy)
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._scroll_y += -40 if key == Qt.Key.Key_Up else 40
            self.update_view()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self._scroll_x += -40 if key == Qt.Key.Key_Left else 40
            self.update_view()
        elif key == Qt.Key.Key_Home:
            self.go_to_page(0)
        elif key == Qt.Key.Key_End and self._document:
            self.go_to_page(len(self._document.pages) - 1)
        elif key == Qt.Key.Key_Space:
            back = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            old_y = self._scroll_y
            self._scroll_y += self._view_h() * 0.9 * (-1 if back else 1)
            self.update_view()
            if not self._continuous and abs(self._scroll_y - old_y) < 0.5:
                self.flip(-1 if back else 1, to_bottom=back)
        else:
            super().keyPressEvent(event)

    def _nudge_selection(self, dx: float, dy: float):
        items = [it for it in self._selection.selected_items if not it.locked]
        if not items:
            return
        changes = []
        for it in items:
            old = Rect(it.rect.x, it.rect.y, it.rect.width, it.rect.height)
            new = Rect(old.x + dx, old.y + dy, old.width, old.height)
            changes.append((it, old, new, it.rotation, it.rotation))
        self._commit_geometry(changes, "移动")

    def _commit_geometry(self, changes, description: str):
        """把一组位置/大小/旋转变化记入撤销历史。"""
        changes = [c for c in changes if (c[1].x, c[1].y, c[1].width, c[1].height, c[3]) !=
                   (c[2].x, c[2].y, c[2].width, c[2].height, c[4])]
        if not changes:
            return
        from ..core.operators import SetGeometryCommand
        cmd = SetGeometryCommand(changes, description)
        if self.history is not None:
            self.history.execute(cmd)
        else:
            cmd.execute()
        self._page_images_dirty = True
        self._mark_modified()
        self._refresh_selection_handles()
        self.selection_changed.emit()
        self.update_view()

    def resizeEvent(self, event: QResizeEvent):
        super().resizeEvent(event)
        self._layout_scrollbars()
        self.update_view()

    # ── 上下文菜单 ──
    def _refresh_selection_handles(self):
        """对象移动/变形后，让控制点跟着更新位置。"""
        if self._selection.selected_items:
            self._selection.select_items(list(self._selection.selected_items))

    def text_change_commands(self, item: TextItem, new_text: str, description: str = "替换") -> list:
        """把一段文字改成 new_text 需要的命令（不执行）：改文字，文本框大小跟着变，
        两样一起记入历史，撤销时一起恢复。查找替换用。"""
        from ..core.operators import ChangePropertyCommand, SetGeometryCommand
        old_text = item.text
        old_rect = Rect(item.rect.x, item.rect.y, item.rect.width, item.rect.height)
        cmds = [ChangePropertyCommand(item, "text", old_text, new_text)]
        item.text = new_text
        self._update_text_item_rect(item)
        new_rect = Rect(item.rect.x, item.rect.y, item.rect.width, item.rect.height)
        item.text = old_text
        item.rect = old_rect
        if (new_rect.width, new_rect.height) != (old_rect.width, old_rect.height):
            cmds.append(SetGeometryCommand([(item, old_rect, new_rect, item.rotation, item.rotation)],
                                           description))
        return cmds

    def _set_props(self, item, description: str, **props):
        """修改对象属性并记入撤销历史。文字内容或字体变化时，文本框大小一并记录，撤销时一起恢复。"""
        from ..core.operators import CompositeCommand
        cmds = self._prop_commands(item, description, props)
        if not cmds:
            return
        cmd = cmds[0] if len(cmds) == 1 else CompositeCommand(cmds, description)
        if self.history is not None:
            self.history.execute(cmd)
        else:
            cmd.execute()
        self._page_images_dirty = True
        self._mark_modified()
        self._refresh_selection_handles()
        self.selection_changed.emit()

    def _prop_commands(self, item, description: str, props: dict) -> list:
        """把对象的属性改成 props 需要的命令（不执行）。文字内容或字体变了，文本框大小跟着变。"""
        from ..core.operators import ChangePropertyCommand, SetGeometryCommand
        changed = {k: v for k, v in props.items() if getattr(item, k, None) != v}
        if not changed:
            return []
        cmds = [ChangePropertyCommand(item, k, getattr(item, k, None), v) for k, v in changed.items()]
        if isinstance(item, TextItem) and set(changed) & {"text", "bold", "italic", "font_size", "font_name",
                                                          "line_spacing"}:
            old_vals = {k: getattr(item, k) for k in changed}
            old_rect = Rect(item.rect.x, item.rect.y, item.rect.width, item.rect.height)
            for k, v in changed.items():
                setattr(item, k, v)
            self._update_text_item_rect(item)
            new_rect = Rect(item.rect.x, item.rect.y, item.rect.width, item.rect.height)
            for k, v in old_vals.items():
                setattr(item, k, v)
            item.rect = old_rect
            if (new_rect.width, new_rect.height) != (old_rect.width, old_rect.height):
                cmds.append(SetGeometryCommand([(item, old_rect, new_rect, item.rotation, item.rotation)],
                                               description))
        return cmds

    # ── 文字格式（“开始”页签的字体 / 段落、浮动小工具栏共用） ──
    TEXT_FORMAT_KEYS = ("font_name", "font_size", "font_color", "bold", "italic", "underline",
                        "strikethrough", "alignment", "line_spacing")

    def set_mini_toolbar(self, toolbar, enabled: bool = True):
        self._mini_toolbar = toolbar
        self._mini_enabled = bool(enabled)
        self.selection_changed.connect(self._update_mini_toolbar)

    def set_mini_toolbar_enabled(self, enabled: bool):
        self._mini_enabled = bool(enabled)
        self._update_mini_toolbar()

    def _update_mini_toolbar(self):
        """选中了文字就在它上方显示小工具栏；拖动、输入、换工具时收起。"""
        tb = self._mini_toolbar
        if tb is None:
            return
        doc = self._document
        if (not self._mini_enabled or doc is None or self._inline_editor is not None or self._drag_active
                or self._current_mode not in ("select", "text")):
            tb.dismiss()
            return
        targets = [it for it in self._selection.selected_items if isinstance(it, TextItem) and not it.locked]
        if not targets:
            tb.dismiss()
            return
        item = targets[0]
        page_idx = self._find_page_of(item)
        if page_idx is None or self._page_image_pos(page_idx) is None:
            tb.dismiss()
            return
        vx, vy = self._page_origin_view(page_idx)
        z = self._zoom
        r = item.rect
        anchor = QRectF(vx + r.x * z, vy + r.y * z, r.width * z, r.height * z)
        if not anchor.intersects(QRectF(0, 0, self.width(), self.height())):
            tb.dismiss()
            return
        # 选择框上方 40pt 处有移动 / 旋转手柄，工具栏放在它们上面
        tb.schedule(anchor, 40 * z + 14)

    def format_targets(self) -> List[TextItem]:
        """改格式时作用在谁身上：正在输入的那个文本框；否则是选中的文字（锁定的除外）。"""
        if self._editing_text_item is not None:
            return [self._editing_text_item]
        return [it for it in self._selection.selected_items
                if isinstance(it, TextItem) and not it.locked]

    def text_format_state(self) -> dict:
        """格式栏上该显示的格式：选中的（第一段）文字的格式；没选中文字时是新建文本框要用的格式。"""
        targets = self.format_targets()
        if targets:
            src = targets[0]
            state = {k: getattr(src, k, self._text_defaults[k]) for k in self.TEXT_FORMAT_KEYS}
        else:
            state = dict(self._text_defaults)
        state["has_target"] = bool(targets)
        return state

    def apply_text_format(self, description: str, **props) -> int:
        """把格式用到选中的文字上（好几段一起改也只算一步撤销），返回改了几段。
        没选中文字时不改任何内容，只记下来：之后新建的文本框用这个格式。"""
        props = {k: v for k, v in props.items() if k in self.TEXT_FORMAT_KEYS}
        if not props:
            return 0
        targets = self.format_targets()
        if not targets:
            self._text_defaults.update(props)
            return 0
        from ..core.operators import CompositeCommand
        commands = []
        changed = 0
        for item in targets:
            cmds = self._prop_commands(item, description, props)
            if cmds:
                commands.extend(cmds)
                changed += 1
        if not commands:
            return 0
        cmd = commands[0] if len(commands) == 1 else CompositeCommand(commands, description)
        if self.history is not None:
            self.history.execute(cmd)
        else:
            cmd.execute()
        self._page_images_dirty = True
        self._mark_modified()
        self._refresh_selection_handles()
        self._sync_inline_editor_style()
        self.selection_changed.emit()
        self.update_view()
        return changed

    def _inline_font(self, item: TextItem) -> QFont:
        """就地编辑框用的字体：和页面上显示的、保存出来的是同一款。"""
        from ..rendering.page_renderer import _qt_family_for
        family, embedded = _qt_family_for(item)
        font = QFont(family or item.font_name)
        font.setPixelSize(max(8, int(round(item.font_size * self._zoom))))
        if not embedded:
            font.setBold(item.bold)
            font.setItalic(item.italic)
        font.setUnderline(bool(getattr(item, "underline", False)))
        font.setStrikeOut(bool(getattr(item, "strikethrough", False)))
        return font

    def _sync_inline_editor_style(self):
        """正在输入时改了格式：编辑框马上换成新的字体、颜色。"""
        editor, item = self._inline_editor, self._editing_text_item
        if editor is None or item is None:
            return
        editor.setFont(self._inline_font(item))
        r, g, b = item.font_color
        editor.setStyleSheet(
            "QPlainTextEdit{border:1px solid #2b79d8;background:rgba(255,255,255,0.97);padding:1px;"
            f"color:rgb({int(r * 255)},{int(g * 255)},{int(b * 255)});}}"
        )
        editor.setMinimumSize(max(60, int(item.rect.width * self._zoom) + 8),
                              max(20, int(item.rect.height * self._zoom) + 8))

    def _show_context_menu(self, view_pos: QPointF):
        """右键菜单（WPS / Office 习惯：先剪切复制粘贴，再是对象相关操作）。"""
        idx, page_pos = self._to_page_coord(view_pos)
        if not self._document or idx < 0 or idx >= len(self._document.pages):
            return
        page = self._document.pages[idx]
        if self._renderer is not None and self._renderer.extra_rotation(page):
            return
        if self._inline_editor:
            self._finish_inline_edit()

        hit = None
        for item in reversed(page.content_items):
            if item.visible and item.contains_point(page_pos):
                hit = item
                break

        menu = QMenu(self)
        acts = {}

        def add(key, text, shortcut=None, enabled=True, checked=None, target=None):
            a = (target or menu).addAction(text)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setEnabled(enabled)
            if checked is not None:
                a.setCheckable(True)
                a.setChecked(checked)
            acts[a] = key
            return a

        has_clip = bool(QApplication.clipboard().text())
        if hit is not None:
            if hit not in self._selection.selected_items:
                self._selection.select(hit, add_to_selection=False)
                self.selection_changed.emit()
                self.update_view()
            locked = bool(getattr(hit, "locked", False))
            add("cut", "剪切", "Ctrl+X", not locked)
            add("copy", "复制", "Ctrl+C")
            add("paste", "粘贴", "Ctrl+V", has_clip)
            add("delete", "删除", "Del", not locked)
            menu.addSeparator()
            if isinstance(hit, TextItem):
                add("edit", "编辑文字", "F2", not locked)
                fmt = menu.addMenu("字体")
                add("bold", "加粗", "Ctrl+B", not locked, bool(hit.bold), fmt)
                add("italic", "倾斜", "Ctrl+I", not locked, bool(hit.italic), fmt)
                fmt.addSeparator()
                add("size_up", "增大字号", None, not locked, None, fmt)
                add("size_down", "减小字号", None, not locked, None, fmt)
                al = menu.addMenu("对齐方式")
                add("al_left", "左对齐", None, not locked, hit.alignment == TextAlignment.LEFT, al)
                add("al_center", "居中", None, not locked, hit.alignment == TextAlignment.CENTER, al)
                add("al_right", "右对齐", None, not locked, hit.alignment == TextAlignment.RIGHT, al)
                add("al_justify", "两端对齐", None, not locked, hit.alignment == TextAlignment.JUSTIFY, al)
            if isinstance(hit, AnnotationItem):
                # 批注：编辑说明、改颜色；PDF 批注不支持任意旋转
                add("annot_text", "编辑批注内容...", None, not locked)
                add("annot_color", "批注颜色...", None, not locked)
            else:
                rot = menu.addMenu("旋转")
                add("rot90", "顺时针旋转 90°", None, not locked, None, rot)
                add("rot270", "逆时针旋转 90°", None, not locked, None, rot)
                add("rot180", "旋转 180°", None, not locked, None, rot)
                rot.addSeparator()
                add("rot_custom", "指定角度...", None, not locked, None, rot)
                add("rot_reset", "取消旋转", None, not locked and bool(hit.rotation), None, rot)
            layer = menu.addMenu("排列")
            add("front", "置于顶层", None, not locked, None, layer)
            add("forward", "上移一层", None, not locked, None, layer)
            add("backward", "下移一层", None, not locked, None, layer)
            add("back", "置于底层", None, not locked, None, layer)
            menu.addSeparator()
            add("lock", "锁定位置", None, True, locked)
            if isinstance(hit, TextItem) and len(hit.text) > 1:
                menu.addSeparator()
                add("decompose", "拆分为单个文字", None, not locked)
        else:
            add("paste", "粘贴", "Ctrl+V", has_clip)
            add("select_all", "全选本页对象", "Ctrl+A")
            menu.addSeparator()
            add("add_text", "在此处添加文字")
            add("add_image", "插入图片...")

        chosen = menu.exec(self.mapToGlobal(view_pos.toPoint()))
        key = acts.get(chosen)
        if key is None:
            return

        if key == "cut":
            self.cut_selected()
        elif key == "copy":
            self.copy_selected()
        elif key == "paste":
            self.paste_from_clipboard()
        elif key == "delete":
            self.delete_selected()
        elif key == "select_all":
            self.select_all()
        elif key == "add_text":
            self._start_create_text(page_pos, idx, page)
        elif key == "add_image":
            self._insert_image()
        elif key == "edit":
            self._start_inline_edit(hit)
        elif key == "annot_text":
            self.edit_annotation_text(hit)
        elif key == "annot_color":
            color = QColorDialog.getColor(QColor.fromRgbF(*[float(c) for c in hit.color[:3]]), self, "批注颜色")
            if color.isValid():
                self._set_props(hit, "批注颜色", color=(color.redF(), color.greenF(), color.blueF()))
        elif key == "bold":
            self._set_props(hit, "加粗", bold=not hit.bold)
        elif key == "italic":
            self._set_props(hit, "倾斜", italic=not hit.italic)
        elif key in ("size_up", "size_down"):
            step = 1.0 if key == "size_up" else -1.0
            self._set_props(hit, "字号", font_size=max(1.0, float(hit.font_size) + step))
        elif key.startswith("al_"):
            mapping = {"al_left": TextAlignment.LEFT, "al_center": TextAlignment.CENTER,
                       "al_right": TextAlignment.RIGHT, "al_justify": TextAlignment.JUSTIFY}
            self._set_props(hit, "对齐", alignment=mapping[key])
        elif key in ("rot90", "rot180", "rot270"):
            delta = {"rot90": 90, "rot180": 180, "rot270": 270}[key]
            self._set_props(hit, "旋转", rotation=(float(hit.rotation) + delta) % 360)
        elif key == "rot_reset":
            self._set_props(hit, "旋转", rotation=0.0)
        elif key == "rot_custom":
            angle, ok = QInputDialog.getDouble(self, "旋转", "顺时针旋转角度（度）：",
                                               float(hit.rotation), -360.0, 360.0, 1)
            if ok:
                self._set_props(hit, "旋转", rotation=angle % 360)
        elif key in ("front", "forward", "backward", "back"):
            self._arrange_item(page, hit, key)
        elif key == "lock":
            self._set_props(hit, "锁定", locked=not hit.locked)
        elif key == "decompose":
            from ..core.decomposer import PDFDecomposer
            pi = page.content_items.index(hit)
            PDFDecomposer.decomposite_single_element(page, pi)
            self._selection.clear_selection()
            self.selection_changed.emit()
            self._page_images_dirty = True
            self._mark_modified()
        self.update_view()

    def _arrange_item(self, page: Page, item: ContentItem, how: str):
        """调整叠放次序（可撤销）。"""
        items = page.content_items
        if item not in items:
            return
        old = list(items)
        idx = items.index(item)
        new_idx = {"front": len(items) - 1, "back": 0,
                   "forward": min(idx + 1, len(items) - 1), "backward": max(idx - 1, 0)}[how]
        if new_idx == idx:
            return
        new = list(items)
        new.pop(idx)
        new.insert(new_idx, item)
        canvas = self

        class _OrderCommand:
            description = "排列"

            def execute(self):
                page.content_items[:] = new
                canvas._page_images_dirty = True

            def redo(self):
                self.execute()

            def undo(self):
                page.content_items[:] = old
                canvas._page_images_dirty = True

        cmd = _OrderCommand()
        if self.history is not None:
            self.history.execute(cmd)
        else:
            cmd.execute()
        self._mark_modified()

    def _select_and_delete(self, item: ContentItem, page: Page):
        self._selection.select(item, add_to_selection=False)
        self.delete_selected()

    def _select_and_cut(self, item: ContentItem, page: Page):
        self._selection.select(item, add_to_selection=False)
        self.copy_selected()
        self.delete_selected()

    def _select_and_copy(self, item: ContentItem):
        self._selection.select(item, add_to_selection=False)
        self.copy_selected()

    def _reorder_item(self, page: Page, item: ContentItem, direction: int):
        """direction: +1 上移一层，-1 下移一层。"""
        items = page.content_items
        if item not in items:
            return
        idx = items.index(item)
        new_idx = idx + direction
        if 0 <= new_idx < len(items):
            items.pop(idx)
            items.insert(new_idx, item)
            self._page_images_dirty = True
            self._mark_modified()
            self.update_view()

    # ── 选择与拖拽 ──
    def _begin_drag(self, handle, item, page_pos, page_idx):
        self._drag_active = True
        self._drag_handle = handle
        self._drag_item = item
        self._drag_page_index = page_idx
        self._drag_start_page_pos = Point(page_pos.x, page_pos.y)
        self._drag_start_rect = Rect(item.rect.x, item.rect.y, item.rect.width, item.rect.height)
        self._drag_start_rotation = item.rotation
        movers = [item]
        if handle == HandleRole.MOVE:
            movers = [it for it in self._selection.selected_items if not it.locked] or [item]
        self._drag_group = [(it, Rect(it.rect.x, it.rect.y, it.rect.width, it.rect.height), it.rotation)
                            for it in movers]
        self._capture_drag_ghosts()
        if handle == HandleRole.ROTATE:
            c = item.rect.center
            self._drag_rotate_center = QPointF(c.x, c.y)
            self._drag_rotate_start_angle = self._calc_angle(page_pos, self._drag_rotate_center)

    def _handle_select_press(self, view_pos, page_pos, page_idx, page):
        modifiers = QApplication.keyboardModifiers()
        shift_held = bool(modifiers & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier))

        # 控制点命中测试（只对单个选中对象显示控制点）
        handle = self._selection.hit_test_handle(page_pos, self._zoom)
        if handle is not None and self._selection.selected_items:
            item = self._selection.selected_items[0]
            if handle == HandleRole.ROTATE and isinstance(item, (AnnotationItem, FormFieldItem)):
                return  # PDF 批注、表单域不能任意旋转
            if not item.locked:
                self._begin_drag(handle, item, page_pos, page_idx)
            return

        # 查找内容项
        hit = None
        for item in reversed(page.content_items):
            if item.visible and item.contains_point(page_pos):
                hit = item
                break

        if isinstance(hit, FormFieldItem) and not self.form_design and not shift_held:
            # 与 WPS / 常见阅读器一样：单击表单域就是填写；要移动表单域请打开“编辑表单域”
            if self._selection.selected_items:
                self._selection.clear_selection()
                self.selection_changed.emit()
            self.fill_field(hit, page_idx)
            return

        if hit:
            if shift_held:
                sel = list(self._selection.selected_items)
                if hit in sel:
                    sel.remove(hit)
                    self._selection.select_items(sel) if sel else self._selection.clear_selection()
                    self.selection_changed.emit()
                    return
                self._selection.select(hit, add_to_selection=True)
                self.selection_changed.emit()
            elif hit not in self._selection.selected_items:
                self._selection.select(hit, add_to_selection=False)
                self.selection_changed.emit()
            if not hit.locked:
                self._begin_drag(HandleRole.MOVE, hit, page_pos, page_idx)
            return

        # 框选
        if not shift_held:
            self._selection.clear_selection()
            self.selection_changed.emit()
        self._box_selecting = True
        self._box_start = page_pos
        self._box_end = page_pos
        self._box_page_index = page_idx

    def _handle_drag_move(self, page_pos: Point):
        if not self._drag_item:
            return
        dx = page_pos.x - self._drag_start_page_pos.x
        dy = page_pos.y - self._drag_start_page_pos.y

        if self._drag_handle == HandleRole.MOVE:
            for it, r0, _ in self._drag_group:
                it.rect = Rect(r0.x + dx, r0.y + dy, r0.width, r0.height)
        elif self._drag_handle in (HandleRole.RESIZE_TOP_LEFT, HandleRole.RESIZE_TOP,
                                   HandleRole.RESIZE_TOP_RIGHT, HandleRole.RESIZE_RIGHT,
                                   HandleRole.RESIZE_BOTTOM_RIGHT, HandleRole.RESIZE_BOTTOM,
                                   HandleRole.RESIZE_BOTTOM_LEFT, HandleRole.RESIZE_LEFT):
            keep_ratio = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier) \
                or isinstance(self._drag_item, ImageItem)
            self._resize_item(dx, dy, keep_ratio)
        elif self._drag_handle == HandleRole.ROTATE:
            current_angle = self._calc_angle(page_pos, self._drag_rotate_center)
            angle = (self._drag_start_rotation + current_angle - self._drag_rotate_start_angle) % 360
            # 按住 Shift 以 15° 为步进（与 Office 相同）
            if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
                angle = round(angle / 15.0) * 15.0 % 360
            self._drag_item.rotation = angle
        self._refresh_selection_handles()
        if not self._drag_ghosts:
            # 没有可用的截图预览（页面还没渲染等）时才每次重画整页
            self._page_images_dirty = True

    def _resize_item(self, dx, dy, keep_ratio: bool = False):
        rect = self._drag_start_rect
        handle = self._drag_handle
        x, y, w, h = rect.x, rect.y, rect.width, rect.height
        if handle == HandleRole.RESIZE_TOP_LEFT:
            x, y, w, h = x + dx, y + dy, w - dx, h - dy
        elif handle == HandleRole.RESIZE_TOP:
            y, h = y + dy, h - dy
        elif handle == HandleRole.RESIZE_TOP_RIGHT:
            y, w, h = y + dy, w + dx, h - dy
        elif handle == HandleRole.RESIZE_RIGHT:
            w += dx
        elif handle == HandleRole.RESIZE_BOTTOM_RIGHT:
            w, h = w + dx, h + dy
        elif handle == HandleRole.RESIZE_BOTTOM:
            h += dy
        elif handle == HandleRole.RESIZE_BOTTOM_LEFT:
            x, w, h = x + dx, w - dx, h + dy
        elif handle == HandleRole.RESIZE_LEFT:
            x, w = x + dx, w - dx
        else:
            return
        corner = handle in (HandleRole.RESIZE_TOP_LEFT, HandleRole.RESIZE_TOP_RIGHT,
                            HandleRole.RESIZE_BOTTOM_LEFT, HandleRole.RESIZE_BOTTOM_RIGHT)
        if keep_ratio and corner and rect.width > 0 and rect.height > 0:
            ratio = rect.width / rect.height
            if abs(w / max(h, 1e-6)) > ratio:
                w = h * ratio
            else:
                h = w / ratio
            # 固定对角
            if handle in (HandleRole.RESIZE_TOP_LEFT, HandleRole.RESIZE_BOTTOM_LEFT):
                x = rect.x + rect.width - w
            if handle in (HandleRole.RESIZE_TOP_LEFT, HandleRole.RESIZE_TOP_RIGHT):
                y = rect.y + rect.height - h
        w = max(w, 5)
        h = max(h, 5)
        self._drag_item.rect = Rect(x, y, w, h)

    def _handle_drag_release(self):
        if not self._drag_item:
            return
        changes = []
        for it, r0, rot0 in self._drag_group:
            r1 = Rect(it.rect.x, it.rect.y, it.rect.width, it.rect.height)
            changes.append((it, r0, r1, rot0, it.rotation))
        names = {HandleRole.MOVE: "移动", HandleRole.ROTATE: "旋转"}
        self._drag_ghosts = None
        self._commit_geometry(changes, names.get(self._drag_handle, "调整大小"))
        self._drag_item = None
        self._drag_handle = None
        self._drag_group = []

    def _finish_box_selection(self):
        page = self._document.pages[self._box_page_index] if self._document and 0 <= self._box_page_index < len(self._document.pages) else None
        if not page:
            return
        x1, y1 = min(self._box_start.x, self._box_end.x), min(self._box_start.y, self._box_end.y)
        x2, y2 = max(self._box_start.x, self._box_end.x), max(self._box_start.y, self._box_end.y)
        if x2 - x1 < 3 and y2 - y1 < 3:
            return
        selected = []
        for item in page.content_items:
            if item.visible:
                r = item.rect
                if r.x < x2 and r.x + r.width > x1 and r.y < y2 and r.y + r.height > y1:
                    selected.append(item)
        if selected:
            self._selection.select_items(selected)
            self.selection_changed.emit()

    # ── 截图/捕获模式 ──
    def _start_capture(self, page_pos: Point, page_idx: int):
        """开始截图区域选择。"""
        self._capturing = True
        self._capture_start = page_pos
        self._capture_end = page_pos
        self._capture_page_index = page_idx

    def _finish_capture(self):
        """完成截图：捕获选中区域为可编辑ImageItem。"""
        if not self._document:
            return
        x1 = min(self._capture_start.x, self._capture_end.x)
        y1 = min(self._capture_start.y, self._capture_end.y)
        x2 = max(self._capture_start.x, self._capture_end.x)
        y2 = max(self._capture_start.y, self._capture_end.y)
        w, h = x2 - x1, y2 - y1
        if w < 5 or h < 5:
            return

        page = self._document.pages[self._capture_page_index]
        # 从原始PDF渲染中截取该区域
        fitz_page = getattr(page, '_fitz_page', None)
        if fitz_page is None:
            return

        # 渲染高分辨率截图区域（至少 300 DPI）
        capture_zoom = max(300.0 / 72.0, self._zoom * max(1.0, float(self.devicePixelRatioF())))
        try:
            mat = fitz.Matrix(capture_zoom, capture_zoom)
            pix = fitz_page.get_pixmap(
                matrix=mat,
                clip=fitz.Rect(x1, y1, x2, y2),
                alpha=False,
            )
            # 转换为 QImage → PNG bytes → ImageItem
            from PyQt6.QtGui import QImage
            qimg = QImage(
                pix.samples, pix.width, pix.height,
                pix.stride, QImage.Format.Format_RGB888
            )
            if qimg.isNull():
                return
            qimg = qimg.copy()  # 深拷贝

            # 保存为PNG字节
            from PyQt6.QtCore import QBuffer, QIODevice
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            qimg.save(buf, "PNG")
            png_bytes = bytes(buf.data())

            # 创建ImageItem
            from ..core.content_items import ImageItem
            image_item = ImageItem(
                image_data=png_bytes,
                rect=Rect(x1, y1, w, h),
                original_size=(pix.width, pix.height),
                keep_aspect_ratio=True,
            )
            page.add_item(image_item)
            self._page_images_dirty = True
            self._mark_modified()
            logger.info(f"截图捕获: {w:.0f}x{h:.0f}pt 区域 → ImageItem")
        except Exception as e:
            logger.error(f"截图捕获失败: {e}")

    # ── 框选翻译 ──
    # ── 框选翻译：译文直接盖在页面原文上，关掉框恢复原样 ──
    def activate_translate_mode(self):
        self._current_mode = "translate"
        self.setCursor(Qt.CursorShape.CrossCursor)

    def deactivate_translate_mode(self):
        self.clear_translate_boxes()
        if self._current_mode == "translate":
            self._current_mode = "select"
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def clear_translate_boxes(self):
        boxes, self._tr_boxes = self._tr_boxes, []
        self._tr_drag = None
        self._tr_hover = None
        for box in boxes:
            box.shutdown()
            box.deleteLater()

    def add_translate_box(self, page_idx: int, rect: Tuple[float, float, float, float]):
        """在页面上 rect（页面坐标）处放一个翻译框，马上读出框里的文字并翻译。"""
        from .translate_overlay import PageTranslateBox
        box = PageTranslateBox(self._document, page_idx, rect, self)
        box.changed.connect(self.update)
        box.changed.connect(lambda b=box: self._tr_check_fallback(b))
        box.model_missing.connect(lambda pair, b=box: self._tr_model_missing(b, pair))
        self._tr_boxes.append(box)
        box.refresh()
        self.update()
        return box

    def refresh_translate_boxes(self):
        for box in self._tr_boxes:
            box.retranslate()

    def translate_engine_changed(self):
        """换了翻译引擎：已有的翻译框用新引擎重新翻译。"""
        for box in self._tr_boxes:
            box.engine_changed()

    def translate_items(self, items) -> bool:
        """把选中的文字就地翻译：在它们外面放一个翻译框。返回是否放好了。"""
        if not self._document or not items:
            return False
        idx = self._page_index_of(items[0])
        same = [it for it in items if it in self._document.pages[idx].loaded_items()] or items[:1]
        x0 = min(it.rect.x for it in same) - 2
        y0 = min(it.rect.y for it in same) - 2
        x1 = max(it.rect.x + it.rect.width for it in same) + 2
        y1 = max(it.rect.y + it.rect.height for it in same) + 2
        self._selection.clear_selection()
        self.selection_changed.emit()
        self.add_translate_box(idx, (x0, y0, x1, y1))
        return True

    def _tr_global_rect(self, box) -> QRect:
        r = box.view_rect(self._page_origin_view(box.page_index), self._zoom)
        tl = self.mapToGlobal(r.topLeft().toPoint())
        return QRect(tl.x(), tl.y(), int(r.width()), int(r.height()))

    def _tr_model_missing(self, box, pair):
        self.translate_model_missing.emit(pair, self._tr_global_rect(box))

    def _tr_check_fallback(self, box):
        # 选了 AI 翻译但还没下载 AI 模型，先用快速模型译了：提示下载（每次运行最多一次）
        if box in self._tr_boxes and box.fell_back_to_fast:
            from .translate_ui import offer_ai
            offer_ai(box.direction_pair(), self._tr_global_rect(box))

    def _tr_hit(self, pos):
        if self._current_mode != "translate" or not self._tr_boxes:
            return None
        metrics = QFontMetricsF(self._tr_font)
        for box in reversed(self._tr_boxes):
            part = box.hit(pos, self._page_origin_view(box.page_index), self._zoom, metrics)
            if part:
                return box, part
        return None

    def _tr_press(self, pos) -> bool:
        """在翻译框上按下鼠标：按钮、移动、改大小、按住看原文。不在框上返回 False。"""
        hit = self._tr_hit(pos)
        if hit is None:
            return False
        box, part = hit
        if part == "close":
            self._tr_boxes.remove(box)
            box.shutdown()
            box.deleteLater()
            self._tr_hover = None
        elif part == "copy":
            text = box.translated_text
            if text:
                QApplication.clipboard().setText(text)
                if self.main_window is not None:
                    self.main_window.statusBar().showMessage("已复制译文", 3000)
        elif part == "orig":
            box.show_original = not box.show_original
        elif part == "dir":
            box.cycle_target()
        elif part in ("move", "resize"):
            self._tr_boxes.remove(box)
            self._tr_boxes.append(box)       # 拖动的框放到最上面
            self._tr_drag = {"box": box, "part": part, "rect": box.rect,
                             "start": self._view_to_page(pos, box.page_index)}
        else:
            # 按住框里面：临时看原文，松开回到译文
            box.peek = True
            self._tr_drag = {"box": box, "part": "peek"}
        self.update()
        return True

    def _tr_drag_move(self, pos):
        d = self._tr_drag
        box = d["box"]
        if d["part"] == "peek":
            return
        p = self._view_to_page(pos, box.page_index)
        dx, dy = p.x - d["start"].x, p.y - d["start"].y
        x0, y0, x1, y1 = d["rect"]
        if d["part"] == "move":
            new = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
        else:
            new = (x0, y0, max(x0 + 12, x1 + dx), max(y0 + 8, y1 + dy))
        box.move_to(new)          # 拖动中也会实时重新翻译（停顿一下就出结果）
        self.update()

    def _tr_release(self):
        d, self._tr_drag = self._tr_drag, None
        box = d["box"]
        if d["part"] == "peek":
            box.peek = False
        elif box in self._tr_boxes:
            box.refresh()
        self.update()

    _TR_CURSORS = {"move": Qt.CursorShape.SizeAllCursor, "resize": Qt.CursorShape.SizeFDiagCursor,
                   "body": Qt.CursorShape.ArrowCursor}

    def _tr_update_hover(self, pos) -> bool:
        hit = self._tr_hit(pos)
        hover = hit if hit is not None and hit[1] in ("dir", "orig", "copy", "close") else None
        if hover != self._tr_hover:
            self._tr_hover = hover
            self.update()
        if hit is None:
            return False
        self.setCursor(self._TR_CURSORS.get(hit[1], Qt.CursorShape.PointingHandCursor))
        if hit[1] == "body":
            QToolTip.showText(self.mapToGlobal(pos.toPoint()), "按住鼠标看原文；拖框的边移动，拖右下角改大小", self)
        return True

    def _draw_translate_boxes(self, painter: QPainter):
        if not self._tr_boxes:
            return
        if self._current_mode != "translate" or not self._document:
            # 已经退出框选翻译（例如切换了别的工具）：关掉翻译框，恢复原样
            QTimer.singleShot(0, self.clear_translate_boxes)
            return
        metrics = QFontMetricsF(self._tr_font)
        n = len(self._document.pages)
        for box in self._tr_boxes:
            if not (0 <= box.page_index < n):
                continue
            hover = self._tr_hover[1] if self._tr_hover and self._tr_hover[0] is box else None
            box.paint(painter, self._page_origin_view(box.page_index), self._zoom, metrics,
                      self._tr_font, hover)

    def _capture_rect(self) -> Optional[Tuple[float, float, float, float]]:
        x1 = min(self._capture_start.x, self._capture_end.x)
        y1 = min(self._capture_start.y, self._capture_end.y)
        x2 = max(self._capture_start.x, self._capture_end.x)
        y2 = max(self._capture_start.y, self._capture_end.y)
        if x2 - x1 < 3 or y2 - y1 < 3:
            return None
        return x1, y1, x2, y2

    def _page_rect_to_global(self, page_idx: int, x1, y1, x2, y2) -> QRect:
        ox, oy = self._page_origin_view(page_idx)
        vx = ox + x1 * self._zoom
        vy = oy + y1 * self._zoom
        tl = self.mapToGlobal(QPointF(vx, vy).toPoint())
        return QRect(tl.x(), tl.y(), int((x2 - x1) * self._zoom), int((y2 - y1) * self._zoom))

    def _finish_translate_capture(self):
        """框选翻译：在框出的区域上放一个翻译框，译文直接盖在原文上（关掉框恢复原样）。"""
        if not self._document:
            return
        r = self._capture_rect()
        if r is None:
            return
        self.add_translate_box(self._capture_page_index, r)

    # ── 格式刷 ──
    _PAINTER_CURSOR = None

    def _painter_cursor(self):
        if CanvasWidget._PAINTER_CURSOR is None:
            from .ribbon import load_icon
            icon = load_icon("format_painter")
            pm = icon.pixmap(24, 24) if not icon.isNull() else None
            CanvasWidget._PAINTER_CURSOR = QCursor(pm, 4, 20) if pm is not None and not pm.isNull() \
                else QCursor(Qt.CursorShape.PointingHandCursor)
        return CanvasWidget._PAINTER_CURSOR

    def start_format_painter(self, sticky: bool = False) -> bool:
        """吸取选中文字的格式。sticky=True 时可以连续刷多处，按 Esc 结束。"""
        self._finish_inline_edit()
        src = next((it for it in self._selection.selected_items if isinstance(it, TextItem)), None)
        if src is None:
            return False
        style = (src.font_name, bool(src.bold), bool(src.italic))
        keep_original = src.source_font is not None and src.source_style == style
        self._format_source = dict(
            font_name=src.font_name,
            font_size=float(src.font_size),
            font_color=tuple(src.font_color),
            bold=bool(src.bold),
            italic=bool(src.italic),
            underline=bool(getattr(src, "underline", False)),
            strikethrough=bool(getattr(src, "strikethrough", False)),
            # 关键：连同原 PDF 嵌入字体一起刷过去，显示和保存都用同一套字形
            source_font=src.source_font if keep_original else None,
            source_style=style if keep_original else None,
        )
        self._format_source_item = src
        self._format_sticky = sticky
        self._current_mode = "format_painter"
        self.setCursor(self._painter_cursor())
        return True

    def stop_format_painter(self):
        self._format_source = None
        self._format_source_item = None
        if self._current_mode == "format_painter":
            self._current_mode = "select"
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.format_painter_finished.emit()
        self.update_view()

    def _apply_format(self, items) -> Tuple[int, int]:
        """把吸取的格式刷到文字上。返回 (刷了几处, 其中原字体缺字、只能用相近字体的几处)。"""
        from ..core import source_fonts
        if not self._format_source:
            return 0, 0
        done = missing = 0
        for it in items:
            if not isinstance(it, TextItem) or it.locked or it is getattr(self, "_format_source_item", None):
                continue
            self._set_props(it, "格式刷", **self._format_source)
            done += 1
            if self._format_source.get("source_font") is not None and source_fonts.usable_font(it) is None:
                missing += 1
        if done:
            self._page_images_dirty = True
            self.update_view()
        return done, missing

    def _report_format(self, done: int, missing: int):
        if self.main_window is None:
            return
        if not done:
            msg = "这里没有文字可以刷"
        elif missing:
            msg = (f"已刷 {done} 处；其中 {missing} 处里有原字体没有的字，"
                   f"电脑上也没装这种字体，这几处暂用相近字体")
        else:
            msg = f"已刷 {done} 处" + ("，字体与原文一致" if self._format_source.get("source_font") else "")
        self.main_window.statusBar().showMessage(msg, 6000)

    def _format_painter_press(self, page_pos: Point, page_idx: int, page):
        hit = None
        for item in reversed(page.content_items):
            if isinstance(item, TextItem) and item.visible and item.contains_point(page_pos):
                hit = item
                break
        if hit is None:
            # 空白处按下：拖出一个框，框里的文字都刷上
            self._start_capture(page_pos, page_idx)
            return
        done, missing = self._apply_format([hit])
        self._report_format(done, missing)
        if not self._format_sticky:
            self.stop_format_painter()

    def _finish_format_box(self):
        r = self._capture_rect()
        if r is None or not self._document:
            return
        x1, y1, x2, y2 = r
        page = self._document.pages[self._capture_page_index]
        targets = [it for it in page.content_items
                   if isinstance(it, TextItem) and it.visible
                   and it.rect.x < x2 and it.rect.x + it.rect.width > x1
                   and it.rect.y < y2 and it.rect.y + it.rect.height > y1]
        done, missing = self._apply_format(targets)
        self._report_format(done, missing)
        if not self._format_sticky:
            self.stop_format_painter()

    def _draw_capture_overlay(self, painter: QPainter):
        """绘制截图区域选择框。"""
        if not self._capturing:
            return
        x1 = min(self._capture_start.x, self._capture_end.x)
        y1 = min(self._capture_start.y, self._capture_end.y)
        x2 = max(self._capture_start.x, self._capture_end.x)
        y2 = max(self._capture_start.y, self._capture_end.y)
        w, h = x2 - x1, y2 - y1
        if w < 1 and h < 1:
            return

        painter.save()
        painter.translate(*self._page_origin_view(self._capture_page_index))
        painter.scale(self._zoom, self._zoom)

        # 截图：红色虚线框；翻译：蓝色；格式刷：绿色；裁剪：橙色
        base = {"translate": QColor(31, 95, 191), "format_painter": QColor(40, 150, 80),
                "crop": QColor(230, 120, 20)}.get(self._current_mode, QColor(220, 50, 50))
        pen = QPen(QColor(base.red(), base.green(), base.blue(), 200), 1.5, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(base.red(), base.green(), base.blue(), 25))
        painter.drawRect(QRectF(x1, y1, w, h))
        # 显示尺寸提示
        painter.setPen(QPen(base))
        painter.setFont(QFont("Arial", 9))
        painter.drawText(QRectF(x1, y1 - 15, 200, 15),
                         Qt.AlignmentFlag.AlignLeft,
                         f"{w:.0f} × {h:.0f} pt")
        painter.restore()

    def _calc_angle(self, p: Point, center: QPointF) -> float:
        import math
        return math.degrees(math.atan2(p.y - center.y(), p.x - center.x()))

    # ── 编辑操作 ──
    def delete_selected(self):
        """删除选中对象（可撤销，可跨页）。"""
        items = [it for it in self._selection.selected_items if not it.locked]
        if not items or not self._document:
            return
        from ..core.operators import DeleteContentCommand, CompositeCommand
        cmds = []
        for item in items:
            idx = self._find_page_of(item)
            if idx is not None:
                cmds.append(DeleteContentCommand(self._document.pages[idx], item))
        if not cmds:
            return
        cmd = cmds[0] if len(cmds) == 1 else CompositeCommand(cmds, "删除")
        if self.history is not None:
            self.history.execute(cmd)
        else:
            cmd.execute()
        self._selection.clear_selection()
        self.selection_changed.emit()
        self._page_images_dirty = True
        self._mark_modified()
        self.update_view()

    def copy_selected(self):
        """复制选中的内容项到剪贴板。"""
        items = self._selection.selected_items
        if not items:
            return
        import json
        clip_data = []
        for item in items:
            clip_data.append(item.to_dict())
        clipboard = QApplication.clipboard()
        clipboard.setText(json.dumps(clip_data, ensure_ascii=False, indent=2))

    def cut_selected(self):
        """剪切选中项。"""
        self.copy_selected()
        self.delete_selected()

    def paste_from_clipboard(self):
        """从剪贴板粘贴内容项。"""
        page = self.current_page
        if not page:
            return
        import json
        clipboard = QApplication.clipboard()
        text = clipboard.text()
        if not text:
            return
        try:
            clip_data = json.loads(text)
            if not isinstance(clip_data, list):
                return
            pasted = []
            for data in clip_data:
                item_type = data.get("type", "")
                if item_type == "TextItem":
                    item = TextItem.from_dict(data)
                elif item_type == "ImageItem":
                    item = ImageItem.from_dict(data)
                elif item_type == "ShapeItem":
                    item = ShapeItem.from_dict(data)
                elif item_type == "FormulaItem":
                    item = FormulaItem.from_dict(data)
                else:
                    continue
                # 原文件里的对象平时透明（由背景显示），粘贴出来的副本要设为可见
                if item.opacity < 0.01:
                    item.opacity = 1.0
                # 偏移位置避免重叠
                item.rect = Rect(item.rect.x + 20, item.rect.y + 20,
                                 item.rect.width, item.rect.height)
                pasted.append(item)
            if not pasted:
                return
            from ..core.operators import AddContentCommand, CompositeCommand
            cmds = [AddContentCommand(page, it) for it in pasted]
            cmd = CompositeCommand(cmds, "粘贴")
            if self.history is not None:
                self.history.execute(cmd)
            else:
                cmd.execute()
            self._selection.select_items(pasted)
            self.selection_changed.emit()
            self._page_images_dirty = True
            self._mark_modified()
            self.update_view()
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.debug(f"剪贴板数据无法解析: {e}")

    def select_all(self):
        page = self.current_page
        if page:
            self._selection.select_items([it for it in page.content_items if it.visible])
            self.selection_changed.emit()
            self.update_view()

    def insert_image_at_center(self, image_path: str):
        page = self.current_page
        if not page or not self.image_editor:
            return
        # 放在页面可见区域（裁剪过的页面为裁剪框）的中间
        bx0, by0, bx1, by1 = pgeo.display_box(page)
        pw, ph = bx1 - bx0, by1 - by0
        from ..io_utils.image_io import get_image_size
        iw, ih = get_image_size(image_path)
        scale = min(pw * 0.3 / max(iw, 1), ph * 0.3 / max(ih, 1), 1.0)
        rect = Rect(bx0 + (pw - iw * scale) / 2, by0 + (ph - ih * scale) / 2, iw * scale, ih * scale)
        self.image_editor.add_image(page, image_path, rect)
        self._page_images_dirty = True
        self._mark_modified()
        self.update_view()

    def _start_create_text(self, page_pos, page_idx, page):
        """文本工具：在点击处新建文本框并直接进入编辑（不再插入“文本”占位字）。"""
        if not self.text_editor or not page:
            return
        d = self._text_defaults
        size = float(d["font_size"])
        item = self.text_editor.add_text(page, "", Rect(page_pos.x, page_pos.y, max(120.0, size * 10), size * 1.35),
                                         font_name=d["font_name"], font_size=size,
                                         font_color=tuple(d["font_color"]), bold=bool(d["bold"]),
                                         italic=bool(d["italic"]), alignment=d["alignment"])
        item.underline = bool(d["underline"])
        item.strikethrough = bool(d["strikethrough"])
        item.line_spacing = float(d["line_spacing"])
        self._page_images_dirty = True
        self._mark_modified()
        self.update_view()
        self._start_inline_edit(item, is_new=True)

    def _insert_image(self):
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "插入图片", "", "图片 (*.png *.jpg *.jpeg *.bmp)")
        if path:
            self.insert_image_at_center(path)

    def _start_create_link(self, page_pos, page):
        if not page:
            return
        url, ok = QInputDialog.getText(self, "添加链接", "URL:")
        if ok and url and self.main_window and self.main_window.link_manager:
            self.main_window.link_manager.add_url_link(page, Rect(page_pos.x, page_pos.y, 80, 20), url)
            self._page_images_dirty = True
            self.update_view()

    def _add_measure_point(self, page_pos, page_idx):
        self._measure_points.append(page_pos)
        self._measure_page_index = page_idx
        self.update_view()

    def _edit_text_item(self, item: TextItem):
        new_text, ok = QInputDialog.getMultiLineText(self, "编辑文本", "内容:", item.text)
        if ok and new_text and new_text != item.text:
            self._set_props(item, "编辑文字", text=new_text)
            self.update_view()

    def _mark_modified(self):
        if self._document:
            self._document.modified = True

    # ── 批注工具（高亮 / 下划线 / 删除线 / 注释 / 画笔 / 图形） ──
    def set_annotation_mode(self, mode: Optional[str]):
        """切换到某个批注工具（ANNOT_MODES 里的名字）；传 None 退回选择。"""
        self._annot_drag = None
        if self._inline_editor is not None:
            self._finish_inline_edit()
        if mode in ANNOT_MODES:
            self._current_mode = mode
            if self._selection.selected_items:
                self._selection.clear_selection()
                self.selection_changed.emit()
        elif self._current_mode in ANNOT_MODES:
            self._current_mode = "select"
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update_view()

    def annot_color(self, mode: str) -> tuple:
        return tuple(self.annot_colors.get(mode, (0.9, 0.2, 0.2)))

    def _annot_engine(self):
        from ..core.annotations import AnnotationEngine
        return AnnotationEngine(self._document, self.history if self.history is not None else CommandHistory())

    def _view_to_page(self, view_pos: QPointF, page_idx: int) -> Point:
        """视口坐标 → 指定页面的页面坐标（拖动越过页面边界时仍按起始页计算）。"""
        vx, vy = self._page_origin_view(page_idx)
        return Point((view_pos.x() - vx) / self._zoom, (view_pos.y() - vy) / self._zoom)

    def _annot_press(self, page_pos: Point, page_idx: int, page):
        mode = self._current_mode
        kind = ANNOT_MODES[mode]
        if kind == AnnotationType.NOTE:
            self._place_note(page_pos, page)
            return
        drag = {"mode": mode, "kind": kind, "page": page_idx, "start": page_pos,
                "end": page_pos, "points": [page_pos], "rects": []}
        if kind in TEXT_MARKUP_TYPES:
            drag["chars"] = self._annot_text_chars(page)
        self._annot_drag = drag

    def _annot_move(self, view_pos: QPointF):
        import math
        d = self._annot_drag
        if d is None or not self._document:
            return
        p = self._view_to_page(view_pos, d["page"])
        kind = d["kind"]
        s = d["start"]
        shift = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        if shift and kind in (AnnotationType.RECTANGLE, AnnotationType.ELLIPSE):
            # Shift：正方形 / 正圆
            side = max(abs(p.x - s.x), abs(p.y - s.y))
            p = Point(s.x + (side if p.x >= s.x else -side), s.y + (side if p.y >= s.y else -side))
        elif shift and kind in (AnnotationType.LINE, AnnotationType.ARROW):
            # Shift：按 45° 吸附
            length = math.hypot(p.x - s.x, p.y - s.y)
            ang = round(math.atan2(p.y - s.y, p.x - s.x) / (math.pi / 4)) * (math.pi / 4)
            p = Point(s.x + length * math.cos(ang), s.y + length * math.sin(ang))
        d["end"] = p
        if kind == AnnotationType.FREEHAND:
            last = d["points"][-1]
            if (abs(p.x - last.x) + abs(p.y - last.y)) * self._zoom >= 1.5:
                d["points"].append(p)
        elif kind in TEXT_MARKUP_TYPES:
            d["rects"] = self._markup_line_rects(d)
        self.update()

    def _annot_release(self):
        import math
        d = self._annot_drag
        self._annot_drag = None
        if d is None or not self._document or not (0 <= d["page"] < len(self._document.pages)):
            return
        page = self._document.pages[d["page"]]
        kind = d["kind"]
        color = self.annot_color(d["mode"])
        eng = self._annot_engine()
        s, e = d["start"], d["end"]
        item = None
        if kind in TEXT_MARKUP_TYPES:
            if abs(e.x - s.x) + abs(e.y - s.y) < 2:
                return
            item = eng.add_text_markup(page, kind, self._markup_line_rects(d), color)
            if item is None and self.main_window is not None:
                self.main_window.statusBar().showMessage("这里没有选到文字", 3000)
        elif kind == AnnotationType.FREEHAND:
            pts = list(d["points"])
            if pts[-1] is not e:
                pts.append(e)
            item = eng.add_freehand_page_points(page, pts, color=color, line_width=self.annot_line_width)
        elif kind in (AnnotationType.RECTANGLE, AnnotationType.ELLIPSE):
            if abs(e.x - s.x) < 3 or abs(e.y - s.y) < 3:
                return
            item = eng.add_shape(page, kind, s, e, color=color, line_width=self.annot_line_width)
        elif kind in (AnnotationType.LINE, AnnotationType.ARROW):
            if math.hypot(e.x - s.x, e.y - s.y) < 3:
                return
            item = eng.add_shape(page, kind, s, e, color=color, line_width=self.annot_line_width)
        if item is not None:
            self._page_images_dirty = True
            self._mark_modified()

    def _place_note(self, page_pos: Point, page):
        """注释工具：在点击处放一个便签，并输入内容。"""
        text, ok = QInputDialog.getMultiLineText(self, "添加注释", "注释内容：", "")
        if not ok:
            return
        size = 20.0
        rect = Rect(page_pos.x - size / 2, page_pos.y - size / 2, size, size)
        self._annot_engine().add_note(page, rect, text, color=self.annot_color("annot_note"))
        self._page_images_dirty = True
        self._mark_modified()
        self.update_view()

    def edit_annotation_text(self, item: AnnotationItem):
        """编辑批注的说明文字（便签的内容，或高亮等附带的说明）。可撤销。"""
        label = "注释内容：" if item.annotation_type == AnnotationType.NOTE else "批注说明："
        text, ok = QInputDialog.getMultiLineText(self, "批注内容", label, item.note_text or "")
        if ok and text != (item.note_text or ""):
            self._set_props(item, "编辑批注内容", note_text=text)
            self.update_view()

    def selected_annotations(self) -> List[AnnotationItem]:
        return [it for it in self._selection.selected_items if isinstance(it, AnnotationItem)]

    def delete_annotations(self, scope: str = "selected") -> int:
        """删除批注。scope: selected（选中的）/ page（当前页全部）/ all（全部页面）。可撤销。"""
        if not self._document:
            return 0
        targets = []
        if scope == "selected":
            for it in self.selected_annotations():
                if it.locked:
                    continue
                idx = self._find_page_of(it)
                if idx is not None:
                    targets.append((self._document.pages[idx], it))
        else:
            pages = [self.current_page] if scope == "page" else list(self._document.pages)
            for page in pages:
                if page is None:
                    continue
                targets.extend((page, it) for it in page.content_items
                               if isinstance(it, AnnotationItem) and not it.locked)
        n = self._annot_engine().delete_annotations(targets)
        if n:
            removed = {id(it) for _, it in targets}
            keep = [it for it in self._selection.selected_items if id(it) not in removed]
            if keep:
                self._selection.select_items(keep)
            else:
                self._selection.clear_selection()
            self.selection_changed.emit()
            self._page_images_dirty = True
            self._mark_modified()
            self.update_view()
        return n

    def apply_annotation_style(self, **props) -> int:
        """把颜色 / 线宽应用到选中的批注上（一步撤销）。返回改动的条数。"""
        items = [it for it in self.selected_annotations() if not it.locked]
        if "line_width" in props:
            items = [it for it in items if it.annotation_type in _ANNOT_WIDTH_TYPES]
        n = self._annot_engine().set_props(items, "批注样式", **props)
        if n:
            self._page_images_dirty = True
            self._mark_modified()
            self.selection_changed.emit()
            self.update_view()
        return n

    def _annot_text_chars(self, page) -> list:
        """页面文字的字符框，按阅读顺序：[(行号, x0, y0, x1, y1, 字符), ...]。
        用原 PDF 的文字层（已抹掉改过的原文），再补上新加 / 改过的文字。"""
        from ..core.fitz_saver import page_for_display
        from ..core import edit_tracking as et
        chars = []
        line_no = 0
        fpage = page_for_display(page)
        if fpage is not None:
            try:
                raw = page_text_dict(fpage, raw=True)
            except Exception:
                logger.debug("读取文字层失败", exc_info=True)
                raw = {}
            for block in raw.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        for ch in span.get("chars", []):
                            x0, y0, x1, y1 = ch.get("bbox", (0, 0, 0, 0))
                            if x1 - x0 <= 0 or y1 - y0 <= 0:
                                continue
                            chars.append((line_no, x0, y0, x1, y1, ch.get("c", "")))
                    line_no += 1
        for it in page.content_items:
            if not (isinstance(it, TextItem) and it.visible and it.text and not it.rotation):
                continue
            if et.is_original(it) and not et.is_dirty(it):
                continue
            lines = it.text.split("\n")
            longest = max(len(ln) for ln in lines) or 1
            cw = it.rect.width / longest
            lh = it.rect.height / max(1, len(lines))
            for i, ln in enumerate(lines):
                y0 = it.rect.y + i * lh
                for j, c in enumerate(ln):
                    x0 = it.rect.x + j * cw
                    chars.append((line_no, x0, y0, x0 + cw, y0 + lh, c))
                line_no += 1
        return chars

    @staticmethod
    def _markup_line_rects(drag: dict) -> List[Rect]:
        """把拖动范围换成每一行文字的矩形。

        起点和终点都落在文字行上时，像选文字一样从起点的字选到终点的字（可跨行）；
        否则选中拖出的框里的字；一个字也没有时，直接用拖出的框。"""
        chars = drag.get("chars") or []
        s, e = drag["start"], drag["end"]

        def hit(p):
            best, best_d = None, 1e9
            for i, c in enumerate(chars):
                if c[2] <= p.y <= c[4]:
                    dist = 0.0 if c[1] <= p.x <= c[3] else min(abs(p.x - c[1]), abs(p.x - c[3]))
                    if dist < best_d:
                        best, best_d = i, dist
                        if dist == 0.0:
                            break
            # 拖到行尾以外、行首左侧的空白里，仍算这一行的末字 / 首字
            return best if best_d <= 200 else None

        selected = []
        si, ei = hit(s), hit(e)
        if si is not None and ei is not None:
            if si > ei:
                si, ei, s, e = ei, si, e, s
            if si < ei:
                c = chars[si]
                if s.x > (c[1] + c[3]) / 2 and c[0] == chars[si + 1][0]:
                    si += 1
                c = chars[ei]
                if e.x < (c[1] + c[3]) / 2 and c[0] == chars[ei - 1][0]:
                    ei -= 1
            selected = chars[si:ei + 1]
        else:
            x0, x1 = sorted((s.x, e.x))
            y0, y1 = sorted((s.y, e.y))
            selected = [c for c in chars
                        if x0 <= (c[1] + c[3]) / 2 <= x1 and y0 <= (c[2] + c[4]) / 2 <= y1]

        rects: List[Rect] = []
        if selected:
            groups: Dict[int, list] = {}
            order = []
            for c in selected:
                if c[0] not in groups:
                    groups[c[0]] = []
                    order.append(c[0])
                groups[c[0]].append(c)
            for ln in order:
                g = groups[ln]
                # 去掉行首行尾的空格
                while g and not g[0][5].strip():
                    g = g[1:]
                while g and not g[-1][5].strip():
                    g = g[:-1]
                if not g:
                    continue
                x0 = min(c[1] for c in g)
                y0 = min(c[2] for c in g)
                x1 = max(c[3] for c in g)
                y1 = max(c[4] for c in g)
                rects.append(Rect(x0, y0, x1 - x0, y1 - y0))
        if not rects:
            x0, x1 = sorted((s.x, e.x))
            y0, y1 = sorted((s.y, e.y))
            if x1 - x0 >= 3 and y1 - y0 >= 3:
                rects.append(Rect(x0, y0, x1 - x0, y1 - y0))
        return rects

    def _draw_annot_preview(self, painter: QPainter):
        """拖动批注工具时的实时预览。"""
        d = self._annot_drag
        if d is None or not self._document or not (0 <= d["page"] < len(self._document.pages)):
            return
        from PyQt6.QtGui import QPolygonF
        from ..rendering.page_renderer import draw_arrow_head
        idx = d["page"]
        painter.save()
        painter.translate(*self._page_origin_view(idx))
        painter.scale(self._zoom, self._zoom)
        color = QColor.fromRgbF(*[max(0.0, min(1.0, float(c))) for c in self.annot_color(d["mode"])])
        kind = d["kind"]
        s, e = d["start"], d["end"]
        lw = max(0.5, float(self.annot_line_width))
        pen = QPen(QBrush(color), lw, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                   Qt.PenJoinStyle.RoundJoin)
        if kind in TEXT_MARKUP_TYPES:
            for r in d.get("rects") or []:
                if kind == AnnotationType.HIGHLIGHT:
                    fill = QColor(color)
                    fill.setAlphaF(0.45)
                    painter.fillRect(QRectF(r.x, r.y, r.width, r.height), fill)
                else:
                    t = max(0.6, r.height / 14.0)
                    painter.setPen(QPen(QBrush(color), t))
                    y = r.y + r.height - t if kind == AnnotationType.UNDERLINE else r.y + r.height * 0.55
                    painter.drawLine(QPointF(r.x, y), QPointF(r.x + r.width, y))
        elif kind == AnnotationType.FREEHAND:
            painter.setPen(pen)
            pts = [QPointF(p.x, p.y) for p in d["points"]] + [QPointF(e.x, e.y)]
            painter.drawPolyline(QPolygonF(pts))
        elif kind in (AnnotationType.RECTANGLE, AnnotationType.ELLIPSE):
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            r = QRectF(min(s.x, e.x), min(s.y, e.y), abs(e.x - s.x), abs(e.y - s.y))
            if kind == AnnotationType.RECTANGLE:
                painter.drawRect(r)
            else:
                painter.drawEllipse(r)
        elif kind in (AnnotationType.LINE, AnnotationType.ARROW):
            painter.setPen(pen)
            p0, p1 = QPointF(s.x, s.y), QPointF(e.x, e.y)
            painter.drawLine(p0, p1)
            if kind == AnnotationType.ARROW:
                draw_arrow_head(painter, p0, p1, max(6.0, lw * 4))
        painter.restore()

    # ── 签名 / 表单：放置 ──
    def set_place_mode(self, mode: Optional[str], sign_png: Optional[bytes] = None):
        """进入放置模式：放手写签名（SIGN_PLACE_MODE）或新表单域（FORM_TOOL_MODES）；None 回到选择。"""
        self._place_drag = None
        self._sign_hover = None
        if self._inline_editor is not None or self._fill_editor is not None:
            self._finish_inline_edit()
        if mode in PLACE_MODES:
            if mode == SIGN_PLACE_MODE:
                img = QImage()
                if not sign_png or not img.loadFromData(sign_png) or img.isNull():
                    return False
                self._sign_png = sign_png
                self._sign_image = img
            self._current_mode = mode
            if self._selection.selected_items:
                self._selection.clear_selection()
                self.selection_changed.emit()
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            if self._current_mode in PLACE_MODES:
                self._current_mode = "select"
            self._sign_png = None
            self._sign_image = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update_view()
        return True

    def _form_editor(self):
        from ..core.form_editor import FormEditor
        return FormEditor(self._document, self.history if self.history is not None else CommandHistory())

    def _place_rect(self, drag: dict, mode: str) -> Optional[Rect]:
        """拖出的框（太小就当单击）→ 要放的外框（页面坐标）。"""
        from ..core import form_data
        s, e = drag["start"], drag["end"]
        moved = abs(e.x - s.x) * self._zoom >= 4 or abs(e.y - s.y) * self._zoom >= 4
        box = (s.x, s.y, e.x, e.y) if moved else None
        if mode == SIGN_PLACE_MODE:
            from ..core.signature_store import place_rect
            img = self._sign_image
            if img is None or img.isNull():
                return None
            x, y, w, h = place_rect(img.width(), img.height(), s.x, s.y, box)
        else:
            x, y, w, h = form_data.default_rect(FORM_TOOL_MODES[mode], s.x, s.y, box)
        return Rect(x, y, w, h)

    def _finish_place(self):
        d = self._place_drag
        self._place_drag = None
        mode = self._current_mode
        if d is None or mode not in PLACE_MODES or not self._document \
                or not (0 <= d["page"] < len(self._document.pages)):
            return
        page = self._document.pages[d["page"]]
        rect = self._place_rect(d, mode)
        if rect is None:
            return
        item = None
        if mode == SIGN_PLACE_MODE:
            if self.image_editor is None or not self._sign_png:
                return
            # 手写签名作为一张透明背景图片放到页面上（可移动、缩放，保存时写进页面内容）
            item = self.image_editor.add_image(page, self._sign_png, rect, keep_aspect_ratio=True)
            item.name = "签名"
            item.custom_data = dict(item.custom_data or {}, signature=True)
            msg = "已放置签名，可拖动调整位置和大小"
        else:
            ftype = FORM_TOOL_MODES[mode]
            item = self._form_editor().add_form_field(page, ftype, rect)
            msg = f"已添加{item.name}“{item.field_name}”，可在右侧属性里改名称、选项"
        self._page_images_dirty = True
        self._mark_modified()
        self.set_place_mode(None)
        if item is not None:
            self._selection.select(item, add_to_selection=False)
            self.selection_changed.emit()
        if self.main_window is not None:
            self.main_window.statusBar().showMessage(msg, 5000)
        self.place_finished.emit()

    def _draw_place_preview(self, painter: QPainter):
        """放签名 / 表单域时的预览：拖动中的框，或跟着鼠标的签名虚影。"""
        mode = self._current_mode
        if mode not in PLACE_MODES or not self._document:
            return
        if self._place_drag is not None:
            idx = self._place_drag["page"]
            rect = self._place_rect(self._place_drag, mode)
        elif mode == SIGN_PLACE_MODE and self._sign_hover is not None:
            idx, pos = self._sign_hover
            rect = self._place_rect({"start": pos, "end": pos}, mode)
        else:
            return
        if rect is None or not (0 <= idx < len(self._document.pages)):
            return
        painter.save()
        painter.translate(*self._page_origin_view(idx))
        painter.scale(self._zoom, self._zoom)
        r = QRectF(rect.x, rect.y, rect.width, rect.height)
        if mode == SIGN_PLACE_MODE and self._sign_image is not None:
            painter.setOpacity(0.6)
            painter.drawImage(r, self._sign_image)
            painter.setOpacity(1.0)
        pen = QPen(QColor(0, 120, 215), 1.2 / self._zoom, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(0, 120, 215, 20) if mode != SIGN_PLACE_MODE else Qt.BrushStyle.NoBrush)
        painter.drawRect(r)
        painter.restore()

    # ── 表单：填写 ──
    def set_form_design(self, on: bool):
        """编辑表单域（设计）开关。打开时表单域可以选中、移动、改属性；关闭时单击即填写。"""
        self.form_design = bool(on)
        if not on:
            keep = [it for it in self._selection.selected_items if not isinstance(it, FormFieldItem)]
            if len(keep) != len(self._selection.selected_items):
                if keep:
                    self._selection.select_items(keep)
                else:
                    self._selection.clear_selection()
                self.selection_changed.emit()
        self.update_view()

    def _after_form_change(self):
        self._page_images_dirty = True
        self._mark_modified()
        self.update_view()

    def fill_field(self, item: FormFieldItem, page_idx: int):
        """单击表单域：文本框打开输入框，复选框 / 单选按钮切换，下拉列表弹出选项。"""
        status = self.main_window.statusBar() if self.main_window is not None else None
        if item.read_only:
            if status is not None:
                status.showMessage("这个表单域是只读的，不能填写", 3000)
            return
        ftype = item.field_type
        if ftype in ("checkbox", "radio"):
            if self._form_editor().toggle(item):
                self._after_form_change()
        elif ftype == "text":
            self._start_fill_edit(item, page_idx)
        elif ftype in ("combobox", "listbox"):
            self._show_choice_menu(item, page_idx)
        elif status is not None:
            if ftype == "signature":
                status.showMessage("这是数字签名域（需要证书），本软件不做数字签名；"
                                   "可以用“签名”在这里放一个手写签名", 6000)
            else:
                status.showMessage("按钮类表单域不能在这里使用", 3000)

    def _field_view_rect(self, item: FormFieldItem, page_idx: int) -> QRectF:
        vx, vy = self._page_origin_view(page_idx)
        r = item.rect
        return QRectF(vx + r.x * self._zoom, vy + r.y * self._zoom,
                      r.width * self._zoom, r.height * self._zoom)

    def _start_fill_edit(self, item: FormFieldItem, page_idx: int):
        self._close_fill_editor()
        self._ensure_visible(item, page_idx)
        vr = self._field_view_rect(item, page_idx)
        size_pt = float(item.font_size or 0) or max(6.0, min(12.0, item.rect.height * 0.62))
        font = QFont()
        font.setPixelSize(max(8, int(round(size_pt * self._zoom))))
        value = "" if item.default_value is None else str(item.default_value)
        if item.multiline:
            editor = FieldTextEdit(self)
            editor.setPlainText(value)
            editor.committed.connect(lambda: self._commit_fill(False))
            editor.cancelled.connect(self._close_fill_editor)
            editor.resize(max(40, int(vr.width())), max(24, int(vr.height())))
        else:
            editor = FieldLineEdit(self)
            editor.setText(value)
            editor.committed.connect(self._commit_fill)
            editor.cancelled.connect(self._close_fill_editor)
            editor.setGeometry(int(vr.x()), int(vr.y()), max(40, int(vr.width())), max(18, int(vr.height())))
        editor.setFont(font)
        editor.setStyleSheet("border:1px solid #2b79d8;background:rgba(255,255,255,0.98);padding:0 2px;")
        editor.move(int(vr.x()), int(vr.y()))
        self._fill_editor = editor
        self._fill_item = item
        editor.show()
        editor.setFocus()
        if isinstance(editor, FieldLineEdit):
            editor.selectAll()
        if self.main_window is not None:
            name = item.field_name or "文本框"
            self.main_window.statusBar().showMessage(
                f"填写“{name}”：Enter 确认，Tab 跳到下一个，Esc 取消", 5000)

    def _ensure_visible(self, item: FormFieldItem, page_idx: int):
        vr = self._field_view_rect(item, page_idx)
        if vr.top() < 0 or vr.bottom() > self._view_h():
            self._scroll_y += vr.top() - self._view_h() / 3
            self.update_view()

    def _close_fill_editor(self):
        editor = self._fill_editor
        self._fill_editor = None
        self._fill_item = None
        if editor is not None:
            editor.hide()
            editor.deleteLater()
            self.setFocus()

    def _commit_fill(self, go_next: bool = False):
        editor, item = self._fill_editor, self._fill_item
        if editor is None or item is None:
            return
        text = editor.toPlainText() if isinstance(editor, FieldTextEdit) else editor.text()
        self._close_fill_editor()
        if self._document is not None and self._form_editor().fill(item, text):
            self._after_form_change()
        if go_next:
            nxt = self._next_field(item)
            if nxt is not None:
                QTimer.singleShot(0, lambda: self.fill_field(*nxt))

    def _next_field(self, item: FormFieldItem):
        """按页面顺序（从上到下、从左到右）找下一个可以填写的文本 / 选择类表单域。"""
        if not self._document:
            return None
        order = []
        for pi, page in enumerate(self._document.pages):
            fields = [it for it in page.content_items if isinstance(it, FormFieldItem)
                      and it.visible and not it.read_only
                      and it.field_type in ("text", "combobox", "listbox", "checkbox", "radio")]
            fields.sort(key=lambda f: (round(f.rect.y / 4), f.rect.x))
            order.extend((f, pi) for f in fields)
        for i, (f, _pi) in enumerate(order):
            if f is item:
                for f2, pi2 in order[i + 1:]:
                    if f2.field_type in ("text", "combobox", "listbox"):
                        return f2, pi2
                return None
        return None

    def _show_choice_menu(self, item: FormFieldItem, page_idx: int):
        options = list(item.options or [])
        menu = QMenu(self)
        current = "" if item.default_value is None else str(item.default_value)
        if not options:
            act = menu.addAction("（没有选项，请在“编辑表单域”里添加）")
            act.setEnabled(False)
        for opt in options:
            act = menu.addAction(opt)
            act.setCheckable(True)
            act.setChecked(opt == current)
            act.setData(opt)
        if current:
            menu.addSeparator()
            act = menu.addAction("清空")
            act.setData("")
        vr = self._field_view_rect(item, page_idx)
        menu.setMinimumWidth(max(80, int(vr.width())))
        chosen = menu.exec(self.mapToGlobal(QPointF(vr.left(), vr.bottom()).toPoint()))
        if chosen is None or chosen.data() is None:
            return
        if self._form_editor().fill(item, str(chosen.data())):
            self._after_form_change()
