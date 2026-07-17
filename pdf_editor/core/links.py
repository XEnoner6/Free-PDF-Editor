"""
超链接管理：支持添加、删除、编辑 URL 超链接和页面内跳转链接。
链接以 LinkItem 内容项形式存在，所有修改通过命令模式记录到 CommandHistory。
"""

from __future__ import annotations
import logging
from typing import List, Optional, Tuple

from .content_items import ContentItem, LinkItem
from .page import Page
from .operators import (
    Command,
    AddContentCommand,
    DeleteContentCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)


class LinkManager:
    """
    管理页面上的超链接区域（矩形热区）。
    支持两种类型：
        - URL 链接：点击后打开外部网页。
        - 页面跳转：点击后跳转到同一文档内的指定页面。
    """

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 添加链接
    # ------------------------------------------------------------------
    def add_url_link(
        self,
        page: Page,
        rect: Rect,
        url: str,
        border_color: Optional[Tuple[float, float, float]] = None,
        border_width: float = 0.0,
    ) -> LinkItem:
        """
        添加一个外部 URL 链接。

        Args:
            page: 目标页面。
            rect: 链接的矩形热区。
            url: 完整的 URL（如 https://example.com）。
            border_color: 边框颜色（可选）。
            border_width: 边框宽度（0 表示无可见边框）。

        Returns:
            创建的 LinkItem。
        """
        if not url:
            raise ValueError("URL 不能为空")

        item = LinkItem(
            url=url,
            rect=rect,
            border_color=border_color,
            border_width=border_width,
        )
        cmd = AddContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"添加 URL 链接: {url}")
        return item

    def add_page_link(
        self,
        page: Page,
        rect: Rect,
        target_page: int,
        border_color: Optional[Tuple[float, float, float]] = None,
        border_width: float = 0.0,
    ) -> LinkItem:
        """
        添加一个页面内跳转链接。

        Args:
            page: 链接所在的页面。
            rect: 链接热区。
            target_page: 目标页面索引（0 起始）。
            border_color: 边框颜色。
            border_width: 边框宽度。

        Returns:
            创建的 LinkItem。
        """
        if target_page < 0 or target_page >= len(self.document.pages):
            raise IndexError(f"目标页面索引 {target_page} 超出范围")

        item = LinkItem(
            page_link=target_page,
            rect=rect,
            border_color=border_color,
            border_width=border_width,
        )
        cmd = AddContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"添加页面跳转链接 -> 页面 {target_page}")
        return item

    # ------------------------------------------------------------------
    # 删除链接
    # ------------------------------------------------------------------
    def delete_link(self, page: Page, item: LinkItem) -> None:
        """删除一个链接热区。"""
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 修改链接属性
    # ------------------------------------------------------------------
    def set_url(self, item: LinkItem, url: str) -> None:
        """
        修改 URL 链接的目标地址。
        如果 item 原先为页面跳转链接，此操作会将其转为 URL 链接并清除 page_link。
        """
        if not url:
            raise ValueError("URL 不能为空")

        old_url = item.url
        old_page = item.page_link

        # 准备修改命令
        commands = []
        if old_url != url:
            commands.append(ChangePropertyCommand(item, "url", old_url, url))
        if old_page is not None:
            # 清除页面跳转
            commands.append(ChangePropertyCommand(item, "page_link", old_page, None))
        if commands:
            composite = CompositeCommand(commands, description="设置链接 URL")
            self.history.execute(composite)

    def set_page_link(self, item: LinkItem, target_page: int) -> None:
        """
        修改页面跳转链接的目标页面。
        如果 item 原先为 URL 链接，此操作会将其转为页面跳转并清除 url。
        """
        if target_page < 0 or target_page >= len(self.document.pages):
            raise IndexError(f"目标页面索引 {target_page} 超出范围")

        old_page = item.page_link
        old_url = item.url

        commands = []
        if old_page != target_page:
            commands.append(ChangePropertyCommand(item, "page_link", old_page, target_page))
        if old_url:
            commands.append(ChangePropertyCommand(item, "url", old_url, ""))
        if commands:
            composite = CompositeCommand(commands, description="设置页面跳转")
            self.history.execute(composite)

    def set_rect(self, item: LinkItem, rect: Rect) -> None:
        """调整链接热区的矩形区域。"""
        cmd = ChangePropertyCommand(item, "rect", item.rect, rect)
        self.history.execute(cmd)

    def set_border(self, item: LinkItem,
                   color: Optional[Tuple[float, float, float]] = None,
                   width: Optional[float] = None) -> None:
        """修改链接的边框样式。"""
        commands = []
        if width is not None and width != item.border_width:
            commands.append(ChangePropertyCommand(item, "border_width",
                                                  item.border_width, width))
        if color is not None and color != item.border_color:
            commands.append(ChangePropertyCommand(item, "border_color",
                                                  item.border_color, color))
        if commands:
            composite = CompositeCommand(commands, description="修改链接边框")
            self.history.execute(composite)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_links_on_page(self, page: Page) -> List[LinkItem]:
        """返回页面上所有的 LinkItem。"""
        return page.get_items_of_type(LinkItem)

    def find_link_at_point(self, page: Page, point: Point) -> Optional[LinkItem]:
        """返回指定点最上层的链接项（如果有）。"""
        item = page.find_item_at_point(point)
        if isinstance(item, LinkItem):
            return item
        return None