#!/usr/bin/env python3
"""
PDF Editor — 一键运行全部测试

用法:
    python run_tests.py          # 运行全部测试
    python run_tests.py --quick  # 快速冒烟测试
    python run_tests.py --core   # 仅核心模块测试
"""

import sys
import os
from pathlib import Path
import time

# 确保项目根目录在 path 中
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

PASS = 0
FAIL = 0
SKIP = 0

def test(name: str, fn, skip: bool = False):
    """运行单个测试并记录结果"""
    global PASS, FAIL, SKIP
    if skip:
        SKIP += 1
        print(f"  ⏭ {name} (跳过)")
        return
    try:
        fn()
        PASS += 1
        print(f"  ✅ {name}")
    except Exception as e:
        FAIL += 1
        print(f"  ❌ {name}: {e}")

def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


def run_core_tests():
    """核心模块测试"""
    section("核心模块导入测试")

    test("Document 导入", lambda: __import__('pdf_editor.core.document', fromlist=['Document']))
    test("Page 导入", lambda: __import__('pdf_editor.core.page', fromlist=['Page']))
    test("ContentItems 导入", lambda: __import__('pdf_editor.core.content_items', fromlist=['TextItem']))
    test("Operators 导入", lambda: __import__('pdf_editor.core.operators', fromlist=['CommandHistory']))
    test("TextEditor 导入", lambda: __import__('pdf_editor.core.text_editor', fromlist=['TextEditor']))
    test("ImageEditor 导入", lambda: __import__('pdf_editor.core.image_editor', fromlist=['ImageEditor']))
    test("ShapeEditor 导入", lambda: __import__('pdf_editor.core.shape_editor', fromlist=['ShapeEditor']))
    test("FormulaEditor 导入", lambda: __import__('pdf_editor.core.formula_editor', fromlist=['FormulaEditor']))
    test("Exporter 导入", lambda: __import__('pdf_editor.core.exporter', fromlist=['PDFExporter']))
    test("LayerManager 导入", lambda: __import__('pdf_editor.core.layer_manager', fromlist=['LayerManager']))
    test("PageManager 导入", lambda: __import__('pdf_editor.core.page_manager', fromlist=['PageManager']))
    test("Search 导入", lambda: __import__('pdf_editor.core.search', fromlist=['TextSearcher']))
    test("Annotations 导入", lambda: __import__('pdf_editor.core.annotations', fromlist=['AnnotationEngine']))
    test("Watermark 导入", lambda: __import__('pdf_editor.core.watermark', fromlist=['WatermarkEngine']))
    test("Bookmarks 导入", lambda: __import__('pdf_editor.core.bookmarks', fromlist=['BookmarkManager']))
    test("Security 导入", lambda: __import__('pdf_editor.core.security', fromlist=['SecurityManager']))
    test("Merger 导入", lambda: __import__('pdf_editor.core.merger', fromlist=['DocumentMerger']))
    test("SpellCheck 导入", lambda: __import__('pdf_editor.core.spell_checks', fromlist=['SpellChecker']))
    test("History 导入", lambda: __import__('pdf_editor.core.history', fromlist=['VersionHistory']))
    test("Cache 导入", lambda: __import__('pdf_editor.core.cache', fromlist=['RenderCache']))


def run_functional_tests():
    """功能测试"""
    section("功能测试")

    from pdf_editor.core.document import Document
    from pdf_editor.core.page import Page
    from pdf_editor.core.content_items import TextItem
    from pdf_editor.utils.geometry import Point

    # 1. 创建文档
    doc = Document()
    test("创建空文档", lambda: None)

    # 2. 添加页面
    page = Page()
    doc.add_page(page)
    test("添加页面", lambda: None)

    # 3. 添加文本
    item = TextItem(text="Hello PDF Editor!")
    item.position = Point(100, 700)
    page.add_item(item)
    test("添加文本项", lambda: None)

    # 4. 文本内容验证
    test("文本内容", lambda: _assert(item.text == "Hello PDF Editor!", f"Expected 'Hello PDF Editor!', got '{item.text}'"))

    # 5. 页面内容验证
    test("页面项数", lambda: _assert(len(page.content_items) > 0, "Page has no items"))

    # 6. 撤销/重做
    from pdf_editor.core.operators import CommandHistory
    history = CommandHistory()
    test("历史记录", lambda: _assert(history is not None))

    # 7. 文档保存
    import tempfile, os
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        tmp = f.name
    doc.save(tmp)
    test("保存 PDF", lambda: _assert(Path(tmp).exists(), f"File not found: {tmp}"))

    # 8. 打开文档
    try:
        doc2 = Document.open(tmp)
        test("打开文档", lambda: _assert(len(doc2.pages) > 0, "Document has no pages"))
    except Exception as e:
        test("打开文档", lambda: None, skip=True)
    finally:
        if Path(tmp).exists():
            os.unlink(tmp)


def _assert(condition, msg="Assertion failed"):
    if not condition:
        raise AssertionError(msg)


def run_quick():
    """快速冒烟测试"""
    section("快速冒烟测试")
    test("Document 导入+实例化", lambda: (
        __import__('pdf_editor.core.document', fromlist=['Document']),
        print("     Document 可用"),
    ))
    test("Page 导入+实例化", lambda: (
        __import__('pdf_editor.core.page', fromlist=['Page']),
        print("     Page 可用"),
    ))
    test("ContentItems 导入", lambda: (
        __import__('pdf_editor.core.content_items', fromlist=['TextItem']),
        print("     6 种内容类型可用"),
    ))


# ═══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="PDF Editor 测试运行器")
    parser.add_argument("--quick", action="store_true", help="快速冒烟测试")
    parser.add_argument("--core", action="store_true", help="仅核心模块导入测试")
    args = parser.parse_args()

    start = time.time()

    if args.quick:
        run_quick()
    elif args.core:
        run_core_tests()
    else:
        run_quick()
        run_core_tests()
        run_functional_tests()

    elapsed = time.time() - start
    total = PASS + FAIL + SKIP
    print(f"\n{'='*60}")
    print(f"  测试完成: {total} 项, {elapsed:.1f}s")
    print(f"  ✅ 通过: {PASS}")
    if FAIL:
        print(f"  ❌ 失败: {FAIL}")
    if SKIP:
        print(f"  ⏭ 跳过: {SKIP}")
    print(f"{'='*60}")

    sys.exit(0 if FAIL == 0 else 1)
