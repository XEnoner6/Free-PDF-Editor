"""
底层 I/O 封装：提供 PDF 解析、写入、字体管理、图像处理、OCR 与打印接口。

注意：为避免循环导入，部分模块延迟加载。
"""

from .pdf_reader import parse_page_content
from .pdf_writer import generate_content_stream
from .font_manager import FontManager
from .image_io import get_image_size

# Lazy imports to avoid circular dependencies with core
def get_ocr_engine():
    from .ocr_engine import OCREngine
    return OCREngine

def get_print_handler():
    from .print_handler import PrintHandler
    return PrintHandler

__all__ = [
    "parse_page_content",
    "generate_content_stream",
    "FontManager",
    "get_image_size",
    "get_ocr_engine",
    "get_print_handler",
]
