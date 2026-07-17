"""
PDF 内容流生成器：根据内容项列表生成 PDF 页面内容流（字节）。
支持文本、图像、形状、公式（作为图像）、注释、表单域、链接等绘制指令。
坐标系约定：传入的 content_items 使用屏幕坐标（原点左上角，y 轴向下），
生成内容流时会自动转换为 PDF 坐标（原点左下角，y 轴向上）。
"""

import io
import logging
from typing import List, Optional, Tuple

from ..core.content_items import (
    ContentItem,
    TextItem,
    ImageItem,
    ShapeItem,
    FormulaItem,
    AnnotationItem,
    FormFieldItem,
    LinkItem,
    TableItem,
    ShapeType,
    AnnotationType,
)
from ..core.page import Page
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)

# 资源名称计数器（用于生成内容流时分配默认资源名）
_font_counter = 0
_image_counter = 0

def _reset_counters():
    global _font_counter, _image_counter
    _font_counter = 0
    _image_counter = 0

def _next_font_name() -> str:
    global _font_counter
    name = f"/F{_font_counter}"
    _font_counter += 1
    return name

def _next_image_name() -> str:
    global _image_counter
    name = f"/Im{_image_counter}"
    _image_counter += 1
    return name


# ── PDF 文本编码 ───────────────────────────────────────────────────────

def _is_ascii_text(text: str) -> bool:
    """检查文本是否全部为可打印 ASCII 字符（PDF literal string 安全字符）。"""
    return all(32 <= ord(c) <= 126 for c in text)


def _encode_pdf_text(text: str, is_cid: bool = False) -> bytes:
    """
    将文本编码为 PDF 内容流中的文本操作数。

    - CID/Type0 字体 (is_cid=True): 始终使用 hex string，2 字节 big-endian
      Unicode 编码（无 BOM），兼容 Identity-H CMap。
    - 标准 Type1 字体 (is_cid=False):
      - 纯 ASCII: literal string  `(escaped text)`
      - 含非 ASCII (中文等): hex string with UTF-16BE + BOM  `<FEFFXXXX>`
    """
    if not text:
        return b"()"

    if is_cid:
        # CID 字体 (Identity-H): 每个字符编码为 2 字节 big-endian Unicode
        # 不使用 BOM，因为 CID 值直接对应 Unicode 码点
        hex_parts = []
        for ch in text:
            cp = ord(ch)
            hex_parts.append(f"{cp:04X}")
        return f"<{''.join(hex_parts)}>".encode("ascii")

    if _is_ascii_text(text):
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        return f"({escaped})".encode("ascii")
    else:
        # 非 CID 字体 + 非 ASCII: UTF-16BE with BOM, hex string
        utf16 = text.encode("utf-16-be")
        bom = b"\xfe\xff"
        hex_str = (bom + utf16).hex().upper()
        return f"<{hex_str}>".encode("ascii")


# ── 辅助：写浮点数到流 ─────────────────────────────────────────────────

def _wf(buf: io.BytesIO, fmt: str, *args) -> None:
    """将格式化字符串以 ASCII 写入 BytesIO 缓冲区。"""
    buf.write((fmt % args).encode("ascii"))


def _ws(buf: io.BytesIO, s: str) -> None:
    """将 ASCII 字符串写入缓冲区。"""
    buf.write(s.encode("ascii"))


# ── 主入口 ─────────────────────────────────────────────────────────────

def generate_content_stream(
    content_items: List[ContentItem],
    media_box: Optional[Tuple[float, float, float, float]] = None,
    resource_mapping: Optional[dict] = None,
) -> bytes:
    """
    根据内容项列表生成 PDF 页面内容流。

    Args:
        content_items: 页面上的可编辑对象列表（按 Z 序排列）。
        media_box: 页面的媒体框 (llx, lly, urx, ury)，用于坐标转换。
        resource_mapping: 可选的外部资源映射，用于指定特定内容项的资源名称。

    Returns:
        PDF 内容流字节（未压缩）。
    """
    _reset_counters()
    if media_box is None:
        page_height = 842.0
    else:
        page_height = float(media_box[3]) - float(media_box[1])

    buf = io.BytesIO()
    _ws(buf, "q\n")

    for item in content_items:
        if not item.visible:
            continue
        _ws(buf, "q\n")

        # 坐标转换：屏幕坐标 → PDF 坐标
        x_screen = item.rect.x
        y_screen = item.rect.y
        w = item.rect.width
        h = item.rect.height
        x_pdf = x_screen
        y_pdf = page_height - y_screen - h

        # 旋转
        if item.rotation != 0:
            cx = x_pdf + w / 2
            cy = y_pdf + h / 2
            _wf(buf, "1 0 0 1 %.3f %.3f cm\n", cx, cy)
            _wf(buf, "%.3f rotate\n", item.rotation)
            _wf(buf, "1 0 0 1 %.3f %.3f cm\n", -cx, -cy)

        resource_info = {}
        if resource_mapping and id(item) in resource_mapping:
            resource_info = resource_mapping[id(item)]

        if isinstance(item, TextItem):
            _draw_text(buf, item, x_pdf, y_pdf, w, h, resource_info)
        elif isinstance(item, ImageItem):
            if "image" in resource_info or resource_mapping is None:
                _draw_image(buf, item, x_pdf, y_pdf, w, h, resource_info)
        elif isinstance(item, ShapeItem):
            _draw_shape(buf, item, x_pdf, y_pdf, w, h)
        elif isinstance(item, FormulaItem):
            if "image" in resource_info or resource_mapping is None:
                _draw_formula(buf, item, x_pdf, y_pdf, w, h, resource_info)
        elif isinstance(item, AnnotationItem):
            _draw_annotation(buf, item, x_pdf, y_pdf, w, h)
        elif isinstance(item, FormFieldItem):
            pass
        elif isinstance(item, LinkItem):
            pass
        elif isinstance(item, TableItem):
            _draw_table(buf, item, x_pdf, y_pdf, w, h, page_height)

        _ws(buf, "Q\n")

    _ws(buf, "Q\n")
    return buf.getvalue()


# ── 具体绘制子函数 ─────────────────────────────────────────────────────

def _draw_text(
    buf: io.BytesIO,
    item: TextItem,
    x: float, y: float, w: float, h: float,
    resource_info: dict,
) -> None:
    """写入文本绘制指令。"""
    font_name = resource_info.get("font", _next_font_name())
    is_cid = resource_info.get("is_cid", False)
    fs = item.font_size
    r, g, b = item.font_color
    _wf(buf, "%.3f %.3f %.3f rg\n", r, g, b)

    _ws(buf, "BT\n")
    _wf(buf, "%s %.3f Tf\n", font_name, fs)
    _wf(buf, "1 0 0 1 %.3f %.3f Tm\n", x, y)

    # 编码文本：CID 字体使用 hex(无BOM)，Type1 字体按需使用 literal/hex
    text_operand = _encode_pdf_text(item.text, is_cid=is_cid)
    buf.write(text_operand)
    _ws(buf, " Tj\n")
    _ws(buf, "ET\n")


def _draw_image(
    buf: io.BytesIO,
    item: ImageItem,
    x: float, y: float, w: float, h: float,
    resource_info: dict,
) -> None:
    """写入图像绘制指令。"""
    img_name = resource_info.get("image", _next_image_name())
    _ws(buf, "q\n")
    _wf(buf, "%.3f %.3f %.3f %.3f re W n\n", x, y, w, h)
    _wf(buf, "%s Do\n", img_name)
    _ws(buf, "Q\n")


def _draw_shape(
    buf: io.BytesIO,
    item: ShapeItem,
    x: float, y: float, w: float, h: float,
) -> None:
    """写入矢量图形绘制指令。"""
    sr, sg, sb = item.stroke_color
    _wf(buf, "%.3f %.3f %.3f RG\n", sr, sg, sb)
    _wf(buf, "%.3f w\n", item.stroke_width)

    if item.fill_color:
        fr, fg, fb = item.fill_color
        _wf(buf, "%.3f %.3f %.3f rg\n", fr, fg, fb)
    else:
        _ws(buf, "0 g\n")

    if item.shape_type == ShapeType.LINE:
        if len(item.points) >= 2:
            p0 = item.points[0]
            p1 = item.points[1]
            _wf(buf, "%.3f %.3f m\n", x + p0.x, y + p0.y)
            _wf(buf, "%.3f %.3f l\n", x + p1.x, y + p1.y)
            _ws(buf, "S\n")
    elif item.shape_type == ShapeType.RECTANGLE:
        _wf(buf, "%.3f %.3f %.3f %.3f re\n", x, y, w, h)
        _ws(buf, "B\n" if item.fill_color else "S\n")
    elif item.shape_type == ShapeType.ELLIPSE:
        cx = x + w / 2
        cy = y + h / 2
        rx = w / 2
        ry = h / 2
        k = 0.5522847498
        _wf(buf, "%.3f %.3f m\n", cx + rx, cy)
        _wf(buf, "%.3f %.3f %.3f %.3f %.3f %.3f c\n",
            cx + rx, cy + k * ry, cx + k * rx, cy + ry, cx, cy + ry)
        _wf(buf, "%.3f %.3f %.3f %.3f %.3f %.3f c\n",
            cx - k * rx, cy + ry, cx - rx, cy + k * ry, cx - rx, cy)
        _wf(buf, "%.3f %.3f %.3f %.3f %.3f %.3f c\n",
            cx - rx, cy - k * ry, cx - k * rx, cy - ry, cx, cy - ry)
        _wf(buf, "%.3f %.3f %.3f %.3f %.3f %.3f c\n",
            cx + k * rx, cy - ry, cx + rx, cy - k * ry, cx + rx, cy)
        _ws(buf, "B\n" if item.fill_color else "S\n")
    elif item.shape_type in (ShapeType.POLYGON, ShapeType.CURVE):
        if not item.points:
            return
        p0 = item.points[0]
        _wf(buf, "%.3f %.3f m\n", x + p0.x, y + p0.y)
        for pt in item.points[1:]:
            _wf(buf, "%.3f %.3f l\n", x + pt.x, y + pt.y)
        if item.closed:
            _ws(buf, "h\n")
        _ws(buf, "B\n" if item.fill_color else "S\n")


def _draw_formula(
    buf: io.BytesIO,
    item: FormulaItem,
    x: float, y: float, w: float, h: float,
    resource_info: dict,
) -> None:
    """公式作为图像绘制。"""
    img_name = resource_info.get("image", _next_image_name())
    _ws(buf, "q\n")
    _wf(buf, "%.3f %.3f %.3f %.3f re W n\n", x, y, w, h)
    _wf(buf, "%s Do\n", img_name)
    _ws(buf, "Q\n")


def _draw_annotation(
    buf: io.BytesIO,
    item: AnnotationItem,
    x: float, y: float, w: float, h: float,
) -> None:
    """绘制注释外观。"""
    r, g, b = item.color
    _wf(buf, "%.3f %.3f %.3f rg\n", r, g, b)
    if item.annotation_type == AnnotationType.HIGHLIGHT:
        _wf(buf, "%.3f %.3f %.3f %.3f re f\n", x, y, w, h)
    elif item.annotation_type == AnnotationType.UNDERLINE:
        sw = getattr(item, 'stroke_width', 1)
        _wf(buf, "%.3f w\n", sw)
        _wf(buf, "%.3f %.3f %.3f RG\n", r, g, b)
        _wf(buf, "%.3f %.3f m\n", x, y)
        _wf(buf, "%.3f %.3f l\n", x + w, y)
        _ws(buf, "S\n")
    elif item.annotation_type == AnnotationType.STRIKEOUT:
        mid_y = y + h / 2
        _wf(buf, "%.3f %.3f m\n", x, mid_y)
        _wf(buf, "%.3f %.3f l\n", x + w, mid_y)
        _ws(buf, "S\n")
    elif item.annotation_type == AnnotationType.NOTE:
        _wf(buf, "%.3f %.3f %.3f %.3f re B\n", x, y, w, h)
    elif item.annotation_type == AnnotationType.FREEHAND:
        if not item.freehand_points:
            return
        _wf(buf, "%.3f %.3f %.3f RG\n", r, g, b)
        _ws(buf, "1 w\n")
        p0 = item.freehand_points[0]
        _wf(buf, "%.3f %.3f m\n", x + p0.x, y + p0.y)
        for pt in item.freehand_points[1:]:
            _wf(buf, "%.3f %.3f l\n", x + pt.x, y + pt.y)
        _ws(buf, "S\n")


def _draw_table(
    buf: io.BytesIO,
    item: TableItem,
    x: float, y: float, w: float, h: float,
    page_height: float,
) -> None:
    """写入表格绘制指令。"""
    rows, cols = item.rows, item.cols
    if rows <= 0 or cols <= 0:
        return
    cell_w = w / cols
    cell_h = h / rows

    r, g, b = item.border_color
    bw = item.border_width
    _wf(buf, "%.3f %.3f %.3f RG\n", r, g, b)
    _wf(buf, "%.3f w\n", bw)

    for ri in range(rows + 1):
        ly = y + h - ri * cell_h
        _wf(buf, "%.3f %.3f m\n", x, ly)
        _wf(buf, "%.3f %.3f l\n", x + w, ly)
        _ws(buf, "S\n")

    for ci in range(cols + 1):
        lx = x + ci * cell_w
        _wf(buf, "%.3f %.3f m\n", lx, y)
        _wf(buf, "%.3f %.3f l\n", lx, y + h)
        _ws(buf, "S\n")

    if item.header_row and rows > 0:
        _ws(buf, "0.90 0.92 0.96 rg\n")
        _wf(buf, "%.3f %.3f %.3f %.3f re f\n", x, y + h - cell_h, w, cell_h)

    _ws(buf, "0 0 0 rg\n")
    for ri in range(rows):
        for ci in range(cols):
            text = ""
            if ri < len(item.cell_data) and ci < len(item.cell_data[ri]):
                text = item.cell_data[ri][ci]
            if not text:
                continue
            _ws(buf, "BT\n")
            _ws(buf, "/F0 10 Tf\n")
            tx = x + ci * cell_w + item.cell_padding
            ty = y + h - (ri + 1) * cell_h + item.cell_padding
            _wf(buf, "1 0 0 1 %.3f %.3f Tm\n", tx, ty)
            text_operand = _encode_pdf_text(text)
            buf.write(text_operand)
            _ws(buf, " Tj\n")
            _ws(buf, "ET\n")
