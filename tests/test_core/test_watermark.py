"""
test_watermark.py - 水印模块的单元测试。
测试文字水印、图片水印的添加、移除、平铺、属性修改及撤销/重做。
"""

import pytest
from pdf_editor.core.watermark import WatermarkEngine
from pdf_editor.core.content_items import TextItem, ImageItem
from pdf_editor.core.operators import CommandHistory
from pdf_editor.core.page import Page
from pdf_editor.utils.geometry import Rect, Point

# 检查 PIL 是否可用，以便决定是否执行图片水印测试
try:
    from PIL import Image as PILImage
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


# 生成一个极小的有效 PNG 图片字节流（1x1 红色），用于图片水印测试
def _create_minimal_png() -> bytes:
    if HAS_PIL:
        import io
        img = PILImage.new("RGB", (1, 1), color=(255, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    else:
        # 如果 PIL 不可用，返回一个任意的字节序列，但会触发 get_image_size 返回 (0,0)
        return b'\x89PNG\r\n\x1a\n'  # 假 PNG 头，get_image_size 可能失败


@pytest.fixture
def page(empty_document):
    """返回一个干净的页面（有默认媒体框）。"""
    return empty_document.pages[0]


@pytest.fixture
def watermark_engine(empty_document, history):
    """创建 WatermarkEngine 实例。"""
    return WatermarkEngine(empty_document, history)


# ======================================================================
# 文字水印测试
# ======================================================================
class TestTextWatermark:
    def test_add_single_text_watermark(self, watermark_engine, page, history):
        """添加单个文字水印，应创建一个 TextItem 并标记为水印。"""
        items = watermark_engine.add_text_watermark(
            page, "Confidential", tiled=False
        )
        assert len(items) == 1
        item = items[0]
        assert isinstance(item, TextItem)
        assert item.text == "Confidential"
        assert item.custom_data.get("is_watermark") is True
        assert item.locked is True
        assert item.opacity == 0.3  # 默认值
        assert item.rotation == 45.0
        assert item in page.content_items
        # 一次复合命令，历史应有一条记录
        assert history.can_undo

    def test_add_text_watermark_tiled(self, watermark_engine, page, history):
        """平铺文字水印应创建多个 TextItem。"""
        items = watermark_engine.add_text_watermark(
            page, "TILE", tiled=True, spacing_x=200, spacing_y=200
        )
        # A4 页面默认大小 595x842，文字水印大约 200x200 间距，应产生多个项
        assert len(items) > 1
        for item in items:
            assert item.custom_data.get("is_watermark") is True
            assert item.text == "TILE"

    def test_undo_add_text_watermark(self, watermark_engine, page, history):
        """撤销添加水印应移除所有创建的水印项。"""
        items = watermark_engine.add_text_watermark(page, "UndoMe", tiled=False)
        assert len(page.content_items) == 1
        history.undo()
        assert len(page.content_items) == 0

    def test_undo_tiled_text_watermark(self, watermark_engine, page, history):
        """撤销平铺水印应一次移除全部水印项。"""
        watermark_engine.add_text_watermark(page, "TILE", tiled=True,
                                            spacing_x=300, spacing_y=300)
        count_before = len(page.content_items)
        assert count_before > 1
        history.undo()
        assert len(page.content_items) == 0

    def test_remove_text_watermarks(self, watermark_engine, page, history):
        """remove_watermarks 应移除所有标记为水印的 TextItem，且可撤销。"""
        watermark_engine.add_text_watermark(page, "W1", tiled=True,
                                            spacing_x=400, spacing_y=400)
        added_count = len(page.content_items)
        removed = watermark_engine.remove_watermarks(page)
        assert removed == added_count
        assert len(page.content_items) == 0
        # 撤销删除
        history.undo()
        assert len(page.content_items) == added_count
        # 再次删除（确认都是水印）
        watermark_engine.remove_watermarks(page)
        assert len(page.content_items) == 0


# ======================================================================
# 图片水印测试
# ======================================================================
@pytest.mark.skipif(not HAS_PIL, reason="需要 Pillow 处理图片尺寸")
class TestImageWatermark:
    def test_add_single_image_watermark(self, watermark_engine, page, history):
        """添加单个图片水印应创建一个 ImageItem 并标记为水印。"""
        img_data = _create_minimal_png()
        items = watermark_engine.add_image_watermark(
            page, img_data, scale=0.2, tiled=False
        )
        assert len(items) == 1
        item = items[0]
        assert isinstance(item, ImageItem)
        assert item.custom_data.get("is_watermark") is True
        assert item.locked is True
        assert item.opacity == 0.3
        assert item.rotation == 45.0
        assert item in page.content_items
        assert history.can_undo

    def test_add_image_watermark_tiled(self, watermark_engine, page, history):
        """平铺图片水印应创建多个 ImageItem。"""
        img_data = _create_minimal_png()
        items = watermark_engine.add_image_watermark(
            page, img_data, scale=0.2, tiled=True, spacing_x=200, spacing_y=200
        )
        assert len(items) > 1
        for item in items:
            assert item.custom_data.get("is_watermark") is True

    def test_undo_add_image_watermark(self, watermark_engine, page, history):
        """撤销图片水印添加应移除所有项。"""
        img_data = _create_minimal_png()
        watermark_engine.add_image_watermark(page, img_data, scale=0.2, tiled=False)
        assert len(page.content_items) == 1
        history.undo()
        assert len(page.content_items) == 0

    def test_remove_image_watermarks(self, watermark_engine, page, history):
        """移除图片水印并测试撤销。"""
        img_data = _create_minimal_png()
        watermark_engine.add_image_watermark(page, img_data, scale=0.2,
                                             tiled=True, spacing_x=400, spacing_y=400)
        added = len(page.content_items)
        removed = watermark_engine.remove_watermarks(page)
        assert removed == added
        assert len(page.content_items) == 0
        history.undo()
        assert len(page.content_items) == added


# ======================================================================
# 混合水印测试
# ======================================================================
class TestMixedWatermarks:
    def test_remove_watermarks_removes_both_types(self, watermark_engine, page, history):
        """移除水印应能同时移除文字和图片水印。"""
        # 添加文字水印
        watermark_engine.add_text_watermark(page, "text", tiled=False)
        # 如果有 PIL 则添加图片水印，否则只测试文字
        if HAS_PIL:
            img_data = _create_minimal_png()
            watermark_engine.add_image_watermark(page, img_data, scale=0.2, tiled=False)
        total_before = len(page.content_items)
        removed = watermark_engine.remove_watermarks(page)
        assert removed == total_before
        assert len(page.content_items) == 0
        history.undo()
        assert len(page.content_items) == total_before

    def test_remove_watermarks_does_not_affect_non_watermark_items(self, watermark_engine, page, history):
        """移除水印不应影响非水印内容。"""
        from pdf_editor.core.content_items import TextItem as Txt
        # 添加普通文本
        normal = Txt(text="Normal", rect=Rect(10, 10, 100, 20))
        page.add_item(normal)
        # 添加文字水印
        watermark_engine.add_text_watermark(page, "WM", tiled=False)
        assert len(page.content_items) == 2
        removed = watermark_engine.remove_watermarks(page)
        assert removed == 1
        assert normal in page.content_items
        assert len(page.content_items) == 1


# ======================================================================
# 属性修改测试
# ======================================================================
class TestWatermarkProperties:
    def test_set_opacity(self, watermark_engine, page, history):
        items = watermark_engine.add_text_watermark(page, "test", tiled=False)
        item = items[0]
        watermark_engine.set_opacity(item, 0.8)
        assert item.opacity == 0.8
        history.undo()
        assert item.opacity == 0.3

    def test_set_rotation(self, watermark_engine, page, history):
        items = watermark_engine.add_text_watermark(page, "test", tiled=False)
        item = items[0]
        watermark_engine.set_rotation(item, 90.0)
        assert item.rotation == 90.0
        history.undo()
        assert item.rotation == 45.0

    def test_set_text(self, watermark_engine, page, history):
        items = watermark_engine.add_text_watermark(page, "old", tiled=False)
        item = items[0]
        watermark_engine.set_text(item, "new")
        assert item.text == "new"
        history.undo()
        assert item.text == "old"

    @pytest.mark.skipif(not HAS_PIL, reason="需要 Pillow")
    def test_set_image_data(self, watermark_engine, page, history):
        img_data = _create_minimal_png()
        items = watermark_engine.add_image_watermark(page, img_data, scale=0.2, tiled=False)
        item = items[0]
        new_data = b"new_image_data"
        watermark_engine.set_image_data(item, new_data)
        assert item.image_data == new_data
        history.undo()
        assert item.image_data == img_data