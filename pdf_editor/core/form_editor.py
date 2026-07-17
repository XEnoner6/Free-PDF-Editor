"""
表单编辑器：负责 PDF 表单域（文本框、复选框、单选按钮、下拉列表、签名域）的创建与属性管理。
所有操作通过命令模式记录到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import logging
from typing import List, Optional, Tuple

from .content_items import FormFieldItem
from .page import Page
from .operators import (
    Command,
    AddContentCommand,
    DeleteContentCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)

# 支持的表单域类型
FIELD_TYPE_TEXT = "text"
FIELD_TYPE_CHECKBOX = "checkbox"
FIELD_TYPE_RADIO = "radio"
FIELD_TYPE_COMBOBOX = "combobox"  # 下拉列表
FIELD_TYPE_LISTBOX = "listbox"    # 列表框
FIELD_TYPE_SIGNATURE = "signature"


class FormEditor:
    """
    封装表单域的创建、删除和属性修改逻辑。
    """

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 添加表单域
    # ------------------------------------------------------------------
    def add_form_field(
        self,
        page: Page,
        field_type: str,
        rect: Rect,
        field_name: str = "",
        default_value: str = "",
    ) -> FormFieldItem:
        """
        向页面添加一个表单域。

        Args:
            page: 目标页面。
            field_type: 域类型 (text, checkbox, radio, combobox, listbox, signature)。
            rect: 域的位置与大小。
            field_name: 域名称（唯一标识符，用于表单数据）。
            default_value: 默认值（文本框为字符串，复选框/单选按钮为 "Yes"/"Off" 等）。

        Returns:
            创建的 FormFieldItem。
        """
        if field_type not in (FIELD_TYPE_TEXT, FIELD_TYPE_CHECKBOX, FIELD_TYPE_RADIO,
                              FIELD_TYPE_COMBOBOX, FIELD_TYPE_LISTBOX, FIELD_TYPE_SIGNATURE):
            raise ValueError(f"不支持的表单域类型: {field_type}")

        new_item = FormFieldItem(
            field_type=field_type,
            rect=rect,
            field_name=field_name or self._generate_default_name(field_type),
            default_value=default_value,
        )
        cmd = AddContentCommand(page, new_item)
        self.history.execute(cmd)
        logger.info(f"添加表单域 [{field_type}] '{new_item.field_name}' 到页面")
        return new_item

    # 快捷添加方法
    def add_text_field(self, page: Page, rect: Rect, name: str = "",
                       default: str = "") -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_TEXT, rect, name, default)

    def add_checkbox(self, page: Page, rect: Rect, name: str = "",
                     checked: bool = False) -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_CHECKBOX, rect, name,
                                   "Yes" if checked else "Off")

    def add_radio_button(self, page: Page, rect: Rect, name: str = "",
                         selected: bool = False) -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_RADIO, rect, name,
                                   "Yes" if selected else "Off")

    def add_combobox(self, page: Page, rect: Rect, name: str = "",
                     items: List[str] = None) -> FormFieldItem:
        item = self.add_form_field(page, FIELD_TYPE_COMBOBOX, rect, name, "")
        if items:
            # 下拉选项存储在 custom_data 中，供渲染/写入时使用
            self._set_custom_data(item, "items", items)
        return item

    def add_listbox(self, page: Page, rect: Rect, name: str = "",
                    items: List[str] = None) -> FormFieldItem:
        item = self.add_form_field(page, FIELD_TYPE_LISTBOX, rect, name, "")
        if items:
            self._set_custom_data(item, "items", items)
        return item

    def add_signature_field(self, page: Page, rect: Rect, name: str = "") -> FormFieldItem:
        return self.add_form_field(page, FIELD_TYPE_SIGNATURE, rect, name)

    # ------------------------------------------------------------------
    # 删除表单域
    # ------------------------------------------------------------------
    def delete_form_field(self, page: Page, item: FormFieldItem) -> None:
        """删除页面上的一个表单域。"""
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"删除表单域: {item}")

    # ------------------------------------------------------------------
    # 修改属性
    # ------------------------------------------------------------------
    def set_field_name(self, item: FormFieldItem, name: str) -> None:
        """修改表单域的唯一名称。"""
        self._change_property(item, "field_name", item.field_name, name)

    def set_default_value(self, item: FormFieldItem, value: str) -> None:
        """修改表单域的默认值。"""
        self._change_property(item, "default_value", item.default_value, value)

    def set_checkbox_checked(self, item: FormFieldItem, checked: bool) -> None:
        """设置复选框/单选按钮的选中状态。"""
        if item.field_type not in (FIELD_TYPE_CHECKBOX, FIELD_TYPE_RADIO):
            logger.warning("仅复选框/单选按钮可设置选中状态")
            return
        value = "Yes" if checked else "Off"
        self.set_default_value(item, value)

    def set_combo_items(self, item: FormFieldItem, items: List[str]) -> None:
        """设置下拉列表/列表框的选项。"""
        if item.field_type not in (FIELD_TYPE_COMBOBOX, FIELD_TYPE_LISTBOX):
            logger.warning("仅下拉列表/列表框可设置选项")
            return
        self._set_custom_data(item, "items", items)

    def set_rect(self, item: FormFieldItem, rect: Rect) -> None:
        """调整表单域的位置和大小。"""
        self._change_property(item, "rect", item.rect, rect)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_form_fields_on_page(self, page: Page) -> List[FormFieldItem]:
        """返回页面上所有的表单域。"""
        return page.get_items_of_type(FormFieldItem)

    def find_field_at_point(self, page: Page, point: Point) -> Optional[FormFieldItem]:
        """返回位于指定点最上层的表单域。"""
        item = page.find_item_at_point(point)
        if isinstance(item, FormFieldItem):
            return item
        return None

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _change_property(self, item: FormFieldItem, prop: str, old_val, new_val) -> None:
        """通过命令修改属性。"""
        if old_val == new_val:
            return
        cmd = ChangePropertyCommand(item, prop, old_val, new_val)
        self.history.execute(cmd)

    def _set_custom_data(self, item: FormFieldItem, key: str, value) -> None:
        """修改 custom_data 字典中的值，并生成命令。"""
        old_data = dict(item.custom_data)
        new_data = dict(item.custom_data)
        new_data[key] = value
        if old_data == new_data:
            return
        cmd = ChangePropertyCommand(item, "custom_data", old_data, new_data)
        self.history.execute(cmd)

    @staticmethod
    def _generate_default_name(field_type: str) -> str:
        """为表单域生成默认名称（实际使用时建议添加唯一计数）。"""
        return f"field_{field_type}"