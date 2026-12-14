"""
test_main_window.py - 主窗口 GUI 测试。
需要 pytest-qt 和 PyQt6 环境，若无则跳过。
"""

import sys
import os
import pytest

# 尝试导入 PyQt6 和 pytest-qt
try:
    from PyQt6.QtWidgets import QApplication, QMenuBar, QMessageBox
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    HAS_PYQT = True
except ImportError:
    HAS_PYQT = False

if HAS_PYQT:
    from pdf_editor.ui.main_window import MainWindow
    from pdf_editor.utils.config import AppConfig

pytestmark = pytest.mark.skipif(not HAS_PYQT, reason="需要 PyQt6 和 pytest-qt 环境")


@pytest.fixture
def qapp():
    """确保 QApplication 存在。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    yield app
    # 不调用 app.quit()，以免影响其他测试


@pytest.fixture
def config():
    """提供一份应用配置（不加载文件，使用默认值）。"""
    cfg = AppConfig()
    # 不加载文件，避免 side effect
    cfg._loaded = True
    return cfg


@pytest.fixture
def main_window(qapp, config, monkeypatch):
    """创建主窗口并显示（需 show 以正确初始化某些功能）。"""
    # 文档改过时关闭会弹出模态的“是否保存”对话框，测试里没人点会一直卡住；按“不保存”处理
    monkeypatch.setattr(MainWindow, "_maybe_save", lambda self: True)
    win = MainWindow(config)
    win.show()
    yield win
    win.close()


class TestMainWindowCreation:
    def test_window_title_initial(self, main_window):
        """初始窗口标题应为 'PDF 编辑器'。"""
        assert main_window.windowTitle() == "PDF 编辑器"

    def test_menus_created(self, main_window):
        """检查菜单栏是否包含预期的顶级菜单。"""
        menubar = main_window.menuBar()
        actions = menubar.actions()
        menu_names = [a.text().replace("&", "") for a in actions]
        expected = ["文件", "编辑", "视图", "插入", "工具", "帮助"]
        for e in expected:
            assert any(e in name for name in menu_names)

    def test_toolbar_exists(self, main_window):
        """主工具栏应被创建并可见。"""
        toolbar = main_window.main_toolbar
        assert toolbar is not None
        assert toolbar.isVisible()

    def test_statusbar_exists(self, main_window):
        """状态栏存在并显示就绪消息。"""
        assert main_window.status.currentMessage() == "就绪"

    def test_dock_widgets_exist(self, main_window):
        """属性面板和缩略图面板应已创建。"""
        assert main_window.property_dock is not None
        assert main_window.thumbnails_dock is not None

    def test_central_widget_is_canvas(self, main_window):
        """中央控件应是 CanvasWidget。"""
        from pdf_editor.ui.canvas_widget import CanvasWidget
        assert isinstance(main_window.centralWidget(), CanvasWidget)


class TestMenuActionsDisabledState:
    """测试在没有文档的情况下，动作是否禁用。"""
    def test_save_action_disabled(self, main_window):
        assert not main_window.save_action.isEnabled()

    def test_undo_redo_disabled(self, main_window):
        assert not main_window.undo_action.isEnabled()
        assert not main_window.redo_action.isEnabled()

    def test_insert_actions_disabled(self, main_window):
        assert not main_window.insert_text_action.isEnabled()
        assert not main_window.insert_image_action.isEnabled()
        assert not main_window.insert_formula_action.isEnabled()
        assert not main_window.insert_watermark_action.isEnabled()
        assert not main_window.insert_header_footer_action.isEnabled()
        assert not main_window.insert_link_action.isEnabled()

    def test_print_action_disabled(self, main_window):
        assert not main_window.print_action.isEnabled()

    def test_find_action_disabled(self, main_window):
        assert not main_window.find_action.isEnabled()


class TestNewDocument:
    def test_new_document_enables_actions(self, main_window, qapp):
        """新建文档后，一些动作应该变为可用。"""
        QTest.mouseClick(main_window, Qt.MouseButton.LeftButton)  # 确保窗口激活
        main_window._file_new()
        # 等待事件循环处理完毕（如果使用了 QTimer.singleShot 等方式）
        QApplication.processEvents()

        assert main_window.save_action.isEnabled()
        assert main_window.print_action.isEnabled()
        assert main_window.insert_text_action.isEnabled()
        # 新建文档后，撤销/重做可能仍不可用，因为尚未进行编辑
        assert not main_window.undo_action.isEnabled()

    def test_new_document_updates_title(self, main_window):
        main_window._file_new()
        QApplication.processEvents()
        assert "未命名" in main_window.windowTitle()

    def test_close_document_clears_state(self, main_window):
        main_window._file_new()
        main_window._file_close()
        QApplication.processEvents()
        assert main_window.document is None
        assert not main_window.save_action.isEnabled()


class TestOpenDocument:
    def test_open_invalid_pdf_shows_error(self, main_window, monkeypatch, tmp_path):
        """模拟打开不存在的文件应弹出错误消息。"""
        # 模拟 QMessageBox.critical 被调用
        called = False
        def mock_critical(*args, **kwargs):
            nonlocal called
            called = True
        monkeypatch.setattr(QMessageBox, "critical", mock_critical)
        # 找不到文件时弹的是 warning
        monkeypatch.setattr(QMessageBox, "warning", mock_critical)

        main_window.open_document(str(tmp_path / "nonexistent.pdf"))
        QApplication.processEvents()
        assert called

    def test_open_valid_pdf(self, main_window, loaded_document, tmp_path):
        """打开一个有效 PDF 文件应加载文档并更新界面。"""
        # 保存 loaded_document 为临时文件
        path = tmp_path / "valid.pdf"
        loaded_document.save(path)
        main_window.open_document(str(path))
        QApplication.processEvents()

        assert main_window.document is not None
        assert main_window.document.page_count == 1
        # 标题应包含文件名
        assert path.name in main_window.windowTitle()


class TestUndoRedo:
    def test_undo_redo_state_after_edit(self, main_window):
        """进行编辑操作后，撤销/重做状态应更新。"""
        main_window._file_new()
        QApplication.processEvents()
        # 假设画布支持通过 text editor 添加文本，我们直接操作核心模拟编辑
        # 调用文本编辑添加一个项目
        from pdf_editor.core.content_items import TextItem
        from pdf_editor.utils.geometry import Rect
        page = main_window.document.pages[0]
        main_window.text_editor.add_text(page, "Test", Rect(10,10,50,20))
        QApplication.processEvents()

        # 撤销应可用
        assert main_window.undo_action.isEnabled()
        # 执行撤销
        main_window._edit_undo()
        QApplication.processEvents()
        # 重做应可用
        assert main_window.redo_action.isEnabled()
        # 重做
        main_window._edit_redo()
        QApplication.processEvents()
        # 再次撤销
        main_window._edit_undo()
        QApplication.processEvents()
        # 重做
        main_window._edit_redo()
        QApplication.processEvents()


class TestViewZoom:
    def test_zoom_actions(self, main_window):
        """测试缩放动作不崩溃（需要文档和画布）。"""
        main_window._file_new()
        QApplication.processEvents()
        initial_zoom = main_window.canvas._zoom

        main_window._view_zoom_in()
        QApplication.processEvents()
        assert main_window.canvas._zoom > initial_zoom

        main_window._view_zoom_out()
        QApplication.processEvents()
        # 可能比初始还小一点点，由于浮点运算
        assert main_window.canvas._zoom < initial_zoom * 1.25  # 大致

        main_window._view_actual_size()
        QApplication.processEvents()
        assert main_window.canvas._zoom == 1.0


class TestHelpAbout:
    def test_about_shows_message(self, main_window, monkeypatch):
        """点击关于应弹出关于对话框。"""
        called = False
        def mock_about(*args, **kwargs):
            nonlocal called
            called = True
        monkeypatch.setattr(QMessageBox, "about", mock_about)
        main_window._help_about()
        QApplication.processEvents()
        assert called