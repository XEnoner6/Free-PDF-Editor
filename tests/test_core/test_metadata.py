"""
test_metadata.py - 文档元数据模块的单元测试。
测试 MetadataEditor 对标题、作者、主题、关键字等字段的读取与设置，以及撤销/重做。
"""

import pytest
from pdf_editor.core.metadata import MetadataEditor, MetadataChangeCommand
from pdf_editor.core.operators import CommandHistory


@pytest.fixture
def metadata_editor(loaded_document, history):
    """创建一个 MetadataEditor 实例，绑定已加载的 PDF 和历史。"""
    return MetadataEditor(loaded_document, history)


class TestGetMetadata:
    def test_get_all_metadata_returns_dict(self, metadata_editor):
        """获取全部元数据应返回字典，至少包含一些默认字段。"""
        meta = metadata_editor.get_all_metadata()
        assert isinstance(meta, dict)
        # 常见字段应该存在（即使为空）
        for key in ("title", "author", "subject", "keywords"):
            assert key in meta

    def test_initial_metadata_empty(self, metadata_editor):
        """刚创建的 PDF 元数据应为空字符串或默认值。"""
        meta = metadata_editor.get_all_metadata()
        assert meta.get("title") == ""
        assert meta.get("author") == ""


class TestSetMetadata:
    def test_set_title(self, metadata_editor, history):
        """设置标题并验证。"""
        metadata_editor.set_title("Test Document")
        meta = metadata_editor.get_all_metadata()
        assert meta["title"] == "Test Document"
        assert history.can_undo

    def test_set_author(self, metadata_editor, history):
        metadata_editor.set_author("John Doe")
        meta = metadata_editor.get_all_metadata()
        assert meta["author"] == "John Doe"

    def test_set_subject(self, metadata_editor, history):
        metadata_editor.set_subject("Testing")
        meta = metadata_editor.get_all_metadata()
        assert meta["subject"] == "Testing"

    def test_set_keywords(self, metadata_editor, history):
        metadata_editor.set_keywords("pdf, editor, test")
        meta = metadata_editor.get_all_metadata()
        assert meta["keywords"] == "pdf, editor, test"

    def test_set_creator_producer(self, metadata_editor, history):
        metadata_editor.set_creator("My App")
        metadata_editor.set_producer("PDF Editor 0.1")
        meta = metadata_editor.get_all_metadata()
        assert meta["creator"] == "My App"
        assert meta["producer"] == "PDF Editor 0.1"

    def test_set_field_no_change(self, metadata_editor, history):
        """设置与当前值相同的元数据不应产生命令。"""
        # 先清空历史？Fixture 的历史可能已有其他命令，但我们只检查历史长度增加
        undo_count_before = len(history._undo_stack)
        metadata_editor.set_title("")  # 本来为空
        # 没有变化，不应有命令
        assert len(history._undo_stack) == undo_count_before

    def test_undo_set_title(self, metadata_editor, history):
        """撤销标题修改应恢复原值。"""
        metadata_editor.set_title("New Title")
        history.undo()
        meta = metadata_editor.get_all_metadata()
        assert meta["title"] == ""

    def test_undo_set_multiple_fields(self, metadata_editor, history):
        """连续设置多个字段后撤销应逐步恢复。"""
        metadata_editor.set_title("Title1")
        metadata_editor.set_author("Author1")
        metadata_editor.set_subject("Subject1")
        history.undo()
        meta = metadata_editor.get_all_metadata()
        assert meta["subject"] == ""  # 最后设置的被撤销
        history.undo()
        assert meta["author"] == ""
        history.undo()
        assert meta["title"] == ""

    def test_metadata_persists_after_save(self, metadata_editor, tmp_path, loaded_document):
        """修改元数据后保存，重新打开验证元数据已持久化。"""
        metadata_editor.set_title("Persisted Title")
        metadata_editor.set_author("Persisted Author")

        out_path = tmp_path / "meta_test.pdf"
        loaded_document.save(out_path, incremental=False)

        from pdf_editor.core.document import Document
        reopened = Document.open(out_path)
        reopened_meta = MetadataEditor(reopened, CommandHistory())
        meta = reopened_meta.get_all_metadata()
        assert meta["title"] == "Persisted Title"
        assert meta["author"] == "Persisted Author"
        reopened.close()