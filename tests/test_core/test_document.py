"""
test_document.py - 文档模型的单元测试。

覆盖 Document 类的创建、加载、保存、页面增删改查等核心功能。
"""

import os
import pytest
from pathlib import Path
from pdf_editor.core.document import Document
from pdf_editor.core.page import Page
from pdf_editor.utils.geometry import Rect


class TestDocumentCreation:
    """测试文档创建与加载。"""

    def test_new_document(self, empty_document):
        """新建文档应包含一页空白页。"""
        doc = empty_document
        assert doc is not None
        assert doc.page_count == 1
        assert doc.modified is True  # 新建文档被标记为已修改
        assert doc.file_path is None

    def test_new_document_page_size(self, empty_document):
        """验证新建空白页的媒体框。"""
        page = empty_document.pages[0]
        assert page.media_box is not None
        # A4 尺寸 (595.28, 841.89)
        assert abs(page.media_box[2] - page.media_box[0] - 595.28) < 0.1
        assert abs(page.media_box[3] - page.media_box[1] - 841.89) < 0.1

    def test_open_valid_pdf(self, loaded_document):
        """打开一个有效 PDF 文件。"""
        doc = loaded_document
        assert doc is not None
        assert doc.page_count == 1
        assert doc.modified is False
        assert doc.file_path is not None

    def test_open_nonexistent_file(self):
        """打开不存在的文件应抛出 FileNotFoundError。"""
        with pytest.raises(FileNotFoundError):
            Document.open("/nonexistent/file.pdf")


class TestPageOperations:
    """测试页面增删移动。"""

    def test_add_page(self, empty_document):
        doc = empty_document
        initial_count = doc.page_count
        new_page = Page()
        new_page.media_box = (0, 0, 600, 800)
        doc.add_page(new_page)
        assert doc.page_count == initial_count + 1
        assert doc.pages[-1] is new_page

    def test_add_page_at_index(self, empty_document):
        doc = empty_document
        p1 = Page()
        p2 = Page()
        doc.add_page(p1, index=0)  # 插入到第一页之前
        doc.add_page(p2, index=1)  # 插入到中间
        assert doc.pages[0] is p1
        assert doc.pages[1] is p2
        assert doc.page_count == 3

    def test_delete_page(self, empty_document):
        doc = empty_document
        doc.add_page(Page())  # 再加一页
        initial = doc.page_count
        doc.delete_page(1)   # 删除第二页（索引 1）
        assert doc.page_count == initial - 1

    def test_delete_page_out_of_range(self, empty_document):
        doc = empty_document
        with pytest.raises(IndexError):
            doc.delete_page(10)

    def test_move_page(self, empty_document):
        doc = empty_document
        # 添加两页以便移动
        p0 = doc.pages[0]
        p1 = Page()
        p2 = Page()
        doc.add_page(p1)
        doc.add_page(p2)
        # 现在顺序: p0, p1, p2
        doc.move_page(0, 2)  # 将 p0 移到末尾
        assert doc.pages[0] is p1
        assert doc.pages[1] is p2
        assert doc.pages[2] is p0

    def test_move_page_invalid_index(self, empty_document):
        with pytest.raises(IndexError):
            empty_document.move_page(0, 99)
        with pytest.raises(IndexError):
            empty_document.move_page(-1, 0)


class TestDocumentSave:
    """测试保存功能。"""

    def test_save_as_new_file(self, empty_document, tmp_path):
        """另存为新文件，然后重新打开验证页面数。"""
        doc = empty_document
        out_path = tmp_path / "output.pdf"
        doc.save(out_path, incremental=False)
        assert out_path.exists()
        # 重新打开验证
        reopened = Document.open(out_path)
        assert reopened.page_count == doc.page_count
        reopened.close()

    def test_save_overwrite(self, loaded_document, tmp_path):
        """覆盖保存原始文件。"""
        doc = loaded_document
        # 修改文档
        doc.add_page(Page())
        doc.save(incremental=False)
        assert doc.modified is False

    def test_save_incremental(self, loaded_document, tmp_path):
        """增量保存（需要原始文件路径）。"""
        doc = loaded_document
        doc.add_page(Page())
        doc.save(incremental=True)
        assert doc.modified is False
        # 验证文件存在且页数正确（重新加载）
        reopened = Document.open(doc.file_path)
        assert reopened.page_count == 2
        reopened.close()

    def test_save_without_path_raises(self, empty_document):
        """未指定路径且文档无关联文件时，保存应抛出异常。"""
        with pytest.raises(RuntimeError):
            empty_document.save()


class TestDocumentUtilities:
    """测试合并、提取、关闭等辅助方法。"""

    def test_insert_document(self, empty_document, loaded_document):
        """将另一个文档的页面插入当前文档。"""
        doc = empty_document
        initial = doc.page_count
        doc.insert_document(loaded_document)
        assert doc.page_count == initial + loaded_document.page_count

    def test_extract_pages(self, empty_document):
        """提取页面范围生成新文档。"""
        doc = empty_document
        # 添加几个页面
        for _ in range(3):
            doc.add_page(Page())
        # 提取前两页
        extracted = doc.extract_pages(0, 2)
        assert extracted.page_count == 2
        # 原文档不变
        assert doc.page_count == 4

    def test_close_document(self, empty_document):
        doc = empty_document
        doc.close()
        assert doc.pdf is None
        assert doc.pages == []
        assert doc.file_path is None

    def test_iter_pages(self, empty_document):
        doc = empty_document
        pages = list(doc)
        assert len(pages) == doc.page_count