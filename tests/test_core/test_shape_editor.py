"""
test_shape_editor.py - 图形编辑器模块的单元测试。
测试矢量图形的添加、删除、变换、样式设置、路径点操作及撤销/重做。
"""

import pytest
from pdf_editor.core.shape_editor import ShapeEditor
from pdf_editor.core.content_items import ShapeItem, ShapeType
from pdf_editor.core.operators import CommandHistory
from pdf_editor.core.page import Page
from pdf_editor.utils.geometry import Rect, Point


@pytest.fixture
def page_with_items(empty_document):
    """返回一个干净的页面。"""
    return empty_document.pages[0]


@pytest.fixture
def shape_editor(empty_document, history):
    """创建一个 ShapeEditor 实例，绑定到空文档和历史。"""
    return ShapeEditor(empty_document, history)


class TestAddAndDeleteShape:
    def test_add_shape_creates_item(self, shape_editor, page_with_items, history):
        """添加矩形应创建 ShapeItem 并加入页面。"""
        rect = Rect(10, 10, 200, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        assert isinstance(item, ShapeItem)
        assert item.shape_type == ShapeType.RECTANGLE
        assert item.rect == rect
        # 默认点应该根据类型自动生成
        assert len(item.points) > 0
        assert item in page_with_items.content_items
        assert history.can_undo

    def test_add_shape_undo_removes_item(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        shape_editor.add_shape(page_with_items, ShapeType.ELLIPSE, rect)
        history.undo()
        assert len(page_with_items.content_items) == 0

    def test_delete_shape_removes_item(self, shape_editor, page_with_items, history):
        rect = Rect(10, 10, 80, 60)
        item = shape_editor.add_shape(page_with_items, ShapeType.LINE, rect)
        shape_editor.delete_shape(page_with_items, item)
        assert item not in page_with_items.content_items
        assert history.can_undo

    def test_delete_shape_undo_restores(self, shape_editor, page_with_items, history):
        rect = Rect(5, 5, 150, 150)
        item = shape_editor.add_shape(page_with_items, ShapeType.POLYGON, rect)
        shape_editor.delete_shape(page_with_items, item)
        history.undo()
        assert item in page_with_items.content_items


class TestShapeTransforms:
    def test_move_shape(self, shape_editor, page_with_items, history):
        rect = Rect(10, 10, 100, 80)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        old_pos = item.position
        delta = Point(30, 40)
        shape_editor.move_shape(item, delta)
        expected = Point(old_pos.x + delta.x, old_pos.y + delta.y)
        assert item.position == expected
        history.undo()
        assert item.position == old_pos

    def test_resize_shape(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.ELLIPSE, rect)
        old_size = item.size
        new_size = (200, 150)
        shape_editor.resize_shape(item, new_size)
        assert item.size == new_size
        history.undo()
        assert item.size == old_size

    def test_scale_shape(self, shape_editor, page_with_items, history):
        """等比例缩放应同时改变 rect 和 points 的坐标。"""
        rect = Rect(10, 10, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        old_rect = item.rect
        old_points = [Point(p.x, p.y) for p in item.points]
        shape_editor.scale_shape(item, 2.0, 0.5)
        # rect 尺寸缩放
        assert item.rect.width == old_rect.width * 2.0
        assert item.rect.height == old_rect.height * 0.5
        # points 也应缩放（局部坐标）
        for new_p, old_p in zip(item.points, old_points):
            assert new_p.x == old_p.x * 2.0
            assert new_p.y == old_p.y * 0.5
        history.undo()
        assert item.rect == old_rect
        assert item.points == old_points


class TestShapeStyle:
    def test_set_fill_color(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect,
                                      fill_color=(1, 0, 0))
        shape_editor.set_fill_color(item, (0, 1, 0))
        assert item.fill_color == (0, 1, 0)
        history.undo()
        assert item.fill_color == (1, 0, 0)

    def test_set_fill_color_none(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect,
                                      fill_color=(1, 0, 0))
        shape_editor.set_fill_color(item, None)
        assert item.fill_color is None
        history.undo()
        assert item.fill_color == (1, 0, 0)

    def test_set_stroke_color(self, shape_editor, page_with_items, history):
        rect = Rect(10, 10, 50, 50)
        item = shape_editor.add_shape(page_with_items, ShapeType.LINE, rect)
        shape_editor.set_stroke_color(item, (0.2, 0.3, 0.4))
        assert item.stroke_color == (0.2, 0.3, 0.4)
        history.undo()
        assert item.stroke_color == (0, 0, 0)  # 默认黑色

    def test_set_stroke_width(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 80, 80)
        item = shape_editor.add_shape(page_with_items, ShapeType.ELLIPSE, rect)
        shape_editor.set_stroke_width(item, 5.0)
        assert item.stroke_width == 5.0
        history.undo()
        assert item.stroke_width == 1.0

    def test_set_stroke_width_invalid(self, shape_editor, page_with_items):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        with pytest.raises(ValueError):
            shape_editor.set_stroke_width(item, 0)
        with pytest.raises(ValueError):
            shape_editor.set_stroke_width(item, -2)

    def test_set_line_style(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        shape_editor.set_line_style(item, "dashed")
        assert item.line_style == "dashed"
        history.undo()
        assert item.line_style == "solid"

    def test_set_line_style_invalid(self, shape_editor, page_with_items):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        with pytest.raises(ValueError):
            shape_editor.set_line_style(item, "double")

    def test_set_opacity(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 50, 50)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        shape_editor.set_opacity(item, 0.3)
        assert item.opacity == 0.3
        history.undo()
        assert item.opacity == 1.0

    def test_set_opacity_invalid(self, shape_editor, page_with_items):
        rect = Rect(0, 0, 50, 50)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        with pytest.raises(ValueError):
            shape_editor.set_opacity(item, 1.5)

    def test_set_rotation(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        shape_editor.set_rotation(item, 45.0)
        assert item.rotation == 45.0
        history.undo()
        assert item.rotation == 0.0

    def test_set_shape_type(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        shape_editor.set_shape_type(item, ShapeType.ELLIPSE)
        assert item.shape_type == ShapeType.ELLIPSE
        history.undo()
        assert item.shape_type == ShapeType.RECTANGLE

    def test_set_shape_style_batch(self, shape_editor, page_with_items, history):
        """批量修改样式应作为一次复合命令，撤销一次恢复所有。"""
        rect = Rect(10, 10, 150, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        original = (item.fill_color, item.stroke_color, item.stroke_width, item.line_style, item.opacity)
        shape_editor.set_shape_style(
            item,
            fill_color=(0.1, 0.2, 0.3),
            stroke_color=(0.9, 0.8, 0.7),
            stroke_width=3.0,
            line_style="dotted",
            opacity=0.5,
        )
        assert item.fill_color == (0.1, 0.2, 0.3)
        assert item.stroke_color == (0.9, 0.8, 0.7)
        assert item.stroke_width == 3.0
        assert item.line_style == "dotted"
        assert item.opacity == 0.5
        history.undo()
        assert (item.fill_color, item.stroke_color, item.stroke_width, item.line_style, item.opacity) == original


class TestPathPoints:
    def test_add_point(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.POLYGON, rect)
        old_len = len(item.points)
        shape_editor.add_point(item, Point(30, 40))
        assert len(item.points) == old_len + 1
        assert item.points[-1] == Point(30, 40)
        history.undo()
        assert len(item.points) == old_len

    def test_add_point_at_index(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.POLYGON, rect)
        # 默认多边形有3个点（三角形）
        shape_editor.add_point(item, Point(10, 10), index=1)
        assert item.points[1] == Point(10, 10)
        assert len(item.points) == 4

    def test_remove_point(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.POLYGON, rect)
        # 默认三角形
        original_points = list(item.points)
        shape_editor.remove_point(item, 0)
        assert len(item.points) == len(original_points) - 1
        history.undo()
        assert item.points == original_points

    def test_remove_point_invalid_index(self, shape_editor, page_with_items):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.POLYGON, rect)
        with pytest.raises(ValueError):
            shape_editor.remove_point(item, 10)

    def test_move_point(self, shape_editor, page_with_items, history):
        rect = Rect(0, 0, 200, 200)
        item = shape_editor.add_shape(page_with_items, ShapeType.POLYGON, rect)
        old_point = item.points[0]
        shape_editor.move_point(item, 0, Point(50, 60))
        assert item.points[0] == Point(50, 60)
        history.undo()
        assert item.points[0] == old_point

    def test_move_point_invalid_index(self, shape_editor, page_with_items):
        rect = Rect(0, 0, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.POLYGON, rect)
        with pytest.raises(ValueError):
            shape_editor.move_point(item, -1, Point(0, 0))


class TestQueryMethods:
    def test_get_shape_items_on_page(self, shape_editor, page_with_items):
        rect1 = Rect(0, 0, 10, 10)
        rect2 = Rect(20, 20, 30, 30)
        item1 = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect1)
        item2 = shape_editor.add_shape(page_with_items, ShapeType.ELLIPSE, rect2)
        shapes = shape_editor.get_shape_items_on_page(page_with_items)
        assert len(shapes) == 2
        assert item1 in shapes and item2 in shapes

    def test_find_shape_at_point(self, shape_editor, page_with_items):
        rect = Rect(50, 50, 100, 100)
        item = shape_editor.add_shape(page_with_items, ShapeType.RECTANGLE, rect)
        found = shape_editor.find_shape_at_point(page_with_items, Point(70, 70))
        assert found is item
        not_found = shape_editor.find_shape_at_point(page_with_items, Point(0, 0))
        assert not_found is None