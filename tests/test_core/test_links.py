"""
test_links.py - 超链接管理模块的单元测试。
测试 LinkManager 的添加、删除、属性修改、查询及撤销/重做。
"""

import pytest
from pdf_editor.core.links import LinkManager
from pdf_editor.core.content_items import LinkItem
from pdf_editor.core.operators import CommandHistory
from pdf_editor.utils.geometry import Rect, Point


@pytest.fixture
def page(empty_document):
    """返回一个干净的页面。"""
    return empty_document.pages[0]


@pytest.fixture
def link_manager(empty_document, history):
    """创建 LinkManager 实例。"""
    return LinkManager(empty_document, history)


class TestAddLink:
    def test_add_url_link(self, link_manager, page, history):
        """添加 URL 链接应创建 LinkItem 并加入页面。"""
        rect = Rect(10, 20, 100, 30)
        url = "https://example.com"
        item = link_manager.add_url_link(page, rect, url)
        assert isinstance(item, LinkItem)
        assert item.url == url
        assert item.page_link is None
        assert item.rect == rect
        assert item in page.content_items
        assert history.can_undo

    def test_add_page_link(self, link_manager, page, history):
        """添加页面跳转链接应创建 LinkItem。"""
        rect = Rect(50, 60, 80, 40)
        target = 0  # 跳转到第1页
        item = link_manager.add_page_link(page, rect, target)
        assert isinstance(item, LinkItem)
        assert item.page_link == target
        assert item.url == ""
        assert item in page.content_items
        assert history.can_undo

    def test_add_url_link_empty_url_raises(self, link_manager, page):
        """空 URL 应抛出 ValueError。"""
        with pytest.raises(ValueError):
            link_manager.add_url_link(page, Rect(0, 0, 10, 10), "")

    def test_add_page_link_invalid_page(self, link_manager, page):
        """目标页面超出范围应抛出 IndexError。"""
        with pytest.raises(IndexError):
            link_manager.add_page_link(page, Rect(0, 0, 10, 10), 999)

    def test_undo_add_removes_link(self, link_manager, page, history):
        """撤销添加应移除链接项。"""
        rect = Rect(10, 10, 100, 20)
        link_manager.add_url_link(page, rect, "http://a.com")
        assert len(page.content_items) == 1
        history.undo()
        assert len(page.content_items) == 0


class TestDeleteLink:
    def test_delete_link(self, link_manager, page, history):
        rect = Rect(0, 0, 50, 20)
        item = link_manager.add_url_link(page, rect, "http://del.me")
        link_manager.delete_link(page, item)
        assert item not in page.content_items
        assert history.can_undo

    def test_undo_delete_restores_link(self, link_manager, page, history):
        rect = Rect(10, 10, 50, 20)
        item = link_manager.add_url_link(page, rect, "http://keep.me")
        link_manager.delete_link(page, item)
        history.undo()
        assert item in page.content_items


class TestModifyLink:
    def test_set_url_changes_url(self, link_manager, page, history):
        rect = Rect(10, 10, 80, 30)
        item = link_manager.add_url_link(page, rect, "http://old.com")
        link_manager.set_url(item, "http://new.com")
        assert item.url == "http://new.com"
        assert item.page_link is None  # 仍为 None
        history.undo()
        assert item.url == "http://old.com"

    def test_set_url_converts_page_link_to_url(self, link_manager, page, history):
        """对原为页面跳转的链接设置 URL，应清除 page_link 并设置 url。"""
        rect = Rect(0, 0, 50, 50)
        item = link_manager.add_page_link(page, rect, target_page=0)
        link_manager.set_url(item, "http://converted.com")
        assert item.url == "http://converted.com"
        assert item.page_link is None
        history.undo()
        assert item.page_link == 0
        assert item.url == ""

    def test_set_page_link_changes_target(self, link_manager, page, history):
        rect = Rect(10, 10, 50, 20)
        item = link_manager.add_page_link(page, rect, target_page=0)
        link_manager.set_page_link(item, 1)  # 假设有两页？文档只有一页，但可以先测试超范围？需要跳过范围检查？实际上 set_page_link 内部会检查范围。
        # 我们的测试文档只有一页，索引0有效，索引1无效。需要在 fixture 中添加第二页。
        # 为了测试通过，我们临时添加第二页。
        from pdf_editor.core.page import Page
        link_manager.document.add_page(Page())  # 现在有两页 (0,1)
        link_manager.set_page_link(item, 1)
        assert item.page_link == 1
        assert item.url == ""
        history.undo()
        assert item.page_link == 0

    def test_set_page_link_converts_url_to_page(self, link_manager, page, history):
        """原为 URL 链接，设置页面跳转后应清除 url。"""
        rect = Rect(0, 0, 30, 30)
        item = link_manager.add_url_link(page, rect, "http://url.com")
        # 确保文档有两页
        from pdf_editor.core.page import Page
        link_manager.document.add_page(Page())
        link_manager.set_page_link(item, 1)
        assert item.page_link == 1
        assert item.url == ""
        history.undo()
        assert item.url == "http://url.com"
        assert item.page_link is None

    def test_set_rect(self, link_manager, page, history):
        rect = Rect(10, 20, 100, 30)
        item = link_manager.add_url_link(page, rect, "http://a.com")
        new_rect = Rect(50, 60, 200, 40)
        link_manager.set_rect(item, new_rect)
        assert item.rect == new_rect
        history.undo()
        assert item.rect == rect

    def test_set_border(self, link_manager, page, history):
        rect = Rect(10, 10, 100, 20)
        item = link_manager.add_url_link(page, rect, "http://b.com")
        link_manager.set_border(item, color=(1, 0, 0), width=2.0)
        assert item.border_color == (1, 0, 0)
        assert item.border_width == 2.0
        history.undo()
        assert item.border_color is None
        assert item.border_width == 0.0

    def test_set_border_partial(self, link_manager, page):
        rect = Rect(10, 10, 100, 20)
        item = link_manager.add_url_link(page, rect, "http://b.com")
        link_manager.set_border(item, width=1.5)
        assert item.border_width == 1.5
        assert item.border_color is None  # 未改变


class TestQuery:
    def test_get_links_on_page(self, link_manager, page):
        rect1 = Rect(0, 0, 10, 10)
        rect2 = Rect(20, 20, 30, 30)
        item1 = link_manager.add_url_link(page, rect1, "http://1.com")
        item2 = link_manager.add_page_link(page, rect2, target_page=0)
        links = link_manager.get_links_on_page(page)
        assert len(links) == 2
        assert item1 in links and item2 in links

    def test_find_link_at_point(self, link_manager, page):
        rect = Rect(50, 50, 100, 40)
        item = link_manager.add_url_link(page, rect, "http://click.com")
        found = link_manager.find_link_at_point(page, Point(60, 60))
        assert found is item
        not_found = link_manager.find_link_at_point(page, Point(0, 0))
        assert not_found is None