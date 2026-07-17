"""
主工具栏：提供编辑模式切换与常用工具按钮。
支持发射信号通知主窗口，以便同步画布状态。
"""

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtGui import QAction, QActionGroup, QIcon
from PyQt6.QtWidgets import QToolBar, QMenu


class ToolBar(QToolBar):
    """包含模式切换、图形工具选择以及常用操作的工具栏。"""

    # 当工具模式发生改变时发射，参数为模式名（例如 'select', 'text', 'image', ...）
    tool_mode_changed = pyqtSignal(str)

    def __init__(self, title: str, parent=None):
        super().__init__(title, parent)
        self.setObjectName("MainToolBar")
        self.setMovable(False)

        # 创建动作组，确保模式选择互斥
        self._action_group = QActionGroup(self)
        self._action_group.setExclusive(True)

        # 创建各工具动作
        self.select_action = self._create_mode_action(
            "选择", "select", checkable=True, checked=True
        )
        self.text_action = self._create_mode_action(
            "文本", "text", checkable=True
        )
        self.image_action = self._create_mode_action(
            "图片", "image", checkable=True
        )
        self.formula_action = self._create_mode_action(
            "公式", "formula", checkable=True
        )
        self.link_action = self._create_mode_action(
            "链接", "link", checkable=True
        )
        self.measure_action = self._create_mode_action(
            "测量", "measure", checkable=True
        )

        # 形状子菜单（或按钮组）
        self.shape_menu = QMenu("形状", self)
        self.shape_actions = {}
        for shape_name, mode_id in [
            ("矩形", "shape_rect"),
            ("椭圆", "shape_ellipse"),
            ("直线", "shape_line"),
            ("多边形", "shape_polygon"),
            ("曲线", "shape_curve"),
        ]:
            act = QAction(shape_name, self, checkable=True)
            act.setData(mode_id)
            self.shape_actions[mode_id] = act
            self.shape_menu.addAction(act)
            self._action_group.addAction(act)
        self.shape_button = self.addAction(QIcon(), "形状")
        self.shape_button.setMenu(self.shape_menu)
        self._action_group.addAction(self.shape_button)  # 实际上按钮不是 checkable，但为了风格一致

        # 添加所有模式动作到工具栏
        self.addAction(self.select_action)
        self.addAction(self.text_action)
        self.addAction(self.image_action)
        self.addAction(self.formula_action)
        self.addAction(self.link_action)
        self.addAction(self.measure_action)
        self.addSeparator()
        # 形状按钮已经在上面添加

        # 连接动作触发信号
        for act in [self.select_action, self.text_action, self.image_action,
                    self.formula_action, self.link_action, self.measure_action]:
            act.triggered.connect(self._on_action_triggered)

        # 连接形状菜单中的动作
        for act in self.shape_actions.values():
            act.triggered.connect(lambda checked, a=act: self._on_shape_action(a))

        # 默认模式
        self.current_mode = "select"

    def _create_mode_action(self, text: str, mode: str, checkable: bool = False,
                            checked: bool = False) -> QAction:
        action = QAction(text, self)
        action.setCheckable(checkable)
        if checkable:
            if checked:
                action.setChecked(True)
            self._action_group.addAction(action)
        action.setData(mode)
        return action

    def _on_action_triggered(self):
        """当模式动作被点击时调用。"""
        act = self.sender()
        if not isinstance(act, QAction) or act.data() is None:
            return
        mode = act.data()
        # 确保按钮处于选中状态（互斥由 QActionGroup 管理）
        self.current_mode = mode
        self.tool_mode_changed.emit(mode)

    def _on_shape_action(self, action: QAction):
        """处理形状子菜单的动作。"""
        mode = action.data()
        self.current_mode = mode
        self.tool_mode_changed.emit(mode)

    def set_active_mode(self, mode: str):
        """从外部设置当前激活的模式（不发射信号）。"""
        # 更新 QActionGroup 中的选中项
        for act in self._action_group.actions():
            if act.data() == mode:
                act.setChecked(True)
                break
        # 形状按钮无 checkable 属性，故需单独处理
        self.current_mode = mode

    def get_active_mode(self) -> str:
        return self.current_mode