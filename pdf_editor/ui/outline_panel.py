"""
书签（目录）面板：和“页面”缩略图并列放在左侧边栏，可以在两者之间切换。

- 单击书签跳到对应页面
- 双击或按 F2 重命名，按 Delete 删除
- 工具栏 / 右键菜单：添加书签、添加子书签、删除、上移、下移、升级、降级、全部展开 / 折叠
- 拖动书签可以调整顺序和层级
- 所有修改都通过 BookmarkManager 的命令执行，可以撤销 / 重做

书签和它指向的页面对象绑定（见 core/outline_io.py），页面被移动、删除后，
面板显示的页码和保存时写入的页码都会跟着变。
"""

from __future__ import annotations

import logging
from functools import partial
from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import Qt, QEvent, QSize, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView, QDockWidget, QHeaderView, QLabel, QMenu, QTabWidget,
    QToolBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..core.bookmarks import BookmarkManager, BookmarkNode
from ..core.content_items import TextItem
from ..core.outline_io import (
    KIND_GOTO, KIND_URI, RetargetBookmarkCommand, anchor_node, anchor_tree,
    export_outline, load_outline, outline_is_stale, page_position_map,
    reset_anchors, resolve_page_index,
)
from .ribbon import load_icon

logger = logging.getLogger(__name__)

_NODE_ROLE = Qt.ItemDataRole.UserRole
_MAX_TITLE = 40


# ----------------------------------------------------------------------
# 默认书签标题
# ----------------------------------------------------------------------
def default_bookmark_title(document, index: int) -> str:
    """当前页的第一行文字；取不到时用“第N页”。"""
    fallback = f"第{index + 1}页"
    try:
        page = document.pages[index]
    except (AttributeError, IndexError, TypeError):
        return fallback

    def clean(text) -> str:
        s = " ".join(str(text or "").split())
        if not s or s.isdigit():
            return ""
        return s[:_MAX_TITLE]

    fp = getattr(page, "_fitz_page", None)
    if fp is not None:
        try:
            for line in fp.get_text("text", sort=True).splitlines():
                s = clean(line)
                if s:
                    return s
        except Exception:
            logger.debug("读取页面文字失败", exc_info=True)

    texts = []
    for item in getattr(page, "content_items", []) or []:
        if isinstance(item, TextItem) and clean(item.text):
            rect = getattr(item, "rect", None)
            key = (getattr(rect, "y", 0.0), getattr(rect, "x", 0.0))
            texts.append((key, item.text))
    if texts:
        texts.sort(key=lambda t: t[0])
        first = clean(str(texts[0][1]).splitlines()[0] if str(texts[0][1]).strip() else "")
        if first:
            return first
    return fallback


# ----------------------------------------------------------------------
# 树控件：拖放、Delete、F2
# ----------------------------------------------------------------------
class _OutlineTree(QTreeWidget):
    """拖放时不让 Qt 自己挪动条目，而是通知面板用可撤销命令移动书签。"""

    # 被拖动的条目、目标条目（可能为 None）、位置："above" / "below" / "on" / "end"
    item_dropped = pyqtSignal(object, object, str)
    delete_pressed = pyqtSignal()
    rename_pressed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(True)

    def event(self, e):
        # 树有焦点时，Delete / F2 交给树自己处理，不触发主窗口的同键快捷键
        if (e.type() == QEvent.Type.ShortcutOverride
                and e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_F2)
                and e.modifiers() == Qt.KeyboardModifier.NoModifier
                and self.state() != QAbstractItemView.State.EditingState):
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if self.state() != QAbstractItemView.State.EditingState:
            if e.key() == Qt.Key.Key_Delete and e.modifiers() == Qt.KeyboardModifier.NoModifier:
                self.delete_pressed.emit()
                return
            if e.key() == Qt.Key.Key_F2:
                self.rename_pressed.emit()
                return
        super().keyPressEvent(e)

    def dropEvent(self, event):
        src = self.currentItem()
        target = self.itemAt(event.position().toPoint())
        ind = self.dropIndicatorPosition()
        P = QAbstractItemView.DropIndicatorPosition
        if target is None or ind == P.OnViewport:
            where = "end"
            target = None
        elif ind == P.AboveItem:
            where = "above"
        elif ind == P.BelowItem:
            where = "below"
        else:
            where = "on"
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()
        self.setState(QAbstractItemView.State.NoState)
        self.viewport().update()
        if src is not None:
            self.item_dropped.emit(src, target, where)


# ----------------------------------------------------------------------
# 书签面板
# ----------------------------------------------------------------------
class OutlinePanel(QWidget):
    """书签（目录）面板。"""

    # 请求跳转到某页（0 起）
    page_selected = pyqtSignal(int)

    def __init__(self, main_window=None, parent=None):
        super().__init__(parent if parent is not None else main_window)
        self._mw = main_window
        self._document = None
        self._manager: Optional[BookmarkManager] = None
        self._nodes: Dict[int, BookmarkNode] = {}
        self._items: Dict[int, QTreeWidgetItem] = {}
        self._updating = False
        self._signature = None
        self._current_page = 0
        self.dock: Optional[QDockWidget] = None

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(0)
        self._refresh_timer.timeout.connect(self.refresh)

        self._create_actions()
        self._init_ui()
        self._update_actions()

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _act(self, text: str, icon: Optional[str], slot, tip: str = "") -> QAction:
        act = QAction(text, self)
        if icon:
            act.setIcon(load_icon(icon))
        act.setToolTip(tip or text)
        act.triggered.connect(lambda _checked=False: slot())
        return act

    def _create_actions(self):
        self.add_action = self._act("添加书签", "bookmark_add", self.add_bookmark,
                                    "为当前页添加书签")
        self.add_child_action = self._act("添加子书签", "bookmark_add_child",
                                          lambda: self.add_bookmark(as_child=True),
                                          "在所选书签下为当前页添加子书签")
        self.delete_action = self._act("删除", "delete", self.delete_selected, "删除所选书签（Delete）")
        self.rename_action = self._act("重命名", None, self.rename_selected)
        self.rename_action.setShortcut(QKeySequence(Qt.Key.Key_F2))
        self.rename_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        self.goto_action = self._act("跳转到此页", None, self._jump_selected)
        self.retarget_action = self._act("将目标设为当前页", None, self.retarget_selected,
                                         "让所选书签指向当前显示的页面")
        self.up_action = self._act("上移", "outline_up", lambda: self.move_selected(-1))
        self.down_action = self._act("下移", "outline_down", lambda: self.move_selected(1))
        self.promote_action = self._act("升级", "outline_promote", self.promote_selected,
                                        "升一级（移到上一级目录下）")
        self.demote_action = self._act("降级", "outline_demote", self.demote_selected,
                                       "降一级（成为上一个书签的子书签）")
        self.expand_all_action = self._act("全部展开", "outline_expand", self.expand_all)
        self.collapse_all_action = self._act("全部折叠", "outline_collapse", self.collapse_all)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QToolBar(self)
        bar.setIconSize(QSize(16, 16))
        bar.setMovable(False)
        bar.setStyleSheet(
            "QToolBar{background:#f3f3f3;border:none;border-bottom:1px solid #e0e0e0;"
            "padding:2px;spacing:1px;}"
            "QToolButton{padding:2px;border:1px solid transparent;border-radius:3px;}"
            "QToolButton:hover{background:#e4ecf7;border-color:#c5d6ee;}"
            "QToolButton:disabled{background:transparent;}"
        )
        for act in (self.add_action, self.add_child_action, self.delete_action):
            bar.addAction(act)
        bar.addSeparator()
        for act in (self.up_action, self.down_action, self.promote_action, self.demote_action):
            bar.addAction(act)
        bar.addSeparator()
        bar.addAction(self.expand_all_action)
        bar.addAction(self.collapse_all_action)
        layout.addWidget(bar)

        self._tree = _OutlineTree(self)
        self._tree.setColumnCount(2)
        self._tree.setHeaderHidden(True)
        header = self._tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tree.setUniformRowHeights(True)
        self._tree.setExpandsOnDoubleClick(False)
        self._tree.setAnimated(False)
        self._tree.setIndentation(14)
        self._tree.setStyleSheet(
            "QTreeWidget{background:#f3f3f3;border:none;color:#333;}"
            "QTreeWidget::item{padding:3px 2px;}"
            "QTreeWidget::item:hover{background:#e8eef7;}"
            "QTreeWidget::item:selected{background:#dbe8f8;color:#1d4f91;}"
        )
        self._tree.addAction(self.rename_action)
        self._tree.itemClicked.connect(self._on_item_clicked)
        self._tree.itemActivated.connect(self._on_item_clicked)
        self._tree.itemDoubleClicked.connect(lambda item, _col: self._edit_item(item))
        self._tree.itemChanged.connect(self._on_item_changed)
        self._tree.itemExpanded.connect(lambda it: self._set_expanded(it, True))
        self._tree.itemCollapsed.connect(lambda it: self._set_expanded(it, False))
        self._tree.currentItemChanged.connect(lambda *_: self._update_actions())
        self._tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._tree.customContextMenuRequested.connect(self._show_menu)
        self._tree.item_dropped.connect(self._on_drop)
        self._tree.delete_pressed.connect(self.delete_selected)
        self._tree.rename_pressed.connect(self.rename_selected)
        layout.addWidget(self._tree, 1)

        self._empty_label = QLabel(self)
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self._empty_label.setWordWrap(True)
        self._empty_label.setStyleSheet("QLabel{background:#f3f3f3;color:#888;padding:24px 12px;}")
        self._empty_label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._empty_label.customContextMenuRequested.connect(
            lambda pos: self._show_menu(None, self._empty_label.mapToGlobal(pos)))
        layout.addWidget(self._empty_label, 1)

    # ------------------------------------------------------------------
    # 文档
    # ------------------------------------------------------------------
    def set_document(self, document, bookmark_manager: Optional[BookmarkManager],
                     reload: bool = True):
        """
        显示文档的书签。reload=True 时从 PDF 文件重新读取书签，替换管理器里的内容
        （打开文档、保存后重新载入时调用；此时撤销记录应已清空）。
        """
        self._document = document
        self._manager = bookmark_manager
        if document is not None and bookmark_manager is not None:
            if reload:
                fitz_doc = getattr(document, "_fitz_doc", None)
                nodes = load_outline(fitz_doc)
                bookmark_manager.bookmarks[:] = nodes   # 保持列表对象不变
                reset_anchors(bookmark_manager, fitz_doc)
                anchor_tree(bookmark_manager, nodes, list(document.pages))
            # 保存时由 fitz_saver 调用，取出按当前页序排好的书签树
            try:
                document._outline_provider = partial(export_outline, document, bookmark_manager)
            except Exception:
                logger.debug("无法在文档上登记书签导出函数", exc_info=True)
        self.refresh(force=True)

    def clear(self):
        """关闭文档时调用。"""
        if self._document is not None:
            try:
                self._document._outline_provider = None
            except Exception:
                pass
        self._document = None
        self._manager = None
        self.refresh(force=True)

    def schedule_refresh(self):
        """命令历史变化后调用（合并多次变化，事件循环空闲时刷新）。"""
        self._refresh_timer.start()

    def set_current_page(self, index: int):
        self._current_page = max(0, int(index))

    def has_focus(self) -> bool:
        return self._tree.hasFocus()

    def outline_for_save(self) -> Optional[List[BookmarkNode]]:
        """按当前页序给出要写入文件的书签树（page_index 即输出页码）。"""
        return export_outline(self._document, self._manager)

    # ------------------------------------------------------------------
    # 刷新
    # ------------------------------------------------------------------
    def _ready(self) -> bool:
        return self._document is not None and self._manager is not None

    def _pages(self) -> list:
        return list(getattr(self._document, "pages", []) or []) if self._document else []

    def _signature_of(self, nodes, pages, positions) -> tuple:
        return tuple(
            (id(n), n.title, resolve_page_index(self._manager, n, pages, positions),
             self._signature_of(n.children, pages, positions))
            for n in nodes)

    def refresh(self, force: bool = False):
        """按书签管理器的内容重建树（内容没变时不重建）。"""
        self._refresh_timer.stop()
        if self._ready() and outline_is_stale(self._document, self._manager):
            # 文档已从新文件重新载入（例如保存后）：重新读取书签
            self.set_document(self._document, self._manager, reload=True)
            return
        if self._ready():
            pages = self._pages()
            positions = page_position_map(pages)
            sig = self._signature_of(self._manager.get_bookmarks(), pages, positions)
        else:
            positions, sig = {}, None
        if not force and sig == self._signature:
            self._update_actions()
            return
        self._signature = sig

        current = self._selected_node()
        scroll = self._tree.verticalScrollBar().value()
        self._updating = True
        try:
            self._tree.clear()
            self._nodes.clear()
            self._items.clear()
            if self._ready():
                self._add_items(None, self._manager.get_bookmarks(), positions)
                # 展开状态在条目都加进去后再设置
                for nid, item in self._items.items():
                    item.setExpanded(self._nodes[nid].expanded)
        finally:
            self._updating = False
        if current is not None and id(current) in self._items:
            self._tree.setCurrentItem(self._items[id(current)])
        self._tree.verticalScrollBar().setValue(scroll)

        has_items = bool(self._items)
        self._tree.setVisible(has_items)
        self._empty_label.setVisible(not has_items)
        if not self._ready():
            self._empty_label.setText("没有打开的文档")
        else:
            self._empty_label.setText("此文档没有书签。\n\n点击上方的“添加书签”，为当前页添加一个。")
        self._update_actions()

    def _add_items(self, parent_item: Optional[QTreeWidgetItem], nodes, positions):
        pages = self._pages()
        for node in nodes:
            item = QTreeWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                          | Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsDragEnabled
                          | Qt.ItemFlag.ItemIsDropEnabled)
            item.setText(0, node.title)
            item.setData(0, _NODE_ROLE, id(node))
            idx = resolve_page_index(self._manager, node, pages, positions)
            kind = (node.dest_params or {}).get("kind", KIND_GOTO)
            if idx >= 0:
                item.setText(1, str(idx + 1))
                item.setToolTip(0, f"{node.title}\n第 {idx + 1} 页")
            elif kind == KIND_URI:
                item.setText(1, "网址")
                item.setToolTip(0, f"{node.title}\n{(node.dest_params or {}).get('uri', '')}")
            elif kind == KIND_GOTO:
                item.setText(1, "—")
                item.setToolTip(0, f"{node.title}\n目标页面已删除，保存时会去掉这个书签")
                font = QFont(item.font(0))
                font.setItalic(True)
                item.setFont(0, font)
                item.setForeground(0, QColor("#999"))
            item.setForeground(1, QColor("#999"))
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if parent_item is None:
                self._tree.addTopLevelItem(item)
            else:
                parent_item.addChild(item)
            self._nodes[id(node)] = node
            self._items[id(node)] = item
            self._add_items(item, node.children, positions)

    # ------------------------------------------------------------------
    # 查询辅助
    # ------------------------------------------------------------------
    def _node_of(self, item: Optional[QTreeWidgetItem]) -> Optional[BookmarkNode]:
        if item is None:
            return None
        return self._nodes.get(item.data(0, _NODE_ROLE))

    def _selected_node(self) -> Optional[BookmarkNode]:
        return self._node_of(self._tree.currentItem()) if hasattr(self, "_tree") else None

    def _find_parent(self, node: BookmarkNode) -> Tuple[Optional[BookmarkNode], Optional[list]]:
        """返回 (父节点或 None, 所在的兄弟列表)；找不到时返回 (None, None)。"""
        def search(nodes, parent):
            for n in nodes:
                if n is node:
                    return parent, nodes
                found = search(n.children, n)
                if found[1] is not None:
                    return found
            return None, None
        if not self._ready():
            return None, None
        return search(self._manager.get_bookmarks(), None)

    @staticmethod
    def _index_in(lst: list, node) -> int:
        for i, n in enumerate(lst):
            if n is node:
                return i
        return -1

    @staticmethod
    def _is_in_subtree(root: BookmarkNode, node: BookmarkNode) -> bool:
        if root is node:
            return True
        return any(OutlinePanel._is_in_subtree(c, node) for c in root.children)

    def _current_page_index(self) -> int:
        canvas = getattr(self._mw, "canvas", None)
        idx = getattr(canvas, "_current_page_index", self._current_page)
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            idx = 0
        return max(0, min(idx, len(self._pages()) - 1))

    def _status(self, text: str):
        status = getattr(self._mw, "status", None)
        if status is not None:
            try:
                status.showMessage(text, 3000)
            except Exception:
                pass

    def _select(self, node: Optional[BookmarkNode]):
        if node is not None and id(node) in self._items:
            item = self._items[id(node)]
            self._tree.setCurrentItem(item)
            self._tree.scrollToItem(item)

    # ------------------------------------------------------------------
    # 操作
    # ------------------------------------------------------------------
    def add_bookmark(self, as_child: bool = False):
        """为当前页添加书签，并进入重命名状态。"""
        if not self._ready() or not self._pages():
            return
        page_idx = self._current_page_index()
        title = default_bookmark_title(self._document, page_idx)
        sel = self._selected_node()
        parent, index = None, None
        if as_child and sel is not None:
            parent = sel
        elif sel is not None:
            parent, siblings = self._find_parent(sel)
            if siblings is not None:
                index = self._index_in(siblings, sel) + 1
        else:
            # 没有选中书签：按页码顺序插到第一级
            pages = self._pages()
            positions = page_position_map(pages)
            roots = self._manager.get_bookmarks()
            for i, n in enumerate(roots):
                if resolve_page_index(self._manager, n, pages, positions) > page_idx:
                    index = i
                    break
        try:
            node = self._manager.add_bookmark(title, page_idx, parent=parent, index=index)
        except Exception as e:
            logger.exception("添加书签失败")
            self._status(f"添加书签失败：{e}")
            return
        anchor_node(self._manager, node, self._pages()[page_idx])
        if parent is not None:
            parent.expanded = True
        self.refresh(force=True)
        self._select(node)
        self._edit_item(self._items.get(id(node)))

    def delete_selected(self):
        node = self._selected_node()
        if node is None or not self._ready():
            return
        parent, siblings = self._find_parent(node)
        nxt = None
        if siblings is not None:
            i = self._index_in(siblings, node)
            if i + 1 < len(siblings):
                nxt = siblings[i + 1]
            elif i > 0:
                nxt = siblings[i - 1]
            else:
                nxt = parent
        self._manager.delete_bookmark(node)
        self.refresh(force=True)
        self._select(nxt)
        self._status("已删除书签（可以撤销）")

    def rename_selected(self):
        item = self._tree.currentItem()
        if item is not None:
            self._edit_item(item)

    def _edit_item(self, item: Optional[QTreeWidgetItem]):
        if item is None:
            return
        self._tree.setCurrentItem(item)
        self._tree.editItem(item, 0)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int):
        if self._updating or column != 0:
            return
        node = self._node_of(item)
        if node is None:
            return
        new_title = " ".join(item.text(0).split())
        if not new_title or new_title == node.title:
            # 空标题不接受，恢复原标题
            self._updating = True
            try:
                item.setText(0, node.title)
            finally:
                self._updating = False
            return
        # 编辑框还没关闭，推迟到事件循环里再执行命令和重建树
        QTimer.singleShot(0, lambda: self._rename(node, new_title))

    def _rename(self, node: BookmarkNode, title: str):
        if self._ready() and node.title != title:
            self._manager.rename_bookmark(node, title)
            self.refresh()
            self._select(node)

    def retarget_selected(self):
        node = self._selected_node()
        if node is None or not self._ready() or not self._pages():
            return
        page_idx = self._current_page_index()
        params = dict(node.dest_params or {})
        for k in ("to", "zoom", "uri"):
            params.pop(k, None)
        params["kind"] = KIND_GOTO
        self._manager.history.execute(RetargetBookmarkCommand(
            self._manager, node, page_idx, self._pages()[page_idx], params))
        self.refresh()
        self._select(node)
        self._status(f"书签已指向第 {page_idx + 1} 页")

    def move_selected(self, delta: int):
        node = self._selected_node()
        if node is None:
            return
        parent, siblings = self._find_parent(node)
        if siblings is None:
            return
        i = self._index_in(siblings, node)
        j = i + delta
        if j < 0 or j >= len(siblings):
            return
        # 命令先把节点从原位置拿掉再插入，所以目标位置直接用 j
        self._manager.move_bookmark(node, parent, j)
        self.refresh()
        self._select(node)

    def promote_selected(self):
        node = self._selected_node()
        if node is None:
            return
        parent, _siblings = self._find_parent(node)
        if parent is None:
            return
        grand, parent_list = self._find_parent(parent)
        if parent_list is None:
            return
        self._manager.move_bookmark(node, grand, self._index_in(parent_list, parent) + 1)
        self.refresh()
        self._select(node)

    def demote_selected(self):
        node = self._selected_node()
        if node is None:
            return
        _parent, siblings = self._find_parent(node)
        if siblings is None:
            return
        i = self._index_in(siblings, node)
        if i <= 0:
            return
        new_parent = siblings[i - 1]
        new_parent.expanded = True
        self._manager.move_bookmark(node, new_parent, None)
        self.refresh()
        self._select(node)

    def expand_all(self):
        self._set_all_expanded(True)

    def collapse_all(self):
        self._set_all_expanded(False)

    def _set_all_expanded(self, expanded: bool):
        if not self._ready():
            return

        def walk(nodes):
            for n in nodes:
                if n.children:
                    n.expanded = expanded
                walk(n.children)
        walk(self._manager.get_bookmarks())
        self._updating = True
        try:
            if expanded:
                self._tree.expandAll()
            else:
                self._tree.collapseAll()
        finally:
            self._updating = False

    def _set_expanded(self, item: QTreeWidgetItem, expanded: bool):
        if self._updating:
            return
        node = self._node_of(item)
        if node is not None:
            node.expanded = expanded

    def _on_drop(self, src_item, target_item, where: str):
        node = self._node_of(src_item)
        if node is None or not self._ready():
            return
        old_parent, old_list = self._find_parent(node)
        if old_list is None:
            return
        target = self._node_of(target_item)
        if where == "end" or target is None:
            new_parent, index = None, None
            if old_parent is None and self._index_in(old_list, node) == len(old_list) - 1:
                return
        else:
            if self._is_in_subtree(node, target):
                return   # 不能拖到自己或自己的子书签里
            if where == "on":
                new_parent, index = target, None
                target.expanded = True
            else:
                new_parent, new_list = self._find_parent(target)
                if new_list is None:
                    return
                index = self._index_in(new_list, target) + (1 if where == "below" else 0)
                if new_list is old_list:
                    old_i = self._index_in(old_list, node)
                    if old_i < index:
                        index -= 1   # 命令会先移除节点
                    if old_i == index:
                        return
        self._manager.move_bookmark(node, new_parent, index)
        self.refresh()
        self._select(node)

    # ------------------------------------------------------------------
    # 跳转
    # ------------------------------------------------------------------
    def _on_item_clicked(self, item, _column=0):
        node = self._node_of(item)
        if node is None or not self._ready():
            return
        idx = resolve_page_index(self._manager, node, self._pages())
        if idx >= 0:
            self._current_page = idx
            self.page_selected.emit(idx)
        elif (node.dest_params or {}).get("kind") == KIND_GOTO:
            self._status("这个书签指向的页面已被删除")

    def _jump_selected(self):
        item = self._tree.currentItem()
        if item is not None:
            self._on_item_clicked(item)

    # ------------------------------------------------------------------
    # 右键菜单与按钮状态
    # ------------------------------------------------------------------
    def _show_menu(self, pos, global_pos=None):
        if not self._ready():
            return
        item = self._tree.itemAt(pos) if pos is not None else None
        if item is not None:
            self._tree.setCurrentItem(item)
        elif pos is not None:
            self._tree.setCurrentItem(None)
            self._tree.clearSelection()
        self._update_actions()
        menu = QMenu(self)
        if item is not None:
            menu.addAction(self.goto_action)
            menu.addAction(self.rename_action)
            menu.addSeparator()
        menu.addAction(self.add_action)
        if item is not None:
            menu.addAction(self.add_child_action)
            menu.addAction(self.retarget_action)
            menu.addSeparator()
            for act in (self.up_action, self.down_action, self.promote_action, self.demote_action):
                menu.addAction(act)
            menu.addSeparator()
            menu.addAction(self.delete_action)
        menu.addSeparator()
        menu.addAction(self.expand_all_action)
        menu.addAction(self.collapse_all_action)
        if global_pos is None:
            global_pos = self._tree.viewport().mapToGlobal(pos)
        menu.exec(global_pos)

    def _update_actions(self):
        ready = self._ready() and bool(self._pages())
        node = self._selected_node() if ready else None
        parent, siblings = self._find_parent(node) if node is not None else (None, None)
        i = self._index_in(siblings, node) if siblings is not None else -1
        self.add_action.setEnabled(ready)
        for act in (self.add_child_action, self.delete_action, self.rename_action,
                    self.goto_action, self.retarget_action):
            act.setEnabled(node is not None)
        self.up_action.setEnabled(node is not None and i > 0)
        self.down_action.setEnabled(node is not None and siblings is not None
                                    and 0 <= i < len(siblings) - 1)
        self.promote_action.setEnabled(node is not None and parent is not None)
        self.demote_action.setEnabled(node is not None and i > 0)
        has_items = bool(self._items)
        self.expand_all_action.setEnabled(has_items)
        self.collapse_all_action.setEnabled(has_items)


# ----------------------------------------------------------------------
# 安装到主窗口
# ----------------------------------------------------------------------
def install_outline_panel(main_window) -> Tuple[OutlinePanel, QAction]:
    """
    创建书签面板，放进左侧边栏，与“页面”缩略图做成两个标签页。
    返回 (面板, 显示/隐藏书签面板的动作)。需在缩略图停靠窗和画布创建之后调用。
    """
    mw = main_window
    panel = OutlinePanel(mw)

    dock = QDockWidget("书签", mw)
    dock.setObjectName("outline_dock")
    dock.setWidget(panel)
    dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea
                         | Qt.DockWidgetArea.RightDockWidgetArea)
    panel.dock = dock

    thumbs = getattr(mw, "thumbnails_dock", None)
    if thumbs is not None and mw.dockWidgetArea(thumbs) != Qt.DockWidgetArea.NoDockWidgetArea:
        if not thumbs.objectName():
            thumbs.setObjectName("thumbnails_dock")
        mw.tabifyDockWidget(thumbs, dock)
        mw.setTabPosition(Qt.DockWidgetArea.LeftDockWidgetArea, QTabWidget.TabPosition.North)
        thumbs.raise_()   # 默认显示“页面”
    else:
        mw.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)

    # 显示 / 隐藏书签面板
    action = QAction("书签", mw)
    action.setCheckable(True)
    action.setIcon(load_icon("bookmark"))
    action.setToolTip("显示或隐藏书签面板")
    action.setChecked(not dock.isHidden())

    def on_toggle(checked: bool):
        if checked:
            dock.show()
            dock.raise_()
        else:
            dock.hide()
    action.triggered.connect(on_toggle)
    # 切换标签页时 isHidden() 不变，只有真正关闭面板时才取消勾选
    dock.visibilityChanged.connect(lambda _v: action.setChecked(not dock.isHidden()))

    # 画布翻页 ↔ 书签
    canvas = getattr(mw, "canvas", None)
    if canvas is not None:
        panel.page_selected.connect(canvas.go_to_page)
        if hasattr(canvas, "page_changed"):
            canvas.page_changed.connect(panel.set_current_page)

    # 命令历史变化（含撤销/重做）时刷新：接在主窗口原有回调之后
    history = getattr(mw, "history", None)
    if history is not None and not getattr(history, "_outline_panel_hooked", False):
        previous = getattr(history, "_modified_callback", None)

        def on_history_changed():
            if previous is not None:
                previous()
            panel.schedule_refresh()
        history.set_modified_callback(on_history_changed)
        history._outline_panel_hooked = True

    # 如果主窗口已经打开了文档，直接显示
    doc = getattr(mw, "document", None)
    manager = getattr(mw, "bookmark_manager", None)
    if doc is not None and manager is not None:
        panel.set_document(doc, manager)
    else:
        panel.refresh(force=True)
    return panel, action
