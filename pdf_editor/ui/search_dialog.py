"""
查找与替换对话框：提供文本搜索、正则匹配、替换及批量替换功能。
通过 TextSearcher 与文档交互，支持显示结果列表和页面跳转。
"""

from __future__ import annotations
import logging
from typing import List, Optional

from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QCheckBox, QPushButton, QListWidget, QListWidgetItem,
    QDialogButtonBox, QMessageBox, QWidget, QSizePolicy,
)

from ..core.search import TextSearcher, SearchMatch

logger = logging.getLogger(__name__)


class SearchDialog(QDialog):
    """
    查找与替换对话框。

    使用示例:
        dlg = SearchDialog(searcher, parent)
        dlg.exec()
    """

    # 当用户点击某个匹配项时发射，参数 (page_index, start_char, end_char)
    match_selected = pyqtSignal(int, int, int)

    def __init__(self, searcher: TextSearcher, parent=None):
        super().__init__(parent)
        self._searcher = searcher
        self._matches: List[SearchMatch] = []
        self._current_index: int = -1

        # 搜索防抖定时器
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._perform_search)

        self._init_ui()
        self._update_button_states()

    def _init_ui(self):
        self.setWindowTitle("查找与替换")
        self.setMinimumSize(500, 400)

        main_layout = QVBoxLayout(self)

        # ---- 搜索行 ----
        search_layout = QHBoxLayout()
        search_layout.addWidget(QLabel("查找:"))
        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("输入搜索文本或正则表达式...")
        self._search_edit.textChanged.connect(self._on_search_text_changed)
        self._search_edit.returnPressed.connect(self._find_next)
        search_layout.addWidget(self._search_edit)
        main_layout.addLayout(search_layout)

        # ---- 替换行 ----
        replace_layout = QHBoxLayout()
        replace_layout.addWidget(QLabel("替换为:"))
        self._replace_edit = QLineEdit()
        self._replace_edit.setPlaceholderText("替换文本")
        replace_layout.addWidget(self._replace_edit)
        main_layout.addLayout(replace_layout)

        # ---- 选项 ----
        options_layout = QHBoxLayout()
        self._case_check = QCheckBox("区分大小写")
        self._case_check.toggled.connect(self._schedule_search)
        options_layout.addWidget(self._case_check)

        self._regex_check = QCheckBox("正则表达式")
        self._regex_check.toggled.connect(self._schedule_search)
        options_layout.addWidget(self._regex_check)

        self._word_check = QCheckBox("全字匹配")
        self._word_check.toggled.connect(self._schedule_search)
        options_layout.addWidget(self._word_check)

        options_layout.addStretch()
        main_layout.addLayout(options_layout)

        # ---- 按钮行 ----
        buttons_layout = QHBoxLayout()

        self._prev_btn = QPushButton("上一个")
        self._prev_btn.clicked.connect(self._find_prev)
        buttons_layout.addWidget(self._prev_btn)

        self._next_btn = QPushButton("下一个")
        self._next_btn.clicked.connect(self._find_next)
        buttons_layout.addWidget(self._next_btn)

        buttons_layout.addSpacing(20)

        self._replace_btn = QPushButton("替换")
        self._replace_btn.clicked.connect(self._replace_current)
        buttons_layout.addWidget(self._replace_btn)

        self._replace_all_btn = QPushButton("全部替换")
        self._replace_all_btn.clicked.connect(self._replace_all)
        buttons_layout.addWidget(self._replace_all_btn)

        main_layout.addLayout(buttons_layout)

        # ---- 结果列表 ----
        main_layout.addWidget(QLabel("匹配结果:"))
        self._result_list = QListWidget()
        self._result_list.itemClicked.connect(self._on_result_clicked)
        self._result_list.itemDoubleClicked.connect(self._on_result_double_clicked)
        main_layout.addWidget(self._result_list)

        # ---- 关闭按钮 ----
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        main_layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)

    # ------------------------------------------------------------------
    # 内部状态
    # ------------------------------------------------------------------
    def _schedule_search(self):
        """防抖：文本或选项改变后延迟执行搜索。"""
        self._search_timer.start(300)

    def _perform_search(self):
        """执行实际搜索并刷新列表。"""
        query = self._search_edit.text()
        if not query:
            self._matches.clear()
            self._current_index = -1
            self._refresh_list()
            self._update_button_states()
            return

        case = self._case_check.isChecked()
        regex = self._regex_check.isChecked()
        whole = self._word_check.isChecked()

        try:
            self._matches = self._searcher.search(query, case, regex, whole)
        except Exception as e:
            logger.error("搜索异常: %s", e)
            QMessageBox.warning(self, "搜索错误", str(e))
            self._matches = []

        # 如果当前索引超出新结果范围，重置
        if self._current_index >= len(self._matches):
            self._current_index = len(self._matches) - 1 if self._matches else -1

        self._refresh_list()
        self._update_button_states()

    def _refresh_list(self):
        """更新结果列表视图。"""
        self._result_list.clear()
        for i, match in enumerate(self._matches):
            prefix = f"页 {match.page_index + 1}: "
            # 显示匹配文本（截短）
            display_text = match.text[:50].replace("\n", " ")
            item_text = f"{prefix}\"{display_text}\""
            item = QListWidgetItem(item_text)
            item.setData(Qt.ItemDataRole.UserRole, i)  # 保存匹配索引
            if i == self._current_index:
                item.setSelected(True)
            self._result_list.addItem(item)

        if not self._matches:
            self._result_list.addItem("未找到匹配项")

    def _update_button_states(self):
        has_matches = len(self._matches) > 0
        has_current = 0 <= self._current_index < len(self._matches)

        self._prev_btn.setEnabled(has_matches)
        self._next_btn.setEnabled(has_matches)
        self._replace_btn.setEnabled(has_current)
        self._replace_all_btn.setEnabled(has_matches)

    # ------------------------------------------------------------------
    # 导航
    # ------------------------------------------------------------------
    def _find_next(self):
        if not self._matches:
            return
        if self._current_index < len(self._matches) - 1:
            self._current_index += 1
        else:
            self._current_index = 0
        self._highlight_current()

    def _find_prev(self):
        if not self._matches:
            return
        if self._current_index > 0:
            self._current_index -= 1
        else:
            self._current_index = len(self._matches) - 1
        self._highlight_current()

    def _highlight_current(self):
        """更新列表选中项并发送跳转信号。"""
        self._update_current_in_list()
        self._update_button_states()
        # 发送跳转信号
        if 0 <= self._current_index < len(self._matches):
            match = self._matches[self._current_index]
            self.match_selected.emit(match.page_index, match.start, match.end)

    def _update_current_in_list(self):
        """更新列表控件的选中项。"""
        for i in range(self._result_list.count()):
            item = self._result_list.item(i)
            if item is None:
                continue
            index = item.data(Qt.ItemDataRole.UserRole)
            if index is not None and index == self._current_index:
                self._result_list.setCurrentItem(item)
                self._result_list.scrollToItem(item)
                break

    def _on_result_clicked(self, item: QListWidgetItem):
        index = item.data(Qt.ItemDataRole.UserRole)
        if index is not None and 0 <= index < len(self._matches):
            self._current_index = index
            self._highlight_current()

    def _on_result_double_clicked(self, item: QListWidgetItem):
        # 双击时也执行跳转并关闭对话框（可选行为）
        self._on_result_clicked(item)
        # 不自动关闭，由用户决定

    # ------------------------------------------------------------------
    # 替换操作
    # ------------------------------------------------------------------
    def _replace_current(self):
        """替换当前选中的匹配项。"""
        if not (0 <= self._current_index < len(self._matches)):
            return
        match = self._matches[self._current_index]
        replacement = self._replace_edit.text()
        try:
            success = self._searcher.replace(match, replacement)
            if success:
                # 替换后文本改变，需要重新搜索以更新匹配列表
                self._perform_search()
                # 尝试定位到原位置附近
                if self._matches:
                    self._current_index = min(self._current_index, len(self._matches) - 1)
                self._highlight_current()
            else:
                QMessageBox.information(self, "替换", "替换未执行（文本可能未更改）。")
        except Exception as e:
            QMessageBox.critical(self, "替换错误", str(e))

    def _replace_all(self):
        """批量替换所有匹配项。"""
        if not self._matches:
            return
        query = self._search_edit.text()
        replacement = self._replace_edit.text()
        if not query:
            return

        ret = QMessageBox.question(
            self, "确认",
            f"将要替换 {len(self._matches)} 处匹配项，是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return

        try:
            count = self._searcher.replace_all(
                query, replacement,
                self._case_check.isChecked(),
                self._regex_check.isChecked(),
                self._word_check.isChecked(),
            )
            QMessageBox.information(self, "替换完成", f"已替换 {count} 处。")
            # 重新搜索以清空结果
            self._matches.clear()
            self._current_index = -1
            self._refresh_list()
            self._update_button_states()
        except Exception as e:
            QMessageBox.critical(self, "批量替换错误", str(e))

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    def _on_search_text_changed(self, text: str):
        self._schedule_search()

    def showEvent(self, event):
        super().showEvent(event)
        self._search_edit.setFocus()