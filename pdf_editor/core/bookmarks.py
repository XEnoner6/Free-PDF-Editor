"""
书签（大纲）管理：支持添加、删除、重命名、移动和设置书签目标页面。
书签以树形结构存储，所有修改通过命令模式记录到 CommandHistory，支持撤销/重做。
"""

from __future__ import annotations
import logging
from dataclasses import dataclass, field
from typing import List, Optional, Any, Union

from .operators import Command, CommandHistory

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 书签节点数据类
# ----------------------------------------------------------------------
@dataclass
class BookmarkNode:
    """表示书签大纲的一个节点。"""
    title: str                         # 书签标题
    page_index: int = 0                # 目标页面索引（0 起始）
    dest_params: Optional[dict] = None # 目标参数，如 {'top': 0, 'zoom': 1.0}，由渲染器解释
    children: List['BookmarkNode'] = field(default_factory=list)
    expanded: bool = True              # 是否展开

    def add_child(self, child: 'BookmarkNode', index: Optional[int] = None) -> None:
        if index is None:
            self.children.append(child)
        else:
            self.children.insert(index, child)

    def remove_child(self, child: 'BookmarkNode') -> None:
        if child in self.children:
            self.children.remove(child)

    def to_dict(self) -> dict:
        """序列化为字典，便于持久化。"""
        return {
            "title": self.title,
            "page_index": self.page_index,
            "dest_params": self.dest_params,
            "expanded": self.expanded,
            "children": [c.to_dict() for c in self.children],
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'BookmarkNode':
        node = cls(
            title=data.get("title", ""),
            page_index=data.get("page_index", 0),
            dest_params=data.get("dest_params"),
            expanded=data.get("expanded", True),
        )
        node.children = [cls.from_dict(c) for c in data.get("children", [])]
        return node


# ----------------------------------------------------------------------
# 书签操作命令
# ----------------------------------------------------------------------
class AddBookmarkCommand(Command):
    """添加书签节点。"""
    def __init__(self, parent: Optional[BookmarkNode], root_list: List[BookmarkNode],
                 new_node: BookmarkNode, index: Optional[int] = None):
        self.parent = parent
        self.root_list = root_list
        self.new_node = new_node
        self.index = index

    def execute(self) -> None:
        if self.parent is None:
            # 添加到根级别
            if self.index is None:
                self.root_list.append(self.new_node)
            else:
                self.root_list.insert(self.index, self.new_node)
        else:
            self.parent.add_child(self.new_node, self.index)

    def undo(self) -> None:
        if self.parent is None:
            if self.new_node in self.root_list:
                self.root_list.remove(self.new_node)
        else:
            self.parent.remove_child(self.new_node)


class DeleteBookmarkCommand(Command):
    """删除书签节点（包括其子树）。"""
    def __init__(self, parent: Optional[BookmarkNode], root_list: List[BookmarkNode],
                 node: BookmarkNode):
        self.parent = parent
        self.root_list = root_list
        self.node = node
        # 保存完整的子树和索引以便撤销
        self._removed_node: Optional[BookmarkNode] = None
        self._old_index: Optional[int] = None

    def execute(self) -> None:
        if self.parent is None:
            if self.node in self.root_list:
                self._old_index = self.root_list.index(self.node)
                self.root_list.remove(self.node)
        else:
            if self.node in self.parent.children:
                self._old_index = self.parent.children.index(self.node)
                self.parent.remove_child(self.node)
        self._removed_node = self.node

    def undo(self) -> None:
        if self._removed_node is None:
            return
        if self.parent is None:
            if self._old_index is not None:
                self.root_list.insert(self._old_index, self._removed_node)
            else:
                self.root_list.append(self._removed_node)
        else:
            if self._old_index is not None:
                self.parent.add_child(self._removed_node, self._old_index)
            else:
                self.parent.add_child(self._removed_node)


class RenameBookmarkCommand(Command):
    """重命名书签。"""
    def __init__(self, node: BookmarkNode, new_title: str):
        self.node = node
        self.new_title = new_title
        self.old_title = node.title

    def execute(self) -> None:
        self.node.title = self.new_title

    def undo(self) -> None:
        self.node.title = self.old_title


class SetBookmarkDestinationCommand(Command):
    """修改书签的目标页面及参数。"""
    def __init__(self, node: BookmarkNode, page_index: int, dest_params: Optional[dict] = None):
        self.node = node
        self.new_page = page_index
        self.new_params = dest_params
        self.old_page = node.page_index
        self.old_params = node.dest_params

    def execute(self) -> None:
        self.node.page_index = self.new_page
        self.node.dest_params = self.new_params

    def undo(self) -> None:
        self.node.page_index = self.old_page
        self.node.dest_params = self.old_params


class MoveBookmarkCommand(Command):
    """移动书签节点到新的父节点和位置。"""
    def __init__(self, node: BookmarkNode,
                 old_parent: Optional[BookmarkNode], old_root: List[BookmarkNode],
                 new_parent: Optional[BookmarkNode], new_root: List[BookmarkNode],
                 new_index: Optional[int]):
        self.node = node
        self.old_parent = old_parent
        self.old_root = old_root
        self.new_parent = new_parent
        self.new_root = new_root
        self.new_index = new_index
        # 保存旧位置以便撤销
        self._old_index: Optional[int] = None

    def execute(self) -> None:
        # 先从旧位置移除
        if self.old_parent is None:
            if self.node in self.old_root:
                self._old_index = self.old_root.index(self.node)
                self.old_root.remove(self.node)
        else:
            if self.node in self.old_parent.children:
                self._old_index = self.old_parent.children.index(self.node)
                self.old_parent.remove_child(self.node)

        # 添加到新位置
        if self.new_parent is None:
            if self.new_index is None:
                self.new_root.append(self.node)
            else:
                self.new_root.insert(self.new_index, self.node)
        else:
            self.new_parent.add_child(self.node, self.new_index)

    def undo(self) -> None:
        # 从新位置移除
        if self.new_parent is None:
            if self.node in self.new_root:
                self.new_root.remove(self.node)
        else:
            self.new_parent.remove_child(self.node)

        # 恢复到旧位置
        if self.old_parent is None:
            if self._old_index is not None and self._old_index < len(self.old_root):
                self.old_root.insert(self._old_index, self.node)
            else:
                self.old_root.append(self.node)
        else:
            if self._old_index is not None:
                self.old_parent.add_child(self.node, self._old_index)
            else:
                self.old_parent.add_child(self.node)


# ----------------------------------------------------------------------
# 书签管理器
# ----------------------------------------------------------------------
class BookmarkManager:
    """
    管理文档的书签（大纲）树。
    树根是一个列表，因为 PDF 大纲可能有多棵顶级树。
    """

    def __init__(self, document, history: CommandHistory):
        self.document = document
        self.history = history
        self.bookmarks: List[BookmarkNode] = []  # 根级书签列表

    # ------------------------------------------------------------------
    # 添加书签
    # ------------------------------------------------------------------
    def add_bookmark(self, title: str, page_index: int = 0,
                     parent: Optional[BookmarkNode] = None,
                     index: Optional[int] = None,
                     dest_params: Optional[dict] = None) -> BookmarkNode:
        """添加一个书签，返回创建的节点。"""
        if page_index < 0 or page_index >= len(self.document.pages):
            raise IndexError(f"页面索引 {page_index} 超出范围")

        new_node = BookmarkNode(title=title, page_index=page_index, dest_params=dest_params)
        cmd = AddBookmarkCommand(parent, self.bookmarks, new_node, index)
        self.history.execute(cmd)
        logger.info(f"添加书签 '{title}' -> 页面 {page_index}")
        return new_node

    # ------------------------------------------------------------------
    # 删除书签
    # ------------------------------------------------------------------
    def delete_bookmark(self, node: BookmarkNode) -> None:
        """删除一个书签（及其子树）。"""
        parent = self._find_parent(node)
        root_list = self.bookmarks if parent is None else None  # parent 为 None 时使用根列表
        cmd = DeleteBookmarkCommand(parent, self.bookmarks, node)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 重命名
    # ------------------------------------------------------------------
    def rename_bookmark(self, node: BookmarkNode, new_title: str) -> None:
        cmd = RenameBookmarkCommand(node, new_title)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 设置目标
    # ------------------------------------------------------------------
    def set_destination(self, node: BookmarkNode, page_index: int,
                        dest_params: Optional[dict] = None) -> None:
        if page_index < 0 or page_index >= len(self.document.pages):
            raise IndexError(f"页面索引 {page_index} 超出范围")
        cmd = SetBookmarkDestinationCommand(node, page_index, dest_params)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 移动书签（改变层级/顺序）
    # ------------------------------------------------------------------
    def move_bookmark(self, node: BookmarkNode,
                      new_parent: Optional[BookmarkNode] = None,
                      new_index: Optional[int] = None) -> None:
        old_parent = self._find_parent(node)
        # 确定 root 列表：如果新父节点为 None，目标根列表就是 self.bookmarks；否则是新父节点的 children
        new_root = self.bookmarks if new_parent is None else new_parent.children
        old_root = self.bookmarks if old_parent is None else old_parent.children
        cmd = MoveBookmarkCommand(node, old_parent, old_root, new_parent, new_root, new_index)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_bookmarks(self) -> List[BookmarkNode]:
        """返回根级书签列表（树结构）。"""
        return self.bookmarks

    def find_node_by_title(self, title: str) -> Optional[BookmarkNode]:
        """在树中搜索第一个标题匹配的节点（广度优先）。"""
        def search(nodes: List[BookmarkNode]) -> Optional[BookmarkNode]:
            for n in nodes:
                if n.title == title:
                    return n
                found = search(n.children)
                if found:
                    return found
            return None
        return search(self.bookmarks)

    # ------------------------------------------------------------------
    # 序列化（用于保存/加载项目文件）
    # ------------------------------------------------------------------
    def to_list(self) -> List[dict]:
        return [b.to_dict() for b in self.bookmarks]

    def load_from_list(self, data: List[dict]) -> None:
        self.bookmarks = [BookmarkNode.from_dict(d) for d in data]

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------
    def _find_parent(self, node: BookmarkNode) -> Optional[BookmarkNode]:
        """查找一个节点的父节点，若为根级节点则返回 None。"""
        def search_parent(nodes: List[BookmarkNode], parent: Optional[BookmarkNode] = None) -> Optional[BookmarkNode]:
            for n in nodes:
                if n is node:
                    return parent
                found = search_parent(n.children, n)
                if found is not None:
                    return found
            return None
        return search_parent(self.bookmarks)