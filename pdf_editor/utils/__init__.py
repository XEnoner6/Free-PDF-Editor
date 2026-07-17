"""
通用工具包：提供几何计算、剪贴板操作、日志配置、应用设置、
文件处理、网络工具与国际化支持。
"""

from .geometry import Rect, Point, Matrix
from .logger import setup_logging
from .config import AppConfig
from .file_utils import FileUtils
from .network_utils import NetworkUtils
from .i18n import I18n

# Clipboard is lazily loaded (requires PyQt6 QApplication)
def get_clipboard():
    from .clipboard import Clipboard
    return Clipboard

__all__ = [
    "Rect",
    "Point",
    "Matrix",
    "setup_logging",
    "AppConfig",
    "FileUtils",
    "NetworkUtils",
    "I18n",
    "get_clipboard",
]
