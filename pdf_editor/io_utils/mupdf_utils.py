"""
PDF 解析器工具模块。提供 MuPDF 错误抑制等通用能力。
"""

import os
import sys
import logging
from contextlib import contextmanager

logger = logging.getLogger(__name__)

# Windows 上的 null 设备
_NULL_DEVICE = os.devnull


@contextmanager
def suppress_mupdf_errors():
    """
    上下文管理器：抑制 PyMuPDF (fitz) 向 stderr 输出的
    "syntax error: cannot find XObject resource" 等非致命警告。
    """
    old_stderr = sys.stderr
    try:
        sys.stderr = open(_NULL_DEVICE, 'w')
        yield
    finally:
        sys.stderr.close()
        sys.stderr = old_stderr
