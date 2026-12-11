"""
test_form_data.py - 表单填写 / 清除 / 导出导入的纯 Python 逻辑（不需要 PyMuPDF / PyQt6）。

模块按文件路径加载，不经过 pdf_editor.core 包（包的 __init__ 会导入 pikepdf）。
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("form_data_under_test", ROOT / "pdf_editor/core/form_data.py")
fd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fd)


class F:
    def __init__(self, ftype, name, value="", on_state="Yes", read_only=False):
        self.field_type = ftype
        self.field_name = name
        self.default_value = value
        self.on_state = on_state
        self.read_only = read_only


def apply(changes):
    for it, v in changes:
        it.default_value = v


def test_is_off_and_read_check_state():
    assert fd.is_off(None) and fd.is_off("Off") and fd.is_off("") and fd.is_off(False)
    assert not fd.is_off("Yes") and not fd.is_off(True)
    assert fd.read_check_state("Yes", "Yes", "checkbox")
    assert fd.read_check_state("/On", "On", "checkbox")
    assert not fd.read_check_state("Off", "Yes", "checkbox")
    # 单选按钮：PyMuPDF 返回整组的值，要和自己的导出值比较
    assert fd.read_check_state("B", "B", "radio")
    assert not fd.read_check_state("A", "B", "radio")


def test_text_fill_changes_same_name_together():
    a, b, c = F("text", "姓名"), F("text", "姓名"), F("text", "地址")
    ch = fd.fill_changes([a, b, c], a, "张三")
    assert {id(it) for it, _ in ch} == {id(a), id(b)}
    apply(ch)
    assert fd.fill_changes([a, b, c], a, "张三") == []


def test_checkbox_toggle_uses_on_state():
    a = F("checkbox", "同意", "Off", on_state="On")
    apply(fd.fill_changes([a], a, True))
    assert a.default_value == "On"
    apply(fd.fill_changes([a], a, False))
    assert a.default_value == "Off"


def test_radio_group_is_exclusive():
    r1, r2, r3 = F("radio", "性别", "Off", "男"), F("radio", "性别", "女", "女"), F("radio", "其它", "Off", "x")
    apply(fd.fill_changes([r1, r2, r3], r1, True))
    assert (r1.default_value, r2.default_value, r3.default_value) == ("男", "Off", "Off")


def test_reset_skips_read_only_and_signature():
    t = F("text", "a", "x")
    ro = F("text", "b", "keep", read_only=True)
    cb = F("checkbox", "c", "Yes")
    sig = F("signature", "s", "")
    apply(fd.reset_changes([t, ro, cb, sig]))
    assert (t.default_value, ro.default_value, cb.default_value) == ("", "keep", "Off")


def test_export_import_round_trip():
    items = [F("text", "姓名", "李四"), F("checkbox", "同意", "Yes"),
             F("radio", "性别", "Off", "男"), F("radio", "性别", "女", "女"),
             F("combobox", "城市", "北京")]
    data = fd.loads(fd.dumps(fd.export_values(items)))
    assert data == {"姓名": "李四", "同意": True, "性别": "女", "城市": "北京"}

    fresh = [F("text", "姓名"), F("checkbox", "同意", "Off"),
             F("radio", "性别", "Off", "男"), F("radio", "性别", "Off", "女"),
             F("combobox", "城市", "")]
    changes, missing = fd.import_changes(fresh, dict(data, 不存在="1"))
    apply(changes)
    assert missing == ["不存在"]
    assert fd.export_values(fresh) == {"姓名": "李四", "同意": True, "性别": "女", "城市": "北京"}


def test_loads_accepts_plain_dict_and_rejects_garbage():
    assert fd.loads('{"a": 1, "b": null, "c": [1, 2]}') == {"a": "1", "b": None, "c": "1, 2"}
    with pytest.raises(ValueError):
        fd.loads("not json")
    with pytest.raises(ValueError):
        fd.loads("[1, 2]")


def test_names_options_and_rects():
    assert fd.unique_name(["文本框1", "文本框2"], "text") == "文本框3"
    assert fd.parse_options(" A\n\nB\nA \n") == ["A", "B"]
    assert fd.default_rect("checkbox", 10, 20, (10, 20, 40, 30)) == (10, 20, 10, 10)
    assert fd.default_rect("text", 10, 20, (40, 60, 10, 20)) == (10, 20, 30, 40)
    w, h = fd.DEFAULT_SIZES["text"]
    assert fd.default_rect("text", 5, 6, (5, 6, 7, 7)) == (5, 6, w, h)
