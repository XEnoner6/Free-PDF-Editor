"""
WPS 式页面工具的核心部分：裁剪页面、从其他 PDF 插入页面、插入空白页、替换页面。
所有修改都是 Command，通过 CommandHistory 执行，可撤销 / 重做。

来自其他文件的页面沿用合并文档时的表示方式：先用 Document.open 打开那个文件，
再把它的 Page 复制过来（Page.copy 会保留 _fitz_page，指向那个文件里的页面）。
保存时 fitz_saver.build_output 发现页面来自别的文件，就逐页 insert_pdf 复制过去。
所以那个文件必须一直开着，这里把它挂在当前文档的 _external_sources 上，
文档关闭（或保存后重新载入）时再一起关闭。
"""

from __future__ import annotations

import logging
from typing import List, Optional, Sequence

from .document import Document
from .operators import Command
from .page import Page
from . import page_geometry as pg

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 命令
# ----------------------------------------------------------------------
class SetPagesCommand(Command):
    """把文档的页面列表整体换成新的列表（插入、替换页面都用它）。撤销时换回原列表。"""

    def __init__(self, document: Document, new_pages: Sequence[Page], description: str = "页面"):
        self.document = document
        self.new_pages = list(new_pages)
        self._old_pages: Optional[List[Page]] = None
        self._description = description

    @property
    def description(self) -> str:
        return self._description

    def execute(self) -> None:
        self._old_pages = list(self.document.pages)
        self.document.pages[:] = self.new_pages
        self.document.modified = True

    def undo(self) -> None:
        if self._old_pages is not None:
            self.document.pages[:] = self._old_pages
            self.document.modified = True

    def redo(self) -> None:
        self.execute()


class SetCropCommand(Command):
    """设置（或取消）若干页面的裁剪框。crops 与 pages 一一对应，None 表示取消裁剪。"""

    def __init__(self, pages: Sequence[Page], crops: Sequence[Optional[pg.Box]],
                 description: str = "裁剪页面"):
        self.pages = list(pages)
        self.crops = list(crops)
        self._old = [getattr(p, "view_crop", None) for p in self.pages]
        self._description = description

    @property
    def description(self) -> str:
        return self._description

    @staticmethod
    def _set(page: Page, crop) -> None:
        page.view_crop = tuple(crop) if crop else None
        # 显示尺寸变了：让画布和缩略图按新尺寸重新排版、重新渲染
        page._render_size = None
        page._render_origin = (0.0, 0.0)

    def execute(self) -> None:
        for page, crop in zip(self.pages, self.crops):
            self._set(page, crop)

    def undo(self) -> None:
        for page, crop in zip(self.pages, self._old):
            self._set(page, crop)

    def redo(self) -> None:
        self.execute()


# ----------------------------------------------------------------------
# 裁剪
# ----------------------------------------------------------------------
def build_crop_command(document: Document, indices: Sequence[int], margins: Sequence[float],
                       rotation_of) -> SetCropCommand:
    """按显示方向的上右下左边距（磅，相对整页）为每一页算出裁剪框。

    rotation_of(page) 返回该页在编辑器里额外旋转的角度（显示方向）。
    边距对某页太大时抛出 ValueError（说明是第几页）。
    """
    pages, crops = [], []
    for i in indices:
        page = document.pages[i]
        try:
            crop = pg.margins_to_crop(pg.full_box(page), margins, rotation_of(page))
        except ValueError as e:
            raise ValueError(f"第 {i + 1} 页：{e}") from e
        pages.append(page)
        crops.append(crop)
    return SetCropCommand(pages, crops)


# ----------------------------------------------------------------------
# 其他文件的页面
# ----------------------------------------------------------------------
def open_source_document(path: str, password: Optional[str] = None) -> Document:
    """打开要从中取页面的 PDF。可能抛出 PasswordRequiredError。

    打开的是一份临时副本：插入的页面在保存前一直引用这个文件，
    用副本就不会占住用户的原文件（例如从正在编辑的同一个文件里插页，
    或之后要把文件另存到那个位置时，Windows 上不会因文件被占用而失败）。
    """
    import os
    import shutil
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix="pdfedit_src_", suffix=".pdf")
    os.close(fd)
    try:
        shutil.copyfile(path, tmp)
        doc = Document.open(tmp, password=password)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    doc._temp_copy = tmp
    doc._source_name = os.path.basename(path)
    return doc


def discard_source(source: Document) -> None:
    """不再需要的来源文件（用户取消了操作）：关闭并删除临时副本。"""
    import os
    try:
        source.close()
    except Exception:
        logger.debug("关闭来源文件失败", exc_info=True)
    tmp = getattr(source, "_temp_copy", None)
    if tmp:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def keep_source_alive(document: Document, source: Document) -> None:
    """来自 source 的页面已放进 document：让 source 跟 document 一起关闭。"""
    sources = getattr(document, "_external_sources", None)
    if sources is None:
        sources = []
        document._external_sources = sources
    if source not in sources:
        sources.append(source)


def copy_source_pages(source: Document, indices: Sequence[int]) -> List[Page]:
    """复制 source 中指定的页面（保留原页面引用，保存时原样复制过去）。"""
    result = []
    for i in indices:
        result.append(source.pages[i].copy())
    return result


def blank_page(width: float, height: float) -> Page:
    page = Page()
    page.media_box = (0.0, 0.0, float(width), float(height))
    return page
