"""
test_text_editor.py - 文本编辑器模块的单元测试。
测试文本的添加、删除、内容修改、属性设置以及撤销/重做。
"""

import pytest
from pdf_editor.core.text_editor import TextEditor
from pdf_editor.core.content_items import TextItem, TextAlignment
from pdf_editor.core.operators import CommandHistory
from pdf_editor.core.page import Page
from pdf_editor.utils.geometry import Rect, Point


@pytest.fixture
def page_with_items(empty_document):
    """提供一个已有页面的文档，并返回其第一页。"""
    return empty_document.pages[0]


@pytest.fixture
def text_editor(empty_document, history):
    """创建一个 TextEditor 实例，绑定到空文档和历史。"""
    return TextEditor(empty_document, history)


class TestAddAndDeleteText:
    def test_add_text_creates_item(self, text_editor, page_with_items, history):
        """添加文本应创建 TextItem 并添加到页面。"""
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Hello", rect)
        assert isinstance(item, TextItem)
        assert item.text == "Hello"
        assert item in page_with_items.content_items
        # 历史应包含一条命令
        assert history.can_undo

    def test_add_text_undo_removes_item(self, text_editor, page_with_items, history):
        """撤销添加文本应移除该项。"""
        rect = Rect(10, 10, 100, 20)
        text_editor.add_text(page_with_items, "Test", rect)
        assert history.can_undo
        history.undo()
        assert len(page_with_items.content_items) == 0

    def test_delete_text_removes_item(self, text_editor, page_with_items, history):
        """删除文本项应从页面移除。"""
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Delete me", rect)
        assert item in page_with_items.content_items
        text_editor.delete_text(page_with_items, item)
        assert item not in page_with_items.content_items
        assert history.can_undo

    def test_delete_text_undo_restores_item(self, text_editor, page_with_items, history):
        """撤销删除文本应恢复该项。"""
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Restore me", rect)
        text_editor.delete_text(page_with_items, item)
        history.undo()  # 撤销删除
        assert item in page_with_items.content_items


class TestEditTextContent:
    def test_set_text_changes_content(self, text_editor, page_with_items, history):
        """修改文本内容应更新 item.text。"""
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Original", rect)
        text_editor.set_text(item, "Modified")
        assert item.text == "Modified"

    def test_set_text_undo_reverts(self, text_editor, page_with_items, history):
        """撤销修改文本应恢复旧内容。"""
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Old", rect)
        text_editor.set_text(item, "New")
        history.undo()
        assert item.text == "Old"

    def test_set_text_no_change_no_command(self, text_editor, page_with_items, history):
        """如果新文本与旧文本相同，不应产生命令。"""
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Same", rect)
        undo_count_before = len(history._undo_stack)
        text_editor.set_text(item, "Same")  # 无变化
        assert len(history._undo_stack) == undo_count_before


class TestFontProperties:
    def test_set_font_name(self, text_editor, page_with_items):
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Font test", rect)
        text_editor.set_font_name(item, "Courier")
        assert item.font_name == "Courier"

    def test_set_font_size(self, text_editor, page_with_items):
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Size test", rect)
        text_editor.set_font_size(item, 18.0)
        assert item.font_size == 18.0

    def test_set_font_color(self, text_editor, page_with_items):
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Color test", rect)
        new_color = (1.0, 0.0, 0.0)
        text_editor.set_font_color(item, new_color)
        assert item.font_color == new_color

    def test_set_bold_italic(self, text_editor, page_with_items):
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Style test", rect)
        text_editor.set_bold(item, True)
        assert item.bold is True
        text_editor.set_italic(item, True)
        assert item.italic is True

    def test_set_alignment(self, text_editor, page_with_items):
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Align test", rect)
        text_editor.set_alignment(item, TextAlignment.CENTER)
        assert item.alignment == TextAlignment.CENTER

    def test_set_line_spacing(self, text_editor, page_with_items):
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Spacing test", rect)
        text_editor.set_line_spacing(item, 2.0)
        assert item.line_spacing == 2.0

    def test_property_change_undo(self, text_editor, page_with_items, history):
        """撤销属性修改应恢复原值。"""
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Undo props", rect)
        old_size = item.font_size
        text_editor.set_font_size(item, 24.0)
        history.undo()
        assert item.font_size == old_size

    def test_set_font_style_batch(self, text_editor, page_with_items, history):
        """批量修改字体样式应作为一次复合命令。"""
        rect = Rect(10, 10, 100, 20)
        item = text_editor.add_text(page_with_items, "Batch test", rect)
        original = (item.font_name, item.font_size, item.font_color)
        text_editor.set_font_style(item, font_name="Times New Roman", font_size=20,
                                   font_color=(0.5, 0.5, 0.5))
        assert item.font_name == "Times New Roman"
        assert item.font_size == 20
        assert item.font_color == (0.5, 0.5, 0.5)
        # 撤销复合命令
        history.undo()
        assert (item.font_name, item.font_size, item.font_color) == original


class TestQueryMethods:
    def test_get_text_items_on_page(self, text_editor, page_with_items):
        rect = Rect(10, 10, 100, 20)
        item1 = text_editor.add_text(page_with_items, "Item 1", rect)
        item2 = text_editor.add_text(page_with_items, "Item 2", Rect(10, 40, 100, 20))
        items = text_editor.get_text_items_on_page(page_with_items)
        assert len(items) == 2
        assert item1 in items and item2 in items

    def test_find_text_at_point(self, text_editor, page_with_items):
        rect = Rect(50, 50, 100, 30)
        item = text_editor.add_text(page_with_items, "Click me", rect)
        # 点位于矩形内部
        found = text_editor.find_text_at_point(page_with_items, Point(70, 60))
        assert found is item
        # 点位于矩形外部
        not_found = text_editor.find_text_at_point(page_with_items, Point(0, 0))
        assert not_found is None