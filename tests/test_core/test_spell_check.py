"""
test_spell_check.py - 拼写检查模块的单元测试。
测试 SpellChecker 的文本检查、单词检查、建议、自定义词典和忽略词功能。
由于 enchant 可能未安装，测试同时覆盖回退模式和模拟 enchant 模式。
"""

import pytest
from pdf_editor.core.spell_checks import SpellChecker, HAS_ENCHANT, _BASIC_WORDS


@pytest.fixture
def spell_checker():
    """创建一个默认语言 (en_US) 的拼写检查器。"""
    return SpellChecker(language="en_US")


class TestInitialization:
    def test_default_language(self, spell_checker):
        """默认初始化应成功创建实例。"""
        assert spell_checker._language == "en_US"
        # enchant 可用时 _dict 可能非 None，否则为 None
        # 但实例化不应抛出异常
        assert isinstance(spell_checker, SpellChecker)

    def test_custom_language(self):
        """指定语言进行初始化。"""
        # 使用 en_GB，可能词典不存在但应回退
        checker = SpellChecker(language="en_GB")
        assert checker._language == "en_GB"


class TestCheckText:
    def test_correct_text_no_errors(self, spell_checker):
        """正确的英文文本应返回空错误列表。"""
        # "hello world" 在基本词集中存在
        text = "hello world"
        errors = spell_checker.check_text(text)
        assert errors == []

    def test_incorrect_text_returns_errors(self, spell_checker):
        """包含拼写错误的文本应返回错误列表（位置和单词）。"""
        # 使用一个不在基本词集中的单词
        text = "hello wrld"
        errors = spell_checker.check_text(text)
        # 预期 "wrld" 是错误
        assert len(errors) == 1
        start, end, word = errors[0]
        assert word == "wrld"
        assert text[start:end] == "wrld"

    def test_multiple_errors(self, spell_checker):
        """多个拼写错误应全部返回。"""
        text = "abrakadabra and alohomora"
        errors = spell_checker.check_text(text)
        # 两个单词均不在基本词集
        assert len(errors) == 2
        words = [e[2] for e in errors]
        assert "abrakadabra" in words
        assert "alohomora" in words

    def test_empty_text(self, spell_checker):
        """空字符串应无错误。"""
        assert spell_checker.check_text("") == []

    def test_non_alpha_words_ignored(self, spell_checker):
        """非纯字母单词应被忽略（数字、符号）。"""
        text = "test123 !! hello@"
        errors = spell_checker.check_text(text)
        # 只有 "hello" 是单词，应在词表中（假设存在）
        assert len(errors) == 0

    def test_case_insensitivity(self, spell_checker):
        """大小写不应影响检查结果。"""
        text = "HeLLo World"
        errors = spell_checker.check_text(text)
        assert len(errors) == 0

    def test_with_ignored_word(self, spell_checker):
        """忽略列表中的单词应视为正确。"""
        spell_checker.ignore_word("wrld")
        text = "hello wrld"
        errors = spell_checker.check_text(text)
        assert errors == []

    def test_with_custom_word(self, spell_checker):
        """添加到自定义词典的单词应视为正确。"""
        spell_checker.add_to_custom("customword")
        text = "customword is here"
        errors = spell_checker.check_text(text)
        assert errors == []

    def test_ignored_word_reset(self, spell_checker):
        """重置忽略列表后单词应再次被标记为错误。"""
        spell_checker.ignore_word("wrld")
        spell_checker.reset_ignored()
        text = "hello wrld"
        errors = spell_checker.check_text(text)
        assert len(errors) == 1
        assert errors[0][2] == "wrld"


class TestIsTextCorrect:
    def test_correct_text_returns_true(self, spell_checker):
        assert spell_checker.is_text_correct("hello world") is True

    def test_incorrect_text_returns_false(self, spell_checker):
        assert spell_checker.is_text_correct("wrld") is False


class TestCheckWord:
    def test_correct_word(self, spell_checker):
        assert spell_checker.check_word("hello") is True

    def test_incorrect_word(self, spell_checker):
        assert spell_checker.check_word("wrold") is False

    def test_non_alpha_word_always_true(self, spell_checker):
        """非纯字母单词直接返回 True。"""
        assert spell_checker.check_word("123") is True
        assert spell_checker.check_word("ab@c") is True


class TestSuggest:
    def test_correct_word_returns_empty(self, spell_checker):
        """正确单词的建议列表为空。"""
        assert spell_checker.suggest("hello") == []

    def test_incorrect_word_suggestions(self, spell_checker):
        """错误单词在回退模式下返回空列表；若 enchant 可用则可能返回建议。"""
        # 我们不测试具体建议内容，只测试方法不报错且返回列表
        suggestions = spell_checker.suggest("wrold")
        assert isinstance(suggestions, list)
        # 在回退模式下预期为空
        if not HAS_ENCHANT:
            assert suggestions == []
        # 若 enchant 可用，也可能有建议，这里不做强断言

    def test_incorrect_word_after_custom(self, spell_checker):
        """添加到自定义词典后，单词变为正确，建议为空。"""
        spell_checker.add_to_custom("wrold")
        assert spell_checker.suggest("wrold") == []


class TestEnchantIntegration:
    """当 enchant 可用时进行更深入的测试；不可用则跳过。"""
    @pytest.mark.skipif(not HAS_ENCHANT, reason="enchant 未安装")
    def test_enchant_check(self):
        checker = SpellChecker("en_US")
        # 常见拼写错误
        errors = checker.check_text("colorful")
        # 如果没有 "colorful" 在词典中，可能被标记
        # 但美式拼写 "colorful" 应该是正确的，不做精确断言
        assert isinstance(errors, list)

    @pytest.mark.skipif(not HAS_ENCHANT, reason="enchant 未安装")
    def test_enchant_suggestions_not_empty(self):
        checker = SpellChecker("en_US")
        sug = checker.suggest("helo")
        # 应该包含 "hello" 或类似建议
        assert len(sug) > 0
        assert "hello" in sug