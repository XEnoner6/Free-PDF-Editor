"""
图形工具栏：提供直线、矩形、椭圆、多边形、贝塞尔曲线等矢量图形插入功能。
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QToolBar, QToolButton, QMenu


class ShapeToolBar(QToolBar):
    """WPS 风格图形插入工具栏。"""

    shape_selected = pyqtSignal(str)  # 发射 shape_type

    SHAPES = [
        ("line", "直线", "📏"),
        ("rectangle", "矩形", "⬛"),
        ("ellipse", "椭圆", "⭕"),
        ("polygon", "多边形", "🔷"),
        ("curve", "曲线", "〰️"),
    ]

    def __init__(self, parent=None):
        super().__init__("图形", parent)
        self.setObjectName("ShapeToolBar")
        self.setMovable(False)

        self._create_buttons()

    def _create_buttons(self):
        """创建图形按钮。"""
        for shape_id, name, icon in self.SHAPES:
            btn = QToolButton(self)
            btn.setText(f"{icon} {name}")
            btn.setToolTip(f"插入{name}")
            btn.setCheckable(True)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.clicked.connect(lambda checked, s=shape_id: self._on_shape_clicked(s, checked))
            self.addWidget(btn)

    def _on_shape_clicked(self, shape_id: str, checked: bool):
        """图形按钮点击处理。"""
        if checked:
            # 取消其他按钮的选中状态
            for btn in self.findChildren(QToolButton):
                if btn.isChecked() and btn != self.sender():
                    btn.setChecked(False)
            self.shape_selected.emit(shape_id)
        else:
            self.shape_selected.emit("")
