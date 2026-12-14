"""
属性面板：显示当前选中对象的可编辑属性，并通过信号将修改请求转发给主窗口。
支持文本、图像、形状、公式等常用内容项。
"""

from __future__ import annotations
import logging
from typing import List, Optional, Tuple

from PyQt6.QtCore import pyqtSignal, Qt, QObject
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QFormLayout, QGroupBox, QLabel,
    QDoubleSpinBox, QSpinBox, QCheckBox, QComboBox, QPushButton,
    QColorDialog, QScrollArea, QFrame, QInputDialog, QLineEdit, QPlainTextEdit,
)

from ..core.content_items import (
    ContentItem, TextItem, ImageItem, ShapeItem, FormulaItem,
    AnnotationItem, TextAlignment, ShapeType, AnnotationType, FormFieldItem,
)
from ..utils.geometry import Rect

logger = logging.getLogger(__name__)

# 字体预设列表（可扩展）
FONT_NAMES = [
    "Arial", "Helvetica", "Times New Roman", "Courier New",
    "宋体", "黑体", "微软雅黑", "Georgia", "Verdana",
]

# 对齐方式映射
ALIGNMENT_MAP = {
    TextAlignment.LEFT: "左对齐",
    TextAlignment.CENTER: "居中",
    TextAlignment.RIGHT: "右对齐",
    TextAlignment.JUSTIFY: "两端对齐",
}
REVERSE_ALIGNMENT_MAP = {v: k for k, v in ALIGNMENT_MAP.items()}

# 批注类型名称
ANNOT_TYPE_NAMES = {
    AnnotationType.HIGHLIGHT: "高亮",
    AnnotationType.UNDERLINE: "下划线",
    AnnotationType.STRIKEOUT: "删除线",
    AnnotationType.NOTE: "注释",
    AnnotationType.FREEHAND: "画笔",
    AnnotationType.RECTANGLE: "矩形",
    AnnotationType.ELLIPSE: "椭圆",
    AnnotationType.LINE: "直线",
    AnnotationType.ARROW: "箭头",
}
_ANNOT_WIDTH_TYPES = (AnnotationType.FREEHAND, AnnotationType.RECTANGLE, AnnotationType.ELLIPSE,
                      AnnotationType.LINE, AnnotationType.ARROW)

# 线型映射
LINE_STYLES = ["solid", "dashed", "dotted"]
LINE_STYLE_DISPLAY = ["实线", "虚线", "点线"]


class PropertyPanel(QWidget):
    """
    根据当前选中内容项显示不同属性，用户修改时通过 property_change_request 信号通知主窗口。
    信号参数: (item: ContentItem, prop_name: str, new_value: object)
    """
    property_change_request = pyqtSignal(object, str, object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._current_items: List[ContentItem] = []
        self._ignore_updates = False  # 用于防止填充值时触发信号

        self._init_ui()
        self._clear_panel()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(4, 4, 4, 4)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        main_layout.addWidget(scroll)

        container = QWidget()
        scroll.setWidget(container)
        self._form_layout = QVBoxLayout(container)
        self._form_layout.setContentsMargins(0, 0, 0, 0)

        # 多对象提示标签
        self._multi_label = QLabel("选中了多个对象")
        self._multi_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._multi_label.setVisible(False)
        self._form_layout.addWidget(self._multi_label)

        # 通用属性组
        self._group_general = QGroupBox("通用")
        gen_layout = QFormLayout(self._group_general)

        self._spin_x = self._create_double_spin(-9999, 9999, 1)
        self._spin_y = self._create_double_spin(-9999, 9999, 1)
        self._spin_w = self._create_double_spin(0.1, 9999, 1)
        self._spin_h = self._create_double_spin(0.1, 9999, 1)
        self._spin_rotation = self._create_double_spin(0, 360, 1)
        self._spin_opacity = self._create_double_spin(0.0, 1.0, 0.01, decimals=2)

        gen_layout.addRow("X:", self._spin_x)
        gen_layout.addRow("Y:", self._spin_y)
        gen_layout.addRow("宽:", self._spin_w)
        gen_layout.addRow("高:", self._spin_h)
        gen_layout.addRow("旋转:", self._spin_rotation)
        gen_layout.addRow("透明度:", self._spin_opacity)

        # 连接通用属性信号
        for spin in (self._spin_x, self._spin_y, self._spin_w, self._spin_h):
            spin.editingFinished.connect(self._on_rect_editing_finished)
        self._spin_rotation.valueChanged.connect(self._on_rotation_changed)
        self._spin_opacity.valueChanged.connect(self._on_opacity_changed)

        self._form_layout.addWidget(self._group_general)

        # 文本属性组
        self._group_text = QGroupBox("文本")
        text_layout = QFormLayout(self._group_text)

        self._combo_font = QComboBox()
        self._combo_font.addItems(FONT_NAMES)
        self._combo_font.setEditable(True)
        self._spin_font_size = self._create_double_spin(1, 999, 0.5)
        self._btn_font_color = QPushButton()
        self._btn_font_color.setFixedSize(24, 24)
        self._btn_font_color.clicked.connect(self._choose_font_color)
        self._chk_bold = QCheckBox()
        self._chk_italic = QCheckBox()
        self._combo_align = QComboBox()
        self._combo_align.addItems(list(ALIGNMENT_MAP.values()))
        self._spin_line_spacing = self._create_double_spin(0.5, 10, 0.1, decimals=1)

        text_layout.addRow("字体:", self._combo_font)
        text_layout.addRow("字号:", self._spin_font_size)
        text_layout.addRow("颜色:", self._btn_font_color)
        text_layout.addRow("粗体:", self._chk_bold)
        text_layout.addRow("斜体:", self._chk_italic)
        text_layout.addRow("对齐:", self._combo_align)
        text_layout.addRow("行间距:", self._spin_line_spacing)

        # 连接文本信号
        self._combo_font.currentTextChanged.connect(self._on_text_property_changed)
        self._spin_font_size.valueChanged.connect(self._on_text_property_changed)
        self._chk_bold.toggled.connect(self._on_text_property_changed)
        self._chk_italic.toggled.connect(self._on_text_property_changed)
        self._combo_align.currentIndexChanged.connect(self._on_text_property_changed)
        self._spin_line_spacing.valueChanged.connect(self._on_text_property_changed)

        self._form_layout.addWidget(self._group_text)

        # 图像属性组
        self._group_image = QGroupBox("图像")
        img_layout = QFormLayout(self._group_image)
        self._chk_keep_ratio = QCheckBox()
        img_layout.addRow("保持比例:", self._chk_keep_ratio)
        self._chk_keep_ratio.toggled.connect(self._on_image_property_changed)
        self._form_layout.addWidget(self._group_image)

        # 形状属性组
        self._group_shape = QGroupBox("形状")
        shape_layout = QFormLayout(self._group_shape)

        self._chk_fill = QCheckBox("启用填充")
        self._btn_fill_color = QPushButton()
        self._btn_fill_color.setFixedSize(24, 24)
        self._btn_fill_color.clicked.connect(self._choose_fill_color)
        self._btn_stroke_color = QPushButton()
        self._btn_stroke_color.setFixedSize(24, 24)
        self._btn_stroke_color.clicked.connect(self._choose_stroke_color)
        self._spin_stroke_width = self._create_double_spin(0.1, 100, 0.5)
        self._combo_line_style = QComboBox()
        self._combo_line_style.addItems(LINE_STYLE_DISPLAY)

        shape_layout.addRow(self._chk_fill)
        shape_layout.addRow("填充色:", self._btn_fill_color)
        shape_layout.addRow("描边色:", self._btn_stroke_color)
        shape_layout.addRow("描边宽:", self._spin_stroke_width)
        shape_layout.addRow("线型:", self._combo_line_style)

        self._chk_fill.toggled.connect(self._on_shape_fill_toggled)
        self._spin_stroke_width.valueChanged.connect(self._on_shape_property_changed)
        self._combo_line_style.currentIndexChanged.connect(self._on_shape_property_changed)

        self._form_layout.addWidget(self._group_shape)

        # 公式属性组
        self._group_formula = QGroupBox("公式")
        form_layout = QFormLayout(self._group_formula)
        self._spin_formula_size = self._create_double_spin(6, 200, 1)
        self._btn_formula_color = QPushButton()
        self._btn_formula_color.setFixedSize(24, 24)
        self._btn_formula_color.clicked.connect(self._choose_formula_color)
        form_layout.addRow("字号:", self._spin_formula_size)
        form_layout.addRow("颜色:", self._btn_formula_color)
        self._spin_formula_size.valueChanged.connect(self._on_formula_property_changed)
        self._form_layout.addWidget(self._group_formula)

        # 批注属性组
        self._group_annot = QGroupBox("批注")
        annot_layout = QFormLayout(self._group_annot)
        self._lbl_annot_type = QLabel()
        self._btn_annot_color = QPushButton()
        self._btn_annot_color.setFixedSize(24, 24)
        self._btn_annot_color.clicked.connect(self._choose_annot_color)
        self._spin_annot_width = self._create_double_spin(0.5, 20, 0.5, decimals=1)
        self._spin_annot_width.valueChanged.connect(self._on_annot_width_changed)
        self._lbl_annot_text = QLabel()
        self._lbl_annot_text.setWordWrap(True)
        self._lbl_annot_text.setStyleSheet("color:#555;")
        self._btn_annot_text = QPushButton("编辑内容...")
        self._btn_annot_text.clicked.connect(self._edit_annot_text)
        annot_layout.addRow("类型:", self._lbl_annot_type)
        annot_layout.addRow("颜色:", self._btn_annot_color)
        annot_layout.addRow("线宽:", self._spin_annot_width)
        annot_layout.addRow("内容:", self._lbl_annot_text)
        annot_layout.addRow(self._btn_annot_text)
        self._form_layout.addWidget(self._group_annot)

        # 表单域属性组
        self._group_field = QGroupBox("表单域")
        fl = QFormLayout(self._group_field)
        self._lbl_field_type = QLabel()
        self._edit_field_name = QLineEdit()
        self._edit_field_name.setToolTip("域名称：导出 / 导入表单数据时用它对应；同名的单选按钮为一组")
        self._edit_field_name.editingFinished.connect(self._on_field_name_changed)
        self._edit_field_value = QLineEdit()
        self._edit_field_value.setToolTip("域里现在填的内容（也是打开文件时看到的默认值）")
        self._edit_field_value.editingFinished.connect(self._on_field_value_changed)
        self._chk_field_checked = QCheckBox("选中")
        self._chk_field_checked.toggled.connect(self._on_field_checked_changed)
        self._combo_field_value = QComboBox()
        self._combo_field_value.currentIndexChanged.connect(self._on_field_choice_changed)
        self._edit_field_options = QPlainTextEdit()
        self._edit_field_options.setPlaceholderText("一行一个选项")
        self._edit_field_options.setFixedHeight(80)
        self._btn_field_options = QPushButton("应用选项")
        self._btn_field_options.clicked.connect(self._on_field_options_apply)
        self._edit_field_export = QLineEdit()
        self._edit_field_export.setToolTip("选中时导出的值；同一组单选按钮里每个按钮的值应不同")
        self._edit_field_export.editingFinished.connect(self._on_field_export_changed)
        self._chk_field_required = QCheckBox("必填")
        self._chk_field_readonly = QCheckBox("只读")
        self._chk_field_multiline = QCheckBox("多行")
        for chk, prop in ((self._chk_field_required, "required"), (self._chk_field_readonly, "read_only"),
                          (self._chk_field_multiline, "multiline")):
            chk.toggled.connect(lambda v, pr=prop: self._on_field_flag_changed(pr, v))
        fl.addRow("类型:", self._lbl_field_type)
        fl.addRow("名称:", self._edit_field_name)
        fl.addRow("值:", self._edit_field_value)
        fl.addRow("值:", self._combo_field_value)
        fl.addRow("", self._chk_field_checked)
        fl.addRow("导出值:", self._edit_field_export)
        fl.addRow("选项:", self._edit_field_options)
        fl.addRow("", self._btn_field_options)
        fl.addRow("", self._chk_field_required)
        fl.addRow("", self._chk_field_readonly)
        fl.addRow("", self._chk_field_multiline)
        self._field_layout = fl
        self._form_layout.addWidget(self._group_field)

        # 底部弹簧
        self._form_layout.addStretch()

    # ------------------------------------------------------------------
    # 公共方法
    # ------------------------------------------------------------------
    def set_items(self, items: List[ContentItem]) -> None:
        """设置属性面板显示的项（set_selected_items 的别名）。"""
        self.set_selected_items(items)

    def clear_items(self) -> None:
        """清空属性面板。"""
        self.set_selected_items([])

    def set_selected_items(self, items: List[ContentItem]) -> None:
        """更新面板以显示给定内容项的属性。"""
        self._current_items = items
        self._clear_panel()

        if not items:
            return

        if len(items) > 1:
            self._multi_label.setVisible(True)
            return

        item = items[0]
        self._ignore_updates = True

        # 通用属性
        self._spin_x.setValue(item.rect.x)
        self._spin_y.setValue(item.rect.y)
        self._spin_w.setValue(item.rect.width)
        self._spin_h.setValue(item.rect.height)
        self._spin_rotation.setValue(item.rotation)
        self._spin_opacity.setValue(item.opacity)
        # PDF 批注不能任意旋转
        self._spin_rotation.setEnabled(not isinstance(item, (AnnotationItem, FormFieldItem)))
        self._group_general.setVisible(True)

        # 类型专属
        if isinstance(item, TextItem):
            self._populate_text(item)
            self._group_text.setVisible(True)
        elif isinstance(item, ImageItem):
            self._populate_image(item)
            self._group_image.setVisible(True)
        elif isinstance(item, ShapeItem):
            self._populate_shape(item)
            self._group_shape.setVisible(True)
        elif isinstance(item, FormulaItem):
            self._populate_formula(item)
            self._group_formula.setVisible(True)
        elif isinstance(item, AnnotationItem):
            self._populate_annotation(item)
            self._group_annot.setVisible(True)
        elif isinstance(item, FormFieldItem):
            self._populate_field(item)
            self._group_field.setVisible(True)
        # 其他类型暂不显示额外属性（可扩展）

        self._ignore_updates = False

    # ------------------------------------------------------------------
    # 填充值
    # ------------------------------------------------------------------
    def _populate_text(self, item: TextItem):
        idx = self._combo_font.findText(item.font_name)
        if idx >= 0:
            self._combo_font.setCurrentIndex(idx)
        else:
            self._combo_font.setCurrentText(item.font_name)
        self._spin_font_size.setValue(item.font_size)
        self._set_color_button(self._btn_font_color, item.font_color)
        self._chk_bold.setChecked(item.bold)
        self._chk_italic.setChecked(item.italic)
        align_text = ALIGNMENT_MAP.get(item.alignment, "左对齐")
        self._combo_align.setCurrentText(align_text)
        self._spin_line_spacing.setValue(item.line_spacing)

    def _populate_image(self, item: ImageItem):
        self._chk_keep_ratio.setChecked(item.keep_aspect_ratio)

    def _populate_shape(self, item: ShapeItem):
        has_fill = item.fill_color is not None
        self._chk_fill.setChecked(has_fill)
        self._btn_fill_color.setEnabled(has_fill)
        if has_fill:
            self._set_color_button(self._btn_fill_color, item.fill_color)
        else:
            self._set_color_button(self._btn_fill_color, (1, 1, 1))  # 白色占位
        self._set_color_button(self._btn_stroke_color, item.stroke_color)
        self._spin_stroke_width.setValue(item.stroke_width)
        try:
            idx = LINE_STYLES.index(item.line_style)
        except ValueError:
            idx = 0
        self._combo_line_style.setCurrentIndex(idx)

    def _populate_annotation(self, item: AnnotationItem):
        self._lbl_annot_type.setText(ANNOT_TYPE_NAMES.get(item.annotation_type, "批注"))
        self._set_color_button(self._btn_annot_color, item.color)
        has_width = item.annotation_type in _ANNOT_WIDTH_TYPES
        self._spin_annot_width.setEnabled(has_width)
        self._spin_annot_width.setValue(float(item.line_width or 1.5))
        text = item.note_text or ""
        self._lbl_annot_text.setText(text[:120] + ("…" if len(text) > 120 else "") if text else "（无）")
        locked = bool(item.locked)
        for w in (self._btn_annot_color, self._btn_annot_text):
            w.setEnabled(not locked)

    def _current_annotation(self) -> Optional[AnnotationItem]:
        if len(self._current_items) != 1:
            return None
        item = self._current_items[0]
        return item if isinstance(item, AnnotationItem) else None

    def _choose_annot_color(self):
        item = self._current_annotation()
        if item is None:
            return
        color = QColorDialog.getColor(QColor.fromRgbF(*[float(c) for c in item.color[:3]]), self, "批注颜色")
        if color.isValid():
            rgb = (color.redF(), color.greenF(), color.blueF())
            self._set_color_button(self._btn_annot_color, rgb)
            self.property_change_request.emit(item, "color", rgb)

    def _on_annot_width_changed(self, value: float):
        if self._ignore_updates:
            return
        item = self._current_annotation()
        if item is None or item.annotation_type not in _ANNOT_WIDTH_TYPES:
            return
        if abs(float(item.line_width or 0) - value) > 1e-6:
            self.property_change_request.emit(item, "line_width", float(value))

    def _edit_annot_text(self):
        item = self._current_annotation()
        if item is None:
            return
        text, ok = QInputDialog.getMultiLineText(self, "批注内容", "内容：", item.note_text or "")
        if ok and text != (item.note_text or ""):
            self._lbl_annot_text.setText(text[:120] + ("…" if len(text) > 120 else "") if text else "（无）")
            self.property_change_request.emit(item, "note_text", text)

    # ── 表单域 ──
    def _set_field_row(self, widget, visible: bool):
        widget.setVisible(visible)
        label = self._field_layout.labelForField(widget)
        if label is not None:
            label.setVisible(visible)

    def _populate_field(self, item: FormFieldItem):
        from ..core import form_data
        from ..core import edit_tracking as et
        ftype = item.field_type
        self._lbl_field_type.setText(form_data.TYPE_LABELS.get(ftype, ftype))
        self._edit_field_name.setText(item.field_name or "")
        original = et.is_form_original(item)
        # 原文件里的表单域保留原名称（导出数据、脚本都靠名称对应）
        self._edit_field_name.setReadOnly(original)
        self._edit_field_name.setToolTip("原文件里的表单域保留原名称" if original
                                         else "域名称：导出 / 导入表单数据时用它对应；同名的单选按钮为一组")
        value = "" if item.default_value is None else str(item.default_value)
        is_text, is_check = ftype == "text", ftype in ("checkbox", "radio")
        is_choice = ftype in ("combobox", "listbox")
        fillable = is_text or is_check or is_choice
        self._edit_field_value.setText(value)
        self._chk_field_checked.setChecked(form_data.is_checked(item))
        self._combo_field_value.clear()
        self._combo_field_value.addItem("（空）", "")
        for opt in item.options or []:
            self._combo_field_value.addItem(opt, opt)
        idx = self._combo_field_value.findData(value)
        self._combo_field_value.setCurrentIndex(max(0, idx))
        self._edit_field_options.setPlainText("\n".join(item.options or []))
        self._edit_field_export.setText(item.on_state or "Yes")
        self._edit_field_export.setReadOnly(original)
        self._chk_field_required.setChecked(bool(item.required))
        self._chk_field_readonly.setChecked(bool(item.read_only))
        self._chk_field_multiline.setChecked(bool(item.multiline))
        self._set_field_row(self._edit_field_value, is_text)
        self._set_field_row(self._combo_field_value, is_choice)
        self._set_field_row(self._chk_field_checked, is_check)
        self._set_field_row(self._edit_field_export, is_check)
        self._set_field_row(self._edit_field_options, is_choice)
        self._set_field_row(self._btn_field_options, is_choice)
        for w in (self._chk_field_required, self._chk_field_readonly):
            self._set_field_row(w, fillable)
        self._set_field_row(self._chk_field_multiline, is_text)

    def _current_field(self) -> Optional[FormFieldItem]:
        if self._ignore_updates or len(self._current_items) != 1:
            return None
        item = self._current_items[0]
        return item if isinstance(item, FormFieldItem) else None

    def _on_field_name_changed(self):
        item = self._current_field()
        name = self._edit_field_name.text().strip()
        if item is not None and name and name != item.field_name and not self._edit_field_name.isReadOnly():
            self.property_change_request.emit(item, "field_name", name)

    def _on_field_value_changed(self):
        item = self._current_field()
        if item is not None and item.field_type == "text":
            self.property_change_request.emit(item, "default_value", self._edit_field_value.text())

    def _on_field_checked_changed(self, checked: bool):
        from ..core import form_data
        item = self._current_field()
        if item is not None and item.field_type in ("checkbox", "radio"):
            self.property_change_request.emit(item, "default_value", form_data.check_value(item, checked))

    def _on_field_choice_changed(self, _index: int):
        item = self._current_field()
        if item is not None and item.field_type in ("combobox", "listbox"):
            self.property_change_request.emit(item, "default_value", self._combo_field_value.currentData() or "")

    def _on_field_options_apply(self):
        from ..core import form_data
        item = self._current_field()
        if item is None:
            return
        opts = form_data.parse_options(self._edit_field_options.toPlainText())
        self.property_change_request.emit(item, "options", opts)

    def _on_field_export_changed(self):
        item = self._current_field()
        value = self._edit_field_export.text().strip()
        if item is None or not value or value == item.on_state or self._edit_field_export.isReadOnly():
            return
        if value in ("Off", "off"):
            return
        self.property_change_request.emit(item, "on_state", value)

    def _on_field_flag_changed(self, prop: str, value: bool):
        item = self._current_field()
        if item is not None:
            self.property_change_request.emit(item, prop, bool(value))

    def _populate_formula(self, item: FormulaItem):
        self._spin_formula_size.setValue(item.font_size)
        self._set_color_button(self._btn_formula_color, item.color)

    # ------------------------------------------------------------------
    # 通用属性修改信号
    # ------------------------------------------------------------------
    def _on_rect_editing_finished(self):
        if self._ignore_updates or not self._current_items:
            return
        item = self._current_items[0]
        new_rect = Rect(
            self._spin_x.value(), self._spin_y.value(),
            self._spin_w.value(), self._spin_h.value(),
        )
        if new_rect != item.rect:
            self.property_change_request.emit(item, "rect", new_rect)

    def _on_rotation_changed(self, value: float):
        if self._ignore_updates or not self._current_items:
            return
        item = self._current_items[0]
        if abs(value - item.rotation) > 1e-6:
            self.property_change_request.emit(item, "rotation", value)

    def _on_opacity_changed(self, value: float):
        if self._ignore_updates or not self._current_items:
            return
        item = self._current_items[0]
        if abs(value - item.opacity) > 1e-6:
            self.property_change_request.emit(item, "opacity", value)

    # ------------------------------------------------------------------
    # 文本属性修改
    # ------------------------------------------------------------------
    def _on_text_property_changed(self, *args):
        if self._ignore_updates or not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, TextItem):
            return

        sender = self.sender()
        if sender is self._combo_font:
            self.property_change_request.emit(item, "font_name", self._combo_font.currentText())
        elif sender is self._spin_font_size:
            self.property_change_request.emit(item, "font_size", self._spin_font_size.value())
        elif sender is self._chk_bold:
            self.property_change_request.emit(item, "bold", self._chk_bold.isChecked())
        elif sender is self._chk_italic:
            self.property_change_request.emit(item, "italic", self._chk_italic.isChecked())
        elif sender is self._combo_align:
            align_text = self._combo_align.currentText()
            align = REVERSE_ALIGNMENT_MAP.get(align_text, TextAlignment.LEFT)
            self.property_change_request.emit(item, "alignment", align)
        elif sender is self._spin_line_spacing:
            self.property_change_request.emit(item, "line_spacing", self._spin_line_spacing.value())

    def _choose_font_color(self):
        if not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, TextItem):
            return
        color = QColorDialog.getColor(QColor.fromRgbF(*item.font_color), self, "选择字体颜色")
        if color.isValid():
            self._set_color_button(self._btn_font_color, (color.redF(), color.greenF(), color.blueF()))
            self.property_change_request.emit(item, "font_color", (color.redF(), color.greenF(), color.blueF()))

    # ------------------------------------------------------------------
    # 图像属性修改
    # ------------------------------------------------------------------
    def _on_image_property_changed(self):
        if self._ignore_updates or not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, ImageItem):
            return
        self.property_change_request.emit(item, "keep_aspect_ratio", self._chk_keep_ratio.isChecked())

    # ------------------------------------------------------------------
    # 形状属性修改
    # ------------------------------------------------------------------
    def _on_shape_fill_toggled(self, checked: bool):
        if self._ignore_updates or not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, ShapeItem):
            return
        self._btn_fill_color.setEnabled(checked)
        if checked:
            # 如果启用填充，默认使用当前填充色或黑色
            color = item.fill_color or (0, 0, 0)
            self._set_color_button(self._btn_fill_color, color)
            self.property_change_request.emit(item, "fill_color", color)
        else:
            self._set_color_button(self._btn_fill_color, (1, 1, 1))
            self.property_change_request.emit(item, "fill_color", None)

    def _choose_fill_color(self):
        if not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, ShapeItem) or item.fill_color is None:
            return
        color = QColorDialog.getColor(QColor.fromRgbF(*item.fill_color), self, "选择填充颜色")
        if color.isValid():
            rgb = (color.redF(), color.greenF(), color.blueF())
            self._set_color_button(self._btn_fill_color, rgb)
            self.property_change_request.emit(item, "fill_color", rgb)

    def _choose_stroke_color(self):
        if not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, ShapeItem):
            return
        color = QColorDialog.getColor(QColor.fromRgbF(*item.stroke_color), self, "选择描边颜色")
        if color.isValid():
            rgb = (color.redF(), color.greenF(), color.blueF())
            self._set_color_button(self._btn_stroke_color, rgb)
            self.property_change_request.emit(item, "stroke_color", rgb)

    def _on_shape_property_changed(self):
        if self._ignore_updates or not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, ShapeItem):
            return
        sender = self.sender()
        if sender is self._spin_stroke_width:
            self.property_change_request.emit(item, "stroke_width", self._spin_stroke_width.value())
        elif sender is self._combo_line_style:
            idx = self._combo_line_style.currentIndex()
            style = LINE_STYLES[idx]
            self.property_change_request.emit(item, "line_style", style)

    # ------------------------------------------------------------------
    # 公式属性修改
    # ------------------------------------------------------------------
    def _choose_formula_color(self):
        if not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, FormulaItem):
            return
        color = QColorDialog.getColor(QColor.fromRgbF(*item.color), self, "选择公式颜色")
        if color.isValid():
            rgb = (color.redF(), color.greenF(), color.blueF())
            self._set_color_button(self._btn_formula_color, rgb)
            self.property_change_request.emit(item, "color", rgb)

    def _on_formula_property_changed(self):
        if self._ignore_updates or not self._current_items:
            return
        item = self._current_items[0]
        if not isinstance(item, FormulaItem):
            return
        self.property_change_request.emit(item, "font_size", self._spin_formula_size.value())

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _set_color_button(button: QPushButton, rgb: Tuple[float, float, float]):
        color = QColor.fromRgbF(rgb[0], rgb[1], rgb[2])
        button.setStyleSheet(f"background-color: {color.name()}; border: 1px solid #999;")

    def _clear_panel(self):
        """隐藏所有属性组，重置提示。"""
        self._multi_label.setVisible(False)
        for group in [self._group_general, self._group_text, self._group_image,
                      self._group_shape, self._group_formula, self._group_annot, self._group_field]:
            group.setVisible(False)

    @staticmethod
    def _create_double_spin(min_val: float, max_val: float, step: float,
                            decimals: int = 2) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(min_val, max_val)
        spin.setSingleStep(step)
        spin.setDecimals(decimals)
        spin.setKeyboardTracking(False)
        return spin