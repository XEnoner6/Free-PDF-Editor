"""
页眉页脚管理：支持在文档页面上添加/编辑文字页眉页脚，包含页码、日期等占位符。
通过命令模式记录修改，支持撤销/重做。
"""

from __future__ import annotations
import logging
from typing import Dict, List, Optional, Tuple

from .content_items import TextItem, TextAlignment
from .page import Page
from .page_geometry import display_box
from .placeholders import HEADER_KEY, FOOTER_KEY, resolve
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
CUSTOM_KEY_HEADER = HEADER_KEY
CUSTOM_KEY_FOOTER = FOOTER_KEY

# 靠左 / 居中 / 靠右：文字在自己的框里也按同一边对齐。
# 占位符换成实际页码后长短会变，这样靠右的页脚右边缘始终对齐。
_ALIGNMENTS = {"left": TextAlignment.LEFT, "center": TextAlignment.CENTER, "right": TextAlignment.RIGHT}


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
        rect = self._calc_header_rect(page, position, font_size, self._shown_text(page, text))
        item = TextItem(
            text=text,
            rect=rect,
            font_name=font_name,
            font_size=font_size,
            font_color=color,
            alignment=_ALIGNMENTS.get(position, TextAlignment.LEFT),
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
        rect = self._calc_footer_rect(page, position, font_size, self._shown_text(page, text))
        item = TextItem(
            text=text,
            rect=rect,
            font_name=font_name,
            font_size=font_size,
            font_color=color,
            alignment=_ALIGNMENTS.get(position, TextAlignment.LEFT),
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
        opacity: float = 1.0,
        progress=None,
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
        total = len(self.document.pages)
        self.history.begin_group()
        try:
            for idx, page in enumerate(self.document.pages):
                page_num = idx + 1
                if odd_even and page_num % 2 == 0:  # 偶数页
                    page_text = text  # 偶数页使用 text 参数
                else:
                    page_text = odd_text if odd_text else text
                item = TextItem(
                    text=page_text,
                    rect=self._calc_header_rect(page, position, font_size, resolve(page_text, page_num, total)),
                    font_name=font_name,
                    font_size=font_size,
                    font_color=color,
                    alignment=_ALIGNMENTS.get(position, TextAlignment.LEFT),
                )
                item.opacity = opacity
                item.locked = True
                item.custom_data[CUSTOM_KEY_HEADER] = True
                # 一页一页加（合成一步撤销）：每页第一次改动前要先解析，页数多时中途能显示进度
                self.history.execute(AddContentCommand(page, item))
                items.append(item)
                if progress is not None:
                    progress(page_num, total)
        finally:
            self.history.end_group("应用页眉到所有页面")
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
        opacity: float = 1.0,
        progress=None,
    ) -> List[TextItem]:
        """将页脚应用到所有页面，支持奇偶页不同。"""
        items = []
        total = len(self.document.pages)
        self.history.begin_group()
        try:
            for idx, page in enumerate(self.document.pages):
                page_num = idx + 1
                if odd_even and page_num % 2 == 0:
                    page_text = text
                else:
                    page_text = odd_text if odd_text else text
                item = TextItem(
                    text=page_text,
                    rect=self._calc_footer_rect(page, position, font_size, resolve(page_text, page_num, total)),
                    font_name=font_name,
                    font_size=font_size,
                    font_color=color,
                    alignment=_ALIGNMENTS.get(position, TextAlignment.LEFT),
                )
                item.opacity = opacity
                item.locked = True
                item.custom_data[CUSTOM_KEY_FOOTER] = True
                # 一页一页加（合成一步撤销）：每页第一次改动前要先解析，页数多时中途能显示进度
                self.history.execute(AddContentCommand(page, item))
                items.append(item)
                if progress is not None:
                    progress(page_num, total)
        finally:
            self.history.end_group("应用页脚到所有页面")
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
    # 内容项用的是页面坐标：原点在左上角、y 向下（与画布和保存时一致）。
    # 页面范围取实际显示的区域（display_box），横向（带 /Rotate）或裁剪过的页面也放得对。
    def _calc_header_rect(self, page: Page, position: str, font_size: float, text: str) -> Rect:
        x0, y0, x1, _y1 = display_box(page)
        # 文本高度约为 font_size*1.2
        height = font_size * 1.2
        # 页眉底边在页面顶边往下 40pt 处；字号很大时也不超出页面顶边
        y = y0 + max(0.0, 40 - height)
        est_width = self._estimate_width(text, font_size)
        return Rect(self._calc_x(x0, x1, position, est_width), y, est_width, height)

    def _calc_footer_rect(self, page: Page, position: str, font_size: float, text: str) -> Rect:
        x0, y0, x1, y1 = display_box(page)
        height = font_size * 1.2
        # 页脚底边距页面底边 30pt
        y = max(y0, y1 - 30 - height)
        est_width = self._estimate_width(text, font_size)
        return Rect(self._calc_x(x0, x1, position, est_width), y, est_width, height)

    def _shown_text(self, page: Page, text: str) -> str:
        """这一页上实际显示出来的文字（占位符换成页码等），用来估算宽度。"""
        pages = self.document.pages
        try:
            number = pages.index(page) + 1
        except ValueError:
            number = 1
        return resolve(text, number, len(pages))

    @staticmethod
    def _estimate_width(text: str, font_size: float) -> float:
        """粗略估算一行文字的宽度：汉字等全角字符按一个字宽，其余按半个字宽。
        （都按半个字宽算的话，靠右的中文页眉会伸到页面外面被截掉。）"""
        units = sum(1.0 if ord(ch) >= 0x2E80 else 0.5 for ch in text)
        return units * font_size

    @staticmethod
    def _calc_x(x0: float, x1: float, position: str, est_width: float) -> float:
        """按水平位置（left / center / right）算出文字左边的 x，左右各留 40pt。"""
        if position == "left":
            return x0 + 40
        if position == "right":
            return x1 - est_width - 40
        return x0 + ((x1 - x0) - est_width) / 2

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