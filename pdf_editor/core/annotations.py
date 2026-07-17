"""
注释引擎：管理高亮、下划线、删除线、便签和自由画笔等批注的添加与编辑。
所有操作通过命令模式记录到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import logging
from typing import List, Optional, Tuple

from .content_items import (
    ContentItem,
    AnnotationItem,
    AnnotationType,
)
from .page import Page
from .operators import (
    Command,
    AddContentCommand,
    DeleteContentCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)


class AnnotationEngine:
    """
    封装注释的创建与修改逻辑。
    注释是覆盖在页面内容之上的标记层，不影响原始文本/图形。
    """

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 添加注释
    # ------------------------------------------------------------------
    def add_annotation(
        self,
        page: Page,
        ann_type: AnnotationType,
        rect: Rect,
        color: Tuple[float, float, float] = (1, 1, 0),  # 默认黄色高亮
        note_text: str = "",
        freehand_points: Optional[List[Point]] = None,
        opacity: float = 0.5,  # 注释默认半透明
    ) -> AnnotationItem:
        """
        在指定页面添加一个注释。

        Args:
            page: 目标页面。
            ann_type: 注释类型（高亮、下划线等）。
            rect: 注释覆盖区域（对于便签，表示图标位置和初始尺寸）。
            color: 注释颜色（RGB 0~1）。
            note_text: 便签文本，仅对 NOTE 类型有意义。
            freehand_points: 自由画笔路径点，仅对 FREEHAND 类型。
            opacity: 不透明度。

        Returns:
            创建的 AnnotationItem。
        """
        item = AnnotationItem(
            annotation_type=ann_type,
            rect=rect,
            color=color,
            note_text=note_text,
            freehand_points=freehand_points if freehand_points else [],
            opacity=opacity,
        )
        cmd = AddContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"添加注释 {ann_type.value} 到页面")
        return item

    def add_highlight(
        self,
        page: Page,
        rect: Rect,
        color: Tuple[float, float, float] = (1, 1, 0),
    ) -> AnnotationItem:
        """快捷方法：添加高亮注释。"""
        return self.add_annotation(page, AnnotationType.HIGHLIGHT, rect, color=color)

    def add_underline(
        self,
        page: Page,
        rect: Rect,
        color: Tuple[float, float, float] = (0, 0, 1),
    ) -> AnnotationItem:
        """快捷方法：添加下划线注释。"""
        return self.add_annotation(page, AnnotationType.UNDERLINE, rect, color=color)

    def add_strikeout(
        self,
        page: Page,
        rect: Rect,
        color: Tuple[float, float, float] = (1, 0, 0),
    ) -> AnnotationItem:
        """快捷方法：添加删除线注释。"""
        return self.add_annotation(page, AnnotationType.STRIKEOUT, rect, color=color)

    def add_note(
        self,
        page: Page,
        rect: Rect,
        text: str = "",
        color: Tuple[float, float, float] = (1, 1, 0.8),
    ) -> AnnotationItem:
        """快捷方法：添加便签注释。"""
        return self.add_annotation(page, AnnotationType.NOTE, rect,
                                   color=color, note_text=text)

    def add_freehand(
        self,
        page: Page,
        points: List[Point],
        rect: Rect,
        color: Tuple[float, float, float] = (0, 0, 0),
    ) -> AnnotationItem:
        """快捷方法：添加自由画笔注释。"""
        return self.add_annotation(page, AnnotationType.FREEHAND, rect,
                                   color=color, freehand_points=points)

    # ------------------------------------------------------------------
    # 删除注释
    # ------------------------------------------------------------------
    def delete_annotation(self, page: Page, item: AnnotationItem) -> None:
        """删除一个注释。"""
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"删除注释 {item.annotation_type.value}")

    # ------------------------------------------------------------------
    # 修改注释属性
    # ------------------------------------------------------------------
    def set_color(self, item: AnnotationItem, color: Tuple[float, float, float]) -> None:
        """修改注释颜色。"""
        self._change_property(item, "color", item.color, color)

    def set_opacity(self, item: AnnotationItem, opacity: float) -> None:
        """修改注释不透明度。"""
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("不透明度须在 0.0 到 1.0 之间")
        self._change_property(item, "opacity", item.opacity, opacity)

    def set_note_text(self, item: AnnotationItem, text: str) -> None:
        """修改便签的文本内容。仅对 NOTE 类型有意义。"""
        if item.annotation_type != AnnotationType.NOTE:
            logger.warning("仅便签注释可设置文本")
            return
        self._change_property(item, "note_text", item.note_text, text)

    def set_freehand_points(self, item: AnnotationItem, points: List[Point]) -> None:
        """替换自由画笔的路径点。"""
        if item.annotation_type != AnnotationType.FREEHAND:
            logger.warning("仅自由画笔注释可修改路径点")
            return
        old_points = item.freehand_points
        self._change_property(item, "freehand_points", old_points, points)

    def add_freehand_point(self, item: AnnotationItem, point: Point) -> None:
        """向自由画笔路径追加一个点。"""
        if item.annotation_type != AnnotationType.FREEHAND:
            logger.warning("仅自由画笔注释可添加路径点")
            return
        old_points = list(item.freehand_points)
        new_points = old_points + [point]
        self._change_property(item, "freehand_points", old_points, new_points)

    # ------------------------------------------------------------------
    # 查找注释
    # ------------------------------------------------------------------
    def get_annotations_on_page(self, page: Page) -> List[AnnotationItem]:
        """返回页面上的所有注释项。"""
        return page.get_items_of_type(AnnotationItem)

    def find_annotation_at_point(self, page: Page, point: Point) -> Optional[AnnotationItem]:
        """返回指定点上层的注释项（如果有）。"""
        item = page.find_item_at_point(point)
        if isinstance(item, AnnotationItem):
            return item
        return None

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _change_property(self, item: ContentItem, prop: str, old_val, new_val) -> None:
        """通过命令修改属性。"""
        if old_val == new_val:
            return
        cmd = ChangePropertyCommand(item, prop, old_val, new_val)
        self.history.execute(cmd)
        logger.debug(f"注释属性变更: {prop} {old_val} -> {new_val}")