"""
WPS 式“签名”和“表单”功能：

签名（批注页的“签名”组）
- 创建签名：手写 / 输入姓名 / 导入图片（去白底），可保存为常用签名
- 单击或拖出范围把签名放到页面上，作为图片可移动、缩放、撤销，保存时写进页面内容
  （手写签名图片，不是带证书的数字签名）

表单（“表单”标签页）
- 填写：单击文本框输入，复选框 / 单选按钮切换，下拉列表 / 列表框弹出选项
- 设计：文本框、复选框、单选按钮、下拉列表、列表框，拖出或单击放置；属性在右侧面板
- 高亮显示表单域、清除表单、导出 / 导入表单数据（JSON）

主窗口在 _create_actions 里调用 create_sign_form_actions(self)，在功能区里调用
add_sign_group / add_form_ribbon_page。所有修改都通过 CommandHistory，可撤销。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Dict, Optional

from PyQt6.QtCore import QSize
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (QDialog, QFileDialog, QMenu, QMessageBox, QToolButton,
                             QWidgetAction)

from ..core import form_data
from ..core.signature_store import SignatureStore, default_config_dir

logger = logging.getLogger(__name__)

# 表单工具按钮：(画布模式, 文字, 图标, 提示)
FORM_TOOLS = [
    ("form_text", "文本框", "form_text", "文本框：在页面上单击或拖出一个文本框"),
    ("form_checkbox", "复选框", "form_checkbox", "复选框：在页面上单击放一个复选框"),
    ("form_radio", "单选按钮", "form_radio", "单选按钮：单击放置；名称相同的单选按钮为一组，只能选一个"),
    ("form_combobox", "下拉列表", "form_combobox", "下拉列表：单击或拖出，在右侧属性里填写选项"),
    ("form_listbox", "列表框", "form_listbox", "列表框：单击或拖出，在右侧属性里填写选项"),
]


class SignFormController:
    def __init__(self, main_window):
        self.mw = main_window
        cfg = getattr(main_window, "config", None)
        try:
            folder = cfg._get_config_dir() if cfg is not None else default_config_dir()
        except Exception:
            folder = default_config_dir()
        self.store = SignatureStore(folder)
        self.form_actions: Dict[str, QAction] = {}

    # ── 公共 ──
    def _ready(self) -> bool:
        mw = self.mw
        if mw.document is None or not mw.document.pages:
            return False
        mw.canvas._finish_inline_edit()
        return True

    def _refresh(self):
        mw = self.mw
        mw.canvas._page_images_dirty = True
        mw.canvas.update_view()
        mw._on_canvas_selection_changed()

    def _form_editor(self):
        fe = getattr(self.mw, "form_editor", None)
        if fe is None:
            from ..core.form_editor import FormEditor
            fe = FormEditor(self.mw.document, self.mw.history)
        return fe

    def leave_modes(self, keep: str = ""):
        """主窗口切换到别的模式时调用：取消表单工具和签名放置。"""
        from .canvas_widget import PLACE_MODES
        for mode, act in self.form_actions.items():
            if mode != keep and act.isChecked():
                act.setChecked(False)
        canvas = getattr(self.mw, "canvas", None)
        if canvas is not None and canvas._current_mode in PLACE_MODES and canvas._current_mode != keep:
            canvas.set_place_mode(None)

    def uncheck_all(self):
        for act in self.form_actions.values():
            act.setChecked(False)

    def on_place_finished(self):
        self.uncheck_all()
        self.mw.main_toolbar.set_active_mode("select")

    def set_enabled(self, has_doc: bool):
        for act in self.all_actions():
            act.setEnabled(has_doc)
        if not has_doc:
            self.uncheck_all()
            canvas = getattr(self.mw, "canvas", None)
            if canvas is not None:
                self.leave_modes("")

    def all_actions(self):
        mw = self.mw
        return list(self.form_actions.values()) + [
            mw.sign_action, mw.sign_create_action, mw.sign_manage_action,
            mw.form_design_action, mw.form_highlight_action, mw.form_reset_action,
            mw.form_export_action, mw.form_import_action,
        ]

    # ── 签名 ──
    def populate_sign_menu(self, menu: QMenu):
        from .signature_pad import signature_icon
        menu.clear()
        saved = self.store.list()
        if saved:
            head = menu.addAction("常用签名")
            head.setEnabled(False)
            # 菜单自带的图标太小，签名用按钮显示成较大的预览
            for path in saved[:8]:
                btn = QToolButton(menu)
                btn.setAutoRaise(True)
                btn.setIcon(signature_icon(path, QSize(150, 50)))
                btn.setIconSize(QSize(150, 50))
                btn.setToolTip("单击后在页面上放置这个签名")
                wa = QWidgetAction(menu)
                wa.setDefaultWidget(btn)
                btn.clicked.connect(lambda _c=False, p=path, m=menu: (m.close(), self.use_saved(p)))
                menu.addAction(wa)
            menu.addSeparator()
        else:
            act = menu.addAction("还没有常用签名")
            act.setEnabled(False)
            menu.addSeparator()
        menu.addAction(self.mw.sign_create_action)
        menu.addAction(self.mw.sign_manage_action)

    def create_signature(self):
        if not self._ready():
            return
        from .signature_pad import CreateSignatureDialog
        dlg = CreateSignatureDialog(self.mw)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.png_bytes:
            return
        if dlg.save_check.isChecked():
            try:
                self.store.add(dlg.png_bytes)
            except OSError as e:
                QMessageBox.warning(self.mw, "签名", f"保存常用签名失败：{e}")
        self.start_place(dlg.png_bytes)

    def manage_signatures(self):
        from .signature_pad import SignatureManagerDialog
        dlg = SignatureManagerDialog(self.store, self.mw)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen:
            if dlg.chosen_path is not None:
                self.store.touch(dlg.chosen_path)
            if self._ready():
                self.start_place(dlg.chosen)

    def use_saved(self, path: Path):
        if not self._ready():
            return
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            QMessageBox.warning(self.mw, "签名", f"读取签名失败：{e}")
            return
        self.store.touch(path)
        self.start_place(data)

    def start_place(self, png: bytes):
        from .canvas_widget import SIGN_PLACE_MODE
        mw = self.mw
        mw._leave_other_modes(keep=SIGN_PLACE_MODE)
        mw.main_toolbar.set_active_mode("select")
        if not mw.canvas.set_place_mode(SIGN_PLACE_MODE, png):
            QMessageBox.warning(mw, "签名", "签名图片无法读取。")
            return
        mw.canvas.setFocus()
        mw.status.showMessage("放置签名：在页面上单击放置，或拖出签名的大小；Esc 取消", 8000)

    # ── 表单：设计 ──
    def toggle_form_tool(self, mode: str, checked: bool):
        mw = self.mw
        act = self.form_actions[mode]
        if not checked:
            if mw.canvas._current_mode == mode:
                mw.canvas.set_place_mode(None)
            return
        if not self._ready():
            act.setChecked(False)
            return
        mw._leave_other_modes(keep=mode)
        mw.main_toolbar.set_active_mode("select")
        if not mw.form_design_action.isChecked():
            mw.form_design_action.setChecked(True)
            mw.canvas.set_form_design(True)
        mw.canvas.set_place_mode(mode)
        mw.canvas.setFocus()
        mw.status.showMessage(act.toolTip(), 6000)

    def toggle_design(self, checked: bool):
        mw = self.mw
        mw.canvas._finish_inline_edit()
        mw.canvas.set_form_design(checked)
        if not checked:
            self.leave_modes("")
        mw.status.showMessage(
            "编辑表单域：可以选中、移动、调整大小，在右侧属性里改名称和选项；再点一次回到填写" if checked
            else "填写表单：单击表单域即可填写", 6000)

    def on_field_type_selected(self, field_type: str):
        """旧的表单设计工具条（默认隐藏）与功能区共用同一套模式。"""
        mode = "form_" + field_type
        act = self.form_actions.get(mode)
        if act is None:
            self.leave_modes("")
            return
        act.setChecked(True)
        self.toggle_form_tool(mode, True)

    # ── 表单：填写 ──
    def toggle_highlight(self, checked: bool):
        mw = self.mw
        mw.page_renderer.highlight_form_fields = bool(checked)
        mw.canvas._page_images_dirty = True
        mw.canvas.update_view()

    def _no_fields(self, title: str) -> bool:
        if not self._form_editor().has_fields():
            QMessageBox.information(self.mw, title, "这个文档里没有表单域。")
            return True
        return False

    def reset_form(self):
        if not self._ready() or self._no_fields("清除表单"):
            return
        ret = QMessageBox.question(self.mw, "清除表单", "清空所有表单域里填写的内容吗？（可以撤销）")
        if ret != QMessageBox.StandardButton.Yes:
            return
        n = self._form_editor().reset_all()
        self._refresh()
        self.mw.status.showMessage(f"已清除 {n} 个表单域" if n else "表单本来就是空的", 4000)

    def _default_data_path(self, suffix: str) -> str:
        doc = self.mw.document
        if doc is not None and doc.file_path:
            p = Path(doc.file_path)
            return str(p.with_name(p.stem + suffix))
        return os.path.join(os.path.expanduser("~"), "表单数据" + suffix[-5:])

    def export_data(self):
        if not self._ready() or self._no_fields("导出表单数据"):
            return
        path, _ = QFileDialog.getSaveFileName(self.mw, "导出表单数据",
                                              self._default_data_path("_表单数据.json"),
                                              "表单数据 (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        values = self._form_editor().export_data()
        try:
            Path(path).write_text(form_data.dumps(values), encoding="utf-8")
        except OSError as e:
            QMessageBox.critical(self.mw, "导出表单数据", f"保存失败：{e}")
            return
        self.mw.status.showMessage(f"已导出 {len(values)} 个表单域的数据", 4000)

    def import_data(self):
        if not self._ready() or self._no_fields("导入表单数据"):
            return
        start = os.path.dirname(self._default_data_path(".json"))
        path, _ = QFileDialog.getOpenFileName(self.mw, "导入表单数据", start,
                                              "表单数据 (*.json);;所有文件 (*)")
        if not path:
            return
        try:
            values = form_data.loads(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            QMessageBox.warning(self.mw, "导入表单数据", str(e))
            return
        n, missing = self._form_editor().import_data(values)
        self._refresh()
        msg = f"已填入 {n} 个表单域"
        if missing:
            names = "、".join(missing[:5]) + ("等" if len(missing) > 5 else "")
            msg += f"；文档里没有这些域：{names}"
        self.mw.status.showMessage(msg, 8000)


def create_sign_form_actions(mw) -> SignFormController:
    """创建签名和表单的动作，挂到主窗口上（sign_action、form_text_action 等）。"""
    ctl = SignFormController(mw)
    mw._sign_form = ctl

    mw.sign_create_action = QAction("创建签名...", mw)
    mw.sign_create_action.setToolTip("创建签名：手写、输入姓名或导入签名图片，然后放到页面上")
    mw.sign_create_action.triggered.connect(lambda _c=False: ctl.create_signature())

    mw.sign_manage_action = QAction("常用签名...", mw)
    mw.sign_manage_action.setToolTip("查看、使用或删除保存过的签名")
    mw.sign_manage_action.triggered.connect(lambda _c=False: ctl.manage_signatures())

    mw.sign_action = QAction("签名", mw)
    mw.sign_action.setToolTip("签名：选一个常用签名放到页面上，或创建新签名（手写签名图片，不是数字证书签名）")
    menu = QMenu(mw)
    menu.aboutToShow.connect(lambda m=menu: ctl.populate_sign_menu(m))
    mw.sign_action.setMenu(menu)

    for mode, text, _icon, tip in FORM_TOOLS:
        act = QAction(text, mw, checkable=True)
        act.setToolTip(f"{tip}。按 Esc 退出")
        act.triggered.connect(lambda checked, m=mode: ctl.toggle_form_tool(m, checked))
        ctl.form_actions[mode] = act
        setattr(mw, f"{mode}_action", act)

    mw.form_design_action = QAction("编辑表单域", mw, checkable=True)
    mw.form_design_action.setToolTip("打开后可以选中、移动表单域并在右侧修改属性；关闭时单击表单域就是填写")
    mw.form_design_action.triggered.connect(ctl.toggle_design)

    mw.form_highlight_action = QAction("高亮显示表单域", mw, checkable=True)
    mw.form_highlight_action.setChecked(True)
    mw.form_highlight_action.setToolTip("给可以填写的区域加上浅色底，必填项加红框（只影响屏幕显示）")
    mw.form_highlight_action.triggered.connect(ctl.toggle_highlight)

    mw.form_reset_action = QAction("清除表单", mw)
    mw.form_reset_action.setToolTip("清空所有表单域里填写的内容（可以撤销）")
    mw.form_reset_action.triggered.connect(lambda _c=False: ctl.reset_form())

    mw.form_export_action = QAction("导出数据...", mw)
    mw.form_export_action.setToolTip("把表单里填写的内容导出成数据文件（JSON）")
    mw.form_export_action.triggered.connect(lambda _c=False: ctl.export_data())

    mw.form_import_action = QAction("导入数据...", mw)
    mw.form_import_action.setToolTip("从数据文件（JSON）按域名称填入表单")
    mw.form_import_action.triggered.connect(lambda _c=False: ctl.import_data())
    return ctl


def add_sign_group(mw, ribbon_page):
    """在功能区页面上加“签名”组。"""
    g = ribbon_page.add_group("签名")
    g.add_large(mw.sign_action, "sign")
    g.add_small(mw.sign_create_action, "sign_create")
    g.add_small(mw.sign_manage_action, "sign_manage")
    return g


def add_form_ribbon_page(mw, ribbon):
    """“表单”标签页。"""
    page = ribbon.add_page("表单")
    g = page.add_group("表单域")
    icons = {mode: icon for mode, _t, icon, _tip in FORM_TOOLS}
    for mode in ("form_text", "form_checkbox", "form_radio"):
        g.add_large(mw._sign_form.form_actions[mode], icons[mode])
    for mode in ("form_combobox", "form_listbox"):
        g.add_small(mw._sign_form.form_actions[mode], icons[mode])
    g = page.add_group("编辑")
    g.add_large(mw.form_design_action, "form_design")
    g.add_large(mw.main_toolbar.select_action, "tool_select")
    g = page.add_group("填写")
    g.add_large(mw.form_highlight_action, "form_highlight")
    g.add_large(mw.form_reset_action, "form_reset")
    g = page.add_group("数据")
    g.add_large(mw.form_export_action, "form_export")
    g.add_large(mw.form_import_action, "form_import")
    g = page.add_group("签名")
    g.add_large(mw.sign_action, "sign")
    return page


__all__ = ["SignFormController", "create_sign_form_actions", "add_sign_group", "add_form_ribbon_page",
           "FORM_TOOLS"]
