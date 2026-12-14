"""
test_annotations.py - 注释引擎的单元测试。
测试高亮、下划线、删除线、便签、自由画笔的添加、删除、属性修改及撤销/重做。
"""

import pytest
from pdf_editor.core.annotations import AnnotationEngine
from pdf_editor.core.content_items import AnnotationItem, AnnotationType
from pdf_editor.core.operators import CommandHistory
from pdf_editor.utils.geometry import Rect, Point


@pytest.fixture
def page(empty_document):
    """返回一个干净的页面。"""
    return empty_document.pages[0]


@pytest.fixture
def ann_engine(empty_document, history):
    """创建一个绑定空文档和历史的 AnnotationEngine。"""
    return AnnotationEngine(empty_document, history)


class TestAddAnnotations:
    """测试各种类型注释的添加。"""

    def test_add_highlight(self, ann_engine, page, history):
        rect = Rect(10, 10, 100, 20)
        color = (1, 0.8, 0)
        item = ann_engine.add_highlight(page, rect, color=color)
        assert isinstance(item, AnnotationItem)
        assert item.annotation_type == AnnotationType.HIGHLIGHT
        assert item.rect == rect
        assert item.color == color
        assert item.opacity == 1.0  # 默认不透明（高亮按正片叠底显示，不会盖住文字）
        assert item in page.content_items
        assert history.can_undo

    def test_add_underline(self, ann_engine, page, history):
        rect = Rect(20, 30, 80, 10)
        item = ann_engine.add_underline(page, rect, color=(0, 0, 0.8))
        assert item.annotation_type == AnnotationType.UNDERLINE
        assert item.color == (0, 0, 0.8)
        assert history.can_undo

    def test_add_strikeout(self, ann_engine, page, history):
        rect = Rect(0, 0, 50, 10)
        item = ann_engine.add_strikeout(page, rect, color=(0.9, 0.2, 0.2))
        assert item.annotation_type == AnnotationType.STRIKEOUT
        assert history.can_undo

    def test_add_note(self, ann_engine, page, history):
        rect = Rect(100, 200, 32, 32)
        note_text = "这是一个便签"
        item = ann_engine.add_note(page, rect, text=note_text, color=(1, 1, 0.8))
        assert item.annotation_type == AnnotationType.NOTE
        assert item.note_text == note_text
        assert item.color == (1, 1, 0.8)
        assert history.can_undo

    def test_add_freehand(self, ann_engine, page, history):
        points = [Point(10, 20), Point(30, 40), Point(50, 60)]
        rect = Rect(0, 0, 100, 100)
        item = ann_engine.add_freehand(page, points, rect, color=(0.2, 0.2, 0.2))
        assert item.annotation_type == AnnotationType.FREEHAND
        assert item.freehand_points == points
        assert history.can_undo

    def test_add_annotation_defaults(self, ann_engine, page, history):
        """使用通用 add_annotation 方法添加高亮，检查默认属性。"""
        rect = Rect(5, 5, 30, 15)
        item = ann_engine.add_annotation(page, AnnotationType.HIGHLIGHT, rect)
        assert item.color == (1, 1, 0)  # 默认黄色
        assert item.opacity == 1.0

    def test_undo_add_removes_annotation(self, ann_engine, page, history):
        rect = Rect(10, 10, 100, 20)
        ann_engine.add_highlight(page, rect)
        assert len(page.content_items) == 1
        history.undo()
        assert len(page.content_items) == 0


class TestDeleteAnnotations:
    """测试删除注释。"""

    def test_delete_annotation(self, ann_engine, page, history):
        rect = Rect(10, 10, 100, 20)
        item = ann_engine.add_underline(page, rect)
        ann_engine.delete_annotation(page, item)
        assert item not in page.content_items
        assert history.can_undo  # 删除命令可以撤销

    def test_undo_delete_restores(self, ann_engine, page, history):
        rect = Rect(10, 10, 100, 20)
        item = ann_engine.add_strikeout(page, rect)
        ann_engine.delete_annotation(page, item)
        history.undo()  # 撤销删除
        assert item in page.content_items


class TestAnnotationProperties:
    """测试修改注释的颜色、不透明度、文本和路径点。"""

    def test_set_color(self, ann_engine, page, history):
        rect = Rect(0, 0, 100, 20)
        item = ann_engine.add_highlight(page, rect, color=(1, 1, 0))
        ann_engine.set_color(item, (0.5, 0.5, 0.5))
        assert item.color == (0.5, 0.5, 0.5)
        history.undo()
        assert item.color == (1, 1, 0)

    def test_set_opacity(self, ann_engine, page, history):
        rect = Rect(0, 0, 50, 10)
        item = ann_engine.add_underline(page, rect)
        ann_engine.set_opacity(item, 0.8)
        assert item.opacity == 0.8
        history.undo()
        assert item.opacity == 1.0  # 默认值

    def test_set_opacity_invalid(self, ann_engine, page):
        rect = Rect(0, 0, 50, 10)
        item = ann_engine.add_underline(page, rect)
        with pytest.raises(ValueError):
            ann_engine.set_opacity(item, 1.5)

    def test_set_note_text(self, ann_engine, page, history):
        rect = Rect(0, 0, 30, 30)
        item = ann_engine.add_note(page, rect, text="Old")
        ann_engine.set_note_text(item, "New text")
        assert item.note_text == "New text"
        history.undo()
        assert item.note_text == "Old"

    def test_set_note_text_on_non_note(self, ann_engine, page, history):
        """高亮等批注也可以附带说明文字，并可撤销。"""
        rect = Rect(0, 0, 100, 20)
        item = ann_engine.add_highlight(page, rect)
        ann_engine.set_note_text(item, "comment")
        assert item.note_text == "comment"
        history.undo()
        assert item.note_text == ""

    def test_set_freehand_points(self, ann_engine, page, history):
        pts = [Point(10, 10), Point(20, 20)]
        rect = Rect(0, 0, 100, 100)
        item = ann_engine.add_freehand(page, pts, rect)
        new_pts = [Point(5, 5), Point(15, 15), Point(25, 25)]
        ann_engine.set_freehand_points(item, new_pts)
        assert item.freehand_points == new_pts
        history.undo()
        assert item.freehand_points == pts

    def test_set_freehand_points_on_non_freehand(self, ann_engine, page):
        rect = Rect(0, 0, 100, 20)
        item = ann_engine.add_highlight(page, rect)
        ann_engine.set_freehand_points(item, [Point(0, 0)])
        # 不应改变
        assert item.freehand_points == []

    def test_add_freehand_point(self, ann_engine, page, history):
        pts = [Point(10, 10)]
        rect = Rect(0, 0, 100, 100)
        item = ann_engine.add_freehand(page, pts, rect)
        ann_engine.add_freehand_point(item, Point(30, 30))
        assert item.freehand_points == [Point(10, 10), Point(30, 30)]
        history.undo()
        assert item.freehand_points == [Point(10, 10)]


class TestAnnotationQueries:
    """测试查询方法。"""

    def test_get_annotations_on_page(self, ann_engine, page):
        ann_engine.add_highlight(page, Rect(0, 0, 10, 10))
        ann_engine.add_underline(page, Rect(0, 0, 20, 5))
        # 添加一个非注释项（文本）以验证过滤
        from pdf_editor.core.content_items import TextItem
        page.add_item(TextItem(text="text", rect=Rect(0, 0, 30, 10)))
        annotations = ann_engine.get_annotations_on_page(page)
        assert len(annotations) == 2
        assert all(isinstance(a, AnnotationItem) for a in annotations)

    def test_find_annotation_at_point(self, ann_engine, page):
        rect = Rect(50, 50, 100, 30)
        item = ann_engine.add_highlight(page, rect)
        # 内部点
        found = ann_engine.find_annotation_at_point(page, Point(70, 55))
        assert found is item
        # 外部点
        not_found = ann_engine.find_annotation_at_point(page, Point(0, 0))
        assert not_found is None