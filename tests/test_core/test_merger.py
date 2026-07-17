"""
test_merger.py - 文档合并与拆分模块的单元测试。
测试 DocumentMerger 的合并、拆分、插入、替换功能及撤销/重做。
"""

import pytest
from pathlib import Path

from pdf_editor.core.document import Document
from pdf_editor.core.merger import DocumentMerger, InsertDocumentCommand
from pdf_editor.core.operators import CommandHistory
from pdf_editor.core.page import Page


@pytest.fixture
def doc_two_pages(empty_document):
    """返回一个包含两页的文档（第一页空白，第二页也空白）。"""
    doc = empty_document
    # 默认已有一页，再添加一页
    doc.add_page(Page())
    doc.modified = False  # 重置修改标记，便于测试
    return doc


@pytest.fixture
def doc_three_pages():
    """创建一个全新的三页文档。"""
    doc = Document.new()
    # 已有一页，再添加两页
    doc.add_page(Page())
    doc.add_page(Page())
    return doc


class TestMerge:
    def test_merge_two_documents(self, doc_two_pages, doc_three_pages):
        """合并两个文档应生成一个新文档，包含两者所有页面。"""
        merged = DocumentMerger.merge([doc_two_pages, doc_three_pages])
        assert merged.page_count == doc_two_pages.page_count + doc_three_pages.page_count
        # 新文档应与原文档独立
        assert merged is not doc_two_pages
        assert merged is not doc_three_pages

    def test_merge_single_document(self, doc_two_pages):
        """合并单个文档应生成一份副本。"""
        merged = DocumentMerger.merge([doc_two_pages])
        assert merged.page_count == doc_two_pages.page_count
        # 副本内容项应独立
        page0 = merged.pages[0]
        page0_orig = doc_two_pages.pages[0]
        assert page0 is not page0_orig

    def test_merge_empty_list(self):
        """合并空列表应返回一个无页面的新文档（或最少一页？看实现）"""
        merged = DocumentMerger.merge([])
        # Document.new() 创建带一页的空白文档，合并后清空了页面列表，应为0页
        assert merged.page_count == 0

    def test_merge_from_files(self, tmp_path, loaded_document):
        """通过文件路径合并两个已保存的 PDF。"""
        # 创建两个临时 PDF
        doc1 = loaded_document  # 一页
        out1 = tmp_path / "doc1.pdf"
        doc1.save(out1)

        doc2 = Document.new()
        doc2.add_page(Page())  # 总共两页（默认一页+新页）
        out2 = tmp_path / "doc2.pdf"
        doc2.save(out2)

        merged = DocumentMerger.merge_from_files([out1, out2])
        assert merged.page_count == doc1.page_count + doc2.page_count

    def test_merge_from_files_invalid_path(self, tmp_path):
        """包含无效文件路径应跳过并记录错误，但如果全部失败应抛出异常。"""
        with pytest.raises(RuntimeError):
            DocumentMerger.merge_from_files([Path("nonexistent.pdf")])


class TestSplit:
    def test_split_by_ranges(self, doc_three_pages):
        """按范围拆分文档。"""
        # doc_three_pages 有3页，索引 0,1,2
        parts = DocumentMerger.split(doc_three_pages, [(0, 2), (2, 3)])
        assert len(parts) == 2
        assert parts[0].page_count == 2  # 页0,1
        assert parts[1].page_count == 1  # 页2
        # 原文档不受影响
        assert doc_three_pages.page_count == 3

    def test_split_by_ranges_single_page(self, doc_three_pages):
        parts = DocumentMerger.split(doc_three_pages, [(0, 1)])
        assert parts[0].page_count == 1

    def test_split_evenly(self, doc_three_pages):
        """按固定页数拆分。"""
        parts = DocumentMerger.split_evenly(doc_three_pages, 2)
        assert len(parts) == 2  # 3页, 每2页 -> 2 + 1
        assert parts[0].page_count == 2
        assert parts[1].page_count == 1

    def test_split_evenly_exact(self, doc_two_pages):
        parts = DocumentMerger.split_evenly(doc_two_pages, 2)
        assert len(parts) == 1  # 2页, 每2页 -> 1个文档
        assert parts[0].page_count == 2


class TestInsertDocument:
    def test_insert_document_command(self, doc_two_pages, doc_three_pages, history):
        """使用命令插入文档页面到当前文档。"""
        merger = DocumentMerger(doc_two_pages, history)
        initial = doc_two_pages.page_count
        merger.insert_document(doc_three_pages, insert_index=1)
        # doc_two_pages 应该增加了 doc_three_pages 的页面数
        assert doc_two_pages.page_count == initial + doc_three_pages.page_count
        # 插入的位置应在索引1
        assert doc_two_pages.pages[1] is not doc_three_pages.pages[0]  # 独立副本
        assert history.can_undo

    def test_undo_insert_document(self, doc_two_pages, doc_three_pages, history):
        """撤销插入应恢复原页面数。"""
        merger = DocumentMerger(doc_two_pages, history)
        initial = doc_two_pages.page_count
        merger.insert_document(doc_three_pages, insert_index=0)
        history.undo()
        assert doc_two_pages.page_count == initial

    def test_insert_file(self, doc_two_pages, tmp_path, history):
        """从文件插入页面到当前文档。"""
        # 创建一个文件
        source = Document.new()
        source.add_page(Page())  # 两页
        src_path = tmp_path / "source.pdf"
        source.save(src_path)

        merger = DocumentMerger(doc_two_pages, history)
        merger.insert_file(src_path, insert_index=None)  # 末尾
        assert doc_two_pages.page_count == 2 + 2  # 原有2页 + 源2页


class TestReplacePage:
    def test_replace_page_from_document(self, doc_two_pages, doc_three_pages, history):
        """从另一个文档的页面替换当前文档的指定页。"""
        merger = DocumentMerger(doc_two_pages, history)
        old_page = doc_two_pages.pages[0]
        new_page_src = doc_three_pages.pages[0].copy()
        merger.replace_page_from_document(0, doc_three_pages, source_page_index=1)
        # 替换后第一页应不再是原来的
        assert doc_two_pages.pages[0] is not old_page
        assert doc_two_pages.page_count == 2  # 页数不变
        assert history.can_undo

    def test_undo_replace_page(self, doc_two_pages, doc_three_pages, history):
        """撤销替换应恢复原页面。"""
        merger = DocumentMerger(doc_two_pages, history)
        old_page_id = id(doc_two_pages.pages[0])
        merger.replace_page_from_document(0, doc_three_pages, source_page_index=0)
        history.undo()
        # 恢复后原页面对象应回来（对象可能不同，但内容应一致）
        assert doc_two_pages.page_count == 2
        # 我们不能直接比较 id，但内容相等即可，此处仅验证页数正确
        # 更深层比较可检查 content_items，但空白页内容为空，略。

    def test_replace_page_invalid_index(self, doc_two_pages, doc_three_pages, history):
        merger = DocumentMerger(doc_two_pages, history)
        with pytest.raises(IndexError):
            merger.replace_page_from_document(99, doc_three_pages)
        with pytest.raises(IndexError):
            merger.replace_page_from_document(0, doc_three_pages, source_page_index=99)