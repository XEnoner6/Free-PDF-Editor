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

logger = logging.getLogger(__name__)


class PageRenderer:
    """
    将单个 PDF 页面（原始内容 + 编辑层）渲染为 QImage。
    """

    def __init__(self, cache: Optional[object] = None):
        self._cache = cache
        self._default_font = QFont("Arial", 12)
        # 渲染模式: 默认纯编辑模式（白底+内容项），修改即所见
        # "edit" = 纯编辑模式（白底+内容项），"preview" = fitz原始渲染
        # "edit_with_bg" = 混合模式（原始PDF背景 + 内容项覆盖层）
        self.render_mode: str = "edit"
        self.show_original_bg: bool = False
        # 文本覆盖层开启，编辑修改立即可见
        self.draw_text_overlay: bool = True
        self.draw_image_overlay: bool = True

    def render_page(self, page: Page, zoom: float = 1.0,
                    mode: Optional[str] = None) -> QImage:
        """
        渲染页面到 QImage。渲染区域 = media_box ∪ 所有内容项边界，
        确保没有任何内容被裁切。同时将实际渲染尺寸存入 page._render_size。
        """
        actual_mode = mode or self.render_mode
        if actual_mode == "edit" and self.show_original_bg:
            actual_mode = "edit_with_bg"

        media_box = page.media_box or (0, 0, 595.28, 841.89)
        mb_x0, mb_y0 = media_box[0], media_box[1]
        mb_x1, mb_y1 = media_box[2], media_box[3]

        if page.content_items:
            min_x = min(mb_x0, min(it.rect.x for it in page.content_items if it.visible))
            min_y = min(mb_y0, min(it.rect.y for it in page.content_items if it.visible))
            max_x = max(mb_x1, max(it.rect.x + it.rect.width for it in page.content_items if it.visible))
            max_y = max(mb_y1, max(it.rect.y + it.rect.height for it in page.content_items if it.visible))
        else:
            min_x, min_y, max_x, max_y = mb_x0, mb_y0, mb_x1, mb_y1

        self._page_origin = (min_x, min_y)
        width_pt = max_x - min_x
        height_pt = max_y - min_y
        
        # 将实际渲染尺寸存入 page，供 canvas 居中计算使用
        page._render_size = (width_pt, height_pt)
        
        img_width = max(1, int(width_pt * zoom))
        img_height = max(1, int(height_pt * zoom))

        if actual_mode == "preview":
            return self._render_pdf_base(page, zoom, img_width, img_height)

        if actual_mode == "edit_with_bg":
            base = self._render_pdf_base(page, zoom, img_width, img_height)
        else:
            base = QImage(img_width, img_height, QImage.Format.Format_ARGB32_Premultiplied)
            base.fill(Qt.GlobalColor.white)

        painter = QPainter(base)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        try:
            # 将内容绘制偏移到渲染区域内
            self._draw_content_items(painter, page.content_items, zoom)
            if self.draw_text_overlay:
                self._draw_item_bounds(painter, page.content_items, zoom)
        finally:
            painter.end()
        return base

    def _render_pdf_base(
        self, page: Page, zoom: float, width: int, height: int
    ) -> QImage:
        """
        利用 PyMuPDF 渲染底层 PDF 页面。

        优先使用 page._fitz_page（从 Document.open 注入）；
        若不可用则渲染空白背景，后续由内容项覆盖层补充显示。
        
        关键：使用完整的 MediaBox 作为渲染区域，确保与内容项坐标一致。
        当 CropBox 原点非零时，若按 CropBox 渲染会导致背景与内容项偏移。
        """
        base = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        base.fill(Qt.GlobalColor.white)

        # 尝试获取原始 PDF 页面渲染
        fitz_page = getattr(page, "_fitz_page", None)
        if fitz_page is None:
            logger.debug("没有可用的 fitz.Page，将渲染空白背景 + 内容覆盖层")
            return base

        try:
            # 使用 PyMuPDF 渲染到像素缓冲区
            with suppress_mupdf_errors():
                mat = fitz.Matrix(zoom, zoom)
                # 使用完整的 media_box 作为裁剪区域，确保与内容项坐标对齐
                # 避免 CropBox 原点偏移导致的显示错位
                if page.media_box:
                    clip = fitz.Rect(
                        page.media_box[0], page.media_box[1],
                        page.media_box[2], page.media_box[3]
                    )
                else:
                    clip = None
                pix = fitz_page.get_pixmap(matrix=mat, alpha=False, clip=clip)
            # 将 fitz pixmap 转换为 QImage
            qimg = QImage(
                pix.samples,
                pix.width,
                pix.height,
                pix.stride,
                QImage.Format.Format_RGB888,
            )
            if qimg.isNull():
                logger.warning("fitz 渲染结果为空，使用空白背景")
                return base
            # 深拷贝，避免 fitz 缓冲区释放导致悬空指针
            base = qimg.copy()
            # 如果实际渲染尺寸与预期不同，记录警告
            if base.width() != width or base.height() != height:
                logger.debug(
                    "渲染尺寸与预期不同: 预期 (%d, %d), 实际 (%d, %d)",
                    width, height, base.width(), base.height()
                )
        except Exception as e:
            logger.warning("fitz 页面渲染失败: %s，使用空白背景", e)

        return base

    # ------------------------------------------------------------------
    # 绘制内容项边界
    # ------------------------------------------------------------------
    def _draw_item_bounds(
        self, painter: QPainter, items: List[ContentItem], zoom: float
    ) -> None:
        """为每个内容项绘制淡灰色虚线边框，提示可编辑区域。"""
        pen = QPen(QColor(180, 180, 180, 80), 0.5, Qt.PenStyle.DotLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        ox, oy = getattr(self, '_page_origin', (0.0, 0.0))
        for item in items:
            if not item.visible:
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
        在 edit_with_bg 模式下，文本覆盖层默认关闭以避免与原始 PDF 文字重叠，
        图像/形状覆盖层仍然绘制以支持用户添加的元素。
        """
        for item in items:
            if not item.visible:
                continue
            # 混合模式下跳过文本覆盖层，避免与原 PDF 文字重叠
            if isinstance(item, TextItem) and not self.draw_text_overlay:
                continue
            if isinstance(item, ImageItem) and not self.draw_image_overlay:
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
        if item.opacity < 1.0:
            painter.setOpacity(item.opacity)

    def _draw_text_item(
        self, painter: QPainter, item: TextItem, zoom: float
    ) -> None:
        """绘制文本项 — 保证任意缩放可读，完整显示无裁切。"""
        w = item.rect.width * zoom
        h = item.rect.height * zoom

        # 最小可读字号：等效 6pt，确保低缩放也能看清
        font_size_px = max(6, int(item.font_size * zoom))
        font = QFont(item.font_name, font_size_px)
        font.setBold(item.bold)
        font.setItalic(item.italic)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        painter.setFont(font)

        r, g, b = item.font_color
        painter.setPen(QPen(QColor.fromRgbF(r, g, b)))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # 对齐方式
        if item.alignment.name == "CENTER":
            align = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextSingleLine
        elif item.alignment.name == "RIGHT":
            align = (Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    | Qt.TextFlag.TextSingleLine)
        else:
            align = (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                    | Qt.TextFlag.TextSingleLine)

        # 测量实际渲染宽度，确保完整显示
        fm = painter.fontMetrics()
        qt_w = fm.horizontalAdvance(item.text) + 8
        qt_h = fm.height() + 4

        render_w = max(w, qt_w)
        render_h = max(h, qt_h)
        rectf = QRectF(0, 0, render_w, render_h)
        painter.drawText(rectf, align, item.text)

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
        """绘制注释覆盖。"""
        w = item.rect.width * zoom
        h = item.rect.height * zoom
        rectf = QRectF(0, 0, w, h)

        if item.annotation_type == AnnotationType.HIGHLIGHT:
            r, g, b = item.color
            painter.fillRect(rectf, QColor.fromRgbF(r, g, b, item.opacity))
        elif item.annotation_type == AnnotationType.UNDERLINE:
            pen = QPen(QColor.fromRgbF(*item.color))
            pen.setWidthF(2 * zoom)
            painter.setPen(pen)
            painter.drawLine(QPointF(0, h), QPointF(w, h))
        elif item.annotation_type == AnnotationType.STRIKEOUT:
            pen = QPen(QColor.fromRgbF(*item.color))
            pen.setWidthF(2 * zoom)
            painter.setPen(pen)
            painter.drawLine(QPointF(0, h / 2), QPointF(w, h / 2))
        elif item.annotation_type == AnnotationType.NOTE:
            # 便签图标
            painter.setBrush(QColor.fromRgbF(*item.color, 0.8))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(rectf)
            if item.note_text:
                painter.setPen(QPen(Qt.GlobalColor.black))
                painter.drawText(rectf, Qt.AlignmentFlag.AlignCenter, item.note_text[:20])
        elif item.annotation_type == AnnotationType.FREEHAND:
            pen = QPen(QColor.fromRgbF(*item.color))
            pen.setWidthF(2 * zoom)
            painter.setPen(pen)
            pts = [QPointF(p.x * zoom, p.y * zoom) for p in item.freehand_points]
            if len(pts) >= 2:
                # 用折线近似
                for i in range(len(pts) - 1):
                    painter.drawLine(pts[i], pts[i + 1])

    def _draw_form_field_item(
        self, painter: QPainter, item: FormFieldItem, zoom: float
    ) -> None:
        """绘制表单域占位符。"""
        w = item.rect.width * zoom
        h = item.rect.height * zoom
        rectf = QRectF(0, 0, w, h)
        pen = QPen(QColor(100, 100, 100))
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(255, 255, 255, 100))
        painter.drawRect(rectf)
        painter.setPen(QPen(Qt.GlobalColor.black))
        painter.drawText(rectf, Qt.AlignmentFlag.AlignCenter, f"[{item.field_type}]")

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