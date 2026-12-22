"""
主窗口：PDF 编辑器的中心界面，管理菜单、工具栏、可停靠面板、状态栏，
并协调核心模块与 UI 组件的交互。
"""

import os
import logging
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QSize, QTimer, QEvent, QObject
from PyQt6.QtGui import QAction, QIcon, QKeySequence
from PyQt6.QtWidgets import (
    QMainWindow, QMenuBar, QMenu, QToolBar, QStatusBar, QLabel,
    QDockWidget, QMessageBox, QFileDialog, QApplication,
    QPushButton, QSlider, QDialog, QInputDialog, QLineEdit, QComboBox,
    QWidget, QHBoxLayout,
)

from ..core.document import Document, PasswordRequiredError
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
from .busy import UiSaveHooks
from .format_bar import TextFormatController, MiniToolbar
from .translate_ui import ScreenTranslator, GlobalHotkey, SCREEN_HOTKEY, import_model, download_model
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
from .ribbon import Ribbon, load_icon

logger = logging.getLogger(__name__)


def _menu_action(menu, text, slot):
    """在菜单里加一项并连接槽函数（兼容各版本 PyQt6）。"""
    act = menu.addAction(text)
    act.triggered.connect(lambda _checked=False: slot())
    return act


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
        self._search_dialog: Optional[SearchDialog] = None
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
        self.page_renderer.page_number_of = self._page_number_of
        self.selection_manager = SelectionManager()
        # 保存时个别对象写不进 PDF（例如特殊字体），用画面渲染的图片兜底
        try:
            from ..core import fitz_saver
            fitz_saver.set_item_rasterizer(self.page_renderer.render_item_png)
        except ImportError:
            pass

        # ----- UI 构建 -----
        self._create_actions()
        self._create_menus()
        self._create_toolbars()
        self._create_statusbar()
        self._create_dock_widgets()
        self._create_central_widget()

        # 左侧边栏的“书签”标签页（与页面缩略图并排）
        from .outline_panel import install_outline_panel
        self.outline_panel, self.toggle_outline_action = install_outline_panel(self)
        self._view_window_group.add_large(self.toggle_outline_action, "bookmark")

        # 所有动作都挂到主窗口上，切换功能区标签时快捷键照样可用
        self.addActions([a for a in vars(self).values() if isinstance(a, QAction)])
        self.setAcceptDrops(True)

        # 编辑后延迟刷新缩略图，避免每次按键都重画
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.setInterval(400)
        self._thumb_timer.timeout.connect(self._refresh_thumbnails_after_edit)
        self._page_signature = ()

        self._update_title()
        self._update_actions_state()

        # 第一次用到系统里没有的字体（PDF 里很常见）时，系统要花零点几秒把字体列表读一遍。
        # 趁刚启动时先做掉，免得以后第一次查找、第一次改字时卡一下。
        QTimer.singleShot(50, self._warm_fonts)

        # 自动保存定时器配置
        self._saving = False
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
        self.mini_toolbar_action = QAction("浮动工具栏", self)
        self.mini_toolbar_action.setCheckable(True)
        self.mini_toolbar_action.setToolTip("选中文字时，在它旁边显示常用的格式按钮")
        self.mini_toolbar_action.setChecked(bool(self.config.get("mini_toolbar", True)))
        self.mini_toolbar_action.toggled.connect(self._toggle_mini_toolbar)
        self.replace_action = QAction("替换(&H)...", self)
        self.replace_action.setShortcut(QKeySequence("Ctrl+H"))
        self.replace_action.triggered.connect(lambda: self._edit_find(True))
        self.find_next_action = QAction("查找下一处", self)
        self.find_next_action.setShortcut(QKeySequence("F3"))
        self.find_next_action.triggered.connect(lambda: self._edit_find_step(True))
        self.find_prev_action = QAction("查找上一处", self)
        self.find_prev_action.setShortcut(QKeySequence("Shift+F3"))
        self.find_prev_action.triggered.connect(lambda: self._edit_find_step(False))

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

        # 格式刷（单击刷一次，双击按钮可连续刷）
        self.format_painter_action = QAction("格式刷", self, checkable=True)
        self.format_painter_action.setToolTip(
            "格式刷：先选中一段文字，再点格式刷，然后点要改的文字（或拖框刷一片）。\n"
            "会连同 PDF 原有字体一起刷过去。双击按钮可连续刷，按 Esc 结束")
        self.format_painter_action.triggered.connect(self._toggle_format_painter)

        # 批注（WPS / Office 式：每个工具是一个可选中的模式，Esc 回到选择）
        self._annot_mode_actions = {}
        for mode, text, tip in [
            ("annot_highlight", "高亮", "高亮：在文字上拖动，给这段文字加上底色"),
            ("annot_underline", "下划线", "下划线：在文字上拖动，给这段文字加下划线"),
            ("annot_strikeout", "删除线", "删除线：在文字上拖动，给这段文字加删除线"),
            ("annot_note", "注释", "注释：在页面上单击放一个便签，写下注释内容"),
            ("annot_pen", "画笔", "画笔：按住鼠标在页面上随手画"),
            ("annot_rect", "矩形", "矩形：拖动画出矩形框，按住 Shift 画正方形"),
            ("annot_ellipse", "椭圆", "椭圆：拖动画出椭圆，按住 Shift 画正圆"),
            ("annot_arrow", "箭头", "箭头：从起点拖到要指向的位置，按住 Shift 按 45° 对齐"),
            ("annot_line", "直线", "直线：拖动画出直线，按住 Shift 按 45° 对齐"),
        ]:
            act = QAction(text, self, checkable=True)
            act.setToolTip(f"{tip}。按 Esc 退出")
            act.triggered.connect(lambda checked, m=mode: self._toggle_annot_mode(m, checked))
            self._annot_mode_actions[mode] = act
            setattr(self, f"{mode}_action", act)
        self._annot_last_mode = "annot_highlight"
        self.annot_color_action = QAction("颜色", self)
        self.annot_color_action.setToolTip("批注颜色：设置当前批注工具的颜色；选中了批注时改选中批注的颜色")
        self.annot_color_action.setMenu(self._build_annot_color_menu())
        self.annot_width_action = QAction("线宽", self)
        self.annot_width_action.setToolTip("画笔和图形的线条粗细；选中了批注时一并修改")
        self.annot_width_action.setMenu(self._build_annot_width_menu())
        self.annot_delete_action = QAction("删除批注", self)
        self.annot_delete_action.setToolTip("删除选中的批注；没有选中时可删除本页或全部批注（可撤销）")
        self.annot_delete_action.triggered.connect(self._annot_delete)

        # 翻译（离线）
        self.screen_translate_action = QAction("截图翻译", self)
        self.screen_translate_action.setShortcut(QKeySequence(SCREEN_HOTKEY))
        self.screen_translate_action.setToolTip(
            f"截图翻译（{SCREEN_HOTKEY}）：框选屏幕上任意位置，译文直接显示在原文上，"
            "内容变了自动重新翻译；关掉框恢复原样。编辑器在后台时也能用")
        self.screen_translate_action.triggered.connect(self._screen_translate)
        self.box_translate_action = QAction("框选翻译", self, checkable=True)
        self.box_translate_action.setToolTip(
            "在 PDF 页面上框选区域，译文直接盖在原文上；框可以拖动、拉大，按住框看原文，关掉框恢复原样")
        self.box_translate_action.triggered.connect(self._toggle_box_translate)
        self.translate_selection_action = QAction("翻译所选", self)
        self.translate_selection_action.setToolTip("把选中的文字就地翻译（译文显示在原文位置上）")
        self.translate_selection_action.triggered.connect(self._translate_selection)
        self.screen_minimize_action = QAction("截图时最小化编辑器", self, checkable=True)
        self.screen_minimize_action.setToolTip(
            "截图翻译时，如果编辑器在最前面，先把它最小化再截屏（方便翻译它后面的网页、软件），"
            "关掉翻译框后自动还原；不勾选则编辑器保持打开，可以框选编辑器自己里面的内容")
        self.screen_minimize_action.setChecked(bool(self.config.get("screen_translate_minimize", True)))
        self.screen_minimize_action.toggled.connect(self._set_screen_minimize)
        # 翻译引擎：AI（准确，默认）/ 快速
        from PyQt6.QtGui import QActionGroup
        from ..core import offline_translate as _ot
        _ot.set_preferred_engine(self.config.get("translate_engine", _ot.ENGINE_AI))
        self.engine_ai_action = QAction("AI 翻译", self, checkable=True)
        self.engine_ai_action.setToolTip(
            "用本机的 AI 翻译模型（腾讯混元 HY-MT1.5，约 1.1 GB，离线运行）：专业术语、长句译得准，"
            "一段约 1～3 秒，译完一段先显示一段")
        self.engine_fast_action = QAction("快速翻译", self, checkable=True)
        self.engine_fast_action.setToolTip("用小型离线翻译模型（约 70 MB）：几乎立即出结果，但专业术语常译错")
        engines = QActionGroup(self)
        engines.setExclusive(True)
        for act, name in ((self.engine_ai_action, _ot.ENGINE_AI), (self.engine_fast_action, _ot.ENGINE_FAST)):
            engines.addAction(act)
            act.setChecked(_ot.preferred_engine() == name)
            act.triggered.connect(lambda _c=False, n=name: self._set_translate_engine(n))
        self.translate_models_action = QAction("翻译模型", self)
        self.translate_models_action.setToolTip("下载、导入或删除翻译模型（AI 模型和快速模型）")
        self.translate_models_action.triggered.connect(self._manage_translate_models)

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

        # 页面（额外）
        self.duplicate_page_action = QAction("复制页面", self)
        self.duplicate_page_action.triggered.connect(lambda: self._page_action("duplicate", [self.canvas._current_page_index]))
        self.rotate_left_action = QAction("向左旋转", self)
        self.rotate_left_action.triggered.connect(lambda: self._page_action("rotate_left", [self.canvas._current_page_index]))
        self.rotate_right_action = QAction("向右旋转", self)
        self.rotate_right_action.triggered.connect(lambda: self._page_action("rotate_right", [self.canvas._current_page_index]))
        self.extract_page_action = QAction("提取页面...", self)
        self.extract_page_action.triggered.connect(self._page_extract_dialog)
        self.first_page_action = QAction("首页", self)
        self.first_page_action.setShortcut(QKeySequence("Ctrl+Home"))
        self.first_page_action.triggered.connect(lambda: self.canvas.go_to_page(0))
        self.last_page_action = QAction("末页", self)
        self.last_page_action.setShortcut(QKeySequence("Ctrl+End"))
        self.last_page_action.triggered.connect(
            lambda: self.document and self.canvas.go_to_page(self.document.page_count - 1))
        self.goto_page_action = QAction("跳转到页...", self)
        self.goto_page_action.setShortcut(QKeySequence("Ctrl+G"))
        self.goto_page_action.triggered.connect(self._page_goto_dialog)

        # 页面工具（裁剪、从文件插入、空白页、替换）与阅读方式（单页 / 双页 / 连续、全屏、护眼 / 夜间）
        from .page_tools_ui import create_page_tool_actions
        from .reading_view_ui import create_reading_actions
        create_page_tool_actions(self)
        create_reading_actions(self)
        # 签名（手写 / 输入 / 图片签名）与表单（填写、设计表单域、导出导入数据）
        from .sign_form_ui import create_sign_form_actions
        create_sign_form_actions(self)

        self.toggle_ribbon_action = QAction("折叠功能区", self)
        self.toggle_ribbon_action.setShortcut(QKeySequence("Ctrl+F1"))
        self.toggle_ribbon_action.triggered.connect(lambda: self.ribbon.toggle_collapsed())

        # 帮助
        self.help_action = QAction("帮助(&H)", self)
        self.help_action.setShortcut(QKeySequence.StandardKey.HelpContents)
        self.help_action.triggered.connect(self._help_contents)

        self.about_action = QAction("关于(&A)", self)
        self.about_action.triggered.connect(self._help_about)

    # ------------------------------------------------------------------
    # 菜单栏
    # ------------------------------------------------------------------
    def _create_menus(self):
        """构建 WPS / Office 式功能区：左上“文件”菜单 + 开始 / 插入 / 页面 / 视图 / 工具 标签。"""
        self.ribbon = Ribbon(self)
        self.setMenuWidget(self.ribbon)

        # ── 文件菜单 ──
        fm = self.ribbon.file_menu
        for act, icon in [(self.new_action, "file_new"), (self.open_action, "file_open")]:
            act.setIcon(load_icon(icon))
            fm.addAction(act)
        self.recent_menu = fm.addMenu("最近打开")
        self.recent_menu.aboutToShow.connect(self._populate_recent_menu)
        fm.addSeparator()
        self.save_action.setIcon(load_icon("file_save"))
        self.save_as_action.setIcon(load_icon("save_as"))
        fm.addAction(self.save_action)
        fm.addAction(self.save_as_action)
        fm.addSeparator()
        self.print_action.setIcon(load_icon("file_print"))
        fm.addAction(self.print_action)
        fm.addSeparator()
        fm.addAction(self.metadata_action)
        fm.addAction(self.security_action)
        fm.addSeparator()
        fm.addAction(self.close_action)
        fm.addAction(self.exit_action)
        self.save_action.setToolTip("保存")

    def _build_ribbon(self):
        """在模式工具栏创建好之后填充功能区（需要用到它的模式按钮）。"""
        r = self.ribbon
        tb = self.main_toolbar

        home = r.add_page("开始")
        g = home.add_group("剪贴板")
        g.add_large(self.paste_action, "paste")
        g.add_small(self.cut_action, "cut")
        g.add_small(self.copy_action, "copy")
        g.add_small(self.delete_action, "delete")
        painter_btn = g.add_small(self.format_painter_action, "format_painter")
        self._painter_dbl = _DoubleClickFilter(self._start_sticky_format_painter, painter_btn)
        painter_btn.installEventFilter(self._painter_dbl)
        # 字体、段落两组要用到画布，画布建好之后再填内容（见 _install_text_format）
        self._font_group = home.add_group("字体")
        self._paragraph_group = home.add_group("段落")
        g = home.add_group("编辑")
        g.add_large(tb.select_action, "tool_select")
        g.add_large(tb.text_action, "tool_text")
        g.add_large(self.capture_mode_action, "capture")
        g = home.add_group("查找")
        g.add_large(self.find_action, "search")
        g.add_small(self.replace_action, "search")
        g.add_small(self.select_all_action, "select")
        g = home.add_group("缩放")
        g.add_small(self.zoom_in_action, "zoom_in")
        g.add_small(self.zoom_out_action, "zoom_out")
        g.add_small(self.fit_width_action, "fit_width")

        # 左上角的快速访问栏：保存、撤销、重做、打印，切到哪个标签页都在
        for act, icon in ((self.save_action, "file_save"), (self.undo_action, "edit_undo"),
                          (self.redo_action, "edit_redo"), (self.print_action, "file_print")):
            r.add_quick_action(act, icon)

        ins = r.add_page("插入")
        g = ins.add_group("内容")
        g.add_large(self.insert_text_action, "tool_text")
        g.add_large(self.insert_image_action, "tool_image")
        g.add_large(self.insert_table_action, "table")
        g.add_large(self.insert_formula_action, "tool_formula")
        g = ins.add_group("链接")
        g.add_large(self.insert_link_action, "link")
        g = ins.add_group("页面元素")
        g.add_large(self.insert_watermark_action, "watermark")
        g.add_large(self.insert_header_footer_action, "header_footer")

        an = r.add_page("批注")
        g = an.add_group("文字标记")
        g.add_large(self.annot_highlight_action, "annot_highlight")
        g.add_large(self.annot_underline_action, "annot_underline")
        g.add_large(self.annot_strikeout_action, "annot_strikeout")
        g = an.add_group("注释")
        g.add_large(self.annot_note_action, "annot_note")
        g.add_large(self.annot_pen_action, "annot_pen")
        g = an.add_group("图形")
        g.add_small(self.annot_rect_action, "annot_rect")
        g.add_small(self.annot_ellipse_action, "annot_ellipse")
        g.add_small(self.annot_line_action, "annot_line")
        g.add_small(self.annot_arrow_action, "annot_arrow")
        g = an.add_group("样式")
        self._refresh_annot_color_icon()
        g.add_large(self.annot_color_action)  # 图标带当前颜色，自己画
        g.add_large(self.annot_width_action, "annot_width")
        from .sign_form_ui import add_sign_group, add_form_ribbon_page
        add_sign_group(self, an)
        g = an.add_group("管理")
        g.add_large(tb.select_action, "tool_select")
        g.add_large(self.annot_delete_action, "annot_delete")

        add_form_ribbon_page(self, r)

        pg = r.add_page("页面")
        g = pg.add_group("插入与删除")
        g.add_large(self.add_page_action, "page_add")
        g.add_large(self.insert_from_file_action, "page_insert_file")
        g.add_large(self.replace_page_action, "page_replace")
        g.add_small(self.insert_blank_action, "page_blank")
        g.add_small(self.duplicate_page_action, "page_duplicate")
        g.add_small(self.delete_page_action, "page_delete")
        g = pg.add_group("裁剪")
        g.add_large(self.crop_page_action, "page_crop")
        g.add_small(self.crop_margins_action, "page_crop")
        g = pg.add_group("旋转")
        g.add_large(self.rotate_left_action, "rotate_left")
        g.add_large(self.rotate_right_action, "rotate_right")
        g = pg.add_group("整理")
        g.add_large(self.extract_page_action, "split")
        g.add_large(self.merge_action, "merge")
        g.add_large(self.split_action, "decompose")
        g = pg.add_group("跳转")
        g.add_small(self.first_page_action, "page_prev")
        g.add_small(self.prev_page_action, "page_prev")
        g.add_small(self.next_page_action, "page_next")
        g.add_small(self.last_page_action, "page_next")
        g.add_small(self.goto_page_action, "search")

        # 转换（PDF 转 Word/图片/文本、图片转 PDF、压缩、文字识别）
        from .convert_ui import add_convert_ribbon_page
        self.convert_actions = add_convert_ribbon_page(self, r)

        view = r.add_page("视图")
        g = view.add_group("缩放")
        g.add_large(self.actual_size_action, "actual_size")
        g.add_large(self.fit_page_action, "fit_page")
        g.add_large(self.fit_width_action, "fit_width")
        g.add_small(self.zoom_in_action, "zoom_in")
        g.add_small(self.zoom_out_action, "zoom_out")
        g = view.add_group("阅读方式")
        g.add_large(self.view_single_action, "layout_single")
        g.add_large(self.view_double_action, "layout_double")
        g.add_large(self.view_continuous_action, "layout_continuous")
        g.add_large(self.fullscreen_action, "fullscreen")
        g = view.add_group("背景")
        g.add_large(self.eye_care_action, "eye_care")
        g.add_large(self.night_mode_action, "night_mode")
        g = view.add_group("窗口")
        self._view_window_group = g
        g.add_large(self.toggle_thumbnails_action, "panel_left")
        g.add_large(self.toggle_properties_action, "panel_right")
        g.add_large(self.toggle_ribbon_action, "properties")
        g.add_small(self.mini_toolbar_action)

        tr = r.add_page("翻译")
        g = tr.add_group("翻译")
        g.add_large(self.screen_translate_action, "translate_screen")
        g.add_large(self.box_translate_action, "translate_box")
        g.add_large(self.translate_selection_action, "translate")
        g.add_small(self.screen_minimize_action, "window_minimize")
        g = tr.add_group("翻译引擎（离线）")
        g.add_large(self.engine_ai_action, "translate_ai")
        g.add_large(self.engine_fast_action, "translate_fast")
        g.add_large(self.translate_models_action, "model_download")

        tools = r.add_page("工具")
        g = tools.add_group("文档")
        g.add_large(self.metadata_action, "info")
        g.add_large(self.security_action, "lock")
        g = tools.add_group("检查")
        g.add_large(self.measure_action, "tool_measure")
        g.add_large(self.spellcheck_action, "spell")
        g = tools.add_group("高级")
        g.add_large(self.decompose_action, "decompose")
        g = tools.add_group("帮助")
        g.add_large(self.help_action, "help")
        g.add_large(self.about_action, "info")

        r.finish()

    def _populate_recent_menu(self):
        self.recent_menu.clear()
        files = [f for f in RecentFilesManager.instance().files() if os.path.exists(f)]
        if not files:
            act = self.recent_menu.addAction("（无）")
            act.setEnabled(False)
            return
        for i, f in enumerate(files[:10], 1):
            act = self.recent_menu.addAction(f"&{i % 10}  {os.path.basename(f)}")
            act.setToolTip(f)
            act.setStatusTip(f)
            act.triggered.connect(lambda _c=False, path=f: self._open_recent(path))
        self.recent_menu.addSeparator()
        _menu_action(self.recent_menu, "清除列表", lambda: RecentFilesManager.instance().clear())

    def _open_recent(self, path: str):
        if self._maybe_save():
            self.open_document(path)

    # ------------------------------------------------------------------
    # 工具栏
    # ------------------------------------------------------------------
    def _create_toolbars(self):
        """模式按钮（选择 / 文字 / 图片 ...）放进功能区，不再单独显示一排旧工具栏。"""
        self.main_toolbar = ToolBar("编辑", self)
        self.main_toolbar.setObjectName("MainToolBar")
        self.main_toolbar.hide()
        self.main_toolbar.select_action.setToolTip("选择对象（Esc）")
        self.main_toolbar.select_action.setShortcut(QKeySequence("V"))
        self.main_toolbar.text_action.setText("添加文字")
        self.main_toolbar.text_action.setToolTip("在页面上单击添加文字（T）")
        self.main_toolbar.text_action.setShortcut(QKeySequence("T"))
        for act in (self.main_toolbar.select_action, self.main_toolbar.text_action):
            act.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            self.canvas_shortcut_actions = getattr(self, "canvas_shortcut_actions", []) + [act]
        self.main_toolbar.tool_mode_changed.connect(self._on_tool_mode_changed)

        # 以下工具栏暂未接入画布，保留对象但不显示
        self.annotation_toolbar = AnnotationToolBar(self)
        self.annotation_toolbar.setObjectName("AnnotationToolBar")
        self.annotation_toolbar.hide()
        self.annotation_toolbar.annotation_mode_changed.connect(self._on_annotation_toolbar_mode)
        self.form_toolbar = FormDesignerToolbar(self)
        self.form_toolbar.setObjectName("FormToolBar")
        self.form_toolbar.hide()

        self._build_ribbon()

    # ------------------------------------------------------------------
    # 状态栏
    # ------------------------------------------------------------------
    def _create_statusbar(self):
        self.status = QStatusBar()
        self.setStatusBar(self.status)
        btn_style = ("QPushButton{border:1px solid transparent;border-radius:3px;background:transparent;"
                     "color:#333;font-weight:bold} QPushButton:hover{background:#e3e9f3;border-color:#c5d6ee}")

        # 左侧：页码导航（可输入页码回车跳转）
        nav = QWidget()
        nav_l = QHBoxLayout(nav)
        nav_l.setContentsMargins(4, 0, 4, 0)
        nav_l.setSpacing(2)
        prev_btn = QPushButton("‹")
        prev_btn.setFixedSize(24, 22)
        prev_btn.setStyleSheet(btn_style)
        prev_btn.setToolTip("上一页（PgUp）")
        prev_btn.clicked.connect(lambda: self._page_go(-1))
        self.page_input = QLineEdit("0")
        self.page_input.setFixedWidth(44)
        self.page_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_input.setToolTip("输入页码后回车跳转（Ctrl+G）")
        self.page_input.returnPressed.connect(self._on_page_input)
        self.page_total_label = QLabel("/ 0")
        self.page_total_label.setStyleSheet("color:#444;")
        next_btn = QPushButton("›")
        next_btn.setFixedSize(24, 22)
        next_btn.setStyleSheet(btn_style)
        next_btn.setToolTip("下一页（PgDn）")
        next_btn.clicked.connect(lambda: self._page_go(1))
        for w in (prev_btn, self.page_input, self.page_total_label, next_btn):
            nav_l.addWidget(w)
        self.status.addWidget(nav)
        # 兼容旧代码里对 page_label 的引用
        self.page_label = self.page_total_label

        # 右侧：缩放控制
        zoom_out_btn = QPushButton("−")
        zoom_out_btn.setFixedSize(24, 22)
        zoom_out_btn.setStyleSheet(btn_style)
        zoom_out_btn.setToolTip("缩小（Ctrl+-）")
        zoom_out_btn.clicked.connect(self._view_zoom_out)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(10, 400)  # 10% → 400%
        self.zoom_slider.setValue(100)
        self.zoom_slider.setFixedWidth(120)
        self.zoom_slider.setStyleSheet("QSlider::groove:horizontal{height:4px;background:#ccc;border-radius:2px} QSlider::handle:horizontal{background:#1f5fbf;width:12px;margin:-5px 0;border-radius:6px}")
        self.zoom_slider.valueChanged.connect(self._on_zoom_slider)

        zoom_in_btn = QPushButton("+")
        zoom_in_btn.setFixedSize(24, 22)
        zoom_in_btn.setStyleSheet(btn_style)
        zoom_in_btn.setToolTip("放大（Ctrl++）")
        zoom_in_btn.clicked.connect(self._view_zoom_in)

        # 缩放比例：可下拉选择，也可直接输入数字
        self.zoom_combo = QComboBox()
        self.zoom_combo.setEditable(True)
        self.zoom_combo.setFixedWidth(84)
        self.zoom_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for label in ["50%", "75%", "100%", "125%", "150%", "200%", "300%", "400%", "适合页面", "适合宽度"]:
            self.zoom_combo.addItem(label)
        self.zoom_combo.setCurrentText("100%")
        self.zoom_combo.activated.connect(lambda _i: self._on_zoom_combo())
        self.zoom_combo.lineEdit().returnPressed.connect(self._on_zoom_combo)
        self.zoom_label = self.zoom_combo  # 兼容旧引用

        self.status.addPermanentWidget(zoom_out_btn)
        self.status.addPermanentWidget(self.zoom_slider)
        self.status.addPermanentWidget(zoom_in_btn)
        self.status.addPermanentWidget(self.zoom_combo)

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
        self._install_text_format()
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
        # ── 缩放变化（滚轮、适合页面等）→ 状态栏同步 ──
        self.canvas.zoom_changed.connect(lambda _z: self._update_zoom_display())
        # ── 缩略图右键菜单 / 拖动排序 → 页面操作 ──
        self.thumbnails_widget.page_action_requested.connect(self._page_action)
        for act in getattr(self, "canvas_shortcut_actions", []):
            self.canvas.addAction(act)
        # ── 翻译、格式刷 ──
        self.screen_translator = ScreenTranslator(self)
        self.screen_translator.minimize_editor = self.screen_minimize_action.isChecked()
        self.canvas.translate_model_missing.connect(self._on_translate_model_missing)
        self.canvas.format_painter_finished.connect(lambda: self.format_painter_action.setChecked(False))
        # ── 裁剪页面：框出区域后确认边距和范围 ──
        self.canvas.crop_box_drawn.connect(self._page_tools.on_crop_box_drawn)
        # ── 放好签名 / 表单域后，功能区按钮复位 ──
        self.canvas.place_finished.connect(self._sign_form.on_place_finished)
        self.form_toolbar.field_type_selected.connect(self._sign_form.on_field_type_selected)
        # ── 恢复上次的阅读方式（单页 / 双页、连续阅读、护眼 / 夜间） ──
        self._reading_view.apply_saved_settings()
        self._global_hotkey = GlobalHotkey(SCREEN_HOTKEY, self._screen_translate)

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
            self.text_searcher.command_factory = self.canvas.text_change_commands
            self._sync_search_dialog()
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
        if getattr(self, "outline_panel", None) is not None:
            self.outline_panel.clear()
        if self.autosaver:
            self.autosaver.stop()
            self.autosaver.cleanup()
        if self.document:
            self.document.close()
        self.document = None
        self._clear_editors()
        self._sync_search_dialog()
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
            self.history.clear()
            self._ensure_editors()
            self._start_autosave()
            self.canvas.set_document(self.document)
            self.thumbnails_widget.set_document(self.document, self.page_renderer)
            self.outline_panel.set_document(self.document, self.bookmark_manager)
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
        """打开文档（菜单、最近文件、拖放、命令行都走这里）。加密文件会弹窗要密码。"""
        file_path = os.path.abspath(file_path)
        if not os.path.isfile(file_path):
            QMessageBox.warning(self, "打开失败", f"找不到文件：\n{file_path}")
            RecentFilesManager.instance().remove_file(file_path)
            return
        password = None
        doc = None
        while doc is None:
            try:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    doc = Document.open(file_path, password=password)
                finally:
                    QApplication.restoreOverrideCursor()
            except PasswordRequiredError:
                prompt = ("此文档已加密，请输入打开密码：" if password is None
                          else "密码不正确，请重新输入：")
                password, ok = QInputDialog.getText(
                    self, "需要密码", f"{os.path.basename(file_path)}\n\n{prompt}",
                    QLineEdit.EchoMode.Password)
                if not ok:
                    return
            except Exception as e:
                logger.exception("打开文件失败")
                QMessageBox.critical(self, "打开失败", f"无法打开文件：\n{file_path}\n\n原因：{e}")
                return
        self._reset_document()
        self.document = doc
        self.history.clear()
        self._ensure_editors()
        self._start_autosave()
        self.canvas.set_document(self.document)
        self.thumbnails_widget.set_document(self.document, self.page_renderer)
        self.outline_panel.set_document(self.document, self.bookmark_manager)
        self._page_signature = self._current_page_signature()
        RecentFilesManager.instance().add_file(file_path)
        self.document.modified = False
        self._update_title()
        self._update_actions_state()
        self._update_page_label()
        self._update_zoom_display()
        self.status.showMessage(f"已打开 {os.path.basename(file_path)}", 3000)

    def _file_save(self) -> bool:
        """保存。返回是否保存成功。"""
        if self.document is None:
            return False
        if not self.document.file_path:
            return self._file_save_as()
        if self._saving:
            return False
        self.canvas._finish_inline_edit()
        try:
            self._run_save(lambda hooks: self.document.save(hooks=hooks))
        except Exception as e:
            logger.exception("保存失败")
            QMessageBox.critical(self, "保存失败", f"文件没有保存。\n\n原因：{e}")
            return False
        self._post_save_refresh()
        self.status.showMessage("已保存", 3000)
        return True

    @staticmethod
    def _warm_fonts():
        from PyQt6.QtGui import QFont, QFontMetricsF
        font = QFont("Helvetica-Not-Installed")
        font.setPixelSize(120)
        QFontMetricsF(font).horizontalAdvance("a")
        # 系统字体列表、裁剪字体用的库：放到后台线程里先读好，
        # 第一次保存带新文字的文件时就不用多等这零点几秒
        import threading
        from ..core import source_fonts
        QTimer.singleShot(1500, lambda: threading.Thread(
            target=source_fonts.warm_up, name="font-warm-up", daemon=True).start())

    def _run_save(self, save, text: str = "正在保存…", wait_cursor: bool = True):
        """执行一次保存。大文件要等一会儿，这期间窗口照常重画、状态栏显示进度，
        键盘鼠标的操作留到保存完再处理（保存到一半时内容不会被改动）。"""
        self._saving = True
        hooks = UiSaveHooks(self.status, text)
        if wait_cursor:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return save(hooks)
        finally:
            if wait_cursor:
                QApplication.restoreOverrideCursor()
            hooks.close()
            self._saving = False

    def _post_save_refresh(self):
        """保存后文档已从新文件重新载入：刷新画布、缩略图，清空撤销记录。"""
        self.canvas.set_document(self.document, keep_view=True)
        self.thumbnails_widget.set_document(self.document, self.page_renderer)
        self.outline_panel.set_document(self.document, self.bookmark_manager)
        self._page_signature = self._current_page_signature()
        self.property_panel.clear_items()
        self.history.clear()
        self.document.modified = False
        self._update_title()
        self._update_actions_state()
        self._update_page_label()
        self._sync_search_dialog()      # 页面已重新载入，原来的查找结果作废，窗口开着就重新查

    def _file_save_as(self) -> bool:
        if self.document is None or self._saving:
            return False
        self.canvas._finish_inline_edit()
        if self.document.file_path:
            start = str(self.document.file_path)
        else:
            start = os.path.join(RecentFilesManager.instance().most_recent_dir() or os.path.expanduser("~"),
                                 "未命名.pdf")
        file_path, _ = QFileDialog.getSaveFileName(self, "另存为", start, "PDF 文件 (*.pdf)")
        if not file_path:
            return False
        if not file_path.lower().endswith(".pdf"):
            file_path += ".pdf"
        try:
            self._run_save(lambda hooks: self.document.save_as(file_path, hooks=hooks))
        except Exception as e:
            logger.exception("另存为失败")
            QMessageBox.critical(self, "保存失败", f"文件没有保存。\n\n原因：{e}")
            return False
        RecentFilesManager.instance().add_file(file_path)
        self._post_save_refresh()
        self.status.showMessage(f"已另存为 {os.path.basename(file_path)}", 3000)
        return True

    def _file_close(self):
        if self._maybe_save():
            self._reset_document()
            if self._search_dialog is not None:
                self._search_dialog.hide()

    def _file_print(self):
        if self.document is None:
            return
        dlg = PrintDialog(self.document, self)
        if dlg.exec() == PrintDialog.DialogCode.Accepted:
            pass  # 打印逻辑由 PrintDialog 处理

    def _maybe_save(self) -> bool:
        """文档有改动时询问是否保存（与 WPS / Office 相同的三个选项）。返回 True 表示可以继续。"""
        if not (self.document and self.document.modified):
            return True
        self.canvas._finish_inline_edit()
        name = self.document.file_path.name if self.document.file_path else "未命名"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("PDF 编辑器")
        box.setText(f"是否保存对“{name}”的更改？")
        box.setInformativeText("如果不保存，你的更改将会丢失。")
        save_btn = box.addButton("保存", QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton("不保存", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_btn:
            return self._file_save()
        if clicked is discard_btn:
            return True
        return False

    # 拖入 PDF 文件即可打开（与 WPS 相同）
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(
                u.toLocalFile().lower().endswith(".pdf") for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        for u in event.mimeData().urls():
            path = u.toLocalFile()
            if path.lower().endswith(".pdf"):
                if self._maybe_save():
                    self.open_document(path)
                break

    def closeEvent(self, event):
        if self._maybe_save():
            hk = getattr(self, "_global_hotkey", None)
            if hk is not None:
                hk.unregister()
            st = getattr(self, "screen_translator", None)
            if st is not None:
                st.shutdown()
            self.canvas.clear_translate_boxes()
            from ..core import llm_translate
            llm_translate.stop()          # 关掉后台的 AI 翻译进程
            if self.autosaver:
                self.autosaver.stop()
                self.autosaver.cleanup()
            if self.document:
                self.document.close()
            for f in getattr(self, "_recovered_files", []):
                try:
                    f.unlink()
                except OSError:
                    pass
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # 编辑菜单实现
    # ------------------------------------------------------------------
    def _edit_undo(self):
        self.canvas._finish_inline_edit()
        if self.history.undo():
            self._after_history_step()

    def _edit_redo(self):
        self.canvas._finish_inline_edit()
        if self.history.redo():
            self._after_history_step()

    def _after_history_step(self):
        # 撤销 / 重做之后还在文档里的对象保持选中：改完格式按撤销，不用重新点一遍就能接着改
        keep = [it for it in self.canvas._selection.selected_items
                if self.canvas._find_page_of(it) is not None]
        self.canvas._selection.clear_selection()
        if keep:
            self.canvas._selection.select_items(keep)
            self.canvas._refresh_selection_handles()
        self.canvas._page_images_dirty = True
        if self.document:
            self.canvas._current_page_index = min(self.canvas._current_page_index,
                                                  max(0, self.document.page_count - 1))
        self.canvas.update_view()
        self._refresh_thumbnails_after_edit()
        self._update_page_label()
        self._sync_search_dialog(refresh_only=True)     # 撤销 / 重做后，原来的查找结果可能对不上了
        self.canvas.selection_changed.emit()            # 属性面板、格式栏、浮动工具栏跟着更新

    def _edit_cut(self):
        # 暂由画布处理
        self.canvas.cut_selected()

    def _edit_copy(self):
        self.canvas.copy_selected()

    def _edit_paste(self):
        self.canvas.paste_from_clipboard()

    def _edit_delete(self):
        if self.thumbnails_widget.has_focus():
            self.thumbnails_widget.delete_selected_pages()
        else:
            self.canvas.delete_selected()

    def _edit_select_all(self):
        self.canvas.select_all()

    def _install_text_format(self):
        """“开始”页签的字体 / 段落两组，和选中文字时浮在旁边的小工具栏。"""
        self.text_format = TextFormatController(self.canvas, self)
        self._font_group.add_widget(self.text_format.build_font_group(self._font_group))
        self._paragraph_group.add_widget(self.text_format.build_paragraph_group(self._paragraph_group))
        self.mini_toolbar = MiniToolbar(self.text_format, self.canvas)
        self.canvas.set_mini_toolbar(self.mini_toolbar, self.mini_toolbar_action.isChecked())
        self.text_format.set_enabled(False)

    def _toggle_mini_toolbar(self, checked: bool):
        self.config.set("mini_toolbar", bool(checked))
        try:
            self.config.save()
        except Exception:
            logger.debug("保存设置失败", exc_info=True)
        if getattr(self, "canvas", None) is not None:
            self.canvas.set_mini_toolbar_enabled(bool(checked))

    def _edit_find(self, replace: bool = False):
        """打开查找与替换。窗口不挡操作：开着它照样可以翻页、编辑。"""
        if self.text_searcher is None:
            return
        dlg = self._search_dialog
        if dlg is None:
            dlg = SearchDialog(self.text_searcher, self,
                               current_page=lambda: self.canvas._current_page_index)
            dlg.match_selected.connect(self._on_search_match)
            dlg.content_changed.connect(self._on_search_replaced)
            self._search_dialog = dlg
        dlg.open_find(replace is True)

    def _edit_find_step(self, forward: bool = True):
        """F3 / Shift+F3：下一处 / 上一处；还没查找过就打开查找窗口。"""
        dlg = self._search_dialog
        if dlg is None or not dlg.isVisible() or not (dlg.matches or dlg.searching):
            self._edit_find()
        elif forward:
            dlg.find_next()
        else:
            dlg.find_prev()

    def _on_search_match(self, match):
        if match is None:
            self.canvas.clear_search_hit()
        else:
            self.canvas.show_search_hit(match.page_index, match.text_item, match.start, match.end)

    def _on_search_replaced(self, items):
        """查找窗口替换了文字：重画页面和缩略图。"""
        self.canvas._page_images_dirty = True
        self.canvas._mark_modified()
        self.canvas.update_view()
        self._refresh_thumbnails_after_edit()

    def _sync_search_dialog(self, refresh_only: bool = False):
        """文档换了（打开、保存后重新载入、关闭）或内容在别处改过：让查找窗口跟上。"""
        dlg = self._search_dialog
        if dlg is None:
            return
        if refresh_only:
            dlg.refresh()
            return
        dlg.set_searcher(self.text_searcher)

    # ------------------------------------------------------------------
    # 视图菜单实现
    # ------------------------------------------------------------------
    def _view_zoom_in(self):
        self.canvas.zoom_in()

    def _view_zoom_out(self):
        self.canvas.zoom_out()

    def _on_zoom_slider(self, value: int):
        """状态栏缩放滑块。"""
        self.canvas.set_zoom_percent(value)

    def _on_zoom_combo(self):
        text = self.zoom_combo.currentText().strip()
        if text == "适合页面":
            self.canvas.fit_page()
        elif text == "适合宽度":
            self.canvas.fit_width()
        else:
            try:
                pct = float(text.rstrip("%").strip())
            except ValueError:
                self._update_zoom_display()
                return
            self.canvas.set_zoom_percent(max(5.0, min(pct, 1500.0)))
        self._update_zoom_display()
        self.canvas.setFocus()

    def _update_zoom_display(self):
        pct = int(round(self.canvas.zoom_percent))
        self.zoom_combo.blockSignals(True)
        self.zoom_combo.setCurrentText(f"{pct}%")
        self.zoom_combo.blockSignals(False)
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(max(self.zoom_slider.minimum(), min(pct, self.zoom_slider.maximum())))
        self.zoom_slider.blockSignals(False)

    def _view_fit_page(self):
        self.canvas.fit_page()

    def _view_fit_width(self):
        self.canvas.fit_width()

    def _view_actual_size(self):
        self.canvas.set_zoom_percent(100.0)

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
            self._leave_other_modes(keep="capture")
            self.canvas.activate_capture_mode()
            self.statusBar().showMessage("截图模式：拖拽框选PDF区域，捕获为可编辑图片")
        else:
            self.canvas.deactivate_capture_mode()
            self.statusBar().showMessage("已退出截图模式")

    # ------------------------------------------------------------------
    # 格式刷
    # ------------------------------------------------------------------
    def _toggle_format_painter(self, checked: bool):
        if not checked:
            self.canvas.stop_format_painter()
            return
        self._leave_other_modes(keep="format_painter")
        if not self.canvas.start_format_painter(sticky=False):
            self.format_painter_action.setChecked(False)
            self.status.showMessage("先选中一段文字（要吸取它的字体和样式），再点格式刷", 5000)
            return
        self.status.showMessage("格式刷：点要改的文字，或拖框刷一片；Esc 取消", 5000)

    def _start_sticky_format_painter(self):
        self._leave_other_modes(keep="format_painter")
        if self.canvas.start_format_painter(sticky=True):
            self.format_painter_action.setChecked(True)
            self.status.showMessage("连续格式刷：可以刷多处，按 Esc 或再点一次格式刷结束", 6000)
        else:
            self.format_painter_action.setChecked(False)
            self.status.showMessage("先选中一段文字（要吸取它的字体和样式），再双击格式刷", 5000)

    def _leave_other_modes(self, keep: str = ""):
        """退出其它互斥模式。setChecked 不会触发 triggered，所以画布也要一并复位。"""
        if keep != "capture" and self.capture_mode_action.isChecked():
            self.capture_mode_action.setChecked(False)
            self.canvas.deactivate_capture_mode()
        if keep != "crop" and (self.crop_page_action.isChecked() or self.canvas._current_mode == "crop"):
            self.crop_page_action.setChecked(False)
            self.canvas.deactivate_crop_mode()
        if keep != "translate" and (self.box_translate_action.isChecked()
                                    or self.canvas._current_mode == "translate"):
            self.box_translate_action.setChecked(False)
            self.canvas.deactivate_translate_mode()
        if keep != "measure" and self.measure_action.isChecked():
            self.measure_action.setChecked(False)
            self.canvas.set_measure_mode(False)
        if keep != "format_painter" and (self.format_painter_action.isChecked()
                                         or self.canvas._format_source is not None):
            self.format_painter_action.setChecked(False)
            self.canvas.stop_format_painter()
        for mode, act in self._annot_mode_actions.items():
            if mode != keep and act.isChecked():
                act.setChecked(False)
        if keep not in self._annot_mode_actions and self.canvas._current_mode.startswith("annot_"):
            self.canvas.set_annotation_mode(None)
        self._sign_form.leave_modes(keep)

    # ------------------------------------------------------------------
    # 批注
    # ------------------------------------------------------------------
    _ANNOT_SWATCHES = [
        ("黄色", (1.0, 0.92, 0.23)), ("绿色", (0.30, 0.80, 0.35)),
        ("蓝色", (0.13, 0.45, 0.95)), ("红色", (0.90, 0.20, 0.20)),
        ("粉色", (0.95, 0.45, 0.70)), ("橙色", (1.0, 0.60, 0.10)),
        ("紫色", (0.60, 0.35, 0.85)), ("黑色", (0.10, 0.10, 0.10)),
    ]
    _ANNOT_WIDTHS = [("细（1 磅）", 1.0), ("标准（1.5 磅）", 1.5), ("粗（3 磅）", 3.0), ("特粗（5 磅）", 5.0)]

    @staticmethod
    def _swatch_icon(rgb) -> QIcon:
        from PyQt6.QtGui import QPixmap, QPainter, QColor
        pm = QPixmap(16, 16)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setPen(QColor(120, 120, 120))
        p.setBrush(QColor.fromRgbF(*rgb))
        p.drawRect(1, 1, 13, 13)
        p.end()
        return QIcon(pm)

    def _build_annot_color_menu(self) -> QMenu:
        menu = QMenu(self)
        for name, rgb in self._ANNOT_SWATCHES:
            act = menu.addAction(self._swatch_icon(rgb), name)
            act.triggered.connect(lambda _c=False, c=rgb: self._set_annot_color(c))
        menu.addSeparator()
        _menu_action(menu, "其他颜色...", self._annot_pick_color)
        return menu

    def _build_annot_width_menu(self) -> QMenu:
        from PyQt6.QtGui import QActionGroup
        menu = QMenu(self)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for name, width in self._ANNOT_WIDTHS:
            act = menu.addAction(name)
            act.setCheckable(True)
            act.setChecked(width == 1.5)
            group.addAction(act)
            act.triggered.connect(lambda _c=False, w=width: self._set_annot_width(w))
        return menu

    def _annot_target_mode(self) -> str:
        mode = self.canvas._current_mode if hasattr(self, "canvas") else ""
        return mode if mode in self._annot_mode_actions else self._annot_last_mode

    def _refresh_annot_color_icon(self):
        """颜色按钮的图标下方显示当前工具的颜色。"""
        from PyQt6.QtGui import QPixmap, QPainter, QColor
        rgb = (1.0, 0.92, 0.23)
        if hasattr(self, "canvas"):
            rgb = self.canvas.annot_color(self._annot_target_mode())
        pm = QPixmap(32, 32)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        base = load_icon("annot_color").pixmap(26, 26)
        if not base.isNull():
            p.drawPixmap(3, 0, base)
        p.fillRect(3, 27, 26, 4, QColor.fromRgbF(*rgb))
        p.end()
        self.annot_color_action.setIcon(QIcon(pm))

    def _toggle_annot_mode(self, mode: str, checked: bool):
        act = self._annot_mode_actions[mode]
        if not checked:
            if self.canvas._current_mode == mode:
                self.canvas.set_annotation_mode(None)
                self.main_toolbar.set_active_mode("select")
            self.status.showMessage("已退出批注工具", 3000)
            return
        if self.document is None:
            act.setChecked(False)
            return
        self.canvas._finish_inline_edit()
        self._leave_other_modes(keep=mode)
        self._annot_last_mode = mode
        self.main_toolbar.set_active_mode("select")
        self.canvas.set_annotation_mode(mode)
        self._refresh_annot_color_icon()
        self.status.showMessage(act.toolTip(), 6000)
        self.canvas.setFocus()

    def _on_annotation_toolbar_mode(self, mode: str):
        """旧的批注工具条（默认隐藏）与功能区共用同一套模式。"""
        act = self._annot_mode_actions.get(mode)
        if act is not None:
            act.setChecked(True)
            self._toggle_annot_mode(mode, True)
        else:
            self.set_tool_mode("select")
            self.canvas.set_annotation_mode(None)

    def _set_annot_color(self, rgb):
        rgb = tuple(float(c) for c in rgb[:3])
        if self.canvas.selected_annotations():
            n = self.canvas.apply_annotation_style(color=rgb)
            self.status.showMessage(f"已修改 {n} 条批注的颜色" if n else "选中的批注颜色没有变化", 3000)
            return
        mode = self._annot_target_mode()
        self.canvas.annot_colors[mode] = rgb
        self._refresh_annot_color_icon()
        self.status.showMessage(f"“{self._annot_mode_actions[mode].text()}”的颜色已更改", 3000)

    def _annot_pick_color(self):
        from PyQt6.QtGui import QColor
        from PyQt6.QtWidgets import QColorDialog
        sel = self.canvas.selected_annotations()
        cur = sel[0].color if sel else self.canvas.annot_color(self._annot_target_mode())
        color = QColorDialog.getColor(QColor.fromRgbF(*[float(c) for c in cur[:3]]), self, "批注颜色")
        if color.isValid():
            self._set_annot_color((color.redF(), color.greenF(), color.blueF()))

    def _set_annot_width(self, width: float):
        self.canvas.annot_line_width = float(width)
        n = self.canvas.apply_annotation_style(line_width=float(width))
        self.status.showMessage(f"线宽 {width:g} 磅" + (f"，已修改 {n} 条批注" if n else ""), 3000)

    def _annot_delete(self):
        if self.document is None:
            return
        if self.canvas.selected_annotations():
            n = self.canvas.delete_annotations("selected")
            self.status.showMessage(f"已删除 {n} 条批注" if n else "选中的批注已锁定，不能删除", 3000)
            return
        box = QMessageBox(self)
        box.setWindowTitle("删除批注")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("没有选中批注。要删除哪些批注？")
        box.setInformativeText("删除后可以用“撤销”恢复。")
        page_btn = box.addButton("本页全部", QMessageBox.ButtonRole.AcceptRole)
        all_btn = box.addButton("所有页面", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is page_btn:
            scope = "page"
        elif clicked is all_btn:
            scope = "all"
        else:
            return
        n = self.canvas.delete_annotations(scope)
        self.status.showMessage(f"已删除 {n} 条批注" if n else "没有可删除的批注", 3000)

    # ------------------------------------------------------------------
    # 翻译
    # ------------------------------------------------------------------
    def _screen_translate(self):
        self.screen_translator.start()

    def _toggle_box_translate(self, checked: bool):
        if checked:
            if not self.document:
                self.box_translate_action.setChecked(False)
                return
            self._enter_box_translate()
            self.status.showMessage(
                "框选翻译：在页面上拖出区域，译文直接盖在原文上；拖框的边移动、拖右下角改大小，"
                "按住框看原文。Esc 关掉翻译框，再按 Esc 退出", 8000)
        else:
            self.canvas.deactivate_translate_mode()
            self.status.showMessage("已退出框选翻译", 3000)

    def _enter_box_translate(self):
        self._leave_other_modes(keep="translate")
        self.box_translate_action.setChecked(True)
        self.canvas.activate_translate_mode()
        # 框选的这段时间里在后台加载翻译模型，松开鼠标后很快出结果
        from .translate_ui import warm_up_async
        warm_up_async()

    def _on_translate_model_missing(self, pair, rect):
        from .translate_ui import model_prompt
        model_prompt().show_for(pair, near=rect)

    def _translate_selection(self):
        from ..core.content_items import TextItem
        items = [it for it in self.canvas._selection.selected_items if isinstance(it, TextItem) and it.text]
        if not items or self.document is None:
            self.status.showMessage("先选中要翻译的文字，或用“框选翻译”框一块区域", 5000)
            return
        self._enter_box_translate()
        self.canvas.translate_items(items)
        self.status.showMessage("译文已显示在原文位置上；点翻译框上的 ✕ 或按 Esc 恢复原样", 5000)

    def _set_screen_minimize(self, on: bool):
        self.screen_translator.minimize_editor = bool(on)
        self.config.set("screen_translate_minimize", bool(on))
        self.config.save()
        self.status.showMessage("截图翻译时会先最小化编辑器，关掉翻译框后自动还原" if on
                                else "截图翻译时编辑器保持打开", 4000)

    def _set_translate_engine(self, name: str):
        from ..core import offline_translate as ot
        ot.set_preferred_engine(name)
        self.config.set("translate_engine", ot.preferred_engine())
        self.config.save()
        if ot.ai_wanted_but_missing():
            from .translate_ui import model_prompt
            g = self.frameGeometry()
            model_prompt().show_for(None, near=g.adjusted(g.width() // 2, 120, 0, 0))
            self.status.showMessage("AI 翻译需要先下载模型；下好之前先用快速模型翻译", 6000)
        else:
            self.status.showMessage("已改用" + ("AI 翻译" if name == ot.ENGINE_AI else "快速翻译"), 3000)
        # 已经打开的翻译框用新引擎重新翻译
        self.canvas.translate_engine_changed()
        self.screen_translator.engine_changed()

    def _manage_translate_models(self):
        from ..core import offline_translate as ot
        from ..core import llm_translate as llm
        from .translate_ui import AI, downloads, fmt_size
        state = lambda key: ("正在下载…" if downloads().is_running(key)
                             else "已就绪" if (llm.is_installed() if key == AI else ot.is_installed(key))
                             else "未安装")
        box = QMessageBox(self)
        box.setWindowTitle("翻译模型")
        ai_line = (f"AI 翻译模型（腾讯混元 HY-MT1.5，约 1.1 GB）：{state(AI)}" if llm.supported()
                   else "AI 翻译模型：这台电脑暂不支持（需要 64 位 Windows）")
        box.setText(f"{ai_line}\n快速模型 英文→中文：{state(('en', 'zh'))}\n"
                    f"快速模型 中文→英文：{state(('zh', 'en'))}")
        box.setInformativeText(f"{llm.LICENSE_NOTE}\n模型保存在：{ot.models_dir()}")
        b_ai = b_rm = None
        if llm.supported() and not llm.is_installed():
            b_ai = box.addButton(f"下载 AI 模型（{fmt_size(llm.remaining_download_bytes())}）",
                                 QMessageBox.ButtonRole.ActionRole)
        b1 = box.addButton("下载英→中快速模型", QMessageBox.ButtonRole.ActionRole)
        b2 = box.addButton("下载中→英快速模型", QMessageBox.ButtonRole.ActionRole)
        b3 = box.addButton("从文件导入…", QMessageBox.ButtonRole.ActionRole)
        if llm.is_installed() or llm.model_installed():
            b_rm = box.addButton("删除 AI 模型", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_ai and b_ai is not None:
            download_model(self, AI)
        elif clicked is b1:
            download_model(self, ("en", "zh"))
        elif clicked is b2:
            download_model(self, ("zh", "en"))
        elif clicked is b3:
            import_model(self)
        elif clicked is b_rm and b_rm is not None:
            if QMessageBox.question(self, "删除 AI 模型",
                                    "删除 AI 翻译模型和运行库（释放约 1.1 GB）？以后要用时需要重新下载。"
                                    ) == QMessageBox.StandardButton.Yes:
                llm.remove()
                self.status.showMessage("已删除 AI 翻译模型", 4000)

    def _toggle_main_toolbar(self, checked):
        self.ribbon.setVisible(checked)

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
        self._run_insert_dialog(WatermarkDialog(self.watermark_engine, self), "添加水印")

    def _insert_header_footer(self):
        if self.header_footer_manager is None:
            return
        self._run_insert_dialog(HeaderFooterDialog(self.header_footer_manager, self), "添加页眉页脚")

    def _run_insert_dialog(self, dlg, description: str):
        """水印、页眉页脚这类对话框：告诉它现在是哪一页；它做的所有改动合成一步，
        撤销一次全部还原（每页都加也一样）；做完刷新页面和缩略图。"""
        dlg.set_current_page(self.canvas.current_page)
        self.history.begin_group()
        try:
            dlg.exec()
        finally:
            count = self.history.end_group(description)
        if count:
            self.canvas._page_images_dirty = True
            self.canvas.update_view()
            self._refresh_thumbnails_after_edit()
            self.status.showMessage(f"{description}：已完成（Ctrl+Z 可以撤销）", 5000)

    def _page_number_of(self, page):
        """页面 → (页码, 总页数)。页眉页脚里的 {page} {total} 显示时用。"""
        pages = self.document.pages if self.document else []
        return pages.index(page) + 1, len(pages)

    def _insert_link(self):
        if self.link_manager is None:
            return
        # 简单添加 URL 链接，交由画布交互
        self.canvas.activate_link_mode()

    # ------------------------------------------------------------------
    # 工具菜单实现
    # ------------------------------------------------------------------
    def _tools_measure(self, checked):
        if checked:
            self._leave_other_modes(keep="measure")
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
                self.thumbnails_widget.set_document(self.document, self.page_renderer)
                self.outline_panel.set_document(self.document, self.bookmark_manager)
                self._update_title()
                self._update_actions_state()
            except Exception as e:
                QMessageBox.critical(self, "合并失败", str(e))

    def _tools_split(self):
        if self.document is None:
            return
        # 简化：拆分为每 5 页一个文件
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
    def set_tool_mode(self, mode: str):
        """画布按 Esc 等情况下，同步功能区按钮的选中状态。"""
        self.main_toolbar.set_active_mode(mode)
        if mode == "select":
            self.capture_mode_action.setChecked(False)
            self.crop_page_action.setChecked(False)
            self.measure_action.setChecked(False)
            self.box_translate_action.setChecked(False)
            self.format_painter_action.setChecked(False)
            for act in self._annot_mode_actions.values():
                act.setChecked(False)
            self._sign_form.uncheck_all()

    def _on_tool_mode_changed(self, mode: str):
        """工具栏模式切换 → 同步画布模式。"""
        self.canvas._finish_inline_edit()
        self._leave_other_modes(keep=mode)
        if mode == "select":
            self.canvas._current_mode = "select"
            self.status.showMessage("选择：单击选中对象，拖动移动，双击文字编辑", 4000)
        elif mode == "text":
            self.canvas.activate_text_mode()
            self.status.showMessage("添加文字：在页面上单击要放文字的位置", 4000)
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
        """应用属性面板的修改（记入撤销历史）。"""
        if item is None or not hasattr(item, prop_name):
            return
        old_value = getattr(item, prop_name)
        if old_value == new_value:
            return
        from ..core.content_items import FormFieldItem
        if isinstance(item, FormFieldItem) and prop_name == "default_value" and self.form_editor:
            # 填写走表单逻辑：同名的域一起改，单选按钮同组互斥
            self.form_editor.fill(item, new_value)
        elif prop_name in ("rect", "rotation"):
            from ..core.operators import SetGeometryCommand
            from ..utils.geometry import Rect
            r = item.rect
            old_rect = Rect(r.x, r.y, r.width, r.height)
            new_rect = new_value if prop_name == "rect" else old_rect
            new_rot = new_value if prop_name == "rotation" else item.rotation
            self.history.execute(SetGeometryCommand(
                [(item, old_rect, new_rect, item.rotation, new_rot)], "属性"))
            self.canvas._refresh_selection_handles()
        else:
            self.canvas._set_props(item, "属性", **{prop_name: new_value})
        self.canvas._page_images_dirty = True
        self.canvas.update_view()

    def _update_page_label(self):
        """更新状态栏的页码显示。"""
        if self.document and self.document.page_count > 0:
            idx = self.canvas._current_page_index + 1
            total = self.document.page_count
            if not self.page_input.hasFocus():
                self.page_input.setText(str(idx))
            self.page_total_label.setText(f"/ {total}")
            self.page_input.setEnabled(True)
        else:
            self.page_input.setText("")
            self.page_total_label.setText("/ 0")
            self.page_input.setEnabled(False)

    def _on_page_input(self):
        if not self.document:
            return
        try:
            n = int(self.page_input.text().strip())
        except ValueError:
            self._update_page_label()
            return
        n = max(1, min(n, self.document.page_count))
        self.canvas.go_to_page(n - 1)
        self.canvas.setFocus()
        self._update_page_label()

    def _page_goto_dialog(self):
        if not self.document:
            return
        self.page_input.setFocus()
        self.page_input.selectAll()

    def _page_add(self):
        """在当前页后面插入空白页（可撤销）。"""
        if self.document is not None:
            self._page_action("insert_after", [self.canvas._current_page_index])

    def _page_delete(self):
        """删除当前页（可撤销）。"""
        if self.document is not None:
            self._page_action("delete", [self.canvas._current_page_index])

    def _page_go(self, delta: int):
        """翻页：delta = -1 上一页，+1 下一页。"""
        if self.document is None:
            return
        # 双页时一次翻两页
        step = delta * self.canvas.page_step()
        cur = self.canvas._current_page_index
        new_idx = max(0, min(cur + step, self.document.page_count - 1))
        if new_idx != cur:
            self.canvas.go_to_page(new_idx)

    def _page_action(self, action: str, rows: list):
        """执行页面操作（缩略图右键菜单、功能区“页面”标签共用），全部可撤销。"""
        if self.document is None or self.page_manager is None or not rows:
            return
        self.canvas._finish_inline_edit()
        total = self.document.page_count
        rows = sorted(r for r in rows if 0 <= r < total) if action != "move" else rows
        if not rows:
            return
        pm = self.page_manager
        target = rows[0]
        if action in ("insert_before", "insert_after"):
            ref = self.document.pages[rows[0] if action == "insert_before" else rows[-1]]
            mb = ref.media_box or (0, 0, 595.28, 841.89)
            at = rows[0] if action == "insert_before" else rows[-1] + 1
            pm.add_blank_page((mb[2] - mb[0], mb[3] - mb[1]), at)
            target = at
        elif action == "duplicate":
            for r in reversed(rows):
                pm.duplicate_page(r)
            target = rows[-1] + 1
        elif action == "delete":
            if len(rows) >= total:
                QMessageBox.information(self, "删除页面", "不能删除全部页面，至少要保留一页。")
                return
            if len(rows) > 1:
                ret = QMessageBox.question(self, "删除页面", f"确定删除所选的 {len(rows)} 页吗？（可以撤销）")
                if ret != QMessageBox.StandardButton.Yes:
                    return
                pm.delete_pages(rows)
            else:
                pm.delete_page(rows[0])
            target = min(rows[0], self.document.page_count - 1)
        elif action in ("rotate_left", "rotate_right"):
            angle = 270 if action == "rotate_left" else 90
            if len(rows) == 1:
                pm.rotate_page(rows[0], angle)
            else:
                from ..core.operators import CompositeCommand
                from ..core.page_manager import RotatePageCommand
                self.history.execute(CompositeCommand(
                    [RotatePageCommand(self.document.pages[r], angle) for r in rows], "旋转页面"))
        elif action == "move":
            src, dst = rows
            pm.move_page(src, dst)
            target = dst
        elif action == "extract":
            self._extract_pages(rows)
            return
        else:
            return
        self.document.modified = True
        self.canvas._selection.clear_selection()
        self.canvas._page_images_dirty = True
        self.canvas.update_view()
        self._refresh_thumbnails_after_edit()
        self.canvas.go_to_page(max(0, min(target, self.document.page_count - 1)))
        self._update_actions_state()
        self._update_page_label()

    def _page_extract_dialog(self):
        if not self.document:
            return
        cur = self.canvas._current_page_index + 1
        text, ok = QInputDialog.getText(
            self, "提取页面", f"要提取的页码（例如 1-3,5），共 {self.document.page_count} 页：",
            QLineEdit.EchoMode.Normal, str(cur))
        if not ok or not text.strip():
            return
        rows = set()
        try:
            for part in text.replace("，", ",").split(","):
                part = part.strip()
                if not part:
                    continue
                if "-" in part:
                    a, b = part.split("-", 1)
                    a, b = int(a), int(b)
                    rows.update(range(min(a, b) - 1, max(a, b)))
                else:
                    rows.add(int(part) - 1)
        except ValueError:
            QMessageBox.warning(self, "提取页面", "页码格式不正确，请写成 1-3,5 这样的形式。")
            return
        rows = sorted(r for r in rows if 0 <= r < self.document.page_count)
        if rows:
            self._extract_pages(rows)

    def _extract_pages(self, rows: list):
        """把所选页面（含未保存的编辑）另存为一个新 PDF，原文档不变。"""
        base = self.document.file_path.stem if self.document.file_path else "未命名"
        start_dir = str(self.document.file_path.parent) if self.document.file_path else os.path.expanduser("~")
        label = f"{rows[0] + 1}" if len(rows) == 1 else f"{rows[0] + 1}-{rows[-1] + 1}"
        path, _ = QFileDialog.getSaveFileName(
            self, "提取页面另存为", os.path.join(start_dir, f"{base}_第{label}页.pdf"), "PDF 文件 (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            from ..core.fitz_saver import render_document_bytes
            part = Document()
            part.pages = [self.document.pages[r].copy() for r in rows]
            data = render_document_bytes(part)
            with open(path, "wb") as f:
                f.write(data)
        except Exception as e:
            logger.exception("提取页面失败")
            QMessageBox.critical(self, "提取失败", f"没有生成文件。\n\n原因：{e}")
            return
        self.status.showMessage(f"已提取 {len(rows)} 页到 {os.path.basename(path)}", 5000)

    # 缩略图跟随编辑刷新
    def _current_page_signature(self):
        if not self.document:
            return ()
        return tuple((id(p), p.rotation, getattr(p, "view_crop", None)) for p in self.document.pages)

    def _refresh_thumbnails_after_edit(self):
        sig = self._current_page_signature()
        if sig != self._page_signature:
            self._page_signature = sig
            self.thumbnails_widget.refresh()
            self.thumbnails_widget.set_current_page(self.canvas._current_page_index)
        else:
            self.thumbnails_widget.refresh_page(self.canvas._current_page_index)

    def _update_title(self):
        if self.document and self.document.file_path:
            modified = "*" if self.document.modified else ""
            self.setWindowTitle(f"{self.document.file_path.name}{modified} - PDF 编辑器")
        elif self.document:
            self.setWindowTitle("未命名* - PDF 编辑器")
        else:
            self.setWindowTitle("PDF 编辑器")

    def _update_actions_state(self):
        has_doc = self.document is not None
        from .convert_ui import set_convert_actions_enabled
        set_convert_actions_enabled(getattr(self, "convert_actions", []), has_doc)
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
        for act in (self.duplicate_page_action, self.rotate_left_action, self.rotate_right_action,
                    self.extract_page_action, self.first_page_action, self.last_page_action,
                    self.goto_page_action, self.cut_action, self.copy_action, self.paste_action,
                    self.delete_action, self.select_all_action, self.capture_mode_action,
                    self.zoom_in_action, self.zoom_out_action, self.fit_page_action,
                    self.fit_width_action, self.actual_size_action, self.decompose_action):
            act.setEnabled(has_doc)
        self.prev_page_action.setEnabled(has_multi)
        self.next_page_action.setEnabled(has_multi)
        self.find_action.setEnabled(has_doc)
        if getattr(self, "text_format", None) is not None:
            self.text_format.set_enabled(has_doc)
        for action in (self.replace_action, self.find_next_action, self.find_prev_action):
            action.setEnabled(has_doc)
        self.metadata_action.setEnabled(has_doc)
        self.security_action.setEnabled(has_doc)
        self.split_action.setEnabled(has_doc)
        from .page_tools_ui import PAGE_TOOL_ACTION_NAMES
        for name in PAGE_TOOL_ACTION_NAMES:
            getattr(self, name).setEnabled(has_doc)
        if not has_doc and self.crop_page_action.isChecked():
            self.crop_page_action.setChecked(False)
            if hasattr(self, "canvas"):
                self.canvas.deactivate_crop_mode()
        self.fullscreen_action.setEnabled(has_doc or self._reading_view.is_fullscreen)
        for act in list(self._annot_mode_actions.values()) + [
                self.annot_color_action, self.annot_width_action, self.annot_delete_action]:
            act.setEnabled(has_doc)
        if not has_doc:
            for act in self._annot_mode_actions.values():
                act.setChecked(False)
            if hasattr(self, "canvas") and self.canvas._current_mode.startswith("annot_"):
                self.canvas.set_annotation_mode(None)
        self._sign_form.set_enabled(has_doc)

        can_undo = self.history.can_undo
        can_redo = self.history.can_redo
        self.undo_action.setEnabled(can_undo)
        self.redo_action.setEnabled(can_redo)

    def _on_history_changed(self):
        """命令历史变化时更新 UI。"""
        self._update_actions_state()
        if self.document and (self.history.can_undo or self.history.can_redo):
            self.document.modified = True
        self._update_title()
        if self.document:
            self._thumb_timer.start()

    def _start_autosave(self):
        """根据配置启动自动保存。"""
        if self.autosaver:
            self.autosaver.stop()
        interval = self.config.get("autosave_interval", 300)
        self.autosaver = AutoSaver(self.document, interval, temp_dir=str(self._recovery_dir()))
        self.autosaver.start()
        self.autosave_timer.stop()

    def _autosave_tick(self):
        if not self.autosaver or self._saving or self.document is None or not self.document.modified:
            return
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton or QApplication.activeModalWidget():
            # 正按着鼠标拖动、框选，或者开着对话框：不打断，过一会儿再存
            QTimer.singleShot(2000, self._autosave_tick)
            return
        try:
            # 自动保存不换成等待光标：每隔几分钟光标闪一下反而打扰
            self._run_save(lambda hooks: self.autosaver.save_now(hooks), "正在自动保存…", wait_cursor=False)
        except Exception:
            logger.exception("自动保存失败")

    def _apply_autosave_settings(self):
        interval = self.config.get("autosave_interval", 300)
        if interval > 0:
            self.autosave_timer.start(interval * 1000)
        else:
            self.autosave_timer.stop()

    def _recovery_dir(self) -> Path:
        """自动保存的恢复文件放在单独的文件夹里，不和用户自己的文件混在一起。"""
        base = Path(self.config.get("temp_dir", os.path.expanduser("~")))
        d = base / ".pdf_editor_recovery"
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            import tempfile
            d = Path(tempfile.gettempdir()) / "pdf_editor_recovery"
            d.mkdir(parents=True, exist_ok=True)
        return d

    def _check_recovery(self):
        """启动时发现上次异常退出留下的恢复文件，询问是否恢复。"""
        temp_dir = self._recovery_dir()
        files = AutoSaver.list_recovery_files(temp_dir)
        if not files:
            return
        ret = QMessageBox.question(
            self, "恢复文档",
            "上次没有正常关闭，发现自动保存的内容。是否恢复？\n\n选“否”将删除这些自动保存文件。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ret != QMessageBox.StandardButton.Yes:
            for f in files:
                try:
                    f.unlink()
                except OSError:
                    pass
            return
        doc = AutoSaver.recover_last_session(temp_dir)
        if not doc:
            QMessageBox.warning(self, "恢复文档", "恢复失败，自动保存的文件可能已损坏。")
            return
        self._reset_document()
        self.document = doc
        self.history.clear()
        self.document.modified = True
        self._ensure_editors()
        self._start_autosave()
        self.canvas.set_document(self.document)
        self.thumbnails_widget.set_document(self.document, self.page_renderer)
        self.outline_panel.set_document(self.document, self.bookmark_manager)
        self._page_signature = self._current_page_signature()
        self._recovered_files = files
        self._update_title()
        self._update_actions_state()
        self._update_page_label()
        self.status.showMessage("已恢复上次未保存的内容，请用“另存为”保存", 8000)


class _DoubleClickFilter(QObject):
    """双击功能区按钮时调用回调（用于“双击格式刷连续刷”），并吞掉这次双击。"""

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._callback = callback

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseButtonDblClick:
            self._callback()
            return True
        return super().eventFilter(obj, event)
