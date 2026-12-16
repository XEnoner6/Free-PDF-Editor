"""
AI 翻译（本地 llama-server）里不需要模型就能测的部分：拆段、编号列表的解析、导入文件的识别。
"""

import pytest

from pdf_editor.core import llm_translate as llm
from pdf_editor.core import offline_translate as ot


def test_long_paragraph_is_split_at_sentences():
    text = "This is sentence one. " * 40
    chunks = llm._chunks(text.strip(), "en")
    assert len(chunks) > 1
    assert all(c.endswith(".") for c in chunks)
    assert " ".join(chunks) == text.strip()
    assert llm._chunks("Short text.", "en") == ["Short text."]


def test_numbered_output_is_split_back_into_items():
    assert llm._parse_numbered("1. 特性\n2. 宽共模范围\n3. 可选", 3, "") == {0: "特性", 1: "宽共模范围", 2: "可选"}
    # 折成两行的一条接回去
    assert llm._parse_numbered("1. Long item that\nwraps\n2. Next", 2, " ") == {0: "Long item that wraps", 1: "Next"}
    # 模型把第 2、3 条并成了一条：第 2 条不可信（它吞了第 3 条），只留第 1 条，其余单独重翻
    assert llm._parse_numbered("1. 甲\n2. 乙丙\n", 3, "") == {0: "甲"}
    # 编号后面跟着项目符号也去掉
    assert llm._parse_numbered("1. • 服务器\n2. – 计算机", 2, "") == {0: "服务器", 1: "计算机"}


def test_numbered_list_round_trip():
    items = ["Servers", "Computers", "Power Supplies"]
    joined = llm._numbered_list(items)
    assert joined.splitlines() == ["1. Servers", "2. Computers", "3. Power Supplies"]


def test_import_rejects_unknown_files(tmp_path):
    other = tmp_path / "notes.txt"
    other.write_text("hello")
    assert llm.import_file(other) is None
    fake = tmp_path / llm.MODEL.name
    fake.write_bytes(b"0" * 1024)
    with pytest.raises(llm.LlmError):
        llm.import_file(fake)


def test_ai_missing_falls_back_or_asks(monkeypatch):
    monkeypatch.setattr(llm, "is_installed", lambda: False)
    monkeypatch.setattr(ot, "is_installed", lambda pair: False)
    old = ot.preferred_engine()
    try:
        ot.set_preferred_engine(ot.ENGINE_AI)
        assert ot.ai_wanted_but_missing()
        with pytest.raises(ot.ModelMissing) as e:
            ot.translate_blocks(["Hello world."], "zh")
        assert e.value.engine == ot.ENGINE_AI
        ot.set_preferred_engine(ot.ENGINE_FAST)
        assert not ot.ai_wanted_but_missing()
    finally:
        ot.set_preferred_engine(old)
