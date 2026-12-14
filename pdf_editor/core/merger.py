"""
文档合并与拆分：支持多文档合并、拆分页面范围为新文档、从其他文档插入页面。
插入操作通过命令模式记录到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import copy
import logging
from pathlib import Path
from typing import List, Optional, Tuple, Union

from .document import Document
from .page import Page
from .operators import Command, CommandHistory

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 插入页面命令（从外部文档批量插入）
# ----------------------------------------------------------------------
class InsertDocumentCommand(Command):
    """
    将另一个文档的所有页面（或指定范围）插入到当前文档的指定位置。
    执行时复制页面并插入，撤销时删除这些页面。
    """

    def __init__(self,
                 target_doc: Document,
                 source_doc: Document,
                 insert_index: int,
                 source_start: int = 0,
                 source_end: Optional[int] = None):
        """
        Args:
            target_doc: 目标文档（被修改的文档）。
            source_doc: 源文档（提供页面的文档）。
            insert_index: 插入到目标文档的起始索引。
            source_start: 源文档的起始页面索引（包含）。
            source_end: 源文档的结束页面索引（不包含），None 表示到末尾。
        """
        self.target_doc = target_doc
        self.source_doc = source_doc
        self.insert_index = insert_index
        self.source_start = source_start
        self.source_end = source_end if source_end is not None else len(source_doc.pages)
        self._inserted_count = 0

    def execute(self) -> None:
        pages_to_insert = []
        for i in range(self.source_start, self.source_end):
            if i < len(self.source_doc.pages):
                pages_to_insert.append(self.source_doc.pages[i].copy())
        if not pages_to_insert:
            return
        # 从后向前插入以避免索引移动问题？不，insert_index 是固定位置
        for offset, page in enumerate(pages_to_insert):
            self.target_doc.add_page(page, self.insert_index + offset)
        self._inserted_count = len(pages_to_insert)

    def undo(self) -> None:
        # 删除刚才插入的页面
        for _ in range(self._inserted_count):
            self.target_doc.delete_page(self.insert_index)
        self._inserted_count = 0


# ----------------------------------------------------------------------
# 文档合并器
# ----------------------------------------------------------------------
class DocumentMerger:
    """
    提供文档级别的合并、拆分与插入操作。
    合并和拆分通常创建新文档，不修改原文档，因此不通过命令历史（除非需要）。
    插入操作修改当前文档，通过命令历史记录。
    """

    def __init__(self, document: Document, history: Optional[CommandHistory] = None):
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 合并多个文档
    # ------------------------------------------------------------------
    @staticmethod
    def merge(documents: List[Document], remove_duplicates: bool = False) -> Document:
        """
        将多个文档按顺序合并为一个新文档。

        Args:
            documents: 要合并的文档列表（顺序即合并顺序）。
            remove_duplicates: 是否去除重复页面（基于页面哈希，暂不实现，预留）。

        Returns:
            合并后的新 Document 实例。
        """
        merged = Document.new()
        # 清空默认空白页
        merged.pages.clear()

        for doc in documents:
            for page in doc.pages:
                merged.pages.append(page.copy())
        merged.modified = True
        logger.info(f"合并了 {len(documents)} 个文档，共 {len(merged.pages)} 页")
        return merged

    @staticmethod
    def merge_from_files(file_paths: List[Union[str, Path]]) -> Document:
        """
        从文件路径列表加载并合并文档，返回合并后的新文档。

        Args:
            file_paths: PDF 文件路径列表。

        Returns:
            合并后的新 Document。
        """
        docs = []
        for fp in file_paths:
            try:
                doc = Document.open(fp)
                docs.append(doc)
            except Exception as e:
                logger.error(f"无法打开文件 {fp}: {e}")
        if not docs:
            raise RuntimeError("没有成功加载任何文档")
        merged = DocumentMerger.merge(docs)
        # 合并后的页面仍引用这些文件里的原页面（显示和保存都要用），
        # 所以先不关闭，交给合并文档在保存或关闭时一并关闭
        sources = list(getattr(merged, "_external_sources", None) or [])
        sources.extend(docs)
        merged._external_sources = sources
        return merged

    # ------------------------------------------------------------------
    # 拆分文档（提取页面范围）
    # ------------------------------------------------------------------
    @staticmethod
    def split(document: Document, ranges: List[Tuple[int, int]]) -> List[Document]:
        """
        将文档按指定的页面范围拆分为多个子文档。

        Args:
            document: 源文档。
            ranges: 每个元素为 (start, end) 的元组，表示要提取的页面索引范围 [start, end)，
                    索引从 0 开始，end 不包含。

        Returns:
            拆分后的 Document 列表，顺序与 ranges 一致。
        """
        sub_docs = []
        for start, end in ranges:
            sub_doc = document.extract_pages(start, end)
            sub_docs.append(sub_doc)
        return sub_docs

    @staticmethod
    def split_evenly(document: Document, pages_per_part: int) -> List[Document]:
        """
        将文档按固定页数拆分为多个子文档。

        Args:
            document: 源文档。
            pages_per_part: 每个子文档包含的页数。

        Returns:
            拆分后的文档列表。
        """
        total = len(document.pages)
        parts = []
        for i in range(0, total, pages_per_part):
            end = min(i + pages_per_part, total)
            sub = document.extract_pages(i, end)
            parts.append(sub)
        return parts

    # ------------------------------------------------------------------
    # 向当前文档插入其他文档的页面
    # ------------------------------------------------------------------
    def insert_document(self,
                        source_doc: Document,
                        insert_index: Optional[int] = None,
                        source_start: int = 0,
                        source_end: Optional[int] = None) -> None:
        """
        将源文档的全部或部分页面插入到当前文档的指定位置（通过命令历史记录）。

        Args:
            source_doc: 源文档。
            insert_index: 插入位置索引（None 表示末尾）。
            source_start: 源文档起始页（包含）。
            source_end: 源文档结束页（不包含）。
        """
        if insert_index is None:
            insert_index = len(self.document.pages)
        cmd = InsertDocumentCommand(self.document, source_doc, insert_index,
                                    source_start, source_end)
        if self.history:
            self.history.execute(cmd)
        else:
            cmd.execute()
        logger.info(f"从源文档插入了 {source_end - source_start if source_end else len(source_doc.pages) - source_start} 页")

    def insert_file(self,
                    file_path: Union[str, Path],
                    insert_index: Optional[int] = None) -> None:
        """
        从文件加载文档并将其页面插入当前文档。

        Args:
            file_path: PDF 文件路径。
            insert_index: 插入位置。
        """
        src_doc = Document.open(file_path)
        self.insert_document(src_doc, insert_index)
        src_doc.close()

    # ------------------------------------------------------------------
    # 页面替换（将当前文档的某个页面替换为其他文档的页面）
    # ------------------------------------------------------------------
    def replace_page_from_document(self,
                                   target_page_index: int,
                                   source_doc: Document,
                                   source_page_index: int = 0) -> None:
        """
        用源文档的指定页面替换当前文档的某个页面。
        """
        if target_page_index < 0 or target_page_index >= len(self.document.pages):
            raise IndexError("目标页面索引无效")
        if source_page_index < 0 or source_page_index >= len(source_doc.pages):
            raise IndexError("源页面索引无效")

        new_page = source_doc.pages[source_page_index].copy()
        # 替换：先删除旧页面，再插入新页面（通过 page_manager 提供的命令，但此处简化使用直接操作+命令）
        from .page_manager import ReplacePageCommand
        cmd = ReplacePageCommand(self.document, target_page_index, new_page)
        if self.history:
            self.history.execute(cmd)
        else:
            cmd.execute()
        logger.info(f"替换页面 {target_page_index} 为源文档的第 {source_page_index} 页")