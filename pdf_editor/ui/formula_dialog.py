"""
公式编辑对话框：提供 LaTeX 源码输入与实时渲染预览。
通过 FormulaRenderer 渲染预览图像，用户确认后返回公式数据供主窗口调用。
"""

import logging
from typing import Optional, Tuple

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap, QColor, QFont
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit,
    QSpinBox, QPushButton, QColorDialog, QDialogButtonBox,
    QSizePolicy, QFrame, QMessageBox,
)

from ..rendering.formula_editor import FormulaRenderer

logger = logging.getLogger(__name__)

class FormulaDialog(QDialog):
    """
    公式编辑对话框。

    使用方法:
        dlg = FormulaDialog(renderer, parent)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            data = dlg.get_data()
            # data 包含 'latex', 'font_size', 'color'
    """

    def __init__(self, renderer: FormulaRenderer, parent=None):
        super().__init__(parent)
        self._renderer = renderer
        self._latex_source: str = ""
        self._font_size: float = 14.0
        self._color: Tuple[float, float, float] = (0.0, 0.0, 0.0)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._update_preview)

        self._init_ui()
        self._apply_defaults()

    def _init_ui(self):
        self.setWindowTitle("插入公式")
        self.setMinimumSize(520, 500)
        layout = QVBoxLayout(self)

        # 公式模板（WPS 风格快捷按钮）
        templates_layout = QHBoxLayout()
        templates_layout.addWidget(QLabel("模板:"))
        templates = [
            ("分式", r"\frac{a}{b}"),
            ("根号", r"\sqrt{x}"),
            ("上标", r"x^{2}"),
            ("下标", r"x_{i}"),
            ("求和", r"\sum_{i=1}^{n}"),
            ("积分", r"\int_{a}^{b}"),
            ("矩阵", r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}"),
            ("极限", r"\lim_{x \to 0}"),
        ]
        for name, code in templates:
            btn = QPushButton(name)
            btn.setFixedWidth(50)
            btn.setToolTip(code)
            btn.clicked.connect(lambda checked, c=code: self._insert_template(c))
            templates_layout.addWidget(btn)
        templates_layout.addStretch()
        layout.addLayout(templates_layout)

        # LaTeX 输入区域
        layout.addWidget(QLabel("LaTeX 源码（无需 $ 符号）:"))
        self._latex_edit = QTextEdit()
        self._latex_edit.setPlaceholderText("例如: \\frac{a}{b}")
        self._latex_edit.setMaximumHeight(80)
        self._latex_edit.textChanged.connect(self._on_latex_text_changed)
        layout.addWidget(self._latex_edit)

        # 预览区域
        preview_label_title = QLabel("预览:")
        layout.addWidget(preview_label_title)

        self._preview_frame = QFrame()
        self._preview_frame.setFrameShape(QFrame.Shape.StyledPanel)
        self._preview_frame.setStyleSheet("background-color: white;")
        preview_frame_layout = QVBoxLayout(self._preview_frame)
        self._preview_label = QLabel()
        self._preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_label.setMinimumSize(300, 120)
        self._preview_label.setText("（预览区域）")
        preview_frame_layout.addWidget(self._preview_label)
        layout.addWidget(self._preview_frame)

        # 字体大小和颜色选择
        options_layout = QHBoxLayout()
        options_layout.addWidget(QLabel("字号:"))
        self._font_size_spin = QSpinBox()
        self._font_size_spin.setRange(6, 200)
        self._font_size_spin.setValue(14)
        self._font_size_spin.valueChanged.connect(self._on_font_size_changed)
        options_layout.addWidget(self._font_size_spin)

        options_layout.addSpacing(15)
        options_layout.addWidget(QLabel("颜色:"))
        self._color_button = QPushButton()
        self._color_button.setFixedSize(30, 30)
        self._color_button.clicked.connect(self._choose_color)
        options_layout.addWidget(self._color_button)
        options_layout.addStretch()
        layout.addLayout(options_layout)

        # 按钮
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._on_accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _apply_defaults(self):
        """设置默认颜色按钮样式。"""
        self._update_color_button()

    def _update_color_button(self):
        """根据当前 self._color 更新颜色按钮的样式。"""
        r, g, b = self._color
        qcolor = QColor.fromRgbF(r, g, b)
        self._color_button.setStyleSheet(
            f"background-color: {qcolor.name()}; border: 1px solid #888;"
        )

    # ------------------------------------------------------------------
    # 槽函数
    # ------------------------------------------------------------------
    def _insert_template(self, code: str):
        """插入公式模板到编辑器。"""
        cursor = self._latex_edit.textCursor()
        cursor.insertText(code)
        self._latex_edit.setTextCursor(cursor)
        self._latex_edit.setFocus()
        self._preview_timer.start(200)

    def _on_latex_text_changed(self):
        """文本改变时重启预览定时器（防抖）。"""
        self._preview_timer.start(400)  # 400 毫秒延迟

    def _on_font_size_changed(self, value: int):
        self._font_size = float(value)
        self._preview_timer.start(400)

    def _choose_color(self):
        """打开颜色选择器。"""
        qcolor = QColorDialog.getColor(
            QColor.fromRgbF(*self._color), self, "选择公式颜色"
        )
        if qcolor.isValid():
            self._color = (qcolor.redF(), qcolor.greenF(), qcolor.blueF())
            self._update_color_button()
            self._preview_timer.start(400)

    def _update_preview(self):
        """渲染 LaTeX 并更新预览图像。"""
        latex = self._latex_edit.toPlainText().strip()
        if not latex:
            self._preview_label.setText("（预览区域）")
            return

        try:
            result = self._renderer.render(
                latex, self._font_size, self._color
            )
            if result is None or "data" not in result:
                self._preview_label.setText("渲染失败")
                return

            image_data = result["data"]
            pixmap = QPixmap()
            pixmap.loadFromData(image_data)
            if pixmap.isNull():
                self._preview_label.setText("无效的图像数据")
                return

            # 缩放预览图以适应预览区域（保持比例）
            max_w = self._preview_label.width() - 10
            max_h = self._preview_label.height() - 10
            if pixmap.width() > max_w or pixmap.height() > max_h:
                pixmap = pixmap.scaled(
                    max_w, max_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            self._preview_label.setPixmap(pixmap)
        except Exception as e:
            logger.exception("公式预览出错")
            self._preview_label.setText(f"渲染异常: {e}")

    def _on_accept(self):
        """确定按钮处理。"""
        latex = self._latex_edit.toPlainText().strip()
        if not latex:
            QMessageBox.warning(self, "输入为空", "请输入 LaTeX 代码。")
            return
        self._latex_source = latex
        self.accept()

    # ------------------------------------------------------------------
    # 公共方法
    # ------------------------------------------------------------------
    def get_data(self) -> dict:
        """
        返回对话框收集的公式数据。

        Returns:
            包含 'latex', 'font_size', 'color' 的字典。
        """
        return {
            "latex": self._latex_source,
            "font_size": self._font_size,
            "color": self._color,
        }