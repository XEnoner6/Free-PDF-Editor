"""
test_outline_io.py - 书签层级列表与树之间转换的单元测试（不需要 PyMuPDF）。
"""

from pdf_editor.core.bookmarks import BookmarkNode
from pdf_editor.core.outline_io import (
    toc_to_tree, tree_to_toc, anchor_tree, anchor_node, export_outline,
    resolve_page_index, reset_anchors, outline_is_stale, RetargetBookmarkCommand,
    KIND_URI,
)
from pdf_editor.core.operators import CommandHistory


class _Pt:
    def __init__(self, x, y):
        self.x, self.y = x, y


class _Doc:
    def __init__(self, n):
        self.pages = [object() for _ in range(n)]


class _Mgr:
    def __init__(self, nodes=None):
        self.bookmarks = nodes or []

    def get_bookmarks(self):
        return self.bookmarks


def _shape(nodes):
    return [(n.title, n.page_index, _shape(n.children)) for n in nodes]


class TestTocToTree:
    def test_levels_build_tree(self):
        toc = [[1, "第一章", 1], [2, "1.1", 2], [2, "1.2", 3],
               [3, "1.2.1", 3], [1, "第二章", 5]]
        tree = toc_to_tree(toc)
        assert _shape(tree) == [
            ("第一章", 0, [("1.1", 1, []), ("1.2", 2, [("1.2.1", 2, [])])]),
            ("第二章", 4, []),
        ]

    def test_skipped_level_is_fixed(self):
        tree = toc_to_tree([[1, "A", 1], [3, "B", 2], [5, "C", 3]])
        assert _shape(tree) == [("A", 0, [("B", 1, [("C", 2, [])])])]

    def test_first_entry_deeper_than_one(self):
        tree = toc_to_tree([[2, "A", 1], [2, "B", 2]])
        assert _shape(tree) == [("A", 0, []), ("B", 1, [])]

    def test_empty(self):
        assert toc_to_tree([]) == []

    def test_dest_dict_kept(self):
        dest = {"kind": 1, "to": _Pt(10, 20), "zoom": 1.5, "collapse": True,
                "bold": True, "color": (1, 0, 0), "xref": 12, "page": 0}
        (node,) = toc_to_tree([[1, "A", 1, dest]])
        assert node.expanded is False
        assert node.dest_params == {"kind": "goto", "to": [10.0, 20.0], "zoom": 1.5,
                                    "bold": True, "color": [1.0, 0.0, 0.0]}

    def test_uri_entry_without_page(self):
        (node,) = toc_to_tree([[1, "网站", -1, {"kind": 2, "uri": "https://example.com"}]])
        assert node.page_index == -1
        assert node.dest_params["kind"] == KIND_URI


class TestTreeToToc:
    def test_round_trip(self):
        toc = [[1, "A", 1], [2, "A1", 2], [3, "A1a", 2], [1, "B", 4]]
        back = tree_to_toc(toc_to_tree(toc))
        assert [e[:3] for e in back] == toc

    def test_page_map_and_dropping(self):
        tree = toc_to_tree([[1, "A", 1], [2, "A1", 2], [1, "B", 3]])
        # 原第 1 页被删除，原第 2、3 页变成第 1、2 页
        back = tree_to_toc(tree, page_map={1: 0, 2: 1})
        # A 被去掉后，它的子书签 A1 上移到第一级
        assert [e[:3] for e in back] == [[1, "A1", 1], [1, "B", 2]]

    def test_page_count_limit(self):
        tree = toc_to_tree([[1, "A", 1], [1, "B", 9]])
        assert [e[:3] for e in tree_to_toc(tree, page_count=2)] == [[1, "A", 1]]

    def test_collapse_marks_children(self):
        parent = BookmarkNode("P", 0, expanded=False)
        parent.children.append(BookmarkNode("C", 1))
        back = tree_to_toc([parent])
        assert back[0][3]["collapse"] is False
        assert back[1][3]["collapse"] is True

    def test_uri_kept_without_page(self):
        tree = toc_to_tree([[1, "网站", -1, {"kind": 2, "uri": "https://example.com"}]])
        back = tree_to_toc(tree, page_map={})
        assert back[0][:3] == [1, "网站", -1]
        assert back[0][3]["uri"] == "https://example.com"

    def test_levels_are_valid_for_set_toc(self):
        tree = toc_to_tree([[1, "A", 1], [2, "B", 2], [3, "C", 3], [1, "D", 4]])
        back = tree_to_toc(tree, page_map={1: 0, 2: 1, 3: 2})  # A 被删
        prev = 0
        for level, *_ in back:
            assert 1 <= level <= prev + 1
            prev = level


class TestAnchors:
    def test_follow_moved_and_deleted_pages(self):
        doc = _Doc(3)
        tree = toc_to_tree([[1, "A", 1], [2, "A1", 2], [1, "C", 3]])
        mgr = _Mgr(tree)
        anchor_tree(mgr, tree, doc.pages)
        p0, p1, p2 = doc.pages
        doc.pages = [p2, p1]            # 删除第 1 页，并把第 3 页移到最前
        assert resolve_page_index(mgr, tree[0], doc.pages) == -1
        assert resolve_page_index(mgr, tree[1], doc.pages) == 0
        exported = export_outline(doc, mgr)
        assert [e[:3] for e in tree_to_toc(exported)] == [[1, "A1", 2], [1, "C", 1]]

    def test_new_bookmark_anchor(self):
        doc = _Doc(2)
        node = BookmarkNode("新", 1)
        mgr = _Mgr([node])
        anchor_node(mgr, node, doc.pages[1])
        doc.pages.insert(0, object())
        assert resolve_page_index(mgr, node, doc.pages) == 2

    def test_stale_after_reload(self):
        doc = _Doc(2)
        doc._fitz_doc = object()
        tree = toc_to_tree([[1, "A", 1]])
        mgr = _Mgr(tree)
        reset_anchors(mgr, doc._fitz_doc)
        anchor_tree(mgr, tree, doc.pages)
        assert not outline_is_stale(doc, mgr)
        doc._fitz_doc = object()          # 保存后从新文件重新载入
        doc.pages = [object(), object()]
        assert outline_is_stale(doc, mgr)
        assert export_outline(doc, mgr) is None

    def test_not_stale_when_only_pages_deleted(self):
        doc = _Doc(2)
        doc._fitz_doc = object()
        tree = toc_to_tree([[1, "A", 1]])
        mgr = _Mgr(tree)
        reset_anchors(mgr, doc._fitz_doc)
        anchor_tree(mgr, tree, doc.pages)
        doc.pages = doc.pages[1:]         # 书签指向的页被删掉，但文档没有重新载入
        assert not outline_is_stale(doc, mgr)
        assert tree_to_toc(export_outline(doc, mgr)) == []

    def test_retarget_command_undo(self):
        doc = _Doc(3)
        node = BookmarkNode("A", 0)
        mgr = _Mgr([node])
        anchor_node(mgr, node, doc.pages[0])
        history = CommandHistory()
        history.execute(RetargetBookmarkCommand(mgr, node, 2, doc.pages[2]))
        assert resolve_page_index(mgr, node, doc.pages) == 2
        history.undo()
        assert resolve_page_index(mgr, node, doc.pages) == 0
        history.redo()
        assert resolve_page_index(mgr, node, doc.pages) == 2
