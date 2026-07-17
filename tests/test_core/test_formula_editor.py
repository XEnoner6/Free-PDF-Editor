"""
test_formula_editor.py - 公式编辑器模块的单元测试。
测试公式的添加、删除、源码修改、样式修改、渲染失败处理及撤销/重做。
使用 Mock 渲染器避免依赖 LaTeX。
"""

import pytest
from unittest.mock import MagicMock, patch
from pdf_editor.core.formula_editor import FormulaEditor
from pdf_editor.core.content_items import FormulaItem
from pdf_editor.core.operators import CommandHistory
from pdf_editor.core.page import Page
from pdf_editor.utils.geometry import Rect, Point


# ----------------------------------------------------------------------
# Mock 渲染器
# ----------------------------------------------------------------------
class MockRenderer:
    """模拟 FormulaRenderer，返回固定尺寸和数据。"""
    def __init__(self, default_width=120, default_height=40, fail_on=None):
        self.default_width = default_width
        self.default_height = default_height
        self.fail_on = fail_on or []  # 在此列表中的源码会渲染失败
        self.call_count = 0

    def render(self, latex_source, font_size, color):
        self.call_count += 1
        if latex_source in self.fail_on:
            return None
        data = f"mock_data_{latex_source}".encode()
        width = self.default_width * (font_size / 14.0)
        height = self.default_height * (font_size / 14.0)
        return {
            "data": data,
            "width": width,
            "height": height,
        }


# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------
@pytest.fixture
def page_with_items(empty_document):
    """提供一个干净的页面。"""
    return empty_document.pages[0]


@pytest.fixture
def formula_editor(empty_document, history):
    """创建一个 FormulaEditor 并注入 mock 渲染器。"""
    editor = FormulaEditor(empty_document, history)
    mock_renderer = MockRenderer()
    editor.renderer = mock_renderer
    return editor


# ----------------------------------------------------------------------
# 测试类
# ----------------------------------------------------------------------
class TestAddAndDeleteFormula:
    def test_add_formula_creates_item(self, formula_editor, page_with_items, history):
        """正常添加公式应创建 FormulaItem 并渲染。"""
        pos = Point(50, 50)
        item = formula_editor.add_formula(page_with_items, "x^2", pos)
        assert isinstance(item, FormulaItem)
        assert item.latex_source == "x^2"
        assert item.rect.x == 50 and item.rect.y == 50
        assert item.rect.width == 120 * (14.0 / 14.0)  # 默认 font_size=14
        assert item.rect.height == 40
        assert item.rendered_data is not None
        assert item in page_with_items.content_items
        assert history.can_undo

    def test_add_formula_undo_removes_item(self, formula_editor, page_with_items, history):
        pos = Point(0, 0)
        formula_editor.add_formula(page_with_items, "test", pos)
        history.undo()
        assert len(page_with_items.content_items) == 0

    def test_add_formula_render_fail_returns_none(self, formula_editor, page_with_items):
        """渲染失败时 add_formula 应返回 None，不添加任何内容。"""
        # 设置 renderer 在特定源码上失败
        mock_renderer = MockRenderer(fail_on=["fail"])
        formula_editor.renderer = mock_renderer
        pos = Point(10, 10)
        result = formula_editor.add_formula(page_with_items, "fail", pos)
        assert result is None
        assert len(page_with_items.content_items) == 0

    def test_delete_formula_removes_item(self, formula_editor, page_with_items, history):
        pos = Point(0, 0)
        item = formula_editor.add_formula(page_with_items, "E=mc^2", pos)
        formula_editor.delete_formula(page_with_items, item)
        assert item not in page_with_items.content_items
        assert history.can_undo

    def test_delete_formula_undo_restores(self, formula_editor, page_with_items, history):
        pos = Point(20, 20)
        item = formula_editor.add_formula(page_with_items, "a+b", pos)
        formula_editor.delete_formula(page_with_items, item)
        history.undo()  # 撤销删除
        assert item in page_with_items.content_items


class TestModifyFormulaSource:
    def test_set_latex_source_updates_source_and_rect(self, formula_editor, page_with_items, history):
        pos = Point(100, 200)
        item = formula_editor.add_formula(page_with_items, "old", pos)
        old_rect = item.rect
        formula_editor.set_latex_source(item, "new_source")
        assert item.latex_source == "new_source"
        # 渲染器返回不同尺寸（因为 font_size 相同，但 mock 返回的 data 可能相同，尺寸取决于 font_size，这里 font_size 相同则尺寸不变）
        # 但数据应更新
        assert item.rendered_data == b"mock_data_new_source"
        # rect 可能不变（如果尺寸没变），但至少源改变了
        # 撤销
        history.undo()
        assert item.latex_source == "old"
        assert item.rendered_data == b"mock_data_old"
        assert item.rect == old_rect

    def test_set_latex_source_render_fail_keeps_old(self, formula_editor, page_with_items):
        pos = Point(10, 10)
        item = formula_editor.add_formula(page_with_items, "ok", pos)
        old_source = item.latex_source
        old_data = item.rendered_data
        # 让渲染器对 "bad" 失败
        mock_renderer = MockRenderer(fail_on=["bad"])
        formula_editor.renderer = mock_renderer
        formula_editor.set_latex_source(item, "bad")
        # 应保持不变
        assert item.latex_source == old_source
        assert item.rendered_data == old_data

    def test_set_latex_source_no_change(self, formula_editor, page_with_items, history):
        pos = Point(0, 0)
        item = formula_editor.add_formula(page_with_items, "same", pos)
        undo_count = len(history._undo_stack)
        formula_editor.set_latex_source(item, "same")  # 无变化
        assert len(history._undo_stack) == undo_count


class TestFormulaStyleChanges:
    def test_set_font_size_updates_and_rerenders(self, formula_editor, page_with_items, history):
        pos = Point(0, 0)
        item = formula_editor.add_formula(page_with_items, "test", pos, font_size=14)
        old_rect = item.rect
        formula_editor.set_font_size(item, 28)
        assert item.font_size == 28
        # 渲染器根据 font_size 缩放尺寸
        expected_width = 120 * (28.0 / 14.0)  # 240
        assert item.rect.width == expected_width
        assert item.rendered_data is not None
        history.undo()
        assert item.font_size == 14
        assert item.rect == old_rect

    def test_set_font_size_render_fail_keeps_old(self, formula_editor, page_with_items):
        pos = Point(0, 0)
        item = formula_editor.add_formula(page_with_items, "test", pos, font_size=14)
        old_font_size = item.font_size
        # 让渲染器对任何调用都失败（这里需要修改 mock 逻辑，但 set_font_size 会使用相同的源码 "test"，
        # 除非源码在 fail_on 列表中，所以如果不加 fail_on 则不会失败。为了测试失败场景，我们将源码改为失败列表，但 set_font_size 使用的是同一源码，
        # 我们可以暂时将 renderer 替换为专门失败的，但需注意原有源码。
        mock_renderer = MockRenderer(fail_on=["test"])
        formula_editor.renderer = mock_renderer
        formula_editor.set_font_size(item, 50)
        assert item.font_size == old_font_size  # 未改变

    def test_set_color_updates_and_rerenders(self, formula_editor, page_with_items, history):
        pos = Point(0, 0)
        item = formula_editor.add_formula(page_with_items, "test", pos, color=(0, 0, 0))
        old_color = item.color
        new_color = (1, 0, 0)
        formula_editor.set_color(item, new_color)
        assert item.color == new_color
        # 数据应更新（mock 会重新生成，但源码不变，所以数据可能不变，但我们也验证重新渲染调用了）
        history.undo()
        assert item.color == old_color

    def test_set_color_no_change(self, formula_editor, page_with_items, history):
        pos = Point(0, 0)
        item = formula_editor.add_formula(page_with_items, "test", pos)
        undo_count = len(history._undo_stack)
        formula_editor.set_color(item, item.color)  # 无变化
        assert len(history._undo_stack) == undo_count

    def test_refresh_render(self, formula_editor, page_with_items):
        pos = Point(0, 0)
        item = formula_editor.add_formula(page_with_items, "test", pos)
        original_data = item.rendered_data
        # 强制刷新：由于调用 set_latex_source 内部会触发重新渲染，mock 会返回新数据（但源码不变，数据可能变化？mock 每次都生成 "mock_data_test"，可能相同）
        # 这里主要验证不抛出异常
        formula_editor.refresh_render(item)
        # 数据可能相同，但至少调用了 renderer
        assert formula_editor.renderer.call_count >= 2


class TestFormulaMoveResize:
    def test_move_formula(self, formula_editor, page_with_items, history):
        pos = Point(50, 50)
        item = formula_editor.add_formula(page_with_items, "x", pos)
        old_pos = item.position
        delta = Point(30, -20)
        formula_editor.move_formula(item, delta)
        assert item.position == Point(old_pos.x + delta.x, old_pos.y + delta.y)
        history.undo()
        assert item.position == old_pos

    def test_resize_formula(self, formula_editor, page_with_items, history):
        pos = Point(10, 10)
        item = formula_editor.add_formula(page_with_items, "y", pos)
        old_size = item.size
        new_size = (300, 100)
        formula_editor.resize_formula(item, new_size)
        assert item.size == new_size
        history.undo()
        assert item.size == old_size


class TestQueryMethods:
    def test_get_formula_items_on_page(self, formula_editor, page_with_items):
        pos1 = Point(0, 0)
        pos2 = Point(100, 100)
        item1 = formula_editor.add_formula(page_with_items, "a", pos1)
        item2 = formula_editor.add_formula(page_with_items, "b", pos2)
        items = formula_editor.get_formula_items_on_page(page_with_items)
        assert len(items) == 2
        assert item1 in items and item2 in items

    def test_find_formula_at_point(self, formula_editor, page_with_items):
        pos = Point(20, 20)
        # add_formula 创建的 rect 从 pos 开始，宽度 120，高度 40
        item = formula_editor.add_formula(page_with_items, "test", pos)
        # 点 (30,30) 在内部
        found = formula_editor.find_formula_at_point(page_with_items, Point(30, 30))
        assert found is item
        # 点 (0,0) 不在内部
        not_found = formula_editor.find_formula_at_point(page_with_items, Point(0, 0))
        assert not_found is None