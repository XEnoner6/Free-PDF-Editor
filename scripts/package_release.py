#!/usr/bin/env python3
"""
发布打包脚本：使用 PyInstaller 将 PDF 编辑器打包为独立可执行文件。

用法:
    python scripts/package_release.py [--onefile] [--console] [--name NAME] [--output-dir DIR]

默认情况下，脚本会以“单目录”模式打包（多文件），若指定 --onefile 则生成单个可执行文件。
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

# 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "dist"
DEFAULT_NAME = "PDFEditor"

# PyInstaller 需要的数据文件列表 (源路径, 目标目录)
# 例如：resources 文件夹、样式文件等
DATA_FILES = [
    # 如果有 qrc 编译后的资源，可以添加
    # ("pdf_editor/ui/resources", "ui/resources"),
]

# 额外的隐式导入模块（PyInstaller 可能检测不到）
HIDDEN_IMPORTS = [
    "pikepdf",
    "fitz",           # PyMuPDF 的底层模块
    "PIL._tkinter_finder",
    "matplotlib.backends.backend_svg",
]

def get_app_name():
    """从 pdf_editor/__init__.py 尝试获取版本和应用名，若失败则返回默认。"""
    try:
        sys.path.insert(0, str(PROJECT_ROOT))
        import pdf_editor
        return f"PDFEditor-{pdf_editor.__version__}"
    except Exception:
        return DEFAULT_NAME

def build_pyinstaller_command(args):
    """根据命令行参数构建 PyInstaller 命令列表。"""
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--clean",                # 清理临时文件
        f"--name={args.name}",
        f"--distpath={args.output_dir}",
        "--paths", str(PROJECT_ROOT),
    ]

    if args.onefile:
        cmd.append("--onefile")
    else:
        cmd.append("--onedir")

    if args.console:
        cmd.append("--console")
    else:
        cmd.append("--windowed")   # 默认不显示控制台窗口（GUI 应用）

    # 添加数据文件
    for src, dest in DATA_FILES:
        cmd.extend(["--add-data", f"{PROJECT_ROOT / src}{os.pathsep}{dest}"])

    # 添加隐式导入
    for mod in HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", mod])

    # 添加额外的 hidden imports 从命令行参数
    if args.hidden_imports:
        for mod in args.hidden_imports:
            cmd.extend(["--hidden-import", mod])

    # 图标（可选）
    icon_path = PROJECT_ROOT / "pdf_editor" / "ui" / "resources" / "icons" / "app.ico"
    if icon_path.exists():
        cmd.extend(["--icon", str(icon_path)])

    # 入口脚本
    main_script = PROJECT_ROOT / "pdf_editor" / "app.py"
    cmd.append(str(main_script))

    return cmd

def clean_build():
    """删除 PyInstaller 生成的 .spec 文件和临时目录。"""
    for item in PROJECT_ROOT.glob("*.spec"):
        item.unlink()
    for d in ["build"]:
        build_dir = PROJECT_ROOT / d
        if build_dir.exists():
            shutil.rmtree(build_dir, ignore_errors=True)

def main():
    parser = argparse.ArgumentParser(description="打包 PDF 编辑器为可执行文件")
    parser.add_argument("--name", type=str, default=get_app_name(),
                        help="输出应用的名称 (默认: 自动获取版本号)")
    parser.add_argument("--output-dir", type=str, default=str(DEFAULT_OUTPUT_DIR),
                        help="输出目录 (默认: ./dist)")
    parser.add_argument("--onefile", action="store_true",
                        help="打包为单个可执行文件，而不是单目录 (多文件)")
    parser.add_argument("--console", action="store_true",
                        help="显示控制台窗口 (默认隐藏)")
    parser.add_argument("--hidden-imports", nargs="*", default=[],
                        help="额外的隐式导入模块列表")
    parser.add_argument("--clean", action="store_true",
                        help="打包前清理上一次的构建文件")
    args = parser.parse_args()

    if args.clean:
        clean_build()

    cmd = build_pyinstaller_command(args)
    print(f"运行 PyInstaller 命令: {' '.join(cmd)}")
    result = subprocess.run(cmd)

    if result.returncode == 0:
        output_path = Path(args.output_dir) / args.name
        if args.onefile:
            output_file = output_path.with_suffix(".exe" if sys.platform == "win32" else "")
            print(f"打包成功! 可执行文件: {output_file}")
        else:
            print(f"打包成功! 应用目录: {output_path}")
        # 提示可以进一步打包为安装包或压缩
        if sys.platform == "darwin":
            print("提示: 可使用 'hdiutil create' 创建 .dmg 磁盘映像。")
    else:
        print("打包失败，请检查错误信息。", file=sys.stderr)
        sys.exit(result.returncode)

if __name__ == "__main__":
    main()