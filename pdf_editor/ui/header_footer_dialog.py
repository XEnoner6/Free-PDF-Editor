"""
页眉页脚对话框：添加或编辑页面上的页眉和页脚。
支持自定义文本、占位符、位置、字体样式，
以及奇偶页不同的选项。
"""

import logging
from typing import Optional, Tuple

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox,
    QRadioButton, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox,
    QCheckBox, QPushButton, QColorDialog, QLabel,
    QDialogButtonBox, QButtonGroup, QWidget, QMessageBox,
)

from .busy import PageProgress
from ..core.page import Page
from ..core.content_items import TextItem
from ..core.header_footer import (
    HeaderFooterManager,
    CUSTOM_KEY_HEADER,
    CUSTOM_KEY_FOOTER,
)

logger = logging.getLogger(__name__)

# 预置占位符按钮
PLACEHOLDERS = {
    "{page}": "页码",
    "{total}": "总页数",
    "{date}": "当前日期",
    "{time}": "当前时间",
}

FONT_NAMES = [
    "Arial", "Helvetica", "Times New Roman", "Courier New",
    "宋体", "黑体", "微软雅黑", "Georgia", "Verdana",
]


class HeaderFooterDialog(QDialog):
    """
    页眉页脚编辑对话框。

    使用 HeaderFooterManager 将配置应用到页面。
    """

    def __init__(self, manager: HeaderFooterManager, parent=None):
        super().__init__(parent)
        self._manager = manager
        self._current_page: Optional[Page] = None
        self._text_color: Tuple[float, float, float] = (0.0, 0.0, 0.0)  # 黑色

        self._init_ui()
        self._update_color_button()

    def set_current_page(self, page: Page):
        """设置要应用页眉页脚的目标页面。"""
        self._current_page = page

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _init_ui(self):
        self.setWindowTitle("页眉页脚")
        self.setMinimumWidth(500)

        main_layout = QVBoxLayout(self)

        # 类型：页眉 / 页脚
        type_group = QGroupBox("类型")
        type_layout = QHBoxLayout(type_group)
        self._header_radio = QRadioButton("页眉")
        self._header_radio.setChecked(True)
        self._footer_radio = QRadioButton("页脚")
        self._type_group = QButtonGroup(self)
        self._type_group.addButton(self._header_radio, 0)
        self._type_group.addButton(self._footer_radio, 1)
        type_layout.addWidget(self._header_radio)
        type_layout.addWidget(self._footer_radio)
        type_layout.addStretch()
        main_layout.addWidget(type_group)

        # 文本输入
        text_group = QGroupBox("内容")
        text_layout = QVBoxLayout(text_group)

        # 通用文本输入
        self._text_edit = QLineEdit()
        self._text_edit.setPlaceholderText("输入页眉/页脚文本，可使用下方占位符...")
        text_layout.addWidget(self._text_edit)

        # 占位符按钮行
        ph_layout = QHBoxLayout()
        ph_layout.addWidget(QLabel("插入占位符:"))
        for placeholder, label in PLACEHOLDERS.items():
            btn = QPushButton(label)
            btn.setFixedWidth(60)
            btn.clicked.connect(lambda checked, ph=placeholder: self._insert_placeholder(ph))
            ph_layout.addWidget(btn)
        ph_layout.addStretch()
        text_layout.addLayout(ph_layout)

        main_layout.addWidget(text_group)

        # 位置选择
        pos_group = QGroupBox("水平位置")
        pos_layout = QHBoxLayout(pos_group)
        self._pos_left_radio = QRadioButton("左")
        self._pos_center_radio = QRadioButton("中")
        self._pos_right_radio = QRadioButton("右")
        self._pos_center_radio.setChecked(True)
        self._pos_group = QButtonGroup(self)
        self._pos_group.addButton(self._pos_left_radio, 0)
        self._pos_group.addButton(self._pos_center_radio, 1)
        self._pos_group.addButton(self._pos_right_radio, 2)
        pos_layout.addWidget(self._pos_left_radio)
        pos_layout.addWidget(self._pos_center_radio)
        pos_layout.addWidget(self._pos_right_radio)
        pos_layout.addStretch()
        main_layout.addWidget(pos_group)

        # 字体样式
        style_group = QGroupBox("样式")
        style_layout = QFormLayout(style_group)

        self._font_combo = QComboBox()
        self._font_combo.addItems(FONT_NAMES)
        style_layout.addRow("字体:", self._font_combo)

        self._font_size_spin = QSpinBox()
        self._font_size_spin.setRange(6, 72)
        self._font_size_spin.setValue(10)
        style_layout.addRow("字号:", self._font_size_spin)

        color_layout = QHBoxLayout()
        self._color_btn = QPushButton()
        self._color_btn.setFixedSize(30, 30)
        self._color_btn.clicked.connect(self._choose_color)
        color_layout.addWidget(self._color_btn)
        color_layout.addStretch()
        style_layout.addRow("颜色:", color_layout)

        self._opacity_spin = QDoubleSpinBox()
        self._opacity_spin.setRange(0.0, 1.0)
        self._opacity_spin.setSingleStep(0.05)
        self._opacity_spin.setValue(1.0)
        style_layout.addRow("不透明度:", self._opacity_spin)

        main_layout.addWidget(style_group)

        # 奇偶页不同选项
        odd_even_group = QGroupBox("奇偶页")
        odd_layout = QVBoxLayout(odd_even_group)

        self._odd_even_check = QCheckBox("奇偶页不同")
        self._odd_even_check.toggled.connect(self._on_odd_even_toggled)
        odd_layout.addWidget(self._odd_even_check)

        odd_even_stack = QVBoxLayout()
        self._odd_text_label = QLabel("奇数页文本:")
        self._odd_text_edit = QLineEdit()
        self._odd_text_edit.setPlaceholderText("奇数页的页眉/页脚...")
        self._even_text_label = QLabel("偶数页文本:")
        self._even_text_edit = QLineEdit()
        self._even_text_edit.setPlaceholderText("偶数页的页眉/页脚...")

        odd_even_stack.addWidget(self._odd_text_label)
        odd_even_stack.addWidget(self._odd_text_edit)
        odd_even_stack.addWidget(self._even_text_label)
        odd_even_stack.addWidget(self._even_text_edit)
        odd_layout.addLayout(odd_even_stack)

        # 初始禁用
        self._odd_text_label.setVisible(False)
        self._odd_text_edit.setVisible(False)
        self._even_text_label.setVisible(False)
        self._even_text_edit.setVisible(False)

        main_layout.addWidget(odd_even_group)

        # 应用范围
        apply_group = QGroupBox("应用范围")
        apply_layout = QHBoxLayout(apply_group)
        self._current_page_radio = QRadioButton("仅当前页面")
        self._current_page_radio.setChecked(True)
        self._all_pages_radio = QRadioButton("所有页面")
        self._apply_group = QButtonGroup(self)
        self._apply_group.addButton(self._current_page_radio, 0)
        self._apply_group.addButton(self._all_pages_radio, 1)
        apply_layout.addWidget(self._current_page_radio)
        apply_layout.addWidget(self._all_pages_radio)

        # 当选择“仅当前页面”时，奇偶页不同应被禁用（因为单个页面无奇偶之分）
        self._current_page_radio.toggled.connect(self._update_odd_even_availability)

        main_layout.addWidget(apply_group)

        # 按钮
        btn_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.accepted.connect(self._on_accept)
        btn_box.rejected.connect(self.reject)
        main_layout.addWidget(btn_box)

    def _insert_placeholder(self, placeholder: str):
        """在文本框中当前光标位置插入占位符。"""
        self._text_edit.insert(placeholder)

    def _choose_color(self):
        color = QColorDialog.getColor(
            QColor.fromRgbF(*self._text_color), self, "选择文字颜色"
        )
        if color.isValid():
            self._text_color = (color.redF(), color.greenF(), color.blueF())
            self._update_color_button()

    def _update_color_button(self):
        qcolor = QColor.fromRgbF(*self._text_color)
        self._color_btn.setStyleSheet(
            f"background-color: {qcolor.name()}; border: 1px solid #888;"
        )

    def _on_odd_even_toggled(self, checked: bool):
        """显示或隐藏奇偶页文本输入框。"""
        self._odd_text_label.setVisible(checked)
        self._odd_text_edit.setVisible(checked)
        self._even_text_label.setVisible(checked)
        self._even_text_edit.setVisible(checked)

    def _update_odd_even_availability(self):
        """如果选择了‘仅当前页面’，则禁用奇偶页不同的选项。"""
        single_page = self._current_page_radio.isChecked()
        self._odd_even_check.setEnabled(not single_page)
        if single_page:
            self._odd_even_check.setChecked(False)

    def _get_position(self) -> str:
        """获取当前选择的位置字符串。"""
        if self._pos_left_radio.isChecked():
            return "left"
        elif self._pos_right_radio.isChecked():
            return "right"
        else:
            return "center"

    def _on_accept(self):
        """收集参数并调用管理器应用页眉/页脚。"""
        if not self._current_page and self._current_page_radio.isChecked():
            QMessageBox.warning(self, "无页面", "未设置当前页面。")
            return

        is_header = self._header_radio.isChecked()
        text = self._text_edit.text().strip()
        if not text and not (self._odd_even_check.isChecked() and self._all_pages_radio.isChecked()):
            QMessageBox.warning(self, "内容为空", "请输入页眉/页脚内容。")
            return

        position = self._get_position()
        font_name = self._font_combo.currentText()
        font_size = self._font_size_spin.value()
        color = self._text_color
        opacity = self._opacity_spin.value()

        use_odd_even = self._odd_even_check.isChecked() and self._all_pages_radio.isChecked()
        odd_text = self._odd_text_edit.text().strip() if use_odd_even else text
        even_text = self._even_text_edit.text().strip() if use_odd_even else text

        if use_odd_even and not (odd_text and even_text):
            QMessageBox.warning(self, "内容为空", "请把奇数页和偶数页的内容都填上。")
            return

        try:
            if self._all_pages_radio.isChecked():
                # 应用到所有页面。页数多时要一会儿：窗口标题上显示做到第几页，窗口不会卡住
                title = self.windowTitle()
                progress = PageProgress(lambda done, total: self.setWindowTitle(
                    f"{title} — 正在添加 {done} / {total} 页"))
                apply = (self._manager.apply_header_to_document if is_header
                         else self._manager.apply_footer_to_document)
                self.setEnabled(False)
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    apply(
                        # 奇偶页不同时：text 用在偶数页，odd_text 用在奇数页
                        text=even_text if use_odd_even else text,
                        odd_even=use_odd_even,
                        odd_text=odd_text,
                        position=position,
                        font_name=font_name,
                        font_size=font_size,
                        color=color,
                        opacity=opacity,
                        progress=progress.tick,
                    )
                finally:
                    QApplication.restoreOverrideCursor()
                    self.setEnabled(True)
                    self.setWindowTitle(title)
            else:
                # 仅当前页面
                if not self._current_page:
                    return
                if is_header:
                    item = self._manager.add_header(
                        self._current_page,
                        text=text,
                        position=position,
                        font_name=font_name,
                        font_size=font_size,
                        color=color,
                        opacity=opacity,
                    )
                else:
                    item = self._manager.add_footer(
                        self._current_page,
                        text=text,
                        position=position,
                        font_name=font_name,
                        font_size=font_size,
                        color=color,
                        opacity=opacity,
                    )
            self.accept()
        except Exception as e:
            logger.exception("应用页眉页脚失败")
            QMessageBox.critical(self, "错误", f"添加页眉页脚失败:\n{e}")