"""
核心编辑引擎模块。

提供文档模型、内容项、编辑操作、导出、页面管理、注释、表单、安全、水印等
所有与 UI 无关的核心功能。采用延迟导入，确保任意单模块失败不影响整体。
"""

# 基础模块（无外部依赖，优先加载）
from .document import Document
from .page import Page
from .content_items import (
    ContentItem, TextItem, ImageItem, ShapeItem, FormulaItem,
    AnnotationItem, FormFieldItem,
)
from .operators import CommandHistory
from .text_editor import TextEditor
from .exporter import PDFExporter

# 延迟加载器 —— 避免循环导入和单模块失败阻塞
_lazy = {}

def _lazy_import(module_name, class_name):
    key = f"{module_name}.{class_name}"
    if key not in _lazy:
        import importlib
        mod = importlib.import_module(f".{module_name}", __package__)
        _lazy[key] = getattr(mod, class_name)
    return _lazy[key]

def get_image_editor():
    from .image_editor import ImageEditor; return ImageEditor

def get_shape_editor():
    from .shape_editor import ShapeEditor; return ShapeEditor

def get_formula_editor():
    from .formula_editor import FormulaEditor; return FormulaEditor

def get_layer_manager():
    from .layer_manager import LayerManager; return LayerManager

def get_page_manager():
    from .page_manager import PageManager; return PageManager

def get_text_searcher():
    from .search import TextSearcher; return TextSearcher

def get_annotation_engine():
    from .annotations import AnnotationEngine; return AnnotationEngine

def get_form_editor():
    from .form_editor import FormEditor; return FormEditor

def get_signature_manager():
    from .signature import SignatureManager; return SignatureManager

def get_watermark_engine():
    from .watermark import WatermarkEngine; return WatermarkEngine

def get_header_footer_manager():
    from .header_footer import HeaderFooterManager; return HeaderFooterManager

def get_bookmark_manager():
    from .bookmarks import BookmarkManager; return BookmarkManager

def get_link_manager():
    from .links import LinkManager; return LinkManager

def get_metadata_editor():
    from .metadata import MetadataEditor; return MetadataEditor

def get_security_manager():
    from .security import SecurityManager; return SecurityManager

def get_document_merger():
    from .merger import DocumentMerger; return DocumentMerger

def get_measurement_tools():
    from .measure import MeasurementTools; return MeasurementTools

def get_spell_checker():
    from .spell_checks import SpellChecker; return SpellChecker

def get_auto_saver():
    from .autosave import AutoSaver; return AutoSaver

def get_version_history():
    from .history import VersionHistory; return VersionHistory

def get_render_cache():
    from .cache import RenderCache; return RenderCache

def get_script_engine():
    from .scripting import ScriptEngine; return ScriptEngine

__all__ = [
    "Document", "Page",
    "ContentItem", "TextItem", "ImageItem", "ShapeItem", "FormulaItem",
    "AnnotationItem", "FormFieldItem",
    "CommandHistory", "TextEditor", "PDFExporter",
    "get_image_editor", "get_shape_editor", "get_formula_editor",
    "get_layer_manager", "get_page_manager", "get_text_searcher",
    "get_annotation_engine", "get_form_editor", "get_signature_manager",
    "get_watermark_engine", "get_header_footer_manager",
    "get_bookmark_manager", "get_link_manager", "get_metadata_editor",
    "get_security_manager", "get_document_merger", "get_measurement_tools",
    "get_spell_checker", "get_auto_saver", "get_version_history",
    "get_render_cache", "get_script_engine",
]
