"""
文本搜索与替换：支持普通字符串、正则表达式、区分大小写等选项。
搜索结果精确到每个 TextItem 内的字符偏移，替换操作通过 TextEditor 执行并计入历史。
"""

from __future__ import annotations
import re
import logging
from dataclasses import dataclass
from typing import Callable, Iterator, List, Optional, Tuple

from .content_items import TextItem
from .page import Page
from .document import Document
from .text_editor import TextEditor
from .operators import CommandHistory

logger = logging.getLogger(__name__)


@dataclass
class SearchMatch:
    """描述单个匹配结果。"""
    page_index: int        # 所在页面索引
    text_item: TextItem    # 匹配的文本项
    start: int             # 匹配起始字符索引（在 item.text 中）
    end: int               # 匹配结束字符索引（不包含）
    text: str              # 匹配到的文本

    def __repr__(self):
        return (f"<SearchMatch page={self.page_index}, "
                f"text={self.text[:20]!r}, "
                f"range=({self.start}, {self.end})>")


class TextSearcher:
    """
    在文档中执行文本搜索，并可执行替换操作。

    Args:
        document: 要搜索的文档。
        history: 命令历史，用于记录替换操作。
        text_editor: 可选的 TextEditor 实例，若未提供则自动创建。
    """

    def __init__(self, document: Document, history: CommandHistory,
                 text_editor: Optional[TextEditor] = None):
        self.document = document
        self.history = history
        self.text_editor = text_editor or TextEditor(document, history)
        # 界面可以提供“把某段文字改成新内容需要哪些命令”（除了改字，还要跟着调整文本框大小，
        # 撤销时一起恢复）。不提供时只改文字。
        self.command_factory: Optional[Callable[[TextItem, str], list]] = None

    # ------------------------------------------------------------------
    # 搜索
    # ------------------------------------------------------------------
    @staticmethod
    def compile(query: str, case_sensitive: bool = True, regex: bool = False,
                whole_word: bool = False) -> "re.Pattern":
        """把查找条件编译成正则。写错的正则表达式抛 re.error，由界面提示。"""
        flags = 0 if case_sensitive else re.IGNORECASE
        if regex:
            return re.compile(query, flags)
        escaped = re.escape(query)
        if whole_word:
            escaped = r'\b' + escaped + r'\b'
        return re.compile(escaped, flags)

    @staticmethod
    def _page_matches(page_idx: int, page: Page, pattern: "re.Pattern") -> List[SearchMatch]:
        found = []
        for item in page.content_items:
            if not isinstance(item, TextItem) or not item.visible:
                continue
            text = item.text
            if not text:
                continue
            for m in pattern.finditer(text):
                if m.end() == m.start():
                    continue            # 空匹配（如 a*）没有可以定位、替换的内容
                found.append(SearchMatch(page_index=page_idx, text_item=item,
                                         start=m.start(), end=m.end(), text=m.group()))
        return found

    @staticmethod
    def _may_match(page: Page, probe: Optional["re.Pattern"]) -> bool:
        """还没解析的页面：先看这一页的纯文字里有没有要找的内容，没有就不必解析它。
        解析一页比只取文字慢好几倍，几百上千页的文件里大多数页面都能这样跳过。"""
        if probe is None or getattr(page, "items_loaded", True):
            return True
        fitz_page = getattr(page, "_fitz_page", None)
        if fitz_page is None:
            return True
        try:
            from ..io_utils.mupdf_utils import page_plain_text
            return probe.search(page_plain_text(fitz_page)) is not None
        except Exception:
            return True

    def iter_search(
        self,
        query: str,
        case_sensitive: bool = True,
        regex: bool = False,
        whole_word: bool = False,
        start_page: int = 0,
    ) -> Iterator[Tuple[int, List[SearchMatch]]]:
        """逐页查找：每查完一页产出 (页面索引, 这一页的匹配)。

        从 start_page 开始往后查，到末尾再回到开头，这样离当前位置近的结果先出来。
        界面每次只取几页就回去处理别的事，上千页的文件查找时也不会卡住。
        """
        pattern = self.compile(query, case_sensitive, regex, whole_word)
        # 普通文字查找才能预先筛页；正则里的 ^ $ 等在整页文字上的含义不一样，不筛
        probe = None if regex else re.compile(re.escape(query), 0 if case_sensitive else re.IGNORECASE)
        pages = self.document.pages
        n = len(pages)
        start = min(max(int(start_page), 0), max(n - 1, 0))
        for k in range(n):
            idx = (start + k) % n
            if idx >= len(pages):
                return                  # 查找过程中页面被删掉了
            page = pages[idx]
            if not self._may_match(page, probe):
                yield idx, []
                continue
            yield idx, self._page_matches(idx, page, pattern)

    def search(
        self,
        query: str,
        case_sensitive: bool = True,
        regex: bool = False,
        whole_word: bool = False,
    ) -> List[SearchMatch]:
        """
        在整个文档中搜索给定模式（一次查完；界面上请用 iter_search，不会卡住）。

        Returns:
            SearchMatch 列表，按页面顺序、文本项顺序、偏移顺序排列。
        """
        matches: List[SearchMatch] = []
        if not query:
            return matches
        try:
            for _idx, found in self.iter_search(query, case_sensitive, regex, whole_word):
                matches.extend(found)
        except re.error as e:
            logger.error(f"无效的正则表达式或搜索模式: {e}")
            return []
        logger.debug(f"搜索 '{query}': 找到 {len(matches)} 个结果。")
        return matches

    # ------------------------------------------------------------------
    # 替换
    # ------------------------------------------------------------------
    def replace(self, match: SearchMatch, replacement: str) -> bool:
        """
        对单个匹配结果执行替换（影响整个 TextItem 的文本）。
        操作通过 TextEditor 执行，计入命令历史，支持撤销。

        Args:
            match: 要替换的搜索匹配。
            replacement: 新文本（仅用于替换匹配部分）。

        Returns:
            是否成功替换。
        """
        item = match.text_item
        old_text = item.text
        if old_text[match.start:match.end] != match.text:
            return False                # 查找之后这段文字又被改过，位置对不上了
        # 替换匹配区间
        new_text = old_text[:match.start] + replacement + old_text[match.end:]
        if new_text == old_text:
            return False
        if self.command_factory is not None:
            from .operators import CompositeCommand
            commands = list(self.command_factory(item, new_text))
            self.history.execute(commands[0] if len(commands) == 1
                                 else CompositeCommand(commands, description="替换"))
        else:
            self.text_editor.set_text(item, new_text)
        logger.info(f"替换: '{match.text}' -> '{replacement}'")
        return True

    def replace_all(
        self,
        query: str,
        replacement: str,
        case_sensitive: bool = True,
        regex: bool = False,
        whole_word: bool = False,
    ) -> int:
        """
        搜索并替换所有匹配项。所有替换作为单一复合操作执行，
        若其中任何一项替换失败（理论上不会），整个替换集仍会尝试执行。

        Args:
            query: 搜索模式。
            replacement: 替换文本。
            case_sensitive: 是否区分大小写。
            regex: 是否正则。
            whole_word: 是否全字匹配。

        Returns:
            实际替换的匹配数量。
        """
        matches = self.search(query, case_sensitive, regex, whole_word)
        return self.replace_matches(matches, replacement, description=f"替换全部 '{query}'")

    def replace_matches(self, matches: List[SearchMatch], replacement: str,
                        description: str = "全部替换") -> int:
        """把给定的匹配全部替换掉，作为一步操作计入历史（撤销一次全部还原）。返回替换的处数。"""
        commands, count = self.build_replace_commands(matches, replacement)
        if not commands:
            return 0
        from .operators import CompositeCommand
        self.history.execute(CompositeCommand(commands, description=description))
        logger.info(f"执行了 {count} 处替换。")
        return count

    def build_replace_commands(self, matches: List[SearchMatch], replacement: str) -> Tuple[list, int]:
        """算出把这些匹配替换掉需要的命令（不执行），返回 (命令列表, 替换处数)。
        界面在全部替换时一页一页地调用它，最后把所有命令合成一步执行，过程中不会卡住。"""
        if not matches:
            return [], 0
        from .operators import EditTextCommand
        # 同一段文字里可能有好几处：从后往前替换，前面的位置才不会错位
        by_item = {}
        for m in matches:
            by_item.setdefault(id(m.text_item), (m.text_item, []))[1].append(m)
        commands = []
        count = 0
        for item, found in by_item.values():
            text = item.text
            for m in sorted(found, key=lambda x: x.start, reverse=True):
                if text[m.start:m.end] != m.text:
                    continue            # 查找之后这段文字又被改过
                text = text[:m.start] + replacement + text[m.end:]
                count += 1
            if text != item.text:
                if self.command_factory is not None:
                    commands.extend(self.command_factory(item, text))
                else:
                    commands.append(EditTextCommand(item, text))
        return commands, (count if commands else 0)
