"""
命令行工具包：提供 PDF 编辑器 CLI 的命令解析与执行入口。
"""

from .cli_parser import create_parser
from .commands import execute_command

__all__ = ["create_parser", "execute_command"]