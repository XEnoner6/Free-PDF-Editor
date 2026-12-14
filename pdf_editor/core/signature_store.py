"""
手写签名（不是数字证书签名）：保存、读取、删除常用签名，以及签名图片的处理。

签名以透明背景 PNG 保存在应用配置目录下的 signatures 文件夹里，下次可以直接选用。
放到页面上时就是一张普通图片，保存时写进 PDF 页面内容。

本模块不依赖 PyQt6 / PyMuPDF；去白底用 Pillow（没有 Pillow 时由界面层用 QImage 处理）。
"""

from __future__ import annotations

import io
import math
import os
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

SIGN_DIR_NAME = "signatures"
MAX_SAVED = 30


# ----------------------------------------------------------------------
# 存储
# ----------------------------------------------------------------------
def default_config_dir(app_name: str = "PDFEditor") -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", os.path.expanduser("~")))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / app_name


class SignatureStore:
    """常用签名列表（最新的在前）。"""

    def __init__(self, config_dir: Optional[Path] = None):
        self.folder = Path(config_dir or default_config_dir()) / SIGN_DIR_NAME

    def list(self) -> List[Path]:
        if not self.folder.is_dir():
            return []
        files = [p for p in self.folder.glob("*.png") if p.is_file()]
        files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
        return files

    def add(self, png: bytes) -> Path:
        if not png:
            raise ValueError("签名图片为空")
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        path = self.folder / f"签名_{stamp}.png"
        n = 1
        while path.exists():
            n += 1
            path = self.folder / f"签名_{stamp}_{n}.png"
        path.write_bytes(png)
        # 只保留最近的若干个
        for old in self.list()[MAX_SAVED:]:
            try:
                old.unlink()
            except OSError:
                pass
        return path

    def delete(self, path) -> bool:
        p = Path(path)
        try:
            if p.parent.resolve() != self.folder.resolve():
                return False
            p.unlink()
            return True
        except OSError:
            return False

    def touch(self, path) -> None:
        """用过的签名排到前面。"""
        try:
            os.utime(path, None)
        except OSError:
            pass


# ----------------------------------------------------------------------
# 笔迹平滑
# ----------------------------------------------------------------------
Point2 = Tuple[float, float]


def thin_points(points: Sequence[Point2], min_dist: float = 1.0) -> List[Point2]:
    """去掉挨得太近的点（鼠标抖动）。"""
    out: List[Point2] = []
    for p in points:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) >= min_dist:
            out.append((float(p[0]), float(p[1])))
    if points and out and tuple(points[-1]) != out[-1]:
        out.append((float(points[-1][0]), float(points[-1][1])))
    return out


def smooth_stroke(points: Sequence[Point2], iterations: int = 2) -> List[Point2]:
    """Chaikin 角切割：让折线变成圆滑的笔画，首尾点不动。"""
    pts = [tuple(map(float, p)) for p in points]
    if len(pts) < 3:
        return list(pts)
    for _ in range(max(0, iterations)):
        new = [pts[0]]
        for (x0, y0), (x1, y1) in zip(pts[:-1], pts[1:]):
            new.append((0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1))
            new.append((0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1))
        new.append(pts[-1])
        pts = new
    return pts


def strokes_bounds(strokes: Sequence[Sequence[Point2]], pad: float = 0.0) -> Optional[Tuple[float, float, float, float]]:
    xs = [p[0] for s in strokes for p in s]
    ys = [p[1] for s in strokes for p in s]
    if not xs:
        return None
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


# ----------------------------------------------------------------------
# 图片：去白底、裁掉空白
# ----------------------------------------------------------------------
def remove_background(data: bytes, threshold: int = 225, soft: int = 25,
                      max_side: int = 1600) -> bytes:
    """把接近白色的背景变成透明，裁掉四周空白，返回 PNG。需要 Pillow。

    threshold 以上（亮度）的像素完全透明；threshold - soft 到 threshold 之间逐渐透明，
    笔画边缘不会出现锯齿白边。
    """
    from PIL import Image

    img = Image.open(io.BytesIO(data))
    img.load()
    img = img.convert("RGBA")
    if max(img.size) > max_side:
        scale = max_side / float(max(img.size))
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                         Image.LANCZOS)
    gray = img.convert("L")
    lo = max(0, threshold - max(1, soft))
    span = float(max(1, threshold - lo))

    def alpha_of(v: int) -> int:
        if v >= threshold:
            return 0
        if v <= lo:
            return 255
        return int(round(255 * (threshold - v) / span))

    mask = gray.point([alpha_of(v) for v in range(256)])
    r, g, b, a = img.split()
    from PIL import ImageChops
    a = ImageChops.multiply(a, mask)
    img = Image.merge("RGBA", (r, g, b, a))
    box = a.getbbox()
    if box:
        x0, y0, x1, y1 = box
        pad = 4
        img = img.crop((max(0, x0 - pad), max(0, y0 - pad),
                        min(img.width, x1 + pad), min(img.height, y1 + pad)))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def png_size(data: bytes) -> Optional[Tuple[int, int]]:
    """读 PNG 头里的宽高（不需要 Pillow）。"""
    if not data or len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w = int.from_bytes(data[16:20], "big")
    h = int.from_bytes(data[20:24], "big")
    return (w, h) if w > 0 and h > 0 else None


def place_rect(img_w: float, img_h: float, x: float, y: float,
               drag: Optional[Sequence[float]] = None,
               default_width: float = 120.0) -> Tuple[float, float, float, float]:
    """签名放到页面上的外框（磅）。拖出了框就按框的宽度（保持比例），否则以点击处为中心放默认宽度。"""
    ratio = (img_h / img_w) if img_w > 0 and img_h > 0 else 0.4
    if drag is not None:
        x0, y0, x1, y1 = drag
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        if x1 - x0 >= 8:
            w = x1 - x0
            h = w * ratio
            if y1 - y0 >= 8 and h > y1 - y0:
                h = y1 - y0
                w = h / ratio
            return (x0, y0, w, h)
    w = default_width
    h = w * ratio
    return (x - w / 2, y - h / 2, w, h)


__all__ = [
    "SignatureStore", "default_config_dir", "thin_points", "smooth_stroke",
    "strokes_bounds", "remove_background", "png_size", "place_rect",
]
