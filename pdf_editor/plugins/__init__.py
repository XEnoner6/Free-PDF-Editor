"""
插件系统包：提供插件基类定义与插件管理器。
允许动态加载和注册外部功能模块，扩展编辑器的能力。
"""

from .base_plugin import BasePlugin
from .plugin_manager import PluginManager

__all__ = ["BasePlugin", "PluginManager"]