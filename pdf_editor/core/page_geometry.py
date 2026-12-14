"""
页面几何与页码工具（纯 Python，不依赖 PyMuPDF / PyQt6，便于单独测试）。

坐标约定：
  * “基准坐标”：页面内容项（TextItem 等）使用的坐标，即原 PDF 页面在 PyMuPDF 中的页面坐标
    （已按原文件的 /Rotate 转好方向，左上角为原点，y 向下）。新建空白页为 (0, 0, 宽, 高)。
  * “显示坐标”：用户在编辑器里额外旋转页面后，屏幕上看到的方向（相对页面左上角）。

裁剪框 page.view_crop 记在基准坐标里，保存时再换算成 PDF 的 CropBox。
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

Box = Tuple[float, float, float, float]

# 1 毫米 = 72 / 25.4 磅
PT_PER_MM = 72.0 / 25.4

# 常用纸张（纵向，单位：磅）
PAPER_SIZES = {
    "A4": (595.28, 841.89),
    "A3": (841.89, 1190.55),
    "Letter": (612.0, 792.0),
}

# 裁剪后的页面至少要保留这么大（磅），避免裁成一条线
MIN_CROP_SIZE = 10.0


# ----------------------------------------------------------------------
# 页码范围
# ----------------------------------------------------------------------
def parse_page_range(text: str, total: int) -> List[int]:
    """把 “1-3,5” 这样的页码（从 1 开始）解析为从 0 开始的页面索引，按顺序去重。

    支持中文逗号、顿号和空格分隔；“全部”或空字符串表示全部页面。
    超出范围的页码会报错，而不是悄悄忽略。

    Raises:
        ValueError: 格式不对或页码超出 1..total。
    """
    text = (text or "").strip()
    if total <= 0:
        raise ValueError("文档没有页面")
    if text in ("", "全部", "所有", "all", "ALL"):
        return list(range(total))
    for ch in ("，", "、", ";", "；", " "):
        text = text.replace(ch, ",")
    text = text.replace("—", "-").replace("–", "-").replace("~", "-").replace("～", "-")
    result: List[int] = []
    seen = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a = a.strip()
            b = b.strip()
            start = int(a) if a else 1
            end = int(b) if b else total
            step = 1 if end >= start else -1
            numbers = range(start, end + step, step)
        else:
            numbers = [int(part)]
        for n in numbers:
            if n < 1 or n > total:
                raise ValueError(f"页码 {n} 超出范围（共 {total} 页）")
            if n - 1 not in seen:
                seen.add(n - 1)
                result.append(n - 1)
    if not result:
        raise ValueError("没有填写页码")
    return result


def format_page_range(indices: Sequence[int]) -> str:
    """把从 0 开始的索引写回 “1-3,5” 的形式。"""
    nums = sorted(set(int(i) + 1 for i in indices))
    parts: List[str] = []
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        parts.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ",".join(parts)


# ----------------------------------------------------------------------
# 页面区域
# ----------------------------------------------------------------------
def full_box(page) -> Box:
    """页面未被本编辑器裁剪时的区域（基准坐标）。

    来自原 PDF 的页面以 PyMuPDF 的 page.rect 为准（已考虑原文件的 CropBox 和 /Rotate），
    新建页面用 media_box。
    """
    fp = getattr(page, "_fitz_page", None)
    if fp is not None:
        # 排版时每次重绘都要用到，按页面对象缓存，避免反复调用 PyMuPDF
        cached = getattr(page, "_full_box_cache", None)
        if cached is not None and cached[0] is fp:
            return cached[1]
        try:
            r = fp.rect
            box = (float(r.x0), float(r.y0), float(r.x1), float(r.y1))
            if box[2] - box[0] > 0 and box[3] - box[1] > 0:
                try:
                    page._full_box_cache = (fp, box)
                except Exception:
                    pass
                return box
        except Exception:
            pass
    mb = getattr(page, "media_box", None) or (0.0, 0.0, 595.28, 841.89)
    return (float(mb[0]), float(mb[1]), float(mb[2]), float(mb[3]))


def display_box(page) -> Box:
    """页面实际显示 / 保存的区域（基准坐标）：有裁剪框时为裁剪框。"""
    crop = getattr(page, "view_crop", None)
    if crop:
        return tuple(float(v) for v in crop)  # type: ignore[return-value]
    return full_box(page)


def extra_rotation(page) -> int:
    """用户在编辑器里额外旋转的角度（与 PageRenderer.extra_rotation 相同，但缓存原页面的角度）。"""
    fp = getattr(page, "_fitz_page", None)
    base = 0
    if fp is not None:
        cached = getattr(page, "_base_rotation_cache", None)
        if cached is not None and cached[0] is fp:
            base = cached[1]
        else:
            try:
                base = int(fp.rotation)
                page._base_rotation_cache = (fp, base)
            except Exception:
                base = 0
    return (int(getattr(page, "rotation", 0) or 0) - base) % 360


def box_size(box: Box) -> Tuple[float, float]:
    return (box[2] - box[0], box[3] - box[1])


def rotated_size(w: float, h: float, rotation: int) -> Tuple[float, float]:
    """按旋转角度（90 的倍数）返回显示宽高。"""
    return (h, w) if int(rotation) % 180 == 90 else (w, h)


# ----------------------------------------------------------------------
# 基准坐标 ↔ 显示坐标（页面图像顺时针旋转 rotation 度）
# 均为相对区域左上角的局部坐标；w, h 为区域在基准坐标中的宽高。
# ----------------------------------------------------------------------
def base_to_display_point(x: float, y: float, rotation: int, w: float, h: float) -> Tuple[float, float]:
    r = int(rotation) % 360
    if r == 90:
        return (h - y, x)
    if r == 180:
        return (w - x, h - y)
    if r == 270:
        return (y, w - x)
    return (x, y)


def display_to_base_point(x: float, y: float, rotation: int, w: float, h: float) -> Tuple[float, float]:
    r = int(rotation) % 360
    if r == 90:
        return (y, h - x)
    if r == 180:
        return (w - x, h - y)
    if r == 270:
        return (w - y, x)
    return (x, y)


def _norm(x0: float, y0: float, x1: float, y1: float) -> Box:
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def display_rect_to_base(rect: Box, rotation: int, box: Box) -> Box:
    """把相对 box 左上角的显示坐标矩形换算成基准坐标中的绝对矩形。"""
    w, h = box_size(box)
    ax, ay = display_to_base_point(rect[0], rect[1], rotation, w, h)
    bx, by = display_to_base_point(rect[2], rect[3], rotation, w, h)
    r = _norm(ax, ay, bx, by)
    return (r[0] + box[0], r[1] + box[1], r[2] + box[0], r[3] + box[1])


def margins_to_crop(full: Box, margins: Sequence[float], rotation: int = 0) -> Optional[Box]:
    """按显示方向的上、右、下、左边距（磅）算出基准坐标中的裁剪框。

    四边都为 0 时返回 None（表示不裁剪）。

    Raises:
        ValueError: 边距为负数或裁剪后剩下的区域太小。
    """
    top, right, bottom, left = (float(m) for m in margins)
    if min(top, right, bottom, left) < 0:
        raise ValueError("边距不能是负数")
    if max(top, right, bottom, left) <= 1e-6:
        return None
    w, h = box_size(full)
    dw, dh = rotated_size(w, h, rotation)
    if dw - left - right < MIN_CROP_SIZE or dh - top - bottom < MIN_CROP_SIZE:
        raise ValueError("边距太大，页面剩下的部分太小")
    return display_rect_to_base((left, top, dw - right, dh - bottom), rotation, full)


def crop_to_margins(full: Box, crop: Optional[Box], rotation: int = 0) -> Tuple[float, float, float, float]:
    """裁剪框（基准坐标）→ 显示方向的上、右、下、左边距（磅）。"""
    if not crop:
        return (0.0, 0.0, 0.0, 0.0)
    w, h = box_size(full)
    ax, ay = base_to_display_point(crop[0] - full[0], crop[1] - full[1], rotation, w, h)
    bx, by = base_to_display_point(crop[2] - full[0], crop[3] - full[1], rotation, w, h)
    x0, y0, x1, y1 = _norm(ax, ay, bx, by)
    dw, dh = rotated_size(w, h, rotation)
    return (max(0.0, y0), max(0.0, dw - x1), max(0.0, dh - y1), max(0.0, x0))


def clamp_box(rect: Box, bounds: Box) -> Optional[Box]:
    """把 rect 限制在 bounds 内；相交部分太小时返回 None。"""
    x0 = max(rect[0], bounds[0])
    y0 = max(rect[1], bounds[1])
    x1 = min(rect[2], bounds[2])
    y1 = min(rect[3], bounds[3])
    if x1 - x0 < MIN_CROP_SIZE or y1 - y0 < MIN_CROP_SIZE:
        return None
    return (x0, y0, x1, y1)


# ----------------------------------------------------------------------
# 空白页尺寸
# ----------------------------------------------------------------------
def blank_page_size(paper: str, landscape: bool,
                    current: Optional[Tuple[float, float]] = None) -> Tuple[float, float]:
    """空白页尺寸（磅）。paper 为 PAPER_SIZES 的键，或 "same" 表示与当前页相同。"""
    if paper == "same":
        w, h = current or PAPER_SIZES["A4"]
    else:
        w, h = PAPER_SIZES.get(paper, PAPER_SIZES["A4"])
    w, h = float(w), float(h)
    if landscape != (w > h):
        w, h = h, w
    return (w, h)


# ----------------------------------------------------------------------
# 页面列表操作（插入 / 替换），返回新列表，不修改原列表
# ----------------------------------------------------------------------
def insert_pages(pages: Sequence, new_pages: Sequence, at: int) -> list:
    at = max(0, min(int(at), len(pages)))
    return list(pages[:at]) + list(new_pages) + list(pages[at:])


def replace_pages(pages: Sequence, targets: Sequence[int], new_pages: Sequence) -> Tuple[list, int]:
    """用 new_pages 替换 pages 中 targets 指定的页。

    * 数量相同：逐页替换，位置不变（targets 可以不连续）。
    * 数量不同：targets 必须是连续的一段，整段换成 new_pages。

    Returns:
        (新页面列表, 替换后第一页的索引)

    Raises:
        ValueError: 参数不合法。
    """
    targets = sorted(set(int(t) for t in targets))
    if not targets:
        raise ValueError("没有选择要替换的页面")
    if not new_pages:
        raise ValueError("没有选择用来替换的页面")
    if targets[0] < 0 or targets[-1] >= len(pages):
        raise ValueError("要替换的页码超出范围")
    result = list(pages)
    if len(targets) == len(new_pages):
        for t, p in zip(targets, new_pages):
            result[t] = p
        return result, targets[0]
    if targets != list(range(targets[0], targets[-1] + 1)):
        raise ValueError("页数不同时，要替换的页面必须是连续的一段（例如 3-5）")
    start, end = targets[0], targets[-1] + 1
    return result[:start] + list(new_pages) + result[end:], start
