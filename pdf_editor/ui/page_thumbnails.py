"""
页面缩略图面板（类似 WPS / Office 左侧“页面”栏）：
- 单击跳转，当前页高亮
- Ctrl / Shift 多选
- 拖动调整页面顺序
- 右键菜单：插入空白页、复制、删除、旋转、提取为新 PDF
- 缩略图有焦点时按 Delete 删除所选页面
"""

import logging
from typing import Optional, Dict, List

import time

from PyQt6.QtCore import pyqtSignal, Qt, QSize, QTimer
from PyQt6.QtGui import QPixmap, QIcon, QColor, QPainter
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QListWidget, QListWidgetItem,
    QAbstractItemView, QMenu,
)

from ..core.document import Document
from ..rendering.page_renderer import PageRenderer

logger = logging.getLogger(__name__)


def _menu_action(menu, text, slot):
    """在菜单里加一项并连接槽函数（兼容各版本 PyQt6）。"""
    act = menu.addAction(text)
    act.triggered.connect(lambda _checked=False: slot())
    return act

# 缩略图宽度（像素）
THUMB_WIDTH = 140
# 缩略图高度根据页面比例自动计算，最大不超过 200
MAX_THUMB_HEIGHT = 200


class _ThumbList(QListWidget):
    """支持拖动排序的列表；放下时通知外部，由外部用可撤销命令真正移动页面。"""

    page_dropped = pyqtSignal(int, int)  # from_index, to_index

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def dropEvent(self, event):
        src = self.currentRow()
        target_item = self.itemAt(event.position().toPoint())
        dst = self.row(target_item) if target_item is not None else self.count() - 1
        # 不让 Qt 自己挪动列表项，交给文档模型处理后再整体刷新
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()
        if src >= 0 and dst >= 0 and src != dst:
            self.page_dropped.emit(src, dst)


class PageThumbnailsWidget(QWidget):
    """页面缩略图列表，显示在可停靠侧边栏中。"""

    # 用户点击某一页时发射，参数为页面索引（从0开始）
    page_selected = pyqtSignal(int)
    # 右键菜单 / 拖动发出的页面操作请求，由主窗口执行（便于撤销和刷新画布）
    # 操作名: insert_before / insert_after / duplicate / delete / rotate_left / rotate_right / extract / move
    page_action_requested = pyqtSignal(str, list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._document: Optional[Document] = None
        self._renderer: Optional[PageRenderer] = None
        self._current_index: int = -1
        # 缩略图缓存 page_index -> QPixmap
        self._thumb_cache: Dict[int, QPixmap] = {}
        # 只渲染滚动到眼前的缩略图：打开几百页的文件也不用先把每页都画一遍
        self._fill_timer = QTimer(self)
        self._fill_timer.setSingleShot(True)
        self._fill_timer.setInterval(15)
        self._fill_timer.timeout.connect(self._fill_visible)
        self._needs_layout = False

        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._list = _ThumbList()
        self._list.setViewMode(QListWidget.ViewMode.IconMode)
        self._list.setFlow(QListWidget.Flow.TopToBottom)
        self._list.setWrapping(False)
        self._list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._list.setUniformItemSizes(False)
        self._list.setSpacing(6)
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setIconSize(QSize(THUMB_WIDTH, MAX_THUMB_HEIGHT))
        self._list.setStyleSheet(
            "QListWidget{background:#f3f3f3;border:none;}"
            "QListWidget::item{color:#555;padding:4px;border:2px solid transparent;border-radius:3px;}"
            "QListWidget::item:selected{background:#dbe8f8;border-color:#2b79d8;color:#1d4f91;}"
        )
        self._list.itemClicked.connect(self._on_item_clicked)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._show_menu)
        self._list.page_dropped.connect(lambda a, b: self.page_action_requested.emit("move", [a, b]))
        self._list.verticalScrollBar().valueChanged.connect(lambda _v: self._fill_timer.start())

        layout.addWidget(self._list)

    def showEvent(self, event):
        super().showEvent(event)
        self._fill_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fill_timer.start()

    # ------------------------------------------------------------------
    def set_document(self, document: Optional[Document], renderer: Optional[PageRenderer]):
        """设置要显示的文档和渲染器。"""
        self._document = document
        self._renderer = renderer
        self._current_index = -1
        self._thumb_cache.clear()
        self._rebuild_list()

    def refresh(self):
        """刷新缩略图列表（当页面增删或内容改变时调用）。"""
        self._thumb_cache.clear()
        self._rebuild_list()
        if 0 <= self._current_index < self._list.count():
            self._list.setCurrentRow(self._current_index)

    def refresh_page(self, index: int):
        """只刷新一页的缩略图（编辑内容后调用）。看不到的那页等滚动到时再画。"""
        self._thumb_cache.pop(index, None)
        if 0 <= index < self._list.count() and self._item_in_view(self._list.item(index)):
            pix = self._get_thumbnail(index)
            if pix:
                self._list.item(index).setIcon(QIcon(pix))

    def set_current_page(self, index: int):
        """高亮指定页（由主窗口同步）。"""
        if index == self._current_index:
            return
        self._current_index = index
        if 0 <= index < self._list.count():
            self._list.setCurrentRow(index)
            self._list.scrollToItem(self._list.item(index))

    def has_focus(self) -> bool:
        return self._list.hasFocus()

    def delete_selected_pages(self):
        """主窗口的“删除”(Del) 在缩略图有焦点时调用。"""
        self._request("delete")

    def selected_indices(self) -> List[int]:
        rows = sorted({self._list.row(it) for it in self._list.selectedItems()})
        if not rows and self._current_index >= 0:
            rows = [self._current_index]
        return rows

    # ------------------------------------------------------------------
    # 右键菜单
    # ------------------------------------------------------------------
    def _request(self, action: str):
        rows = self.selected_indices()
        if rows:
            self.page_action_requested.emit(action, rows)

    def _show_menu(self, pos):
        if not self._document:
            return
        item = self._list.itemAt(pos)
        if item is not None and not item.isSelected():
            self._list.clearSelection()
            item.setSelected(True)
            self._list.setCurrentItem(item)
        rows = self.selected_indices()
        many = len(rows) > 1
        menu = QMenu(self)
        _menu_action(menu, "在前面插入空白页", lambda: self._request("insert_before"))
        _menu_action(menu, "在后面插入空白页", lambda: self._request("insert_after"))
        _menu_action(menu, "复制页面", lambda: self._request("duplicate"))
        menu.addSeparator()
        _menu_action(menu, "向左旋转 90°", lambda: self._request("rotate_left"))
        _menu_action(menu, "向右旋转 90°", lambda: self._request("rotate_right"))
        menu.addSeparator()
        _menu_action(menu, "提取为新 PDF...", lambda: self._request("extract"))
        menu.addSeparator()
        del_act = _menu_action(menu, f"删除所选 {len(rows)} 页" if many else "删除页面",
                               lambda: self._request("delete"))
        del_act.setEnabled(len(rows) < len(self._document.pages))
        menu.exec(self._list.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------
    # 内部列表构建
    # ------------------------------------------------------------------
    def _rebuild_list(self):
        """根据文档重新创建缩略图项。"""
        self._list.clear()
        if not self._document or not self._renderer:
            return
        # 先放同样大小的白色占位图，真正的缩略图滚动到眼前时再渲染
        placeholders: Dict[tuple, QIcon] = {}
        dpr = max(1.0, float(self._list.devicePixelRatioF()))
        for i, page in enumerate(self._document.pages):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, i)
            item.setText(str(i + 1))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            size = self._thumb_size(page)
            icon = placeholders.get(size)
            if icon is None:
                icon = placeholders[size] = QIcon(self._placeholder(size, dpr))
            item.setIcon(icon)
            self._list.addItem(item)
        self._needs_layout = True
        self._fill_timer.start()

    def _thumb_size(self, page) -> tuple:
        """缩略图大小（逻辑像素），与 _get_thumbnail 渲染出来的一致。"""
        try:
            from ..core.page_geometry import display_box, box_size
            page_w, page_h = box_size(display_box(page))
            if self._renderer.extra_rotation(page) in (90, 270):
                page_w, page_h = page_h, page_w
        except Exception:
            page_w, page_h = 595.0, 842.0
        zoom = min(THUMB_WIDTH / max(page_w, 1), MAX_THUMB_HEIGHT / max(page_h, 1))
        return (max(1, int(page_w * zoom)), max(1, int(page_h * zoom)))

    @staticmethod
    def _placeholder(size: tuple, dpr: float) -> QPixmap:
        pix = QPixmap(max(1, int(size[0] * dpr)), max(1, int(size[1] * dpr)))
        pix.fill(QColor(255, 255, 255))
        p = QPainter(pix)
        p.setPen(QColor(220, 220, 220))
        p.drawRect(0, 0, pix.width() - 1, pix.height() - 1)
        p.end()
        pix.setDevicePixelRatio(dpr)
        return pix

    def _item_in_view(self, item, margin: int = 0) -> bool:
        vp = self._list.viewport().rect().adjusted(0, -margin, 0, margin)
        return self._list.visualItemRect(item).intersects(vp)

    def _fill_visible(self):
        """给看得到的（和上下各一屏内的）缩略图换上真正的页面图。每次最多占用约 40 毫秒。"""
        if not self._document or not self._renderer or not self.isVisible():
            return
        if self._needs_layout:
            self._needs_layout = False
            self._list.doItemsLayout()
        margin = self._list.viewport().height()
        deadline = time.perf_counter() + 0.04
        pending = False
        for row in range(self._list.count()):
            if row in self._thumb_cache:
                continue
            item = self._list.item(row)
            if not self._item_in_view(item, margin):
                continue
            if time.perf_counter() > deadline:
                pending = True
                break
            pix = self._get_thumbnail(row)
            if pix:
                item.setIcon(QIcon(pix))
        if pending:
            self._fill_timer.start()

    def _get_thumbnail(self, page_index: int) -> Optional[QPixmap]:
        """获取指定页的缩略图，利用缓存。"""
        if page_index in self._thumb_cache:
            return self._thumb_cache[page_index]
        if not self._document or not self._renderer:
            return None
        # 延时刷新可能在文档换掉 / 删页之后才触发，列表还没重建
        if not 0 <= page_index < len(self._document.pages):
            return None
        page = self._document.pages[page_index]
        try:
            from ..core.page_geometry import display_box, box_size
            page_w, page_h = box_size(display_box(page))
            if self._renderer.extra_rotation(page) in (90, 270):
                page_w, page_h = page_h, page_w
            zoom = min(THUMB_WIDTH / max(page_w, 1), MAX_THUMB_HEIGHT / max(page_h, 1))
            # 缩略图和画布使用同一渲染器：空白页、编辑后的内容、旋转都能正确显示。
            # 渲染会改写 page._render_size，画完后恢复，避免影响画布排版。
            saved_size = getattr(page, "_render_size", None)
            saved_origin = getattr(page, "_render_origin", None)
            dpr = max(1.0, float(self._list.devicePixelRatioF()))
            img = self._renderer.render_page(page, zoom * dpr, mode="preview")
            if saved_size is not None:
                page._render_size = saved_size
            if saved_origin is not None:
                page._render_origin = saved_origin
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(dpr)
            self._thumb_cache[page_index] = pix
            return pix
        except Exception as e:
            logger.error("生成缩略图失败 (页 %d): %s", page_index, e)
            return None

    def _on_item_clicked(self, item: QListWidgetItem):
        if len(self._list.selectedItems()) > 1:
            return  # 多选时不跳转，方便批量操作
        index = self._list.row(item)
        if index >= 0:
            self._current_index = index
            self.page_selected.emit(index)
