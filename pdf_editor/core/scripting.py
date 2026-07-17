"""
自动化脚本引擎：支持宏录制 / 回放、脚本文件保存加载，
以及可选的 JavaScript 代码执行（需额外运行时）。

录制的宏以命令列表的形式存储，回放时通过 CommandHistory 重新执行，
因此所有操作仍然可以撤销。
"""

from __future__ import annotations
import copy
import logging
import pickle
from pathlib import Path
from typing import Any, List, Optional

from .document import Document
from .operators import Command, CommandHistory

logger = logging.getLogger(__name__)


class Script:
    """一个可回放的宏脚本，包含一组命令以及它们的序列化表示。"""

    def __init__(self, name: str = ""):
        self.name = name
        self.commands: List[Command] = []          # 命令对象列表
        self._serialized: Optional[bytes] = None   # 原始序列化数据（用于保存/加载）

    def add_command(self, command: Command) -> None:
        self.commands.append(copy.deepcopy(command))

    def clear(self) -> None:
        self.commands.clear()
        self._serialized = None

    def serialize(self) -> bytes:
        """将脚本序列化为字节流（pickle）。"""
        return pickle.dumps(self.commands)

    @classmethod
    def deserialize(cls, data: bytes, name: str = "") -> "Script":
        """从字节流恢复脚本。"""
        script = cls(name)
        script.commands = pickle.loads(data)
        return script

    def save(self, path: Path) -> None:
        """将脚本保存到文件。"""
        with open(path, "wb") as f:
            pickle.dump(self.commands, f)
        logger.info("脚本已保存到 %s", path)

    @classmethod
    def load(cls, path: Path) -> "Script":
        """从文件加载脚本。"""
        with open(path, "rb") as f:
            commands = pickle.load(f)
        script = cls(name=path.stem)
        script.commands = commands
        return script


class ScriptEngine:
    """
    提供宏录制与回放能力。

    录制过程中，引擎会监听 CommandHistory，每执行一条命令就复制并
    存储到当前脚本中。回放时通过 history.execute 再次执行。
    """

    def __init__(self, document: Document, history: CommandHistory):
        self.document = document
        self.history = history
        self._recording = False
        self._current_script: Optional[Script] = None

    # ------------------------------------------------------------------
    # 录制控制
    # ------------------------------------------------------------------
    def start_recording(self, script_name: str = "macro") -> None:
        """开始录制宏。会持续记录所有通过 history 执行的命令。"""
        if self._recording:
            logger.warning("已在录制中，请先停止当前录制")
            return
        self._current_script = Script(script_name)
        self._recording = True
        # 挂钩到 history：在每次执行命令后保存该命令
        # 由于 history.execute 不接受回调，我们 monkey-patch 或包装它。
        # 简单做法：替换 history.execute 方法，加入录制逻辑。
        self._original_execute = self.history.execute

        def recording_execute(command: Command) -> None:
            self._original_execute(command)
            if self._recording and self._current_script is not None:
                self._current_script.add_command(command)

        self.history.execute = recording_execute  # type: ignore
        logger.info("开始录制宏 '%s'", script_name)

    def stop_recording(self) -> Optional[Script]:
        """停止录制，返回录制的脚本对象。"""
        if not self._recording:
            return None
        self._recording = False
        # 恢复原始 execute 方法
        if hasattr(self, "_original_execute"):
            self.history.execute = self._original_execute  # type: ignore
        script = self._current_script
        self._current_script = None
        logger.info("录制停止，共记录 %d 条命令", len(script.commands) if script else 0)
        return script

    def cancel_recording(self) -> None:
        """取消录制，丢弃当前录制的脚本。"""
        self._recording = False
        if hasattr(self, "_original_execute"):
            self.history.execute = self._original_execute  # type: ignore
        self._current_script = None
        logger.info("已取消录制")

    # ------------------------------------------------------------------
    # 回放
    # ------------------------------------------------------------------
    def play_script(self, script: Script) -> None:
        """
        回放一个脚本：将所有命令通过 history 重新执行。
        由于使用了 history.execute，回放产生的操作可以撤销（作为一组复合操作？）。
        注意：回放不会自动合并为复合命令，每个命令独立可撤销。
        """
        for cmd in script.commands:
            self.history.execute(cmd)
        logger.info("回放脚本 '%s' 完成，共执行 %d 条命令", script.name, len(script.commands))

    def play_file(self, file_path: Path) -> None:
        """从文件加载脚本并回放。"""
        script = Script.load(file_path)
        self.play_script(script)

    # ------------------------------------------------------------------
    # JavaScript 接口（简化占位）
    # ------------------------------------------------------------------
    @staticmethod
    def execute_javascript(code: str) -> Any:
        """
        执行 JavaScript 代码并返回结果。
        需要可选的 JS 运行时支持（如 PyMiniRacer, pythonmonkey）。
        如果未安装，则抛出 NotImplementedError。
        """
        try:
            # 尝试使用 PyMiniRacer
            from py_mini_racer import MiniRacer
            ctx = MiniRacer()
            return ctx.eval(code)
        except ImportError:
            pass
        try:
            # 尝试使用 pythonmonkey
            import pythonmonkey as pm
            return pm.eval(code)
        except ImportError:
            pass
        raise NotImplementedError(
            "需要安装 JS 运行时（pip install py-mini-racer 或 pythonmonkey）"
        )