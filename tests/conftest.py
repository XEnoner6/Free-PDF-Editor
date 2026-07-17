"""
测试配置文件：定义全局 fixtures，用于单元测试和集成测试。
"""

import io
import logging
import os
import sys
from pathlib import Path
from typing import Optional

import pytest

# 将项目根目录加入 sys.path 以便导入 pdf_editor 包
PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 降低测试时的日志噪音
logging.basicConfig(level=logging.WARNING)
logging.getLogger("pdf_editor").setLevel(logging.DEBUG)

# 尝试导入 pytest-qt 相关 fixture，若未安装则忽略
try:
    pytest_plugins = ("pytestqt",)
except ImportError:
    pass

# ----------------------------------------------------------------------
# 核心 fixtures
# ----------------------------------------------------------------------
@pytest.fixture
def minimal_pdf_bytes() -> bytes:
    """生成一个只有一页空白 A4 的最小 PDF 字节流。"""
    import pikepdf
    from pikepdf import Pdf, Page

    pdf = Pdf.new()
    pdf.pages.add_blank_page(page_size=(595.28, 841.89))  # A4 in points
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


@pytest.fixture
def empty_document() -> "Document":
    """创建一个空白文档（通过 Document.new()）。"""
    from pdf_editor.core.document import Document
    return Document.new()


@pytest.fixture
def loaded_document(minimal_pdf_bytes) -> "Document":
    """从最小 PDF 字节流加载一个文档（有页面但无内容）。"""
    from pdf_editor.core.document import Document
    import tempfile
    # 写入临时文件然后打开
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(minimal_pdf_bytes)
        tmp_path = tmp.name
    doc = Document.open(tmp_path)
    # 清理临时文件
    Path(tmp_path).unlink(missing_ok=True)
    return doc


@pytest.fixture
def document_with_text(loaded_document) -> "Document":
    """在已加载文档的第一页添加一个文本项，便于测试。"""
    from pdf_editor.core.content_items import TextItem
    from pdf_editor.utils.geometry import Rect
    page = loaded_document.pages[0]
    page.add_item(TextItem(text="Hello World", rect=Rect(10, 10, 200, 20)))
    return loaded_document


@pytest.fixture
def history() -> "CommandHistory":
    """创建一个空的命令历史管理器。"""
    from pdf_editor.core.operators import CommandHistory
    return CommandHistory()


@pytest.fixture
def page_fixture() -> "Page":
    """返回一个带有默认 media_box 的空白 Page 对象。"""
    from pdf_editor.core.page import Page
    page = Page()
    page.media_box = (0, 0, 595.28, 841.89)
    return page


# ----------------------------------------------------------------------
# 可选：UI 测试 fixture（使用 pytest-qt）
# ----------------------------------------------------------------------
@pytest.fixture(scope="session")
def qapp():
    """提供 QApplication 实例用于 UI 测试（需安装 pytest-qt）。"""
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    yield app
    # 不主动关闭 QApplication，避免影响其他测试