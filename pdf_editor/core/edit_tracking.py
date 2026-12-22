"""
编辑跟踪：记录从 PDF 解析出来的“原始内容项”，并判断哪些被改过或删除。

做法与 WPS / Acrobat 的 PDF 编辑一致：
- 没改过的内容一律保持原样，不重新生成；
- 改过或删除的原始内容，只把它原来所在的位置抹掉（redaction），
  再把新内容写上去。

这样保存后，未修改部分的字体、矢量图形、排版与原文件完全一致。
"""

from typing import Any, Dict, List, Optional, Tuple

from .content_items import (ContentItem, TextItem, ImageItem, ShapeItem, LinkItem, AnnotationItem,
                            FormFieldItem)

_ORIG_ATTR = "_orig_state"
_ORIG_RECT_ATTR = "_orig_rect"
_RAW_ATTR = "_orig_raw"


def _rect_tuple(rect) -> Tuple[float, float, float, float]:
    return (round(rect.x, 3), round(rect.y, 3), round(rect.width, 3), round(rect.height, 3))


def _norm_opacity(item: ContentItem) -> Optional[float]:
    # 原始项为了让 PDF 背景显示原文，透明度被置 0；修改时常被置回 1。
    # 0 与 1 都视为“正常不透明”，只有用户设成中间值才算改动。
    op = round(float(item.opacity), 3)
    return None if op in (0.0, 1.0) else op


def snapshot(item: ContentItem) -> Dict[str, Any]:
    """提取能代表内容项外观的字段，用于判断是否被修改。"""
    state: Dict[str, Any] = {
        "rect": _rect_tuple(item.rect),
        "rotation": round(float(item.rotation or 0.0), 3) % 360,
        "visible": bool(item.visible),
        "opacity": _norm_opacity(item),
    }
    if isinstance(item, TextItem):
        state.update(
            text=item.text,
            font_name=item.font_name,
            font_size=round(float(item.font_size), 3),
            font_color=tuple(round(float(c), 4) for c in item.font_color),
            bold=bool(item.bold),
            italic=bool(item.italic),
            underline=bool(getattr(item, "underline", False)),
            strikethrough=bool(getattr(item, "strikethrough", False)),
            line_spacing=round(float(item.line_spacing or 0.0), 3),
            alignment=getattr(item.alignment, "name", str(item.alignment)),
            # 格式刷可能只换了“原字体”对象（名字、字号都一样），也要算作改过
            source_font=id(getattr(item, "source_font", None)),
            source_style=getattr(item, "source_style", None),
        )
    elif isinstance(item, ImageItem):
        state.update(
            # 不读 image_data：原 PDF 的图片是用到时才解码的
            image=item.image_state(),
            clip=_rect_tuple(item.clip_rect) if item.clip_rect else None,
        )
    elif isinstance(item, ShapeItem):
        state.update(
            shape=getattr(item.shape_type, "name", str(item.shape_type)),
            points=tuple((round(p.x, 3), round(p.y, 3)) for p in item.points),
            fill=tuple(item.fill_color) if item.fill_color else None,
            stroke=tuple(item.stroke_color) if item.stroke_color else None,
            width=round(float(item.stroke_width), 3),
            style=item.line_style,
        )
    elif isinstance(item, LinkItem):
        state.update(url=item.url, page_link=item.page_link)
    elif isinstance(item, AnnotationItem):
        def _pts(points):
            return tuple((round(p.x, 3), round(p.y, 3)) for p in points or [])
        state.update(
            kind=getattr(item.annotation_type, "value", str(item.annotation_type)),
            color=tuple(round(float(c), 4) for c in (item.color or ())),
            fill=tuple(round(float(c), 4) for c in item.fill_color) if item.fill_color else None,
            note=item.note_text,
            width=round(float(item.line_width or 0.0), 3),
            points=_pts(item.freehand_points),
            strokes=tuple(_pts(s) for s in item.strokes or []),
            quads=tuple(_rect_tuple(q) for q in item.quads or []),
            base=tuple(round(v, 3) for v in item.base_size) if item.base_size else None,
            # 原批注保留原透明度，任何改动都算改过
            opacity=round(float(item.opacity), 3),
        )
    elif isinstance(item, FormFieldItem):
        state.update(form=form_state(item))
    return state


def form_state(item) -> tuple:
    """表单域的值和属性（填写 / 设计后与原来不同就算改过）。"""
    return (
        item.field_type, item.field_name or "", str(item.default_value if item.default_value is not None else ""),
        tuple(getattr(item, "options", None) or ()), bool(getattr(item, "required", False)),
        bool(getattr(item, "read_only", False)), bool(getattr(item, "multiline", False)),
    )


def is_form_original(item: ContentItem) -> bool:
    """原文件里的表单域：保存时就地修改原 widget，不另写新的。"""
    return isinstance(item, FormFieldItem) and is_original(item) and hasattr(item, "_src_widget")


def _raw_state(item: ContentItem) -> Optional[tuple]:
    """不做四舍五入的“原样”指纹，只给数量最多的文字和图片用。

    和打开时的指纹一模一样，就肯定没改过，不用再做完整的 snapshot（慢好几倍）。
    画面每画一次、每保存一次都要对页面上的每个内容项问一遍“改过没有”，
    几百页的文件里这是最花时间的地方。字段要和 snapshot 里的一一对应。
    """
    if isinstance(item, TextItem):
        r = item.rect
        return (r.x, r.y, r.width, r.height, item.rotation, item.visible, item.opacity,
                item.text, item.font_name, item.font_size, tuple(item.font_color), item.bold,
                item.italic, item.alignment, id(getattr(item, "source_font", None)),
                getattr(item, "source_style", None), getattr(item, "underline", False),
                getattr(item, "strikethrough", False), item.line_spacing)
    if isinstance(item, ImageItem):
        r = item.rect
        c = item.clip_rect
        return (r.x, r.y, r.width, r.height, item.rotation, item.visible, item.opacity,
                item.image_state(), (c.x, c.y, c.width, c.height) if c else None)
    return None


def mark_original(item: ContentItem) -> None:
    """把内容项标记为“来自原 PDF 的原始内容”，并记下它原来的位置和外观。"""
    setattr(item, _ORIG_ATTR, snapshot(item))
    setattr(item, _RAW_ATTR, _raw_state(item))
    r = item.rect
    setattr(item, _ORIG_RECT_ATTR, (r.x, r.y, r.width, r.height))


def mark_page_originals(page) -> None:
    """解析完一页后调用：页面上现有的内容项都是原始内容。"""
    for item in page.content_items:
        mark_original(item)
    page._original_items = list(page.content_items)


def is_original(item: ContentItem) -> bool:
    return hasattr(item, _ORIG_ATTR)


def original_rect(item: ContentItem) -> Optional[Tuple[float, float, float, float]]:
    return getattr(item, _ORIG_RECT_ATTR, None)


def original_rotation(item: ContentItem) -> float:
    """原始内容项读入时的旋转角度（带 /Rotate 的页面或竖排文字不为 0）。"""
    orig = getattr(item, _ORIG_ATTR, None) or {}
    return float(orig.get("rotation", 0.0) or 0.0)


def is_dirty(item: ContentItem) -> bool:
    """原始内容项是否被改过。新加的内容项不算（它们总是需要写入）。"""
    orig = getattr(item, _ORIG_ATTR, None)
    if orig is None:
        return False
    raw = getattr(item, _RAW_ATTR, None)
    if raw is not None and _raw_state(item) == raw:
        return False
    return snapshot(item) != orig


def needs_overlay(item: ContentItem) -> bool:
    """编辑画面上是否需要由 Qt 画出这个内容项。
    未修改的原始内容由 PDF 背景显示，不需要再画一遍（否则会出现重影）。"""
    if not item.visible:
        return False
    if is_original(item):
        return is_dirty(item)
    return item.opacity >= 0.01


def effective_opacity(item: ContentItem) -> float:
    op = float(item.opacity)
    if is_original(item) and op < 0.01:
        return 1.0
    return max(0.0, min(op, 1.0))


def needs_write(item: ContentItem) -> bool:
    """保存时是否需要把这个内容项写进 PDF。"""
    if not item.visible:
        return False
    if is_original(item):
        return is_dirty(item)
    return True


def erased_originals(page) -> List[ContentItem]:
    """需要从原页面抹掉的原始内容：被改过的、被删除的、被隐藏的。"""
    originals = getattr(page, "_original_items", None) or []
    if not originals:
        # 没有原始内容（新建页，或还没解析的页面）就没有要抹掉的，也不必为此去解析页面
        return []
    current_ids = {id(it) for it in page.content_items}
    result = []
    for item in originals:
        if id(item) not in current_ids or is_dirty(item):
            result.append(item)
    return result


def erase_signature(page) -> tuple:
    """用于缓存：抹除集合不变时，抹除后的背景也不变。"""
    sig = []
    for item in erased_originals(page):
        sig.append((type(item).__name__, original_rect(item)))
    return tuple(sig)


def has_edits(page) -> bool:
    """页面是否有任何需要写入的改动（每个内容项只查一遍，发现一处就返回）。"""
    items = page.content_items
    originals = getattr(page, "_original_items", None) or []
    if originals:
        current_ids = {id(it) for it in items}
        for item in originals:
            if id(item) not in current_ids or is_dirty(item):
                return True
    # 本页的原始内容都没动过：只剩后来加到这一页的内容（新建的，或从别的页挪来的）要写入
    original_ids = {id(it) for it in originals}
    return any(needs_write(item) for item in items if id(item) not in original_ids)


__all__ = [
    "snapshot", "mark_original", "mark_page_originals", "is_original",
    "original_rect", "is_dirty", "needs_overlay", "effective_opacity",
    "needs_write", "erased_originals", "erase_signature", "has_edits",
    "form_state", "is_form_original",
]
