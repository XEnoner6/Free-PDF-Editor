"""
test_signature_store.py - 常用签名的保存 / 删除、笔迹平滑、去白底、放置大小。

模块按文件路径加载，不经过 pdf_editor.core 包（包的 __init__ 会导入 pikepdf）。
"""

import importlib.util
import io
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("signature_store_under_test",
                                               ROOT / "pdf_editor/core/signature_store.py")
ss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ss)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (40).to_bytes(4, "big") + (10).to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"


def test_store_add_list_delete(tmp_path):
    store = ss.SignatureStore(tmp_path)
    assert store.list() == []
    p1 = store.add(PNG)
    p2 = store.add(PNG + b"x")
    assert p1 != p2 and p1.parent == tmp_path / "signatures"
    assert set(store.list()) == {p1, p2}
    # 只能删签名文件夹里的文件
    outside = tmp_path / "other.png"
    outside.write_bytes(PNG)
    assert not store.delete(outside) and outside.exists()
    assert store.delete(p1) and not p1.exists()
    with pytest.raises(ValueError):
        store.add(b"")


def test_store_touch_moves_to_front(tmp_path):
    store = ss.SignatureStore(tmp_path)
    a = store.add(PNG)
    b = store.add(PNG)
    old = time.time() - 100
    import os
    os.utime(a, (old, old))
    os.utime(b, (old + 1, old + 1))
    assert store.list()[0] == b
    store.touch(a)
    assert store.list()[0] == a


def test_smoothing_helpers():
    pts = [(0, 0), (0.2, 0), (10, 0), (10, 10)]
    thin = ss.thin_points(pts, 1.0)
    assert thin[0] == (0, 0) and thin[-1] == (10, 10) and (0.2, 0) not in thin
    smooth = ss.smooth_stroke(thin)
    assert smooth[0] == thin[0] and smooth[-1] == thin[-1] and len(smooth) > len(thin)
    assert ss.strokes_bounds([[(1, 2), (3, 4)], [(-1, 5)]], pad=1) == (-2, 1, 4, 6)
    assert ss.strokes_bounds([]) is None


def test_png_size_and_place_rect():
    assert ss.png_size(PNG) == (40, 10)
    assert ss.png_size(b"nope") is None
    # 单击：以点击处为中心，默认宽度，保持比例
    assert ss.place_rect(40, 10, 100, 100) == (40, 85, 120, 30)
    # 拖框：按宽度，太高时按高度
    assert ss.place_rect(40, 10, 0, 0, (0, 0, 80, 100)) == (0, 0, 80, 20)
    assert ss.place_rect(40, 10, 0, 0, (0, 0, 80, 10)) == (0, 0, 40, 10)


def test_remove_background_makes_white_transparent():
    Image = pytest.importorskip("PIL.Image")
    img = Image.new("RGB", (60, 40), (255, 255, 255))
    for x in range(20, 40):
        for y in range(15, 25):
            img.putpixel((x, y), (10, 10, 10))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    out = Image.open(io.BytesIO(ss.remove_background(buf.getvalue())))
    assert out.mode == "RGBA"
    # 四周空白裁掉（留 4 像素边）
    assert out.size[0] <= 30 and out.size[1] <= 20
    assert out.getpixel((0, 0))[3] == 0
    cx, cy = out.size[0] // 2, out.size[1] // 2
    assert out.getpixel((cx, cy))[3] == 255
