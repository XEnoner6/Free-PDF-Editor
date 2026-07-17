"""
test_commands.py - 命令行命令实现的单元测试。
测试 commands.py 中的各个函数（合并、拆分、水印、提取、压缩、转换、信息等），
使用临时文件和模拟参数。
"""

import argparse
import io
import json
import os
import pytest
from pathlib import Path

from pdf_editor.cli.cli_parser import create_parser
from pdf_editor.cli.commands import (
    cmd_merge,
    cmd_split,
    cmd_watermark,
    cmd_extract,
    cmd_compress,
    cmd_convert,
    cmd_info,
    execute_command,
)
from pdf_editor.core.document import Document
from pdf_editor.core.merger import DocumentMerger
from pdf_editor.core.watermark import WatermarkEngine

# ----------------------------------------------------------------------
# 辅助 fixtures
# ----------------------------------------------------------------------
@pytest.fixture
def single_page_pdf(tmp_path) -> Path:
    """创建一个只有一页的 PDF 文件并返回路径。"""
    doc = Document.new()
    out = tmp_path / "single.pdf"
    doc.save(out)
    return out


@pytest.fixture
def two_page_pdf(tmp_path) -> Path:
    """创建一个两页的 PDF 文件并返回路径。"""
    doc = Document.new()
    from pdf_editor.core.page import Page
    doc.add_page(Page())
    out = tmp_path / "two.pdf"
    doc.save(out)
    return out


# ======================================================================
# Merge 命令测试
# ======================================================================
class TestMerge:
    def test_merge_two_files(self, single_page_pdf, two_page_pdf, tmp_path):
        output = tmp_path / "merged.pdf"
        args = argparse.Namespace(
            files=[str(single_page_pdf), str(two_page_pdf)],
            output=str(output)
        )
        cmd_merge(args)
        assert output.exists()
        merged = Document.open(output)
        assert merged.page_count == 1 + 2  # 1页 + 2页
        merged.close()

    def test_merge_single_file(self, single_page_pdf, tmp_path):
        output = tmp_path / "merged_single.pdf"
        args = argparse.Namespace(files=[str(single_page_pdf)], output=str(output))
        cmd_merge(args)
        assert output.exists()
        merged = Document.open(output)
        assert merged.page_count == 1
        merged.close()


# ======================================================================
# Split 命令测试
# ======================================================================
class TestSplit:
    def test_split_by_range(self, two_page_pdf, tmp_path):
        prefix = str(tmp_path / "part")
        args = argparse.Namespace(
            input=str(two_page_pdf),
            range="1-1",
            pages_per_part=0,
            output=prefix
        )
        cmd_split(args)
        # 预期生成 part_001.pdf
        out_file = tmp_path / "part_001.pdf"
        assert out_file.exists()
        doc = Document.open(out_file)
        assert doc.page_count == 1
        doc.close()

    def test_split_by_pages_per_part(self, two_page_pdf, tmp_path):
        prefix = str(tmp_path / "part")
        args = argparse.Namespace(
            input=str(two_page_pdf),
            range=None,
            pages_per_part=2,
            output=prefix
        )
        cmd_split(args)
        out_file = tmp_path / "part_001.pdf"
        assert out_file.exists()
        doc = Document.open(out_file)
        assert doc.page_count == 2
        doc.close()

    def test_split_no_range_no_pages_per_part(self, two_page_pdf, tmp_path, capsys):
        """未指定 -r 或 -n 应退出并提示错误。"""
        prefix = str(tmp_path / "part")
        args = argparse.Namespace(
            input=str(two_page_pdf),
            range=None,
            pages_per_part=0,
            output=prefix
        )
        with pytest.raises(SystemExit):
            cmd_split(args)


# ======================================================================
# Watermark 命令测试
# ======================================================================
class TestWatermark:
    def test_text_watermark(self, single_page_pdf, tmp_path):
        output = tmp_path / "watermarked.pdf"
        args = argparse.Namespace(
            input=str(single_page_pdf),
            text="Confidential",
            image=None,
            output=str(output),
            font="Helvetica",
            font_size=48,
            color="0.8,0.8,0.8",
            opacity=0.3,
            rotation=45,
            tiled=False
        )
        cmd_watermark(args)
        assert output.exists()
        doc = Document.open(output)
        # 检查第一页是否有水印标记
        page = doc.pages[0]
        from pdf_editor.core.content_items import TextItem
        watermarks = [item for item in page.content_items
                      if isinstance(item, TextItem) and item.custom_data.get("is_watermark")]
        assert len(watermarks) == 1
        doc.close()

    def test_image_watermark(self, single_page_pdf, tmp_path):
        # 需要一个有效的图片，创建最小的 PNG
        from PIL import Image as PILImage
        import io as io_mod
        img_buf = io_mod.BytesIO()
        PILImage.new("RGB", (1, 1)).save(img_buf, format="PNG")
        img_path = tmp_path / "stamp.png"
        with open(img_path, "wb") as f:
            f.write(img_buf.getvalue())

        output = tmp_path / "img_watermarked.pdf"
        args = argparse.Namespace(
            input=str(single_page_pdf),
            text=None,
            image=str(img_path),
            output=str(output),
            font="Helvetica",
            font_size=48,
            color="0.8,0.8,0.8",
            opacity=0.3,
            rotation=45,
            tiled=False
        )
        cmd_watermark(args)
        assert output.exists()
        doc = Document.open(output)
        page = doc.pages[0]
        from pdf_editor.core.content_items import ImageItem
        images = [item for item in page.content_items
                  if isinstance(item, ImageItem) and item.custom_data.get("is_watermark")]
        assert len(images) == 1
        doc.close()


# ======================================================================
# Extract 命令测试
# ======================================================================
class TestExtract:
    def test_extract_range(self, two_page_pdf, tmp_path):
        output = tmp_path / "extracted.pdf"
        args = argparse.Namespace(
            input=str(two_page_pdf),
            range="2-2",
            output=str(output)
        )
        cmd_extract(args)
        assert output.exists()
        doc = Document.open(output)
        assert doc.page_count == 1
        doc.close()


# ======================================================================
# Compress 命令测试
# ======================================================================
class TestCompress:
    def test_compress(self, single_page_pdf, tmp_path):
        output = tmp_path / "compressed.pdf"
        args = argparse.Namespace(
            input=str(single_page_pdf),
            output=str(output),
            jpeg_quality=60
        )
        cmd_compress(args)
        assert output.exists()
        # 简单验证文件大小至少不为空
        assert output.stat().st_size > 0


# ======================================================================
# Convert 命令测试
# ======================================================================
class TestConvert:
    def test_convert_all_pages(self, single_page_pdf, tmp_path):
        prefix = str(tmp_path / "page")
        args = argparse.Namespace(
            input=str(single_page_pdf),
            output=prefix,
            format="png",
            dpi=72,
            pages=None
        )
        cmd_convert(args)
        out_file = tmp_path / "page_001.png"
        assert out_file.exists()

    def test_convert_range(self, two_page_pdf, tmp_path):
        prefix = str(tmp_path / "page")
        args = argparse.Namespace(
            input=str(two_page_pdf),
            output=prefix,
            format="jpg",
            dpi=72,
            pages="1-1"
        )
        cmd_convert(args)
        out_file = tmp_path / "page_001.jpg"
        assert out_file.exists()


# ======================================================================
# Info 命令测试
# ======================================================================
class TestInfo:
    def test_info_text_output(self, single_page_pdf, capsys):
        args = argparse.Namespace(input=str(single_page_pdf), json=False)
        cmd_info(args)
        captured = capsys.readouterr()
        assert "页数: 1" in captured.out

    def test_info_json_output(self, single_page_pdf, capsys):
        args = argparse.Namespace(input=str(single_page_pdf), json=True)
        cmd_info(args)
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["pages"] == 1
        assert "file" in data


# ======================================================================
# execute_command 分发测试
# ======================================================================
class TestExecuteCommand:
    def test_merge_via_execute(self, single_page_pdf, two_page_pdf, tmp_path):
        output = tmp_path / "merged.pdf"
        # 模拟命令行参数：["merge", "a.pdf", "b.pdf", "-o", "merged.pdf"]
        ns = argparse.Namespace(
            command="merge",
            files=[str(single_page_pdf), str(two_page_pdf)],
            output=str(output)
        )
        execute_command(ns)
        assert output.exists()

    def test_unknown_command_exits(self, capsys):
        ns = argparse.Namespace(command="unknown")
        with pytest.raises(SystemExit):
            execute_command(ns)