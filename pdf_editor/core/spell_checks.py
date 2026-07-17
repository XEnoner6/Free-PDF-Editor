"""
拼写检查器：提供文本拼写检查与纠正建议。
检查词典使用网络 API（Dictionary API）进行实时验证，并内置本地回退词表。
"""

import re
import logging
import json
import urllib.request
import urllib.error
from typing import List, Tuple, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

# 不再依赖 enchant，完全使用网络词典
HAS_ENCHANT = False

# 本地基础词表（作为网络不可用时的回退）
_BASIC_WORDS = set(
    ["the", "be", "to", "of", "and", "a", "in", "that", "have", "it",
     "for", "not", "on", "with", "he", "as", "you", "do", "at",
     "this", "but", "his", "by", "from", "they", "we", "say", "her",
     "she", "or", "an", "will", "my", "one", "all", "would", "there",
     "their", "what", "so", "up", "out", "if", "about", "who", "get",
     "which", "go", "me", "when", "make", "can", "like", "time", "no",
     "just", "him", "know", "take", "people", "into", "year", "your",
     "good", "some", "could", "them", "see", "other", "than", "then",
     "now", "look", "only", "come", "its", "over", "think", "also",
     "back", "after", "use", "two", "how", "our", "work", "first",
     "well", "way", "even", "new", "want", "because", "any", "these",
     "give", "day", "most", "us", "hello", "world", "python", "pdf",
     "editor", "text", "image", "watermark", "page", "file", "document"
     # 可扩展为更大的常用词表
    ])


class SpellChecker:
    """
    拼写检查器。

    使用网络词典 API 检查单词正确性，并提供纠正建议。
    网络不可用时自动回退到本地基本词表。
    """

    # 网络 API 地址（Dictionary API，免费无需密钥）
    DICT_API_URL = "https://api.dictionaryapi.dev/api/v2/entries/en/{}"
    # 建议 API（Datamuse）
    SUGGEST_API_URL = "https://api.datamuse.com/sug?s={}"

    def __init__(self, language: str = "en_US"):
        """
        初始化拼写检查器。

        Args:
            language: 语言代码（当前仅支持英语，保留参数以兼容旧接口）
        """
        self._language = language
        self._dict = None          # 不再使用 enchant
        self._ignored_words = set()
        self._custom_words = set()
        self._cache = {}           # 缓存单词检查结果 {word: bool}
        self._suggest_cache = {}   # 缓存建议结果 {word: [suggestions]}
        self._timeout = 3.0        # 网络请求超时（秒）
        self._online_enabled = True  # 可外部关闭

    # ------------------------------------------------------------------
    # 检查文本
    # ------------------------------------------------------------------
    def check_text(self, text: str) -> List[Tuple[int, int, str]]:
        """
        检查文本，返回拼写错误的信息列表。

        Args:
            text: 要检查的文本。

        Returns:
            列表，每个元素为 (start_index, end_index, word) 表示错误单词及其位置。
        """
        errors = []
        for match in re.finditer(r'\b[A-Za-z]+\b', text):
            word = match.group()
            start = match.start()
            end = match.end()
            if not self._is_correct(word):
                errors.append((start, end, word))
        return errors

    def is_text_correct(self, text: str) -> bool:
        """检查整个文本是否没有拼写错误。"""
        return len(self.check_text(text)) == 0

    # ------------------------------------------------------------------
    # 单词级别检查
    # ------------------------------------------------------------------
    def check_word(self, word: str) -> bool:
        """检查单个单词是否拼写正确。"""
        if not word.isalpha():
            return True
        return self._is_correct(word)

    def suggest(self, word: str) -> List[str]:
        """
        为错误单词提供纠正建议。

        Args:
            word: 可能拼写错误的单词。

        Returns:
            建议列表，按相关性排序。
        """
        if self.check_word(word):
            return []
        # 优先从网络获取建议
        if self._online_enabled:
            suggestions = self._get_suggestions_online(word)
            if suggestions:
                return suggestions
        # 回退：如果之前有 enchant 可用（实际未启用），这里可保留空
        return []

    # ------------------------------------------------------------------
    # 自定义词典管理
    # ------------------------------------------------------------------
    def add_to_custom(self, word: str) -> None:
        """将单词添加到自定义词典（视为正确）。"""
        self._custom_words.add(word.lower())

    def ignore_word(self, word: str) -> None:
        """本次会话忽略该单词。"""
        self._ignored_words.add(word.lower())

    def reset_ignored(self) -> None:
        """重置忽略单词列表。"""
        self._ignored_words.clear()

    # ------------------------------------------------------------------
    # 内部方法 - 网络检查与建议
    # ------------------------------------------------------------------
    def _is_correct(self, word: str) -> bool:
        """检查单词正确性（优先网络，回退本地）。"""
        lower = word.lower()
        # 忽略列表和自定义列表
        if lower in self._ignored_words or lower in self._custom_words:
            return True

        # 缓存命中
        if lower in self._cache:
            return self._cache[lower]

        # 网络检查
        if self._online_enabled:
            try:
                correct = self._check_word_online(lower)
                self._cache[lower] = correct
                return correct
            except Exception as e:
                logger.warning(f"网络词典检查失败: {e}，回退到本地词表")

        # 回退到本地基本词表
        correct = lower in _BASIC_WORDS
        self._cache[lower] = correct
        return correct

    def _check_word_online(self, word: str) -> bool:
        """
        通过 Dictionary API 检查单词是否存在。
        返回 True 表示存在（正确），False 表示不存在或出错。
        """
        url = self.DICT_API_URL.format(quote(word))
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})

        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                # 状态码 200 表示存在
                if resp.status == 200:
                    return True
                else:
                    return False
        except urllib.error.HTTPError as e:
            # 404 表示单词不存在
            if e.code == 404:
                return False
            # 其他 HTTP 错误视作网络故障，抛出让上层处理
            raise
        except Exception:
            # 连接超时、DNS 错误等视为网络故障
            raise

    def _get_suggestions_online(self, word: str) -> List[str]:
        """
        通过 Datamuse API 获取拼写建议。
        返回建议列表（可能为空）。
        """
        lower = word.lower()
        if lower in self._suggest_cache:
            return self._suggest_cache[lower]

        url = self.SUGGEST_API_URL.format(quote(word))
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})

        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode('utf-8'))
                    # Datamuse 返回 [{"word": "suggestion", "score": ...}, ...]
                    suggestions = [item.get("word", "") for item in data if item.get("word")]
                    self._suggest_cache[lower] = suggestions
                    return suggestions
                else:
                    return []
        except Exception as e:
            logger.warning(f"获取建议失败: {e}")
            return []

    # ------------------------------------------------------------------
    # 可选：启用/禁用网络检查
    # ------------------------------------------------------------------
    def set_online_enabled(self, enabled: bool) -> None:
        """启用或禁用网络词典检查（禁用时仅使用本地回退）。"""
        self._online_enabled = enabled
        # 清除缓存以强制重新检查（如果切换模式）
        self._cache.clear()
        self._suggest_cache.clear()