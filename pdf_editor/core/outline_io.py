"""
书签（大纲）读写：在 PDF 的目录（outline）和 BookmarkNode 树之间转换。

- load_outline(fitz_doc)          从 PDF 读出书签树（页码 1 起 → page_index 0 起）
- apply_outline(out_doc, nodes)   把书签树写进输出 PDF（会按 page_map 重新对应页码）
- export_outline(document, mgr)   保存前取出书签树，页码换成文档当前的页序

纯 Python 部分（toc_to_tree / tree_to_toc / 页面锚定）不依赖 PyMuPDF，便于单元测试；
只有 load_outline / apply_outline 会用到 fitz 对象。

页面锚定：书签面板把每个书签和它指向的 Page 对象绑在一起（存放在 BookmarkManager
实例上），这样页面被删除、移动、插入后，仍能找到书签现在应该指向第几页；
指向已删除页面的书签在保存时被去掉（它的子书签上移一级保留）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .bookmarks import BookmarkNode, SetBookmarkDestinationCommand
from .operators import Command

logger = logging.getLogger(__name__)

# PyMuPDF 的链接类型常量（数值稳定，这里写死以免纯 Python 部分依赖 fitz）
_LINK_NONE = 0
_LINK_GOTO = 1
_LINK_URI = 2
_LINK_NAMED = 4

# dest_params 里的 kind 取值
KIND_GOTO = "goto"
KIND_URI = "uri"
KIND_NONE = "none"

_ANCHOR_ATTR = "_outline_page_anchors"


# ----------------------------------------------------------------------
# 目标参数 <-> 纯字典
# ----------------------------------------------------------------------
def _point_tuple(p: Any) -> Optional[tuple]:
    """把 fitz.Point / 序列转成 (x, y)，失败返回 None。"""
    if p is None:
        return None
    try:
        if hasattr(p, "x") and hasattr(p, "y"):
            return (float(p.x), float(p.y))
        return (float(p[0]), float(p[1]))
    except (TypeError, ValueError, IndexError):
        return None


def dest_to_params(dest: Optional[Mapping], page_index: int) -> Optional[dict]:
    """把 get_toc(simple=False) 第 4 项的字典转成可 JSON 序列化的 dest_params。"""
    if not isinstance(dest, Mapping):
        return None
    params: Dict[str, Any] = {}
    kind = dest.get("kind", _LINK_GOTO)
    if kind == _LINK_URI and dest.get("uri"):
        params["kind"] = KIND_URI
        params["uri"] = str(dest.get("uri"))
    elif kind in (_LINK_GOTO, _LINK_NAMED) and page_index >= 0:
        params["kind"] = KIND_GOTO
        to = _point_tuple(dest.get("to"))
        if to is not None:
            params["to"] = list(to)
        zoom = dest.get("zoom")
        if isinstance(zoom, (int, float)) and zoom:
            params["zoom"] = float(zoom)
    elif page_index >= 0:
        params["kind"] = KIND_GOTO
    else:
        params["kind"] = KIND_NONE
    color = dest.get("color")
    if color:
        try:
            params["color"] = [float(c) for c in color][:3]
        except (TypeError, ValueError):
            pass
    if dest.get("bold"):
        params["bold"] = True
    if dest.get("italic"):
        params["italic"] = True
    return params


def _node_kind(node: BookmarkNode) -> str:
    params = node.dest_params or {}
    return params.get("kind") or KIND_GOTO


# ----------------------------------------------------------------------
# 层级列表 <-> 树（纯 Python，可单独测试）
# ----------------------------------------------------------------------
def toc_to_tree(entries: Iterable[Sequence]) -> List[BookmarkNode]:
    """
    把 [level, title, page(1 起), (dest 字典)] 的扁平列表转成书签树。

    - 层级按相对大小处理：跳级（如 1 → 3）当作下一级，开头不是 1 级也可以
    - page <= 0 的项 page_index 记为 -1（没有目标页，如网址书签）
    - dest 字典中的 collapse=True 表示该项折叠（expanded=False）
    """
    roots: List[BookmarkNode] = []
    stack: List[tuple] = []  # (原始层级, 节点)，从外到内
    for entry in entries:
        if entry is None or len(entry) < 3:
            continue
        try:
            level = int(entry[0])
        except (TypeError, ValueError):
            continue
        title = "" if entry[1] is None else str(entry[1])
        try:
            page = int(entry[2])
        except (TypeError, ValueError):
            page = -1
        page_index = page - 1 if page > 0 else -1
        dest = entry[3] if len(entry) > 3 else None

        node = BookmarkNode(title=title, page_index=page_index,
                            dest_params=dest_to_params(dest, page_index))
        if isinstance(dest, Mapping) and dest.get("collapse"):
            node.expanded = False

        # 按原始层级找父项：跳级（1 → 3）当作下一级，开头就是 2 级的当作第一级
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            stack[-1][1].children.append(node)
        else:
            roots.append(node)
        stack.append((level, node))
    return roots


def _keep_node(node: BookmarkNode, page_map: Optional[Mapping[int, int]],
               page_count: Optional[int]) -> Optional[int]:
    """返回该书签在输出文档中的页码（0 起）；-1 表示无目标页但保留；None 表示去掉。"""
    kind = _node_kind(node)
    if kind in (KIND_URI, KIND_NONE) and node.page_index < 0:
        return -1
    idx = node.page_index
    if idx is None or idx < 0:
        return None
    if page_map is not None:
        idx = page_map.get(idx)
        if idx is None or idx < 0:
            return None
    if page_count is not None and idx >= page_count:
        return None
    return idx


def tree_to_toc(nodes: Sequence[BookmarkNode],
                page_map: Optional[Mapping[int, int]] = None,
                page_count: Optional[int] = None) -> List[list]:
    """
    把书签树转成 [level, title, page(1 起，无目标页为 -1), extra] 的扁平列表。

    page_map: node.page_index → 输出页码（0 起）；为 None 时原样使用。
    page_count: 输出文档页数，超出范围的项会被去掉。
    指向不存在页面的书签被去掉，其子书签上移一级保留。
    extra 是纯字典：kind / to / zoom / uri / color / bold / italic / collapse。
    """
    result: List[list] = []

    def walk(items: Sequence[BookmarkNode], level: int, parent_expanded: bool) -> None:
        for node in items:
            out_idx = _keep_node(node, page_map, page_count)
            if out_idx is None:
                # 子书签接到当前层级
                walk(node.children, level, parent_expanded)
                continue
            extra = dict(node.dest_params or {})
            extra.setdefault("kind", KIND_GOTO)
            if extra["kind"] == KIND_GOTO and out_idx < 0:
                extra["kind"] = KIND_NONE
            # PyMuPDF 的 set_toc 用子项的 collapse 标记父项是否折叠
            extra["collapse"] = not parent_expanded
            page = out_idx + 1 if out_idx >= 0 else -1
            result.append([level, node.title, page, extra])
            walk(node.children, level + 1, node.expanded)

    walk(nodes, 1, True)
    return result


# ----------------------------------------------------------------------
# 页面锚定（书签 ↔ Page 对象）
# ----------------------------------------------------------------------
def _anchors(manager) -> Dict[int, tuple]:
    anchors = getattr(manager, _ANCHOR_ATTR, None)
    if anchors is None:
        anchors = {}
        setattr(manager, _ANCHOR_ATTR, anchors)
    return anchors


_SOURCE_ATTR = "_outline_source_doc"


def reset_anchors(manager, source_doc=None) -> None:
    """清空页面绑定；source_doc 记下书签是从哪个 fitz 文档读出来的。"""
    setattr(manager, _ANCHOR_ATTR, {})
    setattr(manager, _SOURCE_ATTR, source_doc)


def outline_is_stale(document, manager) -> bool:
    """
    文档已从新文件重新载入（例如保存后），而书签还绑在旧页面上。
    判断依据：fitz 文档对象换了，并且绑定的页面一个都不在文档里了。
    """
    if document is None or manager is None:
        return False
    if getattr(document, "_fitz_doc", None) is getattr(manager, _SOURCE_ATTR, None):
        return False
    anchors = _anchors(manager)
    if not anchors:
        return True
    positions = page_position_map(list(getattr(document, "pages", []) or []))
    return not any(id(pg) in positions for _n, pg in anchors.values())


def anchor_node(manager, node: BookmarkNode, page) -> None:
    """记住书签指向哪个 Page 对象（page 为 None 时取消绑定）。"""
    anchors = _anchors(manager)
    if page is None:
        anchors.pop(id(node), None)
    else:
        anchors[id(node)] = (node, page)


def anchor_tree(manager, nodes: Iterable[BookmarkNode], pages: Sequence) -> None:
    """按 node.page_index 把整棵树绑定到 pages 中的页面对象。"""
    for node in nodes:
        if 0 <= node.page_index < len(pages):
            anchor_node(manager, node, pages[node.page_index])
        anchor_tree(manager, node.children, pages)


class RetargetBookmarkCommand(Command):
    """把书签改指到另一页（同时更新页面绑定），可撤销。"""

    def __init__(self, manager, node: BookmarkNode, page_index: int, page,
                 dest_params: Optional[dict] = None):
        self._inner = SetBookmarkDestinationCommand(node, page_index, dest_params)
        self._manager = manager
        self._node = node
        self._new_page = page
        old = _anchors(manager).get(id(node))
        self._old_page = old[1] if old is not None and old[0] is node else None

    def execute(self) -> None:
        self._inner.execute()
        anchor_node(self._manager, self._node, self._new_page)

    def undo(self) -> None:
        self._inner.undo()
        anchor_node(self._manager, self._node, self._old_page)

    @property
    def description(self) -> str:
        return "修改书签目标"


def page_position_map(pages: Sequence) -> Dict[int, int]:
    return {id(p): i for i, p in enumerate(pages)}


def resolve_page_index(manager, node: BookmarkNode, pages: Sequence,
                       positions: Optional[Dict[int, int]] = None) -> int:
    """书签现在指向文档第几页（0 起）；页面已被删除时返回 -1。"""
    entry = _anchors(manager).get(id(node))
    if entry is not None and entry[0] is node:
        if positions is None:
            positions = page_position_map(pages)
        return positions.get(id(entry[1]), -1)
    if 0 <= node.page_index < len(pages):
        return node.page_index
    return -1


def export_outline(document, manager) -> Optional[List[BookmarkNode]]:
    """
    保存前调用：复制书签树，page_index 换成文档当前页序（= 输出文档页码）。
    指向已删除页面的书签 page_index 记为 -1（tree_to_toc 会去掉它并保留子书签）。

    如果文档已重新载入而书签没有刷新（见 outline_is_stale），返回 None，
    调用方应退回到原来的书签处理方式。
    """
    if document is None or manager is None:
        return None
    if outline_is_stale(document, manager):
        return None
    pages = list(getattr(document, "pages", []) or [])
    positions = page_position_map(pages)

    def copy(nodes: Sequence[BookmarkNode]) -> List[BookmarkNode]:
        out = []
        for n in nodes:
            params = dict(n.dest_params) if n.dest_params else None
            idx = resolve_page_index(manager, n, pages, positions)
            c = BookmarkNode(title=n.title, page_index=idx, dest_params=params,
                             expanded=n.expanded)
            c.children = copy(n.children)
            out.append(c)
        return out

    return copy(manager.get_bookmarks())


# ----------------------------------------------------------------------
# 与 PyMuPDF 交互
# ----------------------------------------------------------------------
def load_outline(fitz_doc) -> List[BookmarkNode]:
    """读出 PDF 的书签树；没有书签或读取失败时返回空列表。"""
    if fitz_doc is None:
        return []
    try:
        toc = fitz_doc.get_toc(simple=False)
    except Exception:
        logger.exception("读取书签失败")
        return []
    return toc_to_tree(toc)


def _fitz_dest(fitz, extra: dict) -> dict:
    """把 tree_to_toc 给出的纯字典转成 set_toc 需要的目标字典。"""
    kind = extra.get("kind", KIND_GOTO)
    d: Dict[str, Any] = {}
    if kind == KIND_URI and extra.get("uri"):
        d["kind"] = fitz.LINK_URI
        d["uri"] = extra["uri"]
    elif kind == KIND_GOTO:
        d["kind"] = fitz.LINK_GOTO
        to = _point_tuple(extra.get("to"))
        if to is not None:
            d["to"] = fitz.Point(*to)
        if extra.get("zoom"):
            d["zoom"] = float(extra["zoom"])
    else:
        d["kind"] = fitz.LINK_NONE
    if extra.get("color"):
        d["color"] = tuple(extra["color"])
    if extra.get("bold"):
        d["bold"] = True
    if extra.get("italic"):
        d["italic"] = True
    if extra.get("collapse"):
        d["collapse"] = True
    return d


def apply_outline(out_fitz_doc, nodes: Sequence[BookmarkNode],
                  page_map: Optional[Mapping[int, int]] = None) -> int:
    """
    把书签树写进输出文档（替换原有书签）。返回写入的书签条数。

    page_map: node.page_index → 输出文档页码（0 起）。为 None 表示 page_index
    已经是输出页码（export_outline 的结果就是这样）。
    """
    import fitz  # 延迟导入：纯 Python 部分不依赖 PyMuPDF

    page_count = out_fitz_doc.page_count
    toc = tree_to_toc(nodes, page_map=page_map, page_count=page_count)
    if page_count == 0:
        toc = []
    fitz_toc = [[lvl, title, page, _fitz_dest(fitz, extra)]
                for lvl, title, page, extra in toc]
    try:
        out_fitz_doc.set_toc(fitz_toc, collapse=0)
    except Exception:
        # 个别目标参数不被接受时，退回只写标题和页码
        logger.exception("按完整参数写入书签失败，改为只写标题和页码")
        out_fitz_doc.set_toc([[lvl, title, page] for lvl, title, page, _e in toc])
    return len(fitz_toc)
