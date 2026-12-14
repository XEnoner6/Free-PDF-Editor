"""
设置对话框：允许用户修改应用全局配置，包括自动保存、临时路径、界面语言等。
修改后的配置通过 AppConfig 持久化，并通知主窗口应用新设置。
"""

import os
import logging
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal, QSettings
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox,
    QSpinBox, QCheckBox, QLineEdit, QComboBox, QPushButton,
    QFileDialog, QDialogButtonBox, QMessageBox, QTabWidget, QWidget, QLabel,
)

from ..utils.config import AppConfig

logger = logging.getLogger(__name__)


class SettingsDialog(QDialog):
    """
    应用程序设置对话框。

    参数:
        config: AppConfig 实例，用于读取和写入配置。
        parent: 父窗口。
    """

    # 当设置被应用时发射此信号（例如主窗口可连接以更新自动保存定时器）
    settings_applied = pyqtSignal()

    def __init__(self, config: AppConfig, parent=None):
        super().__init__(parent)
        self._config = config

        self.setWindowTitle("设置")
        self.setMinimumWidth(500)

        # 创建选项卡
        self._tab_widget = QTabWidget()
        self._create_general_tab()
        self._create_save_tab()
        self._create_editor_tab()
        self._create_appearance_tab()

        # 按钮
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok |
            QDialogButtonBox.StandardButton.Apply |
            QDialogButtonBox.StandardButton.Cancel
        )
        button_box.button(QDialogButtonBox.StandardButton.Ok).clicked.connect(self._on_ok)
        button_box.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._on_apply)
        button_box.button(QDialogButtonBox.StandardButton.Cancel).clicked.connect(self.reject)

        main_layout = QVBoxLayout(self)
        main_layout.addWidget(self._tab_widget)
        main_layout.addWidget(button_box)

        self._load_settings()

    # ------------------------------------------------------------------
    # 通用设置选项卡
    # ------------------------------------------------------------------
    def _create_general_tab(self):
        tab = QWidget()
        layout = QFormLayout(tab)

        # 语言（预留）
        self._language_combo = QComboBox()
        self._language_combo.addItems(["简体中文", "English"])
        self._language_combo.setCurrentIndex(0)  # 默认中文，目前只支持中文
        self._language_combo.setEnabled(False)  # 国际化尚未实现
        layout.addRow("界面语言:", self._language_combo)

        # 最近文件数量
        self._recent_files_spin = QSpinBox()
        self._recent_files_spin.setRange(0, 50)
        self._recent_files_spin.setValue(10)
        layout.addRow("最近文件数量:", self._recent_files_spin)

        # 默认页面缩放模式
        self._default_zoom_combo = QComboBox()
        self._default_zoom_combo.addItems(["适合页面", "适合宽度", "实际大小"])
        layout.addRow("默认缩放:", self._default_zoom_combo)

        # 启动时恢复上次会话
        self._restore_session_check = QCheckBox("启动时检查恢复文件")
        self._restore_session_check.setChecked(True)
        layout.addRow(self._restore_session_check)

        self._tab_widget.addTab(tab, "通用")

    # ------------------------------------------------------------------
    # 保存设置选项卡
    # ------------------------------------------------------------------
    def _create_save_tab(self):
        tab = QWidget()
        layout = QFormLayout(tab)

        # 自动保存启用
        self._autosave_enabled_check = QCheckBox("启用自动保存")
        self._autosave_enabled_check.setChecked(True)
        layout.addRow(self._autosave_enabled_check)

        # 自动保存间隔
        self._autosave_interval_spin = QSpinBox()
        self._autosave_interval_spin.setRange(10, 3600)
        self._autosave_interval_spin.setValue(300)
        self._autosave_interval_spin.setSuffix(" 秒")
        layout.addRow("自动保存间隔:", self._autosave_interval_spin)

        # 临时文件目录
        temp_layout = QHBoxLayout()
        self._temp_dir_edit = QLineEdit()
        self._temp_dir_edit.setReadOnly(True)
        temp_layout.addWidget(self._temp_dir_edit)
        browse_btn = QPushButton("浏览...")
        browse_btn.clicked.connect(self._browse_temp_dir)
        temp_layout.addWidget(browse_btn)
        layout.addRow("临时目录:", temp_layout)

        # 默认保存格式提醒
        layout.addRow(QLabel("(文档保存时默认采用增量保存以提高性能)"))

        self._tab_widget.addTab(tab, "保存")

    # ------------------------------------------------------------------
    # 编辑器设置选项卡
    # ------------------------------------------------------------------
    def _create_editor_tab(self):
        tab = QWidget()
        layout = QFormLayout(tab)

        # 网格对齐
        self._snap_to_grid_check = QCheckBox("启用网格对齐")
        self._snap_to_grid_check.setChecked(False)
        layout.addRow(self._snap_to_grid_check)

        # 网格大小
        self._grid_size_spin = QSpinBox()
        self._grid_size_spin.setRange(1, 50)
        self._grid_size_spin.setValue(10)
        self._grid_size_spin.setSuffix(" px")
        layout.addRow("网格大小:", self._grid_size_spin)

        # 默认字体
        self._default_font_combo = QComboBox()
        self._default_font_combo.addItems(["Arial", "Helvetica", "Times New Roman", "宋体", "微软雅黑"])
        self._default_font_combo.setCurrentText("Arial")
        layout.addRow("默认字体:", self._default_font_combo)

        # 默认字号
        self._default_font_size_spin = QSpinBox()
        self._default_font_size_spin.setRange(6, 72)
        self._default_font_size_spin.setValue(12)
        layout.addRow("默认字号:", self._default_font_size_spin)

        self._tab_widget.addTab(tab, "编辑器")

    # ------------------------------------------------------------------
    # 外观设置选项卡
    # ------------------------------------------------------------------
    def _create_appearance_tab(self):
        tab = QWidget()
        layout = QFormLayout(tab)

        # 主题
        self._theme_combo = QComboBox()
        self._theme_combo.addItems(["默认", "浅色", "深色"])
        layout.addRow("主题:", self._theme_combo)

        # 工具栏图标大小
        self._icon_size_combo = QComboBox()
        self._icon_size_combo.addItems(["小", "中", "大"])
        self._icon_size_combo.setCurrentIndex(1)
        layout.addRow("图标大小:", self._icon_size_combo)

        # 侧边栏位置
        self._sidebar_side_combo = QComboBox()
        self._sidebar_side_combo.addItems(["左侧", "右侧"])
        layout.addRow("缩略图面板位置:", self._sidebar_side_combo)

        self._tab_widget.addTab(tab, "外观")

    # ------------------------------------------------------------------
    # 加载与保存
    # ------------------------------------------------------------------
    def _load_settings(self):
        """从 config 读取当前值填充到控件。"""
        # 通用
        lang = self._config.get("language", "zh_CN")
        idx = 0 if lang == "zh_CN" else 1
        self._language_combo.setCurrentIndex(idx)
        self._recent_files_spin.setValue(self._config.get("recent_files_count", 10))
        zoom_mode = self._config.get("default_zoom", "fit_page")
        zoom_map = {"fit_page": 0, "fit_width": 1, "actual": 2}
        self._default_zoom_combo.setCurrentIndex(zoom_map.get(zoom_mode, 0))
        self._restore_session_check.setChecked(self._config.get("check_recovery", True))

        # 保存
        autosave_enabled = self._config.get("autosave_enabled", True)
        self._autosave_enabled_check.setChecked(autosave_enabled)
        self._autosave_interval_spin.setValue(self._config.get("autosave_interval", 300))
        self._autosave_interval_spin.setEnabled(autosave_enabled)
        self._temp_dir_edit.setText(self._config.get("temp_dir", os.path.expanduser("~")))

        # 编辑器
        self._snap_to_grid_check.setChecked(self._config.get("snap_to_grid", False))
        self._grid_size_spin.setValue(self._config.get("grid_size", 10))
        self._default_font_combo.setCurrentText(self._config.get("default_font", "Arial"))
        self._default_font_size_spin.setValue(self._config.get("default_font_size", 12))

        # 外观
        theme = self._config.get("theme", "default")
        theme_map = {"default": 0, "light": 1, "dark": 2}
        self._theme_combo.setCurrentIndex(theme_map.get(theme, 0))
        icon_size = self._config.get("icon_size", "medium")
        icon_map = {"small": 0, "medium": 1, "large": 2}
        self._icon_size_combo.setCurrentIndex(icon_map.get(icon_size, 1))
        sidebar = self._config.get("thumbnails_side", "left")
        side_map = {"left": 0, "right": 1}
        self._sidebar_side_combo.setCurrentIndex(side_map.get(sidebar, 0))

    def _save_settings(self):
        """将界面值写回 config 并保存。"""
        # 通用
        lang_code = "zh_CN" if self._language_combo.currentIndex() == 0 else "en_US"
        self._config.set("language", lang_code)
        self._config.set("recent_files_count", self._recent_files_spin.value())
        zoom_mode = ["fit_page", "fit_width", "actual"][self._default_zoom_combo.currentIndex()]
        self._config.set("default_zoom", zoom_mode)
        self._config.set("check_recovery", self._restore_session_check.isChecked())

        # 保存
        self._config.set("autosave_enabled", self._autosave_enabled_check.isChecked())
        self._config.set("autosave_interval", self._autosave_interval_spin.value())
        self._config.set("temp_dir", self._temp_dir_edit.text())

        # 编辑器
        self._config.set("snap_to_grid", self._snap_to_grid_check.isChecked())
        self._config.set("grid_size", self._grid_size_spin.value())
        self._config.set("default_font", self._default_font_combo.currentText())
        self._config.set("default_font_size", self._default_font_size_spin.value())

        # 外观
        theme = ["default", "light", "dark"][self._theme_combo.currentIndex()]
        self._config.set("theme", theme)
        icon_size = ["small", "medium", "large"][self._icon_size_combo.currentIndex()]
        self._config.set("icon_size", icon_size)
        side = "left" if self._sidebar_side_combo.currentIndex() == 0 else "right"
        self._config.set("thumbnails_side", side)

        # 持久化保存
        self._config.save()

    # ------------------------------------------------------------------
    # 事件处理
    # ------------------------------------------------------------------
    def _on_ok(self):
        self._save_settings()
        self.settings_applied.emit()
        self.accept()

    def _on_apply(self):
        self._save_settings()
        self.settings_applied.emit()
        # 应用后不关闭对话框，保持打开

    def _browse_temp_dir(self):
        """选择临时文件目录。"""
        current_dir = self._temp_dir_edit.text() or os.path.expanduser("~")
        directory = QFileDialog.getExistingDirectory(self, "选择临时文件目录", current_dir)
        if directory:
            self._temp_dir_edit.setText(directory)