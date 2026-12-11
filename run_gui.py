#!/usr/bin/env python3
"""
PDF Editor — 一键启动 GUI 图形界面

用法:
    python run_gui.py                       # 启动 GUI (默认主题)
    python run_gui.py document.pdf          # 启动并打开指定 PDF
    python run_gui.py --theme dark          # 深色主题
    python run_gui.py --style default       # 使用 default.qss

资源目录:
    pdf_editor/ui/resources/
    ├── icons/        32 个 SVG 图标 + app.ico
    ├── styles/       3 个 QSS 样式表 (default/light/dark)
    └── templates/    4 个预置 PDF 模板 (blank/lined/grid/report)
"""

import sys
import os
from pathlib import Path
from typing import Optional

# ── Python 版本检测 + 自动环境修复 ──
if sys.version_info < (3, 8):
    # 尝试找到正确的 conda 环境 Python
    base = Path(sys.executable).parent  # sys.executable 的父目录 = Anaconda 根目录
    candidates = [
        base / "envs" / "pdf_editor" / "python.exe",
        base / "envs" / "hermes" / "python.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            print(f"[启动器] 当前 Python {sys.version_info.major}.{sys.version_info.minor} 太旧，"
                  f"自动切换到 {candidate}")
            import subprocess
            # 使用 Popen 启动 GUI 后退出当前进程（不等待子进程）
            subprocess.Popen(
                [str(candidate), __file__] + sys.argv[1:],
                cwd=Path(__file__).parent,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            sys.exit(0)
    # 都不存在则报错
    sys.exit(
        f"\n  Python {sys.version.split()[0]} 太旧 (需要 3.8+)\n"
        f"  当前: {sys.executable}\n\n"
        f"  运行方式:\n"
        f"    D:\\Anaconda\\envs\\pdf_editor\\python.exe run_gui.py\n"
        f"  或安装 Python 3.8+:\n"
        f"    winget install Python.Python.3.11\n"
    )

# 抑制 Qt/QPA DirectWrite 字体回退警告（非功能性，仅 Windows GUI 下出现）
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.fonts=false;qt.qpa.fonts.warning=false")
# 抑制 matplotlib 后端冲突（若已导入）
os.environ.setdefault("MPLBACKEND", "Agg")

# 确保项目根目录在 path 中
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

# 资源路径常量
RESOURCES = PROJECT_ROOT / "pdf_editor" / "ui" / "resources"
ICONS_DIR = RESOURCES / "icons"
STYLES_DIR = RESOURCES / "styles"
TEMPLATES_DIR = RESOURCES / "templates"


def get_icon_path(name: str) -> str:
    """获取图标完整路径 (支持带/不带 .svg 后缀)"""
    if not name.endswith(".svg"):
        name = f"{name}.svg"
    path = ICONS_DIR / name
    if path.exists():
        return str(path)
    # 回退：尝试几个常用命名
    fallbacks = {
        "new": "file_new", "open": "file_open", "save": "file_save",
        "print": "file_print", "undo": "edit_undo", "redo": "edit_redo",
        "select": "tool_select", "text": "tool_text", "image": "tool_image",
    }
    if name.replace(".svg", "") in fallbacks:
        return str(ICONS_DIR / f"{fallbacks[name.replace('.svg', '')]}.svg")
    return ""


def get_icon(name: str):
    """获取 QIcon 对象"""
    from PyQt6.QtGui import QIcon
    path = get_icon_path(name)
    if path:
        return QIcon(path)
    return QIcon()


def load_stylesheet(name: str = "default") -> str:
    """加载 QSS 样式表内容"""
    style_path = STYLES_DIR / f"{name}.qss"
    if style_path.exists():
        return style_path.read_text(encoding="utf-8")
    # 回退到 default
    default = STYLES_DIR / "default.qss"
    if default.exists():
        return default.read_text(encoding="utf-8")
    return ""


def launch_gui(filepath: Optional[str] = None, theme: str = "default"):
    """
    启动 PDF Editor 图形界面。

    Args:
        filepath: 可选，启动时打开的 PDF 文件路径。
        theme: 样式名称 ('default', 'light', 'dark')。
    """
    # 必须在任何其他导入之前创建 QApplication
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtCore import Qt

    app = QApplication(sys.argv)
    app.setApplicationName("PDF Editor")
    app.setOrganizationName("PDF Editor Team")
    app.setApplicationVersion("0.1.0")

    # 设置应用程序图标
    icon_path = ICONS_DIR / "app.ico"
    if icon_path.exists():
        app.setWindowIcon(get_icon("app"))
    else:
        app.setWindowIcon(get_icon("file_new"))

    # 统一控件风格和中文字体，各台 Windows 上看起来一致
    from PyQt6.QtGui import QFont
    app.setStyle("Fusion")
    ui_font = QFont("Microsoft YaHei UI", 9)
    ui_font.setStyleHint(QFont.StyleHint.SansSerif)
    app.setFont(ui_font)

    # 加载样式表
    qss = load_stylesheet(theme)
    if qss:
        app.setStyleSheet(qss)
        print(f"[UI] 主题已加载: {theme}.qss ({len(qss)} bytes)")

    # 创建主窗口
    from pdf_editor.ui.main_window import MainWindow
    from pdf_editor.utils.config import AppConfig

    config = AppConfig()
    window = MainWindow(config)
    window.resize(1280, 860)
    window.show()

    # 如果指定了文件，自动打开
    if filepath:
        path = Path(filepath)
        if path.exists() and path.suffix.lower() == ".pdf":
            window.open_document(str(path))
            print(f"[UI] 已打开文档: {path.name}")
        else:
            print(f"[UI] ⚠ 文件不存在或不是 PDF: {filepath}")

    # 显示资源统计
    icon_count = len(list(ICONS_DIR.glob("*.svg")))
    template_count = len(list(TEMPLATES_DIR.glob("*.pdf")))
    print(f"[UI] 资源就绪: {icon_count} 图标, {template_count} 模板")

    sys.exit(app.exec())


# ═══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="PDF Editor — 图形界面启动器",
        epilog=f"资源目录: {RESOURCES}",
    )
    parser.add_argument("file", nargs="?", help="启动时打开的 PDF 文件")
    parser.add_argument(
        "--theme", "--style", dest="theme",
        choices=["default", "light", "dark"],
        default="default",
        help="界面样式 (default/light/dark)"
    )
    parser.add_argument(
        "--list-resources", action="store_true",
        help="列出可用资源后退出"
    )
    args = parser.parse_args()

    if args.list_resources:
        print(f"图标 ({ICONS_DIR}):")
        for f in sorted(ICONS_DIR.glob("*.svg")):
            print(f"  {f.name}")
        print(f"\n样式 ({STYLES_DIR}):")
        for f in sorted(STYLES_DIR.glob("*.qss")):
            print(f"  {f.name}")
        print(f"\n模板 ({TEMPLATES_DIR}):")
        for f in sorted(TEMPLATES_DIR.glob("*.pdf")):
            print(f"  {f.name} ({f.stat().st_size} bytes)")
        sys.exit(0)

    launch_gui(filepath=args.file, theme=args.theme)
