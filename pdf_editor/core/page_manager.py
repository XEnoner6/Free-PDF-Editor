"""
页面管理器：处理文档页面的插入、删除、复制、旋转、提取与替换等操作。
所有修改通过命令模式记录到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import copy
import logging
from typing import List, Optional, Tuple

from .document import Document
from .page import Page
from .operators import Command, CommandHistory

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 页面操作命令
# ----------------------------------------------------------------------
class InsertPageCommand(Command):
    """在指定位置插入页面的命令。"""

    def __init__(self, document: Document, page: Page, index: Optional[int] = None):
        self.document = document
        self.page = page
        self.index = index  # None 表示末尾
        self._actual_index: Optional[int] = None

    def execute(self) -> None:
        self.document.add_page(self.page, self.index)
        self._actual_index = self.document.pages.index(self.page)

    def undo(self) -> None:
        if self._actual_index is not None and self._actual_index < len(self.document.pages):
            if self.document.pages[self._actual_index] is self.page:
                self.document.delete_page(self._actual_index)


class DeletePageCommand(Command):
    """删除指定索引的页面。"""

    def __init__(self, document: Document, index: int):
        self.document = document
        self.index = index
        self._deleted_page: Optional[Page] = None

    def execute(self) -> None:
        if self.index < 0 or self.index >= len(self.document.pages):
            raise IndexError(f"页面索引 {self.index} 超出范围")
        self._deleted_page = self.document.pages[self.index]
        self.document.delete_page(self.index)

    def undo(self) -> None:
        if self._deleted_page is not None:
            self.document.add_page(self._deleted_page, self.index)


class MovePageCommand(Command):
    """将页面从一个位置移动到另一个位置。"""

    def __init__(self, document: Document, from_index: int, to_index: int):
        self.document = document
        self.from_index = from_index
        self.to_index = to_index

    def execute(self) -> None:
        self._page = self.document.pages[self.from_index]
        self.document.move_page(self.from_index, self.to_index)

    def undo(self) -> None:
        # 按页面对象找到当前位置，再移回原位置
        pages = self.document.pages
        page = getattr(self, "_page", None)
        if page is None or page not in pages:
            return
        pages.insert(self.from_index, pages.pop(pages.index(page)))
        self.document.modified = True

    def redo(self) -> None:
        pages = self.document.pages
        page = getattr(self, "_page", None)
        if page is None or page not in pages:
            return
        pages.insert(self.to_index, pages.pop(pages.index(page)))
        self.document.modified = True


class RotatePageCommand(Command):
    """旋转指定页面。"""

    def __init__(self, page: Page, angle: int):
        """
        Args:
            page: 目标页面对象。
            angle: 旋转增量（如 90 表示顺时针 90 度），最终旋转 = (旧旋转 + angle) % 360。
        """
        self.page = page
        self.angle = angle
        self._old_rotation = page.rotation

    def execute(self) -> None:
        self.page.rotation = (self._old_rotation + self.angle) % 360

    def undo(self) -> None:
        self.page.rotation = self._old_rotation


class ExtractPagesCommand(Command):
    """提取页面范围到新文档（实际是创建一个新的 Document，对原文档无影响，因此不提供 undo）。"""

    def __init__(self, document: Document, start: int, end: int):
        self.document = document
        self.start = start
        self.end = end
        self.extracted_doc: Optional[Document] = None

    def execute(self) -> None:
        self.extracted_doc = self.document.extract_pages(self.start, self.end)

    def undo(self) -> None:
        # 提取操作不会修改原文档，因此撤销无需操作
        pass


class ReplacePageCommand(Command):
    """替换指定页面为另一个页面对象。"""

    def __init__(self, document: Document, index: int, new_page: Page):
        self.document = document
        self.index = index
        self.new_page = new_page
        self._old_page: Optional[Page] = None

    def execute(self) -> None:
        if self.index < 0 or self.index >= len(self.document.pages):
            raise IndexError("页面索引无效")
        self._old_page = self.document.pages[self.index]
        # 替换：先删除旧页面，再插入新页面
        self.document.delete_page(self.index)
        self.document.add_page(self.new_page, self.index)

    def undo(self) -> None:
        if self._old_page is not None:
            # 删除新页面，恢复旧页面
            self.document.delete_page(self.index)
            self.document.add_page(self._old_page, self.index)


# ----------------------------------------------------------------------
# 页面管理器
# ----------------------------------------------------------------------
class PageManager:
    """
    提供高级页面操作接口，所有修改通过命令历史执行，支持撤销。
    """

    def __init__(self, document: Document, history: CommandHistory):
        """
        Args:
            document: 文档对象。
            history: 命令历史管理器。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 插入页面
    # ------------------------------------------------------------------
    def insert_page(self, page: Page, index: Optional[int] = None) -> None:
        """
        在指定索引插入一个现有页面（从其他地方拷贝或新建）。

        Args:
            page: 要插入的页面对象（应已被深拷贝，避免共享）。
            index: 插入位置，None 表示末尾。
        """
        cmd = InsertPageCommand(self.document, page, index)
        self.history.execute(cmd)

    def duplicate_page(self, index: int) -> Page:
        """
        复制指定页面，并在其后插入副本。

        Args:
            index: 要复制的页面索引。

        Returns:
            复制出的新页面对象。
        """
        original = self.document.get_page(index)
        new_page = original.copy()
        # 插入到下一页
        insert_index = index + 1
        cmd = InsertPageCommand(self.document, new_page, insert_index)
        self.history.execute(cmd)
        return new_page

    def add_blank_page(self, size: Optional[Tuple[float, float]] = None,
                       index: Optional[int] = None) -> Page:
        """
        添加一个空白页面。

        Args:
            size: 页面尺寸 (宽, 高) 单位 points，默认 A4 (595.28, 841.89)。
            index: 插入位置，None 为末尾。

        Returns:
            新建的空白 Page 对象。
        """
        if size is None:
            size = (595.28, 841.89)  # A4
        # 创建新 Page 并设置媒体框
        new_page = Page()
        new_page.media_box = (0, 0, size[0], size[1])
        cmd = InsertPageCommand(self.document, new_page, index)
        self.history.execute(cmd)
        return new_page

    # ------------------------------------------------------------------
    # 删除页面
    # ------------------------------------------------------------------
    def delete_page(self, index: int) -> None:
        """删除指定索引的页面。"""
        cmd = DeletePageCommand(self.document, index)
        self.history.execute(cmd)

    def delete_pages(self, indices: List[int]) -> None:
        """
        删除多个页面（按索引降序删除以避免影响后续索引）。
        操作组合为复合命令，一次性撤销。

        Args:
            indices: 要删除的页面索引列表。
        """
        if not indices:
            return
        # 降序排序，确保从后往前删除
        sorted_indices = sorted(indices, reverse=True)
        commands = [DeletePageCommand(self.document, idx) for idx in sorted_indices]
        from .operators import CompositeCommand
        composite = CompositeCommand(commands, description=f"删除 {len(indices)} 页")
        self.history.execute(composite)

    # ------------------------------------------------------------------
    # 移动/重排页面
    # ------------------------------------------------------------------
    def move_page(self, from_index: int, to_index: int) -> None:
        """
        移动页面。

        Args:
            from_index: 源索引。
            to_index: 目标索引。
        """
        cmd = MovePageCommand(self.document, from_index, to_index)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 旋转页面
    # ------------------------------------------------------------------
    def rotate_page(self, page_or_index: Page | int, angle: int = 90) -> None:
        """
        旋转页面（顺时针）。

        Args:
            page_or_index: 页面对象或索引。
            angle: 旋转增量（度），应为 90 的倍数。
        """
        if isinstance(page_or_index, int):
            page = self.document.get_page(page_or_index)
        else:
            page = page_or_index
        if angle % 90 != 0:
            raise ValueError("旋转角度必须是 90 的倍数")
        cmd = RotatePageCommand(page, angle)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 提取页面
    # ------------------------------------------------------------------
    def extract_pages(self, start: int, end: int) -> Document:
        """
        提取指定范围的页面生成一个新文档（不修改原文档）。

        Args:
            start: 起始索引（包含）。
            end: 结束索引（不包含）。

        Returns:
            包含提取页面的新 Document 实例。
        """
        # 直接委托给 document 方法，不记录历史（不影响原文档）
        return self.document.extract_pages(start, end)

    # ------------------------------------------------------------------
    # 替换页面
    # ------------------------------------------------------------------
    def replace_page(self, index: int, new_page: Page) -> None:
        """
        用另一个页面替换当前文档中的指定页面。

        Args:
            index: 要替换的页面索引。
            new_page: 新的页面对象（会被拷贝以确保独立性）。
        """
        # 使用深拷贝确保不与原页面共享
        page_copy = new_page.copy()
        cmd = ReplacePageCommand(self.document, index, page_copy)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 获取页面信息
    # ------------------------------------------------------------------
    def get_page_count(self) -> int:
        return len(self.document.pages)

    def get_page(self, index: int) -> Page:
        return self.document.get_page(index)