"""
画布页面排版（纯 Python，不依赖 PyQt6，便于单独测试）。

支持 WPS 式阅读方式：
  * 单页 / 双页：每行放 1 页或 2 页（双页时左右并排）。
  * 连续阅读：所有页面上下连续排列，可以一直滚动；
    关闭时只显示当前这一页（双页时为当前这两页），翻页才换下一页。

坐标单位是“内容像素”：已按缩放比例换算，原点在整个内容区域的左上角，
画到屏幕上时再减去滚动位置（内容比窗口窄时水平居中）。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

PxRect = Tuple[float, float, float, float]   # x, y, w, h


class ViewLayout:
    """一次排版的结果。"""

    def __init__(self, rects: Dict[int, PxRect], content_w: float, content_h: float,
                 visible: List[int], row_tops: Optional[Dict[int, float]] = None,
                 row_heights: Optional[Dict[int, float]] = None):
        self.rects = rects            # 页面索引 → 在内容区域中的位置
        self.content_w = content_w
        self.content_h = content_h
        self.visible = visible        # 参与排版（会显示）的页面，按顺序
        self.row_tops = row_tops or {}  # 页面索引 → 所在行的顶部
        self.row_heights = row_heights or {}  # 页面索引 → 所在行的高度

    def rect(self, index: int) -> Optional[PxRect]:
        return self.rects.get(index)


def group_of(index: int, columns: int) -> int:
    columns = max(1, int(columns))
    return max(0, int(index)) // columns


def group_pages(index: int, columns: int, count: int) -> List[int]:
    """当前页所在的那一组（单页 1 页，双页 2 页）。"""
    columns = max(1, int(columns))
    start = group_of(index, columns) * columns
    return [i for i in range(start, min(start + columns, count))]


def compute_layout(sizes: Sequence[Tuple[float, float]], columns: int = 1,
                   continuous: bool = True, current: int = 0, gap: float = 20.0) -> ViewLayout:
    """按页面显示尺寸（像素）排版。

    每行的页面在行内垂直居中，整行在内容宽度内水平居中；
    每行下面留 gap 像素（与原来的连续单页排版一致，最后一行下面也留）。
    """
    columns = max(1, min(2, int(columns)))
    count = len(sizes)
    if count == 0:
        return ViewLayout({}, 0.0, 0.0, [])
    current = max(0, min(int(current), count - 1))
    visible = list(range(count)) if continuous else group_pages(current, columns, count)

    rows: List[List[int]] = []
    for i in visible:
        if not rows or len(rows[-1]) >= columns or group_of(i, columns) != group_of(rows[-1][0], columns):
            rows.append([i])
        else:
            rows[-1].append(i)

    row_w = []
    row_h = []
    for row in rows:
        row_w.append(sum(max(1.0, sizes[i][0]) for i in row) + gap * (len(row) - 1))
        row_h.append(max(max(1.0, sizes[i][1]) for i in row))
    content_w = max(row_w)

    rects: Dict[int, PxRect] = {}
    row_tops: Dict[int, float] = {}
    row_heights: Dict[int, float] = {}
    y = 0.0
    for row, rw, rh in zip(rows, row_w, row_h):
        x = (content_w - rw) / 2.0
        for i in row:
            w, h = max(1.0, sizes[i][0]), max(1.0, sizes[i][1])
            rects[i] = (x, y + (rh - h) / 2.0, w, h)
            row_tops[i] = y
            row_heights[i] = rh
            x += w + gap
        y += rh + gap
    return ViewLayout(rects, content_w, y, visible, row_tops, row_heights)


def page_at(layout: ViewLayout, x: float, y: float) -> int:
    """内容坐标 (x, y) 处的页面；落在页面之间时取最近的一页。没有页面时返回 -1。

    先看 y 落在哪一行（与原来单列时只按 y 找页的行为一致），再在该行里找最近的一页。
    """
    if not layout.visible:
        return -1
    best, best_d = -1, None
    for i in layout.visible:
        r = layout.rects[i]
        # 行优先：先比竖直方向的距离，再比水平方向
        top = layout.row_tops.get(i, r[1])
        bottom = top + layout.row_heights.get(i, r[3])
        dy = max(top - y, 0.0, y - bottom)
        dx = max(r[0] - x, 0.0, x - (r[0] + r[2]))
        d = (dy, dx)
        if best_d is None or d < best_d:
            best, best_d = i, d
    return best


def top_of(layout: ViewLayout, index: int) -> float:
    """页面所在行的顶部（翻到这一页时滚动到这里）。"""
    if index in layout.row_tops:
        return layout.row_tops[index]
    r = layout.rects.get(index)
    return r[1] if r is not None else 0.0
