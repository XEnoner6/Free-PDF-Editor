"""
“视图”标签里的阅读工具：单页 / 双页 / 连续阅读、全屏阅读、护眼模式、夜间模式。

主窗口在 _create_actions 里调用 create_reading_actions(self)；画布创建好之后调用
controller.apply_saved_settings() 恢复上次的阅读方式（保存在 config.json 里）。
护眼 / 夜间只改屏幕显示，保存的 PDF 不受影响。
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QKeySequence
from PyQt6.QtWidgets import QDockWidget, QLabel

logger = logging.getLogger(__name__)

CFG_COLUMNS = "view_page_columns"        # 1 单页 / 2 双页
CFG_CONTINUOUS = "view_continuous"       # 连续阅读
CFG_TINT = "view_page_tint"              # "" / "eye" / "night"


class ReadingViewController:
    def __init__(self, main_window):
        self.mw = main_window
        self._fs_state = None   # 进入全屏前的界面状态
        self._fs_hint = None

    # ── 配置 ──
    def _save(self, key, value):
        cfg = getattr(self.mw, "config", None)
        if cfg is None:
            return
        try:
            cfg.set(key, value)
            cfg.save()
        except Exception:
            logger.debug("保存阅读设置失败", exc_info=True)

    def apply_saved_settings(self):
        mw = self.mw
        cfg = getattr(mw, "config", None)
        get = (lambda k, d: cfg.get(k, d)) if cfg is not None else (lambda k, d: d)
        try:
            columns = 2 if int(get(CFG_COLUMNS, 1) or 1) >= 2 else 1
        except (TypeError, ValueError):
            columns = 1
        continuous = bool(get(CFG_CONTINUOUS, True))
        tint = get(CFG_TINT, "") or ""
        tint = tint if tint in ("eye", "night") else ""
        mw.canvas.set_page_layout(columns, continuous)
        mw.canvas.set_tint(tint)
        self._sync_actions()

    def _sync_actions(self):
        mw = self.mw
        c = mw.canvas
        mw.view_single_action.setChecked(c.page_columns == 1)
        mw.view_double_action.setChecked(c.page_columns == 2)
        mw.view_continuous_action.setChecked(c.continuous)
        mw.eye_care_action.setChecked(c.tint == "eye")
        mw.night_mode_action.setChecked(c.tint == "night")

    # ── 单页 / 双页 / 连续 ──
    def set_columns(self, columns: int):
        canvas = self.mw.canvas
        canvas.set_page_layout(columns=columns)
        # 切到双页后两页并排放不下时，自动缩到适合宽度（与 WPS 一样）
        if self.mw.document is not None and canvas._layout().content_w > canvas._view_w():
            canvas.fit_width()
            self.mw._update_zoom_display()
        self._save(CFG_COLUMNS, self.mw.canvas.page_columns)
        self._sync_actions()
        self.mw._update_page_label()

    def set_continuous(self, checked: bool):
        self.mw.canvas.set_page_layout(continuous=checked)
        self._save(CFG_CONTINUOUS, bool(checked))
        self._sync_actions()
        self.mw.status.showMessage(
            "连续阅读：页面上下连在一起滚动" if checked else
            "已关闭连续阅读：一次只显示当前页，滚轮或 PgUp / PgDn 翻页", 4000)

    # ── 护眼 / 夜间 ──
    def set_tint(self, mode: str, checked: bool):
        tint = mode if checked else ""
        self.mw.canvas.set_tint(tint)
        self._save(CFG_TINT, tint)
        self._sync_actions()

    # ── 全屏阅读 ──
    @property
    def is_fullscreen(self) -> bool:
        return self._fs_state is not None

    def toggle_fullscreen(self, checked: bool = None):
        if checked is None:
            checked = not self.is_fullscreen
        if checked:
            self.enter_fullscreen()
        else:
            self.exit_fullscreen()

    def enter_fullscreen(self):
        mw = self.mw
        if self._fs_state is not None:
            return
        docks = [d for d in mw.findChildren(QDockWidget) if d.isVisible()]
        self._fs_state = {
            "maximized": mw.isMaximized(),
            "ribbon": mw.ribbon.isVisible(),
            "status": mw.statusBar().isVisible(),
            "docks": docks,
            "zoom": mw.canvas.zoom_percent,
            "page": mw.canvas._current_page_index,
        }
        mw.ribbon.hide()
        mw.statusBar().hide()
        for d in docks:
            d.hide()
        mw.showFullScreen()
        mw.fullscreen_action.setChecked(True)
        mw.exit_fullscreen_action.setEnabled(True)
        mw.canvas.setFocus()
        # 等窗口铺满屏幕后再按新尺寸适合页面
        QTimer.singleShot(80, self._fit_after_resize)
        self._show_hint("全屏阅读：按 Esc 或 F11 退出")

    def _fit_after_resize(self):
        if self._fs_state is not None and self.mw.document is not None:
            self.mw.canvas.fit_page()

    def exit_fullscreen(self):
        mw = self.mw
        state = self._fs_state
        if state is None:
            mw.fullscreen_action.setChecked(False)
            return
        self._fs_state = None
        if self._fs_hint is not None:
            self._fs_hint.hide()
        mw.showNormal()
        if state["maximized"]:
            mw.showMaximized()
        mw.ribbon.setVisible(state["ribbon"])
        mw.statusBar().setVisible(state["status"])
        for d in state["docks"]:
            d.show()
        mw.fullscreen_action.setChecked(False)
        mw.exit_fullscreen_action.setEnabled(False)

        def restore_zoom():
            if mw.document is not None:
                page = mw.canvas._current_page_index
                mw.canvas.set_zoom_percent(state["zoom"])
                mw.canvas.go_to_page(page)
                mw._update_zoom_display()
        QTimer.singleShot(80, restore_zoom)

    def _show_hint(self, text: str):
        canvas = self.mw.canvas
        if self._fs_hint is None:
            self._fs_hint = QLabel(canvas)
            self._fs_hint.setStyleSheet(
                "QLabel{background:rgba(30,30,30,200);color:white;padding:8px 16px;"
                "border-radius:6px;font-size:14px;}")
            self._fs_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._fs_hint.setText(text)
        self._fs_hint.adjustSize()

        def place():
            if self._fs_hint is None:
                return
            self._fs_hint.move(max(0, (canvas.width() - self._fs_hint.width()) // 2), 24)
            self._fs_hint.raise_()
            self._fs_hint.show()
        QTimer.singleShot(120, place)
        QTimer.singleShot(2600, lambda: self._fs_hint is not None and self._fs_hint.hide())


def create_reading_actions(mw) -> ReadingViewController:
    """创建视图标签里的阅读动作，挂到主窗口上。"""
    ctl = ReadingViewController(mw)
    mw._reading_view = ctl

    group = QActionGroup(mw)
    group.setExclusive(True)
    mw.view_single_action = QAction("单页", mw, checkable=True)
    mw.view_single_action.setToolTip("单页：每行显示一页")
    mw.view_single_action.triggered.connect(lambda _c=False: ctl.set_columns(1))
    mw.view_double_action = QAction("双页", mw, checkable=True)
    mw.view_double_action.setToolTip("双页：两页左右并排显示，翻页一次翻两页")
    mw.view_double_action.triggered.connect(lambda _c=False: ctl.set_columns(2))
    group.addAction(mw.view_single_action)
    group.addAction(mw.view_double_action)
    mw.view_single_action.setChecked(True)
    mw._view_columns_group = group

    mw.view_continuous_action = QAction("连续阅读", mw, checkable=True)
    mw.view_continuous_action.setChecked(True)
    mw.view_continuous_action.setToolTip("连续阅读：页面上下连在一起滚动；关闭后一次只显示当前页，滚轮翻页")
    mw.view_continuous_action.triggered.connect(ctl.set_continuous)

    mw.fullscreen_action = QAction("全屏阅读", mw, checkable=True)
    mw.fullscreen_action.setShortcut(QKeySequence("F11"))
    mw.fullscreen_action.setToolTip("全屏阅读（F11）：隐藏功能区和侧边栏，页面铺满屏幕，按 Esc 退出")
    mw.fullscreen_action.triggered.connect(ctl.toggle_fullscreen)

    # 只在全屏时启用，平时 Esc 仍由画布处理（退出工具模式）
    mw.exit_fullscreen_action = QAction("退出全屏", mw)
    mw.exit_fullscreen_action.setShortcut(QKeySequence(Qt.Key.Key_Escape))
    mw.exit_fullscreen_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
    mw.exit_fullscreen_action.setEnabled(False)
    mw.exit_fullscreen_action.triggered.connect(lambda _c=False: ctl.exit_fullscreen())

    mw.eye_care_action = QAction("护眼模式", mw, checkable=True)
    mw.eye_care_action.setToolTip("护眼模式：页面显示成柔和的暖色纸张，只影响屏幕显示，不改文件")
    mw.eye_care_action.triggered.connect(lambda checked: ctl.set_tint("eye", checked))

    mw.night_mode_action = QAction("夜间模式", mw, checkable=True)
    mw.night_mode_action.setToolTip("夜间模式：深色背景、浅色文字，只影响屏幕显示，不改文件")
    mw.night_mode_action.triggered.connect(lambda checked: ctl.set_tint("night", checked))
    return ctl
