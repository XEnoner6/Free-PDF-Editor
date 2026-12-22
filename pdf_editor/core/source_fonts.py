"""
原 PDF 嵌入字体的复用。

改动原文时，新文字优先用原文件里嵌入的那套字体来写（显示和保存都是），
这样改过的字和旁边没改的字长得一样；只有原字体里没有要用的字形
（例如子集字体里本来没出现过的汉字）时，才退回到内置字体。
"""

from __future__ import annotations

import logging
import re
import threading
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
                 file: Optional[str] = None, qt_family: Optional[str] = None,
                 bold: bool = False, italic: bool = False):
        self.key = key              # 唯一标识，用来给写入 PDF 的字体起名
        self.font = font            # fitz.Font，用来量字宽
        self.buffer = buffer        # 嵌入字体的数据
        self.file = file            # 系统字体文件路径
        self.qt_family = qt_family  # 系统字体在 Qt 里的名字（嵌入字体为 None）
        self.bold = bold            # 这个字体文件本身是不是粗体 / 斜体（系统字体才有意义）
        self.italic = italic


_STYLE_SUFFIX = re.compile(r"(PSMT|MT|PS)$", re.I)
_sys_index: Optional[Dict[str, List[tuple]]] = None
_sys_lock = threading.Lock()


def _norm(name: str) -> str:
    return re.sub(r"[\s\-_,]", "", name or "").lower()


def _system_fonts() -> Dict[str, List[tuple]]:
    """系统已安装字体：规范化的名字 → [(文件, Qt 字体名, 粗体, 斜体, 字重)]。"""
    global _sys_index
    if _sys_index is None:
        # 启动后会在后台线程里预读一次：加锁，并且整张表建好了才交出去
        with _sys_lock:
            if _sys_index is None:
                index: Dict[str, List[tuple]] = {}
                try:
                    from matplotlib import font_manager
                    for f in font_manager.fontManager.ttflist:
                        weight = f.weight if isinstance(f.weight, int) else (700 if "bold" in str(f.weight) else 400)
                        index.setdefault(_norm(f.name), []).append(
                            (f.fname, f.name, weight >= 600, f.style in ("italic", "oblique"), weight))
                except Exception:
                    logger.debug("读取系统字体列表失败", exc_info=True)
                _sys_index = index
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


# 格式栏里的中文字体名 → 系统里登记的名字
_ALIASES = {
    "宋体": "SimSun", "新宋体": "NSimSun", "黑体": "SimHei", "微软雅黑": "Microsoft YaHei",
    "楷体": "KaiTi", "仿宋": "FangSong", "等线": "DengXian", "隶书": "LiSu", "幼圆": "YouYuan",
    "华文宋体": "STSong", "华文楷体": "STKaiti", "华文仿宋": "STFangsong", "华文黑体": "STHeiti",
    "华文中宋": "STZhongsong", "华文细黑": "STXihei", "方正舒体": "FZShuTi", "方正姚体": "FZYaoTi",
}
_picked: Dict[Tuple[str, bool, bool], Optional["FontChoice"]] = {}
_subsets: Dict[Tuple[str, frozenset], Optional[bytes]] = {}
_coverage: Dict[str, Dict[str, bool]] = {}


def system_font(font_name: str, bold: bool, italic: bool, text: Optional[str] = None) -> Optional[FontChoice]:
    """用户选的字体（格式栏、属性面板）：找系统里装着的这一款，保存时把它嵌进 PDF，
    存出来的样子就和编辑时看到的一样。粗体 / 斜体优先用对应的字体文件。

    系统里没有这款字体，或者它写不出 text 里的某个字，返回 None，由调用方改用内置字体。
    """
    key = (_norm(font_name), bool(bold), bool(italic))
    if key not in _picked:
        choice = None
        name = _ALIASES.get((font_name or "").strip(), font_name)
        entries = _system_fonts().get(_norm(name)) or []
        if entries:
            want = 700 if bold else 400

            def score(e):
                weight = e[4] if len(e) > 4 else (700 if e[2] else 400)
                return (e[3] != bool(italic)) * 4 + (e[2] != bool(bold)) * 2 + abs(weight - want) / 1000.0

            path, family, is_bold, is_italic = sorted(entries, key=score)[0][:4]
            try:
                import fitz
                choice = FontChoice(f"{zlib.crc32(path.encode('utf-8')) & 0xFFFFFF:06x}",
                                    fitz.Font(fontfile=path), file=path, qt_family=family,
                                    bold=is_bold, italic=is_italic)
            except Exception:
                logger.debug("读取系统字体失败 %s", path, exc_info=True)
        _picked[key] = choice
    choice = _picked[key]
    if choice is None:
        return None
    if text and not _covers(choice, text):
        return None
    return choice


def _covers(choice: FontChoice, text: str) -> bool:
    """这款字体里有没有 text 的每一个字。查过的字记下来，大批量替换后保存时不用反复查。"""
    known = _coverage.setdefault(choice.key, {})
    for c in set(text):
        ok = known.get(c)
        if ok is None:
            try:
                ok = c in "\r\n\t" or bool(choice.font.has_glyph(ord(c)))
            except Exception:
                ok = False
            known[c] = ok
        if not ok:
            return False
    return True


_SANS_HINTS = ("hei", "黑", "yahei", "雅黑", "sans", "gothic", "dengxian", "等线", "arial", "helvetica")


def fallback_font(font_name: str, bold: bool, italic: bool, text: str) -> Optional[FontChoice]:
    """指定的字体系统里没有（或者缺字）、文字里又有中文时，用系统里常见的中文字体顶上。
    它会嵌进文件里，换一台电脑、换一个阅读器打开都是同一个样子，
    中英文混排时英文字母也不会被拉得很开（内置的中文字体会）。"""
    name = (font_name or "").lower()
    if any(h in name for h in _SANS_HINTS):
        names = ("Microsoft YaHei", "SimHei", "DengXian", "SimSun")
    else:
        names = ("SimSun", "NSimSun", "Microsoft YaHei", "SimHei")
    for candidate in names:
        choice = system_font(candidate, bold, italic, text)
        if choice is not None:
            return choice
    return None


def subset_tag(chars) -> str:
    """一份裁剪字体的标记：同一款字体、同一批字 → 同一个标记。写进 PDF 的字体名带上它，
    下次保存时多了新字就是另一个名字，不会误用上次那份（那份里没有新字，会显示成方框）。"""
    text = "".join(sorted(c for c in set(chars) if c not in "\r\n\t"))
    return f"{zlib.crc32(text.encode('utf-8', 'surrogatepass')) & 0xFFFFFF:06x}"


def subset_bytes(choice: FontChoice, chars) -> Optional[bytes]:
    """把系统字体裁成只含 chars 这些字的小字体（几 KB），用来嵌进 PDF。
    整个字体文件动辄十几兆，不能原样嵌进去。失败返回 None。"""
    wanted = frozenset(c for c in chars if c not in "\r\n\t")
    if not wanted or not choice.file:
        return None
    key = (choice.file, wanted)
    if key not in _subsets:
        data = None
        try:
            import io
            import logging as _logging
            from fontTools import subset
            from fontTools.ttLib import TTFont
            _logging.getLogger("fontTools").setLevel(_logging.ERROR)
            options = subset.Options()
            options.notdef_outline = True
            options.glyph_names = False
            options.hinting = False
            options.layout_features = []
            # PDF 里按字形编号直接写字，用不到排版、竖排、点阵这些表：不解析它们，裁得更快、更小
            options.drop_tables += ["GSUB", "GPOS", "GDEF", "BASE", "JSTF", "DSIG", "vhea", "vmtx", "VORG",
                                    "hdmx", "LTSH", "VDMX", "kern", "gasp", "meta", "EBDT", "EBLC", "EBSC"]
            options.legacy_cmap = False
            options.symbol_cmap = False
            font = TTFont(choice.file, fontNumber=0, lazy=True)
            try:
                subsetter = subset.Subsetter(options)
                subsetter.populate(unicodes=sorted(ord(c) for c in wanted))
                subsetter.subset(font)
                buf = io.BytesIO()
                font.save(buf)
                data = buf.getvalue()
            finally:
                font.close()
        except Exception:
            logger.debug("裁剪字体失败 %s", choice.file, exc_info=True)
        if len(_subsets) > 48:
            _subsets.clear()
        _subsets[key] = data
    return _subsets[key]


def warm_up() -> None:
    """提前读好系统字体列表、载入裁剪字体用的库（第一次要零点几秒）。
    界面启动后放到后台线程里做，免得第一次保存带新文字的文件时多等。"""
    try:
        _system_fonts()
        from fontTools import subset  # noqa: F401
    except Exception:
        logger.debug("预读字体列表失败", exc_info=True)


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
