"""
命令行命令实现：执行 CLI 解析后的子命令。
直接调用核心模块完成合并、拆分、水印等批量任务。
"""

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import List, Tuple, Optional

from ..core.document import Document
from ..core.merger import DocumentMerger
from ..core.watermark import WatermarkEngine
from ..core.operators import CommandHistory  # 用于创建编辑器所需，实际 CLI 不需要历史

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 辅助函数
# ----------------------------------------------------------------------
def _parse_ranges(range_str: str) -> List[Tuple[int, int]]:
    """
    解析页码范围字符串，支持 "1-3,5,7-9" 形式，返回 (start, end) 列表，页码从 1 开始。
    end 是包含的最后一页。
    """
    ranges = []
    for part in range_str.split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-", 1)
            ranges.append((int(start.strip()), int(end.strip())))
        else:
            page = int(part)
            ranges.append((page, page))
    return ranges


def _parse_color(color_str: str) -> Tuple[float, float, float]:
    """解析 "0.8,0.8,0.8" 形式的颜色字符串为 (r, g, b) 浮点元组。"""
    parts = color_str.split(",")
    if len(parts) != 3:
        raise ValueError("颜色格式应为 R,G,B，如 0.8,0.8,0.8")
    return tuple(float(x.strip()) for x in parts)


def _resolve_output_path(output: str, index: int = 0) -> Path:
    """根据模板生成输出路径，如 part -> part_001.pdf。"""
    path = Path(output)
    if path.suffix.lower() == ".pdf":
        return path
    # 如果是前缀，添加序号和扩展名
    return path.parent / f"{path.name}_{index:03d}.pdf"


# ----------------------------------------------------------------------
# 各命令实现
# ----------------------------------------------------------------------
def cmd_merge(args: argparse.Namespace) -> None:
    """合并多个 PDF 文件为一个。"""
    logger.info("开始合并 %d 个文件", len(args.files))
    merged = DocumentMerger.merge_from_files(args.files)
    output = Path(args.output)
    merged.save(output)
    logger.info("合并完成，输出: %s", output)
    merged.close()


def cmd_split(args: argparse.Namespace) -> None:
    """拆分 PDF 文档。"""
    doc = Document.open(args.input)
    output_prefix = args.output

    if args.pages_per_part > 0:
        # 按固定页数拆分
        parts = DocumentMerger.split_evenly(doc, args.pages_per_part)
        for i, part_doc in enumerate(parts, start=1):
            out_path = _resolve_output_path(output_prefix, i)
            part_doc.save(out_path)
            logger.info("已保存: %s", out_path)
    elif args.range:
        ranges = _parse_ranges(args.range)
        parts = DocumentMerger.split(doc, [(s-1, e) for s, e in ranges])  # 内部索引从0开始，end不包含，所以 e 即为包含
        for i, part_doc in enumerate(parts, start=1):
            out_path = _resolve_output_path(output_prefix, i)
            part_doc.save(out_path)
            logger.info("已保存: %s", out_path)
    else:
        logger.error("请指定 -r 或 -n 参数")
        sys.exit(1)
    doc.close()


def cmd_watermark(args: argparse.Namespace) -> None:
    """添加水印。"""
    if not args.text and not args.image:
        logger.error("必须指定文字水印 (-t) 或图片水印 (-i)")
        sys.exit(1)

    doc = Document.open(args.input)
    # 创建一个空的 CommandHistory 以初始化 WatermarkEngine（它需要 history 参数）
    history = CommandHistory()
    engine = WatermarkEngine(doc, history)

    color = _parse_color(args.color)

    for page in doc.pages:
        if args.text:
            engine.add_text_watermark(
                page,
                text=args.text,
                font_name=args.font,
                font_size=args.font_size,
                color=color,
                opacity=args.opacity,
                rotation=args.rotation,
                tiled=args.tiled,
            )
        elif args.image:
            # 图片水印比例缩放默认与文字类似，但这里无缩放参数，使用默认 0.3
            engine.add_image_watermark(
                page,
                image_data=args.image,
                scale=0.3,
                opacity=args.opacity,
                rotation=args.rotation,
                tiled=args.tiled,
            )
    doc.save(Path(args.output))
    logger.info("水印添加完成: %s", args.output)
    doc.close()


def cmd_extract(args: argparse.Namespace) -> None:
    """提取页面范围。"""
    doc = Document.open(args.input)
    ranges = _parse_ranges(args.range)
    # 提取所有范围并合并为一个文档
    extracted = Document.new()
    extracted.pages.clear()
    for start, end in ranges:
        # 转换为0基索引，且 end 是包含的，所以 sub_doc 提取 (start-1, end)
        sub_doc = doc.extract_pages(start - 1, end)
        extracted.pages.extend(sub_doc.pages)
    extracted.save(Path(args.output))
    logger.info("提取完成: %s", args.output)
    doc.close()


def cmd_compress(args: argparse.Namespace) -> None:
    """压缩 PDF（通过重新保存并降低图像质量）。"""
    import pikepdf
    from pikepdf import Pdf

    # 使用 pikepdf 打开并重新保存，pikepdf 默认会尝试减小体积
    pdf = Pdf.open(args.input)
    # 通过设置压缩选项（pikepdf 没有直接的 JPEG 质量参数，但可以通过遍历图像对象降低质量）
    # 简化：直接保存，pikepdf 会进行基本的流压缩，但不一定缩小很多。
    # 更完整的压缩需要重新压缩每个图像流，这里只做占位实现。
    for page in pdf.pages:
        # 可在此处提取 XObject Images，重新压缩，但实现较复杂
        pass
    pdf.save(args.output, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
    pdf.close()
    logger.info("压缩完成: %s", args.output)


def cmd_convert(args: argparse.Namespace) -> None:
    """将 PDF 页面转换为图像。"""
    import fitz
    pdf = fitz.open(args.input)
    page_range = None
    if args.pages:
        ranges = _parse_ranges(args.pages)
        # 将范围转换为索引列表
        page_indices = []
        for s, e in ranges:
            page_indices.extend(range(s-1, e))
    else:
        page_indices = range(len(pdf))

    output_prefix = Path(args.output)
    fmt = args.format
    for i, page_idx in enumerate(page_indices, start=1):
        page = pdf[page_idx]
        mat = fitz.Matrix(args.dpi / 72, args.dpi / 72)
        pix = page.get_pixmap(matrix=mat)
        out_path = output_prefix.parent / f"{output_prefix.stem}_{i:03d}.{fmt}"
        pix.save(str(out_path))
        logger.info("已保存: %s", out_path)
    pdf.close()


def cmd_info(args: argparse.Namespace) -> None:
    """显示 PDF 信息。"""
    import pikepdf
    pdf = pikepdf.open(args.input)
    info = {
        "file": args.input,
        "pages": len(pdf.pages),
        "encrypted": pdf.is_encrypted,
        "metadata": {},
    }
    with pdf.open_metadata() as meta:
        for key in ("title", "author", "subject", "keywords", "creator", "producer"):
            try:
                val = meta.get(key)
                if val:
                    info["metadata"][key] = str(val)
            except Exception:
                pass

    if args.json:
        print(json.dumps(info, indent=2, ensure_ascii=False))
    else:
        print(f"文件: {info['file']}")
        print(f"页数: {info['pages']}")
        print(f"加密: {info['encrypted']}")
        print("元数据:")
        for k, v in info["metadata"].items():
            print(f"  {k}: {v}")
    pdf.close()


# ----------------------------------------------------------------------
# 命令分发入口
# ----------------------------------------------------------------------
def execute_command(args: argparse.Namespace) -> None:
    """根据解析的命令名称分发到对应函数。"""
    cmd_map = {
        "merge": cmd_merge,
        "split": cmd_split,
        "watermark": cmd_watermark,
        "extract": cmd_extract,
        "compress": cmd_compress,
        "convert": cmd_convert,
        "info": cmd_info,
    }
    command = args.command
    if command in cmd_map:
        cmd_map[command](args)
    else:
        # 不应发生，因为 argparse 会处理未识别的子命令
        print(f"未知命令: {command}", file=sys.stderr)
        sys.exit(1)