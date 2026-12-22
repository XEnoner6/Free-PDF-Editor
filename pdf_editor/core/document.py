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
from ..core.exporter import PDFExporter

logger = logging.getLogger(__name__)


class PasswordRequiredError(Exception):
    """文档已加密，需要输入正确的打开密码。"""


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
    def open(cls, file_path: Union[str, Path], password: Optional[str] = None) -> "Document":
        """
        打开一个现有的 PDF 文件并返回 Document 实例。

        Args:
            file_path: PDF 文件的路径。
            password: 加密文档的打开密码（可选）。

        Raises:
            FileNotFoundError: 文件不存在。
            PasswordRequiredError: 文档已加密且未提供正确密码。
            pikepdf.PdfError: PDF 文件损坏。
        """
        file_path = Path(file_path).resolve()
        if not file_path.is_file():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        doc = cls()
        doc._load(file_path, password)
        return doc

    def _load(self, file_path: Path, password: Optional[str] = None) -> None:
        """从文件加载（或保存后重新加载）页面与内容。"""
        self.file_path = file_path
        self._open_password = password
        logger.info(f"正在打开文档: {file_path}")

        try:
            self.pdf = Pdf.open(str(file_path), password=password or "",
                                allow_overwriting_input=True)
        except pikepdf.PasswordError as e:
            raise PasswordRequiredError(str(file_path)) from e

        # 用 PyMuPDF 打开同一文件，用于内容提取和 UI 渲染
        self._fitz_doc = None
        self._source_stamp = None
        auth = 0
        try:
            import fitz
            from .fitz_saver import source_stamp
            self._fitz_doc = fitz.open(str(file_path))
            # 记下文件此刻的大小和修改时间：保存时确认磁盘上的文件没被别的程序改过，
            # 才以它为底稿另存（快得多）
            self._source_stamp = source_stamp(file_path)
            if self._fitz_doc.needs_pass:
                auth = self._fitz_doc.authenticate(password or "")
                if not auth:
                    raise PasswordRequiredError(str(file_path))
        except ImportError:
            logger.warning("PyMuPDF (fitz) 未安装，将仅解析页面属性，跳过内容提取。")
        except PasswordRequiredError:
            raise
        except Exception as e:
            logger.warning(f"PyMuPDF 打开失败: {e}，将仅解析页面属性。")

        if getattr(self, "security_settings", None) is None:
            self._keep_original_encryption(password, auth)

        from ..io_utils.pdf_reader import make_lazy_page
        self.pages = []
        for i, pike_page in enumerate(self.pdf.pages):
            fitz_page = self._fitz_doc[i] if self._fitz_doc is not None else None
            # 只读页面属性；文字、图片等内容第一次用到时才解析（见 Page.content_items）
            page = make_lazy_page(pike_page, fitz_page)
            if fitz_page is not None:
                # 页面可能从父节点继承 /Rotate，以 PyMuPDF 算出的实际角度为准
                try:
                    page.rotation = int(fitz_page.rotation) % 360
                except Exception:
                    pass
            self.pages.append(page)

        self.modified = False
        logger.info(f"文档加载完成，共 {len(self.pages)} 页。")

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
             incremental: bool = True, hooks=None) -> None:
        """
        保存文档（局部修改）：未编辑的内容原样保留，只重写改动过的地方。
        保存完成后会从新文件重新加载，保证画面与文件完全一致。

        Args:
            file_path: 保存路径，若为 None 则覆盖原文件。
            incremental: 保留此参数以兼容旧调用，不再使用。
            hooks: 界面传进来的 fitz_saver.SaveHooks；有它时大文件分步保存，界面不会卡住。

        Raises:
            RuntimeError: 如果文档没有关联文件且未指定保存路径。
        """
        if file_path is None:
            if self.file_path is None:
                raise RuntimeError("未指定保存路径，且文档尚未关联任何文件。")
            file_path = self.file_path
        file_path = Path(file_path).resolve()
        file_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info(f"保存文档到: {file_path}")

        try:
            from .fitz_saver import write_document
        except ImportError:
            logger.warning("PyMuPDF 未安装，使用旧的全量导出（可能丢失原排版）。")
            self._full_save(file_path)
            return

        # 先完整写成临时文件，成功后再替换目标文件；写失败时原文件和当前编辑状态都不受影响
        tmp_path = file_path.with_name(file_path.name + ".saving~")
        try:
            write_document(self, tmp_path, hooks=hooks)
        except BaseException:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise

        # 目标文件被别的程序（例如其他 PDF 阅读器）锁住时，先报错，不动当前状态
        if file_path.exists():
            try:
                with open(file_path, "r+b"):
                    pass
            except OSError as e:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
                raise PermissionError(
                    f"无法写入 {file_path.name}，文件可能正被其他程序打开或是只读文件。"
                ) from e

        # 记下每页来自原文件的第几页，万一替换失败可以重新接上
        old_path = self.file_path
        src_numbers = {}
        for page in self.pages:
            fp = getattr(page, "_fitz_page", None)
            if fp is not None and self._fitz_doc is not None and fp.parent == self._fitz_doc:
                src_numbers[id(page)] = fp.number

        # 释放对原文件的占用（Windows 上不释放无法覆盖）
        if self._fitz_doc is not None:
            try:
                self._fitz_doc.close()
            except Exception:
                pass
            self._fitz_doc = None
        if self.pdf is not None:
            try:
                self.pdf.close()
            except Exception:
                pass
            self.pdf = None

        try:
            os.replace(tmp_path, file_path)
        except OSError:
            # 目标文件被其他程序占用等：恢复打开原文件，保留临时文件让用户不丢内容
            logger.exception("替换目标文件失败，新内容保留在 %s", tmp_path)
            if old_path is not None:
                self._reattach_sources(Path(old_path), src_numbers)
            raise

        settings = getattr(self, "security_settings", None)
        password = None
        if settings is not None and settings.enabled:
            password = settings.owner_password or settings.user_password or None
        self._load(file_path, password)
        # 页面已全部从新文件重新载入，插入页面时打开的其他文件不再需要
        self._close_external_sources()
        logger.info("保存成功。")

    def _close_external_sources(self) -> None:
        """关闭“插入 / 替换页面”时打开的其他 PDF（它们的页面曾被引用）。"""
        for src in getattr(self, "_external_sources", None) or []:
            try:
                src.close()
            except Exception:
                logger.debug("关闭来源文件失败", exc_info=True)
            tmp = getattr(src, "_temp_copy", None)
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        self._external_sources = []

    def _keep_original_encryption(self, password: Optional[str], auth: int) -> None:
        """打开的是带打开密码的加密文件时，记下原来的加密算法和权限，
        保存时按原样重新加密（与 WPS 一致），不会悄悄变成不加密的文件。"""
        try:
            if not password or not self.pdf.is_encrypted:
                return
            from .security import SecuritySettings
            enc = self.pdf.encryption
            method = str(getattr(enc, "stream_method", "")).lower()
            bits = int(getattr(enc, "bits", 0) or 0)
            if "aes" in method:
                level = "256-bit AES" if bits >= 256 else "128-bit AES"
            else:
                level = "40-bit RC4" if 0 < bits <= 40 else "128-bit RC4"
            allow = self.pdf.allow
            settings = SecuritySettings(
                enabled=True,
                # 输入的是打开密码：保存后仍用它打开；
                # 输入的是权限密码：不知道原打开密码，就用这个密码同时作打开和权限密码
                user_password=password,
                owner_password=password if (auth & 4) else "",
                encryption_level=level,
                allow_print=bool(getattr(allow, "print_highres", True) or getattr(allow, "print_lowres", True)),
                allow_modify=bool(getattr(allow, "modify_other", True)),
                allow_copy=bool(getattr(allow, "extract", True)),
                allow_annotate=bool(getattr(allow, "modify_annotation", True)),
                allow_fill_forms=bool(getattr(allow, "modify_form", True)),
                allow_accessibility=bool(getattr(allow, "accessibility", True)),
            )
            self.security_settings = settings
            logger.info("已记录原文件的加密方式（%s），保存时会保持加密。", level)
        except Exception:
            logger.debug("读取原加密设置失败", exc_info=True)

    def write_copy(self, file_path: Union[str, Path], hooks=None, compact: bool = True) -> None:
        """把当前内容（含未保存的编辑）写成一份副本，不改变文档本身（自动保存、导出用）。
        compact=False：只要一份能打开的副本，大文件不做最后的整理（自动保存用，快得多）。"""
        from .fitz_saver import write_document
        file_path = Path(file_path)
        tmp = file_path.with_name(file_path.name + ".tmp~")
        try:
            write_document(self, tmp, hooks=hooks, compact=compact)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        os.replace(tmp, file_path)

    def _reattach_sources(self, path: Path, src_numbers: dict) -> None:
        """保存失败后重新打开原文件，把各页重新接到原文件上，内存里的编辑全部保留。"""
        password = getattr(self, "_open_password", None)
        try:
            self.pdf = Pdf.open(str(path), password=password or "", allow_overwriting_input=True)
        except Exception:
            logger.exception("重新打开原文件（pikepdf）失败")
        try:
            import fitz
            self._fitz_doc = fitz.open(str(path))
            if self._fitz_doc.needs_pass:
                self._fitz_doc.authenticate(password or "")
        except Exception:
            logger.exception("重新打开原文件（PyMuPDF）失败")
            self._fitz_doc = None
        for page in self.pages:
            page._display_cache = None
            num = src_numbers.get(id(page))
            if num is not None and self._fitz_doc is not None and num < len(self._fitz_doc):
                page._fitz_page = self._fitz_doc[num]
                if self.pdf is not None and num < len(self.pdf.pages):
                    page._original_pike_page = self.pdf.pages[num]
            elif num is not None:
                page._fitz_page = None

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

    def save_as(self, file_path: Union[str, Path], hooks=None) -> None:
        """另存为新文件。"""
        self.save(file_path, hooks=hooks)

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
        self._close_external_sources()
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