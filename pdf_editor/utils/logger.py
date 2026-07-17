"""
日志配置模块：提供统一的日志初始化与配置。
支持控制台输出和文件记录，自动避免重复添加处理器。
"""

import logging
import sys
from pathlib import Path
from typing import Optional, Union


def setup_logging(
    level: int = logging.INFO,
    log_file: Optional[Union[str, Path]] = None,
    file_level: Optional[int] = None,
    fmt: Optional[str] = None,
    datefmt: Optional[str] = None,
    capture_warnings: bool = True,
) -> None:
    """
    配置根日志器以及应用程序的日志输出。

    此函数可多次调用，后续调用若发现已添加相同类型处理器，
    则不会重复添加（通过检查已有 handler 的类型）。

    Args:
        level: 控制台日志级别，默认 INFO。
        log_file: 若提供，则将日志同时写入该文件。
        file_level: 文件日志级别，若不指定则与 level 相同。
        fmt: 日志格式字符串，默认包含时间、级别、模块和消息。
        datefmt: 时间格式字符串，默认 "%Y-%m-%d %H:%M:%S"。
        capture_warnings: 是否将 Python 警告也通过 logging 捕获。
    """
    if fmt is None:
        fmt = "%(asctime)s [%(levelname)-8s] %(name)s: %(message)s"
    if datefmt is None:
        datefmt = "%Y-%m-%d %H:%M:%S"

    formatter = logging.Formatter(fmt, datefmt=datefmt)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)  # 根日志器接受所有级别，由处理器过滤

    # 控制台处理器
    if not any(isinstance(h, logging.StreamHandler) for h in root_logger.handlers):
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(level)
        console_handler.setFormatter(formatter)
        root_logger.addHandler(console_handler)

    # 文件处理器（如果指定）
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if not any(isinstance(h, logging.FileHandler) for h in root_logger.handlers):
            file_handler = logging.FileHandler(str(log_path), encoding="utf-8")
            file_handler.setLevel(file_level if file_level is not None else level)
            file_handler.setFormatter(formatter)
            root_logger.addHandler(file_handler)
            root_logger.info("日志文件: %s", log_path)

    # 捕获 warnings
    if capture_warnings:
        logging.captureWarnings(True)

    # 降低第三方库的日志噪音
    for lib in ("matplotlib", "PIL", "pikepdf", "fitz"):
        logging.getLogger(lib).setLevel(logging.WARNING)