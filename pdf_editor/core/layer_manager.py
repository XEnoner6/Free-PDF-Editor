"""
图层管理器：控制页面上内容项的叠加顺序（Z 序）、可见性和锁定状态。
所有操作通过命令模式记录到 CommandHistory，支持撤销/重做。
"""

from __future__ import annotations
import logging
from typing import Optional

from .content_items import ContentItem
from .page import Page
from .operators import (
    Command,
    ChangePropertyCommand,
    CommandHistory,
)

logger = logging.getLogger(__name__)


class ReorderCommand(Command):
    """
    将内容项移动到指定 Z 序位置的命令。
    记录旧索引和新索引，通过 Page.reorder_item 实现。
    """

    def __init__(self, page: Page, item: ContentItem, new_index: int,
                 description: str = "调整图层顺序"):
        super().__init__()
        self.page = page
        self.item = item
        self.new_index = new_index
        self.old_index: Optional[int] = None
        # 覆盖基类 description 属性
        self._description = description

    @property
    def description(self) -> str:
        return self._description

    def execute(self) -> None:
        if self.item not in self.page.content_items:
            raise ValueError("内容项不在当前页面中")
        self.old_index = self.page.content_items.index(self.item)
        if self.old_index == self.new_index:
            logger.debug("ReorderCommand: 项已在目标位置，跳过")
            return
        self.page.reorder_item(self.item, self.new_index)
        logger.debug(f"重新排序: 从索引 {self.old_index} 移到 {self.new_index}")

    def undo(self) -> None:
        if self.old_index is not None:
            # 恢复到原始索引
            self.page.reorder_item(self.item, self.old_index)
            logger.debug(f"撤销排序: 恢复到索引 {self.old_index}")


class LayerManager:
    """
    管理图层操作，包括 Z 序调整、显示/隐藏、锁定/解锁。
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
    # Z 序调整
    # ------------------------------------------------------------------
    def bring_to_front(self, page: Page, item: ContentItem) -> None:
        """将内容项移到最顶层。"""
        if not page.content_items:
            return
        new_index = len(page.content_items) - 1
        self._reorder(page, item, new_index, "置顶")

    def send_to_back(self, page: Page, item: ContentItem) -> None:
        """将内容项移到最底层。"""
        new_index = 0
        self._reorder(page, item, new_index, "置底")

    def bring_forward(self, page: Page, item: ContentItem) -> None:
        """将内容项上移一层。"""
        if item not in page.content_items:
            raise ValueError("内容项不在页面中")
        current_index = page.content_items.index(item)
        if current_index < len(page.content_items) - 1:
            new_index = current_index + 1
            self._reorder(page, item, new_index, "上移一层")
        else:
            logger.debug("已是顶层，无法上移")

    def send_backward(self, page: Page, item: ContentItem) -> None:
        """将内容项下移一层。"""
        if item not in page.content_items:
            raise ValueError("内容项不在页面中")
        current_index = page.content_items.index(item)
        if current_index > 0:
            new_index = current_index - 1
            self._reorder(page, item, new_index, "下移一层")
        else:
            logger.debug("已是底层，无法下移")

    def move_to_index(self, page: Page, item: ContentItem, index: int) -> None:
        """将内容项移动到指定索引位置。"""
        if index < 0 or index >= len(page.content_items):
            raise ValueError(f"索引 {index} 超出范围 [0, {len(page.content_items)-1}]")
        self._reorder(page, item, index, f"移动到索引 {index}")

    # ------------------------------------------------------------------
    # 可见性控制
    # ------------------------------------------------------------------
    def set_visible(self, item: ContentItem, visible: bool) -> None:
        """设置内容项的可见性。"""
        if visible == item.visible:
            return
        cmd = ChangePropertyCommand(item, "visible", item.visible, visible)
        self.history.execute(cmd)
        logger.debug(f"设置 {item} 可见性为 {visible}")

    def toggle_visibility(self, item: ContentItem) -> None:
        """切换内容项的可见性。"""
        self.set_visible(item, not item.visible)

    # ------------------------------------------------------------------
    # 锁定状态控制
    # ------------------------------------------------------------------
    def set_locked(self, item: ContentItem, locked: bool) -> None:
        """设置内容项的锁定状态。锁定后无法被选择和编辑。"""
        if locked == item.locked:
            return
        cmd = ChangePropertyCommand(item, "locked", item.locked, locked)
        self.history.execute(cmd)
        logger.debug(f"设置 {item} 锁定状态为 {locked}")

    def toggle_lock(self, item: ContentItem) -> None:
        """切换内容项的锁定状态。"""
        self.set_locked(item, not item.locked)

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------
    def _reorder(self, page: Page, item: ContentItem, new_index: int, description: str) -> None:
        """创建并执行排序命令。"""
        if item not in page.content_items:
            raise ValueError("内容项不在页面中")
        if new_index < 0 or new_index >= len(page.content_items):
            raise ValueError(f"目标索引 {new_index} 超出范围")
        current = page.content_items.index(item)
        if current == new_index:
            logger.debug(f"{description}: 已在目标位置，无需移动")
            return
        cmd = ReorderCommand(page, item, new_index, description)
        self.history.execute(cmd)