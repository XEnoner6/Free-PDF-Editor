"""
核心编辑引擎模块。

提供文档模型、内容项、编辑操作、导出、页面管理、注释、表单、安全、水印等
所有与 UI 无关的核心功能。主要类可以直接从包级别导入。
"""

# 文档与页面模型
from .document import Document
from .page import Page

# 内容项（可编辑对象）
from .content_items import (
    ContentItem,
    TextItem,
    ImageItem,
    ShapeItem,
    FormulaItem,
    AnnotationItem,
    FormFieldItem,
    LinkItem,
)

# 编辑命令
from .operators import (
    AddContentCommand,
    DeleteContentCommand,
    MoveContentCommand,
    ResizeContentCommand,
    EditTextCommand,
    CommandHistory,
)

# 各类型编辑器
from .text_editor import TextEditor
from .image_editor import ImageEditor
from .shape_editor import ShapeEditor
from .formula_editor import FormulaEditor

# 图层管理
from .layer_manager import LayerManager

# 导出
from .exporter import PDFExporter

# 页面管理
from .page_manager import PageManager

# 搜索与替换
from .search import TextSearcher

# 注释与批注
from .annotations import AnnotationEngine

# 表单编辑
from .form_editor import FormEditor

# 数字签名
from .signature import SignatureManager

# 水印
from .watermark import WatermarkEngine

# 页眉页脚
from .header_footer import HeaderFooterManager

# 书签
from .bookmarks import BookmarkManager

# 超链接
from .links import LinkManager

# 元数据
from .metadata import MetadataEditor

# 安全
from .security import SecurityManager

# 合并拆分
from .merger import DocumentMerger

# 测量工具
from .measure import MeasurementTools

# 拼写检查
from .spell_check import SpellChecker

# 自动保存
from .autosave import AutoSaver

# 历史记录
from .history import VersionHistory

# 渲染缓存
from .cache import RenderCache

# 脚本/宏
from .scripting import ScriptEngine

__all__ = [
    "Document",
    "Page",
    "ContentItem",
    "TextItem",
    "ImageItem",
    "ShapeItem",
    "FormulaItem",
    "AnnotationItem",
    "FormFieldItem",
    "LinkItem",
    "AddContentCommand",
    "DeleteContentCommand",
    "MoveContentCommand",
    "ResizeContentCommand",
    "EditTextCommand",
    "CommandHistory",
    "TextEditor",
    "ImageEditor",
    "ShapeEditor",
    "FormulaEditor",
    "LayerManager",
    "PDFExporter",
    "PageManager",
    "TextSearcher",
    "AnnotationEngine",
    "FormEditor",
    "SignatureManager",
    "WatermarkEngine",
    "HeaderFooterManager",
    "BookmarkManager",
    "LinkManager",
    "MetadataEditor",
    "SecurityManager",
    "DocumentMerger",
    "MeasurementTools",
    "SpellChecker",
    "AutoSaver",
    "VersionHistory",
    "RenderCache",
    "ScriptEngine",
]