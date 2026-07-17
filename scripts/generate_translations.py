#!/usr/bin/env python3
"""
翻译文件生成工具。

功能：
  1. 扫描项目源码中的 i18n.tr("key") 调用，提取所有翻译键。
  2. 与现有翻译 JSON 文件对比，找出缺失的键和未使用的键。
  3. 生成翻译模板 JSON 文件（供译者填写）。
  4. 将内置翻译字典导出为 JSON 文件。

用法:
    python scripts/generate_translations.py [选项]

选项:
    --scan               扫描源码提取键并输出模板（默认）
    --update <json文件>  将源码中缺失的键添加到指定翻译文件，值留空
    --export <json文件>  将内置翻译字典导出到文件
    --check <json文件>   仅检查缺失键并报告，不修改
"""

import ast
import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Set

# 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = PROJECT_ROOT / "pdf_editor"
OUTPUT_TEMPLATE = PROJECT_ROOT / "translations_template.json"

# 尝试从 i18n 模块中获取内置翻译字典（如果可用）
try:
    sys.path.insert(0, str(PROJECT_ROOT))
    from pdf_editor.utils.i18n import _TRANSLATIONS
    DEFAULT_TRANSLATIONS = _TRANSLATIONS
except ImportError:
    DEFAULT_TRANSLATIONS = {}


def extract_tr_keys(root_dir: Path) -> Set[str]:
    """
    遍历指定目录下的所有 Python 文件，提取 i18n.tr("key") 调用中的键。
    支持 tr('key') 和 tr("key") 形式，包括变量赋值中的调用。
    """
    keys: Set[str] = set()
    for py_file in root_dir.rglob("*.py"):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue

        for node in ast.walk(tree):
            # 查找函数调用
            if isinstance(node, ast.Call):
                # 函数名可能是 tr 或 self.tr 等
                func = node.func
                func_name = None
                if isinstance(func, ast.Name):
                    func_name = func.id
                elif isinstance(func, ast.Attribute) and func.attr == "tr":
                    func_name = "tr"
                if func_name == "tr" and node.args:
                    # 第一个参数可能是字符串常量
                    first_arg = node.args[0]
                    if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                        keys.add(first_arg.value)
    return keys


def load_json_translations(json_path: Path) -> Dict[str, Dict[str, str]]:
    """加载翻译 JSON 文件，格式 {key: {lang_code: text}}。"""
    if not json_path.exists():
        return {}
    with open(json_path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json_translations(data: Dict[str, Dict[str, str]], json_path: Path):
    """保存翻译 JSON 文件。"""
    json_path.parent.mkdir(parents=True, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"已保存 {len(data)} 条翻译到 {json_path}")


def generate_template(keys: Set[str], existing: Dict[str, Dict[str, str]] = None) -> Dict[str, Dict[str, str]]:
    """
    生成翻译模板，优先使用内置默认值，其次使用已存在的翻译，其余留空。
    """
    template = {}
    for key in sorted(keys):
        if key in DEFAULT_TRANSLATIONS:
            template[key] = DEFAULT_TRANSLATIONS[key]
        elif existing and key in existing:
            template[key] = existing[key]
        else:
            template[key] = {"zh_CN": "", "en_US": ""}
    return template


def check_missing(keys: Set[str], json_path: Path) -> None:
    """检查并打印缺失和未使用的键。"""
    existing = load_json_translations(json_path)
    existing_keys = set(existing.keys())
    missing = keys - existing_keys
    unused = existing_keys - keys

    if missing:
        print(f"缺失的翻译键 ({len(missing)}):")
        for key in sorted(missing):
            print(f"  {key}")
    else:
        print("没有缺失的翻译键。")

    if unused:
        print(f"\n未使用的翻译键 ({len(unused)}):")
        for key in sorted(unused):
            print(f"  {key}")


def update_translations(keys: Set[str], json_path: Path):
    """将源码中缺失的键添加到 JSON 文件，值留空。"""
    existing = load_json_translations(json_path) if json_path.exists() else {}
    for key in sorted(keys):
        if key not in existing:
            existing[key] = {"zh_CN": "", "en_US": ""}
            print(f"添加缺失键: {key}")
    save_json_translations(existing, json_path)


def export_builtin(json_path: Path):
    """将内置翻译字典导出为 JSON 文件。"""
    if not DEFAULT_TRANSLATIONS:
        print("错误：无法加载内置翻译字典。")
        sys.exit(1)
    save_json_translations(DEFAULT_TRANSLATIONS, json_path)


def main():
    args = sys.argv[1:]

    if not args:
        # 默认行为：扫描并生成模板
        print("扫描源码提取翻译键...")
        keys = extract_tr_keys(SOURCE_DIR)
        template = generate_template(keys)
        save_json_translations(template, OUTPUT_TEMPLATE)
        return

    command = args[0]

    if command == "--scan":
        keys = extract_tr_keys(SOURCE_DIR)
        template = generate_template(keys)
        save_json_translations(template, OUTPUT_TEMPLATE)

    elif command == "--update":
        if len(args) < 2:
            print("用法: --update <json文件>")
            sys.exit(1)
        json_path = Path(args[1])
        keys = extract_tr_keys(SOURCE_DIR)
        update_translations(keys, json_path)

    elif command == "--export":
        if len(args) < 2:
            print("用法: --export <json文件>")
            sys.exit(1)
        json_path = Path(args[1])
        export_builtin(json_path)

    elif command == "--check":
        if len(args) < 2:
            print("用法: --check <json文件>")
            sys.exit(1)
        json_path = Path(args[1])
        keys = extract_tr_keys(SOURCE_DIR)
        check_missing(keys, json_path)

    else:
        print("未知命令。支持: --scan, --update, --export, --check")
        sys.exit(1)


if __name__ == "__main__":
    main()