"""
渲染层模块：将 PDF 页面光栅化、叠加编辑覆盖层、处理选区控制点以及渲染 LaTeX 公式。
"""

from .page_renderer import PageRenderer
from .selection import SelectionManager
from .formula_editor import FormulaRenderer

__all__ = [
    "PageRenderer",
    "SelectionManager",
    "FormulaRenderer",
]