"""
几何工具：提供 Point、Rect、Matrix 类，用于坐标计算与碰撞检测。
支持点、矩形的基本运算，以及用于旋转、平移的变换矩阵。
"""

from __future__ import annotations
import math
from typing import Tuple, List


class Point:
    """表示一个二维点或向量。"""

    __slots__ = ("x", "y")

    def __init__(self, x: float, y: float):
        self.x = float(x)
        self.y = float(y)

    def __repr__(self) -> str:
        return f"Point({self.x:.2f}, {self.y:.2f})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Point):
            return NotImplemented
        return self.x == other.x and self.y == other.y

    def __hash__(self) -> int:
        return hash((self.x, self.y))

    def __add__(self, other: Point) -> Point:
        return Point(self.x + other.x, self.y + other.y)

    def __sub__(self, other: Point) -> Point:
        return Point(self.x - other.x, self.y - other.y)

    def __mul__(self, scalar: float) -> Point:
        return Point(self.x * scalar, self.y * scalar)

    def __rmul__(self, scalar: float) -> Point:
        return self.__mul__(scalar)

    def __truediv__(self, scalar: float) -> Point:
        return Point(self.x / scalar, self.y / scalar)

    def distance_to(self, other: Point) -> float:
        """计算到另一点的欧几里得距离。"""
        dx = self.x - other.x
        dy = self.y - other.y
        return math.sqrt(dx * dx + dy * dy)

    def length(self) -> float:
        """返回向量的长度（模）。"""
        return math.sqrt(self.x * self.x + self.y * self.y)

    def normalized(self) -> Point:
        """返回单位向量，零向量返回自身。"""
        length = self.length()
        if length == 0:
            return Point(0, 0)
        return self / length

    def dot(self, other: Point) -> float:
        """点积。"""
        return self.x * other.x + self.y * other.y

    def to_tuple(self) -> Tuple[float, float]:
        return (self.x, self.y)


class Rect:
    """
    矩形区域，定义左上角 (x, y) 和宽度、高度。
    宽高可以为负（但通常应避免），内部方法会正确处理。
    """

    __slots__ = ("x", "y", "width", "height")

    def __init__(self, x: float, y: float, width: float, height: float):
        self.x = float(x)
        self.y = float(y)
        self.width = float(width)
        self.height = float(height)

    def __repr__(self) -> str:
        return f"Rect({self.x:.2f}, {self.y:.2f}, {self.width:.2f}x{self.height:.2f})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Rect):
            return NotImplemented
        return (self.x == other.x and self.y == other.y and
                self.width == other.width and self.height == other.height)

    # ------------------------------------------------------------------
    # 属性计算
    # ------------------------------------------------------------------
    @property
    def left(self) -> float:
        return self.x

    @property
    def top(self) -> float:
        return self.y

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def center(self) -> Point:
        return Point(self.x + self.width / 2, self.y + self.height / 2)

    @center.setter
    def center(self, value: Point):
        self.x = value.x - self.width / 2
        self.y = value.y - self.height / 2

    @property
    def size(self) -> Tuple[float, float]:
        return (self.width, self.height)

    @size.setter
    def size(self, value: Tuple[float, float]):
        self.width, self.height = value

    @property
    def corners(self) -> List[Tuple[float, float]]:
        """返回四个角坐标 (左上, 右上, 右下, 左下)。"""
        return [
            (self.left, self.top),
            (self.right, self.top),
            (self.right, self.bottom),
            (self.left, self.bottom),
        ]

    # ------------------------------------------------------------------
    # 包含与相交
    # ------------------------------------------------------------------
    def contains(self, point: Point) -> bool:
        """判断点是否在矩形内部（包含边界）。"""
        return (self.left <= point.x <= self.right and
                self.top <= point.y <= self.bottom)

    def contains_rect(self, other: Rect) -> bool:
        """判断另一个矩形是否完全包含在本矩形内。"""
        return (self.left <= other.left and other.right <= self.right and
                self.top <= other.top and other.bottom <= self.bottom)

    def intersects(self, other: Rect) -> bool:
        """判断是否与另一个矩形相交。"""
        return not (self.right < other.left or other.right < self.left or
                    self.bottom < other.top or other.bottom < self.top)

    def intersection(self, other: Rect) -> Rect:
        """返回与另一个矩形的交集矩形；若无交集则返回零面积矩形。"""
        left = max(self.left, other.left)
        top = max(self.top, other.top)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        if left < right and top < bottom:
            return Rect(left, top, right - left, bottom - top)
        return Rect(left, top, 0, 0)

    def union(self, other: Rect) -> Rect:
        """返回包含两个矩形的最小矩形。"""
        left = min(self.left, other.left)
        top = min(self.top, other.top)
        right = max(self.right, other.right)
        bottom = max(self.bottom, other.bottom)
        return Rect(left, top, right - left, bottom - top)

    # ------------------------------------------------------------------
    # 变换
    # ------------------------------------------------------------------
    def translated(self, dx: float, dy: float) -> Rect:
        return Rect(self.x + dx, self.y + dy, self.width, self.height)

    def scaled(self, sx: float, sy: float) -> Rect:
        """以左上角为原点缩放。"""
        return Rect(self.x, self.y, self.width * sx, self.height * sy)

    def expanded(self, margin: float) -> Rect:
        """向外扩展 margin 距离（若 margin 为负则缩小）。"""
        return Rect(self.x - margin, self.y - margin,
                    self.width + 2 * margin, self.height + 2 * margin)

    # ------------------------------------------------------------------
    # 序列化
    # ------------------------------------------------------------------
    def to_tuple(self) -> Tuple[float, float, float, float]:
        return (self.x, self.y, self.width, self.height)

    @classmethod
    def from_tuple(cls, t: Tuple[float, float, float, float]) -> Rect:
        return cls(*t)

    @classmethod
    def from_ltrb(cls, left: float, top: float, right: float, bottom: float) -> Rect:
        return cls(left, top, right - left, bottom - top)


class Matrix:
    """
    简单的 3x3 仿射变换矩阵，用于旋转、缩放、平移。
    内部表示为 9 个浮点数，按行优先存储：
    [m11, m12, m13, m21, m22, m23, m31, m32, m33]
    """

    __slots__ = ("m11", "m12", "m13", "m21", "m22", "m23", "m31", "m32", "m33")

    def __init__(self):
        # 初始化为单位矩阵
        self.m11 = 1.0
        self.m12 = 0.0
        self.m13 = 0.0
        self.m21 = 0.0
        self.m22 = 1.0
        self.m23 = 0.0
        self.m31 = 0.0
        self.m32 = 0.0
        self.m33 = 1.0

    @classmethod
    def identity(cls) -> Matrix:
        return cls()

    @classmethod
    def translate(cls, tx: float, ty: float) -> Matrix:
        m = cls()
        m.m13 = tx
        m.m23 = ty
        return m

    @classmethod
    def scale(cls, sx: float, sy: float) -> Matrix:
        m = cls()
        m.m11 = sx
        m.m22 = sy
        return m

    @classmethod
    def rotate(cls, angle_degrees: float) -> Matrix:
        """绕原点旋转（角度制）。"""
        rad = math.radians(angle_degrees)
        c = math.cos(rad)
        s = math.sin(rad)
        m = cls()
        m.m11 = c
        m.m12 = -s
        m.m21 = s
        m.m22 = c
        return m

    def __mul__(self, other: Matrix) -> Matrix:
        result = Matrix()
        result.m11 = self.m11 * other.m11 + self.m12 * other.m21 + self.m13 * other.m31
        result.m12 = self.m11 * other.m12 + self.m12 * other.m22 + self.m13 * other.m32
        result.m13 = self.m11 * other.m13 + self.m12 * other.m23 + self.m13 * other.m33
        result.m21 = self.m21 * other.m11 + self.m22 * other.m21 + self.m23 * other.m31
        result.m22 = self.m21 * other.m12 + self.m22 * other.m22 + self.m23 * other.m32
        result.m23 = self.m21 * other.m13 + self.m22 * other.m23 + self.m23 * other.m33
        result.m31 = self.m31 * other.m11 + self.m32 * other.m21 + self.m33 * other.m31
        result.m32 = self.m31 * other.m12 + self.m32 * other.m22 + self.m33 * other.m32
        result.m33 = self.m31 * other.m13 + self.m32 * other.m23 + self.m33 * other.m33
        return result

    def transform_point(self, point: Point) -> Point:
        """对点应用变换（忽略齐次坐标的透视部分）。"""
        x = self.m11 * point.x + self.m12 * point.y + self.m13
        y = self.m21 * point.x + self.m22 * point.y + self.m23
        # 通常 m31, m32 为 0，m33 为 1，故不需要除以 w
        w = self.m31 * point.x + self.m32 * point.y + self.m33
        if w != 0 and w != 1:
            x /= w
            y /= w
        return Point(x, y)

    def transform_rect(self, rect: Rect) -> Rect:
        """变换矩形的四个角点，返回包围盒。"""
        corners = [Point(x, y) for x, y in rect.corners]
        transformed = [self.transform_point(p) for p in corners]
        xs = [p.x for p in transformed]
        ys = [p.y for p in transformed]
        return Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def __repr__(self) -> str:
        return (f"Matrix([{self.m11:.2f}, {self.m12:.2f}, {self.m13:.2f}]\n"
                f"       [{self.m21:.2f}, {self.m22:.2f}, {self.m23:.2f}]\n"
                f"       [{self.m31:.2f}, {self.m32:.2f}, {self.m33:.2f}])")