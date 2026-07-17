"""
test_operators.py - 命令模式与命令历史的单元测试。
测试各具体命令的执行/撤销，以及 CommandHistory 的栈管理和回调机制。
"""

import pytest
from pdf_editor.core.operators import (
    Command,
    AddContentCommand,
    DeleteContentCommand,
    MoveContentCommand,
    ResizeContentCommand,
    EditTextCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from pdf_editor.core.content_items import TextItem
from pdf_editor.core.page import Page
from pdf_editor.utils.geometry import Rect, Point


# ----------------------------------------------------------------------
# 辅助 fixtures
# ----------------------------------------------------------------------
@pytest.fixture
def sample_item():
    """返回一个位于 (10,10,100,20) 的 TextItem。"""
    return TextItem(text="Original", rect=Rect(10, 10, 100, 20))


@pytest.fixture
def page():
    """返回一个空白的 Page。"""
    page = Page()
    page.media_box = (0, 0, 595, 842)
    return page


# ======================================================================
# 各命令测试
# ======================================================================
class TestAddContentCommand:
    def test_execute_adds_item(self, page, sample_item):
        cmd = AddContentCommand(page, sample_item)
        cmd.execute()
        assert sample_item in page.content_items
        assert len(page.content_items) == 1

    def test_undo_removes_item(self, page, sample_item):
        cmd = AddContentCommand(page, sample_item)
        cmd.execute()
        cmd.undo()
        assert sample_item not in page.content_items
        assert len(page.content_items) == 0

    def test_execute_twice_same_item(self, page, sample_item):
        """重复添加同一项应该被忽略（不重复添加）。"""
        cmd = AddContentCommand(page, sample_item)
        cmd.execute()
        cmd.execute()  # 第二次应跳过
        assert len(page.content_items) == 1


class TestDeleteContentCommand:
    def test_execute_removes_item(self, page, sample_item):
        page.add_item(sample_item)
        cmd = DeleteContentCommand(page, sample_item)
        cmd.execute()
        assert sample_item not in page.content_items

    def test_undo_restores_item(self, page, sample_item):
        page.add_item(sample_item)
        cmd = DeleteContentCommand(page, sample_item)
        cmd.execute()
        cmd.undo()
        assert sample_item in page.content_items
        assert page.content_items[0] is sample_item  # 恢复到原索引

    def test_execute_item_not_in_page_raises(self, page, sample_item):
        cmd = DeleteContentCommand(page, sample_item)
        with pytest.raises(ValueError):
            cmd.execute()


class TestMoveContentCommand:
    def test_execute_moves_item(self, sample_item):
        delta = Point(10, -5)
        cmd = MoveContentCommand(sample_item, delta)
        old_pos = sample_item.position
        cmd.execute()
        assert sample_item.position == Point(old_pos.x + 10, old_pos.y - 5)

    def test_undo_restores_position(self, sample_item):
        delta = Point(20, 30)
        cmd = MoveContentCommand(sample_item, delta)
        old_pos = sample_item.position
        cmd.execute()
        cmd.undo()
        assert sample_item.position == old_pos


class TestResizeContentCommand:
    def test_execute_resizes_item(self, sample_item):
        new_size = (200, 30)
        cmd = ResizeContentCommand(sample_item, new_size)
        old_size = sample_item.size
        cmd.execute()
        assert sample_item.size == new_size

    def test_undo_restores_size(self, sample_item):
        new_size = (200, 30)
        cmd = ResizeContentCommand(sample_item, new_size)
        old_size = sample_item.size
        cmd.execute()
        cmd.undo()
        assert sample_item.size == old_size


class TestEditTextCommand:
    def test_execute_changes_text(self, sample_item):
        cmd = EditTextCommand(sample_item, "New text")
        old_text = sample_item.text
        cmd.execute()
        assert sample_item.text == "New text"

    def test_undo_restores_text(self, sample_item):
        cmd = EditTextCommand(sample_item, "Changed")
        old_text = sample_item.text
        cmd.execute()
        cmd.undo()
        assert sample_item.text == old_text


class TestChangePropertyCommand:
    def test_execute_changes_property(self, sample_item):
        cmd = ChangePropertyCommand(sample_item, "font_size", 12.0, 18.0)
        cmd.execute()
        assert sample_item.font_size == 18.0

    def test_undo_restores_property(self, sample_item):
        cmd = ChangePropertyCommand(sample_item, "font_size", 12.0, 18.0)
        cmd.execute()
        cmd.undo()
        assert sample_item.font_size == 12.0

    def test_invalid_property_raises(self, sample_item):
        cmd = ChangePropertyCommand(sample_item, "non_existent", 0, 1)
        with pytest.raises(AttributeError):
            cmd.execute()


class TestCompositeCommand:
    def test_execute_all_subcommands(self, page, sample_item):
        """复合命令应顺序执行所有子命令。"""
        add_cmd = AddContentCommand(page, sample_item)
        move_cmd = MoveContentCommand(sample_item, Point(10, 10))
        composite = CompositeCommand([add_cmd, move_cmd], "组合操作")
        composite.execute()
        assert sample_item in page.content_items
        assert sample_item.position == Point(20, 20)  # 原来的 (10,10) + (10,10)

    def test_undo_reverses_all(self, page, sample_item):
        """撤销复合命令应逆序撤销子命令，恢复到原始状态。"""
        add_cmd = AddContentCommand(page, sample_item)
        move_cmd = MoveContentCommand(sample_item, Point(5, 5))
        composite = CompositeCommand([add_cmd, move_cmd], "组合操作")
        original_pos = sample_item.position
        composite.execute()
        composite.undo()
        # 应该既不在页面中，位置也恢复
        assert sample_item not in page.content_items
        assert sample_item.position == original_pos


# ======================================================================
# CommandHistory 测试
# ======================================================================
class TestCommandHistory:
    def test_execute_pushes_to_undo(self, history, sample_item):
        cmd = MoveContentCommand(sample_item, Point(1, 1))
        history.execute(cmd)
        assert history.can_undo
        assert not history.can_redo

    def test_undo_pops_undo_and_pushes_redo(self, history, sample_item):
        cmd = MoveContentCommand(sample_item, Point(2, 2))
        history.execute(cmd)
        assert history.can_undo
        history.undo()
        assert history.can_redo
        assert not history.can_undo  # 只有一个命令

    def test_redo_after_undo(self, history, sample_item):
        cmd = MoveContentCommand(sample_item, Point(5, 0))
        history.execute(cmd)
        old_pos = sample_item.position
        history.undo()
        # 位置应恢复
        assert sample_item.position == old_pos
        history.redo()
        # 位置应再次移动
        assert sample_item.position == Point(old_pos.x + 5, old_pos.y)

    def test_execute_clears_redo_stack(self, history, sample_item):
        cmd1 = MoveContentCommand(sample_item, Point(1, 1))
        cmd2 = MoveContentCommand(sample_item, Point(2, 2))
        history.execute(cmd1)
        history.undo()
        assert history.can_redo
        history.execute(cmd2)  # 新命令应清空 redo
        assert not history.can_redo

    def test_max_history_truncates(self, history, sample_item):
        """设置最大历史数为 2，执行 3 个命令后最旧的被移除。"""
        history = CommandHistory(max_history=2)
        for i in range(3):
            cmd = MoveContentCommand(sample_item, Point(i, 0))
            history.execute(cmd)
        assert len(history._undo_stack) == 2

    def test_undo_empty_stack_returns_false(self, history):
        assert not history.undo()

    def test_redo_empty_stack_returns_false(self, history):
        assert not history.redo()

    def test_clear_empties_stacks(self, history, sample_item):
        cmd = MoveContentCommand(sample_item, Point(1, 1))
        history.execute(cmd)
        history.clear()
        assert not history.can_undo
        assert not history.can_redo

    def test_modified_callback(self, history, sample_item):
        calls = []
        history.set_modified_callback(lambda: calls.append(1))
        cmd = MoveContentCommand(sample_item, Point(1, 1))
        history.execute(cmd)
        assert len(calls) == 1
        history.undo()
        assert len(calls) == 2