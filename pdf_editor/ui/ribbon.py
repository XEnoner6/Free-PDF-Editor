"""
标签页式功能区（WPS / Office 那种“开始 / 插入 / 页面 / 视图”布局）。

只沿用这种交互习惯，界面、图标都是本项目自己的。
- 左上角“文件”按钮弹出文件菜单
- 每个标签页由若干“组”组成，组下方有组名
- 大按钮：图标在上、文字在下；小按钮：图标在左、文字在右，三个一列
- 双击标签可折叠 / 展开功能区（与 Office 一致）
"""

import re
from pathlib import Path
from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (
    QWidget, QTabWidget, QHBoxLayout, QVBoxLayout, QToolButton, QLabel,
    QFrame, QMenu, QSizePolicy,
)

ICON_DIR = Path(__file__).resolve().parent / "resources" / "icons"
_icon_cache: Dict[str, QIcon] = {}


def load_icon(name: Optional[str]) -> QIcon:
    """按文件名（不带扩展名）加载 resources/icons 下的图标，找不到返回空图标。"""
    if not name:
        return QIcon()
    if name not in _icon_cache:
        for ext in (".svg", ".png", ".ico"):
            p = ICON_DIR / f"{name}{ext}"
            if p.exists():
                _icon_cache[name] = QIcon(str(p))
                break
        else:
            _icon_cache[name] = QIcon()
    return _icon_cache[name]


RIBBON_STYLE = """
QTabWidget#Ribbon::pane { border: none; border-bottom: 1px solid #d6d6d6; background: #fafafa; top: -1px; }
QTabWidget#Ribbon > QTabBar::tab { background: transparent; color: #333; padding: 6px 16px; border: none;
    font-size: 13px; margin-right: 2px; }
QTabWidget#Ribbon > QTabBar::tab:selected { color: #1f5fbf; border-bottom: 2px solid #1f5fbf; font-weight: 600; }
QTabWidget#Ribbon > QTabBar::tab:hover:!selected { color: #1f5fbf; }
QWidget#RibbonPage { background: #fafafa; }
QToolButton[ribbon="large"] { border: 1px solid transparent; border-radius: 4px; padding: 2px 4px;
    font-size: 12px; color: #333; min-width: 46px; }
QToolButton[ribbon="small"] { border: 1px solid transparent; border-radius: 3px; padding: 1px 6px 1px 3px;
    font-size: 12px; color: #333; text-align: left; }
QToolButton[ribbon="quick"] { border: 1px solid transparent; border-radius: 3px; padding: 3px; }
QToolButton[ribbon]:hover { background: #e6eef9; border-color: #c5d6ee; }
QToolButton[ribbon]:pressed, QToolButton[ribbon]:checked { background: #d2e1f5; border-color: #9fbbe3; }
QToolButton[ribbon]:disabled { color: #aaa; }
QLabel#RibbonGroupTitle { color: #888; font-size: 11px; }
QFrame#RibbonSep { color: #e0e0e0; }
QToolButton#FileButton { background: #1f5fbf; color: white; border: none; padding: 5px 16px;
    font-size: 13px; font-weight: 600; border-radius: 0; }
QToolButton#FileButton:hover { background: #2a6fd6; }
QToolButton#FileButton::menu-indicator { image: none; }
"""


def _sync_button(btn: QToolButton, action: QAction):
    """QToolButton 只认 action 的 text；去掉菜单助记符 (&X) 和省略号显示更干净。"""
    text = action.text().replace("&&", "\0")
    text = re.sub(r"\(&\w\)", "", text).replace("&", "").replace("\0", "&").replace("...", "")
    btn.setText(text.strip())
    tip = action.toolTip() or text
    sc = action.shortcut().toString()
    btn.setToolTip(f"{tip}（{sc}）" if sc and sc not in tip else tip)


class RibbonGroup(QWidget):
    """功能区里的一个分组，下方显示组名。"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 2, 4, 0)
        outer.setSpacing(0)
        self._row = QHBoxLayout()
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(2)
        outer.addLayout(self._row, 1)
        label = QLabel(title)
        label.setObjectName("RibbonGroupTitle")
        label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        outer.addWidget(label)
        self._small_column: Optional[QVBoxLayout] = None
        self._small_count = 0

    def _make_button(self, action: QAction, icon: Optional[str], large: bool) -> QToolButton:
        btn = QToolButton(self)
        btn.setDefaultAction(action)
        if icon:
            action.setIcon(load_icon(icon))
        btn.setProperty("ribbon", "large" if large else "small")
        if large:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIconSize(QSize(26, 26))
            btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        else:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setIconSize(QSize(16, 16))
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setAutoRaise(True)
        _sync_button(btn, action)
        action.changed.connect(lambda b=btn, a=action: _sync_button(b, a))
        if action.menu() is not None:
            btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        return btn

    def add_large(self, action: QAction, icon: Optional[str] = None) -> QToolButton:
        self._small_column = None
        btn = self._make_button(action, icon, True)
        self._row.addWidget(btn)
        return btn

    def add_small(self, action: QAction, icon: Optional[str] = None) -> QToolButton:
        if self._small_column is None or self._small_count >= 3:
            self._small_column = QVBoxLayout()
            self._small_column.setSpacing(1)
            self._small_column.setContentsMargins(0, 0, 0, 0)
            self._row.addLayout(self._small_column)
            self._small_count = 0
        btn = self._make_button(action, icon, False)
        self._small_column.addWidget(btn)
        self._small_count += 1
        return btn

    def add_widget(self, widget: QWidget):
        self._small_column = None
        self._row.addWidget(widget)

    def finish(self):
        if self._small_column is not None and self._small_count < 3:
            self._small_column.addStretch(1)


class RibbonPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("RibbonPage")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(6, 4, 6, 2)
        self._layout.setSpacing(2)
        self._groups: List[RibbonGroup] = []
        self._stretch_added = False

    def add_group(self, title: str) -> RibbonGroup:
        if self._groups:
            sep = QFrame(self)
            sep.setObjectName("RibbonSep")
            sep.setFrameShape(QFrame.Shape.VLine)
            self._layout.addWidget(sep)
        g = RibbonGroup(title, self)
        self._groups.append(g)
        self._layout.addWidget(g)
        return g

    def finish(self):
        for g in self._groups:
            g.finish()
        if not self._stretch_added:
            self._layout.addStretch(1)
            self._stretch_added = True


class Ribbon(QTabWidget):
    """功能区主体。"""

    EXPANDED_HEIGHT = 112

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Ribbon")
        self.setDocumentMode(True)
        self.setStyleSheet(RIBBON_STYLE)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.EXPANDED_HEIGHT)
        self._collapsed = False
        self.file_menu = QMenu("文件", self)
        self.file_button = QToolButton(self)
        self.file_button.setObjectName("FileButton")
        self.file_button.setText("文件")
        self.file_button.setMenu(self.file_menu)
        self.file_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        # 左上角：“文件”按钮 + 快速访问栏（保存、撤销、重做……不管在哪个标签页都点得到）
        corner = QWidget(self)
        self._corner_layout = QHBoxLayout(corner)
        self._corner_layout.setContentsMargins(0, 0, 6, 0)
        self._corner_layout.setSpacing(1)
        self._corner_layout.addWidget(self.file_button)
        self._corner_layout.addSpacing(6)
        self.setCornerWidget(corner, Qt.Corner.TopLeftCorner)
        self.tabBar().tabBarDoubleClicked.connect(lambda _i: self.toggle_collapsed())
        self.tabBar().tabBarClicked.connect(self._on_tab_clicked)
        self._pages: Dict[str, RibbonPage] = {}

    def add_quick_action(self, action: QAction, icon: Optional[str] = None) -> QToolButton:
        """往左上角的快速访问栏加一个小图标按钮。"""
        btn = QToolButton(self)
        btn.setDefaultAction(action)
        if icon:
            action.setIcon(load_icon(icon))
        btn.setProperty("ribbon", "quick")
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        btn.setIconSize(QSize(16, 16))
        btn.setAutoRaise(True)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        _sync_button(btn, action)
        action.changed.connect(lambda b=btn, a=action: _sync_button(b, a))
        self._corner_layout.addWidget(btn)
        return btn

    def add_page(self, title: str) -> RibbonPage:
        page = RibbonPage(self)
        self._pages[title] = page
        self.addTab(page, title)
        return page

    def page(self, title: str) -> Optional[RibbonPage]:
        return self._pages.get(title)

    def finish(self):
        for p in self._pages.values():
            p.finish()

    def show_page(self, title: str):
        p = self._pages.get(title)
        if p is not None:
            self.setCurrentWidget(p)

    # 折叠 / 展开
    def toggle_collapsed(self):
        self._collapsed = not self._collapsed
        self.setFixedHeight(self.tabBar().sizeHint().height() + 2 if self._collapsed
                            else self.EXPANDED_HEIGHT)

    def _on_tab_clicked(self, _index: int):
        if self._collapsed:
            self.toggle_collapsed()
