#!/usr/bin/env python3
"""
编译 Qt 资源文件 (.qrc) 为 Python 模块。
使用 PyQt6 的 pyrcc6 工具（或 pyside6-rcc）将资源文件转换为可导入的 Python 文件。
"""

import os
import sys
import subprocess
from pathlib import Path

# 默认目录配置
PROJECT_ROOT = Path(__file__).resolve().parent.parent
UI_RESOURCES_DIR = PROJECT_ROOT / "pdf_editor" / "ui" / "resources"
OUTPUT_DIR = UI_RESOURCES_DIR  # 默认输出到资源目录下，生成 resource_rc.py

def find_qrc_files(directory: Path):
    """在指定目录查找所有 .qrc 文件。"""
    return list(directory.glob("*.qrc"))

def compile_qrc(qrc_path: Path, output_path: Path):
    """
    使用 pyrcc6 编译单个 .qrc 文件。
    如果 pyrcc6 不可用，尝试 pyrcc5。
    """
    # 尝试找到 rcc 工具
    rcc_candidates = [
        "pyrcc6",
        "pyside6-rcc",
        "pyrcc5",
        "pyside5-rcc",
    ]
    rcc_executable = None
    for candidate in rcc_candidates:
        # 检查命令是否存在（在 PATH 中）
        try:
            subprocess.run([candidate, "--version"], capture_output=True, check=False)
            rcc_executable = candidate
            break
        except FileNotFoundError:
            continue

    if rcc_executable is None:
        print("错误: 未找到 pyrcc6 或 pyside6-rcc 工具，请安装 PyQt6 或 PySide6。")
        sys.exit(1)

    cmd = [rcc_executable, str(qrc_path), "-o", str(output_path)]
    print(f"编译资源: {' '.join(cmd)}")
    result = subprocess.run(cmd)
    if result.returncode == 0:
        print(f"成功生成: {output_path}")
    else:
        print(f"编译失败，返回码: {result.returncode}")
        sys.exit(result.returncode)

def main():
    # 确保输出目录存在
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    qrc_files = find_qrc_files(UI_RESOURCES_DIR)
    if not qrc_files:
        print(f"在 {UI_RESOURCES_DIR} 中未找到 .qrc 文件，无需编译。")
        return

    for qrc_file in qrc_files:
        # 生成输出文件名: resources.qrc -> resources_rc.py
        output_name = qrc_file.stem + "_rc.py"
        output_path = OUTPUT_DIR / output_name
        compile_qrc(qrc_file, output_path)

    print("资源编译完成。")

if __name__ == "__main__":
    main()