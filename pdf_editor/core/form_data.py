"""
表单数据的纯逻辑部分（不依赖 PyQt6 / PyMuPDF，便于单独测试）。

处理的对象只要有这些属性即可（FormFieldItem 就满足）：
field_type, field_name, default_value, on_state, options, read_only。

- 勾选状态的换算（复选框 / 单选按钮的值是导出值或 "Off"）
- 填写一个域时，同名的域一起变（同一个域在多页出现）；单选按钮同组互斥
- 清除表单、导出 / 导入表单数据（JSON）
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

OFF = "Off"
CHECK_TYPES = ("checkbox", "radio")
TEXT_TYPES = ("text", "combobox", "listbox")
FILLABLE_TYPES = CHECK_TYPES + TEXT_TYPES

DATA_FORMAT = "pdf-form-data"
DATA_VERSION = 1

# 设计新表单域时的默认大小（磅）与默认名称前缀
DEFAULT_SIZES = {
    "text": (150.0, 22.0),
    "checkbox": (14.0, 14.0),
    "radio": (14.0, 14.0),
    "combobox": (150.0, 22.0),
    "listbox": (150.0, 60.0),
}
NAME_PREFIX = {
    "text": "文本框",
    "checkbox": "复选框",
    "radio": "单选按钮",
    "combobox": "下拉列表",
    "listbox": "列表框",
}
TYPE_LABELS = {
    "text": "文本框",
    "checkbox": "复选框",
    "radio": "单选按钮",
    "combobox": "下拉列表",
    "listbox": "列表框",
    "signature": "数字签名域",
    "button": "按钮",
}


# ----------------------------------------------------------------------
# 勾选状态
# ----------------------------------------------------------------------
def is_off(value: Any) -> bool:
    if value is None or value is False:
        return True
    if value is True:
        return False
    return str(value).strip() in ("", "Off", "off", "OFF", "False", "false", "0", "No", "no")


def read_check_state(raw_value: Any, on_state: str, field_type: str = "checkbox") -> bool:
    """把 PDF 里读出的值换算成是否选中。

    PyMuPDF 对单选按钮返回的是整组的值（选中那一项的导出值），所以必须和
    这个按钮自己的导出值比较；复选框的值一般就是自己的导出值或 Off。
    """
    if raw_value is True:
        return True
    if is_off(raw_value):
        return False
    text = str(raw_value).lstrip("/")
    on = (on_state or "").lstrip("/")
    if field_type == "radio":
        return bool(on) and text == on
    return not on or text == on or field_type == "checkbox"


def check_value(item, checked: bool) -> str:
    """复选框 / 单选按钮选中或取消时应写入的值。"""
    return (getattr(item, "on_state", "") or "Yes") if checked else OFF


def is_checked(item) -> bool:
    return not is_off(getattr(item, "default_value", None))


# ----------------------------------------------------------------------
# 填写
# ----------------------------------------------------------------------
def _same_field(a, b) -> bool:
    return (a.field_type == b.field_type and (a.field_name or "") == (b.field_name or "")
            and bool(a.field_name))


def fill_changes(all_items: Iterable, target, new_value: Any) -> List[Tuple[Any, str]]:
    """填写 target 后需要改变的 (域, 新值) 列表（只含真正变化的）。

    - 文本框 / 下拉列表 / 列表框：同名同类型的域一起改（同一个域的多个位置）。
    - 复选框：同名的一起勾选 / 取消；new_value 可以是 bool 或导出值。
    - 单选按钮：选中这一个，同组（同名）的其它按钮取消；导出值相同的按钮一起选中。
    """
    items = list(all_items)
    if target not in items:
        items.append(target)
    ftype = target.field_type
    changes: List[Tuple[Any, str]] = []

    def put(item, value):
        if str(item.default_value if item.default_value is not None else "") != str(value):
            changes.append((item, value))

    if ftype in TEXT_TYPES:
        value = "" if new_value is None else str(new_value)
        for it in items:
            if it is target or _same_field(it, target):
                put(it, value)
    elif ftype == "checkbox":
        checked = new_value if isinstance(new_value, bool) else not is_off(new_value)
        for it in items:
            if it is target or _same_field(it, target):
                put(it, check_value(it, checked))
    elif ftype == "radio":
        checked = new_value if isinstance(new_value, bool) else not is_off(new_value)
        group = [it for it in items if it is target or _same_field(it, target)]
        if not checked:
            put(target, OFF)
        else:
            on = target.on_state or "Yes"
            for it in group:
                # 导出值相同的按钮在 PDF 里本来就是一起选中的
                put(it, check_value(it, it is target or (it.on_state or "Yes") == on))
    return changes


def reset_changes(items: Iterable) -> List[Tuple[Any, str]]:
    """清除表单：文本清空，勾选取消。只读域和数字签名域不动。"""
    changes = []
    for it in items:
        if getattr(it, "read_only", False) or it.field_type not in FILLABLE_TYPES:
            continue
        new = OFF if it.field_type in CHECK_TYPES else ""
        if str(it.default_value or "") != new:
            changes.append((it, new))
    return changes


# ----------------------------------------------------------------------
# 导出 / 导入
# ----------------------------------------------------------------------
def export_values(items: Iterable) -> Dict[str, Any]:
    """{域名: 值}。复选框为 true/false；单选按钮组为选中项的导出值（没选为空字符串）。"""
    data: Dict[str, Any] = {}
    for it in items:
        name = it.field_name or ""
        if not name or it.field_type not in FILLABLE_TYPES:
            continue
        if it.field_type == "checkbox":
            data[name] = bool(data.get(name)) or is_checked(it)
        elif it.field_type == "radio":
            if is_checked(it):
                data[name] = it.on_state or "Yes"
            else:
                data.setdefault(name, "")
        else:
            data.setdefault(name, "" if it.default_value is None else str(it.default_value))
    return data


def import_changes(items: Iterable, values: Dict[str, Any]) -> Tuple[List[Tuple[Any, str]], List[str]]:
    """按 {域名: 值} 填表。返回 (变化列表, 文档里找不到的域名)。"""
    items = list(items)
    by_name: Dict[str, List[Any]] = {}
    for it in items:
        if it.field_name and it.field_type in FILLABLE_TYPES:
            by_name.setdefault(it.field_name, []).append(it)
    changes: List[Tuple[Any, str]] = []
    missing: List[str] = []
    for name, value in values.items():
        group = by_name.get(name)
        if not group:
            missing.append(name)
            continue
        group = [g for g in group if not getattr(g, "read_only", False)]
        if not group:
            continue
        ftype = group[0].field_type
        if ftype == "radio":
            wanted = "" if value is None or value is False else str(value)
            for it in group:
                on = (it.on_state or "Yes")
                new = on if (wanted and (wanted == on or value is True and it is group[0])) else OFF
                if str(it.default_value or "") != new:
                    changes.append((it, new))
        elif ftype == "checkbox":
            checked = value if isinstance(value, bool) else not is_off(value)
            for it in group:
                new = check_value(it, checked)
                if str(it.default_value or "") != new:
                    changes.append((it, new))
        else:
            new = "" if value is None else str(value)
            for it in group:
                if str(it.default_value or "") != new:
                    changes.append((it, new))
    return changes, missing


def dumps(values: Dict[str, Any]) -> str:
    return json.dumps({"format": DATA_FORMAT, "version": DATA_VERSION, "fields": values},
                      ensure_ascii=False, indent=2)


def loads(text: str) -> Dict[str, Any]:
    """读取导出的表单数据。也接受直接的 {域名: 值} 字典。格式不对时抛 ValueError。"""
    try:
        data = json.loads(text)
    except Exception as e:
        raise ValueError(f"不是有效的表单数据文件：{e}") from e
    if not isinstance(data, dict):
        raise ValueError("不是有效的表单数据文件")
    if "fields" in data and isinstance(data["fields"], dict):
        data = data["fields"]
    elif data.get("format") == DATA_FORMAT:
        raise ValueError("表单数据文件里没有域")
    out: Dict[str, Any] = {}
    for k, v in data.items():
        if not isinstance(k, str):
            continue
        if isinstance(v, (str, bool)) or v is None:
            out[k] = v
        elif isinstance(v, (int, float)):
            out[k] = str(v)
        elif isinstance(v, list):
            out[k] = ", ".join(str(x) for x in v)
    return out


# ----------------------------------------------------------------------
# 名称
# ----------------------------------------------------------------------
def unique_name(existing: Iterable[str], field_type: str) -> str:
    """生成不重复的域名：文本框1、文本框2……"""
    used = set(n for n in existing if n)
    prefix = NAME_PREFIX.get(field_type, "域")
    n = 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


def parse_options(text: str) -> List[str]:
    """选项编辑框：一行一个，去掉空行和重复项（保持顺序）。"""
    seen = set()
    out = []
    for line in (text or "").splitlines():
        s = line.strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def default_rect(field_type: str, x: float, y: float,
                 drag: Optional[Sequence[float]] = None) -> Tuple[float, float, float, float]:
    """新表单域的外框：拖出了足够大的框就用拖出的框，否则按默认大小放在点击处。"""
    if drag is not None:
        x0, y0, x1, y1 = drag
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        if x1 - x0 >= 6 and y1 - y0 >= 6:
            if field_type in CHECK_TYPES:
                side = min(x1 - x0, y1 - y0)
                return (x0, y0, side, side)
            return (x0, y0, x1 - x0, y1 - y0)
    w, h = DEFAULT_SIZES.get(field_type, (120.0, 20.0))
    return (x, y, w, h)


__all__ = [
    "OFF", "CHECK_TYPES", "TEXT_TYPES", "FILLABLE_TYPES", "DEFAULT_SIZES", "TYPE_LABELS",
    "is_off", "read_check_state", "check_value", "is_checked",
    "fill_changes", "reset_changes", "export_values", "import_changes",
    "dumps", "loads", "unique_name", "parse_options", "default_rect",
]
