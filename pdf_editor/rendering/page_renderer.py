"""
页面渲染器：将 PDF 页面与编辑覆盖层合成，输出供 UI 显示的位图。
"""

import logging
from typing import Optional, List, Tuple

import fitz  # PyMuPDF
from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import (
    QImage,
    QPainter,
    QColor,
    QFont,
    QFontDatabase,
    QPen,
    QBrush,
    QPixmap,
    QTransform,
)
from PyQt6.QtWidgets import QGraphicsScene  # 仅用于类型提示，实际不依赖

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
from ..io_utils.mupdf_utils import suppress_mupdf_errors
from ..core import edit_tracking as et
from ..core.fitz_saver import page_for_display
from ..core import placeholders
from ..core import source_fonts
from ..core.page_geometry import display_box

# 已注册到 Qt 的原嵌入字体：字体标识 → 字体族名（None 表示 Qt 读不了）
_qt_families: dict = {}


def _qt_family_for(item) -> Tuple[Optional[str], bool]:
    """改过的原文优先用原字体显示，与保存结果一致。
    返回 (字体族名, 是否原文件嵌入字体)；嵌入字体自带粗细，不能再叠加粗体。"""
    choice = source_fonts.usable_font(item)
    if choice is None:
        return None, False
    if choice.qt_family:
        return choice.qt_family, False
    if choice.key not in _qt_families:
        family = None
        try:
            fid = QFontDatabase.addApplicationFontFromData(choice.buffer)
            if fid >= 0:
                fams = QFontDatabase.applicationFontFamilies(fid)
                family = fams[0] if fams else None
        except Exception:
            family = None
        _qt_families[choice.key] = family
    family = _qt_families[choice.key]
    return family, family is not None

logger = logging.getLogger(__name__)


def _has_widgets(page) -> bool:
    """原页面上有没有表单域（只看第一个，不解析整页）。"""
    fp = getattr(page, "_fitz_page", None)
    if fp is None:
        return False
    try:
        with suppress_mupdf_errors():
            return fp.first_widget is not None
    except Exception:
        return True


def _item_extent(item) -> Tuple[float, float, float, float]:
    """内容项在页面上实际占的范围（按 rotation 绕中心旋转后的外接矩形）。"""
    import math
    r = item.rect
    rot = float(getattr(item, "rotation", 0) or 0) % 360
    if rot < 0.01:
        return (r.x, r.y, r.x + r.width, r.y + r.height)
    cx, cy = r.x + r.width / 2, r.y + r.height / 2
    a = math.radians(rot)
    hw = (abs(r.width * math.cos(a)) + abs(r.height * math.sin(a))) / 2
    hh = (abs(r.width * math.sin(a)) + abs(r.height * math.cos(a))) / 2
    return (cx - hw, cy - hh, cx + hw, cy + hh)


class PageRenderer:
    """
    将单个 PDF 页面（原始内容 + 编辑层）渲染为 QImage。
    """

    def __init__(self, cache: Optional[object] = None):
        self._cache = cache
        self._default_font = QFont("Arial", 12)
        # page -> (页码, 总页数)；由主窗口提供，页眉页脚里的 {page} {total} 显示时用
        self.page_number_of = None
        self._page_in_progress = None
        # 渲染模式: 默认混合模式，编辑修改立即可见
        # "edit" = 纯编辑模式（白底+内容项），"preview" = fitz原始渲染
        # "edit_with_bg" = WPS风格混合模式（原始PDF背景 + 内容项覆盖层）
        self.render_mode: str = "edit_with_bg"
        self.show_original_bg: bool = True  # WPS风格：默认显示原PDF背景
        # 文本覆盖层开启，编辑修改立即可见，背景文字确保WPS一致显示
        self.draw_text_overlay: bool = True
        self.draw_image_overlay: bool = True
        # 是否给每个可编辑对象画虚线框（WPS 默认不画，只在选中时显示）
        self.show_item_bounds: bool = False
        # 跟踪渲染原点偏移（当内容项超出 media_box 时）
        self._page_origin: tuple = (0.0, 0.0)
        # 高亮显示表单域（WPS 式：可填写的区域加浅色底，必填的加红框）
        self.highlight_form_fields: bool = True

    def render_page(self, page: Page, zoom: float = 1.0,
                    mode: Optional[str] = None) -> QImage:
        """
        渲染页面到 QImage。渲染区域 = media_box ∪ 所有内容项边界，
        确保没有任何内容被裁切。同时将实际渲染尺寸存入 page._render_size。
        """
        actual_mode = mode or self.render_mode
        # 未改动的原始内容只在 PDF 背景里显示（不再画成覆盖层），
        # 所以编辑和预览都必须带上背景，否则页面会显示成空白。
        if actual_mode in ("edit", "preview"):
            actual_mode = "edit_with_bg"
        img = self._render_unrotated(page, zoom, actual_mode)
        return self._apply_page_rotation(page, img)

    @staticmethod
    def extra_rotation(page: Page) -> int:
        """用户在编辑器里额外旋转的角度（PDF 原有的 /Rotate 已由 PyMuPDF 渲染处理）。"""
        fp = getattr(page, "_fitz_page", None)
        base = 0
        if fp is not None:
            try:
                base = int(fp.rotation)
            except Exception:
                base = 0
        return (int(getattr(page, "rotation", 0) or 0) - base) % 360

    def _apply_page_rotation(self, page: Page, img: QImage) -> QImage:
        rot = self.extra_rotation(page)
        if not rot or img is None or img.isNull():
            return img
        out = img.transformed(QTransform().rotate(rot), Qt.TransformationMode.SmoothTransformation)
        w, h = getattr(page, "_render_size", (img.width(), img.height()))
        if rot in (90, 270):
            page._render_size = (h, w)
        return out

    def _render_unrotated(self, page: Page, zoom: float, actual_mode: str) -> QImage:

        # 页面区域：原 PDF 页面按 PyMuPDF 的页面范围（已含原 CropBox 和 /Rotate），
        # 新建页按 media_box；在编辑器里裁剪过的页面只显示裁剪框内的部分。
        mb_x0, mb_y0, mb_x1, mb_y1 = display_box(page)
        cropped = bool(getattr(page, "view_crop", None))

        min_x, min_y, max_x, max_y = mb_x0, mb_y0, mb_x1, mb_y1
        if not cropped:
            # 新加的 / 改过的内容拖到页面外时扩大画布，方便拖回来；
            # 未改动的原始内容超出页面的部分在阅读器里本来就看不到，不扩大画布。
            # （裁剪过的页面：裁剪框以外的内容保存后也看不到，显示时一并裁掉）
            # 还没解析的页面不会有改动过的内容（缩略图等预览不必为此去解析页面）
            loaded = getattr(page, "loaded_items", None)
            for it in (loaded() if loaded is not None else page.content_items):
                if not et.needs_overlay(it):
                    continue
                x0, y0, x1, y1 = _item_extent(it)
                min_x, min_y = min(min_x, x0), min(min_y, y0)
                max_x, max_y = max(max_x, x1), max(max_y, y1)

        self._page_origin = (min_x, min_y)
        width_pt = max_x - min_x
        height_pt = max_y - min_y
        
        # 将实际渲染尺寸和原点存入 page，供 canvas 居中与选择覆盖层使用
        page._render_size = (width_pt, height_pt)
        page._render_origin = (min_x, min_y)
        
        img_width = max(1, int(width_pt * zoom))
        img_height = max(1, int(height_pt * zoom))

        if actual_mode == "preview":
            return self._render_pdf_base(page, zoom, img_width, img_height)

        if actual_mode == "edit_with_bg":
            base = self._render_pdf_base(page, zoom, img_width, img_height)
        else:
            base = QImage(img_width, img_height, QImage.Format.Format_ARGB32_Premultiplied)
            base.fill(Qt.GlobalColor.white)

        # 只画改过的和新增的内容；还没解析的页面一定没有改动，不必为了显示去解析
        # （页面上有表单域又要高亮时，得知道域在哪里，才需要解析）
        loaded = getattr(page, "loaded_items", None)
        if (loaded is None or getattr(page, "items_loaded", True)
                or (self.highlight_form_fields and _has_widgets(page))):
            items = page.content_items
        else:
            items = loaded()
        if not items:
            return base
        painter = QPainter(base)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._page_in_progress = page       # 页眉页脚里的页码要知道现在画的是哪一页
        try:
            # 将内容绘制偏移到渲染区域内
            self._draw_content_items(painter, items, zoom)
            if self.highlight_form_fields:
                self._draw_form_highlights(painter, items, zoom)
            # 仅绘制可见覆盖层项的边界（opacity>0.5），透明项不画虚线框
            self._draw_item_bounds(painter, items, zoom)
        finally:
            painter.end()
        return base

    def _render_pdf_base(
        self, page: Page, zoom: float, width: int, height: int
    ) -> QImage:
        """
        利用 PyMuPDF 渲染底层 PDF 页面。

        优先使用 page._fitz_page（从 Document.open 注入）；
        若不可用则渲染空白背景。

        关键：使用完整 MediaBox 作为渲染区域，渲染结果放置在
        扩展画布的 (ox, oy) 偏移处，确保背景与内容项对齐。
        """
        base = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        base.fill(Qt.GlobalColor.white)

        # 有被改动的原始内容时，背景使用“已抹掉改动区域”的页面，避免新旧内容重影
        fitz_page = page_for_display(page)
        if fitz_page is None:
            logger.debug("没有可用的 fitz.Page，将渲染空白背景 + 内容覆盖层")
            return base

        try:
            box = display_box(page)
            with suppress_mupdf_errors():
                mat = fitz.Matrix(zoom, zoom)
                # 渲染页面区域（裁剪过的页面只渲染裁剪框）
                clip = fitz.Rect(*box)
                pix = fitz_page.get_pixmap(matrix=mat, alpha=False, clip=clip)

            # 转换为 QImage
            qimg = QImage(
                pix.samples, pix.width, pix.height, pix.stride,
                QImage.Format.Format_RGB888,
            )
            if qimg.isNull():
                logger.warning("fitz 渲染结果为空，使用空白背景")
                return base

            # 将 fitz 渲染定位到扩展画布的正确偏移位置
            # fitz 渲染使用 media_box 原点；扩展画布从 (ox, oy) 开始
            ox, oy = getattr(self, '_page_origin', (0.0, 0.0))
            # 偏移 = media_box原点 - 扩展画布原点；media_box 通常为 (0,0)
            mb_ox, mb_oy = box[0], box[1]
            offset_x = int((mb_ox - ox) * zoom)
            offset_y = int((mb_oy - oy) * zoom)

            # 绘制背景到扩展画布上
            bg_painter = QPainter(base)
            bg_painter.drawImage(QPointF(offset_x, offset_y), qimg)
            bg_painter.end()

        except Exception as e:
            logger.warning("fitz 页面渲染失败: %s，使用空白背景", e)

        return base

    # ------------------------------------------------------------------
    # 绘制内容项边界
    # ------------------------------------------------------------------
    def _draw_item_bounds(
        self, painter: QPainter, items: List[ContentItem], zoom: float
    ) -> None:
        """仅绘制 opacity>0.5 的内容项边界虚线框。
        解析的原始项 opacity=0，不显示边界避免视觉噪点；
        用户编辑/新增的项 opacity=1，显示边界提示可编辑。"""
        pen = QPen(QColor(180, 180, 180, 80), 0.5, Qt.PenStyle.DotLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        ox, oy = getattr(self, '_page_origin', (0.0, 0.0))
        if not self.show_item_bounds:
            return
        for item in items:
            if not et.needs_overlay(item):
                continue
            rect = item.rect
            x = (rect.x - ox) * zoom
            y = (rect.y - oy) * zoom
            w = rect.width * zoom
            h = rect.height * zoom
            painter.save()
            if item.rotation:
                cx = x + w / 2
                cy = y + h / 2
                painter.translate(cx, cy)
                painter.rotate(item.rotation)
                painter.translate(-cx, -cy)
            painter.drawRect(QRectF(x, y, w, h))
            painter.restore()

    # ------------------------------------------------------------------
    # 绘制编辑覆盖层
    # ------------------------------------------------------------------
    def _draw_content_items(
        self, painter: QPainter, items: List[ContentItem], zoom: float
    ) -> None:
        """按 Z 序绘制所有内容项。
        解析项的 opacity=0（由 fitz 背景渲染），跳过不绘制；
        编辑/新增项的 opacity>0，正常绘制覆盖在 PDF 背景之上。"""
        for item in items:
            # 未修改的原始内容由 PDF 背景显示；改过的和新增的才需要画
            if not et.needs_overlay(item):
                continue
            painter.save()
            try:
                self._apply_item_transform(painter, item, zoom)
                if isinstance(item, TextItem):
                    self._draw_text_item(painter, item, zoom)
                elif isinstance(item, ImageItem):
                    self._draw_image_item(painter, item, zoom)
                elif isinstance(item, ShapeItem):
                    self._draw_shape_item(painter, item, zoom)
                elif isinstance(item, FormulaItem):
                    self._draw_formula_item(painter, item, zoom)
                elif isinstance(item, AnnotationItem):
                    self._draw_annotation_item(painter, item, zoom)
                elif isinstance(item, FormFieldItem):
                    self._draw_form_field_item(painter, item, zoom)
                elif isinstance(item, LinkItem):
                    self._draw_link_item(painter, item, zoom)
                elif isinstance(item, TableItem):
                    self._draw_table_item(painter, item, zoom)
            finally:
                painter.restore()

    def _apply_item_transform(
        self, painter: QPainter, item: ContentItem, zoom: float
    ) -> None:
        """根据内容项的 rect, rotation 设置 painter 变换。
        自动减去渲染原点偏移，确保内容在扩展后的画布上正确对齐。"""
        rect = item.rect
        ox, oy = getattr(self, '_page_origin', (0.0, 0.0))
        x = (rect.x - ox) * zoom
        y = (rect.y - oy) * zoom
        w = rect.width * zoom
        h = rect.height * zoom

        # 移动到对象中心，应用旋转，再移回左上角
        cx = x + w / 2
        cy = y + h / 2
        painter.translate(cx, cy)
        if item.rotation:
            painter.rotate(item.rotation)
        painter.translate(-w / 2, -h / 2)

        # 设置透明度
        opacity = et.effective_opacity(item)
        if opacity < 1.0:
            painter.setOpacity(opacity)

    def _shown_text(self, item: TextItem) -> str:
        """实际显示的文字：页眉页脚里的 {page} {total} {date} {time} 换成内容，和保存出来的一样。"""
        if not placeholders.has_placeholders(item):
            return item.text
        number, total = 1, 1
        resolver = self.page_number_of
        page = getattr(self, "_page_in_progress", None)
        if resolver is not None and page is not None:
            try:
                number, total = resolver(page)
            except Exception:
                pass
        return placeholders.resolve(item.text, number, total)

    def _draw_text_item(
        self, painter: QPainter, item: TextItem, zoom: float
    ) -> None:
        """绘制文本项。原文位置已在背景中抹掉，这里直接画新文字，不再垫白块。
        字号按 1/10 精度缩放，避免整数像素取整导致的字宽偏差。"""
        if not item.text:
            return
        text = self._shown_text(item)
        scale = 10.0
        family, embedded = _qt_family_for(item)
        font = QFont(family or item.font_name)
        font.setPixelSize(max(1, int(round(item.font_size * scale))))
        if not embedded:
            # 原嵌入字体自带粗细/斜体，不能再叠加
            font.setBold(item.bold)
            font.setItalic(item.italic)
        font.setUnderline(bool(getattr(item, "underline", False)))
        font.setStrikeOut(bool(getattr(item, "strikethrough", False)))
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)

        r, g, b = item.font_color
        painter.save()
        painter.scale(zoom / scale, zoom / scale)
        painter.setFont(font)
        painter.setPen(QPen(QColor.fromRgbF(r, g, b)))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        name = getattr(item.alignment, "name", "LEFT")
        if name == "CENTER":
            h_align = Qt.AlignmentFlag.AlignHCenter
        elif name == "RIGHT":
            h_align = Qt.AlignmentFlag.AlignRight
        elif name == "JUSTIFY":
            h_align = Qt.AlignmentFlag.AlignJustify
        else:
            h_align = Qt.AlignmentFlag.AlignLeft

        fm = painter.fontMetrics()
        lines = text.split("\n")
        text_w = max(fm.horizontalAdvance(ln) for ln in lines)
        w = max(item.rect.width * scale, text_w)
        if len(lines) == 1:
            h = max(item.rect.height * scale, fm.height())
            painter.drawText(QRectF(0, 0, w, h), h_align | Qt.AlignmentFlag.AlignTop, text)
        else:
            # 多行：一行一行画，行高 = 字号 × 行距，和保存出来的排法一样
            step = item.font_size * float(item.line_spacing or 1.2) * scale
            for i, line in enumerate(lines):
                painter.drawText(QRectF(0, i * step, w, fm.height()),
                                 h_align | Qt.AlignmentFlag.AlignTop, line)
        painter.restore()

    def _draw_image_item(
        self, painter: QPainter, item: ImageItem, zoom: float
    ) -> None:
        """绘制图像项。"""
        w = item.rect.width * zoom
        h = item.rect.height * zoom

        # 加载图片（可能需要缓存）
        pixmap = self._load_image_pixmap(item)
        if pixmap.isNull():
            # 无法加载时绘制占位矩形
            painter.setBrush(QColor(220, 220, 220))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(QRectF(0, 0, w, h))
            return

        target_rect = QRectF(0, 0, w, h)
        if item.keep_aspect_ratio:
            pixmap = pixmap.scaled(
                int(w), int(h),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            pixmap = pixmap.scaled(
                int(w), int(h),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        painter.drawPixmap(QPointF(0, 0), pixmap)

    def _draw_shape_item(
        self, painter: QPainter, item: ShapeItem, zoom: float
    ) -> None:
        """绘制矢量形状。"""
        w = item.rect.width * zoom
        h = item.rect.height * zoom

        pen = QPen()
        r, g, b = item.stroke_color
        pen.setColor(QColor.fromRgbF(r, g, b))
        pen.setWidthF(item.stroke_width * zoom)
        if item.line_style == "dashed":
            pen.setStyle(Qt.PenStyle.DashLine)
        elif item.line_style == "dotted":
            pen.setStyle(Qt.PenStyle.DotLine)
        else:
            pen.setStyle(Qt.PenStyle.SolidLine)
        painter.setPen(pen)

        if item.fill_color:
            rf, gf, bf = item.fill_color
            painter.setBrush(QColor.fromRgbF(rf, gf, bf))
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)

        # 根据类型绘制
        if item.shape_type == ShapeType.LINE:
            if len(item.points) >= 2:
                p0 = QPointF(item.points[0].x * zoom, item.points[0].y * zoom)
                p1 = QPointF(item.points[1].x * zoom, item.points[1].y * zoom)
                painter.drawLine(p0, p1)
        elif item.shape_type == ShapeType.RECTANGLE:
            painter.drawRect(QRectF(0, 0, w, h))
        elif item.shape_type == ShapeType.ELLIPSE:
            painter.drawEllipse(QRectF(0, 0, w, h))
        elif item.shape_type == ShapeType.POLYGON and len(item.points) >= 3:
            path = self._points_to_qpainterpath(item.points, zoom, item.closed)
            painter.drawPath(path)
        elif item.shape_type == ShapeType.CURVE and len(item.points) >= 3:
            # 绘制贝塞尔曲线（这里简化为折线）
            path = self._points_to_qpainterpath(item.points, zoom, False)
            painter.drawPath(path)

    def _draw_formula_item(
        self, painter: QPainter, item: FormulaItem, zoom: float
    ) -> None:
        """绘制公式。公式渲染结果由 FormulaRenderer 提供，这里仅占位显示。"""
        w = item.rect.width * zoom
        h = item.rect.height * zoom
        # 如果有 rendered_data 且是 SVG/图像，可以绘制；否则显示 LaTeX 源码作为占位
        if item.rendered_data and isinstance(item.rendered_data, bytes):
            # 假设是图像字节，尝试加载
            pix = QPixmap()
            pix.loadFromData(item.rendered_data)
            if not pix.isNull():
                painter.drawPixmap(QRectF(0, 0, w, h).toRect(), pix)
                return
        # 占位：显示灰色矩形和 LaTeX 源码
        painter.setBrush(QColor(240, 240, 240))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRect(QRectF(0, 0, w, h))
        painter.setPen(QPen(Qt.GlobalColor.black))
        font = QFont("Courier", max(8, int(item.font_size * zoom * 0.8)))
        painter.setFont(font)
        painter.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, item.latex_source)

    def _draw_annotation_item(
        self, painter: QPainter, item: AnnotationItem, zoom: float
    ) -> None:
        """绘制批注（坐标原点已在批注外框左上角）。外观尽量与保存后 PDF 阅读器里一致。"""
        draw_annotation(painter, item, zoom)

    def _draw_form_field_item(
        self, painter: QPainter, item: FormFieldItem, zoom: float
    ) -> None:
        """画新加的或改过的表单域（坐标原点已在域的左上角）。外观接近保存后阅读器里的样子。"""
        draw_form_field(painter, item, zoom)

    def _draw_form_highlights(
        self, painter: QPainter, items: List[ContentItem], zoom: float
    ) -> None:
        """高亮显示表单域：浅蓝色底；必填的域加红色边框。"""
        fill = QColor(204, 215, 255, 90)
        for item in items:
            if not isinstance(item, FormFieldItem) or not item.visible:
                continue
            if item.field_type in ("signature", "button"):
                continue
            painter.save()
            try:
                self._apply_item_transform(painter, item, zoom)
                painter.setOpacity(1.0)
                r = QRectF(0, 0, item.rect.width * zoom, item.rect.height * zoom)
                if item.field_type == "radio":
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(fill)
                    painter.drawEllipse(r)
                else:
                    painter.fillRect(r, fill)
                if item.required:
                    painter.setPen(QPen(QColor(220, 40, 40), max(1.0, zoom * 0.8)))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
            finally:
                painter.restore()

    def _draw_link_item(
        self, painter: QPainter, item: LinkItem, zoom: float
    ) -> None:
        """绘制链接矩形框。"""
        w = item.rect.width * zoom
        h = item.rect.height * zoom
        pen = QPen(QColor(0, 0, 255, 100))
        pen.setStyle(Qt.PenStyle.DotLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(0, 0, w, h))

    def _draw_table_item(
        self, painter: QPainter, item: TableItem, zoom: float
    ) -> None:
        """绘制表格：网格线 + 单元格文字。"""
        w = item.rect.width * zoom
        h = item.rect.height * zoom
        rows, cols = item.rows, item.cols
        cell_w = w / cols
        cell_h = h / rows

        # 网格线
        pen = QPen(QColor.fromRgbF(*item.border_color), item.border_width * zoom)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for r in range(rows + 1):
            y = r * cell_h
            painter.drawLine(QPointF(0, y), QPointF(w, y))
        for c in range(cols + 1):
            x = c * cell_w
            painter.drawLine(QPointF(x, 0), QPointF(x, h))

        # 表头背景
        if item.header_row:
            painter.fillRect(QRectF(0, 0, w, cell_h), QColor(230, 235, 245))

        # 单元格文字
        font = QFont("Arial", max(8, int(10 * zoom)))
        painter.setFont(font)
        painter.setPen(QPen(Qt.GlobalColor.black))
        for r in range(rows):
            for c in range(cols):
                text = item.cell_data[r][c] if r < len(item.cell_data) and c < len(item.cell_data[r]) else ""
                if text:
                    painter.drawText(
                        QRectF(c * cell_w + 2, r * cell_h + 2, cell_w - 4, cell_h - 4),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        text
                    )

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _points_to_qpainterpath(
        points: List[Point], zoom: float, closed: bool
    ):
        """将点列表转换为 QPainterPath。"""
        from PyQt6.QtGui import QPainterPath
        path = QPainterPath()
        if not points:
            return path
        first = QPointF(points[0].x * zoom, points[0].y * zoom)
        path.moveTo(first)
        for p in points[1:]:
            path.lineTo(QPointF(p.x * zoom, p.y * zoom))
        if closed:
            path.closeSubpath()
        return path

    def render_item_png(self, item: ContentItem, scale: float = 3.0) -> Optional[bytes]:
        """把单个内容项画成透明背景的 PNG（不含旋转），供保存时兜底使用。"""
        w = max(1, int(item.rect.width * scale))
        h = max(1, int(item.rect.height * scale))
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        try:
            opacity = et.effective_opacity(item)
            if opacity < 1.0:
                painter.setOpacity(opacity)
            if isinstance(item, TextItem):
                self._draw_text_item(painter, item, scale)
            elif isinstance(item, ImageItem):
                self._draw_image_item(painter, item, scale)
            elif isinstance(item, ShapeItem):
                self._draw_shape_item(painter, item, scale)
            elif isinstance(item, FormulaItem):
                self._draw_formula_item(painter, item, scale)
            elif isinstance(item, AnnotationItem):
                self._draw_annotation_item(painter, item, scale)
            elif isinstance(item, TableItem):
                self._draw_table_item(painter, item, scale)
            else:
                return None
        finally:
            painter.end()
        return self._qimage_to_png_bytes(img)

    @staticmethod
    def _load_image_pixmap(item: ImageItem) -> QPixmap:
        """从 ImageItem 加载 QPixmap，支持路径或字节。"""
        pix = QPixmap()
        if isinstance(item.image_data, str):
            pix.load(item.image_data)
        elif isinstance(item.image_data, bytes):
            pix.loadFromData(item.image_data)
        return pix

    @staticmethod
    def _qimage_to_png_bytes(qimg: QImage) -> Optional[bytes]:
        """将 QImage 保存为 PNG 字节流，用于缓存。"""
        ba = bytearray()
        buf = memoryview(ba)
        # PyQt6 的 save 方法需要 QByteArray，使用 QBuffer
        from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        qimg.save(buffer, "PNG")
        return buffer.data().data()  # 返回 bytes

# ----------------------------------------------------------------------
# 批注外观（画布和保存兜底共用）
# ----------------------------------------------------------------------
def _qcolor(rgb, alpha: float = 1.0) -> QColor:
    try:
        r, g, b = [max(0.0, min(1.0, float(c))) for c in rgb[:3]]
    except Exception:
        r, g, b = 1.0, 0.9, 0.2
    return QColor.fromRgbF(r, g, b, alpha)


def draw_annotation(painter: QPainter, item: AnnotationItem, zoom: float) -> None:
    """在 painter 当前坐标系（原点 = 批注外框左上角，1pt = zoom 像素）里画出批注。"""
    from PyQt6.QtGui import QPainterPath, QPolygonF
    t = item.annotation_type
    color = _qcolor(item.color)
    width_pt = max(0.3, float(getattr(item, "line_width", 1.5) or 1.5))
    w = item.rect.width * zoom
    h = item.rect.height * zoom

    if t == AnnotationType.HIGHLIGHT:
        # 与 PDF 阅读器一致：正片叠底，不会盖住文字
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        for q in item.local_quads():
            painter.drawRect(QRectF(q.x * zoom, q.y * zoom, q.width * zoom, q.height * zoom))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    elif t in (AnnotationType.UNDERLINE, AnnotationType.STRIKEOUT):
        for q in item.local_quads():
            thick = max(0.6, q.height / 14.0) * zoom
            pen = QPen(color)
            pen.setWidthF(max(1.0, thick))
            painter.setPen(pen)
            if t == AnnotationType.UNDERLINE:
                y = (q.y + q.height) * zoom - thick
            else:
                y = (q.y + q.height * 0.55) * zoom
            painter.drawLine(QPointF(q.x * zoom, y), QPointF((q.x + q.width) * zoom, y))
    elif t == AnnotationType.NOTE:
        # 便签图标：带折角的小方块 + 几道横线
        size = min(w, h)
        x0 = (w - size) / 2
        y0 = (h - size) / 2
        fold = size * 0.28
        path = QPainterPath()
        path.moveTo(x0, y0)
        path.lineTo(x0 + size - fold, y0)
        path.lineTo(x0 + size, y0 + fold)
        path.lineTo(x0 + size, y0 + size)
        path.lineTo(x0, y0 + size)
        path.closeSubpath()
        painter.setBrush(color)
        painter.setPen(QPen(color.darker(160), max(1.0, 0.8 * zoom)))
        painter.drawPath(path)
        painter.setPen(QPen(color.darker(220), max(1.0, 0.8 * zoom)))
        for i in range(3):
            ly = y0 + size * (0.38 + i * 0.18)
            painter.drawLine(QPointF(x0 + size * 0.2, ly), QPointF(x0 + size * 0.8, ly))
    elif t == AnnotationType.FREEHAND:
        pen = QPen(QBrush(color), max(1.0, width_pt * zoom), Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for stroke in item.local_strokes():
            if len(stroke) >= 2:
                painter.drawPolyline(QPolygonF([QPointF(p.x * zoom, p.y * zoom) for p in stroke]))
    elif t in (AnnotationType.RECTANGLE, AnnotationType.ELLIPSE):
        lw = width_pt * zoom
        painter.setPen(QPen(QBrush(color), max(1.0, lw)))
        if item.fill_color:
            painter.setBrush(_qcolor(item.fill_color))
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
        r = QRectF(lw / 2, lw / 2, max(1.0, w - lw), max(1.0, h - lw))
        if t == AnnotationType.RECTANGLE:
            painter.drawRect(r)
        else:
            painter.drawEllipse(r)
    elif t in (AnnotationType.LINE, AnnotationType.ARROW):
        strokes = item.local_strokes()
        if not strokes or len(strokes[0]) < 2:
            return
        p0 = QPointF(strokes[0][0].x * zoom, strokes[0][0].y * zoom)
        p1 = QPointF(strokes[0][-1].x * zoom, strokes[0][-1].y * zoom)
        pen = QPen(QBrush(color), max(1.0, width_pt * zoom), Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(p0, p1)
        if t == AnnotationType.ARROW:
            draw_arrow_head(painter, p0, p1, max(6.0, width_pt * 4) * zoom)


def draw_form_field(painter: QPainter, item: FormFieldItem, zoom: float) -> None:
    """在 painter 当前坐标系（原点 = 域外框左上角，1pt = zoom 像素）里画表单域。"""
    from PyQt6.QtGui import QPainterPath
    from ..core import form_data
    w = item.rect.width * zoom
    h = item.rect.height * zoom
    r = QRectF(0, 0, w, h)
    border = QPen(QColor(110, 110, 110), max(1.0, zoom * 0.75))
    ftype = item.field_type
    if ftype in ("signature", "button"):
        painter.setPen(QPen(QColor(120, 120, 120), 1, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(255, 255, 255, 120))
        painter.drawRect(r)
        painter.setPen(QColor(90, 90, 90))
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter,
                         form_data.TYPE_LABELS.get(ftype, ftype))
        return
    if ftype == "radio":
        side = min(w, h)
        c = QRectF((w - side) / 2, (h - side) / 2, side, side)
        painter.setPen(border)
        painter.setBrush(QColor(255, 255, 255))
        painter.drawEllipse(c.adjusted(0.5, 0.5, -0.5, -0.5))
        if form_data.is_checked(item):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(30, 30, 30))
            d = side * 0.26
            painter.drawEllipse(c.adjusted(d, d, -d, -d))
        return
    painter.setPen(border)
    painter.setBrush(QColor(255, 255, 255))
    painter.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
    if ftype == "checkbox":
        if form_data.is_checked(item):
            path = QPainterPath()
            path.moveTo(w * 0.2, h * 0.52)
            path.lineTo(w * 0.42, h * 0.75)
            path.lineTo(w * 0.8, h * 0.25)
            pen = QPen(QColor(30, 30, 30), max(1.2, min(w, h) * 0.12),
                       Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        return
    size_pt = float(item.font_size or 0) or max(6.0, min(12.0, item.rect.height * 0.62))
    font = QFont()
    font.setPixelSize(max(1, int(round(size_pt * zoom))))
    painter.setFont(font)
    painter.setPen(QColor(0, 0, 0))
    pad = 2.0 * zoom
    value = "" if item.default_value is None else str(item.default_value)
    if ftype == "listbox":
        line_h = size_pt * 1.25 * zoom
        y = pad * 0.5
        for opt in item.options or []:
            if y + line_h > h + 0.5:
                break
            row = QRectF(0, y, w, line_h)
            if opt == value:
                painter.fillRect(row.adjusted(1, 0, -1, 0), QColor(153, 193, 241))
            painter.drawText(row.adjusted(pad, 0, -pad, 0),
                             int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), opt)
            y += line_h
        return
    text_rect = r.adjusted(pad, 0, -pad, 0)
    if ftype == "combobox":
        aw = min(h, w * 0.3)
        text_rect.setRight(w - aw - pad)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(90, 90, 90))
        cx, cy, a = w - aw / 2, h / 2, aw * 0.18
        from PyQt6.QtGui import QPolygonF
        painter.drawPolygon(QPolygonF([QPointF(cx - a, cy - a * 0.5), QPointF(cx + a, cy - a * 0.5),
                                       QPointF(cx, cy + a * 0.6)]))
        painter.restore()
    if not value:
        return
    if ftype == "text" and item.multiline:
        flags = int(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft) | int(Qt.TextFlag.TextWordWrap)
        painter.drawText(text_rect.adjusted(0, pad * 0.5, 0, 0), flags, value)
    else:
        fm = painter.fontMetrics()
        shown = fm.elidedText(value.replace("\n", " "), Qt.TextElideMode.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), shown)


def draw_arrow_head(painter: QPainter, p0: QPointF, p1: QPointF, length: float) -> None:
    """在 p1 处画一个开口箭头（两条斜线）。"""
    import math
    dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return
    ang = math.atan2(dy, dx)
    for da in (math.radians(150), -math.radians(150)):
        painter.drawLine(p1, QPointF(p1.x() + length * math.cos(ang + da),
                                     p1.y() + length * math.sin(ang + da)))
