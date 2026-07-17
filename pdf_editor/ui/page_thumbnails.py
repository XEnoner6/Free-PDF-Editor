"""
页面缩略图面板：以缩略图形式展示文档所有页面，支持点击跳转，
当前页面高亮，并响应文档变化。
"""

import logging
from typing import Optional, Dict

from PyQt6.QtCore import pyqtSignal, Qt, QSize
from PyQt6.QtGui import QPixmap, QIcon, QColor, QPainter
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QListWidget, QListWidgetItem,
    QAbstractItemView, QApplication,
)

from ..core.document import Document
from ..rendering.page_renderer import PageRenderer

logger = logging.getLogger(__name__)

# 缩略图宽度（像素）
THUMB_WIDTH = 140
# 缩略图高度根据页面比例自动计算，最大不超过 200
MAX_THUMB_HEIGHT = 200


class PageThumbnailsWidget(QWidget):
    """
    页面缩略图列表，显示在可停靠侧边栏中。
    """

    # 用户点击某一页时发射，参数为页面索引（从0开始）
    page_selected = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._document: Optional[Document] = None
        self._renderer: Optional[PageRenderer] = None
        self._current_index: int = -1
        # 缩略图缓存 page_index -> QPixmap
        self._thumb_cache: Dict[int, QPixmap] = {}

        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._list = QListWidget()
        self._list.setViewMode(QListWidget.ViewMode.ListMode)
        self._list.setMovement(QListWidget.Movement.Static)
        self._list.setResizeMode(QListWidget.ResizeMode.Fixed)
        self._list.setUniformItemSizes(False)
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setIconSize(QSize(THUMB_WIDTH, 100))  # 初始图标大小，实际会调整
        self._list.itemClicked.connect(self._on_item_clicked)

        layout.addWidget(self._list)

    def set_document(self, document: Document, renderer: PageRenderer):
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
        # 重新高亮当前页
        if 0 <= self._current_index < self._list.count():
            self._list.setCurrentRow(self._current_index)

    def set_current_page(self, index: int):
        """高亮指定页（由主窗口同步）。"""
        if index == self._current_index:
            return
        self._current_index = index
        if 0 <= index < self._list.count():
            self._list.setCurrentRow(index)

    # ------------------------------------------------------------------
    # 内部列表构建
    # ------------------------------------------------------------------
    def _rebuild_list(self):
        """根据文档重新创建缩略图项。"""
        self._list.clear()
        if not self._document or not self._renderer:
            return

        for i, page in enumerate(self._document.pages):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, i)
            # 占位文本
            item.setText(f"第 {i+1} 页")
            # 异步生成缩略图（这里采用同步+processEvents 简单处理）
            thumb = self._get_thumbnail(i)
            if thumb:
                item.setIcon(QIcon(thumb))
            self._list.addItem(item)

        # 更新图标大小以适应实际缩略图尺寸（取第一页大小）
        if self._list.count() > 0:
            first_pix = self._get_thumbnail(0)
            if first_pix:
                self._list.setIconSize(first_pix.size())

    def _get_thumbnail(self, page_index: int) -> Optional[QPixmap]:
        """获取指定页的缩略图，利用缓存。"""
        if page_index in self._thumb_cache:
            return self._thumb_cache[page_index]

        if not self._document or not self._renderer:
            return None

        page = self._document.pages[page_index]
        try:
            # 缩略图缩放因子: 宽度固定为 THUMB_WIDTH
            media_box = page.media_box or (0, 0, 595.28, 841.89)
            page_width = media_box[2] - media_box[0]
            zoom = THUMB_WIDTH / page_width if page_width > 0 else 0.15
            # 使用 PageRenderer 渲染页面
            # 注意：render_page 需要一个 fitz.Page，这里假设 PageRenderer 能够处理
            # 由于 PageRenderer 依赖 fitz_page，如果文档是从 PDF 加载的，页面上会存储 _fitz_page
            # 若没有，则创建空白占位图
            from PyQt6.QtGui import QImage
            fitz_page = getattr(page, '_fitz_page', None)
            if fitz_page is None:
                # 生成一个纯色占位图
                img = QImage(int(page_width * zoom), int((media_box[3]-media_box[1])*zoom),
                             QImage.Format.Format_ARGB32)
                img.fill(Qt.GlobalColor.white)
                pix = QPixmap.fromImage(img)
            else:
                img = self._renderer.render_page(page, zoom, mode="preview")
                pix = QPixmap.fromImage(img)

            self._thumb_cache[page_index] = pix
            return pix
        except Exception as e:
            logger.error("生成缩略图失败 (页 %d): %s", page_index, e)
            return None

    def _on_item_clicked(self, item: QListWidgetItem):
        index = item.data(Qt.ItemDataRole.UserRole)
        if index is not None:
            self.page_selected.emit(index)