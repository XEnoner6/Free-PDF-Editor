"""
文本搜索与替换：支持普通字符串、正则表达式、区分大小写等选项。
搜索结果精确到每个 TextItem 内的字符偏移，替换操作通过 TextEditor 执行并计入历史。
"""

from __future__ import annotations
import re
import logging
from dataclasses import dataclass
from typing import List, Optional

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

    # ------------------------------------------------------------------
    # 搜索
    # ------------------------------------------------------------------
    def search(
        self,
        query: str,
        case_sensitive: bool = True,
        regex: bool = False,
        whole_word: bool = False,
    ) -> List[SearchMatch]:
        """
        在整个文档中搜索给定模式。

        Args:
            query: 搜索字符串（或正则表达式）。
            case_sensitive: 是否区分大小写。
            regex: 是否为正则表达式模式。
            whole_word: 是否仅匹配完整单词（仅对非正则模式有效）。

        Returns:
            SearchMatch 列表，按页面顺序、文本项顺序、偏移顺序排列。
        """
        matches = []

        # 预编译模式
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            if regex:
                pattern = re.compile(query, flags)
            else:
                # 转义特殊字符，如果要求全字匹配则添加单词边界
                escaped = re.escape(query)
                if whole_word:
                    escaped = r'\b' + escaped + r'\b'
                pattern = re.compile(escaped, flags)
        except re.error as e:
            logger.error(f"无效的正则表达式或搜索模式: {e}")
            return []

        # 遍历所有页面及文本项
        for page_idx, page in enumerate(self.document.pages):
            for item in page.content_items:
                if not isinstance(item, TextItem):
                    continue
                text = item.text
                if not text:
                    continue
                for m in pattern.finditer(text):
                    matches.append(SearchMatch(
                        page_index=page_idx,
                        text_item=item,
                        start=m.start(),
                        end=m.end(),
                        text=m.group(),
                    ))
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
        # 替换匹配区间
        new_text = old_text[:match.start] + replacement + old_text[match.end:]
        if new_text == old_text:
            return False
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
        if not matches:
            return 0

        # 为了将多次替换组合成一个撤销单位，我们收集所有替换命令
        from .operators import EditTextCommand, CompositeCommand
        commands = []
        for m in matches:
            old = m.text_item.text
            new = old[:m.start] + replacement + old[m.end:]
            # 只有当文本确实变化时才记录命令
            if new != old:
                commands.append(EditTextCommand(m.text_item, new))
        if commands:
            composite = CompositeCommand(commands, description=f"替换全部 '{query}'")
            self.history.execute(composite)
            logger.info(f"执行了 {len(commands)} 处替换。")
        return len(commands)