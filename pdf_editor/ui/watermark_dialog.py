"""
水印对话框：提供文字和图片水印的添加/编辑界面。
支持选择水印类型、设置文本、字体、颜色、不透明度、旋转、
平铺选项以及应用于当前页面或所有页面。
"""

import logging
from typing import Optional, Tuple
import os
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox,
    QRadioButton, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox,
    QCheckBox, QPushButton, QColorDialog, QFileDialog, QLabel,
    QDialogButtonBox, QButtonGroup, QStackedWidget, QWidget,
    QMessageBox,
)

from .busy import PageProgress
from ..core.watermark import WatermarkEngine
from ..core.page import Page

logger = logging.getLogger(__name__)

# 预设字体列表
FONT_NAMES = [
    "Arial", "Helvetica", "Times New Roman", "Courier New",
    "宋体", "黑体", "微软雅黑", "Georgia", "Verdana",
]


class WatermarkDialog(QDialog):
    """
    水印添加/编辑对话框。

    使用 WatermarkEngine 将配置的水印应用到页面。
    可通过 apply_to_all 参数控制是仅当前页还是全部页面。
    """

    def __init__(self, engine: WatermarkEngine, parent=None):
        super().__init__(parent)
        self._engine = engine
        self._current_page: Optional[Page] = None  # 由调用者设置
        self._color: Tuple[float, float, float] = (0.8, 0.8, 0.8)  # 默认浅灰
        self._image_path: str = ""

        self._init_ui()
        self._update_color_button()

    def set_current_page(self, page: Page):
        """设置要应用水印的目标页面（可选，若为 None 则应用全部页）。"""
        self._current_page = page

    def _init_ui(self):
        self.setWindowTitle("添加水印")
        self.setMinimumWidth(450)

        main_layout = QVBoxLayout(self)

        # 类型选择
        type_group = QGroupBox("水印类型")
        type_layout = QHBoxLayout(type_group)
        self._text_radio = QRadioButton("文字水印")
        self._text_radio.setChecked(True)
        self._image_radio = QRadioButton("图片水印")
        self._type_group = QButtonGroup(self)
        self._type_group.addButton(self._text_radio, 0)
        self._type_group.addButton(self._image_radio, 1)
        type_layout.addWidget(self._text_radio)
        type_layout.addWidget(self._image_radio)
        type_layout.addStretch()
        main_layout.addWidget(type_group)

        # 堆叠窗口：文字页和图片页
        self._stack = QStackedWidget()
        self._create_text_page()
        self._create_image_page()
        main_layout.addWidget(self._stack)

        # 通用属性
        common_group = QGroupBox("通用属性")
        common_layout = QFormLayout(common_group)

        self._opacity_spin = QDoubleSpinBox()
        self._opacity_spin.setRange(0.0, 1.0)
        self._opacity_spin.setSingleStep(0.05)
        self._opacity_spin.setValue(0.3)
        common_layout.addRow("不透明度:", self._opacity_spin)

        self._rotation_spin = QDoubleSpinBox()
        self._rotation_spin.setRange(0, 360)
        self._rotation_spin.setValue(45.0)
        self._rotation_spin.setSuffix("°")
        common_layout.addRow("旋转:", self._rotation_spin)

        # 平铺选项
        self._tiled_check = QCheckBox("平铺")
        self._tiled_check.toggled.connect(self._on_tiled_toggled)
        common_layout.addRow(self._tiled_check)

        # 平铺间距（仅当平铺时可用）
        spacing_layout = QHBoxLayout()
        self._spacing_x_spin = QDoubleSpinBox()
        self._spacing_x_spin.setRange(0, 2000)
        self._spacing_x_spin.setValue(200)
        self._spacing_x_spin.setSuffix(" pt")
        self._spacing_x_spin.setEnabled(False)
        spacing_layout.addWidget(QLabel("水平间距:"))
        spacing_layout.addWidget(self._spacing_x_spin)

        self._spacing_y_spin = QDoubleSpinBox()
        self._spacing_y_spin.setRange(0, 2000)
        self._spacing_y_spin.setValue(200)
        self._spacing_y_spin.setSuffix(" pt")
        self._spacing_y_spin.setEnabled(False)
        spacing_layout.addWidget(QLabel("垂直间距:"))
        spacing_layout.addWidget(self._spacing_y_spin)
        spacing_layout.addStretch()
        common_layout.addRow(spacing_layout)

        main_layout.addWidget(common_group)

        # 应用范围
        apply_layout = QHBoxLayout()
        self._current_page_radio = QRadioButton("仅当前页面")
        self._current_page_radio.setChecked(True)
        self._all_pages_radio = QRadioButton("所有页面")
        apply_layout.addWidget(self._current_page_radio)
        apply_layout.addWidget(self._all_pages_radio)
        main_layout.addLayout(apply_layout)

        # 按钮
        btn_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.accepted.connect(self._on_accept)
        btn_box.rejected.connect(self.reject)
        main_layout.addWidget(btn_box)

        # 类型切换
        self._text_radio.toggled.connect(self._on_type_changed)
        # 初始显示文字页
        self._stack.setCurrentIndex(0)

    def _create_text_page(self):
        """文字水印设置页。"""
        page = QWidget()
        layout = QFormLayout(page)

        self._text_edit = QLineEdit()
        self._text_edit.setText("Confidential")
        layout.addRow("水印文字:", self._text_edit)

        self._font_combo = QComboBox()
        self._font_combo.addItems(FONT_NAMES)
        self._font_combo.setCurrentText("Arial")
        layout.addRow("字体:", self._font_combo)

        self._font_size_spin = QSpinBox()
        self._font_size_spin.setRange(6, 200)
        self._font_size_spin.setValue(48)
        layout.addRow("字号:", self._font_size_spin)

        color_layout = QHBoxLayout()
        self._text_color_btn = QPushButton()
        self._text_color_btn.setFixedSize(30, 30)
        self._text_color_btn.clicked.connect(self._choose_color)
        color_layout.addWidget(self._text_color_btn)
        color_layout.addStretch()
        layout.addRow("颜色:", color_layout)

        self._stack.addWidget(page)

    def _create_image_page(self):
        """图片水印设置页。"""
        page = QWidget()
        layout = QFormLayout(page)

        img_layout = QHBoxLayout()
        self._image_path_label = QLineEdit()
        self._image_path_label.setReadOnly(True)
        self._image_path_label.setPlaceholderText("选择图片文件...")
        img_layout.addWidget(self._image_path_label)
        browse_btn = QPushButton("浏览...")
        browse_btn.clicked.connect(self._browse_image)
        img_layout.addWidget(browse_btn)
        layout.addRow("图片:", img_layout)

        self._image_preview_label = QLabel()
        self._image_preview_label.setFixedSize(150, 100)
        self._image_preview_label.setStyleSheet("border: 1px solid gray;")
        self._image_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_preview_label.setText("(无预览)")
        layout.addRow("预览:", self._image_preview_label)

        self._img_scale_spin = QDoubleSpinBox()
        self._img_scale_spin.setRange(0.05, 2.0)
        self._img_scale_spin.setSingleStep(0.05)
        self._img_scale_spin.setValue(0.3)
        self._img_scale_spin.setDecimals(2)
        layout.addRow("缩放比例:", self._img_scale_spin)

        self._stack.addWidget(page)

    # ------------------------------------------------------------------
    # 槽函数
    # ------------------------------------------------------------------
    def _on_type_changed(self):
        if self._text_radio.isChecked():
            self._stack.setCurrentIndex(0)
        else:
            self._stack.setCurrentIndex(1)

    def _on_tiled_toggled(self, checked: bool):
        self._spacing_x_spin.setEnabled(checked)
        self._spacing_y_spin.setEnabled(checked)

    def _choose_color(self):
        color = QColorDialog.getColor(
            QColor.fromRgbF(*self._color), self, "选择水印颜色"
        )
        if color.isValid():
            self._color = (color.redF(), color.greenF(), color.blueF())
            self._update_color_button()

    def _update_color_button(self):
        qcolor = QColor.fromRgbF(*self._color)
        self._text_color_btn.setStyleSheet(
            f"background-color: {qcolor.name()}; border: 1px solid #888;"
        )

    def _browse_image(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择水印图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.bmp)"
        )
        if file_path:
            self._image_path = file_path
            self._image_path_label.setText(file_path)
            pix = QPixmap(file_path)
            if not pix.isNull():
                self._image_preview_label.setPixmap(
                    pix.scaled(
                        self._image_preview_label.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            else:
                self._image_preview_label.setText("(无效图片)")

    def _get_target_pages(self):
        """根据单选按钮返回要应用水印的页面列表。"""
        if not self._current_page:
            return []
        doc = self._engine.document
        if self._all_pages_radio.isChecked():
            return list(doc.pages)
        else:
            return [self._current_page]

    def _each_page(self, pages):
        """逐页处理。页数多时要一会儿：窗口标题上显示做到第几页，窗口不会卡住。"""
        total = len(pages)
        if total > 1:
            self._busy_title = self.windowTitle()
            self.setEnabled(False)
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        title = self.windowTitle()
        progress = PageProgress(lambda done, n: self.setWindowTitle(f"{title} — 正在添加 {done} / {n} 页"))
        for i, page in enumerate(pages):
            yield page
            progress.tick(i + 1, total)

    def _end_busy(self):
        title = getattr(self, "_busy_title", None)
        if title is not None:
            self._busy_title = None
            QApplication.restoreOverrideCursor()
            self.setEnabled(True)
            self.setWindowTitle(title)

    def _on_accept(self):
        pages = self._get_target_pages()
        if not pages:
            QMessageBox.warning(self, "无页面", "没有可用的页面。")
            return

        opacity = self._opacity_spin.value()
        rotation = self._rotation_spin.value()
        tiled = self._tiled_check.isChecked()
        spacing_x = self._spacing_x_spin.value() if tiled else None
        spacing_y = self._spacing_y_spin.value() if tiled else None

        try:
            if self._text_radio.isChecked():
                text = self._text_edit.text().strip()
                if not text:
                    QMessageBox.warning(self, "输入为空", "请输入水印文字。")
                    return
                font_name = self._font_combo.currentText()
                font_size = self._font_size_spin.value()
                color = self._color
                for page in self._each_page(pages):
                    self._engine.add_text_watermark(
                        page,
                        text=text,
                        font_name=font_name,
                        font_size=font_size,
                        color=color,
                        opacity=opacity,
                        rotation=rotation,
                        tiled=tiled,
                        spacing_x=spacing_x,
                        spacing_y=spacing_y,
                    )
            else:
                if not self._image_path or not os.path.isfile(self._image_path):
                    QMessageBox.warning(self, "缺少图片", "请选择有效的图片文件。")
                    return
                scale = self._img_scale_spin.value()
                for page in self._each_page(pages):
                    self._engine.add_image_watermark(
                        page,
                        image_data=self._image_path,
                        scale=scale,
                        opacity=opacity,
                        rotation=rotation,
                        tiled=tiled,
                        spacing_x=spacing_x,
                        spacing_y=spacing_y,
                    )
            self.accept()
        except Exception as e:
            logger.exception("添加水印失败")
            self._end_busy()
            QMessageBox.critical(self, "错误", f"添加水印失败:\n{e}")
        finally:
            self._end_busy()