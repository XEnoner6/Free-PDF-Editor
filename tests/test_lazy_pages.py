"""
按需解析页面：打开文件时不解析页面内容，第一次用到时才解析；
保存只处理解析过（可能改过）的页面，没动过的页面原样保留。
"""

import fitz
import pytest

from pdf_editor.core.content_items import TextItem
from pdf_editor.core.document import Document


@pytest.fixture
def three_page_pdf(tmp_path):
    path = tmp_path / "three.pdf"
    doc = fitz.open()
    for i in range(3):
        page = doc.new_page()
        page.insert_text((72, 100), f"Page {i + 1} text", fontsize=12)
    doc.save(str(path))
    doc.close()
    return path


def _texts(path):
    doc = fitz.open(str(path))
    try:
        return [p.get_text("text") for p in doc]
    finally:
        doc.close()


def test_open_parses_nothing(three_page_pdf):
    doc = Document.open(three_page_pdf)
    try:
        assert len(doc.pages) == 3
        assert not any(p.items_loaded for p in doc.pages)
        assert doc.pages[1].loaded_items() == []
        texts = [it.text for it in doc.pages[1].content_items if isinstance(it, TextItem)]
        assert any("Page 2" in t for t in texts)
        assert [p.items_loaded for p in doc.pages] == [False, True, False]
    finally:
        doc.close()


def test_save_keeps_untouched_pages(three_page_pdf):
    before = _texts(three_page_pdf)
    doc = Document.open(three_page_pdf)
    try:
        item = next(it for it in doc.pages[2].content_items if isinstance(it, TextItem))
        item.text = "Changed"
        doc.save()
    finally:
        doc.close()
    after = _texts(three_page_pdf)
    assert "Changed" in after[2]
    assert after[:2] == before[:2]


def test_page_follows_its_source_after_reorder(three_page_pdf):
    doc = Document.open(three_page_pdf)
    try:
        doc.pages.reverse()
        texts = [it.text for it in doc.pages[0].content_items if isinstance(it, TextItem)]
        assert any("Page 3" in t for t in texts)
    finally:
        doc.close()


def test_copy_of_unparsed_page_is_independent(three_page_pdf):
    doc = Document.open(three_page_pdf)
    try:
        copy = doc.pages[0].copy()
        assert not copy.items_loaded and not doc.pages[0].items_loaded
        a = [it for it in doc.pages[0].content_items if isinstance(it, TextItem)]
        b = [it for it in copy.content_items if isinstance(it, TextItem)]
        assert a and b and a[0] is not b[0]
    finally:
        doc.close()


def test_replacing_items_records_originals_first(three_page_pdf):
    """整体替换内容前会先解析，被替换掉的原内容保存时才会从页面上抹掉。"""
    from pdf_editor.core import edit_tracking as et
    doc = Document.open(three_page_pdf)
    try:
        page = doc.pages[0]
        page.content_items = []
        assert page._original_items
        assert len(et.erased_originals(page)) == len(page._original_items)
    finally:
        doc.close()
