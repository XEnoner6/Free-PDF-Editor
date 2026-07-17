"""
test_history.py - 文档版本历史模块的单元测试。
测试 VersionHistory 的保存、恢复、列表、删除、清空等功能。
"""

import pytest
from pdf_editor.core.history import VersionHistory
from pdf_editor.core.document import Document
from pdf_editor.core.page import Page
from pdf_editor.utils.geometry import Rect
from pdf_editor.core.content_items import TextItem


@pytest.fixture
def doc_with_content(empty_document):
    """返回一个包含一页并有文本的文档。"""
    doc = empty_document
    page = doc.pages[0]
    page.add_item(TextItem(text="Version 1", rect=Rect(10, 10, 100, 20)))
    return doc


@pytest.fixture
def version_history(doc_with_content):
    """创建一个版本历史管理器，绑定文档。"""
    return VersionHistory(doc_with_content, max_versions=10)


class TestSaveVersion:
    def test_save_version_initial(self, version_history):
        """首次保存版本应成功，版本计数为1。"""
        index = version_history.save_version("Initial")
        assert index == 1
        assert version_history.get_version_count() == 1

    def test_save_version_multiple(self, version_history):
        """连续保存多个版本应递增索引并保持计数。"""
        i1 = version_history.save_version("V1")
        i2 = version_history.save_version("V2")
        assert i1 == 1
        assert i2 == 2
        assert version_history.get_version_count() == 2

    def test_save_version_auto_label(self, version_history):
        """不传标签时自动使用时间戳标签。"""
        index = version_history.save_version()
        assert index == 1
        versions = version_history.list_versions()
        # 标签应包含日期时间格式
        assert ":" in versions[0]["label"]

    def test_max_versions_truncates(self, doc_with_content):
        """达到最大版本数后，最旧的版本应被移除。"""
        vh = VersionHistory(doc_with_content, max_versions=3)
        for i in range(5):
            vh.save_version(f"V{i}")
        assert vh.get_version_count() == 3
        versions = vh.list_versions()
        # 保留的应该是最后三个：索引 3,4,5
        assert versions[0]["index"] == 3
        assert versions[-1]["index"] == 5


class TestRestoreVersion:
    def test_restore_existing(self, version_history, doc_with_content):
        """恢复一个已存在的版本，应获得独立的 Document 副本。"""
        # 修改文档内容，创建版本
        doc_with_content.pages[0].content_items[0].text = "Modified"
        version_history.save_version("After modification")

        restored = version_history.restore_version(1)
        assert restored is not None
        # 恢复的文档应包含原始文本 "Version 1"
        texts = [item.text for item in restored.pages[0].content_items if isinstance(item, TextItem)]
        assert any("Version 1" in t for t in texts)
        # 恢复的文档与原文档独立
        assert restored is not doc_with_content

    def test_restore_non_existent(self, version_history):
        """恢复不存在的索引应返回 None。"""
        assert version_history.restore_version(999) is None

    def test_restore_preserves_content(self, version_history, doc_with_content):
        """恢复后文档内容应与保存时一致。"""
        page = doc_with_content.pages[0]
        # 添加更多内容
        page.add_item(TextItem(text="Extra", rect=Rect(10, 40, 80, 20)))
        version_history.save_version("Two items")
        # 再修改
        page.content_items[0].text = "Changed"
        version_history.save_version("Changed")
        restored = version_history.restore_version(1)
        # 版本1应有两个文本项
        items = [item.text for item in restored.pages[0].content_items if isinstance(item, TextItem)]
        assert len(items) == 2
        assert "Version 1" in items
        assert "Extra" in items


class TestListVersions:
    def test_list_empty(self, version_history):
        """无版本时返回空列表。"""
        assert version_history.list_versions() == []

    def test_list_returns_correct_keys(self, version_history):
        """列表项应包含 index, label, timestamp。"""
        version_history.save_version("Test")
        versions = version_history.list_versions()
        assert len(versions) == 1
        v = versions[0]
        assert "index" in v
        assert "label" in v
        assert "timestamp" in v
        assert v["index"] == 1
        assert v["label"] == "Test"

    def test_list_order(self, version_history):
        """列表应按保存顺序排列。"""
        version_history.save_version("A")
        version_history.save_version("B")
        versions = version_history.list_versions()
        assert versions[0]["label"] == "A"
        assert versions[1]["label"] == "B"


class TestDeleteVersion:
    def test_delete_existing(self, version_history):
        """删除存在的版本应减少计数。"""
        version_history.save_version("ToDelete")
        assert version_history.get_version_count() == 1
        success = version_history.delete_version(1)
        assert success is True
        assert version_history.get_version_count() == 0

    def test_delete_non_existent(self, version_history):
        """删除不存在的版本应返回 False。"""
        assert version_history.delete_version(100) is False

    def test_delete_middle_version(self, version_history):
        """删除中间的版本不影响其他版本。"""
        version_history.save_version("V1")
        version_history.save_version("V2")
        version_history.save_version("V3")
        version_history.delete_version(2)
        versions = version_history.list_versions()
        assert len(versions) == 2
        assert versions[0]["index"] == 1
        assert versions[1]["index"] == 3


class TestClear:
    def test_clear_removes_all(self, version_history):
        version_history.save_version("A")
        version_history.save_version("B")
        version_history.clear()
        assert version_history.get_version_count() == 0
        # 下一次保存的索引重新从1开始
        version_history.save_version("New")
        assert version_history.list_versions()[0]["index"] == 1