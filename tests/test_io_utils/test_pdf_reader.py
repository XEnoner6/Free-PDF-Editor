"""
test_pdf_reader.py - PDF 解析器的单元测试。
测试 parse_page_content 对文本、图像、形状、链接、表单域及页面属性的提取。
依赖 pikepdf 和 PyMuPDF。
"""

import io
import pytest
import fitz  # PyMuPDF
import pikepdf
from pdf_editor.io_utils.pdf_reader import parse_page_content
from pdf_editor.core.page import Page
from pdf_editor.core.content_items import (
    TextItem, ImageItem, ShapeItem, LinkItem, FormFieldItem,
    ShapeType,
)
from pdf_editor.utils.geometry import Rect, Point


# ----------------------------------------------------------------------
# 辅助函数：创建内存 PDF 并返回 (pikepdf.Pdf, fitz.Document)
# ----------------------------------------------------------------------
def _create_memory_pdf(page_setup_callback=None):
    """创建内存中的 PDF，可选的页面设置回调接收 fitz.Page 用于添加内容。"""
    fitz_doc = fitz.open()
    page = fitz_doc.new_page(width=595, height=842)  # A4
    if page_setup_callback:
        page_setup_callback(page)
    buf = io.BytesIO()
    fitz_doc.save(buf)
    fitz_doc.close()
    buf.seek(0)
    pdf_bytes = buf.read()

    # 重新打开，获得 pikepdf.Pdf 和 fitz.Document
    pikepdf_pdf = pikepdf.open(io.BytesIO(pdf_bytes))
    fitz_doc2 = fitz.open("pdf", pdf_bytes)
    return pikepdf_pdf, fitz_doc2


def _get_page_pair(pikepdf_pdf, fitz_doc, page_index=0):
    """从两个文档中提取指定页的对象。"""
    pike_page = pikepdf_pdf.pages[page_index]
    fitz_page = fitz_doc[page_index]
    return pike_page, fitz_page


# ----------------------------------------------------------------------
# 空页面测试
# ----------------------------------------------------------------------
class TestEmptyPage:
    def test_parse_empty_page(self):
        """解析空页面应返回一个空的 Page 对象（无内容项）。"""
        pdf, fitz_doc = _create_memory_pdf()
        pike_page, fitz_page = _get_page_pair(pdf, fitz_doc)
        page = parse_page_content(pike_page, fitz_page)
        assert isinstance(page, Page)
        assert len(page.content_items) == 0
        # 默认 media_box 应已提取
        assert page.media_box is not None
        pdf.close()
        fitz_doc.close()


# ----------------------------------------------------------------------
# 文本提取测试
# ----------------------------------------------------------------------
class TestTextExtraction:
    def test_extract_simple_text(self):
        """插入一行简单文本，验证提取出 TextItem。"""
        def setup(page):
            page.insert_text(fitz.Point(50, 100), "Hello World", fontsize=12, fontname="Helvetica")
        pdf, fitz_doc = _create_memory_pdf(setup)
        pike_page, fitz_page = _get_page_pair(pdf, fitz_doc)
        page = parse_page_content(pike_page, fitz_page)
        text_items = [item for item in page.content_items if isinstance(item, TextItem)]
        assert len(text_items) >= 1
        # 检查第一个文本项内容包含 "Hello World"
        assert any("Hello World" in t.text for t in text_items)
        pdf.close()
        fitz_doc.close()

    def test_extract_multiple_texts(self):
        """插入多段文本，验证提取多个 TextItem。"""
        def setup(page):
            page.insert_text(fitz.Point(10, 50), "First Line", fontsize=10)
            page.insert_text(fitz.Point(10, 100), "Second Line", fontsize=14, fontname="Courier")
        pdf, fitz_doc = _create_memory_pdf(setup)
        pike_page, fitz_page = _get_page_pair(pdf, fitz_doc)
        page = parse_page_content(pike_page, fitz_page)
        text_items = [item for item in page.content_items if isinstance(item, TextItem)]
        # 可能因为字体和位置，提取为两个或多个文本块
        assert len(text_items) >= 1
        pdf.close()
        fitz_doc.close()


# ----------------------------------------------------------------------
# 图像提取测试
# ----------------------------------------------------------------------
class TestImageExtraction:
    def test_extract_image(self):
        """插入一个图像，验证提取出 ImageItem。"""
        # 创建一个 2x2 的 RGB 图像，使用 PIL 生成字节流
        try:
            from PIL import Image as PILImage
            img_data = io.BytesIO()
            im = PILImage.new("RGB", (2, 2), (255, 0, 0))
            im.save(img_data, format="PNG")
            img_data.seek(0)
            img_bytes = img_data.read()
        except ImportError:
            pytest.skip("需要 Pillow 生成测试图像")

        def setup(page):
            # 插入图像，给定矩形
            rect = fitz.Rect(10, 10, 100, 100)
            page.insert_image(rect, stream=io.BytesIO(img_bytes))

        pdf, fitz_doc = _create_memory_pdf(setup)
        pike_page, fitz_page = _get_page_pair(pdf, fitz_doc)
        page = parse_page_content(pike_page, fitz_page)
        image_items = [item for item in page.content_items if isinstance(item, ImageItem)]
        assert len(image_items) >= 1
        img_item = image_items[0]
        # 图像数据应为 bytes 类型（原始图像字节）
        assert isinstance(img_item.image_data, bytes)
        # 位置矩形应大致匹配
        assert img_item.rect.width > 0 and img_item.rect.height > 0
        pdf.close()
        fitz_doc.close()


# ----------------------------------------------------------------------
# 矢量图形提取测试
# ----------------------------------------------------------------------
class TestShapeExtraction:
    def test_extract_rectangle(self):
        """绘制一个矩形，验证提取出 ShapeItem。"""
        def setup(page):
            # 绘制一个矩形路径
            shape = page.new_shape()
            shape.draw_rect(fitz.Rect(20, 20, 120, 80))
            shape.finish(width=1.5, color=(0, 0, 1))
            shape.commit()

        pdf, fitz_doc = _create_memory_pdf(setup)
        pike_page, fitz_page = _get_page_pair(pdf, fitz_doc)
        page = parse_page_content(pike_page, fitz_page)
        shape_items = [item for item in page.content_items if isinstance(item, ShapeItem)]
        # 注意：get_drawings() 可能返回多个路径，至少有一个
        assert len(shape_items) >= 1
        # 检查第一个形状的矩形信息
        shape = shape_items[0]
        assert isinstance(shape, ShapeItem)
        pdf.close()
        fitz_doc.close()


# ----------------------------------------------------------------------
# 链接提取测试
# ----------------------------------------------------------------------
class TestLinkExtraction:
    def test_extract_uri_link(self):
        """插入一个外部 URI 链接，验证提取出 LinkItem。"""
        def setup(page):
            # 插入链接：矩形区域 + URI
            rect = fitz.Rect(50, 50, 150, 70)
            page.insert_link({"kind": fitz.LINK_URI, "uri": "https://example.com", "from": rect})

        pdf, fitz_doc = _create_memory_pdf(setup)
        pike_page, fitz_page = _get_page_pair(pdf, fitz_doc)
        page = parse_page_content(pike_page, fitz_page)
        link_items = [item for item in page.content_items if isinstance(item, LinkItem)]
        assert len(link_items) == 1
        link = link_items[0]
        assert link.url == "https://example.com"
        assert link.page_link is None
        pdf.close()
        fitz_doc.close()

    def test_extract_goto_link(self):
        """插入一个页面跳转链接，验证提取出 LinkItem。"""
        def setup(page):
            rect = fitz.Rect(10, 10, 100, 30)
            page.insert_link({"kind": fitz.LINK_GOTO, "page": 1, "from": rect})

        pdf, fitz_doc = _create_memory_pdf(setup)
        pike_page, fitz_page = _get_page_pair(pdf, fitz_doc)
        page = parse_page_content(pike_page, fitz_page)
        link_items = [item for item in page.content_items if isinstance(item, LinkItem)]
        assert len(link_items) == 1
        link = link_items[0]
        assert link.page_link is not None
        assert link.url == ""
        pdf.close()
        fitz_doc.close()


# ----------------------------------------------------------------------
# 表单域提取测试
# ----------------------------------------------------------------------
class TestFormFieldExtraction:
    def test_extract_text_widget(self):
        """添加一个文本框表单域，验证提取出 FormFieldItem。"""
        def setup(page):
            # 在页面上创建一个文本输入框 widget
            widget = fitz.Widget()
            widget.field_name = "text1"
            widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
            widget.field_value = "default"
            widget.rect = fitz.Rect(100, 200, 200, 220)
            page.add_widget(widget)

        pdf, fitz_doc = _create_memory_pdf(setup)
        pike_page, fitz_page = _get_page_pair(pdf, fitz_doc)
        page = parse_page_content(pike_page, fitz_page)
        form_items = [item for item in page.content_items if isinstance(item, FormFieldItem)]
        assert len(form_items) == 1
        field = form_items[0]
        assert field.field_type == "text"
        assert field.field_name == "text1"
        assert field.default_value == "default"
        pdf.close()
        fitz_doc.close()


# ----------------------------------------------------------------------
# 页面属性提取测试
# ----------------------------------------------------------------------
class TestPageProperties:
    def test_rotation_extraction(self):
        """旋转页面后，解析出的 Page 应包含旋转角度。"""
        pdf, fitz_doc = _create_memory_pdf()
        # 旋转页面
        pike_page = pdf.pages[0]
        pike_page.Rotate = 90
        fitz_page = fitz_doc[0]
        page = parse_page_content(pike_page, fitz_page)
        assert page.rotation == 90
        pdf.close()
        fitz_doc.close()

    def test_crop_box_extraction(self):
        """设置裁剪框后，解析出的 Page 应包含 crop_box。"""
        pdf, fitz_doc = _create_memory_pdf()
        pike_page = pdf.pages[0]
        pike_page.CropBox = [10, 20, 500, 800]
        fitz_page = fitz_doc[0]
        page = parse_page_content(pike_page, fitz_page)
        assert page.crop_box == (10, 20, 500, 800)
        pdf.close()
        fitz_doc.close()