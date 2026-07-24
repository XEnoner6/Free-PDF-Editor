"""
文档模型：负责 PDF 文档的加载、页面集合管理、保存等核心操作。
封装对底层 PDF 库的调用，向更高层提供统一的接口。
"""

import os
import logging
from typing import List, Optional, Union, Iterator
from pathlib import Path

import pikepdf
from pikepdf import Pdf

from .page import Page
from ..io_utils.pdf_reader import parse_page_content
from ..core.exporter import PDFExporter

logger = logging.getLogger(__name__)


class Document:
    """
    表示一个可编辑的 PDF 文档。

    属性:
        file_path (Optional[Path]): 当前文档关联的文件路径，新建文档时为 None。
        pdf (pikepdf.Pdf): 底层 pikepdf 对象，用于增量保存等底层操作。
        pages (List[Page]): 文档页面列表，每个页面包含内容项。
        modified (bool): 文档自上次保存以来是否有修改。
    """

    def __init__(self):
        self.file_path: Optional[Path] = None
        self.pdf: Optional[Pdf] = None
        self.pages: List[Page] = []
        self.modified = False
        # PyMuPDF 文档引用，用于 UI 渲染（仅当从文件打开时非 None）
        self._fitz_doc: Optional["fitz.Document"] = None  # type: ignore

    # ------------------------------------------------------------------
    # 工厂方法：新建空白文档
    # ------------------------------------------------------------------
    @classmethod
    def new(cls) -> "Document":
        """创建一个只包含一页空白 A4 页面的新文档。"""
        doc = cls()
        doc.pdf = Pdf.new()
        # 创建一页空白页面（A4 大小，单位是 1/72 英寸，即 595.28 x 841.89）
        # add_blank_page 是 Pdf 对象的方法（不是 PageList 的），返回 pikepdf.Page
        blank_page = doc.pdf.add_blank_page(page_size=(595.28, 841.89))
        page = Page.from_pikepdf(blank_page)
        doc.pages.append(page)
        doc.modified = True
        return doc

    # ------------------------------------------------------------------
    # 加载文档
    # ------------------------------------------------------------------
    @classmethod
    def open(cls, file_path: Union[str, Path]) -> "Document":
        """
        打开一个现有的 PDF 文件并返回 Document 实例。

        Args:
            file_path: PDF 文件的路径。

        Returns:
            Document 实例，已加载所有页面及内容。

        Raises:
            FileNotFoundError: 文件不存在。
            pikepdf.PdfError: PDF 文件损坏或加密且无法解密。
        """
        file_path = Path(file_path).resolve()
        if not file_path.is_file():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        doc = cls()
        doc.file_path = file_path
        logger.info(f"正在打开文档: {file_path}")

        # 使用 pikepdf 打开，允许尝试解密（无密码或默认空密码）
        doc.pdf = Pdf.open(str(file_path), allow_overwriting_input=True)

        # 用 PyMuPDF 打开同一文件，用于内容提取和 UI 渲染
        try:
            import fitz
            doc._fitz_doc = fitz.open(str(file_path))
        except ImportError:
            logger.warning("PyMuPDF (fitz) 未安装，将仅解析页面属性，跳过内容提取。")
        except Exception as e:
            logger.warning(f"PyMuPDF 打开失败: {e}，将仅解析页面属性。")

        # 解析每一页内容
        for i, pike_page in enumerate(doc.pdf.pages):
            fitz_page = doc._fitz_doc[i] if doc._fitz_doc is not None else None
            page = parse_page_content(pike_page, fitz_page)
            # 存储 fitz 页面引用，供 UI 渲染器使用
            if fitz_page is not None:
                page._fitz_page = fitz_page
            # 存储原始 pikepdf 页面引用，供增量保存时复用字体资源
            page._original_pike_page = pike_page
            # 注解：将 TextItem 关联到原始 PDF 的字体资源键
            from ..io_utils.pdf_reader import annotate_text_with_fonts
            annotate_text_with_fonts(page, pike_page)
            doc.pages.append(page)

        doc.modified = False
        logger.info(f"文档加载完成，共 {len(doc.pages)} 页。")
        return doc

    # ------------------------------------------------------------------
    # 页面操作
    # ------------------------------------------------------------------
    def add_page(self, page: Page, index: Optional[int] = None) -> None:
        """
        在指定位置添加一个页面。

        Args:
            page: 要添加的 Page 对象。
            index: 插入位置（0 开始）。若为 None，则追加到末尾。
        """
        if index is None:
            self.pages.append(page)
        else:
            self.pages.insert(index, page)
        self.modified = True
        logger.debug(f"添加页面到索引 {index if index is not None else '末尾'}")

    def delete_page(self, index: int) -> None:
        """
        删除指定索引的页面。

        Args:
            index: 要删除的页面索引（0 开始）。

        Raises:
            IndexError: 索引超出范围。
        """
        if index < 0 or index >= len(self.pages):
            raise IndexError(f"页面索引超出范围: {index}")
        del self.pages[index]
        self.modified = True
        logger.debug(f"删除页面索引: {index}")

    def move_page(self, from_index: int, to_index: int) -> None:
        """
        将页面从 from_index 移动到 to_index。

        Args:
            from_index: 源页面索引。
            to_index: 目标索引。

        Raises:
            IndexError: 索引超出范围。
        """
        if from_index < 0 or from_index >= len(self.pages):
            raise IndexError(f"源页面索引无效: {from_index}")
        if to_index < 0 or to_index >= len(self.pages):
            raise IndexError(f"目标页面索引无效: {to_index}")

        page = self.pages.pop(from_index)
        self.pages.insert(to_index, page)
        self.modified = True
        logger.debug(f"移动页面: {from_index} -> {to_index}")

    def get_page(self, index: int) -> Page:
        """
        获取指定索引的页面对象。

        Args:
            index: 页面索引。

        Returns:
            Page 对象。

        Raises:
            IndexError: 索引超出范围。
        """
        if index < 0 or index >= len(self.pages):
            raise IndexError(f"页面索引超出范围: {index}")
        return self.pages[index]

    @property
    def page_count(self) -> int:
        """返回文档总页数。"""
        return len(self.pages)

    def __iter__(self) -> Iterator[Page]:
        return iter(self.pages)

    def __getitem__(self, index: int) -> Page:
        return self.get_page(index)

    # ------------------------------------------------------------------
    # 保存文档
    # ------------------------------------------------------------------
    def save(self, file_path: Optional[Union[str, Path]] = None,
             incremental: bool = True) -> None:
        """
        保存文档。

        Args:
            file_path: 保存路径，若为 None 则使用原始路径（覆盖）。
            incremental: 是否采用增量保存。增量保存速度更快且不破坏原始
                对象结构，但文件体积可能略大。全量保存会重新生成整个 PDF。

        Raises:
            RuntimeError: 如果文档没有关联文件且未指定保存路径。
        """
        if file_path is None:
            if self.file_path is None:
                raise RuntimeError("未指定保存路径，且文档尚未关联任何文件。")
            file_path = self.file_path
        else:
            file_path = Path(file_path).resolve()

        # 确保目录存在
        file_path.parent.mkdir(parents=True, exist_ok=True)

        # 关键：保存前先关闭 fitz_doc，释放文件句柄，避免 Windows 上的 PermissionError
        fitz_was_open = self._fitz_doc is not None
        if fitz_was_open:
            try:
                self._fitz_doc.close()
            except Exception:
                pass
            self._fitz_doc = None

        logger.info(f"保存文档到: {file_path} (增量保存: {incremental})")

        try:
            if incremental and self.pdf is not None:
                if self._apply_edits_to_pikepdf():
                    try:
                        self.pdf.save(str(file_path))
                        self.file_path = file_path
                        self.modified = False
                        logger.info("增量保存成功。")
                    except Exception as e:
                        logger.exception("增量保存失败，回退到全量保存。")
                        self._full_save(file_path)
                else:
                    logger.info("页面结构已变更，切换为全量保存。")
                    self._full_save(file_path)
            else:
                self._full_save(file_path)
        finally:
            # 保存后刷新 fitz 引用，确保渲染一致性
            self.refresh_fitz_doc()

    def _apply_edits_to_pikepdf(self) -> bool:
        """
        将我们内部的页面修改同步回底层的 pikepdf.Pdf 对象。

        Returns:
            True 表示成功应用，可以进行增量保存；False 表示必须走全量保存。
            
        注意：增量保存会重新生成内容流，若文档含中文/CJK 文本，
        字体资源不兼容，必须走全量导出。
        """
        if self.pdf is None or len(self.pages) != len(self.pdf.pages):
            logger.warning("页面数量不匹配，增量保存不可用，将使用全量保存。")
            return False

        # 检测非 ASCII 文本：增量保存不支持 CJK 字体映射
        from .content_items import TextItem
        for page in self.pages:
            for item in page.content_items:
                if isinstance(item, TextItem):
                    for ch in item.text:
                        if ord(ch) > 127:
                            logger.info("检测到非 ASCII 文本，使用全量导出以正确编码。")
                            return False

        for i, page in enumerate(self.pages):
            pike_page = self.pdf.pages[i]
            page.apply_to_pikepdf(pike_page, self.pdf)
        return True

    def _full_save(self, file_path: Path) -> None:
        """执行全量保存（通过 PDFExporter）。"""
        exporter = PDFExporter(self)
        exporter.export(file_path)
        self.file_path = file_path
        self.modified = False
        logger.info("全量保存成功。")

    def save_as(self, file_path: Union[str, Path]) -> None:
        """另存为新文件（默认增量，如果希望全量可另行指定）。"""
        self.save(file_path, incremental=True)

    # ------------------------------------------------------------------
    # 合并与拆分辅助（可由 merger 模块使用，此处提供基础接口）
    # ------------------------------------------------------------------
    def insert_document(self, other: "Document", index: Optional[int] = None) -> None:
        """
        在指定位置插入另一个文档的所有页面。

        Args:
            other: 另一个 Document 实例。
            index: 插入位置，若为 None 则追加到末尾。
        """
        if index is None:
            index = len(self.pages)
        for i, page in enumerate(other.pages):
            # 深拷贝页面对象以避免共享状态
            page_copy = page.copy()
            self.pages.insert(index + i, page_copy)
        self.modified = True
        logger.info(f"插入了 {len(other.pages)} 页，从索引 {index} 开始。")

    def extract_pages(self, start: int, end: int) -> "Document":
        """
        提取指定页码范围为新文档。

        Args:
            start: 起始索引（包含）。
            end: 结束索引（不包含），或负数表示倒数。

        Returns:
            包含提取页面的新 Document。
        """
        if end < 0:
            end = len(self.pages) + end + 1
        new_doc = Document()
        new_doc.pdf = Pdf.new()  # 新的空 PDF
        for i in range(start, end):
            page_copy = self.pages[i].copy()
            new_doc.pages.append(page_copy)
        new_doc.modified = True
        return new_doc

    # ------------------------------------------------------------------
    # 其他工具
    # ------------------------------------------------------------------
    def get_fitz_page(self, index: int):
        """
        获取指定索引的 PyMuPDF (fitz) 页面引用，供渲染器使用。
        对于新建文档返回 None。
        """
        if self._fitz_doc is not None and 0 <= index < len(self._fitz_doc):
            return self._fitz_doc[index]
        return None

    def refresh_fitz_doc(self) -> None:
        """
        保存后重新加载 fitz 文档，使渲染器反映最新内容。
        在增量/全量保存后调用，确保显示与文件一致。
        """
        if self.file_path is None or not self.file_path.exists():
            return
        try:
            import fitz
            if self._fitz_doc:
                self._fitz_doc.close()
            self._fitz_doc = fitz.open(str(self.file_path))
            # 更新各页面的 fitz 引用
            for i, page in enumerate(self.pages):
                if i < len(self._fitz_doc):
                    page._fitz_page = self._fitz_doc[i]
        except Exception as e:
            logger.warning(f"刷新 fitz 文档失败: {e}")

    def close(self) -> None:
        """关闭文档，释放资源。"""
        if self._fitz_doc:
            try:
                self._fitz_doc.close()
            except Exception:
                pass
            self._fitz_doc = None
        if self.pdf:
            self.pdf.close()
            self.pdf = None
        self.pages.clear()
        self.file_path = None
        self.modified = False
        logger.info("文档已关闭。")

    def __repr__(self) -> str:
        path = self.file_path.name if self.file_path else "未保存"
        return f"<Document '{path}', pages={len(self.pages)}, modified={self.modified}>"