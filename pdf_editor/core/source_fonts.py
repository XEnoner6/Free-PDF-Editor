"""
原 PDF 嵌入字体的复用。

改动原文时，新文字优先用原文件里嵌入的那套字体来写（显示和保存都是），
这样改过的字和旁边没改的字长得一样；只有原字体里没有要用的字形
（例如子集字体里本来没出现过的汉字）时，才退回到内置字体。
"""

from __future__ import annotations

import logging
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 只有这些格式能被 PyMuPDF 重新嵌入
_USABLE_EXT = {"ttf", "otf", "cff", "pfa", "pfb", "ttc"}


def strip_subset_prefix(name: str) -> str:
    """去掉子集字体名前的六个大写字母前缀，例如 ABCDEF+SimSun → SimSun。"""
    name = (name or "").lstrip("/")
    if len(name) > 7 and name[6] == "+" and name[:6].isalpha() and name[:6].isupper():
        return name[7:]
    return name


class SourceFont:
    """原 PDF 中一种嵌入字体的引用。

    内容项被复制（撤销、复制页面）时共享同一个对象，不复制字体数据。
    字体数据第一次用到时才从原文件里读出来。
    """

    def __init__(self, doc, xrefs: Iterable[int], name: str):
        self._doc = doc
        self.xrefs: Tuple[int, ...] = tuple(xrefs)
        self.name = name
        self._loaded: Dict[int, Optional[Tuple[bytes, object]]] = {}

    def __deepcopy__(self, memo):
        return self

    def __copy__(self):
        return self

    def _load(self, xref: int):
        if xref in self._loaded:
            return self._loaded[xref]
        result = None
        try:
            import fitz
            _name, ext, _type, buf = self._doc.extract_font(xref)
            if buf and (ext or "").lower() in _USABLE_EXT:
                result = (bytes(buf), fitz.Font(fontbuffer=buf))
        except Exception:
            logger.debug("读取原嵌入字体失败 xref=%s", xref, exc_info=True)
        self._loaded[xref] = result
        return result

    def pick(self, text: str) -> Optional[Tuple[int, bytes, object]]:
        """返回能写出 text 中每个字符的 (xref, 字体数据, fitz.Font)，没有则 None。"""
        chars = {c for c in text if c not in "\r\n"}
        for xref in self.xrefs:
            loaded = self._load(xref)
            if loaded is None:
                continue
            buf, font = loaded
            try:
                if all(font.has_glyph(ord(c)) for c in chars):
                    return xref, buf, font
            except Exception:
                continue
        return None


def page_font_index(fitz_page) -> Dict[str, List[int]]:
    """页面上嵌入字体：去掉子集前缀后的名字 → xref 列表。"""
    index: Dict[str, List[int]] = {}
    try:
        for f in fitz_page.get_fonts(full=True):
            xref, ext, basefont = f[0], (f[1] or "").lower(), f[3]
            if ext not in _USABLE_EXT:
                continue
            index.setdefault(strip_subset_prefix(basefont), []).append(xref)
    except Exception:
        logger.debug("读取页面字体列表失败", exc_info=True)
    return index


def attach(item, fitz_page, index: Dict[str, List[int]], span_font: str) -> None:
    """把文字所用的原嵌入字体记到内容项上（找不到就什么都不记）。"""
    xrefs = index.get(strip_subset_prefix(span_font))
    if not xrefs:
        return
    item.source_font = SourceFont(fitz_page.parent, xrefs, strip_subset_prefix(span_font))
    # 记下当时的字体设置：用户在界面上改了字体或粗斜体，就尊重用户的选择
    item.source_style = (item.font_name, bool(item.bold), bool(item.italic))


def usable_font(item, text: Optional[str] = None):
    """该文字项此刻能否沿用原嵌入字体；能则返回 (xref, 字体数据, fitz.Font)。"""
    sf = getattr(item, "source_font", None)
    if sf is None:
        return None
    style = getattr(item, "source_style", None)
    if style != (item.font_name, bool(item.bold), bool(item.italic)):
        return None
    return sf.pick(item.text if text is None else text)
