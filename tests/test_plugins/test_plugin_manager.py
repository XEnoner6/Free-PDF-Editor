"""
test_plugin_manager.py - 插件管理器的单元测试。
测试 PluginManager 的插件发现、加载、卸载、批量操作及错误处理。
"""

import os
import sys
import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch

from pdf_editor.plugins.base_plugin import BasePlugin
from pdf_editor.plugins.plugin_manager import PluginManager


# ----------------------------------------------------------------------
# 辅助：创建一个简单的插件类文件
# ----------------------------------------------------------------------
SIMPLE_PLUGIN_CODE = """
from pdf_editor.plugins.base_plugin import BasePlugin

class SimplePlugin(BasePlugin):
    name = "simple_plugin"
    version = "1.0"
    description = "A simple test plugin"

    def activate(self, app=None):
        self._active = True

    def deactivate(self):
        self._active = False
"""

ANOTHER_PLUGIN_CODE = """
from pdf_editor.plugins.base_plugin import BasePlugin

class AnotherPlugin(BasePlugin):
    name = "another_plugin"
    version = "2.0"
    description = "Another test plugin"

    def activate(self, app=None):
        self._active = True

    def deactivate(self):
        self._active = False
"""

BROKEN_PLUGIN_CODE = """
from pdf_editor.plugins.base_plugin import BasePlugin

class BrokenPlugin(BasePlugin):
    name = "broken_plugin"
    version = "0.1"

    def activate(self, app=None):
        raise RuntimeError("Activation failed")

    def deactivate(self):
        pass
"""

ABSTRACT_PLUGIN_CODE = """
from pdf_editor.plugins.base_plugin import BasePlugin
from abc import ABC

class AbstractPlugin(BasePlugin, ABC):
    pass
"""


@pytest.fixture
def plugin_dir(tmp_path):
    """创建一个临时插件目录，包含几个插件模块。"""
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()

    # 简单插件
    (plugins_dir / "simple_plugin.py").write_text(SIMPLE_PLUGIN_CODE, encoding="utf-8")
    # 另一个插件
    (plugins_dir / "another_plugin.py").write_text(ANOTHER_PLUGIN_CODE, encoding="utf-8")
    # 损坏的插件（激活失败）
    (plugins_dir / "broken_plugin.py").write_text(BROKEN_PLUGIN_CODE, encoding="utf-8")
    # 抽象插件（不应被发现）
    (plugins_dir / "abstract_plugin.py").write_text(ABSTRACT_PLUGIN_CODE, encoding="utf-8")
    # 非插件模块（普通 Python 文件，无 BasePlugin 子类）
    (plugins_dir / "not_a_plugin.py").write_text("x = 1", encoding="utf-8")

    return plugins_dir


@pytest.fixture
def manager():
    """返回一个空的 PluginManager 实例。"""
    return PluginManager()


# ======================================================================
# 添加目录测试
# ======================================================================
class TestAddPluginDir:
    def test_add_valid_directory(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        assert plugin_dir in manager._plugin_dirs

    def test_add_duplicate_directory(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        manager.add_plugin_dir(plugin_dir)  # 重复
        assert len(manager._plugin_dirs) == 1

    def test_add_nonexistent_directory(self, manager, tmp_path):
        fake = tmp_path / "nonexistent"
        manager.add_plugin_dir(fake)
        # 实现中如果目录不存在，仅警告但不添加，但仍会添加？其实代码中检查了 directory.exists()
        # 所以不会添加。
        assert fake not in manager._plugin_dirs


# ======================================================================
# 插件发现测试
# ======================================================================
class TestDiscoverPlugins:
    def test_discover_all_valid_plugins(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        classes = manager.discover_plugins()
        # 应该有 simple_plugin, another_plugin, broken_plugin (3个具体类)
        # abstract_plugin 是抽象类，应被排除
        class_names = [cls.name for cls in classes]
        assert "simple_plugin" in class_names
        assert "another_plugin" in class_names
        assert "broken_plugin" in class_names
        assert "abstract_plugin" not in class_names
        assert len(classes) == 3

    def test_discover_empty_directory(self, manager, tmp_path):
        empty_dir = tmp_path / "empty_plugins"
        empty_dir.mkdir()
        manager.add_plugin_dir(empty_dir)
        classes = manager.discover_plugins()
        assert classes == []

    def test_discover_no_dirs(self, manager):
        classes = manager.discover_plugins()
        assert classes == []


# ======================================================================
# 插件加载测试
# ======================================================================
class TestLoadPlugin:
    def test_load_simple_plugin(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        classes = manager.discover_plugins()
        simple_cls = next(cls for cls in classes if cls.name == "simple_plugin")
        plugin = manager.load_plugin(simple_cls)
        assert plugin is not None
        assert plugin.name == "simple_plugin"
        assert plugin in manager.get_loaded_plugins()
        # 插件应已被激活
        assert getattr(plugin, '_active', False) is True

    def test_load_duplicate_name_skipped(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        classes = manager.discover_plugins()
        simple_cls = next(cls for cls in classes if cls.name == "simple_plugin")
        manager.load_plugin(simple_cls)  # 第一次加载
        # 再次加载同名应跳过
        second = manager.load_plugin(simple_cls)
        assert second is None
        assert len(manager.get_loaded_plugins()) == 1

    def test_load_broken_plugin_returns_none(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        classes = manager.discover_plugins()
        broken_cls = next(cls for cls in classes if cls.name == "broken_plugin")
        plugin = manager.load_plugin(broken_cls)
        # 应因激活失败而返回 None，且不加入已加载列表
        assert plugin is None
        assert len(manager.get_loaded_plugins()) == 0


# ======================================================================
# 插件卸载测试
# ======================================================================
class TestUnloadPlugin:
    def test_unload_existing_plugin(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        classes = manager.discover_plugins()
        simple_cls = next(cls for cls in classes if cls.name == "simple_plugin")
        manager.load_plugin(simple_cls)
        success = manager.unload_plugin("simple_plugin")
        assert success is True
        assert len(manager.get_loaded_plugins()) == 0
        # 可以测试 deactivate 是否被调用（通过检查 _active）
        # 由于插件实例已丢弃，无法直接验证，但我们可以通过一个 mock 类来验证

    def test_unload_nonexistent_plugin(self, manager):
        success = manager.unload_plugin("not_loaded")
        assert success is False

    def test_unload_plugin_calls_deactivate(self, manager, plugin_dir):
        """验证卸载时确实调用了 deactivate 方法。"""
        # 创建一个 mock 插件类
        mock_deactivate = MagicMock()
        mock_activate = MagicMock()

        class MockPlugin(BasePlugin):
            name = "mock_plugin"
            version = "1.0"
            def activate(self, app=None):
                mock_activate()
            def deactivate(self):
                mock_deactivate()

        manager.load_plugin(MockPlugin)
        assert mock_activate.call_count == 1
        manager.unload_plugin("mock_plugin")
        assert mock_deactivate.call_count == 1


# ======================================================================
# 批量操作测试
# ======================================================================
class TestLoadAllDiscovered:
    def test_load_all_discovered(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        loaded = manager.load_all_discovered()
        # 应加载 simple 和 another，broken 因激活失败而不会加载
        assert len(loaded) == 2
        names = {p.name for p in loaded}
        assert names == {"simple_plugin", "another_plugin"}

    def test_load_all_discovered_with_app_context(self, manager, plugin_dir):
        """传递 app 上下文到插件。"""
        app = object()
        loaded = manager.load_all_discovered(app=app)
        # 只是验证不报错
        assert len(loaded) >= 2


class TestDeactivateAll:
    def test_deactivate_all(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        loaded = manager.load_all_discovered()
        # 先收集每个插件的 deactivate 是否被调用的记录
        # 我们不能直接用 mock，因为 load_all_discovered 是通过发现加载真实类
        # 所以这里只需要保证 deactivate_all 不报错
        manager.deactivate_all()
        # 已加载插件应仍然存在于 _loaded 中（只是调用了 deactivate 方法）
        assert len(manager.get_loaded_plugins()) == 2


class TestShutdown:
    def test_shutdown_clears_all(self, manager, plugin_dir):
        manager.add_plugin_dir(plugin_dir)
        manager.load_all_discovered()
        manager.shutdown()
        assert manager.get_loaded_plugins() == []