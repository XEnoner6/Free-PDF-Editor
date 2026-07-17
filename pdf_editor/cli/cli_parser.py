"""
命令行参数解析器：使用 argparse 定义 PDF 编辑器的所有 CLI 子命令与选项。
"""

import argparse
import sys
from pathlib import Path


def create_parser() -> argparse.ArgumentParser:
    """
    创建并返回顶层命令行参数解析器。

    Returns:
        argparse.ArgumentParser 对象，已添加所有子命令。
    """
    parser = argparse.ArgumentParser(
        prog="pdf-editor",
        description="PDF 编辑器命令行工具，支持合并、拆分、水印、提取、压缩等操作。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例:\n"
               "  pdf-editor merge a.pdf b.pdf -o merged.pdf\n"
               "  pdf-editor split input.pdf -r 1-5 -o part\n"
               "  pdf-editor watermark input.pdf -t \"机密\" -o output.pdf",
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s 0.1.0"
    )

    subparsers = parser.add_subparsers(
        title="子命令", dest="command", help="可用操作"
    )

    # ---------- merge ----------
    merge_parser = subparsers.add_parser(
        "merge", help="合并多个 PDF 文件"
    )
    merge_parser.add_argument(
        "files", nargs="+", help="要合并的 PDF 文件路径（至少两个）"
    )
    merge_parser.add_argument(
        "-o", "--output", required=True, help="输出 PDF 文件路径"
    )

    # ---------- split ----------
    split_parser = subparsers.add_parser(
        "split", help="拆分 PDF 文档"
    )
    split_parser.add_argument(
        "input", help="输入 PDF 文件路径"
    )
    split_parser.add_argument(
        "-r", "--range",
        help="拆分范围，例如 1-5 表示提取第1至第5页，以逗号分隔可指定多个范围（如 1-3,5-7）",
    )
    split_parser.add_argument(
        "-n", "--pages-per-part", type=int, default=0,
        help="按固定页数拆分，例如 -n 5 表示每5页生成一个新文件。与 -r 互斥",
    )
    split_parser.add_argument(
        "-o", "--output", default="part",
        help="输出文件前缀（默认为 'part'），生成文件命名为 part_001.pdf 等",
    )

    # ---------- watermark ----------
    watermark_parser = subparsers.add_parser(
        "watermark", help="添加文字或图片水印"
    )
    watermark_parser.add_argument("input", help="输入 PDF 文件路径")
    watermark_parser.add_argument(
        "-t", "--text", help="文字水印内容"
    )
    watermark_parser.add_argument(
        "-i", "--image", help="图片水印文件路径"
    )
    watermark_parser.add_argument(
        "-o", "--output", required=True, help="输出 PDF 文件路径"
    )
    watermark_parser.add_argument(
        "--font", default="Helvetica", help="水印字体（默认 Helvetica）"
    )
    watermark_parser.add_argument(
        "--font-size", type=float, default=48, help="水印字号（默认 48）"
    )
    watermark_parser.add_argument(
        "--color", default="0.8,0.8,0.8", help="水印颜色，R,G,B 值 0~1，逗号分隔"
    )
    watermark_parser.add_argument(
        "--opacity", type=float, default=0.3, help="不透明度 (0~1)"
    )
    watermark_parser.add_argument(
        "--rotation", type=float, default=45, help="旋转角度"
    )
    watermark_parser.add_argument(
        "--tiled", action="store_true", help="平铺水印"
    )

    # ---------- extract ----------
    extract_parser = subparsers.add_parser(
        "extract", help="提取页面范围"
    )
    extract_parser.add_argument("input", help="输入 PDF 文件路径")
    extract_parser.add_argument(
        "-r", "--range", required=True,
        help="提取范围，如 1-3,5,7-9"
    )
    extract_parser.add_argument(
        "-o", "--output", required=True, help="输出 PDF 文件路径"
    )

    # ---------- compress ----------
    compress_parser = subparsers.add_parser(
        "compress", help="压缩 PDF 文件（通过重压缩图像等方式减小体积）"
    )
    compress_parser.add_argument("input", help="输入 PDF 文件路径")
    compress_parser.add_argument(
        "-o", "--output", required=True, help="输出 PDF 文件路径"
    )
    compress_parser.add_argument(
        "--jpeg-quality", type=int, default=60,
        help="JPEG 压缩质量 (1-100)，默认 60"
    )

    # ---------- convert ----------
    convert_parser = subparsers.add_parser(
        "convert", help="将 PDF 页面转换为图像文件"
    )
    convert_parser.add_argument("input", help="输入 PDF 文件路径")
    convert_parser.add_argument(
        "-o", "--output", default="page", help="输出图像文件前缀"
    )
    convert_parser.add_argument(
        "--format", choices=["png", "jpg", "jpeg"], default="png",
        help="输出图像格式（默认 png）"
    )
    convert_parser.add_argument(
        "--dpi", type=int, default=150, help="输出分辨率（默认 150 DPI）"
    )
    convert_parser.add_argument(
        "--pages", help="转换的页码范围，如 1-5,7，不指定则转换全部"
    )

    # ---------- info ----------
    info_parser = subparsers.add_parser(
        "info", help="显示 PDF 文件信息"
    )
    info_parser.add_argument("input", help="输入 PDF 文件路径")
    info_parser.add_argument(
        "--json", action="store_true", help="以 JSON 格式输出"
    )

    # 预留更多子命令...
    return parser