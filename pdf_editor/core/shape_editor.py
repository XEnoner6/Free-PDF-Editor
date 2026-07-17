"""
图形编辑器：负责矢量图形的创建、编辑、样式设置及路径点操作。
所有修改通过命令模式记录到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import copy
import logging
from typing import List, Optional, Tuple, Union

from .content_items import ContentItem, ShapeItem, ShapeType
from .page import Page
from .operators import (
    Command,
    AddContentCommand,
    DeleteContentCommand,
    MoveContentCommand,
    ResizeContentCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)


class ShapeEditor:
    """
    封装所有与矢量图形编辑相关的核心逻辑。

    图形由路径点（points）定义，这些点是相对于内容项局部坐标系（左上角为原点）的坐标。
    支持直线、矩形、椭圆、多边形和贝塞尔曲线。
    """

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例，用于记录和执行命令。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 添加与删除图形
    # ------------------------------------------------------------------
    def add_shape(
        self,
        page: Page,
        shape_type: ShapeType,
        rect: Rect,
        points: Optional[List[Point]] = None,
        fill_color: Optional[Tuple[float, float, float]] = None,
        stroke_color: Tuple[float, float, float] = (0, 0, 0),
        stroke_width: float = 1.0,
        line_style: str = "solid",
    ) -> ShapeItem:
        """
        向页面添加一个新的矢量图形（通过命令）。

        如果未提供 points，则根据 shape_type 自动生成默认路径点。

        Args:
            page: 目标页面。
            shape_type: 图形类型（直线、矩形、椭圆、多边形、曲线）。
            rect: 图形的包围盒（位置和大小）。
            points: 自定义路径点列表，相对局部坐标。若为 None，则自动生成。
            fill_color: 填充颜色，None 表示不填充。
            stroke_color: 描边颜色。
            stroke_width: 描边宽度。
            line_style: 线型（solid, dashed, dotted）。

        Returns:
            创建的 ShapeItem 对象。
        """
        if points is None:
            points = self._generate_default_points(shape_type, rect)

        new_item = ShapeItem(
            shape_type=shape_type,
            rect=rect,
            points=points,
            fill_color=fill_color,
            stroke_color=stroke_color,
            stroke_width=stroke_width,
            line_style=line_style,
        )
        cmd = AddContentCommand(page, new_item)
        self.history.execute(cmd)
        logger.info(f"添加图形 {shape_type.value} 到页面，包围盒 {rect}")
        return new_item

    def delete_shape(self, page: Page, item: ShapeItem) -> None:
        """从页面删除一个图形。"""
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"删除图形: {item}")

    # ------------------------------------------------------------------
    # 变换操作（移动、缩放）
    # ------------------------------------------------------------------
    def move_shape(self, item: ShapeItem, delta: Point) -> None:
        """相对移动图形位置（平移包围盒）。"""
        cmd = MoveContentCommand(item, delta)
        self.history.execute(cmd)
        logger.debug(f"移动图形 delta={delta}")

    def resize_shape(self, item: ShapeItem, new_size: Tuple[float, float],
                     anchor: str = "top-left") -> None:
        """
        调整图形包围盒尺寸。

        注意：此操作仅改变包围盒，路径点保持原有局部坐标，可能导致图形变形。
        如需等比例缩放，请使用 scale_shape 方法。
        """
        cmd = ResizeContentCommand(item, new_size, anchor)
        self.history.execute(cmd)
        logger.debug(f"调整图形大小为 {new_size}")

    def scale_shape(self, item: ShapeItem, scale_x: float, scale_y: float) -> None:
        """
        等比例缩放图形，包括包围盒和所有路径点（以左上角为原点缩放局部坐标）。

        Args:
            item: 目标图形。
            scale_x: 水平缩放因子。
            scale_y: 垂直缩放因子。
        """
        old_rect = item.rect
        old_points = copy.deepcopy(item.points)

        # 计算新 rect 和 points
        new_width = old_rect.width * scale_x
        new_height = old_rect.height * scale_y
        new_rect = Rect(old_rect.x, old_rect.y, new_width, new_height)

        new_points = [Point(p.x * scale_x, p.y * scale_y) for p in item.points]

        # 使用复合命令一次性修改 rect 和 points
        cmd1 = ChangePropertyCommand(item, "rect", old_rect, new_rect)
        cmd2 = ChangePropertyCommand(item, "points", old_points, new_points)
        composite = CompositeCommand(
            [cmd1, cmd2], description=f"缩放图形 ({scale_x:.2f}, {scale_y:.2f})"
        )
        self.history.execute(composite)
        logger.info(f"缩放图形，尺寸 {old_rect.size} -> {new_rect.size}")

    # ------------------------------------------------------------------
    # 样式修改
    # ------------------------------------------------------------------
    def set_fill_color(self, item: ShapeItem, color: Optional[Tuple[float, float, float]]) -> None:
        """设置填充颜色，None 表示无填充。"""
        self._change_property(item, "fill_color", item.fill_color, color)

    def set_stroke_color(self, item: ShapeItem, color: Tuple[float, float, float]) -> None:
        """设置描边颜色。"""
        self._change_property(item, "stroke_color", item.stroke_color, color)

    def set_stroke_width(self, item: ShapeItem, width: float) -> None:
        """设置描边宽度。"""
        if width <= 0:
            raise ValueError("描边宽度必须大于 0")
        self._change_property(item, "stroke_width", item.stroke_width, width)

    def set_line_style(self, item: ShapeItem, style: str) -> None:
        """
        设置线型，支持 'solid', 'dashed', 'dotted'。
        """
        valid_styles = {"solid", "dashed", "dotted"}
        if style not in valid_styles:
            raise ValueError(f"不支持的线型: {style}，有效值: {valid_styles}")
        self._change_property(item, "line_style", item.line_style, style)

    def set_opacity(self, item: ShapeItem, opacity: float) -> None:
        """设置透明度 (0.0 - 1.0)。"""
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("透明度必须介于 0.0 和 1.0 之间")
        self._change_property(item, "opacity", item.opacity, opacity)

    def set_rotation(self, item: ShapeItem, angle: float) -> None:
        """设置旋转角度（绕包围盒中心）。"""
        self._change_property(item, "rotation", item.rotation, angle)

    def set_shape_type(self, item: ShapeItem, new_type: ShapeType) -> None:
        """
        更改图形的形状类型（如将矩形改为椭圆）。
        注意：这可能会改变图形外观，但不会自动调整路径点。
        """
        if item.shape_type == new_type:
            return
        self._change_property(item, "shape_type", item.shape_type, new_type)

    # ------------------------------------------------------------------
    # 批量样式设置
    # ------------------------------------------------------------------
    def set_shape_style(
        self,
        item: ShapeItem,
        fill_color: Optional[Tuple[float, float, float]] = None,
        stroke_color: Optional[Tuple[float, float, float]] = None,
        stroke_width: Optional[float] = None,
        line_style: Optional[str] = None,
        opacity: Optional[float] = None,
    ) -> None:
        """
        一次修改多个样式属性，作为复合命令执行。
        未指定的属性保持原值。
        """
        commands: List[Command] = []
        if fill_color is not None and fill_color != item.fill_color:
            commands.append(ChangePropertyCommand(item, "fill_color", item.fill_color, fill_color))
        if stroke_color is not None and stroke_color != item.stroke_color:
            commands.append(ChangePropertyCommand(item, "stroke_color", item.stroke_color, stroke_color))
        if stroke_width is not None and stroke_width != item.stroke_width:
            commands.append(ChangePropertyCommand(item, "stroke_width", item.stroke_width, stroke_width))
        if line_style is not None and line_style != item.line_style:
            commands.append(ChangePropertyCommand(item, "line_style", item.line_style, line_style))
        if opacity is not None and opacity != item.opacity:
            commands.append(ChangePropertyCommand(item, "opacity", item.opacity, opacity))

        if commands:
            composite = CompositeCommand(commands, description="修改图形样式")
            self.history.execute(composite)
        else:
            logger.debug("未提供任何需要修改的样式属性")

    # ------------------------------------------------------------------
    # 路径点编辑（适用于多边形、曲线等）
    # ------------------------------------------------------------------
    def add_point(self, item: ShapeItem, point: Point, index: Optional[int] = None) -> None:
        """
        在图形的路径点列表中添加一个新点。

        Args:
            item: 目标图形。
            point: 新点的局部坐标。
            index: 插入位置，None 表示追加到末尾。
        """
        old_points = copy.deepcopy(item.points)
        new_points = copy.deepcopy(item.points)
        if index is None:
            new_points.append(point)
        else:
            new_points.insert(index, point)
        cmd = ChangePropertyCommand(item, "points", old_points, new_points)
        self.history.execute(cmd)
        logger.debug(f"添加路径点 {point} 到索引 {index if index is not None else '末尾'}")

    def remove_point(self, item: ShapeItem, index: int) -> None:
        """
        删除路径点列表中指定索引的点。

        Args:
            item: 目标图形。
            index: 要删除的点的索引。
        """
        if index < 0 or index >= len(item.points):
            raise ValueError(f"索引 {index} 超出范围 0..{len(item.points)-1}")
        old_points = copy.deepcopy(item.points)
        new_points = copy.deepcopy(item.points)
        del new_points[index]
        cmd = ChangePropertyCommand(item, "points", old_points, new_points)
        self.history.execute(cmd)
        logger.debug(f"删除路径点索引 {index}")

    def move_point(self, item: ShapeItem, index: int, new_position: Point) -> None:
        """
        移动路径点列表中的指定点到新位置（局部坐标）。

        Args:
            item: 目标图形。
            index: 要移动的点的索引。
            new_position: 新的局部坐标。
        """
        if index < 0 or index >= len(item.points):
            raise ValueError(f"索引 {index} 超出范围 0..{len(item.points)-1}")
        old_points = copy.deepcopy(item.points)
        new_points = copy.deepcopy(item.points)
        new_points[index] = new_position
        cmd = ChangePropertyCommand(item, "points", old_points, new_points)
        self.history.execute(cmd)
        logger.debug(f"移动路径点 {index} 到 {new_position}")

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def get_shape_items_on_page(self, page: Page) -> List[ShapeItem]:
        """返回页面上所有的 ShapeItem。"""
        return page.get_items_of_type(ShapeItem)

    def find_shape_at_point(self, page: Page, point: Point) -> Optional[ShapeItem]:
        """返回位于指定点最上层的 ShapeItem。"""
        item = page.find_item_at_point(point)
        if isinstance(item, ShapeItem):
            return item
        return None

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _generate_default_points(shape_type: ShapeType, rect: Rect) -> List[Point]:
        """
        根据形状类型和包围盒生成默认的路径点列表。
        所有点均为相对于包围盒左上角的局部坐标。
        """
        w, h = rect.width, rect.height
        if shape_type == ShapeType.LINE:
            # 从左上角到右下角的直线
            return [Point(0, 0), Point(w, h)]
        elif shape_type == ShapeType.RECTANGLE:
            # 矩形四个角点（顺时针）
            return [Point(0, 0), Point(w, 0), Point(w, h), Point(0, h)]
        elif shape_type == ShapeType.ELLIPSE:
            # 椭圆用四个控制点近似（实际绘制由 pdf_writer 处理）
            return [Point(w/2, 0), Point(w, h/2), Point(w/2, h), Point(0, h/2)]
        elif shape_type == ShapeType.POLYGON:
            # 默认生成一个三角形，位于包围盒内
            return [Point(w/2, 0), Point(w, h), Point(0, h)]
        elif shape_type == ShapeType.CURVE:
            # 默认一条二次贝塞尔曲线：起点、控制点、终点
            return [Point(0, h), Point(w/2, 0), Point(w, h)]
        else:
            return []

    def _change_property(self, item: ContentItem, prop: str, old_val, new_val) -> None:
        """通过 ChangePropertyCommand 修改单个属性。"""
        if old_val == new_val:
            return
        cmd = ChangePropertyCommand(item, prop, old_val, new_val)
        self.history.execute(cmd)
        logger.debug(f"修改 {prop}: {old_val} -> {new_val}")