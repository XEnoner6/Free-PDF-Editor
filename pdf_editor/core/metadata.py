"""
元数据编辑器：读写 PDF 文档的元数据（标题、作者、主题、关键字等）。
通过命令模式记录修改，支持撤销/重做。
"""

from __future__ import annotations
import logging
from typing import Any, Dict, Optional

import pikepdf

from .document import Document
from .operators import Command, CommandHistory

logger = logging.getLogger(__name__)

# 常见元数据字段映射（XMP 命名空间可以不同，这里仅处理简单文档信息字典）
# pikepdf 使用 .docinfo 获取基本信息，还可使用 XMP 元数据，此处以 docinfo 为主。
FIELD_TITLE = "title"
FIELD_AUTHOR = "author"
FIELD_SUBJECT = "subject"
FIELD_KEYWORDS = "keywords"
FIELD_CREATOR = "creator"
FIELD_PRODUCER = "producer"


class MetadataChangeCommand(Command):
    """修改 PDF 文档信息字典的命令。"""

    def __init__(self, pdf: pikepdf.Pdf, new_values: Dict[str, str]):
        self.pdf = pdf
        self.new_values = new_values
        # 备份当前值
        self.old_values: Dict[str, str] = {}

    def execute(self) -> None:
        if not self.old_values:
            # 保存当前状态
            with self.pdf.open_metadata() as meta:
                # 兼容 pikepdf 5.x 的 API
                for key in self.new_values:
                    try:
                        self.old_values[key] = str(meta.get(key, ""))
                    except Exception:
                        self.old_values[key] = ""

        # 应用新值
        with self.pdf.open_metadata(set_pikepdf_as_editor=False) as meta:
            for key, value in self.new_values.items():
                meta[key] = value

    def undo(self) -> None:
        with self.pdf.open_metadata(set_pikepdf_as_editor=False) as meta:
            for key, value in self.old_values.items():
                meta[key] = value


class MetadataEditor:
    """
    提供对 PDF 文档元数据的读取与修改。
    所有修改通过命令历史执行，支持撤销。
    """

    def __init__(self, document: Document, history: CommandHistory):
        self.document = document
        self.history = history

    def get_all_metadata(self) -> Dict[str, str]:
        """返回当前文档的所有元数据字段（仅常见的 docinfo 字段）。"""
        if self.document.pdf is None:
            return {}
        meta: Dict[str, str] = {}
        with self.document.pdf.open_metadata() as pdf_meta:
            # 提取常用字段
            for key in (FIELD_TITLE, FIELD_AUTHOR, FIELD_SUBJECT, FIELD_KEYWORDS,
                        FIELD_CREATOR, FIELD_PRODUCER):
                try:
                    val = pdf_meta.get(key)
                    meta[key] = str(val) if val else ""
                except Exception:
                    meta[key] = ""
        return meta

    def set_field(self, field: str, value: str) -> None:
        """设置单个元数据字段。"""
        current = self.get_all_metadata()
        new = current.copy()
        new[field] = value
        if new == current:
            return
        cmd = MetadataChangeCommand(self.document.pdf, new)
        self.history.execute(cmd)

    def set_title(self, title: str) -> None:
        self.set_field(FIELD_TITLE, title)

    def set_author(self, author: str) -> None:
        self.set_field(FIELD_AUTHOR, author)

    def set_subject(self, subject: str) -> None:
        self.set_field(FIELD_SUBJECT, subject)

    def set_keywords(self, keywords: str) -> None:
        self.set_field(FIELD_KEYWORDS, keywords)

    def set_creator(self, creator: str) -> None:
        self.set_field(FIELD_CREATOR, creator)

    def set_producer(self, producer: str) -> None:
        self.set_field(FIELD_PRODUCER, producer)