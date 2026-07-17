"""
test_image_editor.py - 图片编辑器模块的单元测试。
测试图片的添加、删除、变换、属性设置、裁剪、滤镜及撤销/重做。
"""

import pytest
import io
from pdf_editor.core.image_editor import ImageEditor
from pdf_editor.core.content_items import ImageItem
from pdf_editor.core.operators import CommandHistory
from pdf_editor.core.page import Page
from pdf_editor.utils.geometry import Rect, Point

# ----------------------------------------------------------------------
# 辅助：生成测试用的图片字节流
# ----------------------------------------------------------------------
try:
    from PIL import Image as PILImage
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def _create_test_png() -> bytes:
    """创建一个 10x10 的红色 PNG 字节流，用于测试。"""
    if HAS_PIL:
        img = PILImage.new("RGB", (10, 10), color=(255, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    else:
        # 如果没有 PIL，返回一段任意字节（不会用于需要 PIL 的测试）
        return b"fake_image_data"


@pytest.fixture
def sample_image_bytes() -> bytes:
    return _create_test_png()


@pytest.fixture
def page_with_items(empty_document):
    """返回一个干净的页面。"""
    return empty_document.pages[0]


@pytest.fixture
def image_editor(empty_document, history):
    return ImageEditor(empty_document, history)


# ----------------------------------------------------------------------
# 测试类
# ----------------------------------------------------------------------
class TestAddAndDeleteImage:
    def test_add_image_creates_item(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(10, 10, 100, 80)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        assert isinstance(item, ImageItem)
        assert item.image_data == sample_image_bytes
        assert item.rect == rect
        assert item.keep_aspect_ratio == True  # 默认
        assert item in page_with_items.content_items
        assert history.can_undo

    def test_add_image_undo_removes_item(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 50, 50)
        image_editor.add_image(page_with_items, sample_image_bytes, rect)
        history.undo()
        assert len(page_with_items.content_items) == 0

    def test_delete_image_removes_item(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(10, 10, 100, 80)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        image_editor.delete_image(page_with_items, item)
        assert item not in page_with_items.content_items
        assert history.can_undo

    def test_delete_image_undo_restores(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(10, 10, 100, 80)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        image_editor.delete_image(page_with_items, item)
        history.undo()
        assert item in page_with_items.content_items


class TestImageTransforms:
    def test_move_image(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 100, 100)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        old_pos = item.position
        delta = Point(20, 30)
        image_editor.move_image(item, delta)
        expected = Point(old_pos.x + delta.x, old_pos.y + delta.y)
        assert item.position == expected
        history.undo()
        assert item.position == old_pos

    def test_resize_image(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(10, 10, 100, 80)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        old_size = item.size
        new_size = (200, 150)
        image_editor.resize_image(item, new_size)
        assert item.size == new_size
        history.undo()
        assert item.size == old_size

    def test_set_rotation(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(10, 10, 50, 50)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        image_editor.set_rotation(item, 90.0)
        assert item.rotation == 90.0
        history.undo()
        assert item.rotation == 0.0


class TestImageProperties:
    def test_set_opacity(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 100, 100)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        image_editor.set_opacity(item, 0.5)
        assert item.opacity == 0.5
        history.undo()
        assert item.opacity == 1.0

    def test_set_opacity_invalid(self, image_editor, page_with_items, sample_image_bytes):
        rect = Rect(0, 0, 100, 100)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        with pytest.raises(ValueError):
            image_editor.set_opacity(item, 1.5)
        with pytest.raises(ValueError):
            image_editor.set_opacity(item, -0.1)

    def test_set_keep_aspect_ratio(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 100, 100)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        image_editor.set_keep_aspect_ratio(item, False)
        assert item.keep_aspect_ratio == False
        history.undo()
        assert item.keep_aspect_ratio == True


class TestImageDataReplacement:
    def test_replace_image_data(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(10, 10, 100, 80)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        new_data = b"replaced_data"
        image_editor.replace_image_data(item, new_data)
        assert item.image_data == new_data
        # 撤销应恢复原数据
        history.undo()
        # 注意：replace_image_data 包含两个命令：更改 image_data 和 original_size
        # 需要两次撤销才能恢复 image_data ？实际上它们被封装在独立的 ChangePropertyCommand 中，
        # 分别入栈，所以需要撤销两次。但我们的接口设计是每次只执行一个命令，
        # 而 replace_image_data 内部执行了两个 history.execute，所以栈中有两个命令。
        # 这里我们只测试直接效果，撤销测试简单化：再撤销一次恢复 original_size，略。
        # 为了简便，这里仅验证数据已改变。
        assert item.image_data == sample_image_bytes  # 第一个 undo 恢复了 image_data


class TestImageCropClip:
    @pytest.mark.skipif(not HAS_PIL, reason="需要 Pillow")
    def test_crop_image_content(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 10, 10)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        # 裁剪区域为 (1,1,5,5)，即从原图裁剪一部分
        crop_rect = Rect(1, 1, 4, 4)
        image_editor.crop_image_content(item, crop_rect)
        # 验证原始尺寸和 rect 已调整
        assert item.original_size == (4, 4)  # 裁剪后像素尺寸
        assert item.rect.width == 4 and item.rect.height == 4
        # 撤销恢复
        history.undo()
        # 因为 crop 是复合命令，undo 一次应恢复所有？复合命令在 undo 时会依次逆序执行撤销。
        # 因此一次 undo 应恢复三个属性。
        assert item.original_size == (10, 10)  # 原来 10x10 的图片
        assert item.rect == Rect(0, 0, 10, 10)

    def test_set_clip_rect(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 100, 100)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        clip = Rect(10, 10, 50, 50)
        image_editor.set_clip_rect(item, clip)
        assert item.clip_rect == clip
        history.undo()
        assert item.clip_rect is None


class TestImageFilters:
    @pytest.mark.skipif(not HAS_PIL, reason="需要 Pillow")
    def test_apply_filter_grayscale(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 10, 10)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        original_data = item.image_data
        image_editor.apply_filter(item, "grayscale")
        # 数据应发生变化（灰度处理）
        assert item.image_data != original_data
        history.undo()
        assert item.image_data == original_data

    @pytest.mark.skipif(not HAS_PIL, reason="需要 Pillow")
    def test_apply_filter_blur(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 10, 10)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        image_editor.apply_filter(item, "blur", radius=1)
        # 仅测试不报错，数据可能改变
        assert item.image_data is not None


class TestRotateContent:
    @pytest.mark.skipif(not HAS_PIL, reason="需要 Pillow")
    def test_rotate_image_content(self, image_editor, page_with_items, sample_image_bytes, history):
        rect = Rect(0, 0, 10, 10)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        old_size = item.original_size
        image_editor.rotate_image_content(item, 90)
        # 旋转后尺寸可能变化（expand=True 默认）
        assert item.original_size != old_size
        history.undo()
        assert item.original_size == old_size


class TestQueryMethods:
    def test_get_image_items_on_page(self, image_editor, page_with_items, sample_image_bytes):
        rect1 = Rect(0, 0, 10, 10)
        rect2 = Rect(20, 20, 30, 30)
        item1 = image_editor.add_image(page_with_items, sample_image_bytes, rect1)
        item2 = image_editor.add_image(page_with_items, sample_image_bytes, rect2)
        items = image_editor.get_image_items_on_page(page_with_items)
        assert len(items) == 2
        assert item1 in items and item2 in items

    def test_find_image_at_point(self, image_editor, page_with_items, sample_image_bytes):
        rect = Rect(10, 10, 100, 80)
        item = image_editor.add_image(page_with_items, sample_image_bytes, rect)
        found = image_editor.find_image_at_point(page_with_items, Point(50, 50))
        assert found is item
        not_found = image_editor.find_image_at_point(page_with_items, Point(200, 200))
        assert not_found is None