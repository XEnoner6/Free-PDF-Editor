"""
图形用户界面包（PyQt6）

包含主窗口、画布控件、工具栏、属性面板、各种对话框及资源管理。
模块采用延迟加载，避免阻塞。
"""

def get_main_window():
    from .main_window import MainWindow; return MainWindow

def get_canvas_widget():
    from .canvas_widget import CanvasWidget; return CanvasWidget

def get_toolbar():
    from .toolbar import ToolBar; return ToolBar

def get_property_panel():
    from .property_panel import PropertyPanel; return PropertyPanel

__all__ = [
    "get_main_window", "get_canvas_widget", "get_toolbar", "get_property_panel",
]
