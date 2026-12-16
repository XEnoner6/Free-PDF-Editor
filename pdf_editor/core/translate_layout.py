"""
框选翻译的排版：把读出 / 识别出的文字行合成段落块，并估计每块的底色和字色，
好让译文直接盖在原文的位置上（像常见翻译软件的“实时框选翻译”那样）。

坐标单位由调用方决定（PDF 页面用 pt，屏幕用逻辑像素），这里只做几何计算。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

Line = Tuple[float, float, float, float, str]     # x0, y0, x1, y1, 文字
RGB = Tuple[int, int, int]

_CJK = re.compile(r"[㐀-鿿豈-﫿　-〿＀-￯]")


@dataclass
class TextBlock:
    """一个段落块：若干相邻的文字行。"""
    x0: float
    y0: float
    x1: float
    y1: float
    lines: List[str] = field(default_factory=list)
    line_height: float = 0.0
    translated: str = ""
    bg: RGB = (255, 255, 255)
    fg: RGB = (0, 0, 0)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


def _joiner(a: str, b: str) -> str:
    """同一行的两段文字怎么接：中文之间不加空格。"""
    if not a or not b:
        return ""
    if _CJK.match(a[-1]) and _CJK.match(b[0]):
        return ""
    return " "


def _merge_rows(lines: Sequence[Line]) -> List[list]:
    """识字常把一行切成几段：同一行上挨得近的段先接成一行。"""
    rows: List[list] = []
    for x0, y0, x1, y1, txt in sorted(lines, key=lambda l: (l[1], l[0])):
        h = y1 - y0
        cy = (y0 + y1) / 2
        hit = None
        for r in reversed(rows[-6:]):
            rh = r[3] - r[1]
            if abs(cy - (r[1] + r[3]) / 2) < 0.5 * min(h, rh):
                gap = x0 - r[2]
                if -0.5 * h < gap < 1.5 * max(h, rh):
                    hit = r
                    break
        if hit is None:
            rows.append([x0, y0, x1, y1, txt])
        else:
            hit[4] = hit[4] + _joiner(hit[4], txt) + txt
            hit[0], hit[1] = min(hit[0], x0), min(hit[1], y0)
            hit[2], hit[3] = max(hit[2], x1), max(hit[3], y1)
    return rows


_SENTENCE_END = tuple(".!?。！？;；:：…\"”'’)）")


def _ends_sentence(text: str) -> bool:
    t = text.rstrip()
    return bool(t) and t.endswith(_SENTENCE_END)


def group_lines(lines: Sequence[Line]) -> List[TextBlock]:
    """把文字行合成段落块：上下相邻、左右对得上、字号相近的行算同一段。
    表格的不同列、离得远的标题等各自成块；上一行已经是完整的一句（以句号等结尾）时，
    下一行另起一块——列表、字幕、菜单这类逐行的文字，译文也逐行对齐在原来的位置上。"""
    good = [l for l in lines if str(l[4]).strip() and l[2] > l[0] and l[3] > l[1]]
    rows = sorted(_merge_rows(good), key=lambda r: (r[1], r[0]))
    blocks: List[TextBlock] = []
    for x0, y0, x1, y1, txt in rows:
        h = y1 - y0
        target = None
        for b in reversed(blocks[-8:]):
            bh = b.line_height or h
            gap = y0 - b.y1
            overlap = min(b.x1, x1) - max(b.x0, x0)
            if (-0.35 * h < gap < 0.9 * max(h, bh)
                    and overlap > 0.3 * min(x1 - x0, b.width)
                    and 0.65 < h / bh < 1.55):
                if not _ends_sentence(b.lines[-1]):
                    target = b
                break
        if target is None:
            blocks.append(TextBlock(x0, y0, x1, y1, [txt.strip()], h))
        else:
            n = len(target.lines)
            target.lines.append(txt.strip())
            target.line_height = (target.line_height * n + h) / (n + 1)
            target.x0, target.y0 = min(target.x0, x0), min(target.y0, y0)
            target.x1, target.y1 = max(target.x1, x1), max(target.y1, y1)
    blocks.sort(key=lambda b: (b.y0, b.x0))
    return blocks


def _luma(c: Sequence[float]) -> float:
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def estimate_colors(img, box: Tuple[float, float, float, float]) -> Tuple[RGB, RGB]:
    """估计图片中 box（像素坐标）这块文字的底色和字色。

    底色取区域里最多的颜色（文字笔画只占少数像素）；字色取与底色差别最大的那部分像素的平均色。
    两者太接近（例如认错了块）时，字色按底色深浅取黑或白，保证看得清。
    """
    import numpy as np
    h, w = img.shape[:2]
    x0 = max(0, int(box[0]) - 2)
    y0 = max(0, int(box[1]) - 2)
    x1 = min(w, int(box[2] + 0.999) + 2)
    y1 = min(h, int(box[3] + 0.999) + 2)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return (255, 255, 255), (0, 0, 0)
    region = np.ascontiguousarray(img[y0:y1, x0:x1, :3]).reshape(-1, 3).astype(np.int32)
    q = region // 16
    keys = q[:, 0] * 256 + q[:, 1] * 16 + q[:, 2]
    top = int(np.bincount(keys, minlength=4096).argmax())
    bg = region[keys == top].mean(axis=0)
    dist = np.abs(region - bg).sum(axis=1)
    far = region[dist >= max(48, np.percentile(dist, 92))]
    if len(far) >= 3:
        fg = far.mean(axis=0)
    else:
        fg = np.array([0, 0, 0]) if _luma(bg) > 128 else np.array([255, 255, 255])
    if abs(_luma(fg) - _luma(bg)) < 70:
        fg = np.array([20, 20, 20]) if _luma(bg) > 128 else np.array([245, 245, 245])
    to_rgb = lambda a: tuple(int(max(0, min(255, round(v)))) for v in a)  # noqa: E731
    return to_rgb(bg), to_rgb(fg)


def clip_line_from_chars(chars: Sequence[Tuple[float, float, float, float, str]],
                         clip: Tuple[float, float, float, float]) -> Optional[Line]:
    """一行文字里落在 clip 内的字（以字的中心为准）拼成一行，返回这部分的外框和文字。"""
    cx0, cy0, cx1, cy1 = clip
    keep = [c for c in chars
            if cx0 <= (c[0] + c[2]) / 2 <= cx1 and cy0 <= (c[1] + c[3]) / 2 <= cy1]
    if not keep:
        return None
    text = "".join(c[4] for c in keep).strip()
    if not text:
        return None
    return (min(c[0] for c in keep), min(c[1] for c in keep),
            max(c[2] for c in keep), max(c[3] for c in keep), text)


__all__ = ["TextBlock", "Line", "group_lines", "estimate_colors", "clip_line_from_chars"]
