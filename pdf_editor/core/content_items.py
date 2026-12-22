"""
内容项模型：定义页面上所有可编辑对象的基类和具体子类。

每个内容项都包含公共属性（位置、大小、旋转、透明度等）以及
特定于类型的属性（文本、图像数据、路径点、LaTeX 源码等）。
"""

from __future__ import annotations
import copy
import math
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple, Union
from dataclasses import dataclass, field
from enum import Enum, auto

from ..utils.geometry import Rect, Point, Matrix


# ----------------------------------------------------------------------
# 枚举与辅助类型
# ----------------------------------------------------------------------
class TextAlignment(Enum):
    LEFT = auto()
    CENTER = auto()
    RIGHT = auto()
    JUSTIFY = auto()


class ShapeType(Enum):
    LINE = "line"
    RECTANGLE = "rectangle"
    ELLIPSE = "ellipse"
    POLYGON = "polygon"
    CURVE = "curve"  # 贝塞尔曲线


class AnnotationType(Enum):
    HIGHLIGHT = "highlight"
    UNDERLINE = "underline"
    STRIKEOUT = "strikeout"
    NOTE = "note"
    FREEHAND = "freehand"
    # 图形批注（对应 PDF 的 Square / Circle / Line 注释）
    RECTANGLE = "rectangle"
    ELLIPSE = "ellipse"
    LINE = "line"
    ARROW = "arrow"


# 文字标记类批注（按文字行分段，每段一个四边形）
TEXT_MARKUP_TYPES = (AnnotationType.HIGHLIGHT, AnnotationType.UNDERLINE, AnnotationType.STRIKEOUT)


# ----------------------------------------------------------------------
# 基类
# ----------------------------------------------------------------------
class ContentItem(ABC):
    """
    所有可编辑内容的抽象基类。

    子类必须实现 to_operators() 方法，返回用于绘制自身的 PDF 内容操作符列表。
    属性更改后，调用者应标记文档为已修改。
    """

    def __init__(self, **kwargs):
        # 公共属性
        self._rect: Rect = kwargs.get("rect", Rect(0, 0, 100, 100))  # 位置和大小
        self.rotation: float = kwargs.get("rotation", 0.0)            # 旋转角度（度）
        self.opacity: float = kwargs.get("opacity", 1.0)              # 0.0 - 1.0
        self.visible: bool = kwargs.get("visible", True)
        self.locked: bool = kwargs.get("locked", False)
        self.name: str = kwargs.get("name", "")                       # 可选名称
        self.custom_data: Dict[str, Any] = kwargs.get("custom_data", {})

    @property
    def rect(self) -> Rect:
        return self._rect

    @rect.setter
    def rect(self, value: Rect):
        self._rect = value

    @property
    def position(self) -> Point:
        return Point(self._rect.x, self._rect.y)

    @position.setter
    def position(self, value: Point):
        self._rect = Rect(value.x, value.y, self._rect.width, self._rect.height)

    @property
    def size(self) -> Tuple[float, float]:
        return (self._rect.width, self._rect.height)

    @size.setter
    def size(self, value: Tuple[float, float]):
        w, h = value
        self._rect = Rect(self._rect.x, self._rect.y, w, h)

    @property
    def center(self) -> Point:
        return self._rect.center

    @center.setter
    def center(self, value: Point):
        self._rect.center = value

    # ------------------------------------------------------------------
    # 抽象方法
    # ------------------------------------------------------------------
    @abstractmethod
    def to_operators(self) -> List[str]:
        """返回用于绘制本对象的 PDF 内容操作符列表（字符串形式）。"""
        ...

    @abstractmethod
    def contains_point(self, point: Point) -> bool:
        """判断给定点是否在本对象范围内（用于鼠标选择）。"""
        ...

    # ------------------------------------------------------------------
    # 通用方法
    # ------------------------------------------------------------------
    def __getstate__(self):
        # 复制 / 粘贴出来的对象是新内容，不继承“原始内容”标记，
        # 否则保存时会把原位置的内容误抹掉。
        state = self.__dict__.copy()
        state.pop("_orig_state", None)
        state.pop("_orig_rect", None)
        state.pop("_orig_raw", None)
        return state

    def copy(self) -> "ContentItem":
        """深拷贝本对象，便于页面复制等操作。"""
        # 注意：子类如果有复杂对象（如路径列表）需要重写此方法
        return copy.deepcopy(self)

    def get_transformed_rect(self) -> Rect:
        """返回应用旋转后的包围盒（简化实现：假设旋转围绕中心）。"""
        # 若无旋转，直接返回 rect
        if self.rotation == 0:
            return self._rect
        # 计算旋转后的四个角点，并求新的包围盒
        corners = self._rect.corners
        rad = math.radians(self.rotation)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        cx, cy = self._rect.center.x, self._rect.center.y
        transformed = []
        for x, y in corners:
            # 绕中心旋转
            x_rel = x - cx
            y_rel = y - cy
            x_new = cx + x_rel * cos_a - y_rel * sin_a
            y_new = cy + x_rel * sin_a + y_rel * cos_a
            transformed.append((x_new, y_new))
        xs = [p[0] for p in transformed]
        ys = [p[1] for p in transformed]
        return Rect(min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys))

    def to_dict(self) -> dict:
        """序列化为字典，用于项目文件存储（可选）。"""
        return {
            "type": self.__class__.__name__,
            "rect": self._rect.to_tuple(),
            "rotation": self.rotation,
            "opacity": self.opacity,
            "visible": self.visible,
            "locked": self.locked,
            "name": self.name,
            "custom_data": self.custom_data,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ContentItem":
        """从字典创建对象（子类需重写以处理特有属性）。"""
        # 基类无法直接实例化，此方法应由子类调用
        raise NotImplementedError

    def __repr__(self):
        return f"<{self.__class__.__name__} name='{self.name}' rect={self._rect}>"


# ----------------------------------------------------------------------
# 文本项
# ----------------------------------------------------------------------
class TextItem(ContentItem):
    """
    代表页面上的一个文本块。

    支持字体、大小、颜色、对齐等属性，内容为纯文本（可扩展为富文本）。
    """

    def __init__(self, text: str = "", **kwargs):
        super().__init__(**kwargs)
        self.text: str = text
        self.font_name: str = kwargs.get("font_name", "Helvetica")
        self.font_size: float = kwargs.get("font_size", 12.0)
        self.font_color: Tuple[float, float, float] = kwargs.get("font_color", (0, 0, 0))  # RGB 0-1
        self.bold: bool = kwargs.get("bold", False)
        self.italic: bool = kwargs.get("italic", False)
        # 下划线 / 删除线：PDF 里它们不是文字的属性，保存时在文字下面 / 中间画一条线
        self.underline: bool = kwargs.get("underline", False)
        self.strikethrough: bool = kwargs.get("strikethrough", False)
        self.alignment: TextAlignment = kwargs.get("alignment", TextAlignment.LEFT)
        self.line_spacing: float = kwargs.get("line_spacing", 1.2)
        self.auto_size: bool = kwargs.get("auto_size", False)  # 是否根据文本自动调整矩形大小
        # ── 原始 PDF 字体资源追踪 ──
        # 保存原始 PDF 中的字体资源键（如 "/FT9"），用于保存时直接复用
        self.pdf_font_key: Optional[str] = kwargs.get("pdf_font_key", None)
        # 原始 PDF BaseFont 名称（如 "YMVEVT+MicrosoftYaHei"）
        self.pdf_base_font: Optional[str] = kwargs.get("pdf_base_font", None)
        # 字体子类型: "Type0" / "TrueType" / "Type1"
        self.font_subtype: Optional[str] = kwargs.get("font_subtype", None)
        # 字体编码: "Identity-H" / "WinAnsiEncoding" / "GBK-EUC-H"
        self.font_encoding: Optional[str] = kwargs.get("font_encoding", None)
        # 原 PDF 嵌入字体（打开文件时记录；格式刷可以把它刷到别的文字上）
        self.source_font = kwargs.get("source_font", None)
        # 记录原字体时的 (字体名, 粗体, 斜体)；用户改了这些就不再沿用原字体
        self.source_style = kwargs.get("source_style", None)

    def to_operators(self) -> List[str]:
        """
        生成 PDF 文本绘制操作符（简化版，实际由 pdf_writer 调用时整合）。
        这里仅返回描述性字符串，真正生成由 pdf_writer.generate_content_stream 负责。
        """
        # 实际项目中会返回绘图指令，这里为了占位返回空列表
        return []

    def contains_point(self, point: Point) -> bool:
        # 考虑旋转的包围盒
        bbox = self.get_transformed_rect()
        return bbox.contains(point)

    def copy(self) -> "TextItem":
        return copy.deepcopy(self)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({
            "text": self.text,
            "font_name": self.font_name,
            "font_size": self.font_size,
            "font_color": self.font_color,
            "bold": self.bold,
            "italic": self.italic,
            "underline": self.underline,
            "strikethrough": self.strikethrough,
            "alignment": self.alignment.name,
            "line_spacing": self.line_spacing,
            "auto_size": self.auto_size,
        })
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "TextItem":
        item = cls(text=data.get("text", ""))
        item._rect = Rect.from_tuple(data.get("rect", (0,0,100,20)))
        item.rotation = data.get("rotation", 0)
        item.opacity = data.get("opacity", 1.0)
        item.font_name = data.get("font_name", "Helvetica")
        item.font_size = data.get("font_size", 12)
        item.font_color = data.get("font_color", (0,0,0))
        item.bold = data.get("bold", False)
        item.italic = data.get("italic", False)
        item.underline = data.get("underline", False)
        item.strikethrough = data.get("strikethrough", False)
        item.alignment = TextAlignment[data.get("alignment", "LEFT")]
        item.line_spacing = data.get("line_spacing", 1.2)
        item.auto_size = data.get("auto_size", False)
        return item


# ----------------------------------------------------------------------
# 图像项
# ----------------------------------------------------------------------
class ImageItem(ContentItem):
    """
    嵌入的图像。图像数据可以是文件路径或已解码的像素流。
    缩放到 rect 大小，可保持宽高比或拉伸。
    """

    def __init__(self, image_data: Union[str, bytes], **kwargs):
        """
        Args:
            image_data: 图像文件路径（str）或图像数据字节（bytes）。
        """
        super().__init__(**kwargs)
        self._image_loader = None      # 从原 PDF 读入的图片：用到时才取字节
        self._image_token = None       # 未被替换前代表这张原图的标记（判断是否改过用）
        self.image_data = image_data   # 路径或原始字节
        self.keep_aspect_ratio: bool = kwargs.get("keep_aspect_ratio", True)
        self.clip_rect: Optional[Rect] = kwargs.get("clip_rect", None)  # 裁剪矩形（相对本对象）
        # 原始图像尺寸（在加载时设置）
        self.original_size: Tuple[int, int] = kwargs.get("original_size", (100, 100))

    # 原 PDF 里的图片很多（扫描件每页一张大图），打开文件时只记下怎么取，
    # 真正要画、要改、要保存时才解码，打开大文件不会卡住。
    @property
    def image_data(self) -> Union[str, bytes]:
        if self._image_data is None and self._image_loader is not None:
            loader, self._image_loader = self._image_loader, None
            try:
                self._image_data = loader() or b""
            except Exception:
                self._image_data = b""
        return self._image_data

    @image_data.setter
    def image_data(self, value: Union[str, bytes]) -> None:
        self._image_data = value
        self._image_loader = None
        self._image_token = None

    def set_lazy_source(self, loader, token) -> None:
        """图片字节等到用时再由 loader() 取出；token 标识这张原图（没换过图时保持不变）。"""
        self._image_data = None
        self._image_loader = loader
        self._image_token = token

    def __getstate__(self):
        # 复制出来的图片自带字节：原文件之后关闭、另存后重新载入，粘贴出来的图也不会变空
        state = super().__getstate__()
        if state.get("_image_loader") is not None or state.get("_image_token") is not None:
            state["_image_data"] = self.image_data
            state["_image_loader"] = None
            state["_image_token"] = None
        return state

    def image_state(self) -> tuple:
        """代表当前图片内容的标记，不会为此去解码图片。"""
        if self._image_token is not None:
            return ("src",) + tuple(self._image_token)
        data = self._image_data
        return (id(data), len(data) if data is not None else 0)

    def to_operators(self) -> List[str]:
        # 由 pdf_writer 处理图像嵌入和 Do 操作符
        return []

    def contains_point(self, point: Point) -> bool:
        # 简单矩形判断（不考虑裁剪）
        bbox = self.get_transformed_rect()
        return bbox.contains(point)

    def copy(self) -> "ImageItem":
        return copy.deepcopy(self)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({
            "image_path": self.image_data if isinstance(self.image_data, str) else "",
            "image_bytes_len": len(self.image_data) if isinstance(self.image_data, bytes) else 0,
            # 图片字节（截图、签名等）一并带上，复制粘贴后图片不会丢
            "image_b64": (__import__("base64").b64encode(self.image_data).decode("ascii")
                          if isinstance(self.image_data, bytes) and len(self.image_data) < 8_000_000 else ""),
            "keep_aspect_ratio": self.keep_aspect_ratio,
            "clip_rect": self.clip_rect.to_tuple() if self.clip_rect else None,
            "original_size": self.original_size,
        })
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "ImageItem":
        image_data = data.get("image_path", "") or data.get("image_data", b"")
        if not image_data and data.get("image_b64"):
            try:
                image_data = __import__("base64").b64decode(data["image_b64"])
            except Exception:
                image_data = b""
        item = cls(image_data=image_data)
        item.name = data.get("name", "") or ""
        if isinstance(data.get("custom_data"), dict):
            item.custom_data = dict(data["custom_data"])
        item._rect = Rect.from_tuple(data.get("rect", (0, 0, 100, 100)))
        item.rotation = data.get("rotation", 0)
        item.opacity = data.get("opacity", 1.0)
        item.keep_aspect_ratio = data.get("keep_aspect_ratio", True)
        item.original_size = tuple(data.get("original_size", (100, 100)))
        return item


# ----------------------------------------------------------------------
# 形状项（矢量图形）
# ----------------------------------------------------------------------
class ShapeItem(ContentItem):
    """
    可编辑的矢量形状，支持直线、矩形、椭圆、多边形和贝塞尔曲线。
    形状由一系列点（路径）定义，配合 fill/stroke 属性。
    """

    def __init__(self, shape_type: ShapeType = ShapeType.RECTANGLE, **kwargs):
        super().__init__(**kwargs)
        self.shape_type: ShapeType = shape_type
        # 路径点列表（相对对象的局部坐标系，原点为对象矩形左上角）
        self.points: List[Point] = kwargs.get("points", [])
        self.closed: bool = kwargs.get("closed", True)
        self.fill_color: Optional[Tuple[float, float, float]] = kwargs.get("fill_color", None)
        self.stroke_color: Tuple[float, float, float] = kwargs.get("stroke_color", (0, 0, 0))
        self.stroke_width: float = kwargs.get("stroke_width", 1.0)
        self.line_style: str = kwargs.get("line_style", "solid")  # solid, dashed, dotted

    def to_operators(self) -> List[str]:
        return []

    def contains_point(self, point: Point) -> bool:
        # 简化：使用变换后的包围盒判断（对于多边形/曲线，可用更精确的路径测试，此处略）
        bbox = self.get_transformed_rect()
        return bbox.contains(point)

    @property
    def is_fillable(self) -> bool:
        return self.shape_type in (ShapeType.RECTANGLE, ShapeType.ELLIPSE, ShapeType.POLYGON)

    def copy(self) -> "ShapeItem":
        return copy.deepcopy(self)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({
            "shape_type": self.shape_type.value,
            "points": [(p.x, p.y) for p in self.points],
            "closed": self.closed,
            "fill_color": self.fill_color,
            "stroke_color": self.stroke_color,
            "stroke_width": self.stroke_width,
            "line_style": self.line_style,
        })
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "ShapeItem":
        shape_type = ShapeType(data.get("shape_type", "rectangle"))
        item = cls(shape_type=shape_type)
        item._rect = Rect.from_tuple(data.get("rect", (0, 0, 100, 100)))
        item.rotation = data.get("rotation", 0)
        item.opacity = data.get("opacity", 1.0)
        pts = data.get("points", [])
        item.points = [Point(p[0], p[1]) for p in pts]
        item.closed = data.get("closed", True)
        item.fill_color = tuple(data.get("fill_color")) if data.get("fill_color") else None
        item.stroke_color = tuple(data.get("stroke_color", (0, 0, 0)))
        item.stroke_width = data.get("stroke_width", 1.0)
        item.line_style = data.get("line_style", "solid")
        return item


# ----------------------------------------------------------------------
# 公式项
# ----------------------------------------------------------------------
class FormulaItem(ContentItem):
    """
    用 LaTeX 源码表示的数学公式。

    渲染由 rendering.formula_renderer 完成，生成矢量路径或嵌入图像。
    本对象存储 LaTeX 源码及渲染后的数据（可选）。
    """

    def __init__(self, latex_source: str = "", **kwargs):
        super().__init__(**kwargs)
        self.latex_source: str = latex_source
        self.font_size: float = kwargs.get("font_size", 14.0)
        self.color: Tuple[float, float, float] = kwargs.get("color", (0, 0, 0))
        # 渲染后的矢量数据（SVG 路径或 PDF 操作符），由渲染器填充
        self.rendered_data: Optional[Union[str, bytes]] = None

    def to_operators(self) -> List[str]:
        # 实际绘制由 pdf_writer 使用 rendered_data 完成
        return []

    def contains_point(self, point: Point) -> bool:
        bbox = self.get_transformed_rect()
        return bbox.contains(point)

    def copy(self) -> "FormulaItem":
        return copy.deepcopy(self)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({
            "latex_source": self.latex_source,
            "font_size": self.font_size,
            "color": self.color,
        })
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "FormulaItem":
        item = cls(latex_source=data.get("latex_source", ""))
        item._rect = Rect.from_tuple(data.get("rect", (0, 0, 100, 30)))
        item.rotation = data.get("rotation", 0)
        item.opacity = data.get("opacity", 1.0)
        item.font_size = data.get("font_size", 14.0)
        item.color = tuple(data.get("color", (0, 0, 0)))
        return item


# ----------------------------------------------------------------------
# 注释项（高亮、下划线等）
# ----------------------------------------------------------------------
class AnnotationItem(ContentItem):
    """代表文本标记注释（高亮、下划线、删除线）、便签、画笔和图形批注。

    几何数据都相对 rect 左上角记录（单位 pt）：
    - quads：文字标记每一行的矩形；
    - freehand_points：画笔第一笔，或直线 / 箭头的起点和终点；
    - strokes：画笔的其余笔画（从 PDF 读入的多笔墨迹）。
    base_size 记录这些坐标对应的 rect 大小，拖动控制点改变大小后按比例缩放。
    """

    def __init__(self, ann_type: AnnotationType = AnnotationType.HIGHLIGHT, **kwargs):
        ann_type = kwargs.pop("annotation_type", ann_type)
        super().__init__(**kwargs)
        self.annotation_type: AnnotationType = ann_type
        self.color: Tuple[float, float, float] = kwargs.get("color", (1, 1, 0))  # 默认黄色高亮
        # 便签文本，或其它批注附带的说明文字
        self.note_text: str = kwargs.get("note_text", "")
        # 如果是自由画笔，存储路径点
        self.freehand_points: List[Point] = kwargs.get("freehand_points", [])
        self.strokes: List[List[Point]] = kwargs.get("strokes", [])
        self.quads: List[Rect] = kwargs.get("quads", [])
        self.line_width: float = kwargs.get("line_width", 1.5)
        self.fill_color: Optional[Tuple[float, float, float]] = kwargs.get("fill_color", None)
        self.author: str = kwargs.get("author", "")
        self.base_size: Optional[Tuple[float, float]] = kwargs.get("base_size", None)

    # ── 几何换算 ──
    def _scale(self) -> Tuple[float, float]:
        if not self.base_size:
            return 1.0, 1.0
        bw, bh = self.base_size
        sx = self._rect.width / bw if bw > 1e-6 else 1.0
        sy = self._rect.height / bh if bh > 1e-6 else 1.0
        return sx, sy

    def local_strokes(self) -> List[List[Point]]:
        """所有笔画（相对 rect 左上角、已按当前大小缩放）。"""
        sx, sy = self._scale()
        result = []
        for stroke in [self.freehand_points] + list(self.strokes or []):
            if stroke:
                result.append([Point(p.x * sx, p.y * sy) for p in stroke])
        return result

    def page_strokes(self) -> List[List[Point]]:
        """所有笔画（页面坐标）。"""
        ox, oy = self._rect.x, self._rect.y
        return [[Point(ox + p.x, oy + p.y) for p in s] for s in self.local_strokes()]

    def local_quads(self) -> List[Rect]:
        """文字标记的各行矩形（相对 rect 左上角）。没有分行数据时用整个 rect。"""
        if not self.quads:
            return [Rect(0, 0, self._rect.width, self._rect.height)]
        sx, sy = self._scale()
        return [Rect(q.x * sx, q.y * sy, q.width * sx, q.height * sy) for q in self.quads]

    def page_quads(self) -> List[Rect]:
        ox, oy = self._rect.x, self._rect.y
        return [Rect(ox + q.x, oy + q.y, q.width, q.height) for q in self.local_quads()]

    def to_operators(self) -> List[str]:
        return []

    def contains_point(self, point: Point) -> bool:
        bbox = self.get_transformed_rect()
        return bbox.contains(point)

    def copy(self) -> "AnnotationItem":
        return copy.deepcopy(self)


# ----------------------------------------------------------------------
# 表单域项
# ----------------------------------------------------------------------
# 可以填写 / 设计的表单域类型
FORM_FIELD_TYPES = ("text", "checkbox", "radio", "combobox", "listbox")


class FormFieldItem(ContentItem):
    """PDF 表单域（AcroForm widget）：文本框、复选框、单选按钮、下拉列表、列表框。

    - default_value：域的当前值（保存时写进 PDF 的值）。文本框 / 列表是文字；
      复选框 / 单选按钮是选中时的导出值（on_state，如 "Yes"）或 "Off"。
    - options：下拉列表 / 列表框的选项。
    - 从原文件读入的域带有 _src_widget（类型编号, 原名称, 原外框），保存时按它找回
      原来的 widget 并就地修改，名称和类型保持不变，不会重复写入。
    """

    def __init__(self, field_type: str = "text", **kwargs):
        super().__init__(**kwargs)
        self.field_type: str = field_type  # text, checkbox, radio, combobox, listbox, signature, button
        self.field_name: str = kwargs.get("field_name", "")
        self.default_value: str = kwargs.get("default_value", "")
        self.options: List[str] = list(kwargs.get("options", None) or [])
        self.required: bool = bool(kwargs.get("required", False))
        self.read_only: bool = bool(kwargs.get("read_only", False))
        self.multiline: bool = bool(kwargs.get("multiline", False))
        self.on_state: str = kwargs.get("on_state", "Yes") or "Yes"
        self.font_size: float = float(kwargs.get("font_size", 0.0) or 0.0)  # 0 = 自动
        self.tooltip: str = kwargs.get("tooltip", "")

    @property
    def value(self) -> str:
        return self.default_value

    @value.setter
    def value(self, v: str):
        self.default_value = v

    @property
    def is_check(self) -> bool:
        return self.field_type in ("checkbox", "radio")

    @property
    def checked(self) -> bool:
        v = self.default_value
        if isinstance(v, bool):
            return v
        return bool(v) and str(v) not in ("Off", "off", "False", "false", "0")

    def to_operators(self) -> List[str]:
        return []

    def contains_point(self, point: Point) -> bool:
        bbox = self.get_transformed_rect()
        return bbox.contains(point)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({
            "field_type": self.field_type,
            "field_name": self.field_name,
            "value": self.default_value,
            "options": list(self.options),
            "required": self.required,
            "read_only": self.read_only,
            "multiline": self.multiline,
            "on_state": self.on_state,
        })
        return d


# ----------------------------------------------------------------------
# 超链接项
# ----------------------------------------------------------------------
class LinkItem(ContentItem):
    """表示一个可点击的超链接区域（矩形）。"""

    def __init__(self, url: str = "", page_link: Optional[int] = None, **kwargs):
        super().__init__(**kwargs)
        self.url: str = url
        self.page_link: Optional[int] = page_link  # 内部页面跳转
        self.border_color: Optional[Tuple[float, float, float]] = None
        self.border_width: float = 0.0

    def to_operators(self) -> List[str]:
        return []

    def contains_point(self, point: Point) -> bool:
        bbox = self.get_transformed_rect()
        return bbox.contains(point)


# ----------------------------------------------------------------------
# 表格项
# ----------------------------------------------------------------------
class TableItem(ContentItem):
    """可编辑的表格，包含行列数据。"""

    def __init__(self, rows: int = 3, cols: int = 3, **kwargs):
        super().__init__(**kwargs)
        self.rows: int = rows
        self.cols: int = cols
        self.cell_data: List[List[str]] = [
            ["" for _ in range(cols)] for _ in range(rows)
        ]
        self.header_row: bool = kwargs.get("header_row", True)
        self.border_color: Tuple[float, float, float] = kwargs.get("border_color", (0.3, 0.3, 0.3))
        self.border_width: float = kwargs.get("border_width", 0.5)
        self.cell_padding: float = kwargs.get("cell_padding", 4.0)

    def to_operators(self) -> List[str]:
        return []

    def contains_point(self, point: Point) -> bool:
        bbox = self.get_transformed_rect()
        return bbox.contains(point)

    def copy(self) -> "TableItem":
        new = TableItem(rows=self.rows, cols=self.cols)
        new._rect = self._rect
        new.cell_data = [row[:] for row in self.cell_data]
        new.header_row = self.header_row
        new.border_color = self.border_color
        new.border_width = self.border_width
        return new