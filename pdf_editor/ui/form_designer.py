"""
表单设计器工具栏：提供添加文本框、复选框、单选按钮、
下拉列表、列表框和签名域的快捷按钮。
"""

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QToolBar


class FormDesignerToolbar(QToolBar):
    """
    表单设计工具条，包含一组互斥的表单域类型按钮。
    当按钮被选中时，发射 field_type_selected 信号，
    主窗口可以连接该信号以进入特定表单域的插入模式。
    """

    field_type_selected = pyqtSignal(str)

    # 支持的表单域类型及其显示名称
    FIELD_TYPES = {
        "text": "文本框",
        "checkbox": "复选框",
        "radio": "单选按钮",
        "combobox": "下拉列表",
        "listbox": "列表框",
        "signature": "签名域",
    }

    def __init__(self, parent=None):
        super().__init__("表单设计", parent)
        self.setObjectName("FormDesignerToolbar")
        self.setMovable(False)

        self._action_group = QActionGroup(self)
        self._action_group.setExclusive(True)

        self._create_actions()
        self._connect_signals()

    def _create_actions(self):
        """创建各表单域类型动作。"""
        for field_type, display_name in self.FIELD_TYPES.items():
            action = QAction(display_name, self)
            action.setCheckable(True)
            action.setData(field_type)
            self._action_group.addAction(action)
            self.addAction(action)

        self.addSeparator()

        # 退出表单设计模式
        self.exit_action = QAction("退出设计", self)
        self.exit_action.setCheckable(False)
        self.addAction(self.exit_action)

    def _connect_signals(self):
        for action in self._action_group.actions():
            action.triggered.connect(self._on_action_triggered)
        self.exit_action.triggered.connect(self._on_exit)

    def _on_action_triggered(self):
        action = self.sender()
        if not isinstance(action, QAction):
            return
        field_type = action.data()
        self.field_type_selected.emit(field_type)

    def _on_exit(self):
        """取消所有选中并通知退出表单设计模式。"""
        self._action_group.setExclusive(False)
        for action in self._action_group.actions():
            action.setChecked(False)
        self._action_group.setExclusive(True)
        self.field_type_selected.emit("none")

    def set_active_field_type(self, field_type: str):
        """从外部设置当前激活的表单域类型。"""
        for action in self._action_group.actions():
            if action.data() == field_type:
                action.setChecked(True)
                return
        # 若未匹配，取消所有选中
        self._action_group.setExclusive(False)
        for action in self._action_group.actions():
            action.setChecked(False)
        self._action_group.setExclusive(True)