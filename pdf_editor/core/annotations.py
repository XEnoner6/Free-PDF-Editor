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
        opacity: float = 1.0,
        **extra,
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
            opacity: 不透明度。高亮在画面和 PDF 里都按“正片叠底”显示，
                     不透明也不会盖住文字。
            extra: 其它批注属性，如 quads（文字标记各行矩形）、line_width、
                   fill_color、strokes、base_size、author。

        Returns:
            创建的 AnnotationItem。
        """
        item = AnnotationItem(
            ann_type,
            rect=rect,
            color=color,
            note_text=note_text,
            freehand_points=freehand_points if freehand_points else [],
            opacity=opacity,
            **extra,
        )
        if item.base_size is None:
            item.base_size = (rect.width, rect.height)
        cmd = AddContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"添加注释 {ann_type.value} 到页面")
        return item

    def add_text_markup(
        self,
        page: Page,
        ann_type: AnnotationType,
        line_rects: List[Rect],
        color: Tuple[float, float, float],
    ) -> Optional[AnnotationItem]:
        """
        添加高亮 / 下划线 / 删除线。line_rects 是页面坐标下每一行文字的矩形，
        合成一条批注（与 WPS / Acrobat 一样，一次选择 = 一条批注）。
        """
        line_rects = [r for r in line_rects if r.width > 0 and r.height > 0]
        if not line_rects:
            return None
        x0 = min(r.x for r in line_rects)
        y0 = min(r.y for r in line_rects)
        x1 = max(r.right for r in line_rects)
        y1 = max(r.bottom for r in line_rects)
        bbox = Rect(x0, y0, x1 - x0, y1 - y0)
        quads = [Rect(r.x - x0, r.y - y0, r.width, r.height) for r in line_rects]
        return self.add_annotation(page, ann_type, bbox, color=color, quads=quads,
                                   base_size=(bbox.width, bbox.height))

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

    def add_shape(
        self,
        page: Page,
        ann_type: AnnotationType,
        start: Point,
        end: Point,
        color: Tuple[float, float, float] = (1, 0, 0),
        line_width: float = 1.5,
    ) -> Optional[AnnotationItem]:
        """
        添加图形批注。矩形 / 椭圆以 start、end 为对角；直线 / 箭头从 start 画到 end。
        """
        x0, x1 = sorted((start.x, end.x))
        y0, y1 = sorted((start.y, end.y))
        if ann_type in (AnnotationType.LINE, AnnotationType.ARROW):
            # 直线外框留出余量，方便点选，也给箭头留位置
            pad = max(4.0, line_width * 3)
            rect = Rect(x0 - pad, y0 - pad, (x1 - x0) + pad * 2, (y1 - y0) + pad * 2)
            pts = [Point(start.x - rect.x, start.y - rect.y), Point(end.x - rect.x, end.y - rect.y)]
            return self.add_annotation(page, ann_type, rect, color=color, freehand_points=pts,
                                       line_width=line_width)
        if x1 - x0 < 1 or y1 - y0 < 1:
            return None
        rect = Rect(x0, y0, x1 - x0, y1 - y0)
        return self.add_annotation(page, ann_type, rect, color=color, line_width=line_width)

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
        line_width: float = 1.5,
    ) -> AnnotationItem:
        """快捷方法：添加自由画笔注释。points 为相对 rect 左上角的坐标。"""
        return self.add_annotation(page, AnnotationType.FREEHAND, rect,
                                   color=color, freehand_points=points,
                                   line_width=line_width)

    def add_freehand_page_points(
        self,
        page: Page,
        points: List[Point],
        color: Tuple[float, float, float] = (1, 0, 0),
        line_width: float = 1.5,
    ) -> Optional[AnnotationItem]:
        """用页面坐标下的一笔添加画笔批注（外框自动按笔画范围计算）。"""
        if len(points) < 2:
            return None
        pad = max(1.0, line_width)
        x0 = min(p.x for p in points) - pad
        y0 = min(p.y for p in points) - pad
        x1 = max(p.x for p in points) + pad
        y1 = max(p.y for p in points) + pad
        rect = Rect(x0, y0, x1 - x0, y1 - y0)
        rel = [Point(p.x - x0, p.y - y0) for p in points]
        return self.add_freehand(page, rel, rect, color=color, line_width=line_width)

    # ------------------------------------------------------------------
    # 删除注释
    # ------------------------------------------------------------------
    def delete_annotation(self, page: Page, item: AnnotationItem) -> None:
        """删除一个注释。"""
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"删除注释 {item.annotation_type.value}")

    def delete_annotations(self, targets: List[Tuple[Page, AnnotationItem]]) -> int:
        """一次删除多条批注（撤销时一起恢复）。返回删除条数。"""
        cmds: List[Command] = [DeleteContentCommand(page, item) for page, item in targets
                               if item in page.content_items]
        if not cmds:
            return 0
        self.history.execute(cmds[0] if len(cmds) == 1 else CompositeCommand(cmds, "删除批注"))
        return len(cmds)

    def set_props(self, items: List[AnnotationItem], description: str = "批注属性", **props) -> int:
        """给多条批注设置同样的属性（一步撤销）。返回实际改动的条数。"""
        cmds: List[Command] = []
        changed = set()
        for item in items:
            for name, value in props.items():
                if not hasattr(item, name):
                    continue
                old = getattr(item, name)
                if old != value:
                    cmds.append(ChangePropertyCommand(item, name, old, value))
                    changed.add(id(item))
        if not cmds:
            return 0
        self.history.execute(cmds[0] if len(cmds) == 1 else CompositeCommand(cmds, description))
        return len(changed)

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
        """修改批注的说明文字（便签内容；高亮等批注也可以附带说明）。"""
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