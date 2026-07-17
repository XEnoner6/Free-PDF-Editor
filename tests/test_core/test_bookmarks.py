"""
test_bookmarks.py - 书签模块的单元测试。
测试书签的添加、删除、重命名、设置目标、移动及其撤销/重做功能。
"""

import pytest
from pdf_editor.core.bookmarks import BookmarkManager, BookmarkNode
from pdf_editor.core.operators import CommandHistory


@pytest.fixture
def bm_manager(empty_document, history):
    """返回一个绑定空文档和历史的 BookmarkManager 实例。"""
    return BookmarkManager(empty_document, history)


class TestAddBookmark:
    def test_add_root_bookmark(self, bm_manager, history):
        """向根级别添加书签应创建一个 BookmarkNode 并追加到 bookmarks 列表。"""
        node = bm_manager.add_bookmark("Chapter 1", page_index=0)
        assert isinstance(node, BookmarkNode)
        assert node.title == "Chapter 1"
        assert node.page_index == 0
        assert node in bm_manager.bookmarks
        assert history.can_undo

    def test_add_child_bookmark(self, bm_manager):
        """向现有书签添加子书签。"""
        parent = bm_manager.add_bookmark("Parent", page_index=0)
        child = bm_manager.add_bookmark("Child", page_index=1, parent=parent)
        assert child in parent.children
        assert len(parent.children) == 1

    def test_add_bookmark_at_index(self, bm_manager):
        """在指定索引插入书签。"""
        bm_manager.add_bookmark("First", page_index=0)
        bm_manager.add_bookmark("Third", page_index=2)
        bm_manager.add_bookmark("Second", page_index=1, index=1)
        assert bm_manager.bookmarks[1].title == "Second"

    def test_undo_add_removes_bookmark(self, bm_manager, history):
        """撤销添加书签应将其移除。"""
        bm_manager.add_bookmark("UndoMe", page_index=0)
        assert len(bm_manager.bookmarks) == 1
        history.undo()
        assert len(bm_manager.bookmarks) == 0


class TestDeleteBookmark:
    def test_delete_root_bookmark(self, bm_manager, history):
        node = bm_manager.add_bookmark("ToDelete", page_index=0)
        bm_manager.delete_bookmark(node)
        assert node not in bm_manager.bookmarks
        assert history.can_undo

    def test_delete_child_bookmark(self, bm_manager, history):
        parent = bm_manager.add_bookmark("Parent")
        child = bm_manager.add_bookmark("Child", parent=parent)
        bm_manager.delete_bookmark(child)
        assert child not in parent.children
        history.undo()
        assert child in parent.children

    def test_undo_delete_restores_bookmark(self, bm_manager, history):
        node = bm_manager.add_bookmark("RestoreMe")
        bm_manager.delete_bookmark(node)
        history.undo()
        assert node in bm_manager.bookmarks


class TestRenameBookmark:
    def test_rename_bookmark(self, bm_manager, history):
        node = bm_manager.add_bookmark("Old Title")
        bm_manager.rename_bookmark(node, "New Title")
        assert node.title == "New Title"
        history.undo()
        assert node.title == "Old Title"


class TestSetDestination:
    def test_set_destination(self, bm_manager, history):
        node = bm_manager.add_bookmark("Link", page_index=0)
        bm_manager.set_destination(node, page_index=2, dest_params={"zoom": 1.5})
        assert node.page_index == 2
        assert node.dest_params == {"zoom": 1.5}
        history.undo()
        assert node.page_index == 0
        assert node.dest_params is None

    def test_set_destination_invalid_page(self, bm_manager):
        """设置超出范围的页面索引应抛出异常。"""
        node = bm_manager.add_bookmark("Invalid")
        with pytest.raises(IndexError):
            bm_manager.set_destination(node, page_index=999)


class TestMoveBookmark:
    def test_move_root_to_root(self, bm_manager, history):
        bm_manager.add_bookmark("A")
        node_b = bm_manager.add_bookmark("B")
        bm_manager.add_bookmark("C")
        # 将 B 移动到索引 0
        bm_manager.move_bookmark(node_b, new_index=0)
        assert bm_manager.bookmarks[0] is node_b
        history.undo()
        assert bm_manager.bookmarks[1] is node_b  # 回到原位

    def test_move_to_child(self, bm_manager):
        parent = bm_manager.add_bookmark("Parent")
        child = bm_manager.add_bookmark("Child1")
        # 将 root 中的 child 移到 parent 下
        bm_manager.move_bookmark(child, new_parent=parent)
        assert child not in bm_manager.bookmarks
        assert child in parent.children

    def test_move_child_out(self, bm_manager):
        parent = bm_manager.add_bookmark("Parent")
        child = bm_manager.add_bookmark("Child", parent=parent)
        bm_manager.move_bookmark(child)  # 移至根级末尾
        assert child not in parent.children
        assert child in bm_manager.bookmarks


class TestQuery:
    def test_get_bookmarks(self, bm_manager):
        bm_manager.add_bookmark("B1")
        bm_manager.add_bookmark("B2")
        bm = bm_manager.get_bookmarks()
        assert len(bm) == 2

    def test_find_node_by_title(self, bm_manager):
        parent = bm_manager.add_bookmark("Parent")
        child = bm_manager.add_bookmark("Child", parent=parent)
        found = bm_manager.find_node_by_title("Child")
        assert found is child
        not_found = bm_manager.find_node_by_title("Nonexistent")
        assert not_found is None


class TestSerialization:
    def test_to_list_and_load(self, bm_manager):
        bm_manager.add_bookmark("Root")
        parent = bm_manager.add_bookmark("Parent")
        bm_manager.add_bookmark("Child", parent=parent)
        data = bm_manager.to_list()
        # 创建新 manager 加载数据
        new_manager = BookmarkManager(bm_manager.document, CommandHistory())
        new_manager.load_from_list(data)
        assert len(new_manager.bookmarks) == 2
        assert new_manager.bookmarks[0].title == "Root"
        assert new_manager.bookmarks[1].children[0].title == "Child"