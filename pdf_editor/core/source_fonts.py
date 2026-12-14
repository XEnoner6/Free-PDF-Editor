"""
原 PDF 嵌入字体的复用。

改动原文时，新文字优先用原文件里嵌入的那套字体来写（显示和保存都是），
这样改过的字和旁边没改的字长得一样；只有原字体里没有要用的字形
（例如子集字体里本来没出现过的汉字）时，才退回到内置字体。
"""

from __future__ import annotations

import logging
import re
import zlib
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


class FontChoice:
    """一次选字体的结果：原文件嵌入字体，或系统里同名的完整字体。"""

    def __init__(self, key: str, font, buffer: Optional[bytes] = None,
                 file: Optional[str] = None, qt_family: Optional[str] = None):
        self.key = key              # 唯一标识，用来给写入 PDF 的字体起名
        self.font = font            # fitz.Font，用来量字宽
        self.buffer = buffer        # 嵌入字体的数据
        self.file = file            # 系统字体文件路径
        self.qt_family = qt_family  # 系统字体在 Qt 里的名字（嵌入字体为 None）


_STYLE_SUFFIX = re.compile(r"(PSMT|MT|PS)$", re.I)
_sys_index: Optional[Dict[str, List[Tuple[str, str, bool, bool]]]] = None


def _norm(name: str) -> str:
    return re.sub(r"[\s\-_,]", "", name or "").lower()


def _system_fonts() -> Dict[str, List[Tuple[str, str, bool, bool]]]:
    """系统已安装字体：规范化的名字 → [(文件, Qt 字体名, 粗体, 斜体)]。"""
    global _sys_index
    if _sys_index is None:
        _sys_index = {}
        try:
            from matplotlib import font_manager
            for f in font_manager.fontManager.ttflist:
                weight = f.weight if isinstance(f.weight, int) else (700 if "bold" in str(f.weight) else 400)
                _sys_index.setdefault(_norm(f.name), []).append(
                    (f.fname, f.name, weight >= 600, f.style in ("italic", "oblique")))
        except Exception:
            logger.debug("读取系统字体列表失败", exc_info=True)
    return _sys_index


def _system_candidates(pdf_name: str) -> List[Tuple[str, str]]:
    """按 PDF 里的字体名（如 TimesNewRomanPS-BoldMT、MicrosoftYaHei）找系统里的同一字体。"""
    name = strip_subset_prefix(pdf_name)
    m = re.match(r"^(.*?)[-,](.*)$", name)
    base, style = (m.group(1), m.group(2)) if m else (name, "")
    style_l = (style or "").lower()
    want_bold = "bold" in style_l or "black" in style_l or "heavy" in style_l
    want_italic = "italic" in style_l or "oblique" in style_l
    index = _system_fonts()
    keys = [_norm(name), _norm(base), _norm(_STYLE_SUFFIX.sub("", base))]
    for key in keys:
        entries = index.get(key)
        if not entries:
            continue
        entries = sorted(entries, key=lambda e: (e[2] != want_bold) + (e[3] != want_italic))
        return [(e[0], e[1]) for e in entries]
    return []


class SourceFont:
    """原 PDF 中一种嵌入字体的引用。

    内容项被复制（撤销、复制页面）时共享同一个对象，不复制字体数据。
    字体数据第一次用到时才从原文件里读出来。
    """

    def __init__(self, doc, xrefs: Iterable[int], name: str):
        self._doc = doc
        self.xrefs: Tuple[int, ...] = tuple(xrefs)
        self.name = name
        self._loaded: Dict[object, Optional[FontChoice]] = {}

    def __deepcopy__(self, memo):
        return self

    def __copy__(self):
        return self

    def _load_embedded(self, xref: int) -> Optional[FontChoice]:
        if xref in self._loaded:
            return self._loaded[xref]
        result = None
        try:
            import fitz
            _name, ext, _type, buf = self._doc.extract_font(xref)
            if buf and (ext or "").lower() in _USABLE_EXT:
                buf = bytes(buf)
                result = FontChoice(f"E{zlib.crc32(buf) & 0xFFFFFF:06x}", fitz.Font(fontbuffer=buf),
                                    buffer=buf)
        except Exception:
            logger.debug("读取原嵌入字体失败 xref=%s", xref, exc_info=True)
        self._loaded[xref] = result
        return result

    def _load_system(self, path: str, family: str) -> Optional[FontChoice]:
        key = ("sys", path)
        if key in self._loaded:
            return self._loaded[key]
        result = None
        try:
            import fitz
            result = FontChoice(f"S{zlib.crc32(path.encode('utf-8')) & 0xFFFFFF:06x}",
                                fitz.Font(fontfile=path), file=path, qt_family=family)
        except Exception:
            logger.debug("读取系统字体失败 %s", path, exc_info=True)
        self._loaded[key] = result
        return result

    @staticmethod
    def _covers(choice: Optional[FontChoice], chars) -> bool:
        if choice is None:
            return False
        try:
            return all(choice.font.has_glyph(ord(c)) for c in chars)
        except Exception:
            return False

    def pick(self, text: str) -> Optional[FontChoice]:
        """选一种能写出 text 每个字的字体：先用原文件嵌入的那份；
        嵌入的是子集、缺了要用的字时，再找系统里装着的同一字体（完整版）。"""
        chars = {c for c in text if c not in "\r\n"}
        for xref in self.xrefs:
            choice = self._load_embedded(xref)
            if self._covers(choice, chars):
                return choice
        for path, family in _system_candidates(self.name)[:3]:
            choice = self._load_system(path, family)
            if self._covers(choice, chars):
                return choice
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


def usable_font(item, text: Optional[str] = None) -> Optional[FontChoice]:
    """该文字项此刻能否沿用原字体；能则返回选中的字体。"""
    sf = getattr(item, "source_font", None)
    if sf is None:
        return None
    style = getattr(item, "source_style", None)
    if style != (item.font_name, bool(item.bold), bool(item.italic)):
        return None
    return sf.pick(item.text if text is None else text)
