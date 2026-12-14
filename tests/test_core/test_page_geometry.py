"""
test_page_geometry.py - 页码范围、裁剪边距换算、空白页尺寸、插入 / 替换页面列表，
以及画布的单页 / 双页 / 连续排版（纯 Python，不需要 PyMuPDF / PyQt6）。

两个模块按文件路径直接加载，不经过 pdf_editor.core / pdf_editor.ui 包
（包的 __init__ 会导入 pikepdf、PyQt6）。
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pg = _load("page_geometry_under_test", "pdf_editor/core/page_geometry.py")
vl = _load("view_layout_under_test", "pdf_editor/ui/view_layout.py")


class _Rect:
    def __init__(self, x0, y0, x1, y1):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1


class _FitzPage:
    def __init__(self, w, h, rotation=0):
        self.rect = _Rect(0, 0, w, h)
        self.rotation = rotation


class _Page:
    def __init__(self, media_box=(0, 0, 100, 200), fitz_page=None, view_crop=None, rotation=0):
        self.media_box = media_box
        self._fitz_page = fitz_page
        self.view_crop = view_crop
        self.rotation = rotation


def _close(a, b):
    return all(abs(x - y) < 1e-6 for x, y in zip(a, b))


class TestPageRange:
    def test_mixed(self):
        assert pg.parse_page_range("1-3,5", 10) == [0, 1, 2, 4]

    def test_chinese_separators_and_dedupe(self):
        assert pg.parse_page_range("2，2、4", 5) == [1, 3]

    def test_all(self):
        assert pg.parse_page_range("全部", 3) == [0, 1, 2]
        assert pg.parse_page_range("", 2) == [0, 1]

    def test_open_ended(self):
        assert pg.parse_page_range("3-", 4) == [2, 3]

    @pytest.mark.parametrize("text", ["0", "11", "a", "1-x"])
    def test_invalid(self, text):
        with pytest.raises(ValueError):
            pg.parse_page_range(text, 10)

    def test_format(self):
        assert pg.format_page_range([0, 1, 2, 4, 6, 7]) == "1-3,5,7-8"


class TestBoxes:
    def test_full_box_prefers_fitz_rect(self):
        page = _Page(media_box=(0, 0, 999, 999), fitz_page=_FitzPage(300, 400))
        assert pg.full_box(page) == (0, 0, 300, 400)

    def test_full_box_new_page(self):
        assert pg.full_box(_Page(media_box=(0, 0, 50, 60))) == (0, 0, 50, 60)

    def test_display_box_uses_crop(self):
        page = _Page(view_crop=(10, 20, 60, 120))
        assert pg.display_box(page) == (10, 20, 60, 120)

    def test_extra_rotation(self):
        page = _Page(fitz_page=_FitzPage(10, 10, rotation=90), rotation=180)
        assert pg.extra_rotation(page) == 90
        assert pg.extra_rotation(_Page(rotation=270)) == 270


class TestCropMargins:
    FULL = (0.0, 0.0, 100.0, 200.0)

    def test_zero_margins_mean_no_crop(self):
        assert pg.margins_to_crop(self.FULL, (0, 0, 0, 0)) is None

    def test_unrotated(self):
        crop = pg.margins_to_crop(self.FULL, (10, 5, 20, 15))   # 上 右 下 左
        assert _close(crop, (15, 10, 95, 180))

    @pytest.mark.parametrize("rot", [0, 90, 180, 270])
    def test_round_trip(self, rot):
        margins = (10, 5, 20, 15)
        crop = pg.margins_to_crop(self.FULL, margins, rot)
        assert _close(pg.crop_to_margins(self.FULL, crop, rot), margins)

    def test_rotated_90_top_is_base_left(self):
        # 顺时针转 90° 后，屏幕上的“上边”是原页面的左边
        crop = pg.margins_to_crop(self.FULL, (10, 0, 0, 0), 90)
        assert _close(crop, (10, 0, 100, 200))

    def test_too_large(self):
        with pytest.raises(ValueError):
            pg.margins_to_crop(self.FULL, (0, 60, 0, 40))

    def test_negative(self):
        with pytest.raises(ValueError):
            pg.margins_to_crop(self.FULL, (-1, 0, 0, 0))

    def test_display_rect_to_base_rotations(self):
        box = (0.0, 0.0, 100.0, 200.0)
        # 显示坐标中左上角的小块
        assert _close(pg.display_rect_to_base((0, 0, 10, 20), 0, box), (0, 0, 10, 20))
        assert _close(pg.display_rect_to_base((0, 0, 10, 20), 90, box), (0, 190, 20, 200))
        assert _close(pg.display_rect_to_base((0, 0, 10, 20), 180, box), (90, 180, 100, 200))
        assert _close(pg.display_rect_to_base((0, 0, 10, 20), 270, box), (80, 0, 100, 10))

    def test_display_rect_offset_box(self):
        box = (5.0, 7.0, 105.0, 207.0)
        assert _close(pg.display_rect_to_base((1, 2, 3, 4), 0, box), (6, 9, 8, 11))

    def test_clamp(self):
        assert pg.clamp_box((-10, -10, 50, 50), (0, 0, 100, 100)) == (0, 0, 50, 50)
        assert pg.clamp_box((95, 95, 200, 200), (0, 0, 100, 100)) is None


class TestBlankPage:
    def test_paper(self):
        assert pg.blank_page_size("A4", False) == pg.PAPER_SIZES["A4"]
        w, h = pg.blank_page_size("A3", True)
        assert w > h

    def test_same_as_current_follows_orientation(self):
        assert pg.blank_page_size("same", True, (300, 200)) == (300, 200)
        assert pg.blank_page_size("same", False, (300, 200)) == (200, 300)


class TestPageLists:
    def test_insert(self):
        assert pg.insert_pages(["a", "b"], ["x", "y"], 1) == ["a", "x", "y", "b"]
        assert pg.insert_pages(["a"], ["x"], 99) == ["a", "x"]

    def test_replace_same_count_keeps_positions(self):
        pages, first = pg.replace_pages(list("abcde"), [1, 3], ["X", "Y"])
        assert pages == ["a", "X", "c", "Y", "e"] and first == 1

    def test_replace_block_different_count(self):
        pages, first = pg.replace_pages(list("abcde"), [1, 2, 3], ["X"])
        assert pages == ["a", "X", "e"] and first == 1

    def test_replace_non_contiguous_different_count(self):
        with pytest.raises(ValueError):
            pg.replace_pages(list("abcde"), [0, 2], ["X"])


class TestViewLayout:
    SIZES = [(100, 200), (100, 150), (120, 200)]

    def test_single_continuous_matches_old_stacking(self):
        lay = vl.compute_layout(self.SIZES, 1, True, 0, 20)
        assert lay.rects[0][1] == 0
        assert lay.rects[1][1] == 220
        assert lay.rects[2][1] == 390
        assert lay.content_h == 610   # 最后一页下面也留间距
        assert lay.content_w == 120

    def test_two_columns(self):
        lay = vl.compute_layout(self.SIZES, 2, True, 0, 20)
        assert lay.rects[0][:2] == (0.0, 0.0)
        assert lay.rects[1][0] == 120          # 左页宽 100 + 间距 20
        assert lay.rects[1][1] == 25           # 行内垂直居中
        assert lay.rects[2][1] == 220          # 第二行
        assert vl.top_of(lay, 1) == 0          # 翻到右页时滚到这一行顶部

    def test_single_page_mode_shows_only_current_group(self):
        lay = vl.compute_layout(self.SIZES, 1, False, 1, 20)
        assert lay.visible == [1] and lay.rects[1][1] == 0
        lay = vl.compute_layout(self.SIZES, 2, False, 1, 20)
        assert lay.visible == [0, 1]
        lay = vl.compute_layout(self.SIZES, 2, False, 2, 20)
        assert lay.visible == [2]

    def test_hit_testing(self):
        lay = vl.compute_layout(self.SIZES, 2, True, 0, 20)
        assert vl.page_at(lay, 150, 10) == 1     # 右页上方的空白处也算右页
        assert vl.page_at(lay, 10, 30) == 0
        assert vl.page_at(lay, 110, 100) == 0    # 两页之间，离左页近
        assert vl.page_at(lay, 60, 300) == 2
        assert vl.page_at(lay, 60, 9999) == 2

    def test_empty(self):
        lay = vl.compute_layout([], 2, True, 0, 20)
        assert vl.page_at(lay, 0, 0) == -1
