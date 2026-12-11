#!/usr/bin/env python3
"""
PDF Editor 应用程序入口。

该脚本负责：
1. 解析命令行参数，区分 GUI 与 CLI 模式。
2. 初始化日志、应用配置与高 DPI 显示。
3. 启动 PyQt6 主窗口或执行命令行批量任务。
"""

import sys
import os
import logging

# ----------------------------------------------------------------------
# 在导入其他模块之前，先进行基础环境配置
# ----------------------------------------------------------------------
def _init_environment():
    """初始化环境变量、Qt 属性等，必须在 QApplication 创建前调用。"""
    # 启用高 DPI 缩放（Qt6 中默认已启用，但可显式设置）
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")

def _setup_logging(level=logging.INFO):
    """快速配置日志，正式启动后可由 utils.logger 覆盖。"""
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

# ----------------------------------------------------------------------
# 导入项目模块（延迟导入，避免不必要的依赖加载）
# ----------------------------------------------------------------------
def _run_gui():
    """启动图形用户界面。"""
    from PyQt6.QtWidgets import QApplication, QMessageBox
    from PyQt6.QtCore import Qt
    from pdf_editor.ui.main_window import MainWindow
    from pdf_editor.utils.config import AppConfig
    from pdf_editor.utils.logger import setup_logging as full_setup_logging

    # 完善日志
    full_setup_logging()

    # 读取配置
    config = AppConfig()
    config.load()

    # 创建应用程序
    app = QApplication(sys.argv)
    app.setApplicationName("PDF Editor")
    app.setApplicationVersion("0.1.0")
    app.setOrganizationName("PDFEditor")
    app.setOrganizationDomain("pdfeditor.example.com")

    # 加载全局样式表：按设置里的主题选择（以前按目录顺序取第一个，
    # 在 Windows 上会误加载 dark.qss，导致界面一半深色一半浅色）
    from PyQt6.QtGui import QFont
    app.setStyle("Fusion")
    ui_font = QFont("Microsoft YaHei UI", 9)
    ui_font.setStyleHint(QFont.StyleHint.SansSerif)
    app.setFont(ui_font)
    style_dir = os.path.join(os.path.dirname(__file__), "ui", "resources", "styles")
    theme = str(config.get("theme", "default") or "default")
    for name in (f"{theme}.qss", "default.qss"):
        style_path = os.path.join(style_dir, name)
        if os.path.isfile(style_path):
            with open(style_path, "r", encoding="utf-8") as f:
                app.setStyleSheet(f.read())
            break

    # 实例化主窗口
    try:
        main_window = MainWindow(config)
        main_window.show()
    except Exception as e:
        logging.exception("主窗口初始化失败")
        QMessageBox.critical(None, "启动失败", f"程序启动时发生错误:\n{str(e)}")
        return 1

    # 自动打开命令行参数中指定的文件（如果有）
    if len(sys.argv) > 1:
        file_path = sys.argv[1]
        if os.path.isfile(file_path):
            main_window.open_document(file_path)

    sys.exit(app.exec())

def _run_cli(args):
    """处理命令行批量任务。"""
    from pdf_editor.cli.cli_parser import create_parser
    from pdf_editor.cli.commands import execute_command
    from pdf_editor.utils.logger import setup_logging as full_setup_logging

    full_setup_logging(level=logging.WARNING)  # CLI 默认只输出警告
    parser = create_parser()
    parsed_args = parser.parse_args(args)
    execute_command(parsed_args)
    return 0

# ----------------------------------------------------------------------
# 主函数
# ----------------------------------------------------------------------
def main():
    """程序主入口，根据参数决定启动模式。"""
    _init_environment()
    _setup_logging()

    # 如果没有额外参数，或者第一个参数看起来不像子命令（如文件路径），则默认启动 GUI
    # 简单判断：如果 sys.argv[1] 是命令（如 merge, split, watermark），则走 CLI，否则 GUI。
    # 更稳健的方式：先用 CLI 解析器试探，如果失败则转入 GUI。
    if len(sys.argv) > 1 and sys.argv[1] in ("merge", "split", "watermark", "extract",
                                              "compress", "convert", "info", "help"):
        # 常见 CLI 子命令列表，若有新增需同步更新（或直接在 cli_parser 中注册）
        return _run_cli(sys.argv[1:])

    # 默认启动 GUI（包括无参数和只是打开文件的情况）
    return _run_gui()

if __name__ == "__main__":
    sys.exit(main())