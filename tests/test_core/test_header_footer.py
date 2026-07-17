"""
test_header_footer.py - 页眉页脚模块的单元测试。
测试 HeaderFooterManager 的添加、删除、文本修改、批量应用、属性设置及撤销/重做。
"""

import pytest
from pdf_editor.core.header_footer import (
    HeaderFooterManager,
    CUSTOM_KEY_HEADER,
    CUSTOM_KEY_FOOTER,
)
from pdf_editor.core.content_items import TextItem
from pdf_editor.core.operators import CommandHistory
from pdf_editor.utils.geometry import Rect, Point


@pytest.fixture
def page(empty_document):
    """返回一个干净的页面。"""
    return empty_document.pages[0]


@pytest.fixture
def hf_manager(empty_document, history):
    """创建 HeaderFooterManager 实例。"""
    return HeaderFooterManager(empty_document, history)


class TestAddHeaderFooter:
    def test_add_header(self, hf_manager, page, history):
        text = "My Header {page}"
        item = hf_manager.add_header(page, text, position="center", font_size=14)
        assert isinstance(item, TextItem)
        assert item.custom_data.get(CUSTOM_KEY_HEADER) is True
        assert item.text == text
        assert item.locked is True
        assert item in page.content_items
        assert history.can_undo

    def test_add_footer(self, hf_manager, page, history):
        text = "Page {page} of {total}"
        item = hf_manager.add_footer(page, text, position="right", font_size=10)
        assert isinstance(item, TextItem)
        assert item.custom_data.get(CUSTOM_KEY_FOOTER) is True
        assert item.text == text
        assert history.can_undo

    def test_undo_add_header(self, hf_manager, page, history):
        hf_manager.add_header(page, "Test")
        assert len(page.content_items) == 1
        history.undo()
        assert len(page.content_items) == 0


class TestSetText:
    def test_set_text_updates_content(self, hf_manager, page, history):
        item = hf_manager.add_header(page, "Old Header")
        hf_manager.set_text(item, "New Header")
        assert item.text == "New Header"
        history.undo()
        assert item.text == "Old Header"

    def test_set_text_non_header_item(self, hf_manager, page, history):
        """修改非页眉页脚项也应生效（只改变文本）。"""
        normal = TextItem(text="Normal", rect=Rect(10, 10, 100, 20))
        page.add_item(normal)
        hf_manager.set_text(normal, "Changed")
        assert normal.text == "Changed"


class TestRemove:
    def test_remove_item(self, hf_manager, page, history):
        item = hf_manager.add_header(page, "To be removed")
        hf_manager.remove_item(page, item)
        assert item not in page.content_items
        history.undo()
        assert item in page.content_items

    def test_remove_all_headers(self, hf_manager, page, history):
        hf_manager.add_header(page, "Header 1")
        hf_manager.add_header(page, "Header 2")
        # 添加一个页脚以确保不会被误删
        hf_manager.add_footer(page, "Footer")
        removed = hf_manager.remove_all_headers(page)
        assert removed == 2
        assert len(page.content_items) == 1  # 只剩页脚
        # 撤销
        history.undo()
        assert len(page.content_items) == 3  # 恢复所有

    def test_remove_all_footers(self, hf_manager, page, history):
        hf_manager.add_footer(page, "Footer 1")
        hf_manager.add_header(page, "Header")
        removed = hf_manager.remove_all_footers(page)
        assert removed == 1
        assert len(page.content_items) == 1  # 只剩页眉
        history.undo()
        assert len(page.content_items) == 2


class TestApplyToDocument:
    def test_apply_header_to_document(self, hf_manager, empty_document, history):
        """测试将页眉应用到所有页面。"""
        # 先清空默认页的内容
        empty_document.pages[0].clear_items()
        # 添加额外一页
        from pdf_editor.core.page import Page
        empty_document.add_page(Page())
        # 应用到所有页面
        items = hf_manager.apply_header_to_document("Doc Header", position="left")
        # 应返回 2 个 item，对应两页
        assert len(items) == 2
        for page in empty_document.pages:
            h = hf_manager.get_headers(page)
            assert len(h) == 1
            assert h[0].text == "Doc Header"
        assert history.can_undo
        history.undo()
        for page in empty_document.pages:
            assert len(hf_manager.get_headers(page)) == 0

    def test_apply_footer_to_document(self, hf_manager, empty_document, history):
        empty_document.pages[0].clear_items()
        from pdf_editor.core.page import Page
        empty_document.add_page(Page())
        items = hf_manager.apply_footer_to_document("Doc Footer {page}", position="center")
        assert len(items) == 2
        for i, page in enumerate(empty_document.pages):
            f = hf_manager.get_footers(page)
            assert len(f) == 1
            assert f[0].text == "Doc Footer {page}"
        history.undo()
        for page in empty_document.pages:
            assert len(hf_manager.get_footers(page)) == 0

    def test_apply_header_odd_even(self, hf_manager, empty_document, history):
        """测试奇偶页不同的页眉应用。"""
        empty_document.pages[0].clear_items()
        from pdf_editor.core.page import Page
        for _ in range(3):  # 总共3页（第0页已有，再添加2页）
            empty_document.add_page(Page())
        # 3页：页码1（奇）、2（偶）、3（奇）
        items = hf_manager.apply_header_to_document(
            text="Even Header",
            odd_even=True,
            odd_text="Odd Header",
            position="right"
        )
        assert len(items) == 3
        # 第1页（索引0，页码1）奇数页
        h0 = hf_manager.get_headers(empty_document.pages[0])[0]
        assert h0.text == "Odd Header"
        # 第2页（索引1，页码2）偶数页
        h1 = hf_manager.get_headers(empty_document.pages[1])[0]
        assert h1.text == "Even Header"
        # 第3页（索引2，页码3）奇数页
        h2 = hf_manager.get_headers(empty_document.pages[2])[0]
        assert h2.text == "Odd Header"
        history.undo()
        for page in empty_document.pages:
            assert len(hf_manager.get_headers(page)) == 0


class TestQuery:
    def test_get_headers(self, hf_manager, page):
        hf_manager.add_header(page, "H1")
        hf_manager.add_header(page, "H2")
        hf_manager.add_footer(page, "F1")  # 不应干扰
        headers = hf_manager.get_headers(page)
        assert len(headers) == 2
        assert all(h.text.startswith("H") for h in headers)

    def test_get_footers(self, hf_manager, page):
        hf_manager.add_footer(page, "F1")
        hf_manager.add_footer(page, "F2")
        hf_manager.add_header(page, "H1")
        footers = hf_manager.get_footers(page)
        assert len(footers) == 2