"""
注释工具栏：提供高亮、下划线、删除线、注释、画笔和图形批注的快捷选择。
模式名与画布的批注模式一致（annot_*），主窗口功能区“批注”页用的是同一套模式。
"""

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QToolBar


class AnnotationToolBar(QToolBar):
    """
    注释工具条，包含一组互斥的注释类型按钮。
    当按钮被选中时发射 annotation_mode_changed 信号。
    """

    annotation_mode_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__("注释工具", parent)
        self.setObjectName("AnnotationToolBar")
        self.setMovable(False)

        self._action_group = QActionGroup(self)
        self._action_group.setExclusive(True)

        self._create_actions()
        self._connect_signals()

    def _create_actions(self):
        """创建各注释类型动作。"""
        self.highlight_action = self._add_annotation_action("高亮", "annot_highlight")
        self.underline_action = self._add_annotation_action("下划线", "annot_underline")
        self.strikeout_action = self._add_annotation_action("删除线", "annot_strikeout")
        self.note_action = self._add_annotation_action("注释", "annot_note")
        self.freehand_action = self._add_annotation_action("画笔", "annot_pen")
        self.rect_action = self._add_annotation_action("矩形", "annot_rect")
        self.ellipse_action = self._add_annotation_action("椭圆", "annot_ellipse")
        self.arrow_action = self._add_annotation_action("箭头", "annot_arrow")
        self.line_action = self._add_annotation_action("直线", "annot_line")

        self.addSeparator()
        # 退出注释模式按钮
        self.exit_action = QAction("退出注释", self)
        self.exit_action.setCheckable(False)
        self.addAction(self.exit_action)

    def _add_annotation_action(self, text: str, mode: str) -> QAction:
        action = QAction(text, self)
        action.setCheckable(True)
        action.setData(mode)
        self._action_group.addAction(action)
        self.addAction(action)
        return action

    def _connect_signals(self):
        for action in self._action_group.actions():
            action.triggered.connect(self._on_action_triggered)
        self.exit_action.triggered.connect(self._on_exit)

    def _on_action_triggered(self):
        action = self.sender()
        if not isinstance(action, QAction):
            return
        mode = action.data()
        self.annotation_mode_changed.emit(mode)

    def _on_exit(self):
        """取消所有选中并通知退出注释模式。"""
        self._action_group.setExclusive(False)
        for action in self._action_group.actions():
            action.setChecked(False)
        self._action_group.setExclusive(True)
        self.annotation_mode_changed.emit("none")

    def set_active_annotation(self, mode: str):
        """从外部设置当前激活的注释类型。"""
        for action in self._action_group.actions():
            if action.data() == mode:
                action.setChecked(True)
                return
        # 若没有匹配的，取消所有选中
        self._action_group.setExclusive(False)
        for action in self._action_group.actions():
            action.setChecked(False)
        self._action_group.setExclusive(True)