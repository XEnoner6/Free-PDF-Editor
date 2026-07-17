"""
test_search.py - 文本搜索与替换模块的单元测试。
测试 TextSearcher 的搜索（普通/正则/全词/大小写）、替换、全部替换及撤销。
"""

import pytest
from pdf_editor.core.search import TextSearcher, SearchMatch
from pdf_editor.core.document import Document
from pdf_editor.core.page import Page
from pdf_editor.core.content_items import TextItem
from pdf_editor.core.text_editor import TextEditor
from pdf_editor.core.operators import CommandHistory
from pdf_editor.utils.geometry import Rect


# ----------------------------------------------------------------------
# 辅助函数：向页面添加文本
# ----------------------------------------------------------------------
def _add_text(page: Page, text: str, rect: Rect,
              font_name="Arial", font_size=12) -> TextItem:
    item = TextItem(text=text, rect=rect, font_name=font_name, font_size=font_size)
    page.add_item(item)
    return item


# ----------------------------------------------------------------------
# fixtures
# ----------------------------------------------------------------------
@pytest.fixture
def doc_with_texts(empty_document) -> Document:
    """创建一个包含多个文本块的文档，便于搜索测试。"""
    doc = empty_document
    page = doc.pages[0]
    # 清空默认可能存在的文本（如果有的话，new_document 是空的）
    page.clear_items()
    _add_text(page, "Hello World", Rect(10, 10, 100, 20))
    _add_text(page, "Hello PDF", Rect(10, 40, 100, 20))
    _add_text(page, "Text Search", Rect(10, 70, 100, 20))
    _add_text(page, "hello world", Rect(10, 100, 100, 20))  # 小写
    _add_text(page, "HELLO", Rect(10, 130, 50, 20))
    return doc


@pytest.fixture
def searcher(doc_with_texts, history) -> TextSearcher:
    """创建一个 TextSearcher 实例，绑定到测试文档和历史。"""
    text_editor = TextEditor(doc_with_texts, history)
    return TextSearcher(doc_with_texts, history, text_editor)


# ======================================================================
# 搜索测试
# ======================================================================
class TestSearch:
    def test_search_simple_case_sensitive(self, searcher):
        """区分大小写搜索 "Hello"，应匹配大写开头的条目。"""
        matches = searcher.search("Hello", case_sensitive=True)
        # 应该匹配 "Hello World" 和 "Hello PDF"
        assert len(matches) == 2
        texts = {m.text for m in matches}
        assert "Hello" in texts
        # 两个匹配的完整文本
        full_texts = [m.text_item.text for m in matches]
        assert "Hello World" in full_texts
        assert "Hello PDF" in full_texts

    def test_search_case_insensitive(self, searcher):
        """不区分大小写搜索 "hello"，应匹配所有包含 hello 的条目。"""
        matches = searcher.search("hello", case_sensitive=False)
        # 预期匹配: "Hello World", "Hello PDF", "hello world", "HELLO"
        assert len(matches) == 4

    def test_search_regex(self, searcher):
        """正则搜索 匹配以 H 开头的单词。"""
        matches = searcher.search(r'\bH\w+', regex=True)
        # 匹配 "Hello World" 中的 "Hello", "Hello PDF" 中的 "Hello", "HELLO" 中的 "HELLO"
        assert len(matches) == 3
        words = {m.text for m in matches}
        assert words == {"Hello", "HELLO"}

    def test_search_whole_word(self, searcher):
        """全词匹配 "Text" 应只匹配 "Text Search" 中的 "Text"。"""
        matches = searcher.search("Text", case_sensitive=True, whole_word=True)
        assert len(matches) == 1
        m = matches[0]
        assert m.text == "Text"
        assert m.text_item.text == "Text Search"

    def test_search_no_match(self, searcher):
        """搜索不存在的文本应返回空列表。"""
        matches = searcher.search("NonExistent")
        assert matches == []

    def test_search_in_empty_document(self, empty_document, history):
        """在空文档（无文本）中搜索应返回空。"""
        searcher2 = TextSearcher(empty_document, history)
        matches = searcher2.search("anything")
        assert matches == []

    def test_search_match_structure(self, searcher):
        """验证 SearchMatch 的属性正确。"""
        matches = searcher.search("World", case_sensitive=True)
        assert len(matches) >= 1
        m = matches[0]
        assert isinstance(m.page_index, int)
        assert m.page_index == 0  # 我们只在第0页添加了文本
        assert isinstance(m.text_item, TextItem)
        assert m.start < m.end
        assert m.text == "World"


# ======================================================================
# 替换测试
# ======================================================================
class TestReplace:
    def test_replace_single(self, searcher, history):
        """替换第一个匹配项。"""
        matches = searcher.search("World", case_sensitive=True)
        assert len(matches) > 0
        match = matches[0]
        success = searcher.replace(match, "Universe")
        assert success
        # 验证文本已改变
        assert match.text_item.text == "Hello Universe"
        assert history.can_undo

    def test_replace_single_undo(self, searcher, history):
        """撤销单次替换。"""
        matches = searcher.search("World", case_sensitive=True)
        old_text = matches[0].text_item.text
        searcher.replace(matches[0], "Universe")
        history.undo()
        assert matches[0].text_item.text == old_text

    def test_replace_all(self, searcher, history):
        """替换所有 "Hello" 为 "Hi"（大小写不敏感）。"""
        count = searcher.replace_all("Hello", "Hi", case_sensitive=False)
        # 文档中有 4 处 "Hello" (大小写变体)
        assert count == 4
        # 验证页面上的文本项都被修改
        page = searcher.document.pages[0]
        texts = [item.text for item in page.content_items if isinstance(item, TextItem)]
        for t in texts:
            assert "Hello" not in t  # 全部替换完成
        # 复合命令应可撤销
        assert history.can_undo
        history.undo()
        # 恢复后应重新出现原来的 Hello
        texts_after_undo = [item.text for item in page.content_items if isinstance(item, TextItem)]
        assert any("Hello" in t for t in texts_after_undo)

    def test_replace_all_no_match(self, searcher, history):
        """替换无匹配文本不应产生命令。"""
        count = searcher.replace_all("NotFound", "Whatever")
        assert count == 0
        assert not history.can_undo  # 没有命令入栈

    def test_replace_all_regex(self, searcher, history):
        """使用正则模式替换所有匹配项。"""
        # 将所有单词首字母大写的单词替换为 "WORD"
        count = searcher.replace_all(r'\b[A-Z][a-z]+\b', "WORD", regex=True)
        # 预期匹配: Hello, World, PDF, Text, Search (5个)
        assert count == 5
        page = searcher.document.pages[0]
        # 验证所有的文本项不再包含原始大写的单词（除了可能还有 HELLO 因为全大写不匹配 [A-Z][a-z]+）
        # "HELLO" 应保持原样
        items = [item for item in page.content_items if isinstance(item, TextItem)]
        assert any("HELLO" in item.text for item in items)

    def test_replace_single_no_change(self, searcher, history):
        """替换时如果新文本等于旧文本应返回 False 且不记录命令。"""
        matches = searcher.search("World", case_sensitive=True)
        m = matches[0]
        # 保持不变
        success = searcher.replace(m, "World")
        assert not success
        # 文本未变
        assert m.text_item.text == "Hello World"
        # 没有新命令
        undo_count = len(history._undo_stack)
        # 我们没有一个直接获取栈长度的方法，但 can_undo 在替换前为 True，替换后也应为 True（因为之前的搜索?）
        # 但搜索不产生历史命令，所以最初历史中可能有别的命令？在 fixture 中只有通过 TextEditor 添加文本等操作？我们没有添加操作，history 为空。
        # 这里 history 可能为空，所以 can_undo 为 False。
        assert not history.can_undo