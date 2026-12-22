"""
文本编辑器：负责文本内容的创建、修改、属性设置等操作。
通过命令模式将编辑操作记录到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import logging
from typing import List, Optional, Tuple

from .content_items import ContentItem, TextItem, TextAlignment
from .page import Page
from .operators import (
    Command,
    AddContentCommand,
    DeleteContentCommand,
    EditTextCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)


class TextEditor:
    """
    封装所有与文本编辑相关的核心逻辑。

    不直接操作 UI，而是通过生成命令并加入 CommandHistory 来驱动文档修改。
    这样所有编辑都天然可撤销。

    属性:
        document: 当前打开的文档对象。
        history: 命令历史管理器。
    """

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例，用于记录和执行命令。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 创建与删除文本
    # ------------------------------------------------------------------
    def add_text(
        self,
        page: Page,
        text: str,
        rect: Rect,
        font_name: str = "Helvetica",
        font_size: float = 12.0,
        font_color: Tuple[float, float, float] = (0, 0, 0),
        bold: bool = False,
        italic: bool = False,
        alignment: TextAlignment = TextAlignment.LEFT,
    ) -> TextItem:
        """
        在指定页面创建一个新的文本块并添加到页面中（通过命令）。

        Args:
            page: 目标页面。
            text: 文本内容。
            rect: 文本区域矩形（位置和大小）。
            font_name: 字体名称。
            font_size: 字号。
            font_color: RGB 颜色元组 (0~1)。
            bold: 是否粗体。
            italic: 是否斜体。
            alignment: 对齐方式。

        Returns:
            创建的 TextItem 对象。
        """
        new_item = TextItem(
            text=text,
            rect=rect,
            font_name=font_name,
            font_size=font_size,
            font_color=font_color,
            bold=bold,
            italic=italic,
            alignment=alignment,
        )
        cmd = AddContentCommand(page, new_item)
        self.history.execute(cmd)
        logger.info(f"添加文本: '{text[:20]}...' 到页面")
        return new_item

    def delete_text(self, page: Page, item: TextItem) -> None:
        """
        删除页面上的一个文本项（通过命令）。

        Args:
            page: 文本所在的页面。
            item: 要删除的 TextItem 实例。
        """
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"删除文本项: {item}")

    # ------------------------------------------------------------------
    # 修改文本内容
    # ------------------------------------------------------------------
    def set_text(self, item: TextItem, new_text: str) -> None:
        """
        修改文本项的文字内容。

        Args:
            item: 目标 TextItem。
            new_text: 新的文本字符串。
        """
        if new_text == item.text:
            # 内容没变：不记入历史（否则多出一步什么都不做的撤销，还会清空重做记录）
            return
        cmd = EditTextCommand(item, new_text)
        self.history.execute(cmd)
        logger.debug(f"修改文本内容为: '{new_text[:20]}...'")

    # ------------------------------------------------------------------
    # 修改字体属性
    # ------------------------------------------------------------------
    def set_font_name(self, item: TextItem, font_name: str) -> None:
        self._change_property(item, "font_name", item.font_name, font_name)

    def set_font_size(self, item: TextItem, font_size: float) -> None:
        self._change_property(item, "font_size", item.font_size, font_size)

    def set_font_color(self, item: TextItem, color: Tuple[float, float, float]) -> None:
        self._change_property(item, "font_color", item.font_color, color)

    def set_bold(self, item: TextItem, bold: bool) -> None:
        self._change_property(item, "bold", item.bold, bold)

    def set_italic(self, item: TextItem, italic: bool) -> None:
        self._change_property(item, "italic", item.italic, italic)

    def set_alignment(self, item: TextItem, alignment: TextAlignment) -> None:
        self._change_property(item, "alignment", item.alignment, alignment)

    def set_line_spacing(self, item: TextItem, spacing: float) -> None:
        self._change_property(item, "line_spacing", item.line_spacing, spacing)

    # ------------------------------------------------------------------
    # 批量属性修改（一次命令完成多项更改，作为复合命令）
    # ------------------------------------------------------------------
    def set_font_style(
        self,
        item: TextItem,
        font_name: Optional[str] = None,
        font_size: Optional[float] = None,
        font_color: Optional[Tuple[float, float, float]] = None,
        bold: Optional[bool] = None,
        italic: Optional[bool] = None,
        alignment: Optional[TextAlignment] = None,
    ) -> None:
        """
        同时修改多个字体/段落属性，作为一次复合命令执行。
        未指定的属性保持原值。

        Args:
            item: 目标 TextItem。
            font_name: 新字体名称。
            font_size: 新字号。
            font_color: 新颜色。
            bold: 是否粗体。
            italic: 是否斜体。
            alignment: 对齐方式。
        """
        commands: List[Command] = []
        if font_name is not None and font_name != item.font_name:
            commands.append(ChangePropertyCommand(item, "font_name", item.font_name, font_name))
        if font_size is not None and font_size != item.font_size:
            commands.append(ChangePropertyCommand(item, "font_size", item.font_size, font_size))
        if font_color is not None and font_color != item.font_color:
            commands.append(ChangePropertyCommand(item, "font_color", item.font_color, font_color))
        if bold is not None and bold != item.bold:
            commands.append(ChangePropertyCommand(item, "bold", item.bold, bold))
        if italic is not None and italic != item.italic:
            commands.append(ChangePropertyCommand(item, "italic", item.italic, italic))
        if alignment is not None and alignment != item.alignment:
            commands.append(ChangePropertyCommand(item, "alignment", item.alignment, alignment))

        if commands:
            composite = CompositeCommand(commands, description="修改文本样式")
            self.history.execute(composite)
        else:
            logger.debug("未提供任何需要修改的属性")

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def get_text_items_on_page(self, page: Page) -> List[TextItem]:
        """返回页面上所有的 TextItem。"""
        return page.get_items_of_type(TextItem)

    def find_text_at_point(self, page: Page, point: Point) -> Optional[TextItem]:
        """返回位于指定点最上层的 TextItem（如果有）。"""
        item = page.find_item_at_point(point)
        if isinstance(item, TextItem):
            return item
        return None

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _change_property(self, item: ContentItem, prop: str, old_val, new_val) -> None:
        """通过 ChangePropertyCommand 修改单个属性。"""
        if old_val == new_val:
            return
        cmd = ChangePropertyCommand(item, prop, old_val, new_val)
        self.history.execute(cmd)
        logger.debug(f"修改属性 {prop}: {old_val} -> {new_val}")