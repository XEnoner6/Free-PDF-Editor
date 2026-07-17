"""
test_autosave.py - 自动保存模块的单元测试。
测试 AutoSaver 的启动、停止、手动保存、清理、崩溃恢复等功能。
"""

import pytest
import time
import threading
import os
from pathlib import Path
from pdf_editor.core.autosave import AutoSaver
from pdf_editor.core.document import Document


@pytest.fixture
def temp_dir(tmp_path):
    """返回临时目录。"""
    return tmp_path


@pytest.fixture
def doc_with_path(loaded_document, tmp_path):
    """返回一个已关联文件路径的文档。"""
    out = tmp_path / "doc.pdf"
    loaded_document.save(out)
    loaded_document.modified = False
    return loaded_document


@pytest.fixture
def doc_without_path(empty_document):
    """返回一个未关联文件路径的文档。"""
    return empty_document


class TestAutoSaverInit:
    def test_creates_with_document(self, doc_with_path, temp_dir):
        saver = AutoSaver(doc_with_path, interval=60, temp_dir=str(temp_dir))
        assert saver.document is doc_with_path
        assert saver.interval == 60

    def test_uses_document_path_as_temp_dir(self, doc_with_path):
        """未指定 temp_dir 时，使用文档所在目录。"""
        saver = AutoSaver(doc_with_path, interval=60)
        assert saver._temp_dir == doc_with_path.file_path.parent

    def test_default_temp_dir_for_new_doc(self, doc_without_path):
        """未指定路径且无文档路径时，使用系统临时目录。"""
        saver = AutoSaver(doc_without_path, interval=60)
        # 应该指向系统的临时目录或默认
        expected = Path(os.getenv("TMPDIR", "/tmp"))
        assert saver._temp_dir == expected


class TestRecoveryPath:
    def test_recovery_path_generation(self, doc_with_path, temp_dir):
        saver = AutoSaver(doc_with_path, interval=60, temp_dir=str(temp_dir))
        path = saver._get_recovery_path()
        assert path.name.startswith(AutoSaver.RECOVERY_PREFIX)
        assert path.name.endswith(AutoSaver.RECOVERY_SUFFIX)

    def test_recovery_path_id_dependent(self, doc_with_path, temp_dir):
        saver1 = AutoSaver(doc_with_path, interval=60, temp_dir=str(temp_dir))
        saver2 = AutoSaver(doc_with_path, interval=60, temp_dir=str(temp_dir))
        assert saver1._get_recovery_path() != saver2._get_recovery_path()


class TestManualSave:
    def test_save_now_creates_file(self, doc_with_path, temp_dir):
        doc_with_path.modified = True
        saver = AutoSaver(doc_with_path, interval=3600, temp_dir=str(temp_dir))
        saver.save_now()
        recovery = saver._get_recovery_path()
        assert recovery.exists()

    def test_save_now_without_modification(self, doc_with_path, temp_dir):
        doc_with_path.modified = False
        saver = AutoSaver(doc_with_path, interval=3600, temp_dir=str(temp_dir))
        saver.save_now()
        recovery = saver._get_recovery_path()
        # 没有修改不应生成文件
        assert not recovery.exists()


class TestAutoSaveThread:
    def test_start_and_stop(self, doc_with_path, temp_dir):
        saver = AutoSaver(doc_with_path, interval=1, temp_dir=str(temp_dir))
        assert not saver._running
        saver.start()
        assert saver._running
        time.sleep(0.3)  # 等待一次自动保存
        saver.stop()
        assert not saver._running

    def test_autosave_triggers_on_modification(self, doc_with_path, temp_dir):
        saver = AutoSaver(doc_with_path, interval=1, temp_dir=str(temp_dir))
        doc_with_path.modified = True
        saver.start()
        time.sleep(0.3)
        saver.stop()
        recovery = saver._get_recovery_path()
        assert recovery.exists()

    def test_callback_invoked(self, doc_with_path, temp_dir):
        calls = []
        saver = AutoSaver(
            doc_with_path, interval=1, temp_dir=str(temp_dir),
            on_saved_callback=lambda: calls.append(1)
        )
        doc_with_path.modified = True
        saver.start()
        time.sleep(0.3)
        saver.stop()
        assert len(calls) >= 1


class TestCleanup:
    def test_cleanup_removes_recovery_file(self, doc_with_path, temp_dir):
        doc_with_path.modified = True
        saver = AutoSaver(doc_with_path, interval=60, temp_dir=str(temp_dir))
        saver.save_now()
        recovery = saver._get_recovery_path()
        assert recovery.exists()
        saver.cleanup()
        assert not recovery.exists()


class TestRecovery:
    def test_recover_last_session_no_files(self, temp_dir):
        """目录下无恢复文件应返回 None。"""
        doc = AutoSaver.recover_last_session(temp_dir)
        assert doc is None

    def test_recover_last_session_with_file(self, doc_with_path, temp_dir):
        """创建恢复文件后应能恢复文档。"""
        saver = AutoSaver(doc_with_path, interval=60, temp_dir=str(temp_dir))
        doc_with_path.modified = True
        saver.save_now()
        recovered = AutoSaver.recover_last_session(temp_dir)
        assert recovered is not None
        assert isinstance(recovered, Document)
        # 恢复的文档应无关联路径，标记为已修改
        assert recovered.file_path is None
        assert recovered.modified is True
        recovered.close()

    def test_list_recovery_files(self, doc_with_path, temp_dir):
        """列出恢复文件。"""
        saver = AutoSaver(doc_with_path, interval=60, temp_dir=str(temp_dir))
        doc_with_path.modified = True
        saver.save_now()
        files = AutoSaver.list_recovery_files(temp_dir)
        assert len(files) >= 1
        assert all(f.name.startswith(AutoSaver.RECOVERY_PREFIX) for f in files)