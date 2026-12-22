"""
自动保存与崩溃恢复：后台定时将文档保存到临时文件，
并在下次启动时检测未清理的恢复文件，提供恢复能力。
"""

import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional

from .document import Document

logger = logging.getLogger(__name__)


class AutoSaver:
    """
    管理文档的自动保存，支持崩溃恢复。

    用法示例:
        saver = AutoSaver(document, interval=120)
        saver.start()
        # ... 编辑操作 ...
        saver.stop()
        saver.cleanup()          # 正常关闭时清理临时文件

        # 崩溃后恢复:
        doc = AutoSaver.recover_last_session(Path('/tmp'))
    """

    # 恢复文件命名规则
    RECOVERY_PREFIX = "~pdfeditor_autosave_"
    RECOVERY_SUFFIX = ".pdf"

    def __init__(
        self,
        document: Document,
        interval: int = 300,
        temp_dir: Optional[str] = None,
        on_saved_callback: Optional[Callable] = None,
    ):
        """
        Args:
            document: 需要自动保存的文档对象。
            interval: 自动保存间隔（秒），默认 5 分钟，最小 10 秒。
            temp_dir: 临时文件存放目录，未指定则使用文档所在目录或系统临时目录。
            on_saved_callback: 每次自动保存成功后调用的回调函数。
        """
        self.document = document
        self.interval = max(10, interval)
        self.on_saved = on_saved_callback

        # 决定临时目录
        if temp_dir:
            self._temp_dir = Path(temp_dir)
        elif document.file_path:
            self._temp_dir = document.file_path.parent
        else:
            self._temp_dir = Path(os.getenv("TMPDIR", "/tmp"))
        self._temp_dir.mkdir(parents=True, exist_ok=True)

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 后台保存
    # ------------------------------------------------------------------
    def _get_recovery_path(self) -> Path:
        """生成基于文档对象 id 的恢复文件路径。"""
        doc_id = id(self.document)
        return self._temp_dir / f"{self.RECOVERY_PREFIX}{doc_id}{self.RECOVERY_SUFFIX}"

    def _do_save(self, hooks=None):
        """执行一次自动保存（仅当文档被修改）。"""
        if not self.document.modified:
            return
        recovery_path = self._get_recovery_path()
        try:
            # 只写一份副本，不改变文档当前路径、页面和“已修改”状态。
            # compact=False：恢复文件只要能打开就行，大文件只追加改动，不整个重写
            self.document.write_copy(recovery_path, hooks=hooks, compact=False)
            logger.info(f"自动保存成功: {recovery_path}")
            if self.on_saved:
                self.on_saved()
        except Exception as e:
            logger.error(f"自动保存失败: {e}")

    def _run_loop(self):
        """后台线程的主循环。"""
        while self._running:
            time.sleep(self.interval)
            if self._running:  # 可能在等待过程中被停止
                with self._lock:
                    self._do_save()

    # ------------------------------------------------------------------
    # 启动/停止
    # ------------------------------------------------------------------
    def start(self):
        """启动自动保存后台线程。"""
        if self._running:
            return
        # 不再开后台线程：PDF 渲染库不能跨线程同时使用，定时由主窗口的 QTimer 负责
        self._running = True
        logger.info("自动保存已启动，间隔 %.1f 秒（由界面定时器触发）", self.interval)

    def stop(self):
        """停止自动保存后台线程。"""
        self._running = False
        logger.info("自动保存已停止")

    def save_now(self, hooks=None):
        """手动触发一次即时保存。hooks 见 fitz_saver.SaveHooks（界面用它在复制大文件时保持响应）。"""
        self._do_save(hooks)

    # ------------------------------------------------------------------
    # 恢复文件清理
    # ------------------------------------------------------------------
    def cleanup(self):
        """删除当前文档对应的恢复文件（正常退出时调用）。"""
        recovery_path = self._get_recovery_path()
        if recovery_path.exists():
            recovery_path.unlink()
            logger.info("已清除恢复文件: %s", recovery_path)

    # ------------------------------------------------------------------
    # 崩溃恢复（类方法，不依赖实例）
    # ------------------------------------------------------------------
    @classmethod
    def recover_last_session(cls, directory: Path) -> Optional[Document]:
        """
        在指定目录中查找最近一次自动保存的文档并恢复。

        Args:
            directory: 搜索恢复文件的目录。

        Returns:
            恢复的 Document 对象，若没有恢复文件则返回 None。
        """
        files = cls.list_recovery_files(directory)
        if not files:
            return None

        latest = files[0]
        try:
            doc = Document.open(latest)
            # 恢复的文档不关联原始路径，标记为已修改
            doc.file_path = None
            doc.modified = True
            logger.info("已从 %s 恢复文档", latest)
            return doc
        except Exception as e:
            logger.error("恢复文档失败: %s", e)
            return None

    @classmethod
    def list_recovery_files(cls, directory: Path) -> List[Path]:
        """
        列出目录中所有未清理的恢复文件（按修改时间降序）。

        Args:
            directory: 搜索目录。

        Returns:
            Path 列表。
        """
        if not directory.exists():
            return []
        pattern = f"{cls.RECOVERY_PREFIX}*{cls.RECOVERY_SUFFIX}"
        files = sorted(
            directory.glob(pattern),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        return files