"""
WPS 风格表格插入对话框：网格选择器 + 行列控件 + 样式选项。
"""

from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QColor, QPainter, QPen, QBrush, QFont
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QSpinBox,
    QCheckBox, QPushButton, QDialogButtonBox, QWidget, QFrame,
    QGridLayout, QGroupBox,
)


class GridSelector(QWidget):
    """WPS 风格的行列网格选择器（类似 WPS 插入表格的网格悬停选择）。"""

    MAX_ROWS = 10
    MAX_COLS = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover_rows = 3
        self._hover_cols = 3
        self._cell_size = 24
        self.setFixedSize(
            self.MAX_COLS * self._cell_size + 4,
            self.MAX_ROWS * self._cell_size + 4
        )
        self.setMouseTracking(True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 绘制网格
        for r in range(self.MAX_ROWS):
            for c in range(self.MAX_COLS):
                x, y = c * self._cell_size + 2, r * self._cell_size + 2
                rect = (x, y, self._cell_size - 2, self._cell_size - 2)

                if r < self._hover_rows and c < self._hover_cols:
                    painter.setBrush(QBrush(QColor(0, 120, 215, 120)))
                    painter.setPen(QPen(QColor(0, 120, 215), 1))
                else:
                    painter.setBrush(QBrush(QColor(230, 230, 230)))
                    painter.setPen(QPen(QColor(200, 200, 200), 1))

                painter.drawRect(*rect)

        painter.setPen(QPen(QColor(0, 0, 0)))
        painter.setFont(QFont("Arial", 9))
        painter.drawText(
            4, self.MAX_ROWS * self._cell_size + 16,
            f"{self._hover_rows} × {self._hover_cols} 表格"
        )
        painter.end()

    def mouseMoveEvent(self, event):
        pos = event.position()
        c = int((pos.x() - 2) // self._cell_size)
        r = int((pos.y() - 2) // self._cell_size)
        if 0 <= c < self.MAX_COLS and 0 <= r < self.MAX_ROWS:
            if r + 1 != self._hover_rows or c + 1 != self._hover_cols:
                self._hover_rows = r + 1
                self._hover_cols = c + 1
                self.update()

    def mouseReleaseEvent(self, event):
        pos = event.position()
        c = int((pos.x() - 2) // self._cell_size)
        r = int((pos.y() - 2) // self._cell_size)
        if 0 <= c < self.MAX_COLS and 0 <= r < self.MAX_ROWS:
            self._hover_rows = r + 1
            self._hover_cols = c + 1

    def get_selection(self):
        return self._hover_rows, self._hover_cols


class TableDialog(QDialog):
    """WPS 风格表格插入对话框。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("插入表格")
        self.setMinimumWidth(320)

        layout = QVBoxLayout(self)

        # 网格选择器
        layout.addWidget(QLabel("选择表格大小:"))
        self._grid = GridSelector()
        layout.addWidget(self._grid, alignment=Qt.AlignmentFlag.AlignCenter)

        # 手动输入区域
        spin_group = QGroupBox("手动设置")
        spin_layout = QHBoxLayout(spin_group)
        spin_layout.addWidget(QLabel("行数:"))
        self._rows_spin = QSpinBox()
        self._rows_spin.setRange(1, 50)
        self._rows_spin.setValue(3)
        self._rows_spin.valueChanged.connect(self._sync_grid)
        spin_layout.addWidget(self._rows_spin)
        spin_layout.addSpacing(15)
        spin_layout.addWidget(QLabel("列数:"))
        self._cols_spin = QSpinBox()
        self._cols_spin.setRange(1, 20)
        self._cols_spin.setValue(3)
        self._cols_spin.valueChanged.connect(self._sync_grid)
        spin_layout.addWidget(self._cols_spin)
        layout.addWidget(spin_group)

        # 样式选项
        style_group = QGroupBox("表格样式")
        style_layout = QVBoxLayout(style_group)
        self._header_check = QCheckBox("首行作为表头（加粗 + 蓝色背景）")
        self._header_check.setChecked(True)
        style_layout.addWidget(self._header_check)
        self._border_check = QCheckBox("显示边框")
        self._border_check.setChecked(True)
        style_layout.addWidget(self._border_check)
        layout.addWidget(style_group)

        # 按钮
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

        # 同步初始值
        self._sync_grid()

    def _sync_grid(self):
        rows, cols = self._rows_spin.value(), self._cols_spin.value()
        self._grid._hover_rows = rows
        self._grid._hover_cols = cols
        self._grid.update()

    def get_table_config(self) -> dict:
        rows, cols = self._grid.get_selection()
        # 如果手动修改了值，使用手动值
        return {
            "rows": max(rows, self._rows_spin.value()),
            "cols": max(cols, self._cols_spin.value()),
            "header_row": self._header_check.isChecked(),
            "show_border": self._border_check.isChecked(),
        }
