"""
文档版本历史管理：支持保存当前文档的快照为历史版本，并可恢复。
版本以 PDF 字节流的形式保存在内存中，每个版本附带时间戳和可选的标签。
"""

import logging
import io
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .document import Document
from .exporter import PDFExporter

logger = logging.getLogger(__name__)


class VersionSnapshot:
    """单个版本快照。"""

    __slots__ = ("index", "label", "timestamp", "pdf_bytes")

    def __init__(self, index: int, label: str, timestamp: float, pdf_bytes: bytes):
        self.index = index
        self.label = label
        self.timestamp = timestamp
        self.pdf_bytes = pdf_bytes


class VersionHistory:
    """
    管理文档的多个历史版本。

    每个版本保存为内存中的 PDF 字节流，可用于恢复到任意过去状态。
    版本保存在内存中，不写入磁盘（可在将来扩展为磁盘存储）。
    """

    def __init__(self, document: Document, max_versions: int = 50):
        """
        Args:
            document: 需要跟踪版本的文档。
            max_versions: 最大保留版本数，超出后自动移除最旧版本。
        """
        self.document = document
        self.max_versions = max_versions
        self._versions: List[VersionSnapshot] = []
        self._next_index = 1

    # ------------------------------------------------------------------
    # 保存版本
    # ------------------------------------------------------------------
    def save_version(self, label: Optional[str] = None) -> int:
        """
        保存当前文档状态为一个新版本。

        Args:
            label: 可选的版本标签，默认使用时间字符串。

        Returns:
            新版本的索引（唯一标识）。
        """
        # 生成当前文档的 PDF 字节流
        pdf_bytes = self._get_document_bytes()

        if label is None:
            label = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        snapshot = VersionSnapshot(
            index=self._next_index,
            label=label,
            timestamp=time.time(),
            pdf_bytes=pdf_bytes,
        )
        self._next_index += 1

        self._versions.append(snapshot)

        # 限制版本数量
        while len(self._versions) > self.max_versions:
            removed = self._versions.pop(0)
            logger.debug("移除旧版本 %d (%s)", removed.index, removed.label)

        logger.info("保存版本 %d (%s)，当前共 %d 个版本", snapshot.index, snapshot.label, len(self._versions))
        return snapshot.index

    # ------------------------------------------------------------------
    # 获取版本信息
    # ------------------------------------------------------------------
    def list_versions(self) -> List[Dict[str, object]]:
        """
        返回所有版本的摘要信息列表。

        Returns:
            每个元素包含 keys: index, label, timestamp
        """
        return [
            {
                "index": v.index,
                "label": v.label,
                "timestamp": v.timestamp,
            }
            for v in self._versions
        ]

    def get_version_count(self) -> int:
        return len(self._versions)

    # ------------------------------------------------------------------
    # 恢复版本
    # ------------------------------------------------------------------
    def restore_version(self, index: int) -> Optional[Document]:
        """
        恢复指定索引的版本，返回一个新的 Document 对象，原文档不受影响。

        Args:
            index: 版本索引。

        Returns:
            恢复后的 Document 实例，若未找到索引返回 None。
        """
        snapshot = self._get_snapshot_by_index(index)
        if snapshot is None:
            logger.warning("版本索引 %d 不存在", index)
            return None

        # 将字节流写入临时文件，然后打开为 Document
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp.write(snapshot.pdf_bytes)
                tmp_path = tmp.name

            restored_doc = Document.open(tmp_path)
            # 删除临时文件（Document.open 已完全读取到内存，可以安全删除）
            Path(tmp_path).unlink(missing_ok=True)

            logger.info("恢复版本 %d (%s) 成功", snapshot.index, snapshot.label)
            return restored_doc
        except Exception as e:
            logger.exception("恢复版本 %d 失败: %s", index, e)
            return None

    # ------------------------------------------------------------------
    # 删除版本
    # ------------------------------------------------------------------
    def delete_version(self, index: int) -> bool:
        """删除指定索引的版本。"""
        snapshot = self._get_snapshot_by_index(index)
        if snapshot is None:
            return False
        self._versions.remove(snapshot)
        logger.info("删除版本 %d", index)
        return True

    def clear(self):
        """清空所有版本。"""
        self._versions.clear()
        self._next_index = 1
        logger.info("已清空所有版本")

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------
    def _get_document_bytes(self) -> bytes:
        """获取当前文档的完整 PDF 字节流（全量保存）。"""
        # 优先尝试增量保存方式导出（包含最新编辑）
        # 直接使用 pikepdf 保存到内存流
        try:
            buf = io.BytesIO()
            # 确保文档修改已应用到底层 PDF 对象
            self.document._apply_edits_to_pikepdf()
            self.document.pdf.save(buf)
            return buf.getvalue()
        except Exception as e:
            logger.warning("增量保存到内存失败: %s，尝试全量导出", e)
            # 回退到使用临时文件的全量保存
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp_path = tmp.name
            try:
                self.document.save(tmp_path, incremental=False)
                with open(tmp_path, "rb") as f:
                    return f.read()
            finally:
                Path(tmp_path).unlink(missing_ok=True)

    def _get_snapshot_by_index(self, index: int) -> Optional[VersionSnapshot]:
        for v in self._versions:
            if v.index == index:
                return v
        return None