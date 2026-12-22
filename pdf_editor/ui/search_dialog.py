"""
查找与替换窗口。

和常见办公软件一样：窗口开着的时候照样可以翻页、编辑；边输入边查找，
结果一边找一边列出来；回车 / F3 跳到下一处，Shift+回车 / Shift+F3 跳到上一处。

查找是一页一页做的，每次只占用十几毫秒就回去处理界面上的其它事情，
所以上千页的文件查找时窗口也不会卡住。
"""

from __future__ import annotations
import logging
import re
import time
from typing import Callable, List, Optional

from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QCheckBox, QPushButton, QListWidget, QListWidgetItem,
)

from ..core.search import TextSearcher, SearchMatch

logger = logging.getLogger(__name__)

# 每次查找占用界面线程的时间（秒）
SLICE_S = 0.012
# 结果太多时只列出这么多（再多也看不过来，列表本身也会变慢）
MAX_RESULTS = 5000
# 鼠标按着时查找最多连续推迟这么多次（每次 40 毫秒）
MAX_DEFER = 25
# 列表里每条结果，匹配内容前后各带多少个字
CONTEXT_CHARS = 24


class _QueryEdit(QLineEdit):
    """查找输入框：Shift+回车是“上一个”。"""
    prev_requested = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.prev_requested.emit()
            return
        super().keyPressEvent(event)


class SearchDialog(QDialog):
    """
    查找与替换。不是模态窗口：

        dlg = SearchDialog(searcher, parent, current_page=lambda: canvas.current_page_index)
        dlg.match_selected.connect(...)     # 跳到并标出这一处；None 表示取消标记
        dlg.content_changed.connect(...)    # 替换改动了这些文字，画面需要刷新
        dlg.open_find()
    """

    match_selected = pyqtSignal(object)     # SearchMatch 或 None
    content_changed = pyqtSignal(list)      # 被替换改动的 TextItem

    def __init__(self, searcher: Optional[TextSearcher], parent=None,
                 current_page: Optional[Callable[[], int]] = None):
        super().__init__(parent)
        self._searcher = searcher
        self._current_page = current_page or (lambda: 0)
        self._matches: List[SearchMatch] = []
        self._current_index: int = -1
        self._iter = None               # 正在进行的查找
        self._start_page = 0
        self._head = 0                  # 起始页之前的页面上已经找到的处数（它们排在列表前面）
        self._pages_done = 0
        self._pages_total = 0
        self._truncated = False
        self._notice = ""               # 替换后的提示，下一次查找前一直显示
        self._bulk = None               # 正在进行的“全部替换”
        self._deferred = 0              # 因为鼠标按着而连续推迟查找的次数
        self._placed = False

        # 输入停顿一下再查，不是每按一个键都查
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._start_search)
        # 一小段一小段地查
        self._step_timer = QTimer(self)
        self._step_timer.setSingleShot(True)
        self._step_timer.timeout.connect(self._step)

        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self._init_ui()
        self._update_state()

    # ------------------------------------------------------------------
    def _init_ui(self):
        self.setWindowTitle("查找与替换")
        self.setMinimumSize(420, 380)
        self.resize(460, 460)

        main_layout = QVBoxLayout(self)
        grid = QGridLayout()
        grid.addWidget(QLabel("查找:"), 0, 0)
        self._search_edit = _QueryEdit()
        self._search_edit.setPlaceholderText("输入要查找的内容")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.textChanged.connect(self._schedule_search)
        self._search_edit.returnPressed.connect(self._find_next)
        self._search_edit.prev_requested.connect(self._find_prev)
        grid.addWidget(self._search_edit, 0, 1)

        grid.addWidget(QLabel("替换为:"), 1, 0)
        self._replace_edit = QLineEdit()
        self._replace_edit.setPlaceholderText("替换成的内容（留空就是删掉）")
        self._replace_edit.returnPressed.connect(self._replace_current)
        grid.addWidget(self._replace_edit, 1, 1)
        main_layout.addLayout(grid)

        options_layout = QHBoxLayout()
        self._case_check = QCheckBox("区分大小写")
        self._regex_check = QCheckBox("正则表达式")
        self._word_check = QCheckBox("全字匹配")
        for box in (self._case_check, self._regex_check, self._word_check):
            box.toggled.connect(self._schedule_search)
            options_layout.addWidget(box)
        options_layout.addStretch()
        main_layout.addLayout(options_layout)

        buttons_layout = QHBoxLayout()
        self._prev_btn = QPushButton("上一个")
        self._prev_btn.setToolTip("上一个（Shift+回车 或 Shift+F3）")
        self._prev_btn.clicked.connect(self._find_prev)
        buttons_layout.addWidget(self._prev_btn)
        self._next_btn = QPushButton("下一个")
        self._next_btn.setToolTip("下一个（回车 或 F3）")
        self._next_btn.clicked.connect(self._find_next)
        self._next_btn.setDefault(True)
        buttons_layout.addWidget(self._next_btn)
        buttons_layout.addSpacing(16)
        self._replace_btn = QPushButton("替换")
        self._replace_btn.clicked.connect(self._replace_current)
        buttons_layout.addWidget(self._replace_btn)
        self._replace_all_btn = QPushButton("全部替换")
        self._replace_all_btn.clicked.connect(self._replace_all)
        buttons_layout.addWidget(self._replace_all_btn)
        main_layout.addLayout(buttons_layout)

        self._status_label = QLabel("")
        self._status_label.setWordWrap(True)
        main_layout.addWidget(self._status_label)

        self._result_list = QListWidget()
        self._result_list.setUniformItemSizes(True)     # 几千条结果时列表照样流畅
        self._result_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._result_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._result_list.itemClicked.connect(self._on_result_clicked)
        self._result_list.itemActivated.connect(self._on_result_clicked)
        main_layout.addWidget(self._result_list, 1)

        for key, slot in (("F3", self._find_next), ("Shift+F3", self._find_prev)):
            QShortcut(QKeySequence(key), self, activated=slot)

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    def set_searcher(self, searcher: Optional[TextSearcher]) -> None:
        """换了文档（打开另一个文件，或保存后重新载入）：以前的结果作废，窗口开着就重新查。"""
        self._searcher = searcher
        self._notice = ""
        self._reset_results()
        if searcher is not None and self.isVisible() and self._search_edit.text():
            self._schedule_search()
        else:
            self._update_state()

    def refresh(self) -> None:
        """文档内容在别处改过（撤销、重做、直接编辑）：重新查一遍。"""
        if self.isVisible() and self._search_edit.text():
            self._schedule_search()

    def open_find(self, replace: bool = False) -> None:
        """显示窗口并把光标放进输入框（已经开着就拿到前面来）。"""
        if not self._placed:
            self._place_near_parent()
        self.show()
        self.raise_()
        self.activateWindow()
        edit = self._replace_edit if replace and self._search_edit.text() else self._search_edit
        edit.setFocus()
        edit.selectAll()
        if self._search_edit.text() and not self._matches and self._iter is None:
            self._schedule_search(0)
        elif 0 <= self._current_index < len(self._matches):
            self.match_selected.emit(self._matches[self._current_index])

    def find_next(self) -> None:
        self._find_next()

    def find_prev(self) -> None:
        self._find_prev()

    @property
    def matches(self) -> List[SearchMatch]:
        return self._matches

    @property
    def searching(self) -> bool:
        """正在查找或正在全部替换。"""
        return self._iter is not None or self._bulk is not None

    def _place_near_parent(self):
        """第一次打开时放在主窗口右上角，不挡住页面中间。"""
        self._placed = True
        parent = self.parentWidget()
        if parent is None:
            return
        top_right = parent.mapToGlobal(parent.rect().topRight())
        x = top_right.x() - self.width() - 40
        y = top_right.y() + 150
        screen = parent.screen().availableGeometry() if parent.screen() else None
        if screen is not None:
            x = max(screen.left(), min(x, screen.right() - self.width()))
            y = max(screen.top(), min(y, screen.bottom() - self.height()))
        self.move(x, y)

    # ------------------------------------------------------------------
    # 查找
    # ------------------------------------------------------------------
    def _schedule_search(self, delay: int = 250):
        if not isinstance(delay, int) or isinstance(delay, bool):
            delay = 250                 # 由复选框的 toggled(bool) 触发
        self._notice = ""
        self._search_timer.start(delay)

    def _reset_results(self):
        self._search_timer.stop()
        self._step_timer.stop()
        self._iter = None
        self._matches = []
        self._current_index = -1
        self._head = 0
        self._pages_done = 0
        self._truncated = False
        self._result_list.clear()
        self.match_selected.emit(None)

    def _start_search(self):
        self._reset_results()
        query = self._search_edit.text()
        if not query or self._searcher is None:
            self._update_state()
            return
        try:
            self._searcher.compile(query, self._case_check.isChecked(), self._regex_check.isChecked(),
                                   self._word_check.isChecked())
        except re.error as e:
            self._update_state(f"正则表达式写得不对：{e}")
            return
        self._pages_total = len(self._searcher.document.pages)
        self._start_page = min(max(int(self._current_page() or 0), 0), max(self._pages_total - 1, 0))
        self._iter = self._searcher.iter_search(
            query, self._case_check.isChecked(), self._regex_check.isChecked(),
            self._word_check.isChecked(), start_page=self._start_page)
        self._update_state()
        self._step_timer.start(0)

    def _step(self):
        """查几页（最多占用 SLICE_S 秒），然后把时间还给界面。"""
        if self._bulk is not None:
            self._bulk_step()
            return
        if self._iter is None:
            return
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton and self._deferred < MAX_DEFER:
            # 正在拖动、框选：不和操作抢时间。最多让这么久，免得一直按着（或系统漏报松开）时查找停住不动
            self._deferred += 1
            self._step_timer.start(40)
            return
        self._deferred = 0
        deadline = time.perf_counter() + SLICE_S
        finished = False
        try:
            while True:
                idx, found = next(self._iter)
                self._pages_done += 1
                if found:
                    self._add_page_matches(idx, found)
                    if len(self._matches) >= MAX_RESULTS:
                        self._truncated = True
                        finished = True
                        break
                if time.perf_counter() > deadline:
                    break
        except StopIteration:
            finished = True
        except Exception:
            logger.exception("查找时出错")
            finished = True
        if finished:
            self._iter = None
        else:
            self._step_timer.start(0)
        self._update_state()

    def _add_page_matches(self, page_idx: int, found: List[SearchMatch]):
        """把一页的结果放进列表，整个列表始终按页面顺序排。"""
        room = MAX_RESULTS - len(self._matches)
        found = found[:room]
        if not found:
            return
        first_result = not self._matches
        if page_idx >= self._start_page:
            pos = len(self._matches)
        else:
            pos = self._head                # 回到开头之后查到的：排在前面
            self._head += len(found)
        self._matches[pos:pos] = found
        if self._current_index >= pos:
            self._current_index += len(found)
        for k, match in enumerate(found):
            self._result_list.insertItem(pos + k, self._make_row(match))
        if first_result:
            # 第一处结果一出来就标出它（从当前页往后最近的一处）
            self._current_index = pos
            self._show_current()

    @staticmethod
    def _make_row(match: SearchMatch) -> QListWidgetItem:
        text = match.text_item.text or ""
        a = max(0, match.start - CONTEXT_CHARS)
        b = min(len(text), match.end + CONTEXT_CHARS)
        snippet = ("…" if a > 0 else "") + text[a:b] + ("…" if b < len(text) else "")
        snippet = " ".join(snippet.split())
        return QListWidgetItem(f"第 {match.page_index + 1} 页　{snippet}")

    # ------------------------------------------------------------------
    # 状态显示
    # ------------------------------------------------------------------
    def _update_state(self, error: str = ""):
        n = len(self._matches)
        has_current = 0 <= self._current_index < n
        idle = self._bulk is None
        self._prev_btn.setEnabled(n > 0 and idle)
        self._next_btn.setEnabled(n > 0 and idle)
        self._replace_btn.setEnabled(has_current and idle)
        # 还没查完就全部替换会漏掉后面的，等查完再让点
        self._replace_all_btn.setEnabled(n > 0 and self._iter is None and idle)

        query = self._search_edit.text()
        if error:
            text = error
        elif self._bulk is not None:
            b = self._bulk
            text = f"正在替换…　已处理 {b['done']} / {b['total']} 页，{b['count']} 处"
        elif self._notice:
            text = self._notice
        elif not query:
            text = ""
        elif self._iter is not None:
            found = f"已找到 {n} 处" if n else "还没有找到"
            text = f"正在查找…　已查 {self._pages_done} / {self._pages_total} 页，{found}"
        elif n == 0:
            text = f"没有找到“{query}”"
        else:
            where = f"第 {self._current_index + 1} 处，" if has_current else ""
            text = f"{where}共 {n} 处"
            if self._truncated:
                text += f"（结果太多，只列出前 {MAX_RESULTS} 处，可以输入得更具体一些）"
        self._status_label.setText(text)

    # ------------------------------------------------------------------
    # 跳转
    # ------------------------------------------------------------------
    def _find_next(self):
        if self._search_timer.isActive():
            self._start_search()            # 刚输入完就按回车：马上查，不等停顿
            return
        if not self._matches:
            return
        self._current_index = (self._current_index + 1) % len(self._matches)
        self._show_current()

    def _find_prev(self):
        if self._search_timer.isActive():
            self._start_search()
            return
        if not self._matches:
            return
        self._current_index = (self._current_index - 1) % len(self._matches)
        self._show_current()

    def _show_current(self):
        """列表里选中当前这一处，并让页面跳过去标出来。"""
        if not (0 <= self._current_index < len(self._matches)):
            self.match_selected.emit(None)
            self._update_state()
            return
        row = self._result_list.item(self._current_index)
        if row is not None:
            self._result_list.setCurrentItem(row)
            self._result_list.scrollToItem(row)
        self._update_state()
        self.match_selected.emit(self._matches[self._current_index])

    def _on_result_clicked(self, item: QListWidgetItem):
        row = self._result_list.row(item)
        if 0 <= row < len(self._matches):
            self._current_index = row
            self._show_current()

    # ------------------------------------------------------------------
    # 替换
    # ------------------------------------------------------------------
    def _replace_current(self):
        """替换当前这一处，然后跳到下一处。"""
        if self._searcher is None or not (0 <= self._current_index < len(self._matches)):
            return
        index = self._current_index
        match = self._matches[index]
        replacement = self._replace_edit.text()
        try:
            done = self._searcher.replace(match, replacement)
        except Exception as e:
            logger.exception("替换失败")
            self._update_state(f"替换没有成功：{e}")
            return
        # 这一处已经处理过（或内容已被改过），从结果里去掉；同一段文字里排在后面的几处位置跟着挪
        del self._matches[index]
        self._result_list.takeItem(index)
        if index < self._head:
            self._head -= 1
        if done:
            shift = len(replacement) - (match.end - match.start)
            for other in self._matches:
                if other.text_item is match.text_item and other.start >= match.end:
                    other.start += shift
                    other.end += shift
            self.content_changed.emit([match.text_item])
        if self._matches:
            self._current_index = index % len(self._matches)
        else:
            self._current_index = -1
        self._show_current()

    def _replace_all(self):
        """全部替换。不弹确认框：算作一步操作，按一次撤销就全部还原。

        一页一页地准备（不卡界面），全部准备好了才一起改；中途关掉窗口就什么都不改。
        """
        if self._searcher is None or not self._matches or self._iter is not None or self._bulk is not None:
            return
        query = self._search_edit.text()
        if self._truncated:
            # 列表里只列了一部分结果：“全部”替换要把整份文档重新查一遍
            source = self._searcher.iter_search(
                query, self._case_check.isChecked(), self._regex_check.isChecked(),
                self._word_check.isChecked(), start_page=0)
            total = len(self._searcher.document.pages)
        else:
            by_page = {}
            for m in self._matches:
                by_page.setdefault(m.page_index, []).append(m)
            source = iter(list(by_page.items()))
            total = len(by_page)
        self._bulk = dict(source=source, total=total, done=0, count=0, commands=[], items=[],
                          replacement=self._replace_edit.text(), query=query)
        self._set_inputs_enabled(False)
        self._update_state()
        self._step_timer.start(0)

    def _bulk_step(self):
        b = self._bulk
        deadline = time.perf_counter() + SLICE_S
        finished = False
        try:
            while True:
                _idx, found = next(b["source"])
                b["done"] += 1
                if found:
                    commands, count = self._searcher.build_replace_commands(found, b["replacement"])
                    if commands:
                        b["commands"].extend(commands)
                        b["count"] += count
                        seen = set()
                        for m in found:
                            if id(m.text_item) not in seen:
                                seen.add(id(m.text_item))
                                b["items"].append(m.text_item)
                if time.perf_counter() > deadline:
                    break
        except StopIteration:
            finished = True
        except Exception as e:
            logger.exception("全部替换失败")
            self._bulk = None
            self._set_inputs_enabled(True)
            self._update_state(f"替换没有成功：{e}")
            return
        if not finished:
            self._update_state()
            self._step_timer.start(0)
            return
        self._bulk = None
        count = b["count"]
        try:
            if b["commands"]:
                from ..core.operators import CompositeCommand
                self._searcher.history.execute(
                    CompositeCommand(b["commands"], description=f"全部替换“{b['query']}”"))
        except Exception as e:
            logger.exception("全部替换失败")
            self._set_inputs_enabled(True)
            self._update_state(f"替换没有成功：{e}")
            return
        self._set_inputs_enabled(True)
        self._reset_results()
        self._notice = f"已替换 {count} 处。按 Ctrl+Z 可以全部撤销。" if count else "没有可以替换的内容。"
        self._update_state()
        if count:
            self.content_changed.emit(b["items"])

    def _set_inputs_enabled(self, enabled: bool):
        for w in (self._search_edit, self._replace_edit, self._case_check, self._regex_check,
                  self._word_check, self._result_list):
            w.setEnabled(enabled)
        if not enabled:
            for w in (self._prev_btn, self._next_btn, self._replace_btn, self._replace_all_btn):
                w.setEnabled(False)

    # ------------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self._search_edit.setFocus()

    def hideEvent(self, event):
        # 关掉窗口：停止查找，页面上的标记也去掉（结果留着，再打开时还在）
        self._search_timer.stop()
        self._step_timer.stop()
        if self._bulk is not None:          # 全部替换还没准备完：放弃，什么都没改
            self._bulk = None
            self._set_inputs_enabled(True)
        if self._iter is not None:
            self._iter = None
            self._matches = []
            self._current_index = -1
            self._head = 0
            self._result_list.clear()
        self.match_selected.emit(None)
        super().hideEvent(event)
