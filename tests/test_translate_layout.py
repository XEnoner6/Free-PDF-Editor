"""
框选翻译的排版：文字行合成段落块、取底色和字色、逐字裁剪、多块成批翻译。
"""

import numpy as np
import pytest

from pdf_editor.core import offline_translate as ot
from pdf_editor.core.translate_layout import clip_line_from_chars, estimate_colors, group_lines


def test_wrapped_lines_form_one_paragraph():
    lines = [
        (10, 10, 300, 22, "Offline translation keeps your"),
        (10, 26, 280, 38, "documents private and needs no"),
        (10, 42, 120, 54, "network at all."),
    ]
    blocks = group_lines(lines)
    assert len(blocks) == 1
    assert blocks[0].lines == [l[4] for l in lines]
    assert (blocks[0].x0, blocks[0].y0, blocks[0].x1, blocks[0].y1) == (10, 10, 300, 54)


def test_complete_sentences_stay_on_their_own_line():
    lines = [(10, 10 + 18 * i, 300, 22 + 18 * i, f"Line {i} ends here.") for i in range(3)]
    blocks = group_lines(lines)
    assert [b.text for b in blocks] == [l[4] for l in lines]


def test_columns_and_headings_are_separate_blocks():
    lines = [
        (10, 10, 200, 40, "Big heading"),             # 大字号标题
        (10, 50, 120, 62, "left column text"),
        (300, 50, 420, 62, "right column text"),
        (10, 66, 120, 78, "continues here"),
    ]
    blocks = group_lines(lines)
    texts = sorted(b.text for b in blocks)
    assert texts == sorted(["Big heading", "left column text\ncontinues here", "right column text"])


def test_list_items_are_separate_blocks():
    lines = [
        (10, 10, 200, 22, "• Selectable Response Times:"),
        (24, 24, 120, 36, "– 10 µs, 50 µs"),
        (10, 38, 200, 50, "• Programmable Threshold:"),
        (24, 52, 220, 64, "– Adjust Using Single Resistor"),
    ]
    assert [b.text for b in group_lines(lines)] == [l[4] for l in lines]


def test_wrapped_list_item_stays_one_block():
    lines = [
        (24, 10, 240, 22, "– Disabled Input Bias Current: 500 nA"),
        (24, 24, 80, 36, "(Maximum)"),
        (10, 38, 200, 50, "• Open-Drain Output"),
    ]
    assert [b.text for b in group_lines(lines)] == [
        "– Disabled Input Bias Current: 500 nA\n(Maximum)", "• Open-Drain Output"]


def test_font_size_or_bold_change_starts_a_new_block():
    lines = [
        (10, 10, 120, 22, "Section Title", 11.0, True),
        (10, 24, 300, 34, "Body text that goes on and", 8.0, False),
        (10, 36, 300, 46, "continues on this line", 8.0, False),
    ]
    blocks = group_lines(lines)
    assert [b.text for b in blocks] == ["Section Title", "Body text that goes on and\ncontinues on this line"]
    assert blocks[0].bold and not blocks[1].bold


def test_split_marker_keeps_bullets_and_section_numbers_apart():
    assert ot.split_marker("• Servers") == ("• ", "Servers")
    assert ot.split_marker("– 10 µs, 50 µs") == ("– ", "10 µs, 50 µs")
    assert ot.split_marker("2 Applications") == ("2 ", "Applications")
    assert ot.split_marker("7.3 Recommended Operating Conditions")[0] == "7.3 "
    # 数值不是编号
    for t in ("2 mV, 4 mV, 8 mV", "5 V supply", "3.3 V rail", "Plain text"):
        assert ot.split_marker(t) == ("", t)


def test_ocr_pieces_on_one_row_are_joined():
    lines = [(10, 10, 60, 22, "Hello"), (66, 10, 120, 22, "world"), (10, 30, 40, 42, "中文"),
             (44, 30, 80, 42, "句子")]
    blocks = group_lines(lines)
    assert blocks[0].lines[0] == "Hello world"
    assert "中文句子" in blocks[-1].text


def test_estimate_colors_dark_text_on_light_background():
    img = np.full((40, 120, 3), 250, dtype=np.uint8)
    img[15:25, 10:110:3] = (30, 30, 120)          # 深蓝色“笔画”
    bg, fg = estimate_colors(img, (5, 10, 115, 30))
    assert min(bg) > 240
    assert fg[2] > fg[0] and max(fg) < 140


def test_estimate_colors_light_text_on_dark_background():
    img = np.full((40, 120, 3), 20, dtype=np.uint8)
    img[15:25, 10:110:3] = 235
    bg, fg = estimate_colors(img, (5, 10, 115, 30))
    assert max(bg) < 40 and min(fg) > 180


def test_clip_line_keeps_only_characters_inside():
    chars = [(10 + 8 * i, 10, 18 + 8 * i, 22, c) for i, c in enumerate("abcdefgh")]
    line = clip_line_from_chars(chars, (0, 0, 42, 40))
    assert line is not None and line[4] == "abcd"
    assert clip_line_from_chars(chars, (200, 0, 300, 40)) is None


@pytest.mark.skipif(not ot.is_installed(("en", "zh")), reason="没有装英译中离线模型")
def test_translate_many_keeps_blocks_apart_and_caches():
    texts = ["The weather is nice today.", "Close the box to restore the original."]
    outs, direction = ot.translate_many(texts, None)
    assert direction == "en→zh" and len(outs) == 2 and all(outs)
    again, _ = ot.translate_many(texts, None)
    assert again == outs
