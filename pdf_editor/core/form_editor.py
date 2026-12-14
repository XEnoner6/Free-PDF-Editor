"""
表单编辑器：表单域（文本框、复选框、单选按钮、下拉列表、列表框）的创建、填写、
属性修改、清除、导入导出。所有修改都通过 CommandHistory 记录，可撤销 / 重做。

填写和设计都只改内容项（FormFieldItem）；保存时：
- 原文件里的表单域按 _src_widget 找回原 widget，就地改值 / 位置 / 选项，
  名称和类型保持不变（见 fitz_saver.sync_form_fields）；
- 新加的表单域写成新的 AcroForm widget。
"""

from __future__ import annotations
import logging
from typing import Any, Dict, List, Optional, Tuple

from .content_items import FormFieldItem
from .page import Page
from .operators import (
    AddContentCommand,
    DeleteContentCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from . import form_data as fd
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)

# 支持的表单域类型
FIELD_TYPE_TEXT = "text"
FIELD_TYPE_CHECKBOX = "checkbox"
FIELD_TYPE_RADIO = "radio"
FIELD_TYPE_COMBOBOX = "combobox"  # 下拉列表
FIELD_TYPE_LISTBOX = "listbox"    # 列表框
FIELD_TYPE_SIGNATURE = "signature"

_CREATABLE = (FIELD_TYPE_TEXT, FIELD_TYPE_CHECKBOX, FIELD_TYPE_RADIO,
              FIELD_TYPE_COMBOBOX, FIELD_TYPE_LISTBOX, FIELD_TYPE_SIGNATURE)


class FormEditor:
    """封装表单域的创建、填写、删除和属性修改逻辑。"""

    def __init__(self, document, history: CommandHistory):
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def all_fields(self) -> List[FormFieldItem]:
        result = []
        for page in getattr(self.document, "pages", []) or []:
            result.extend(it for it in page.content_items if isinstance(it, FormFieldItem))
        return result

    def has_fields(self) -> bool:
        return bool(self.all_fields())

    def get_form_fields_on_page(self, page: Page) -> List[FormFieldItem]:
        return page.get_items_of_type(FormFieldItem)

    def find_field_at_point(self, page: Page, point: Point) -> Optional[FormFieldItem]:
        for item in reversed(page.content_items):
            if isinstance(item, FormFieldItem) and item.visible and item.contains_point(point):
                return item
        return None

    # ------------------------------------------------------------------
    # 添加表单域（设计）
    # ------------------------------------------------------------------
    def add_form_field(
        self,
        page: Page,
        field_type: str,
        rect: Rect,
        field_name: str = "",
        default_value: str = "",
        options: Optional[List[str]] = None,
    ) -> FormFieldItem:
        if field_type not in _CREATABLE:
            raise ValueError(f"不支持的表单域类型: {field_type}")
        if not field_name:
            field_name = fd.unique_name((f.field_name for f in self.all_fields()), field_type)
        if field_type in (FIELD_TYPE_CHECKBOX, FIELD_TYPE_RADIO) and not default_value:
            default_value = fd.OFF
        if field_type in (FIELD_TYPE_COMBOBOX, FIELD_TYPE_LISTBOX) and options is None:
            options = ["选项1", "选项2", "选项3"]
        new_item = FormFieldItem(
            field_type=field_type,
            rect=rect,
            field_name=field_name,
            default_value=default_value,
            options=list(options or []),
            name=fd.TYPE_LABELS.get(field_type, "表单域"),
        )
        self.history.execute(AddContentCommand(page, new_item))
        logger.info("添加表单域 [%s] '%s'", field_type, new_item.field_name)
        return new_item

    def add_text_field(self, page: Page, rect: Rect, name: str = "", default: str = "") -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_TEXT, rect, name, default)

    def add_checkbox(self, page: Page, rect: Rect, name: str = "", checked: bool = False) -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_CHECKBOX, rect, name, "Yes" if checked else fd.OFF)

    def add_radio_button(self, page: Page, rect: Rect, name: str = "", selected: bool = False) -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_RADIO, rect, name, "Yes" if selected else fd.OFF)

    def add_combobox(self, page: Page, rect: Rect, name: str = "", items: List[str] = None) -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_COMBOBOX, rect, name, "", options=items)

    def add_listbox(self, page: Page, rect: Rect, name: str = "", items: List[str] = None) -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_LISTBOX, rect, name, "", options=items)

    def add_signature_field(self, page: Page, rect: Rect, name: str = "") -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_SIGNATURE, rect, name)

    def delete_form_field(self, page: Page, item: FormFieldItem) -> None:
        self.history.execute(DeleteContentCommand(page, item))

    # ------------------------------------------------------------------
    # 填写
    # ------------------------------------------------------------------
    def _apply_changes(self, changes: List[Tuple[FormFieldItem, Any]], description: str) -> int:
        cmds = [ChangePropertyCommand(it, "default_value", it.default_value, new) for it, new in changes]
        if not cmds:
            return 0
        self.history.execute(cmds[0] if len(cmds) == 1 else CompositeCommand(cmds, description))
        return len(cmds)

    def fill(self, item: FormFieldItem, value: Any) -> int:
        """填写一个域（同名的域一起变，单选按钮同组互斥）。返回改动的域数。"""
        if item.read_only:
            return 0
        return self._apply_changes(fd.fill_changes(self.all_fields(), item, value), "填写表单")

    def toggle(self, item: FormFieldItem) -> int:
        """复选框切换勾选；单选按钮选中（已选中时不变，与常见阅读器一致）。"""
        if item.field_type == FIELD_TYPE_CHECKBOX:
            return self.fill(item, not fd.is_checked(item))
        if item.field_type == FIELD_TYPE_RADIO:
            return self.fill(item, True)
        return 0

    def reset_all(self) -> int:
        """清除表单：所有可填写的域恢复为空 / 未勾选（一步撤销）。"""
        return self._apply_changes(fd.reset_changes(self.all_fields()), "清除表单")

    def export_data(self) -> Dict[str, Any]:
        return fd.export_values(self.all_fields())

    def import_data(self, values: Dict[str, Any]) -> Tuple[int, List[str]]:
        changes, missing = fd.import_changes(self.all_fields(), values)
        return self._apply_changes(changes, "导入表单数据"), missing

    # ------------------------------------------------------------------
    # 修改属性
    # ------------------------------------------------------------------
    def set_props(self, item: FormFieldItem, description: str = "表单域属性", **props) -> int:
        cmds = [ChangePropertyCommand(item, k, getattr(item, k), v)
                for k, v in props.items() if getattr(item, k) != v]
        if not cmds:
            return 0
        self.history.execute(cmds[0] if len(cmds) == 1 else CompositeCommand(cmds, description))
        return len(cmds)

    def set_field_name(self, item: FormFieldItem, name: str) -> None:
        self.set_props(item, field_name=name)

    def set_default_value(self, item: FormFieldItem, value: str) -> None:
        self.set_props(item, default_value=value)

    def set_checkbox_checked(self, item: FormFieldItem, checked: bool) -> None:
        if item.field_type not in (FIELD_TYPE_CHECKBOX, FIELD_TYPE_RADIO):
            logger.warning("仅复选框/单选按钮可设置选中状态")
            return
        self.set_default_value(item, fd.check_value(item, checked))

    def set_combo_items(self, item: FormFieldItem, items: List[str]) -> None:
        if item.field_type not in (FIELD_TYPE_COMBOBOX, FIELD_TYPE_LISTBOX):
            logger.warning("仅下拉列表/列表框可设置选项")
            return
        self.set_props(item, options=list(items))

    def set_rect(self, item: FormFieldItem, rect: Rect) -> None:
        self.set_props(item, rect=rect)


__all__ = ["FormEditor"]
