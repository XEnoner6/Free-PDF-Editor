"""
测量工具：计算两点距离、折线长度、多边形面积与周长。
支持通过校准比例尺将页面坐标转换为实际物理单位。
"""

import math
import logging
from typing import List, Tuple, Optional

from ..utils.geometry import Point

logger = logging.getLogger(__name__)


class MeasurementTools:
    """
    提供页面上的几何测量功能。
    可以设置校准因子，将 PDF 页面单位（points，1 point = 1/72 英寸）转换为任意物理单位。
    """

    def __init__(self):
        # 校准因子：1 个 PDF point 对应的实际物理长度（用户指定单位）
        # 默认 1 point = 1/72 英寸，即 0.0138889 英寸，或约 0.3528 毫米
        self._scale_factor: float = 1.0      # 乘以该因子得到实际单位，默认不转换（输出 points）
        self._scale_unit: str = "pt"         # 实际单位标签

    # ------------------------------------------------------------------
    # 校准
    # ------------------------------------------------------------------
    def calibrate(self, point_distance: float, known_distance: float, unit: str = "mm") -> None:
        """
        通过已知实际距离校准比例尺。

        Args:
            point_distance: PDF 坐标中的距离（points）。
            known_distance: 实际世界的已知距离（以 unit 为单位）。
            unit: 实际长度单位（如 "mm", "cm", "in", "m"）。
        """
        if point_distance <= 0:
            raise ValueError("PDF 距离必须为正数")
        self._scale_factor = known_distance / point_distance
        self._scale_unit = unit
        logger.info(f"校准完成: {known_distance} {unit} 对应 {point_distance:.2f} pt, "
                     f"比例因子 {self._scale_factor:.4f} {unit}/pt")

    def set_scale(self, factor: float, unit: str = "pt") -> None:
        """直接设置比例因子（单位/pt）。"""
        self._scale_factor = factor
        self._scale_unit = unit

    def reset_calibration(self) -> None:
        """重置校准，回到原始 points 单位。"""
        self._scale_factor = 1.0
        self._scale_unit = "pt"

    # ------------------------------------------------------------------
    # 距离测量
    # ------------------------------------------------------------------
    def measure_distance(self, p1: Point, p2: Point) -> Tuple[float, float]:
        """
        计算两点之间的 PDF 距离和实际距离。

        Args:
            p1, p2: 页面坐标点。

        Returns:
            (pdf_distance, real_distance) 元组。
        """
        dx = p2.x - p1.x
        dy = p2.y - p1.y
        pdf_dist = math.sqrt(dx * dx + dy * dy)
        real_dist = pdf_dist * self._scale_factor
        return pdf_dist, real_dist

    def measure_path_length(self, points: List[Point]) -> Tuple[float, float]:
        """
        计算折线的总长度（PDF 单位和实际单位）。

        Args:
            points: 连续的点列表。

        Returns:
            (pdf_length, real_length) 元组。
        """
        if len(points) < 2:
            return 0.0, 0.0
        total_pdf = 0.0
        for i in range(len(points) - 1):
            dx = points[i+1].x - points[i].x
            dy = points[i+1].y - points[i].y
            total_pdf += math.sqrt(dx * dx + dy * dy)
        total_real = total_pdf * self._scale_factor
        return total_pdf, total_real

    # ------------------------------------------------------------------
    # 面积与周长（多边形）
    # ------------------------------------------------------------------
    def measure_polygon_area(self, points: List[Point]) -> Tuple[float, float]:
        """
        使用鞋带公式计算多边形面积。

        Args:
            points: 多边形的顶点列表（按顺序，不必显式闭合）。

        Returns:
            (pdf_area, real_area) 元组，其中 real_area 是 scale_factor^2 缩放。
        """
        n = len(points)
        if n < 3:
            return 0.0, 0.0
        # 若首尾不同，自动闭合
        area = 0.0
        for i in range(n):
            x1, y1 = points[i].x, points[i].y
            x2, y2 = points[(i + 1) % n].x, points[(i + 1) % n].y
            area += x1 * y2 - x2 * y1
        area = abs(area) / 2.0
        real_area = area * (self._scale_factor ** 2)
        return area, real_area

    def measure_perimeter(self, points: List[Point]) -> Tuple[float, float]:
        """
        计算多边形的周长（若未闭合，会加上闭合边）。

        Args:
            points: 多边形的顶点列表。

        Returns:
            (pdf_perimeter, real_perimeter)
        """
        n = len(points)
        if n < 2:
            return 0.0, 0.0
        # 检查是否闭合，若未闭合则加一条边
        closed_points = list(points)
        first = closed_points[0]
        last = closed_points[-1]
        if first.x != last.x or first.y != last.y:
            closed_points.append(first)  # 临时添加闭合边
        return self.measure_path_length(closed_points)

    # ------------------------------------------------------------------
    # 其他
    # ------------------------------------------------------------------
    def get_unit(self) -> str:
        return self._scale_unit

    def get_scale_factor(self) -> float:
        return self._scale_factor