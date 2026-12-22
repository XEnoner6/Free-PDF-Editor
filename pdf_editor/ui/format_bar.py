"""
文字格式：“开始”页签上的“字体”“段落”两组，以及选中文字时浮在旁边的小工具栏。

用法和常见办公软件一样：
- 选中一段或几段文字（或正在输入时），改字体、字号、加粗、颜色、对齐……立刻生效；
- 没选中文字时改的是“接下来新建的文本框”用的格式；
- 好几段一起改只算一步，撤销一次全部还原。

两处界面共用同一组动作（QAction），状态始终一致。
"""

from typing import List, Optional, Tuple

from PyQt6.QtCore import Qt, QObject, QPoint, QRectF, QSize, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction, QActionGroup, QColor, QFont, QFontDatabase, QIcon, QPainter, QPen, QPixmap,
)
from PyQt6.QtWidgets import (
    QApplication, QColorDialog, QComboBox, QFrame, QGridLayout, QHBoxLayout, QMenu, QToolButton,
    QVBoxLayout, QWidget, QWidgetAction,
)

from ..core.content_items import TextAlignment

# 字号下拉里的常用字号
FONT_SIZES = [5, 5.5, 6.5, 7.5, 8, 9, 10, 10.5, 11, 12, 14, 16, 18, 20, 22, 24, 26, 28, 36, 48, 72]
# 排在字体下拉最前面的常用字体（界面上的名字, 系统里的名字）
COMMON_FONTS: List[Tuple[str, str]] = [
    ("宋体", "SimSun"), ("黑体", "SimHei"), ("微软雅黑", "Microsoft YaHei"), ("楷体", "KaiTi"),
    ("仿宋", "FangSong"), ("等线", "DengXian"),
    ("Arial", "Arial"), ("Times New Roman", "Times New Roman"), ("Calibri", "Calibri"),
    ("Courier New", "Courier New"), ("Georgia", "Georgia"), ("Verdana", "Verdana"),
    ("Tahoma", "Tahoma"), ("Consolas", "Consolas"),
]
_DISPLAY_NAME = {real.lower(): shown for shown, real in COMMON_FONTS}
# 行距：字号的倍数（和属性面板里的“行间距”是同一个数），1.2 是默认值
LINE_SPACINGS = [1.0, 1.2, 1.5, 1.8, 2.0, 2.5, 3.0]
DEFAULT_LINE_SPACING = 1.2
# 颜色面板：第一行深色，第二行常用标准色
PALETTE = [
    "#000000", "#404040", "#7f7f7f", "#bfbfbf", "#ffffff", "#1f3864", "#1f5fbf", "#2e75b6", "#548235", "#7030a0",
    "#c00000", "#ff0000", "#ffc000", "#ffff00", "#92d050", "#00b050", "#00b0f0", "#0070c0", "#002060", "#ff66cc",
]

BAR_STYLE = """
QToolButton[fmt="1"] { border: 1px solid transparent; border-radius: 3px; padding: 1px; color: #333;
    min-width: 22px; min-height: 22px; font-size: 13px; }
QToolButton[fmt="1"]:hover { background: #e6eef9; border-color: #c5d6ee; }
QToolButton[fmt="1"]:pressed, QToolButton[fmt="1"]:checked { background: #d2e1f5; border-color: #9fbbe3; }
QToolButton[fmt="1"]:disabled { color: #aaa; }
QToolButton[fmt="1"]::menu-button { border: none; width: 12px; }
QComboBox[fmt="1"] { border: 1px solid #c8c8c8; border-radius: 3px; padding: 1px 4px; background: white;
    min-height: 20px; font-size: 12px; }
QComboBox[fmt="1"]:hover, QComboBox[fmt="1"]:focus { border-color: #1f5fbf; }
QComboBox[fmt="1"]:disabled { color: #aaa; background: #f3f3f3; }
QFrame#MiniToolbar { background: #ffffff; border: 1px solid #c5c5c5; border-radius: 5px; }
"""


def display_font_name(name: str) -> str:
    """字体名在界面上怎么显示（SimSun → 宋体）。"""
    return _DISPLAY_NAME.get((name or "").strip().lower(), name or "")


def _pixmap(size: int = 16) -> Tuple[QPixmap, QPainter]:
    app = QApplication.instance()
    dpr = app.devicePixelRatio() if app is not None else 1.0
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    return pm, p


def align_icon(kind: str) -> QIcon:
    """对齐按钮的图标：几条横线，按对齐方式排。"""
    pm, p = _pixmap()
    p.setPen(QPen(QColor("#444"), 1.4))
    widths = [12, 8, 12, 6] if kind != "justify" else [12, 12, 12, 12]
    for i, w in enumerate(widths):
        y = 3.5 + i * 3.2
        if kind == "center":
            x = 2 + (12 - w) / 2
        elif kind == "right":
            x = 2 + (12 - w)
        else:
            x = 2
        p.drawLine(QPoint(int(x), int(y)), QPoint(int(x + w), int(y)))
    p.end()
    return QIcon(pm)


def spacing_icon() -> QIcon:
    pm, p = _pixmap()
    p.setPen(QPen(QColor("#444"), 1.3))
    for i in range(4):
        y = int(3 + i * 3.4)
        p.drawLine(QPoint(7, y), QPoint(14, y))
    p.setPen(QPen(QColor("#1f5fbf"), 1.3))
    p.drawLine(QPoint(3, 3), QPoint(3, 13))
    p.drawLine(QPoint(3, 3), QPoint(1, 5))
    p.drawLine(QPoint(3, 3), QPoint(5, 5))
    p.drawLine(QPoint(3, 13), QPoint(1, 11))
    p.drawLine(QPoint(3, 13), QPoint(5, 11))
    p.end()
    return QIcon(pm)


def color_icon(rgb: Tuple[float, float, float]) -> QIcon:
    """字体颜色按钮：字母 A 下面一条当前颜色的色带。"""
    pm, p = _pixmap()
    font = QFont("Arial")
    font.setPixelSize(12)
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor("#333"))
    p.drawText(QRectF(0, -1, 16, 12), Qt.AlignmentFlag.AlignCenter, "A")
    p.setPen(QPen(QColor("#999"), 0.5))
    p.setBrush(QColor.fromRgbF(*[max(0.0, min(1.0, float(c))) for c in rgb[:3]]))
    p.drawRect(QRectF(1.5, 11.5, 13, 3.5))
    p.end()
    return QIcon(pm)


class TextFormatController(QObject):
    """格式动作和画布之间的桥：动作被点了 → 改画布上的文字；选中的文字变了 → 更新动作状态。"""

    state_changed = pyqtSignal()

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self._updating = False
        self._color: Tuple[float, float, float] = (0.75, 0.0, 0.0)   # 颜色按钮上次用的颜色
        self._font_combos: List[QComboBox] = []
        self._size_combos: List[QComboBox] = []
        self._color_buttons: List[QToolButton] = []
        self._enabled = False

        def toggle(text, tip, prop, label):
            act = QAction(text, self)
            act.setCheckable(True)
            act.setToolTip(tip)
            act.triggered.connect(lambda checked, p=prop, d=label: self._apply(d, **{p: bool(checked)}))
            return act

        self.bold_action = toggle("B", "加粗（Ctrl+B）", "bold", "加粗")
        self.italic_action = toggle("I", "倾斜（Ctrl+I）", "italic", "倾斜")
        self.underline_action = toggle("U", "下划线（Ctrl+U）", "underline", "下划线")
        self.strike_action = toggle("S", "删除线", "strikethrough", "删除线")

        self.grow_action = QAction("A+", self)
        self.grow_action.setToolTip("增大字号")
        self.grow_action.triggered.connect(lambda: self._step_size(+1))
        self.shrink_action = QAction("A-", self)
        self.shrink_action.setToolTip("减小字号")
        self.shrink_action.triggered.connect(lambda: self._step_size(-1))

        self._align_group = QActionGroup(self)
        self._align_group.setExclusive(True)
        self.align_actions = {}
        for kind, tip, value in (("left", "左对齐", TextAlignment.LEFT), ("center", "居中", TextAlignment.CENTER),
                                 ("right", "右对齐", TextAlignment.RIGHT),
                                 ("justify", "两端对齐", TextAlignment.JUSTIFY)):
            act = QAction(align_icon(kind), tip, self)
            act.setCheckable(True)
            act.setToolTip(tip)
            act.triggered.connect(lambda _c, v=value, t=tip: self._apply(t, alignment=v))
            self._align_group.addAction(act)
            self.align_actions[value] = act

        self.spacing_menu = QMenu()
        self._spacing_group = QActionGroup(self)
        self._spacing_group.setExclusive(True)
        self.spacing_actions = {}
        for value in LINE_SPACINGS:
            act = self.spacing_menu.addAction(
                f"{value:g} 倍" + ("（默认）" if abs(value - DEFAULT_LINE_SPACING) < 0.01 else ""))
            act.setCheckable(True)
            act.triggered.connect(lambda _c, v=value: self._apply("行距", line_spacing=float(v)))
            self._spacing_group.addAction(act)
            self.spacing_actions[value] = act
        self.spacing_action = QAction(spacing_icon(), "行距", self)
        self.spacing_action.setToolTip("行距（多行文字每行之间的距离，字号的倍数）")
        self.spacing_action.setMenu(self.spacing_menu)

        self.color_menu = self._build_color_menu()

        canvas.selection_changed.connect(self.refresh)
        self.refresh()

    # ------------------------------------------------------------------
    def actions(self) -> List[QAction]:
        return [self.bold_action, self.italic_action, self.underline_action, self.strike_action,
                self.grow_action, self.shrink_action, self.spacing_action, *self.align_actions.values()]

    def set_enabled(self, enabled: bool) -> None:
        """没有打开文档时整条格式栏变灰。"""
        self._enabled = bool(enabled)
        for act in self.actions():
            act.setEnabled(self._enabled)
        for w in (*self._font_combos, *self._size_combos, *self._color_buttons):
            w.setEnabled(self._enabled)
        self.refresh()

    def _apply(self, description: str, **props) -> None:
        if self._updating:
            return
        self.canvas.apply_text_format(description, **props)
        self.refresh()
        self._return_focus()

    def _return_focus(self) -> None:
        """改完格式把键盘还给页面（正在输入就还给输入框），可以接着打字、按快捷键。"""
        editor = getattr(self.canvas, "_inline_editor", None)
        (editor if editor is not None else self.canvas).setFocus()

    def _step_size(self, direction: int) -> None:
        current = float(self.canvas.text_format_state().get("font_size") or 12.0)
        if direction > 0:
            bigger = [s for s in FONT_SIZES if s > current + 0.01]
            new = bigger[0] if bigger else min(current + 10, 999)
        else:
            smaller = [s for s in FONT_SIZES if s < current - 0.01]
            new = smaller[-1] if smaller else max(current - 1, 1)
        self._apply("字号", font_size=float(new))

    # ------------------------------------------------------------------
    # 界面上的状态
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        """按当前选中的文字（或新文本框的默认格式）更新按钮、下拉框。"""
        state = self.canvas.text_format_state()
        self._updating = True
        try:
            self.bold_action.setChecked(bool(state["bold"]))
            self.italic_action.setChecked(bool(state["italic"]))
            self.underline_action.setChecked(bool(state["underline"]))
            self.strike_action.setChecked(bool(state["strikethrough"]))
            act = self.align_actions.get(state["alignment"])
            if act is not None:
                act.setChecked(True)
            spacing = float(state["line_spacing"] or 1.2)
            for value, act in self.spacing_actions.items():
                act.setChecked(abs(value - spacing) < 0.01)
            name = display_font_name(state["font_name"])
            for combo in self._font_combos:
                if not combo.hasFocus() and combo.currentText() != name:
                    combo.setCurrentText(name)
                    combo.lineEdit().setCursorPosition(0)       # 名字太长时显示开头，而不是结尾
                    combo.setToolTip(f"字体：{name}" if name else "字体")
            size_text = f"{float(state['font_size']):g}"
            for combo in self._size_combos:
                if not combo.hasFocus() and combo.currentText() != size_text:
                    combo.setCurrentText(size_text)
        finally:
            self._updating = False
        self.state_changed.emit()

    # ------------------------------------------------------------------
    # 控件
    # ------------------------------------------------------------------
    def tool_button(self, action: QAction, parent: QWidget) -> QToolButton:
        btn = QToolButton(parent)
        btn.setDefaultAction(action)
        btn.setProperty("fmt", "1")
        btn.setAutoRaise(True)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)      # 点按钮不抢走输入焦点，正在打字不会被打断
        btn.setIconSize(QSize(16, 16))
        font = btn.font()
        if action is self.bold_action:
            font.setBold(True)
        elif action is self.italic_action:
            font.setItalic(True)
        elif action is self.underline_action:
            font.setUnderline(True)
        elif action is self.strike_action:
            font.setStrikeOut(True)
        btn.setFont(font)
        if action.menu() is not None:
            btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        return btn

    def font_combo(self, parent: QWidget, width: int = 132) -> QComboBox:
        combo = _LazyFontCombo(parent)
        combo.setProperty("fmt", "1")
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        combo.setFixedWidth(width)
        combo.setToolTip("字体")
        combo.addItems([shown for shown, _real in COMMON_FONTS])
        combo.setMaxVisibleItems(18)
        combo.activated.connect(lambda _i, c=combo: self._font_chosen(c))
        combo.lineEdit().returnPressed.connect(lambda c=combo: self._font_chosen(c))
        self._font_combos.append(combo)
        combo.setEnabled(self._enabled)
        return combo

    def size_combo(self, parent: QWidget, width: int = 54) -> QComboBox:
        combo = QComboBox(parent)
        combo.setProperty("fmt", "1")
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        combo.setFixedWidth(width)
        combo.setToolTip("字号")
        combo.addItems([f"{s:g}" for s in FONT_SIZES])
        combo.setMaxVisibleItems(21)
        combo.activated.connect(lambda _i, c=combo: self._size_chosen(c))
        combo.lineEdit().returnPressed.connect(lambda c=combo: self._size_chosen(c))
        self._size_combos.append(combo)
        combo.setEnabled(self._enabled)
        return combo

    def color_button(self, parent: QWidget) -> QToolButton:
        """字体颜色：点按钮用上次的颜色，点旁边的小箭头挑别的颜色。"""
        btn = QToolButton(parent)
        btn.setProperty("fmt", "1")
        btn.setAutoRaise(True)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setIconSize(QSize(16, 16))
        btn.setIcon(color_icon(self._color))
        btn.setToolTip("字体颜色")
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        btn.setMenu(self.color_menu)
        btn.clicked.connect(lambda: self._apply("字体颜色", font_color=tuple(self._color)))
        self._color_buttons.append(btn)
        btn.setEnabled(self._enabled)
        return btn

    def _font_chosen(self, combo: QComboBox) -> None:
        if self._updating:
            return
        name = combo.currentText().strip()
        if name:
            self._apply("字体", font_name=name)

    def _size_chosen(self, combo: QComboBox) -> None:
        if self._updating:
            return
        try:
            size = float(combo.currentText().strip().replace("，", ".").replace(",", "."))
        except ValueError:
            self.refresh()          # 输入的不是数字：改回原来的字号
            return
        self._apply("字号", font_size=max(1.0, min(size, 999.0)))

    def _build_color_menu(self) -> QMenu:
        menu = QMenu()
        grid_host = QWidget(menu)
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(8, 8, 8, 4)
        grid.setSpacing(3)
        for i, hex_color in enumerate(PALETTE):
            swatch = QToolButton(grid_host)
            swatch.setFixedSize(20, 20)
            swatch.setToolTip(hex_color)
            swatch.setStyleSheet(
                f"QToolButton{{background:{hex_color};border:1px solid #b5b5b5;}}"
                "QToolButton:hover{border:2px solid #1f5fbf;}")
            swatch.clicked.connect(lambda _c, h=hex_color, m=menu: (m.close(), self._pick_color(QColor(h))))
            grid.addWidget(swatch, i // 10, i % 10)
        host_action = QWidgetAction(menu)
        host_action.setDefaultWidget(grid_host)
        menu.addAction(host_action)
        menu.addSeparator()
        more = menu.addAction("其他颜色…")
        more.triggered.connect(self._more_colors)
        return menu

    def _more_colors(self) -> None:
        color = QColorDialog.getColor(QColor.fromRgbF(*self._color), self.canvas, "选择字体颜色")
        if color.isValid():
            self._pick_color(color)

    def _pick_color(self, color: QColor) -> None:
        self._color = (color.redF(), color.greenF(), color.blueF())
        icon = color_icon(self._color)
        for btn in self._color_buttons:
            btn.setIcon(icon)
        self._apply("字体颜色", font_color=tuple(self._color))

    # ------------------------------------------------------------------
    # “开始”页签上的两组
    # ------------------------------------------------------------------
    def build_font_group(self, parent: Optional[QWidget] = None) -> QWidget:
        host = QWidget(parent)
        host.setStyleSheet(BAR_STYLE)
        box = QVBoxLayout(host)
        box.setContentsMargins(2, 6, 2, 4)
        box.setSpacing(5)
        row1 = QHBoxLayout()
        row1.setSpacing(3)
        row1.addWidget(self.font_combo(host))
        row1.addWidget(self.size_combo(host))
        row1.addWidget(self.tool_button(self.grow_action, host))
        row1.addWidget(self.tool_button(self.shrink_action, host))
        row1.addStretch(1)
        row2 = QHBoxLayout()
        row2.setSpacing(2)
        for act in (self.bold_action, self.italic_action, self.underline_action, self.strike_action):
            row2.addWidget(self.tool_button(act, host))
        row2.addSpacing(6)
        row2.addWidget(self.color_button(host))
        row2.addStretch(1)
        box.addLayout(row1)
        box.addLayout(row2)
        box.addStretch(1)
        return host

    def build_paragraph_group(self, parent: Optional[QWidget] = None) -> QWidget:
        host = QWidget(parent)
        host.setStyleSheet(BAR_STYLE)
        box = QVBoxLayout(host)
        box.setContentsMargins(2, 6, 2, 4)
        box.setSpacing(5)
        row1 = QHBoxLayout()
        row1.setSpacing(2)
        for value in (TextAlignment.LEFT, TextAlignment.CENTER, TextAlignment.RIGHT, TextAlignment.JUSTIFY):
            row1.addWidget(self.tool_button(self.align_actions[value], host))
        row1.addStretch(1)
        row2 = QHBoxLayout()
        row2.setSpacing(2)
        row2.addWidget(self.tool_button(self.spacing_action, host))
        row2.addStretch(1)
        box.addLayout(row1)
        box.addLayout(row2)
        box.addStretch(1)
        return host


class _LazyFontCombo(QComboBox):
    """字体下拉框：常用字体先列出来，系统里其余的字体等第一次拉开时再加进去（启动更快）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._filled = False

    def showPopup(self):
        if not self._filled:
            self._filled = True
            text = self.currentText()
            known = {self.itemText(i).lower() for i in range(self.count())}
            known.update(real.lower() for _shown, real in COMMON_FONTS)
            others = sorted({f for f in QFontDatabase.families() if not f.startswith("@")},
                            key=lambda s: s.lower())
            others = [f for f in others if f.lower() not in known]
            if others:
                self.insertSeparator(self.count())
                self.addItems(others)
            self.setCurrentText(text)
        super().showPopup()


class MiniToolbar(QFrame):
    """浮动小工具栏：选中文字后出现在它上方，放着最常用的几个格式按钮，不用把鼠标移到最上面去。"""

    def __init__(self, controller: TextFormatController, canvas):
        super().__init__(canvas)
        self.setObjectName("MiniToolbar")
        self.setStyleSheet(BAR_STYLE)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._controller = controller
        self._canvas = canvas
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 3, 5, 3)
        row.setSpacing(2)
        row.addWidget(controller.size_combo(self, 50))
        for act in (controller.grow_action, controller.shrink_action):
            row.addWidget(controller.tool_button(act, self))
        row.addSpacing(4)
        for act in (controller.bold_action, controller.italic_action, controller.underline_action,
                    controller.strike_action):
            row.addWidget(controller.tool_button(act, self))
        row.addWidget(controller.color_button(self))
        row.addSpacing(4)
        for value in (TextAlignment.LEFT, TextAlignment.CENTER, TextAlignment.RIGHT):
            row.addWidget(controller.tool_button(controller.align_actions[value], self))
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.hide()
        # 选中后稍等一下再出现：拖动、双击进入编辑时不会闪一下
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.setInterval(220)
        self._show_timer.timeout.connect(self._show_now)
        self._anchor = None
        self._gap = 12.0

    def schedule(self, anchor: Optional[QRectF], gap: float = 12.0) -> None:
        """anchor：选中文字在画布里的位置；None 表示收起。gap：和文字上边留多少空（让开手柄）。"""
        self._anchor = anchor
        self._gap = float(gap)
        if anchor is None:
            self._show_timer.stop()
            self.hide()
        elif self.isVisible():
            self._place()
        else:
            self._show_timer.start()

    def dismiss(self) -> None:
        self._show_timer.stop()
        self._anchor = None
        self.hide()

    def _show_now(self) -> None:
        if self._anchor is None or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return
        self._place()
        self.show()
        self.raise_()

    def _place(self) -> None:
        a = self._anchor
        if a is None:
            return
        self.adjustSize()
        w, h = self.width(), self.height()
        x = int(a.left())
        y = int(a.top() - self._gap) - h    # 让开选择框上面的移动、旋转手柄
        if y < 4:
            y = int(a.bottom()) + 14        # 上面放不下就放到下面
        x = max(4, min(x, self._canvas.width() - w - 20))
        y = max(4, min(y, self._canvas.height() - h - 20))
        self.move(x, y)


__all__ = ["TextFormatController", "MiniToolbar", "display_font_name", "FONT_SIZES", "COMMON_FONTS"]
