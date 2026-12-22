"""
元数据编辑器：读写 PDF 文档的元数据（标题、作者、主题、关键字等）。
通过命令模式记录修改，支持撤销/重做。
"""

from __future__ import annotations
import logging
from typing import Dict, Optional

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


# 字段名 → 文档信息字典（/Info）里的键。标题、作者这些“文档属性”就存在那里，
# 保存时由 fitz_saver 写进文件；各种阅读器的“属性”窗口显示的也是它。
_INFO_KEYS = {
    FIELD_TITLE: "/Title",
    FIELD_AUTHOR: "/Author",
    FIELD_SUBJECT: "/Subject",
    FIELD_KEYWORDS: "/Keywords",
    FIELD_CREATOR: "/Creator",
    FIELD_PRODUCER: "/Producer",
}


def read_info(pdf: Optional[pikepdf.Pdf]) -> Dict[str, str]:
    """读文档属性；没有的字段是空字符串。"""
    values = {name: "" for name in _INFO_KEYS}
    if pdf is None:
        return values
    try:
        info = pdf.trailer.get("/Info")
    except Exception:
        info = None
    if info is None:
        return values
    for name, key in _INFO_KEYS.items():
        try:
            if key in info:
                values[name] = str(info[key])
        except Exception:
            logger.debug("读取文档属性 %s 失败", key, exc_info=True)
    return values


def write_info(pdf: pikepdf.Pdf, values: Dict[str, str]) -> None:
    """写文档属性；空字符串表示去掉这个字段。"""
    info = pdf.docinfo          # 文件里没有 /Info 时会新建
    for name, value in values.items():
        key = _INFO_KEYS.get(name)
        if key is None:
            continue
        if value:
            info[key] = pikepdf.String(str(value))
        elif key in info:
            del info[key]


class MetadataChangeCommand(Command):
    """修改 PDF 文档信息字典的命令。"""

    def __init__(self, pdf: pikepdf.Pdf, new_values: Dict[str, str]):
        self.pdf = pdf
        self.new_values = dict(new_values)
        # 备份当前值（第一次执行时记下）
        self.old_values: Optional[Dict[str, str]] = None

    def execute(self) -> None:
        if self.old_values is None:
            current = read_info(self.pdf)
            self.old_values = {key: current.get(key, "") for key in self.new_values}
        write_info(self.pdf, self.new_values)

    def undo(self) -> None:
        if self.old_values is not None:
            write_info(self.pdf, self.old_values)


class MetadataEditor:
    """
    提供对 PDF 文档元数据的读取与修改。
    所有修改通过命令历史执行，支持撤销。
    """

    def __init__(self, document: Document, history: CommandHistory):
        self.document = document
        self.history = history

    def get_all_metadata(self) -> Dict[str, str]:
        """返回当前文档的文档属性（标题、作者、主题、关键字、创建程序、生成程序）。"""
        if self.document.pdf is None:
            return {}
        return read_info(self.document.pdf)

    def set_fields(self, values: Dict[str, str]) -> None:
        """一次修改多个字段，算一步操作（撤销一次全部还原）。"""
        current = self.get_all_metadata()
        changed = {k: v for k, v in values.items() if k in _INFO_KEYS and (v or "") != current.get(k, "")}
        if not changed:
            return
        self.history.execute(MetadataChangeCommand(self.document.pdf, changed))
        self.document.modified = True

    def set_field(self, field: str, value: str) -> None:
        """设置单个元数据字段。"""
        self.set_fields({field: value})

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