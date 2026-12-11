"""
主窗口：PDF 编辑器的中心界面，管理菜单、工具栏、可停靠面板、状态栏，
并协调核心模块与 UI 组件的交互。
"""

import os
import logging
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QSize, QTimer
from PyQt6.QtGui import QAction, QIcon, QKeySequence
from PyQt6.QtWidgets import (
    QMainWindow, QMenuBar, QMenu, QToolBar, QStatusBar, QLabel,
    QDockWidget, QMessageBox, QFileDialog, QApplication,
    QPushButton, QSlider, QDialog,
)

from ..core.document import Document
from ..core.operators import CommandHistory
from ..core.text_editor import TextEditor
from ..core.image_editor import ImageEditor
from ..core.shape_editor import ShapeEditor
from ..core.formula_editor import FormulaEditor
from ..core.layer_manager import LayerManager
from ..core.page_manager import PageManager
from ..core.search import TextSearcher
from ..core.annotations import AnnotationEngine
from ..core.form_editor import FormEditor
from ..core.signature import SignatureManager
from ..core.watermark import WatermarkEngine
from ..core.header_footer import HeaderFooterManager
from ..core.bookmarks import BookmarkManager
from ..core.links import LinkManager
from ..core.metadata import MetadataEditor
from ..core.security import SecurityManager
from ..core.merger import DocumentMerger
from ..core.measure import MeasurementTools
from ..core.spell_checks import SpellChecker
from ..core.autosave import AutoSaver
from ..core.history import VersionHistory
from ..core.cache import RenderCache
from ..core.scripting import ScriptEngine

from ..rendering.page_renderer import PageRenderer
from ..rendering.selection import SelectionManager
from ..utils.config import AppConfig
from ..utils.logger import setup_logging

from .canvas_widget import CanvasWidget
from .toolbar import ToolBar
from .property_panel import PropertyPanel
from .formula_dialog import FormulaDialog
from .search_dialog import SearchDialog
from .page_thumbnails import PageThumbnailsWidget
from .annotation_tool import AnnotationToolBar
from .signature_dialog import SignatureDialog
from .form_designer import FormDesignerToolbar
from .print_dialog import PrintDialog
from .settings_dialog import SettingsDialog
from .watermark_dialog import WatermarkDialog
from .header_footer_dialog import HeaderFooterDialog
from .help_browser import HelpBrowser
from .recent_files import RecentFilesManager

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """
    应用程序主窗口，包含完整的菜单、工具栏、状态栏和可停靠面板。
    """

    def __init__(self, config: AppConfig):
        super().__init__()
        self.config = config

        # ----- 核心模块初始化 -----
        self.document: Optional[Document] = None
        self.history = CommandHistory()
        self.history.set_modified_callback(self._on_history_changed)

        # 编辑引擎（延迟创建，需文档）
        self.text_editor: Optional[TextEditor] = None
        self.image_editor: Optional[ImageEditor] = None
        self.shape_editor: Optional[ShapeEditor] = None
        self.formula_editor: Optional[FormulaEditor] = None
        self.layer_manager: Optional[LayerManager] = None
        self.page_manager: Optional[PageManager] = None
        self.text_searcher: Optional[TextSearcher] = None
        self.annotation_engine: Optional[AnnotationEngine] = None
        self.form_editor: Optional[FormEditor] = None
        self.signature_manager: Optional[SignatureManager] = None
        self.watermark_engine: Optional[WatermarkEngine] = None
        self.header_footer_manager: Optional[HeaderFooterManager] = None
        self.bookmark_manager: Optional[BookmarkManager] = None
        self.link_manager: Optional[LinkManager] = None
        self.metadata_editor: Optional[MetadataEditor] = None
        self.security_manager: Optional[SecurityManager] = None
        self.merger: Optional[DocumentMerger] = None
        self.measurement_tools = MeasurementTools()
        self.spell_checker = SpellChecker()
        self.autosaver: Optional[AutoSaver] = None
        self.version_history: Optional[VersionHistory] = None
        self.render_cache = RenderCache()
        self.script_engine: Optional[ScriptEngine] = None

        # 渲染与选择
        self.page_renderer = PageRenderer(self.render_cache)
        self.selection_manager = SelectionManager()

        # ----- UI 构建 -----
        self._create_actions()
        self._create_menus()
        self._create_toolbars()
        self._create_statusbar()
        self._create_dock_widgets()
        self._create_central_widget()

        self._update_title()
        self._update_actions_state()

        # 自动保存定时器配置
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self._autosave_tick)
        self._apply_autosave_settings()

        # 恢复上次会话（如果存在恢复文件）
        QTimer.singleShot(100, self._check_recovery)

        self.resize(1200, 800)

    # ------------------------------------------------------------------
    # 动作创建
    # ------------------------------------------------------------------
    def _create_actions(self):
        """创建所有菜单动作并设置快捷键。"""
        # 文件
        self.new_action = QAction("新建(&N)", self)
        self.new_action.setShortcut(QKeySequence.StandardKey.New)
        self.new_action.triggered.connect(self._file_new)

        self.open_action = QAction("打开(&O)...", self)
        self.open_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_action.triggered.connect(self._file_open)

        self.save_action = QAction("保存(&S)", self)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_action.triggered.connect(self._file_save)

        self.save_as_action = QAction("另存为(&A)...", self)
        self.save_as_action.setShortcut(QKeySequence.StandardKey.SaveAs)
        self.save_as_action.triggered.connect(self._file_save_as)

        self.close_action = QAction("关闭(&C)", self)
        self.close_action.setShortcut(QKeySequence.StandardKey.Close)
        self.close_action.triggered.connect(self._file_close)

        self.print_action = QAction("打印(&P)...", self)
        self.print_action.setShortcut(QKeySequence.StandardKey.Print)
        self.print_action.triggered.connect(self._file_print)

        self.exit_action = QAction("退出(&Q)", self)
        self.exit_action.setShortcut(QKeySequence.StandardKey.Quit)
        self.exit_action.triggered.connect(self.close)

        # 页面操作
        self.add_page_action = QAction("添加页面(&A)", self)
        self.add_page_action.setShortcut(QKeySequence("Ctrl+Shift+N"))
        self.add_page_action.triggered.connect(self._page_add)

        self.delete_page_action = QAction("删除当前页(&D)", self)
        self.delete_page_action.setShortcut(QKeySequence("Ctrl+Shift+Delete"))
        self.delete_page_action.triggered.connect(self._page_delete)

        self.prev_page_action = QAction("上一页", self)
        self.prev_page_action.setShortcut(QKeySequence("PgUp"))
        self.prev_page_action.triggered.connect(lambda: self._page_go(-1))

        self.next_page_action = QAction("下一页", self)
        self.next_page_action.setShortcut(QKeySequence("PgDown"))
        self.next_page_action.triggered.connect(lambda: self._page_go(1))

        # 编辑
        self.undo_action = QAction("撤销(&U)", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self._edit_undo)

        self.redo_action = QAction("重做(&R)", self)
        self.redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        self.redo_action.triggered.connect(self._edit_redo)

        self.cut_action = QAction("剪切(&T)", self)
        self.cut_action.setShortcut(QKeySequence.StandardKey.Cut)
        self.cut_action.triggered.connect(self._edit_cut)

        self.copy_action = QAction("复制(&C)", self)
        self.copy_action.setShortcut(QKeySequence.StandardKey.Copy)
        self.copy_action.triggered.connect(self._edit_copy)

        self.paste_action = QAction("粘贴(&P)", self)
        self.paste_action.setShortcut(QKeySequence.StandardKey.Paste)
        self.paste_action.triggered.connect(self._edit_paste)

        self.delete_action = QAction("删除(&D)", self)
        self.delete_action.setShortcut(QKeySequence.StandardKey.Delete)
        self.delete_action.triggered.connect(self._edit_delete)

        self.select_all_action = QAction("全选(&A)", self)
        self.select_all_action.setShortcut(QKeySequence.StandardKey.SelectAll)
        self.select_all_action.triggered.connect(self._edit_select_all)

        self.find_action = QAction("查找与替换(&F)...", self)
        self.find_action.setShortcut(QKeySequence.StandardKey.Find)
        self.find_action.triggered.connect(self._edit_find)

        # 视图
        self.zoom_in_action = QAction("放大(&I)", self)
        self.zoom_in_action.setShortcut(QKeySequence.StandardKey.ZoomIn)
        self.zoom_in_action.triggered.connect(self._view_zoom_in)

        self.zoom_out_action = QAction("缩小(&O)", self)
        self.zoom_out_action.setShortcut(QKeySequence.StandardKey.ZoomOut)
        self.zoom_out_action.triggered.connect(self._view_zoom_out)

        self.fit_page_action = QAction("适合页面(&F)", self)
        self.fit_page_action.triggered.connect(self._view_fit_page)

        self.fit_width_action = QAction("适合宽度(&W)", self)
        self.fit_width_action.triggered.connect(self._view_fit_width)

        self.actual_size_action = QAction("实际大小(&A)", self)
        self.actual_size_action.setShortcut(QKeySequence("Ctrl+0"))
        self.actual_size_action.triggered.connect(self._view_actual_size)

        # 编辑/预览模式切换
        self.toggle_edit_mode_action = QAction("编辑模式(&E)", self, checkable=True)
        self.toggle_edit_mode_action.setChecked(True)
        self.toggle_edit_mode_action.setShortcut(QKeySequence("Ctrl+E"))
        self.toggle_edit_mode_action.triggered.connect(self._toggle_edit_mode)

        # 显示/隐藏原始PDF背景
        self.toggle_bg_action = QAction("显示原PDF背景(&B)", self, checkable=True)
        self.toggle_bg_action.setChecked(False)
        self.toggle_bg_action.setToolTip("在编辑模式下显示/隐藏原始PDF作为背景参考")
        self.toggle_bg_action.triggered.connect(self._toggle_background)

        # 截图捕获模式
        self.capture_mode_action = QAction("截图捕获(&C)", self, checkable=True)
        self.capture_mode_action.setShortcut(QKeySequence("Ctrl+Shift+C"))
        self.capture_mode_action.setToolTip("框选PDF区域捕获为可编辑图片，支持移动/旋转/缩放")
        self.capture_mode_action.triggered.connect(self._toggle_capture_mode)

        self.toggle_toolbar_action = QAction("工具栏", self, checkable=True)
        self.toggle_toolbar_action.setChecked(True)
        self.toggle_toolbar_action.triggered.connect(self._toggle_main_toolbar)

        self.toggle_properties_action = QAction("属性面板", self, checkable=True)
        self.toggle_properties_action.setChecked(True)
        self.toggle_properties_action.triggered.connect(self._toggle_property_panel)

        self.toggle_thumbnails_action = QAction("页面缩略图", self, checkable=True)
        self.toggle_thumbnails_action.setChecked(True)
        self.toggle_thumbnails_action.triggered.connect(self._toggle_thumbnail_panel)

        # 插入（需文档）
        self.insert_text_action = QAction("文本(&T)", self)
        self.insert_text_action.triggered.connect(self._insert_text)

        self.insert_image_action = QAction("图片(&I)...", self)
        self.insert_image_action.triggered.connect(self._insert_image)

        self.insert_formula_action = QAction("公式(&F)...", self)
        self.insert_formula_action.triggered.connect(self._insert_formula)

        self.insert_table_action = QAction("表格(&T)...", self)
        self.insert_table_action.setShortcut(QKeySequence("Ctrl+Shift+T"))
        self.insert_table_action.triggered.connect(self._insert_table)

        self.decompose_action = QAction("元素分离模式(&D)", self)
        self.decompose_action.setShortcut(QKeySequence("Ctrl+Shift+D"))
        self.decompose_action.setToolTip("将每个字符和图片分离为独立可编辑元素")
        self.decompose_action.triggered.connect(self._decompose_document)

        self.insert_watermark_action = QAction("水印(&W)...", self)
        self.insert_watermark_action.triggered.connect(self._insert_watermark)

        self.insert_header_footer_action = QAction("页眉页脚(&H)...", self)
        self.insert_header_footer_action.triggered.connect(self._insert_header_footer)

        self.insert_link_action = QAction("超链接(&L)...", self)
        self.insert_link_action.triggered.connect(self._insert_link)

        # 工具
        self.measure_action = QAction("测量(&M)", self, checkable=True)
        self.measure_action.triggered.connect(self._tools_measure)

        self.spellcheck_action = QAction("拼写检查(&S)", self)
        self.spellcheck_action.triggered.connect(self._tools_spellcheck)

        self.security_action = QAction("文档安全(&E)...", self)
        self.security_action.triggered.connect(self._tools_security)

        self.metadata_action = QAction("文档信息(&I)...", self)
        self.metadata_action.triggered.connect(self._tools_metadata)

        self.merge_action = QAction("合并文档...", self)
        self.merge_action.triggered.connect(self._tools_merge)

        self.split_action = QAction("拆分文档...", self)
        self.split_action.triggered.connect(self._tools_split)

        # 帮助
        self.help_action = QAction("帮助(&H)", self)
        self.help_action.triggered.connect(self._help_contents)

        self.about_action = QAction("关于(&A)", self)
        self.about_action.triggered.connect(self._help_about)

    # ------------------------------------------------------------------
    # 菜单栏
    # ------------------------------------------------------------------
    def _create_menus(self):
        """构建菜单栏结构。"""
        menubar = self.menuBar()

        file_menu = menubar.addMenu("文件(&F)")
        file_menu.addAction(self.new_action)
        file_menu.addAction(self.open_action)
        file_menu.addSeparator()
        file_menu.addAction(self.save_action)
        file_menu.addAction(self.save_as_action)
        file_menu.addAction(self.close_action)
        file_menu.addSeparator()
        file_menu.addAction(self.print_action)
        file_menu.addSeparator()
        file_menu.addAction(self.exit_action)

        edit_menu = menubar.addMenu("编辑(&E)")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.cut_action)
        edit_menu.addAction(self.copy_action)
        edit_menu.addAction(self.paste_action)
        edit_menu.addAction(self.delete_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.select_all_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.find_action)

        view_menu = menubar.addMenu("视图(&V)")
        view_menu.addAction(self.zoom_in_action)
        view_menu.addAction(self.zoom_out_action)
        view_menu.addAction(self.fit_page_action)
        view_menu.addAction(self.fit_width_action)
        view_menu.addAction(self.actual_size_action)
        view_menu.addSeparator()
        view_menu.addAction(self.toggle_edit_mode_action)
        view_menu.addAction(self.toggle_bg_action)
        view_menu.addAction(self.capture_mode_action)
        view_menu.addSeparator()
        view_menu.addAction(self.toggle_toolbar_action)
        view_menu.addAction(self.toggle_properties_action)
        view_menu.addAction(self.toggle_thumbnails_action)

        insert_menu = menubar.addMenu("插入(&I)")
        insert_menu.addAction(self.insert_text_action)
        insert_menu.addAction(self.insert_image_action)
        insert_menu.addAction(self.insert_formula_action)
        insert_menu.addSeparator()
        insert_menu.addAction(self.insert_table_action)
        insert_menu.addAction(self.insert_watermark_action)
        insert_menu.addAction(self.insert_header_footer_action)
        insert_menu.addSeparator()
        insert_menu.addAction(self.insert_link_action)

        # 页面菜单
        page_menu = menubar.addMenu("页面(&P)")
        page_menu.addAction(self.add_page_action)
        page_menu.addAction(self.delete_page_action)
        page_menu.addSeparator()
        page_menu.addAction(self.prev_page_action)
        page_menu.addAction(self.next_page_action)

        tools_menu = menubar.addMenu("工具(&T)")
        tools_menu.addAction(self.measure_action)
        tools_menu.addAction(self.spellcheck_action)
        tools_menu.addSeparator()
        tools_menu.addAction(self.security_action)
        tools_menu.addAction(self.metadata_action)
        tools_menu.addSeparator()
        tools_menu.addAction(self.merge_action)
        tools_menu.addAction(self.split_action)
        tools_menu.addSeparator()
        tools_menu.addAction(self.decompose_action)

        help_menu = menubar.addMenu("帮助(&H)")
        help_menu.addAction(self.help_action)
        help_menu.addAction(self.about_action)

    # ------------------------------------------------------------------
    # 工具栏
    # ------------------------------------------------------------------
    def _create_toolbars(self):
        """创建主工具栏——WPS 风格，带图标+文字，分组清晰。"""
        self.main_toolbar = ToolBar("编辑", self)
        self.main_toolbar.setObjectName("MainToolBar")
        self.main_toolbar.setMovable(False)
        self.main_toolbar.setStyleSheet("""
            QToolBar { background: #fff; border-bottom: 1px solid #e0e0e0; padding: 2px 8px; spacing: 2px; }
            QToolBar QToolButton { border: 1px solid transparent; border-radius: 4px; padding: 6px 10px; font-size: 12px; }
            QToolBar QToolButton:hover { background: #e3f2fd; border-color: #bbdefb; }
            QToolBar QToolButton:checked { background: #bbdefb; border-color: #90caf9; color: #1565c0; font-weight: bold; }
            QToolBar QToolButton::menu-indicator { image: none; }
        """)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.main_toolbar)

        # ── 文件操作组 ──
        self.main_toolbar.addAction(self.new_action)
        self.main_toolbar.addAction(self.open_action)
        self.main_toolbar.addAction(self.save_action)
        self.main_toolbar.addSeparator()

        # ── 编辑操作组 ──
        self.main_toolbar.addAction(self.undo_action)
        self.main_toolbar.addAction(self.redo_action)
        self.main_toolbar.addSeparator()

        # ── 选择/编辑模式组 ──
        for act in [self.main_toolbar.select_action, self.main_toolbar.text_action,
                     self.main_toolbar.image_action, self.main_toolbar.formula_action]:
            self.main_toolbar.addAction(act)
        self.main_toolbar.addSeparator()

        # ── 缩放组 ──
        self.main_toolbar.addAction(self.zoom_in_action)
        self.main_toolbar.addAction(self.zoom_out_action)
        self.main_toolbar.addAction(self.fit_page_action)
        self.main_toolbar.addAction(self.fit_width_action)
        self.main_toolbar.addSeparator()

        # ── 页面导航组 ──
        self.main_toolbar.addAction(self.prev_page_action)
        self.main_toolbar.addAction(self.next_page_action)
        self.main_toolbar.addAction(self.add_page_action)
        self.main_toolbar.addAction(self.delete_page_action)

        # ── 连接工具栏模式 → 画布 ──
        self.main_toolbar.tool_mode_changed.connect(self._on_tool_mode_changed)

        # 注释工具栏（作为单独工具栏，可在需要时显示）
        self.annotation_toolbar = AnnotationToolBar(self)
        self.annotation_toolbar.setObjectName("AnnotationToolBar")
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self.annotation_toolbar)
        self.annotation_toolbar.setVisible(False)

        # 表单设计工具栏
        self.form_toolbar = FormDesignerToolbar(self)
        self.form_toolbar.setObjectName("FormToolBar")
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.form_toolbar)
        self.form_toolbar.setVisible(False)

    # ------------------------------------------------------------------
    # 状态栏
    # ------------------------------------------------------------------
    def _create_statusbar(self):
        self.status = QStatusBar()
        self.setStatusBar(self.status)

        # 左侧：当前页码
        self.page_label = QLabel("页 1/1")
        self.page_label.setStyleSheet("padding: 0 8px; color: #444;")
        self.status.addWidget(self.page_label)

        # 右侧：缩放控制（WPS 风格）
        zoom_out_btn = QPushButton("−")
        zoom_out_btn.setFixedSize(28, 24)
        zoom_out_btn.setStyleSheet("QPushButton{border:1px solid #ccc;border-radius:3px;background:#fff;font-weight:bold;color:#333} QPushButton:hover{background:#e3f2fd}")
        zoom_out_btn.clicked.connect(self._view_zoom_out)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(10, 400)  # 10% → 400%
        self.zoom_slider.setValue(100)
        self.zoom_slider.setFixedWidth(120)
        self.zoom_slider.setStyleSheet("QSlider::groove:horizontal{height:4px;background:#ddd;border-radius:2px} QSlider::handle:horizontal{background:#1976d2;width:14px;margin:-5px 0;border-radius:7px}")
        self.zoom_slider.valueChanged.connect(self._on_zoom_slider)

        zoom_in_btn = QPushButton("+")
        zoom_in_btn.setFixedSize(28, 24)
        zoom_in_btn.setStyleSheet("QPushButton{border:1px solid #ccc;border-radius:3px;background:#fff;font-weight:bold;color:#333} QPushButton:hover{background:#e3f2fd}")
        zoom_in_btn.clicked.connect(self._view_zoom_in)

        self.zoom_label = QLabel("100%")
        self.zoom_label.setFixedWidth(45)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setStyleSheet("color:#444;font-weight:500;")

        self.status.addPermanentWidget(zoom_out_btn)
        self.status.addPermanentWidget(self.zoom_slider)
        self.status.addPermanentWidget(zoom_in_btn)
        self.status.addPermanentWidget(self.zoom_label)

        self.status.showMessage("就绪")

    # ------------------------------------------------------------------
    # 可停靠面板
    # ------------------------------------------------------------------
    def _create_dock_widgets(self):
        # 属性面板
        self.property_panel = PropertyPanel(self)
        self.property_dock = QDockWidget("属性", self)
        self.property_dock.setWidget(self.property_panel)
        self.property_dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.property_dock)

        # 页面缩略图
        self.thumbnails_widget = PageThumbnailsWidget(self)
        self.thumbnails_dock = QDockWidget("页面", self)
        self.thumbnails_dock.setWidget(self.thumbnails_widget)
        self.thumbnails_dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.thumbnails_dock)

    # ------------------------------------------------------------------
    # 中央画布
    # ------------------------------------------------------------------
    def _create_central_widget(self):
        self.canvas = CanvasWidget(self)
        # 注入渲染器 — 没有渲染器，canvas 无法绘制页面
        self.canvas.set_renderer(self.page_renderer)
        self.setCentralWidget(self.canvas)
        # ── 连接缩略图点击 → 画布跳转 ──
        self.thumbnails_widget.page_selected.connect(self.canvas.go_to_page)
        # ── 连接画布翻页 → 缩略图同步 ──
        self.canvas.page_changed.connect(self.thumbnails_widget.set_current_page)
        # ── 连接画布翻页 → 状态栏更新 ──
        self.canvas.page_changed.connect(self._on_page_changed)
        # ── 连接选区变化 → 属性面板更新 ──
        self.canvas.selection_changed.connect(self._on_canvas_selection_changed)
        # ── 连接属性面板修改请求 → 应用修改 ──
        self.property_panel.property_change_request.connect(self._apply_property_change)

    # ------------------------------------------------------------------
    # 文档生命周期
    # ------------------------------------------------------------------
    def _ensure_editors(self):
        """确保文档存在时创建所有编辑器实例。"""
        if self.document is None:
            return
        if self.text_editor is None:
            self.text_editor = TextEditor(self.document, self.history)
            self.image_editor = ImageEditor(self.document, self.history)
            self.shape_editor = ShapeEditor(self.document, self.history)
            self.formula_editor = FormulaEditor(self.document, self.history)
            self.layer_manager = LayerManager(self.document, self.history)
            self.page_manager = PageManager(self.document, self.history)
            self.text_searcher = TextSearcher(self.document, self.history, self.text_editor)
            self.annotation_engine = AnnotationEngine(self.document, self.history)
            self.form_editor = FormEditor(self.document, self.history)
            self.signature_manager = SignatureManager(self.document, self.history)
            self.watermark_engine = WatermarkEngine(self.document, self.history)
            self.header_footer_manager = HeaderFooterManager(self.document, self.history)
            self.bookmark_manager = BookmarkManager(self.document, self.history)
            self.link_manager = LinkManager(self.document, self.history)
            self.metadata_editor = MetadataEditor(self.document, self.history)
            self.security_manager = SecurityManager(self.document, self.history)
            self.merger = DocumentMerger(self.document, self.history)
            self.version_history = VersionHistory(self.document)
            self.script_engine = ScriptEngine(self.document, self.history)
            # 将编辑器注入到 canvas，使画布具备编辑能力
            self.canvas.set_editors(
                text_editor=self.text_editor,
                image_editor=self.image_editor,
                shape_editor=self.shape_editor,
                formula_editor=self.formula_editor,
                layer_manager=self.layer_manager,
                history=self.history,
            )

    def _reset_document(self):
        """关闭当前文档并重置状态。"""
        if self.autosaver:
            self.autosaver.stop()
            self.autosaver.cleanup()
        if self.document:
            self.document.close()
        self.document = None
        self._clear_editors()
        self._update_title()
        self._update_actions_state()
        self.canvas.set_document(None)

    def _clear_editors(self):
        """置空所有编辑器引用。"""
        self.text_editor = None
        self.image_editor = None
        self.shape_editor = None
        self.formula_editor = None
        self.layer_manager = None
        self.page_manager = None
        self.text_searcher = None
        self.annotation_engine = None
        self.form_editor = None
        self.signature_manager = None
        self.watermark_engine = None
        self.header_footer_manager = None
        self.bookmark_manager = None
        self.link_manager = None
        self.metadata_editor = None
        self.security_manager = None
        self.merger = None
        self.version_history = None
        self.script_engine = None

    # ------------------------------------------------------------------
    # 文件菜单实现
    # ------------------------------------------------------------------
    def _file_new(self):
        if self._maybe_save():
            self._reset_document()
            self.document = Document.new()
            self._ensure_editors()
            self._start_autosave()
            self.canvas.set_document(self.document)
            self.thumbnails_widget.set_document(self.document, self.page_renderer)
            self._update_title()
            self._update_actions_state()
            self._update_page_label()

    def _file_open(self):
        if not self._maybe_save():
            return
        recent = RecentFilesManager.instance()
        default_dir = recent.most_recent_dir() or os.path.expanduser("~")
        file_path, _ = QFileDialog.getOpenFileName(
            self, "打开 PDF", default_dir, "PDF 文件 (*.pdf);;所有文件 (*)"
        )
        if file_path:
            self.open_document(file_path)

    def open_document(self, file_path: str):
        """从外部调用，打开文档（由 app.py 命令行参数触发）。"""
        self._reset_document()
        try:
            self.document = Document.open(file_path)
        except Exception as e:
            QMessageBox.critical(self, "打开失败", f"无法打开文件:\n{file_path}\n错误: {e}")
            return
        self._ensure_editors()
        self._start_autosave()
        self.canvas.set_document(self.document)
        self.thumbnails_widget.set_document(self.document, self.page_renderer)
        RecentFilesManager.instance().add_file(file_path)
        self._update_title()
        self._update_actions_state()
        self._update_page_label()

    def _file_save(self):
        if self.document is None:
            return
        try:
            if self.document.file_path:
                self.document.save()
                # 保存后刷新：fitz背景已更新，重置覆盖层透明度
                self._post_save_refresh()
            else:
                self._file_save_as()
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def _post_save_refresh(self):
        """保存后刷新：fitz背景已更新，所有覆盖层恢复透明，
        编辑修改的内容由fitz背景渲染显示。"""
        for page in self.document.pages:
            for item in page.content_items:
                item.opacity = 0.0
        self.canvas._page_images_dirty = True
        self.canvas.update_view()

    def _file_save_as(self):
        if self.document is None:
            return
        file_path, _ = QFileDialog.getSaveFileName(
            self, "另存为", os.path.expanduser("~"), "PDF 文件 (*.pdf)"
        )
        if file_path:
            try:
                self.document.save_as(file_path)
                RecentFilesManager.instance().add_file(file_path)
                self._update_title()
                self._post_save_refresh()
            except Exception as e:
                QMessageBox.critical(self, "保存失败", str(e))

    def _file_close(self):
        if self._maybe_save():
            self._reset_document()

    def _file_print(self):
        if self.document is None:
            return
        dlg = PrintDialog(self.document, self)
        if dlg.exec() == PrintDialog.DialogCode.Accepted:
            pass  # 打印逻辑由 PrintDialog 处理

    def _maybe_save(self) -> bool:
        """若文档修改则询问是否保存，返回 True 表示可继续。"""
        if self.document and self.document.modified:
            ret = QMessageBox.question(
                self, "未保存的更改",
                "文档已被修改，是否保存？",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel
            )
            if ret == QMessageBox.StandardButton.Save:
                self._file_save()
                return not self.document.modified  # 保存成功则继续
            elif ret == QMessageBox.StandardButton.Cancel:
                return False
        return True

    def closeEvent(self, event):
        if self._maybe_save():
            if self.autosaver:
                self.autosaver.stop()
                self.autosaver.cleanup()
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # 编辑菜单实现
    # ------------------------------------------------------------------
    def _edit_undo(self):
        self.history.undo()
        self.canvas.update_view()

    def _edit_redo(self):
        self.history.redo()
        self.canvas.update_view()

    def _edit_cut(self):
        # 暂由画布处理
        self.canvas.cut_selected()

    def _edit_copy(self):
        self.canvas.copy_selected()

    def _edit_paste(self):
        self.canvas.paste_from_clipboard()

    def _edit_delete(self):
        self.canvas.delete_selected()

    def _edit_select_all(self):
        self.canvas.select_all()

    def _edit_find(self):
        if self.text_searcher is None:
            return
        dlg = SearchDialog(self.text_searcher, self)
        dlg.exec()

    # ------------------------------------------------------------------
    # 视图菜单实现
    # ------------------------------------------------------------------
    def _view_zoom_in(self):
        self.canvas.zoom_in()

    def _view_zoom_out(self):
        self.canvas.zoom_out()
        self._update_zoom_display()

    def _view_zoom_in(self):
        self.canvas.zoom_in()
        self._update_zoom_display()

    def _on_zoom_slider(self, value: int):
        """状态栏缩放滑块。"""
        self.canvas.set_zoom(value / 100.0)
        self._update_zoom_display()

    def _update_zoom_display(self):
        pct = int(self.canvas._zoom * 100)
        self.zoom_label.setText(f"{pct}%")
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(pct)
        self.zoom_slider.blockSignals(False)

    def _view_fit_page(self):
        self.canvas.fit_page()

    def _view_fit_width(self):
        self.canvas.fit_width()

    def _view_actual_size(self):
        self.canvas.set_zoom(1.0)

    def _toggle_edit_mode(self, checked: bool):
        """切换编辑模式 ↔ 预览模式。编辑模式下显示可编辑内容项，预览模式显示原始 PDF。"""
        self.page_renderer.render_mode = "edit" if checked else "preview"
        self.canvas._page_images_dirty = True
        self.canvas.update_view()
        self.statusBar().showMessage("编辑模式" if checked else "预览模式")

    def _toggle_background(self, checked: bool):
        """切换是否在编辑模式下显示原始PDF背景。"""
        self.page_renderer.show_original_bg = checked
        self.canvas._page_images_dirty = True
        self.canvas.update_view()
        self.statusBar().showMessage(
            "已显示原始PDF背景（参考用，不会覆盖编辑内容）" if checked
            else "已隐藏原始PDF背景（纯编辑模式）"
        )

    def _toggle_capture_mode(self, checked: bool):
        """切换截图捕获模式。"""
        if checked:
            self.canvas.activate_capture_mode()
            self.statusBar().showMessage("截图模式：拖拽框选PDF区域，捕获为可编辑图片")
        else:
            self.canvas.deactivate_capture_mode()
            self.statusBar().showMessage("已退出截图模式")

    def _toggle_main_toolbar(self, checked):
        self.main_toolbar.setVisible(checked)

    def _toggle_property_panel(self, checked):
        self.property_dock.setVisible(checked)

    def _toggle_thumbnail_panel(self, checked):
        self.thumbnails_dock.setVisible(checked)

    # ------------------------------------------------------------------
    # 插入菜单实现
    # ------------------------------------------------------------------
    def _insert_text(self):
        # 切换到文字模式，由画布处理
        self.canvas.activate_text_mode()

    def _insert_image(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "插入图片", "", "图片文件 (*.png *.jpg *.jpeg *.bmp *.gif)"
        )
        if file_path and self.image_editor:
            # 在画布当前页面中心插入图片
            self.canvas.insert_image_at_center(file_path)

    def _insert_formula(self):
        if self.formula_editor is None:
            return
        # FormulaDialog 需要 FormulaRenderer（不是 FormulaEditor）
        dlg = FormulaDialog(self.formula_editor.renderer, self)
        if dlg.exec() == FormulaDialog.DialogCode.Accepted:
            data = dlg.get_data()
            page = self.document.pages[self.canvas._current_page_index] if self.document else None
            if page is not None and self.formula_editor is not None:
                # 在页面中央插入公式
                mbox = page.media_box or (0, 0, 595.28, 841.89)
                page_w = mbox[2] - mbox[0]
                page_h = mbox[3] - mbox[1]
                from ..utils.geometry import Point
                center = Point(page_w / 3, page_h / 3)
                self.formula_editor.add_formula(
                    page=page,
                    latex_source=data["latex"],
                    position=center,
                    font_size=data["font_size"],
                    color=data["color"],
                )
                self.document.modified = True
                self.canvas._page_images_dirty = True
                self.canvas.update_view()

    def _insert_table(self):
        """插入表格（WPS 风格对话框）。"""
        if self.document is None:
            return
        from ..ui.table_dialog import TableDialog
        dlg = TableDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        config = dlg.get_table_config()
        rows, cols = config["rows"], config["cols"]
        page = self.document.pages[self.canvas._current_page_index]
        mbox = page.media_box or (0, 0, 595.28, 841.89)
        pw, ph = mbox[2] - mbox[0], mbox[3] - mbox[1]
        from ..core.content_items import TableItem
        from ..utils.geometry import Rect
        table = TableItem(
            rows=rows, cols=cols,
            rect=Rect(pw * 0.1, ph * 0.15, pw * 0.8, rows * 28),
            header_row=config["header_row"],
        )
        page.add_item(table)
        self.document.modified = True
        self.canvas._page_images_dirty = True
        self.canvas.update_view()
        self.statusBar().showMessage(f"已插入 {rows}×{cols} 表格")

    def _decompose_document(self):
        """元素分离模式：将每个字符和图片分离为独立可编辑元素。"""
        if self.document is None:
            return
        reply = QMessageBox.question(
            self, "元素分离",
            "将当前文档的所有字符和图片分离为独立可编辑元素？\n\n"
            "分离后每个字符和每张图片都可以独立移动、缩放和旋转。\n"
            "此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        from ..core.decomposer import PDFDecomposer
        count = PDFDecomposer.decompose_document(self.document, mode="words")
        self.canvas._page_images_dirty = True
        self.canvas._selection.clear_selection()
        self.canvas.update_view()
        self.statusBar().showMessage(f"已分解为 {count} 个独立元素 — 每个字符和图片可独立编辑")

    def _insert_watermark(self):
        if self.watermark_engine is None:
            return
        dlg = WatermarkDialog(self.watermark_engine, self)
        dlg.exec()

    def _insert_header_footer(self):
        if self.header_footer_manager is None:
            return
        dlg = HeaderFooterDialog(self.header_footer_manager, self)
        dlg.exec()

    def _insert_link(self):
        if self.link_manager is None:
            return
        # 简单添加 URL 链接，交由画布交互
        self.canvas.activate_link_mode()

    # ------------------------------------------------------------------
    # 工具菜单实现
    # ------------------------------------------------------------------
    def _tools_measure(self, checked):
        self.canvas.set_measure_mode(checked)

    def _tools_spellcheck(self):
        # 触发文本拼写检查（可在属性面板或状态栏显示）
        if self.text_editor and self.selection_manager.selected_items:
            pass  # 暂由画布扩展

    def _tools_security(self):
        if self.security_manager is None:
            return
        from .security_dialog import SecurityDialog
        dlg = SecurityDialog(self.security_manager, self)
        dlg.exec()

    def _tools_metadata(self):
        if self.metadata_editor is None:
            return
        from .metadata_dialog import MetadataDialog
        dlg = MetadataDialog(self.metadata_editor, self)
        dlg.exec()

    def _tools_merge(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择要合并的 PDF", "", "PDF 文件 (*.pdf)"
        )
        if files and len(files) >= 2:
            try:
                merged = DocumentMerger.merge_from_files(files)
                self._reset_document()
                self.document = merged
                self._ensure_editors()
                self.canvas.set_document(self.document)
                self._update_title()
            except Exception as e:
                QMessageBox.critical(self, "合并失败", str(e))

    def _tools_split(self):
        if self.document is None:
            return
        # 简化：拆分为每 5 页一个文件
        from PyQt6.QtWidgets import QInputDialog
        num, ok = QInputDialog.getInt(self, "拆分", "每部分页数:", 5, 1, 100)
        if ok:
            try:
                parts = DocumentMerger.split_evenly(self.document, num)
                for i, doc in enumerate(parts):
                    save_path = QFileDialog.getSaveFileName(self, f"保存第{i+1}部分", f"part_{i+1}.pdf")[0]
                    if save_path:
                        doc.save(save_path)
            except Exception as e:
                QMessageBox.critical(self, "拆分失败", str(e))

    # ------------------------------------------------------------------
    # 帮助菜单
    # ------------------------------------------------------------------
    def _help_contents(self):
        HelpBrowser.show_help(self)

    def _help_about(self):
        QMessageBox.about(self, "关于 PDF 编辑器",
                          "PDF 编辑器 v0.1\n一个功能丰富的 Python PDF 编辑工具。")

    # ------------------------------------------------------------------
    # 辅助函数
    # ------------------------------------------------------------------
    def _on_tool_mode_changed(self, mode: str):
        """工具栏模式切换 → 同步画布模式。"""
        if mode == "select":
            self.canvas._current_mode = "select"
        elif mode == "text":
            self.canvas.activate_text_mode()
        elif mode == "image":
            self._insert_image()
        elif mode == "formula":
            self._insert_formula()
        elif mode == "link":
            self.canvas.activate_link_mode()
        elif mode == "measure":
            self.canvas.set_measure_mode(True)
        elif mode.startswith("shape_"):
            self.canvas._current_mode = mode

    def _on_page_changed(self, index: int):
        """画布翻页 → 更新状态栏页码。"""
        self._update_page_label()

    def _on_canvas_selection_changed(self):
        """画布选区变化 → 更新属性面板。"""
        items = self.canvas._selection.selected_items
        if len(items) == 1:
            self.property_panel.set_items([items[0]])
        elif len(items) > 1:
            self.property_panel.set_items(items)
        else:
            self.property_panel.clear_items()

    def _apply_property_change(self, item, prop_name: str, new_value):
        """应用属性面板的修改请求到内容项并刷新画布。"""
        if item is None:
            return
        if prop_name == "rect":
            item.rect = new_value
        elif prop_name == "rotation":
            item.rotation = new_value
        elif prop_name == "opacity":
            item.opacity = new_value
        elif prop_name == "font_name":
            item.font_name = new_value
        elif prop_name == "font_size":
            item.font_size = new_value
        elif prop_name == "font_color":
            item.font_color = new_value
        elif prop_name == "bold":
            item.bold = new_value
        elif prop_name == "italic":
            item.italic = new_value
        elif prop_name == "alignment":
            item.alignment = new_value
        elif prop_name == "line_spacing":
            item.line_spacing = new_value
        elif prop_name == "keep_aspect_ratio":
            item.keep_aspect_ratio = new_value
        elif prop_name == "fill_color":
            item.fill_color = new_value
        elif prop_name == "stroke_color":
            item.stroke_color = new_value
        self.canvas._page_images_dirty = True
        self.document.modified = True
        self.canvas.update_view()

    def _update_page_label(self):
        """更新状态栏的页码显示。"""
        if self.document and self.document.page_count > 0:
            idx = self.canvas._current_page_index + 1
            total = self.document.page_count
            self.page_label.setText(f"页 {idx}/{total}")
        else:
            self.page_label.setText("无页面")

    def _page_add(self):
        """在当前位置之后添加一页空白页。"""
        if self.document is None:
            return
        from ..core.page import Page as CorePage
        new_page = CorePage()
        new_page.media_box = (0, 0, 595.28, 841.89)
        insert_at = self.canvas._current_page_index + 1
        self.document.add_page(new_page, insert_at)
        self.document.modified = True
        self.canvas._page_images_dirty = True
        self.thumbnails_widget.refresh()
        self.canvas.go_to_page(insert_at)
        self._update_actions_state()

    def _page_delete(self):
        """删除当前页面。"""
        if self.document is None or self.document.page_count <= 1:
            return
        idx = self.canvas._current_page_index
        self.document.delete_page(idx)
        self.document.modified = True
        new_idx = min(idx, self.document.page_count - 1)
        self.canvas._page_images_dirty = True
        self.thumbnails_widget.refresh()
        self.canvas.go_to_page(new_idx)
        self._update_actions_state()

    def _page_go(self, delta: int):
        """翻页：delta = -1 上一页，+1 下一页。"""
        if self.document is None:
            return
        new_idx = self.canvas._current_page_index + delta
        if 0 <= new_idx < self.document.page_count:
            self.canvas.go_to_page(new_idx)

    def _update_title(self):
        if self.document and self.document.file_path:
            modified = "*" if self.document.modified else ""
            self.setWindowTitle(f"{modified}{self.document.file_path.name} - PDF 编辑器")
        elif self.document:
            self.setWindowTitle("未命名* - PDF 编辑器")
        else:
            self.setWindowTitle("PDF 编辑器")

    def _update_actions_state(self):
        has_doc = self.document is not None
        has_multi = has_doc and self.document.page_count > 1
        self.save_action.setEnabled(has_doc)
        self.save_as_action.setEnabled(has_doc)
        self.close_action.setEnabled(has_doc)
        self.print_action.setEnabled(has_doc)
        self.insert_text_action.setEnabled(has_doc)
        self.insert_image_action.setEnabled(has_doc)
        self.insert_formula_action.setEnabled(has_doc)
        self.insert_table_action.setEnabled(has_doc)
        self.insert_watermark_action.setEnabled(has_doc)
        self.insert_header_footer_action.setEnabled(has_doc)
        self.insert_link_action.setEnabled(has_doc)
        self.measure_action.setEnabled(has_doc)
        self.spellcheck_action.setEnabled(has_doc)
        # 页面操作
        self.add_page_action.setEnabled(has_doc)
        self.delete_page_action.setEnabled(has_multi)
        self.prev_page_action.setEnabled(has_multi)
        self.next_page_action.setEnabled(has_multi)
        self.find_action.setEnabled(has_doc)
        self.metadata_action.setEnabled(has_doc)
        self.security_action.setEnabled(has_doc)
        self.split_action.setEnabled(has_doc)

        can_undo = self.history.can_undo
        can_redo = self.history.can_redo
        self.undo_action.setEnabled(can_undo)
        self.redo_action.setEnabled(can_redo)

    def _on_history_changed(self):
        """命令历史变化时更新 UI。"""
        self._update_actions_state()
        if self.document:
            self.document.modified = True
            self._update_title()

    def _start_autosave(self):
        """根据配置启动自动保存。"""
        if self.autosaver:
            self.autosaver.stop()
        interval = self.config.get("autosave_interval", 300)
        self.autosaver = AutoSaver(self.document, interval)
        self.autosaver.start()
        self.autosave_timer.stop()

    def _autosave_tick(self):
        if self.autosaver:
            self.autosaver.save_now()

    def _apply_autosave_settings(self):
        interval = self.config.get("autosave_interval", 300)
        if interval > 0:
            self.autosave_timer.start(interval * 1000)
        else:
            self.autosave_timer.stop()

    def _check_recovery(self):
        """检查是否存在崩溃恢复文件并询问用户。"""
        temp_dir = Path(self.config.get("temp_dir", os.path.expanduser("~")))
        files = AutoSaver.list_recovery_files(temp_dir)
        if files:
            ret = QMessageBox.question(
                self, "恢复文档",
                "检测到未保存的恢复文件，是否恢复？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if ret == QMessageBox.StandardButton.Yes:
                doc = AutoSaver.recover_last_session(temp_dir)
                if doc:
                    self._reset_document()
                    self.document = doc
                    self._ensure_editors()
                    self.canvas.set_document(self.document)
                    self._update_title()