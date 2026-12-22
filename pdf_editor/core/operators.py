"""
编辑操作（命令模式），支持撤销 / 重做。

所有编辑动作都被封装为命令对象，包含执行 (execute) 和撤销 (undo) 逻辑。
CommandHistory 负责维护命令栈，并控制撤销 / 重做流程。
"""

from __future__ import annotations
import logging
from abc import ABC, abstractmethod
from typing import Any, List, Optional, Tuple

from .content_items import ContentItem
from .page import Page
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 命令基类
# ----------------------------------------------------------------------
class Command(ABC):
    """所有编辑命令的抽象基类。"""

    @abstractmethod
    def execute(self) -> None:
        """执行命令（或重新执行）。"""
        ...

    @abstractmethod
    def undo(self) -> None:
        """撤销命令，将文档恢复到执行前的状态。"""
        ...

    def redo(self) -> None:
        """重做命令，默认与 execute 相同。"""
        self.execute()

    @property
    def description(self) -> str:
        return self.__class__.__name__.replace("Command", "")


# ----------------------------------------------------------------------
# 添加内容项
# ----------------------------------------------------------------------
class AddContentCommand(Command):
    """
    向页面添加一个内容项。
    执行时添加，撤销时移除。
    """

    def __init__(self, page: Page, item: ContentItem, index: Optional[int] = None):
        self.page = page
        self.item = item
        self.index = index  # 插入位置，None 表示末尾
        self._added_index: Optional[int] = None  # 记录实际插入的位置

    def execute(self) -> None:
        if self.item in self.page.content_items:
            logger.warning("尝试添加已存在的内容项，跳过")
            return
        self.page.add_item(self.item, self.index)
        # 记录实际插入位置，以便撤销时精确移除（即使列表顺序发生改变）
        self._added_index = self.page.content_items.index(self.item)
        logger.debug(f"添加内容项 {self.item}，索引 {self._added_index}")

    def undo(self) -> None:
        if self.item in self.page.content_items:
            self.page.remove_item(self.item)
            logger.debug(f"撤销添加内容项 {self.item}")


# ----------------------------------------------------------------------
# 删除内容项
# ----------------------------------------------------------------------
class DeleteContentCommand(Command):
    """
    从页面移除一个内容项。
    执行时移除并记录原始索引，撤销时按原索引重新插入。
    """

    def __init__(self, page: Page, item: ContentItem):
        self.page = page
        self.item = item
        self._removed_index: Optional[int] = None

    def execute(self) -> None:
        if self.item not in self.page.content_items:
            raise ValueError("内容项不在当前页面中")
        self._removed_index = self.page.content_items.index(self.item)
        self.page.remove_item(self.item)
        logger.debug(f"删除内容项 {self.item}，原索引 {self._removed_index}")

    def undo(self) -> None:
        self.page.add_item(self.item, self._removed_index)
        logger.debug(f"撤销删除内容项 {self.item}，恢复到索引 {self._removed_index}")


# ----------------------------------------------------------------------
# 移动内容项
# ----------------------------------------------------------------------
class MoveContentCommand(Command):
    """
    移动内容项的位置（改变 rect 的 x/y）。
    支持增量移动（相对位移）或绝对移动。
    """

    def __init__(self, item: ContentItem, delta: Point):
        """
        Args:
            item: 要移动的内容项。
            delta: 移动的位移量 (dx, dy)。
        """
        self.item = item
        self.delta = delta

    def execute(self) -> None:
        old_pos = self.item.position
        new_pos = Point(old_pos.x + self.delta.x, old_pos.y + self.delta.y)
        self.item.position = new_pos
        logger.debug(f"移动内容项 {self.item} 从 {old_pos} 到 {new_pos}")

    def undo(self) -> None:
        old_pos = self.item.position
        new_pos = Point(old_pos.x - self.delta.x, old_pos.y - self.delta.y)
        self.item.position = new_pos
        logger.debug(f"撤销移动内容项 {self.item}，回到 {new_pos}")


# ----------------------------------------------------------------------
# 调整大小
# ----------------------------------------------------------------------
class ResizeContentCommand(Command):
    """
    改变内容项的大小（改变 rect 的 width/height）。
    通常以某个锚点（如左上角）为基准，改变尺寸。
    """

    def __init__(self, item: ContentItem, new_size: Tuple[float, float], 
                 anchor: str = "top-left"):
        """
        Args:
            item: 要调整的内容项。
            new_size: 新的 (width, height)。
            anchor: 锚点，可选 top-left, center, top-right 等。
        """
        self.item = item
        self.new_size = new_size
        self.old_size = item.size
        self.old_rect = item.rect  # 保存完整矩形，用于撤销
        self.anchor = anchor

    def execute(self) -> None:
        self.item.size = self.new_size  # 默认锚点左上角
        # 更复杂的锚点调整可以在此实现
        logger.debug(f"调整大小 {self.item} 从 {self.old_size} 到 {self.new_size}")

    def undo(self) -> None:
        self.item.rect = self.old_rect
        logger.debug(f"撤销调整大小，恢复 {self.old_rect}")


# ----------------------------------------------------------------------
# 编辑文本
# ----------------------------------------------------------------------
class EditTextCommand(Command):
    """修改 TextItem 的文本内容，并保留字体属性等。"""

    def __init__(self, text_item, new_text: str):
        self.text_item = text_item
        self.new_text = new_text
        self.old_text = text_item.text

    def execute(self) -> None:
        self.text_item.text = self.new_text
        logger.debug(f"编辑文本: '{self.old_text}' -> '{self.new_text}'")

    def undo(self) -> None:
        self.text_item.text = self.old_text
        logger.debug(f"撤销文本编辑: 恢复 '{self.old_text}'")


# ----------------------------------------------------------------------
# 改变属性（通用属性修改，如颜色、字体等）
# ----------------------------------------------------------------------
class ChangePropertyCommand(Command):
    """
    修改内容项的任意属性（通过属性名）。
    适用于颜色、字体、线宽等单一属性的变更。
    """

    def __init__(self, item: ContentItem, property_name: str, 
                 old_value: Any, new_value: Any):
        self.item = item
        self.property_name = property_name
        self.old_value = old_value
        self.new_value = new_value

    def execute(self) -> None:
        if hasattr(self.item, self.property_name):
            setattr(self.item, self.property_name, self.new_value)
            logger.debug(f"设置 {self.item}.{self.property_name} = {self.new_value}")
        else:
            raise AttributeError(f"{self.item} 没有属性 {self.property_name}")

    def undo(self) -> None:
        setattr(self.item, self.property_name, self.old_value)
        logger.debug(f"撤销属性变更: {self.property_name} 恢复为 {self.old_value}")


# ----------------------------------------------------------------------
# 复合命令（将多个命令组合为一次原子操作）
# ----------------------------------------------------------------------
class CompositeCommand(Command):
    """组合多个命令，作为一个整体执行/撤销。"""

    def __init__(self, commands: List[Command], description: str = "复合操作"):
        self.commands = commands
        self._description = description

    @property
    def description(self) -> str:
        return self._description

    def execute(self) -> None:
        for cmd in self.commands:
            cmd.execute()

    def undo(self) -> None:
        # 撤销时按相反顺序
        for cmd in reversed(self.commands):
            cmd.undo()


# ----------------------------------------------------------------------
# 命令历史管理
# ----------------------------------------------------------------------
class CommandHistory:
    """
    维护撤销/重做栈。
    支持最大历史记录数限制，以及文档修改标记的管理。
    """

    def __init__(self, max_history: int = 200):
        self._undo_stack: List[Command] = []
        self._redo_stack: List[Command] = []
        self._max_history = max_history
        self._modified_callback = None  # 当历史栈变化时通知外部（如更新保存状态）
        self._group: Optional[List[Command]] = None   # 正在收集的一组命令（见 begin_group）
        self._group_depth = 0

    def begin_group(self) -> None:
        """开始一组操作：从现在到 end_group 之间执行的命令合成一步，撤销一次全部还原。
        （例如给每一页都加水印：不应该要按几百次撤销。）可以嵌套。"""
        self._group_depth += 1
        if self._group_depth == 1:
            self._group = []

    def end_group(self, description: str = "复合操作") -> int:
        """结束一组操作，返回这一组里有几个命令。"""
        if self._group_depth == 0:
            return 0
        self._group_depth -= 1
        if self._group_depth > 0:
            return len(self._group or [])
        commands, self._group = self._group or [], None
        if not commands:
            return 0
        command = commands[0] if len(commands) == 1 else CompositeCommand(commands, description)
        self._push(command)
        return len(commands)

    def _push(self, command: Command) -> None:
        self._undo_stack.append(command)
        if len(self._undo_stack) > self._max_history:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._on_changed()

    def execute(self, command: Command) -> None:
        """执行一个命令，并将其推入撤销栈，清空重做栈。"""
        if self._group is not None:
            command.execute()
            self._group.append(command)
            return
        command.execute()
        self._undo_stack.append(command)
        # 限制撤销栈大小
        if len(self._undo_stack) > self._max_history:
            self._undo_stack.pop(0)  # 移除最旧的命令
        self._redo_stack.clear()
        self._on_changed()
        logger.debug(f"执行命令: {command.description}，撤销栈大小: {len(self._undo_stack)}")

    def undo(self) -> bool:
        """撤销上一个命令，返回是否成功。"""
        if not self._undo_stack:
            logger.debug("没有可撤销的操作")
            return False
        command = self._undo_stack.pop()
        try:
            command.undo()
        except Exception as e:
            logger.error(f"撤销失败: {command.description}, 错误: {e}")
            # 恢复命令到栈并重抛
            self._undo_stack.append(command)
            raise
        self._redo_stack.append(command)
        self._on_changed()
        logger.debug(f"撤销: {command.description}，撤销栈: {len(self._undo_stack)}，重做栈: {len(self._redo_stack)}")
        return True

    def redo(self) -> bool:
        """重做上一个被撤销的命令，返回是否成功。"""
        if not self._redo_stack:
            logger.debug("没有可重做的操作")
            return False
        command = self._redo_stack.pop()
        try:
            command.redo()
        except Exception as e:
            logger.error(f"重做失败: {command.description}, 错误: {e}")
            self._redo_stack.append(command)
            raise
        self._undo_stack.append(command)
        self._on_changed()
        logger.debug(f"重做: {command.description}")
        return True

    def clear(self) -> None:
        """清空所有历史记录。"""
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._on_changed()

    def set_modified_callback(self, callback) -> None:
        """设置历史变化时的回调函数，例如用于更新 UI 的撤销/重做按钮状态。"""
        self._modified_callback = callback

    def _on_changed(self) -> None:
        if self._modified_callback:
            self._modified_callback()

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    def __repr__(self) -> str:
        return f"<CommandHistory undo={len(self._undo_stack)} redo={len(self._redo_stack)}>"

# ----------------------------------------------------------------------
# 位置 / 大小 / 旋转（拖拽结束时一次性记录，支持多选）
# ----------------------------------------------------------------------
class SetGeometryCommand(Command):
    """把一个或多个内容项的 rect 与 rotation 设为新值，可撤销。"""

    def __init__(self, changes, description: str = "移动"):
        """
        Args:
            changes: [(item, old_rect, new_rect, old_rotation, new_rotation), ...]
        """
        self.changes = list(changes)
        self._description = description

    @property
    def description(self) -> str:
        return self._description

    def execute(self) -> None:
        for item, _old_rect, new_rect, _old_rot, new_rot in self.changes:
            item.rect = new_rect
            item.rotation = new_rot

    def undo(self) -> None:
        for item, old_rect, _new_rect, old_rot, _new_rot in self.changes:
            item.rect = old_rect
            item.rotation = old_rot
