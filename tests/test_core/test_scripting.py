"""
test_scripting.py - 脚本/宏录制与回放模块的单元测试。
测试 Script 类的序列化、录制、停止、回放、取消录制以及文件保存/加载。
"""

import pytest
import pickle
from pathlib import Path
from pdf_editor.core.scripting import ScriptEngine, Script
from pdf_editor.core.document import Document
from pdf_editor.core.page import Page
from pdf_editor.core.content_items import TextItem
from pdf_editor.core.operators import (
    CommandHistory,
    AddContentCommand,
    EditTextCommand,
    MoveContentCommand,
)
from pdf_editor.utils.geometry import Rect, Point


@pytest.fixture
def script() -> Script:
    """返回一个空的脚本对象。"""
    return Script("TestScript")


@pytest.fixture
def engine(empty_document, history):
    """返回一个绑定空文档和历史的 ScriptEngine。"""
    return ScriptEngine(empty_document, history)


# ======================================================================
# Script 基本功能测试
# ======================================================================
class TestScript:
    def test_initial_empty(self, script):
        assert script.name == "TestScript"
        assert len(script.commands) == 0

    def test_add_command(self, script):
        page = Page()
        item = TextItem(text="test")
        cmd = AddContentCommand(page, item)
        script.add_command(cmd)
        assert len(script.commands) == 1
        # 确保是深拷贝，修改原始命令不影响脚本中的命令
        assert script.commands[0].item.text == "test"
        # 修改原始 item 文本，脚本中的应不变
        item.text = "changed"
        assert script.commands[0].item.text == "test"

    def test_clear(self, script):
        cmd = AddContentCommand(Page(), TextItem())
        script.add_command(cmd)
        script.clear()
        assert len(script.commands) == 0

    def test_serialize_deserialize(self, script):
        page = Page()
        item = TextItem(text="hello")
        cmd = AddContentCommand(page, item)
        script.add_command(cmd)
        data = script.serialize()
        restored = Script.deserialize(data, "Restored")
        assert restored.name == "Restored"
        assert len(restored.commands) == 1
        # 检查恢复的命令能正常执行
        restored.commands[0].execute()
        assert item in page.content_items

    def test_save_and_load(self, script, tmp_path):
        page = Page()
        item = TextItem(text="saved")
        cmd = AddContentCommand(page, item)
        script.add_command(cmd)
        file_path = tmp_path / "test_script.pkl"
        script.save(file_path)
        assert file_path.exists()
        loaded = Script.load(file_path)
        assert loaded.name == "test_script"  # stem of the path
        assert len(loaded.commands) == 1
        loaded.commands[0].execute()
        assert item in page.content_items


# ======================================================================
# 录制与回放测试
# ======================================================================
class TestRecording:
    def test_recording_not_active_initially(self, engine):
        """初始状态下录制未激活。"""
        assert engine._recording is False

    def test_start_recording(self, engine):
        engine.start_recording("macro1")
        assert engine._recording is True
        assert engine._current_script is not None
        assert engine._current_script.name == "macro1"

    def test_start_recording_already_recording(self, engine):
        """重复开始录制应被忽略并记录警告（无异常）。"""
        engine.start_recording("first")
        engine.start_recording("second")  # 应忽略，仍在录制第一个
        # 可以验证 current_script 仍是第一个
        assert engine._current_script.name == "first"

    def test_stop_recording_returns_script(self, engine, history, empty_document):
        """停止录制应返回包含录制命令的脚本，且录制标志为 False。"""
        engine.start_recording("test")
        # 执行一些命令（通过 history，因为录制挂钩在 history.execute 上）
        page = empty_document.pages[0]
        item = TextItem(text="recorded")
        cmd = AddContentCommand(page, item)
        history.execute(cmd)
        # 录制到一条命令
        script = engine.stop_recording()
        assert engine._recording is False
        assert script is not None
        assert len(script.commands) == 1

    def test_stop_recording_restores_original_execute(self, engine, history):
        """停止录制后应恢复 history 原始的 execute 方法。"""
        original_execute = history.execute
        engine.start_recording("test")
        # 此时 history.execute 已被替换
        assert history.execute != original_execute
        engine.stop_recording()
        assert history.execute == original_execute

    def test_cancel_recording(self, engine, history):
        """取消录制：录制标志置 False，history.execute 恢复，无脚本返回。"""
        original = history.execute
        engine.start_recording("cancel_me")
        # 执行命令但不关心
        engine.cancel_recording()
        assert engine._recording is False
        assert history.execute == original
        # 尝试停止录制（应返回 None 因为已取消）
        result = engine.stop_recording()
        assert result is None


class TestPlayback:
    def test_play_script_executes_commands(self, engine, history, empty_document):
        """回放脚本应执行其中的命令，且影响文档。"""
        page = empty_document.pages[0]
        # 手动创建脚本
        script = Script("play")
        item = TextItem(text="before")
        cmd = AddContentCommand(page, item)
        script.add_command(cmd)
        edit_cmd = EditTextCommand(item, "after")
        script.add_command(edit_cmd)

        # 确保页面起初没有该项（直接添加则要清除默认内容）
        page.clear_items()
        engine.play_script(script)

        assert len(page.content_items) == 1
        assert page.content_items[0].text == "after"

    def test_play_script_with_multiple_commands(self, engine, history, empty_document):
        """回放包含移动和添加的复合脚本。"""
        page = empty_document.pages[0]
        page.clear_items()
        item = TextItem(text="move_me", rect=Rect(0, 0, 100, 20))
        add_cmd = AddContentCommand(page, item)
        move_cmd = MoveContentCommand(item, Point(10, 10))
        script = Script("composite")
        script.add_command(add_cmd)
        script.add_command(move_cmd)
        engine.play_script(script)
        assert item in page.content_items
        assert item.position == Point(10, 10)

    def test_play_script_undoable(self, engine, history, empty_document):
        """回放产生的操作应可以通过 history 撤销（因为是通过 history.execute 执行）。"""
        page = empty_document.pages[0]
        page.clear_items()
        script = Script("undo_test")
        item = TextItem(text="undo")
        cmd = AddContentCommand(page, item)
        script.add_command(cmd)
        engine.play_script(script)
        assert len(page.content_items) == 1
        # 撤销
        history.undo()
        assert len(page.content_items) == 0

    def test_play_file(self, engine, history, empty_document, tmp_path):
        """保存脚本到文件，然后回放文件。"""
        page = empty_document.pages[0]
        page.clear_items()
        script = Script("file_test")
        item = TextItem(text="from_file")
        cmd = AddContentCommand(page, item)
        script.add_command(cmd)
        file_path = tmp_path / "script.pkl"
        script.save(file_path)

        # 清空页面以验证回放效果
        page.clear_items()
        engine.play_file(file_path)
        assert len(page.content_items) == 1
        assert page.content_items[0].text == "from_file"

    def test_play_empty_script(self, engine, history):
        """回放空脚本不应出错，也不应改变文档状态。"""
        script = Script("empty")
        page_count_before = len(engine.document.pages)
        engine.play_script(script)
        assert len(engine.document.pages) == page_count_before


class TestJavaScriptExecution:
    def test_execute_javascript_not_available(self):
        """如果没有 JS 运行时，应抛出 NotImplementedError。"""
        # 确保环境没有可用的 JS 运行时（我们假设测试环境没有安装）
        with pytest.raises(NotImplementedError):
            ScriptEngine.execute_javascript("1+1")