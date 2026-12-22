"""
文档版本历史管理：支持保存当前文档的快照为历史版本，并可恢复。
版本以 PDF 字节流的形式保存在内存中，每个版本附带时间戳和可选的标签。
"""

import logging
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

    __slots__ = ("index", "label", "timestamp", "pdf_bytes", "password")

    def __init__(self, index: int, label: str, timestamp: float, pdf_bytes: bytes,
                 password: Optional[str] = None):
        self.index = index
        self.label = label
        self.timestamp = timestamp
        self.pdf_bytes = pdf_bytes
        # 保存快照时文档设了密码的话，快照本身也是加密的，恢复时要用它打开
        self.password = password


class _RestoredDocument(Document):
    """从版本快照恢复出来的文档。

    Document 打开后会一直占用它的文件（页面内容第一次用到时才解析、保存时以它为底稿），
    所以承载快照的临时文件不能一打开就删（Windows 上会报“文件正被占用”），
    要等文档不再用它时——关闭，或者另存到别处、改从新文件载入之后——才删。
    """

    _snapshot_file: Optional[Path] = None

    def _load(self, file_path: Path, *args, **kwargs) -> None:
        super()._load(file_path, *args, **kwargs)
        if self._snapshot_file is not None and Path(file_path) != self._snapshot_file:
            self._remove_snapshot_file()

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._remove_snapshot_file()

    def _remove_snapshot_file(self) -> None:
        path, self._snapshot_file = self._snapshot_file, None
        if path is not None:
            try:
                path.unlink()
            except OSError:
                logger.debug("删除版本快照的临时文件失败: %s", path, exc_info=True)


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
        password = self._get_document_password()

        if label is None:
            label = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        snapshot = VersionSnapshot(
            index=self._next_index,
            label=label,
            timestamp=time.time(),
            pdf_bytes=pdf_bytes,
            password=password,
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
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp.write(snapshot.pdf_bytes)
                tmp_path = tmp.name

            restored_doc = _RestoredDocument.open(tmp_path, snapshot.password)
            # 文档打开期间一直占用这个临时文件，不能现在删；交给文档在关闭时删除
            restored_doc._snapshot_file = restored_doc.file_path

            logger.info("恢复版本 %d (%s) 成功", snapshot.index, snapshot.label)
            return restored_doc
        except Exception as e:
            logger.exception("恢复版本 %d 失败: %s", index, e)
            if tmp_path is not None:
                Path(tmp_path).unlink(missing_ok=True)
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
        """获取当前文档的完整 PDF 字节流（含未保存的编辑），不改变文档本身。"""
        # 和正式保存走同一套写法：原来用 pikepdf 重新生成内容流的办法遇到中文等
        # 非 ASCII 文字就整个放弃，存下来的快照里没有任何编辑内容
        try:
            from .fitz_saver import render_document_bytes
        except ImportError:
            logger.warning("PyMuPDF 未安装，使用旧的全量导出生成快照（可能丢失原排版）。")
        else:
            return render_document_bytes(self.document)

        # 只导出一份副本再读回来；不能用 Document.save，它会把文档改成关联到这个临时文件
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            PDFExporter(self.document).export(Path(tmp_path))
            with open(tmp_path, "rb") as f:
                return f.read()
        finally:
            Path(tmp_path).unlink(missing_ok=True)

    def _get_document_password(self) -> Optional[str]:
        """文档设了密码时，快照也是按这个设置加密的；返回能打开它的密码。"""
        settings = getattr(self.document, "security_settings", None)
        if settings is None:
            # 没改过安全设置：快照沿用原文件的加密，用打开文件时输入的密码
            return getattr(self.document, "_open_password", None) or None
        if not settings.enabled:
            return None
        return settings.owner_password or settings.user_password or None

    def _get_snapshot_by_index(self, index: int) -> Optional[VersionSnapshot]:
        for v in self._versions:
            if v.index == index:
                return v
        return None