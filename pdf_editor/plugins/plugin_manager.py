"""
插件管理器：负责插件发现、动态加载、激活与停用。
支持扫描指定目录下的 Python 模块，自动查找 BasePlugin 的子类，
实例化并管理其生命周期。
"""

import importlib
import inspect
import logging
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Type

from .base_plugin import BasePlugin

logger = logging.getLogger(__name__)


class PluginManager:
    """
    插件管理器，维护已加载的插件实例并提供激活/停用控制。

    Args:
        plugin_dirs: 要扫描的目录路径列表，若为空则使用默认目录。
    """

    def __init__(self, plugin_dirs: Optional[List[Path]] = None):
        self._plugin_dirs: List[Path] = plugin_dirs or []
        self._loaded: Dict[str, BasePlugin] = {}  # name -> instance

    # ------------------------------------------------------------------
    # 目录管理
    # ------------------------------------------------------------------
    def add_plugin_dir(self, directory: Path) -> None:
        """添加一个插件搜索目录。"""
        if directory.exists() and directory not in self._plugin_dirs:
            self._plugin_dirs.append(directory)
            logger.debug("添加插件目录: %s", directory)
        else:
            logger.warning("插件目录无效或已存在: %s", directory)

    def remove_plugin_dir(self, directory: Path) -> None:
        """移除一个插件搜索目录。"""
        if directory in self._plugin_dirs:
            self._plugin_dirs.remove(directory)
            logger.debug("移除插件目录: %s", directory)

    # ------------------------------------------------------------------
    # 发现插件
    # ------------------------------------------------------------------
    def discover_plugins(self) -> List[Type[BasePlugin]]:
        """
        扫描所有已添加的目录，查找所有 BasePlugin 的子类（非抽象）。
        注意：发现过程不会加载或激活插件，仅返回类列表。
        Returns:
            发现的插件类列表。
        """
        found_classes: List[Type[BasePlugin]] = []
        for directory in self._plugin_dirs:
            if not directory.exists():
                logger.warning("插件目录不存在: %s", directory)
                continue
            sys.path.insert(0, str(directory.parent))  # 保证可以相对导入
            try:
                for file_path in directory.glob("*.py"):
                    # 跳过 __init__.py 和以 _ 开头的内部模块
                    if file_path.name.startswith("_") or file_path.stem == "__init__":
                        continue
                    module_name = file_path.stem
                    try:
                        spec = importlib.util.spec_from_file_location(
                            module_name, file_path
                        )
                        if spec is None or spec.loader is None:
                            continue
                        module = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(module)
                    except Exception as e:
                        logger.error("无法加载插件模块 %s: %s", file_path, e)
                        continue

                    # 在模块中寻找 BasePlugin 子类
                    for name, obj in inspect.getmembers(module, inspect.isclass):
                        if (
                            issubclass(obj, BasePlugin)
                            and obj is not BasePlugin
                            and not inspect.isabstract(obj)
                        ):
                            found_classes.append(obj)
                            logger.info("发现插件类: %s (%s)", obj.name, file_path)
            finally:
                if str(directory.parent) in sys.path:
                    sys.path.remove(str(directory.parent))
        return found_classes

    # ------------------------------------------------------------------
    # 加载与注册
    # ------------------------------------------------------------------
    def load_plugin(self, plugin_class: Type[BasePlugin], app=None) -> Optional[BasePlugin]:
        """
        实例化并加载一个插件。如果已加载同名插件，则跳过。

        Args:
            plugin_class: 要加载的插件类。
            app: 传递给 activate 的应用上下文。

        Returns:
            成功加载的插件实例，若失败返回 None。
        """
        # 临时实例化以获取名称
        try:
            temp = plugin_class()
        except Exception as e:
            logger.error("无法实例化插件 %s: %s", plugin_class, e)
            return None

        if temp.name in self._loaded:
            logger.warning("插件 '%s' 已经加载，跳过", temp.name)
            return None

        try:
            plugin = plugin_class()
            plugin.activate(app)
            self._loaded[plugin.name] = plugin
            logger.info("插件 '%s' 已加载并激活", plugin.name)
            return plugin
        except Exception as e:
            logger.exception("加载插件 %s 时出错: %s", plugin_class, e)
            return None

    def unload_plugin(self, name: str) -> bool:
        """
        停用并卸载指定名称的插件。

        Args:
            name: 插件名称。

        Returns:
            是否成功卸载。
        """
        if name not in self._loaded:
            logger.warning("未找到已加载的插件: %s", name)
            return False
        plugin = self._loaded.pop(name)
        try:
            plugin.deactivate()
            logger.info("插件 '%s' 已停用并卸载", name)
        except Exception as e:
            logger.error("停用插件 '%s' 时出错: %s", name, e)
        return True

    def get_plugin(self, name: str) -> Optional[BasePlugin]:
        """根据名称获取已加载的插件实例。"""
        return self._loaded.get(name)

    def get_loaded_plugins(self) -> List[BasePlugin]:
        """返回所有已加载插件实例的列表。"""
        return list(self._loaded.values())

    # ------------------------------------------------------------------
    # 批量操作
    # ------------------------------------------------------------------
    def load_all_discovered(self, app=None) -> List[BasePlugin]:
        """
        发现并加载所有在指定目录中找到的插件。

        Returns:
            成功加载的插件实例列表。
        """
        classes = self.discover_plugins()
        loaded = []
        for cls in classes:
            plugin = self.load_plugin(cls, app)
            if plugin:
                loaded.append(plugin)
        return loaded

    def activate_all(self) -> None:
        """激活所有已加载但可能未激活的插件（通常已激活）。"""
        for plugin in self._loaded.values():
            try:
                # 每个插件在加载时已调用 activate，这里可做容错
                if not hasattr(plugin, '_active') or not plugin._active:
                    plugin.activate()
            except Exception as e:
                logger.error("激活插件 '%s' 时出错: %s", plugin.name, e)

    def deactivate_all(self) -> None:
        """停用所有已加载插件。"""
        for plugin in list(self._loaded.values()):
            try:
                plugin.deactivate()
            except Exception as e:
                logger.error("停用插件 '%s' 时出错: %s", plugin.name, e)

    # ------------------------------------------------------------------
    # 工具
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        """关闭管理器，停用并卸载所有插件。"""
        self.deactivate_all()
        self._loaded.clear()
        logger.info("插件管理器已关闭")