"""
页眉页脚管理：支持在文档页面上添加/编辑文字页眉页脚，包含页码、日期等占位符。
通过命令模式记录修改，支持撤销/重做。
"""

from __future__ import annotations
import logging
from typing import Dict, List, Optional, Tuple

from .content_items import TextItem, TextAlignment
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

# 支持的占位符
PLACEHOLDER_PAGE_NUMBER = "{page}"       # 当前页码
PLACEHOLDER_TOTAL_PAGES = "{total}"      # 总页数
PLACEHOLDER_DATE = "{date}"              # 当前日期
PLACEHOLDER_TIME = "{time}"              # 当前时间

# 自定义属性标记页眉页脚
CUSTOM_KEY_HEADER = "is_header"
CUSTOM_KEY_FOOTER = "is_footer"


class HeaderFooterManager:
    """
    管理文档的页眉和页脚。

    页眉/页脚以 TextItem 的形式添加到页面上，并通过 custom_data 标记类型。
    支持占位符，实际内容在渲染时由渲染器替换。
    """

    def __init__(self, document, history: CommandHistory):
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 添加上下文：页眉
    # ------------------------------------------------------------------
    def add_header(
        self,
        page: Page,
        text: str,
        position: str = "center",
        font_name: str = "Helvetica",
        font_size: float = 10,
        color: Tuple[float, float, float] = (0, 0, 0),
        opacity: float = 1.0,
    ) -> TextItem:
        """
        在指定页面顶部添加页眉文字。

        Args:
            page: 目标页面。
            text: 页眉内容，可包含 {page}, {total}, {date} 等占位符。
            position: 水平位置 'left', 'center', 'right'。
            font_name: 字体。
            font_size: 字号。
            color: 文字颜色。
            opacity: 不透明度。

        Returns:
            创建的 TextItem。
        """
        rect = self._calc_header_rect(page, position, font_size, text)
        item = TextItem(
            text=text,
            rect=rect,
            font_name=font_name,
            font_size=font_size,
            font_color=color,
            alignment=TextAlignment.CENTER if position == "center" else TextAlignment.LEFT,
        )
        item.opacity = opacity
        item.locked = True
        item.custom_data[CUSTOM_KEY_HEADER] = True
        cmd = AddContentCommand(page, item)
        self.history.execute(cmd)
        return item

    # ------------------------------------------------------------------
    # 添加页脚
    # ------------------------------------------------------------------
    def add_footer(
        self,
        page: Page,
        text: str,
        position: str = "center",
        font_name: str = "Helvetica",
        font_size: float = 10,
        color: Tuple[float, float, float] = (0, 0, 0),
        opacity: float = 1.0,
    ) -> TextItem:
        """
        在指定页面底部添加页脚文字。

        Args:
            page: 目标页面。
            text: 页脚内容，可包含占位符。
            position: 水平位置 'left', 'center', 'right'。
            font_name: 字体。
            font_size: 字号。
            color: 文字颜色。
            opacity: 不透明度。

        Returns:
            创建的 TextItem。
        """
        rect = self._calc_footer_rect(page, position, font_size, text)
        item = TextItem(
            text=text,
            rect=rect,
            font_name=font_name,
            font_size=font_size,
            font_color=color,
            alignment=TextAlignment.CENTER if position == "center" else TextAlignment.LEFT,
        )
        item.opacity = opacity
        item.locked = True
        item.custom_data[CUSTOM_KEY_FOOTER] = True
        cmd = AddContentCommand(page, item)
        self.history.execute(cmd)
        return item

    # ------------------------------------------------------------------
    # 编辑已有页眉/页脚文本
    # ------------------------------------------------------------------
    def set_text(self, item: TextItem, new_text: str) -> None:
        """修改页眉/页脚的文本内容。"""
        if not self._is_header_footer(item):
            logger.warning("目标不是页眉或页脚，仍将修改文本")
        cmd = ChangePropertyCommand(item, "text", item.text, new_text)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 删除单个页眉/页脚项
    # ------------------------------------------------------------------
    def remove_item(self, page: Page, item: TextItem) -> None:
        """从页面移除指定的页眉/页脚项。"""
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 批量移除页面上所有页眉或页脚
    # ------------------------------------------------------------------
    def remove_all_headers(self, page: Page) -> int:
        """移除指定页面的所有页眉。返回移除的数量。"""
        return self._remove_all_by_key(page, CUSTOM_KEY_HEADER, "页眉")

    def remove_all_footers(self, page: Page) -> int:
        """移除指定页面的所有页脚。返回移除的数量。"""
        return self._remove_all_by_key(page, CUSTOM_KEY_FOOTER, "页脚")

    # ------------------------------------------------------------------
    # 应用统一页眉到所有页面（奇偶页可不同）
    # ------------------------------------------------------------------
    def apply_header_to_document(
        self,
        text: str,
        odd_even: bool = False,
        odd_text: Optional[str] = None,
        position: str = "center",
        font_name: str = "Helvetica",
        font_size: float = 10,
        color: Tuple[float, float, float] = (0, 0, 0),
    ) -> List[TextItem]:
        """
        将页眉应用到所有页面。支持奇偶页不同文本。

        Args:
            text: 页眉文本（用于奇数页或所有页）。
            odd_even: 是否启用奇偶页不同。
            odd_text: 奇数页文本（如果 odd_even=True 且未指定，则使用 text）。
            position: 水平位置。
            font_name: 字体。
            font_size: 字号。
            color: 颜色。

        Returns:
            创建的所有 TextItem 列表。
        """
        items = []
        commands = []
        for idx, page in enumerate(self.document.pages):
            page_num = idx + 1
            if odd_even and page_num % 2 == 0:  # 偶数页
                page_text = text  # 偶数页使用 text 参数
            else:
                page_text = odd_text if odd_text else text
            item = TextItem(
                text=page_text,
                rect=self._calc_header_rect(page, position, font_size, page_text),
                font_name=font_name,
                font_size=font_size,
                font_color=color,
                alignment=TextAlignment.CENTER if position == "center" else TextAlignment.LEFT,
            )
            item.locked = True
            item.custom_data[CUSTOM_KEY_HEADER] = True
            commands.append(AddContentCommand(page, item))
            items.append(item)
        if commands:
            composite = CompositeCommand(commands, description="应用页眉到所有页面")
            self.history.execute(composite)
        return items

    def apply_footer_to_document(
        self,
        text: str,
        odd_even: bool = False,
        odd_text: Optional[str] = None,
        position: str = "center",
        font_name: str = "Helvetica",
        font_size: float = 10,
        color: Tuple[float, float, float] = (0, 0, 0),
    ) -> List[TextItem]:
        """将页脚应用到所有页面，支持奇偶页不同。"""
        items = []
        commands = []
        for idx, page in enumerate(self.document.pages):
            page_num = idx + 1
            if odd_even and page_num % 2 == 0:
                page_text = text
            else:
                page_text = odd_text if odd_text else text
            item = TextItem(
                text=page_text,
                rect=self._calc_footer_rect(page, position, font_size, page_text),
                font_name=font_name,
                font_size=font_size,
                font_color=color,
                alignment=TextAlignment.CENTER if position == "center" else TextAlignment.LEFT,
            )
            item.locked = True
            item.custom_data[CUSTOM_KEY_FOOTER] = True
            commands.append(AddContentCommand(page, item))
            items.append(item)
        if commands:
            composite = CompositeCommand(commands, description="应用页脚到所有页面")
            self.history.execute(composite)
        return items

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def get_headers(self, page: Page) -> List[TextItem]:
        """获取页面上的所有页眉项。"""
        return [item for item in page.content_items
                if isinstance(item, TextItem) and item.custom_data.get(CUSTOM_KEY_HEADER)]

    def get_footers(self, page: Page) -> List[TextItem]:
        """获取页面上的所有页脚项。"""
        return [item for item in page.content_items
                if isinstance(item, TextItem) and item.custom_data.get(CUSTOM_KEY_FOOTER)]

    @staticmethod
    def _is_header_footer(item) -> bool:
        return (isinstance(item, TextItem) and
                (item.custom_data.get(CUSTOM_KEY_HEADER) or
                 item.custom_data.get(CUSTOM_KEY_FOOTER)))

    # ------------------------------------------------------------------
    # 内部布局计算
    # ------------------------------------------------------------------
    def _calc_header_rect(self, page: Page, position: str, font_size: float, text: str) -> Rect:
        media = page.media_box or (0, 0, 595.28, 841.89)
        page_width = media[2] - media[0]
        # 页眉距离顶部边缘 30pt，文本高度约为 font_size*1.2
        height = font_size * 1.2
        y = media[3] - 40  # 顶部往下 40pt 作为页眉底部基准
        est_width = len(text) * font_size * 0.5  # 粗略宽度
        if position == "left":
            x = 40
        elif position == "right":
            x = page_width - est_width - 40
        else:  # center
            x = (page_width - est_width) / 2
        return Rect(x, y, est_width, height)

    def _calc_footer_rect(self, page: Page, position: str, font_size: float, text: str) -> Rect:
        media = page.media_box or (0, 0, 595.28, 841.89)
        page_width = media[2] - media[0]
        height = font_size * 1.2
        y = 30  # 距底部 30pt
        est_width = len(text) * font_size * 0.5
        if position == "left":
            x = 40
        elif position == "right":
            x = page_width - est_width - 40
        else:
            x = (page_width - est_width) / 2
        return Rect(x, y, est_width, height)

    # ------------------------------------------------------------------
    # 批量删除
    # ------------------------------------------------------------------
    def _remove_all_by_key(self, page: Page, key: str, desc: str) -> int:
        to_remove = [item for item in page.content_items
                     if isinstance(item, TextItem) and item.custom_data.get(key)]
        if not to_remove:
            return 0
        commands = [DeleteContentCommand(page, item) for item in to_remove]
        composite = CompositeCommand(commands, description=f"移除{desc}")
        self.history.execute(composite)
        return len(to_remove)