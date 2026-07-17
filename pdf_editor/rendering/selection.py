"""
选区管理器：计算选中对象的包围盒、控制点，支持命中测试。
负责提供操作类型（移动、缩放、旋转）判定，供 UI 画布使用。
"""

from __future__ import annotations
import math
from enum import Enum, auto
from typing import List, Optional, Tuple, Dict

from PyQt6.QtCore import QRectF, QPointF, Qt
from PyQt6.QtGui import QPainter, QPen, QColor, QBrush

from ..core.content_items import ContentItem
from ..utils.geometry import Rect, Point


class HandleRole(Enum):
    """控制点角色"""
    MOVE = auto()           # 整体移动
    RESIZE_TOP_LEFT = auto()
    RESIZE_TOP = auto()
    RESIZE_TOP_RIGHT = auto()
    RESIZE_RIGHT = auto()
    RESIZE_BOTTOM_RIGHT = auto()
    RESIZE_BOTTOM = auto()
    RESIZE_BOTTOM_LEFT = auto()
    RESIZE_LEFT = auto()
    ROTATE = auto()         # 旋转控制点（通常在顶部中间上方）


class Handle:
    """单个控制点"""
    def __init__(self, role: HandleRole, center: Point, size: float = 6.0):
        self.role = role
        self.center = center
        self.size = size

    def hit_test(self, point: Point, tolerance: float = 6.0) -> bool:
        """判断点是否在控制点范围内"""
        dx = point.x - self.center.x
        dy = point.y - self.center.y
        return (dx * dx + dy * dy) <= (tolerance * tolerance)


class SelectionManager:
    """
    管理当前选中的内容项，提供变换框架。
    UI 通过此类获取需要绘制的选中框和控制点，并判断交互操作。
    """

    HANDLE_SIZE = 6.0       # 控制点半径
    HANDLE_TOLERANCE = 10.0  # 命中公差
    ROTATE_HANDLE_OFFSET = 40.0   # 旋转控制点距顶部的距离
    MOVE_HANDLE_OFFSET = 25.0     # 移动控制点距顶部的距离

    def __init__(self):
        self._selected_items: List[ContentItem] = []
        # 缓存最近一次计算的组合包围盒（基于页面坐标）
        self._bounding_rect: Optional[Rect] = None
        self._handles: List[Handle] = []
        # 每个选中项的独立控制点
        self._per_item_handles: Dict[int, List[Handle]] = {}

    # ------------------------------------------------------------------
    # 选中管理
    # ------------------------------------------------------------------
    def select(self, item: ContentItem, add_to_selection: bool = False) -> None:
        """选中单个对象。add_to_selection 为 False 时清空之前的选择。"""
        if not add_to_selection:
            self.clear_selection()
        if item not in self._selected_items:
            self._selected_items.append(item)
        self._update_bounding_rect()

    def select_items(self, items: List[ContentItem]) -> None:
        """设置选中的对象列表（替换之前的选择）。"""
        self._selected_items = list(items)
        self._update_bounding_rect()

    def clear_selection(self) -> None:
        self._selected_items.clear()
        self._bounding_rect = None
        self._handles.clear()
        self._per_item_handles.clear()

    def is_selected(self, item: ContentItem) -> bool:
        return item in self._selected_items

    @property
    def selected_items(self) -> List[ContentItem]:
        return self._selected_items.copy()

    @property
    def has_selection(self) -> bool:
        return len(self._selected_items) > 0

    # ------------------------------------------------------------------
    # 包围盒与控制点
    # ------------------------------------------------------------------
    def get_bounding_rect(self) -> Optional[Rect]:
        """获取当前选区的组合包围盒（页面坐标），不含旋转。"""
        return self._bounding_rect

    def get_handles(self) -> List[Handle]:
        """返回所有控制点列表（基于当前包围盒）。"""
        if self._bounding_rect is None:
            return []
        return self._handles.copy()

    # ------------------------------------------------------------------
    # 命中测试
    # ------------------------------------------------------------------
    def hit_test_handle(self, point: Point, zoom: float = 1.0) -> Optional[HandleRole]:
        """
        判断点是否命中某个控制点，返回其角色。
        先检查每个独立项的控制点，再检查组合包围盒的控制点。
        point 是页面坐标（未缩放），控制点公差乘以 1/zoom 以适配缩放。
        """
        tolerance = self.HANDLE_TOLERANCE / zoom
        # 先检查每个独立项的控制点
        for handles in self._per_item_handles.values():
            for handle in handles:
                if handle.hit_test(point, tolerance):
                    return handle.role
        # 再检查组合包围盒的控制点
        for handle in self._handles:
            if handle.hit_test(point, tolerance):
                return handle.role
        return None

    def hit_test_selection(self, point: Point) -> bool:
        """测试点是否在选区的包围盒内部（用于移动操作）。"""
        if self._bounding_rect is None:
            return False
        # 需要考虑每个选中对象各自的旋转？这里简化仅使用组合包围盒
        return self._bounding_rect.contains(point)

    # ------------------------------------------------------------------
    # 绘图辅助（提供绘制选中框和控制点的方法，由 UI 调用）
    # ------------------------------------------------------------------
    @staticmethod
    def draw_selection_handles(painter: QPainter, handles: List[Handle], zoom: float = 1.0,
                               bounding_rect: Optional[Rect] = None) -> None:
        """在 painter 上绘制控制点和选框。painter 应该已经应用了页面到视口的变换。"""
        if not handles:
            return

        # 绘制包围盒 — 加粗蓝色实线 + 外侧半透明边距
        if bounding_rect:
            pen = QPen(QColor(0, 120, 215), 2.0 / zoom, Qt.PenStyle.SolidLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rectf = QRectF(bounding_rect.x, bounding_rect.y,
                          bounding_rect.width, bounding_rect.height)
            painter.drawRect(rectf)

        # 绘制控制点 — 白色缩放 + 绿色移动 + 绿色旋转
        s = SelectionManager.HANDLE_SIZE
        handle_size = max(4.0, s / zoom)
        for handle in handles:
            if handle.role == HandleRole.ROTATE:
                painter.setBrush(QBrush(QColor(0, 200, 0)))
                painter.setPen(QPen(QColor(0, 150, 0), 1.2 / zoom))
            elif handle.role == HandleRole.MOVE:
                # 绿色移动控制点 — 绘制
                painter.setBrush(QBrush(QColor(0, 200, 0)))
                painter.setPen(QPen(QColor(0, 150, 0), 1.2 / zoom))
            else:
                painter.setBrush(QBrush(QColor(255, 255, 255)))
                painter.setPen(QPen(QColor(0, 120, 215), 1.5 / zoom))
            painter.drawEllipse(QPointF(handle.center.x, handle.center.y),
                               handle_size if handle.role not in (HandleRole.ROTATE, HandleRole.MOVE) else handle_size * 1.2,
                               handle_size if handle.role not in (HandleRole.ROTATE, HandleRole.MOVE) else handle_size * 1.2)

        # 旋转控制点连线
        if bounding_rect:
            rot_handle = next((h for h in handles if h.role == HandleRole.ROTATE), None)
            if rot_handle:
                pen = QPen(QColor(0, 200, 0, 120), 1.0 / zoom, Qt.PenStyle.DotLine)
                painter.setPen(pen)
                mid_x = bounding_rect.x + bounding_rect.width / 2
                top_y = bounding_rect.y
                painter.drawLine(QPointF(mid_x, top_y),
                                QPointF(rot_handle.center.x, rot_handle.center.y))

    # ------------------------------------------------------------------
    # 内部：重新计算包围盒与控制点
    # ------------------------------------------------------------------
    def _update_bounding_rect(self) -> None:
        """根据当前选中项计算组合包围盒，并生成控制点（包括每项独立的控制点）。"""
        if not self._selected_items:
            self._bounding_rect = None
            self._handles.clear()
            self._per_item_handles.clear()
            return

        # 计算所有选中项的包围盒（考虑旋转）
        min_x, min_y, max_x, max_y = float('inf'), float('inf'), float('-inf'), float('-inf')
        for item in self._selected_items:
            transformed_rect = item.get_transformed_rect()
            if transformed_rect.x < min_x: min_x = transformed_rect.x
            if transformed_rect.y < min_y: min_y = transformed_rect.y
            right = transformed_rect.x + transformed_rect.width
            bot = transformed_rect.y + transformed_rect.height
            if right > max_x: max_x = right
            if bot > max_y: max_y = bot

        self._bounding_rect = Rect(min_x, min_y, max_x - min_x, max_y - min_y)
        self._generate_handles()

        # 为每个选中项生成独立控制点
        self._per_item_handles.clear()
        for i, item in enumerate(self._selected_items):
            item_handles = self._generate_item_handles(item.rect)
            self._per_item_handles[i] = item_handles

    @staticmethod
    def _generate_item_handles(rect: Rect) -> List[Handle]:
        """为单个内容项的 rect 生成控制点。"""
        x, y, w, h = rect.x, rect.y, rect.width, rect.height
        mid_x = x + w / 2
        mid_y = y + h / 2
        s = SelectionManager.HANDLE_SIZE

        handles = [
            Handle(HandleRole.RESIZE_TOP_LEFT, Point(x, y), s),
            Handle(HandleRole.RESIZE_TOP, Point(mid_x, y), s),
            Handle(HandleRole.RESIZE_TOP_RIGHT, Point(x + w, y), s),
            Handle(HandleRole.RESIZE_RIGHT, Point(x + w, mid_y), s),
            Handle(HandleRole.RESIZE_BOTTOM_RIGHT, Point(x + w, y + h), s),
            Handle(HandleRole.RESIZE_BOTTOM, Point(mid_x, y + h), s),
            Handle(HandleRole.RESIZE_BOTTOM_LEFT, Point(x, y + h), s),
            Handle(HandleRole.RESIZE_LEFT, Point(x, mid_y), s),
            # 旋转控制点
            Handle(HandleRole.ROTATE, Point(mid_x, y - SelectionManager.ROTATE_HANDLE_OFFSET), s * 0.8),
            # 移动控制点（绿色点）
            Handle(HandleRole.MOVE, Point(mid_x, y - SelectionManager.MOVE_HANDLE_OFFSET), s * 1.2),
        ]
        return handles

    def _generate_handles(self) -> None:
        """基于 self._bounding_rect 生成 8 个缩放控制点 + 1 个旋转控制点。"""
        rect = self._bounding_rect
        if rect is None:
            self._handles = []
            return

        x, y, w, h = rect.x, rect.y, rect.width, rect.height
        mid_x = x + w / 2
        mid_y = y + h / 2
        s = self.HANDLE_SIZE

        self._handles = [
            Handle(HandleRole.RESIZE_TOP_LEFT, Point(x, y), s),
            Handle(HandleRole.RESIZE_TOP, Point(mid_x, y), s),
            Handle(HandleRole.RESIZE_TOP_RIGHT, Point(x + w, y), s),
            Handle(HandleRole.RESIZE_RIGHT, Point(x + w, mid_y), s),
            Handle(HandleRole.RESIZE_BOTTOM_RIGHT, Point(x + w, y + h), s),
            Handle(HandleRole.RESIZE_BOTTOM, Point(mid_x, y + h), s),
            Handle(HandleRole.RESIZE_BOTTOM_LEFT, Point(x, y + h), s),
            Handle(HandleRole.RESIZE_LEFT, Point(x, mid_y), s),
            # 旋转控制点：位于顶部中间上方
            Handle(HandleRole.ROTATE, Point(mid_x, y - self.ROTATE_HANDLE_OFFSET), s * 0.8),
            # 移动控制点（通常不用绘制，但保留用于内部拖拽判断）
            Handle(HandleRole.MOVE, Point(mid_x, mid_y), s * 0.5),
        ]