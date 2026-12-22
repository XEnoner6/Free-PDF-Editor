"""
基于 PyMuPDF 的保存引擎（WPS / Acrobat 式“局部修改”）。

原来的保存方式是根据解析出来的内容项重新生成整页内容流，会丢失原文件里的
字体、矢量图形和排版，导致保存后走样。这里改成：

1. 原样复制每一页（不改动未编辑的内容）；
2. 只把“被改过 / 被删除”的原始内容所在区域抹掉（redaction，不留白块）；
3. 再把改过的内容和新增的内容写上去。

同一套“抹掉”逻辑也用于编辑画面的背景，因此所见即所得。
"""

import io
import logging
import math
import os
import shutil
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import fitz  # PyMuPDF

from . import edit_tracking as et
from . import placeholders
from . import source_fonts
from .content_items import (
    ContentItem, TextItem, ImageItem, ShapeItem, FormulaItem,
    AnnotationItem, LinkItem, TableItem, FormFieldItem,
    ShapeType, AnnotationType, TextAlignment,
)

logger = logging.getLogger(__name__)

# 由 GUI 注入：把任意内容项画成 PNG（用于没有原生写法的类型兜底）。
# 签名：fn(item, scale) -> Optional[bytes]
_item_rasterizer: Optional[Callable[[ContentItem, float], Optional[bytes]]] = None


def set_item_rasterizer(fn: Optional[Callable[[ContentItem, float], Optional[bytes]]]) -> None:
    global _item_rasterizer
    _item_rasterizer = fn


# ----------------------------------------------------------------------
# 常量（兼容不同 PyMuPDF 版本）
# ----------------------------------------------------------------------
_IMG_NONE = getattr(fitz, "PDF_REDACT_IMAGE_NONE", 0)
_IMG_REMOVE = getattr(fitz, "PDF_REDACT_IMAGE_REMOVE", 1)
_ART_NONE = getattr(fitz, "PDF_REDACT_LINE_ART_NONE", 0)
_ART_IF_COVERED = getattr(fitz, "PDF_REDACT_LINE_ART_REMOVE_IF_COVERED", 1)
_TEXT_REMOVE = getattr(fitz, "PDF_REDACT_TEXT_REMOVE", 0)
_TEXT_NONE = getattr(fitz, "PDF_REDACT_TEXT_NONE", 1)

_ALIGN = {
    TextAlignment.LEFT: 0,
    TextAlignment.CENTER: 1,
    TextAlignment.RIGHT: 2,
    TextAlignment.JUSTIFY: 3,
}


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------
def _frect(x: float, y: float, w: float, h: float) -> "fitz.Rect":
    return fitz.Rect(x, y, x + w, y + h)


def _item_frect(item: ContentItem) -> "fitz.Rect":
    r = item.rect
    return _frect(r.x, r.y, r.width, r.height)


def _derotate(fpage: "fitz.Page", obj):
    """内容项坐标来自 get_text 等（已按页面旋转显示），写入时要换回未旋转坐标。"""
    if fpage.rotation:
        return obj * fpage.derotation_matrix
    return obj


def _rotated_bbox(rect: "fitz.Rect", degrees: float) -> "fitz.Rect":
    """矩形绕中心顺时针（屏幕坐标）旋转后的外接矩形。"""
    if not degrees:
        return fitz.Rect(rect)
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    a = math.radians(degrees)
    ca, sa = math.cos(a), math.sin(a)
    xs, ys = [], []
    for x, y in ((rect.x0, rect.y0), (rect.x1, rect.y0), (rect.x1, rect.y1), (rect.x0, rect.y1)):
        dx, dy = x - cx, y - cy
        xs.append(cx + dx * ca - dy * sa)
        ys.append(cy + dx * sa + dy * ca)
    return fitz.Rect(min(xs), min(ys), max(xs), max(ys))


def _morph_for(rect: "fitz.Rect", degrees: float):
    if not degrees or abs(degrees % 360) < 0.01:
        return None
    center = fitz.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
    # 画布上的 rotation 是屏幕上顺时针；PyMuPDF 的 morph 矩阵在 PDF 坐标（y 向上）里起作用，
    # fitz.Matrix(角度) 在页面上看是逆时针，所以取负值，保存结果才与画面一致
    return (center, fitz.Matrix(-degrees))


def _system_choice(item: TextItem, text: str):
    """写这段文字用哪款系统字体：用户选的那款装着就用它；没装（或缺字）而文字里有中文等
    非拉丁字符时，用系统里常见的中文字体。都没有返回 None（改用内置字体）。"""
    choice = source_fonts.system_font(item.font_name, item.bold, item.italic, text)
    if choice is None and _has_non_latin(text):
        choice = source_fonts.fallback_font(item.font_name, item.bold, item.italic, text)
    return choice


def _font_ascender(fpage, fontname: str, font=None) -> float:
    """insert_textbox 排字时用的“上升高度”：第一行基线在框顶往下这么多（× 字号），
    它还拿这个数去乘行高。要让行距准确、下划线对得上，必须用同一个数。"""
    doc = fpage.parent
    known = getattr(doc, "_pdfedit_ascenders", None)
    if known is None:
        known = {}
        try:
            doc._pdfedit_ascenders = known
        except Exception:
            pass
    asc = known.get(fontname)
    if asc is None:
        asc = known[fontname] = _read_ascender(fpage, fontname, font)
    return asc


def _read_ascender(fpage, fontname: str, font=None) -> float:
    try:
        xref = fpage.insert_font(fontname=fontname)
        info = fitz.CheckFontInfo(fpage.parent, xref)
        asc = float(info[1]["ascender"])
        if 0.3 <= asc <= 2.0:
            return asc
    except Exception:
        pass
    try:
        asc = float((font or fitz.Font(fontname)).ascender)
        if 0.3 <= asc <= 2.0:
            return asc
    except Exception:
        pass
    return 0.9


_SLANT = 0.2    # 字体没有斜体时，把字向右倾斜这么多当斜体（约 11°，和画面上的效果接近）


def _with_slant(morph, pivot: "fitz.Rect", page_rotation: int):
    """在 morph 上再加一个“向右倾斜”：先倾斜、再按对象的角度旋转，都绕对象中心。"""
    shear = fitz.Matrix(1, 0, _SLANT, 1, 0, 0)
    r = int(page_rotation or 0) % 360
    if r:
        # 带 /Rotate 的页面上文字是转着写的，倾斜方向要跟着文字走
        shear = fitz.Matrix(-r) * shear * fitz.Matrix(r)
    if morph is None:
        return (fitz.Point((pivot.x0 + pivot.x1) / 2, (pivot.y0 + pivot.y1) / 2), shear)
    return (morph[0], shear * morph[1])


def _rgb(color) -> Optional[Tuple[float, float, float]]:
    if color is None:
        return None
    try:
        r, g, b = color[:3]
        if max(r, g, b) > 1.0:  # 0-255 → 0-1
            return (r / 255.0, g / 255.0, b / 255.0)
        return (float(r), float(g), float(b))
    except Exception:
        return None


def _is_cjk_char(ch: str) -> bool:
    o = ord(ch)
    return (
        0x2E80 <= o <= 0x9FFF or 0xAC00 <= o <= 0xD7AF or 0xF900 <= o <= 0xFAFF
        or 0xFF00 <= o <= 0xFFEF or 0x3000 <= o <= 0x303F or 0x20000 <= o <= 0x2FA1F
    )


def _has_non_latin(text: str) -> bool:
    return any(ord(ch) > 255 for ch in text)


def pick_font(text: str, font_name: str, bold: bool, italic: bool) -> str:
    """为写入的文字选择 PyMuPDF 内置字体。中文用内置 CJK 字体，保证不乱码。"""
    name = (font_name or "").lower()
    if _has_non_latin(text):
        sans_hints = ("hei", "黑", "yahei", "雅黑", "sans", "gothic", "dengxian", "等线", "arial", "helvetica")
        return "china-s" if any(h in name for h in sans_hints) else "china-ss"
    if any(h in name for h in ("times", "serif", "roman", "song", "宋", "georgia", "cambria")) and "sans" not in name:
        family = ("tiro", "tibo", "tiit", "tibi")
    elif any(h in name for h in ("courier", "mono", "consol")):
        family = ("cour", "cobo", "coit", "cobi")
    else:
        family = ("helv", "hebo", "heit", "hebi")
    return family[(1 if bold else 0) + (2 if italic else 0)]


# 量字宽用：字体对象 id → (字体, {字: 宽度})。每个字的宽度只问字体一次，之后查表。
# 全文替换之后保存要量上万行字，逐字去问字体的话光这一步就要十来秒。
_advances: Dict[int, tuple] = {}
_builtin_fonts: Dict[str, "fitz.Font"] = {}


def _font_text_length(font, line: str, fontsize: float) -> float:
    """一行字的宽度，结果和 font.text_length 一样（它也是逐字相加、不算字距调整）。"""
    entry = _advances.get(id(font))
    if entry is None or entry[0] is not font:
        if len(_advances) > 64:
            _advances.clear()
        entry = _advances[id(font)] = (font, {})    # 留着字体对象，id 才不会被别的对象占用
    table = entry[1]
    total = 0.0
    for ch in line:
        w = table.get(ch)
        if w is None:
            w = table[ch] = float(font.glyph_advance(ord(ch)))
        total += w
    return total * fontsize


def _text_width(line: str, fontname: str, fontsize: float) -> float:
    # 用字体自己的字宽：fitz.get_text_length 把不换行空格（PDF 里常见）算成 0 宽，
    # 量出来偏窄，写入时文本框会把一行折成两行
    try:
        font = _builtin_fonts.get(fontname)
        if font is None:
            font = _builtin_fonts[fontname] = fitz.Font(fontname)
        return _font_text_length(font, line, fontsize)
    except Exception:
        pass
    try:
        return fitz.get_text_length(line, fontname=fontname, fontsize=fontsize)
    except Exception:
        pass
    return sum(1.0 if _is_cjk_char(c) else 0.55 for c in line) * fontsize


def _image_bytes(data) -> Optional[bytes]:
    if data is None:
        return None
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    try:
        return Path(str(data)).read_bytes()
    except Exception:
        logger.warning("无法读取图片: %s", data)
        return None


def _rotate_png(data: bytes, degrees: float) -> Optional[bytes]:
    """把图片顺时针旋转任意角度（透明背景），返回 PNG 字节。"""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        # PIL 的 rotate 为逆时针，这里取负值得到顺时针
        img = img.rotate(-degrees, expand=True, resample=Image.BICUBIC)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as e:
        logger.warning("旋转图片失败: %s", e)
        return None


# ----------------------------------------------------------------------
# 抹除原始内容
# ----------------------------------------------------------------------
def _apply_redactions(fpage: "fitz.Page", images: int, graphics: int, text: int) -> None:
    """调用 apply_redactions，兼容旧版本 PyMuPDF 不支持的参数。"""
    try:
        fpage.apply_redactions(images=images, graphics=graphics, text=text)
        return
    except TypeError:
        pass
    if text == _TEXT_NONE:
        logger.warning("当前 PyMuPDF 版本不支持只抹图片/图形而保留文字，"
                       "建议升级到 1.24.2 以上（pip install -U PyMuPDF）。")
    try:
        fpage.apply_redactions(images=images, graphics=graphics)
    except TypeError:
        fpage.apply_redactions(images=images)


def _add_redact(fpage: "fitz.Page", rect: "fitz.Rect") -> None:
    if rect.is_empty or rect.is_infinite:
        return
    fpage.add_redact_annot(_derotate(fpage, rect), fill=False, cross_out=False)


def apply_erasures(fpage: "fitz.Page", page, for_display: bool = False) -> int:
    """在 fitz 页面上抹掉被修改 / 删除的原始内容，返回抹掉的数量。

    for_display=True 用于编辑画面背景：改过的原表单域直接去掉，由画布按新值画出
    （中文等值不依赖 PDF 内置字体也能正确显示）；保存时则就地修改原 widget。
    """
    items = et.erased_originals(page)
    if not items:
        return 0

    texts: List[fitz.Rect] = []
    images: List[fitz.Rect] = []
    shapes: List[fitz.Rect] = []
    links: List[fitz.Rect] = []
    annots: List[AnnotationItem] = []
    forms: List[FormFieldItem] = []
    for item in items:
        if isinstance(item, AnnotationItem):
            # 批注不是页面内容，按“删掉原注释”处理，不能用涂抹区域
            annots.append(item)
            continue
        if isinstance(item, FormFieldItem):
            # 表单域也是批注（widget）：就地改值 / 位置，删除的才删掉
            forms.append(item)
            continue
        r = et.original_rect(item)
        if r is None:
            continue
        rect = _frect(*r)
        if isinstance(item, TextItem):
            # 旋转过的原文（带 /Rotate 的页面、竖排文字）：先按原角度转到页面上实际占的位置，
            # 再向内收（收的是行高方向）
            rot = et.original_rotation(item) % 180
            if 45 < rot < 135:
                cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
                w, h = rect.height, rect.width
                dx = rect.height * 0.2
                texts.append(fitz.Rect(cx - w / 2 + dx, cy - h / 2, cx + w / 2 - dx, cy + h / 2))
                continue
            # 只在行高方向向内收，避免误删上下相邻行。沿行方向不能收：MuPDF 判断每个字
            # 是否删除时用的字框可能贴着行首（如中文子集字体的第一个字），收 0.5pt 就会漏掉它。
            dy = rect.height * 0.2
            texts.append(fitz.Rect(rect.x0, rect.y0 + dy, rect.x1, rect.y1 - dy))
        elif isinstance(item, ImageItem):
            rot = et.original_rotation(item) % 360
            if rot:
                # 转过角度的原图：抹掉它在页面上实际占的外接矩形
                import math
                a = math.radians(rot)
                cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
                hw = abs(rect.width / 2 * math.cos(a)) + abs(rect.height / 2 * math.sin(a))
                hh = abs(rect.width / 2 * math.sin(a)) + abs(rect.height / 2 * math.cos(a))
                rect = fitz.Rect(cx - hw, cy - hh, cx + hw, cy + hh)
            images.append(rect)
        elif isinstance(item, ShapeItem):
            w = max(1.0, float(getattr(item, "stroke_width", 1.0) or 1.0)) * 3
            shapes.append(fitz.Rect(rect.x0 - w, rect.y0 - w, rect.x1 + w, rect.y1 + w))
        elif isinstance(item, LinkItem):
            links.append(rect)

    count = 0
    # 0) 批注：先删原批注（redaction 本身也是一种批注，互不影响）
    if annots:
        count += _erase_annotations(fpage, annots)
    # 0.5) 原表单域：保存时就地改值 / 移动，删除的删掉；编辑画面背景里改过的也先去掉
    if forms:
        count += sync_form_fields(fpage, page, forms, remove_changed=for_display)
    # 1) 文字：只删文字，图片和图形保持不动
    if texts:
        for rect in texts:
            _add_redact(fpage, rect)
        _apply_redactions(fpage, images=_IMG_NONE, graphics=_ART_NONE, text=_TEXT_REMOVE)
        count += len(texts)
    # 2) 图片：只删图片
    if images:
        for rect in images:
            _add_redact(fpage, rect)
        _apply_redactions(fpage, images=_IMG_REMOVE, graphics=_ART_NONE, text=_TEXT_NONE)
        count += len(images)
    # 3) 矢量图形：只删完全落在区域内的图形
    if shapes:
        for rect in shapes:
            _add_redact(fpage, rect)
        _apply_redactions(fpage, images=_IMG_NONE, graphics=_ART_IF_COVERED, text=_TEXT_NONE)
        count += len(shapes)
    # 4) 链接
    if links:
        for link in list(fpage.get_links()):
            frm = link.get("from")
            if frm is None:
                continue
            for rect in links:
                if abs(frm.x0 - rect.x0) < 1 and abs(frm.y0 - rect.y0) < 1:
                    try:
                        fpage.delete_link(link)
                    except Exception:
                        pass
                    count += 1
                    break
    return count


# ----------------------------------------------------------------------
# 写入内容项
# ----------------------------------------------------------------------
def _write_text(fpage: "fitz.Page", item: TextItem, use_original: bool = True) -> None:
    text = item.text or ""
    if not text.strip():
        return
    if placeholders.has_placeholders(item):
        # 页眉页脚里的 {page} {total} {date} {time}：按这一页在文件里的实际位置换成内容
        text = placeholders.resolve(text, fpage.number + 1, fpage.parent.page_count)
    size = float(item.font_size or 11)
    color = _rgb(item.font_color) or (0, 0, 0)
    op = et.effective_opacity(item)
    align = _ALIGN.get(item.alignment, 0)

    # 优先沿用原文件里嵌入的字体；原字体缺字时才用内置字体
    fontname = None
    measure = None
    orig = source_fonts.usable_font(item, text) if use_original else None
    if orig is not None:
        candidate = f"OrigF{orig.key}"
        try:
            if orig.buffer is not None:
                fpage.insert_font(fontname=candidate, fontbuffer=orig.buffer)
            else:
                fpage.insert_font(fontname=candidate, fontfile=orig.file)
                # 系统字体是完整字体，保存时要裁成子集，避免文件变得很大
                try:
                    fpage.parent._pdfedit_full_fonts = True
                except Exception:
                    pass
            fontname = candidate
            ffont = orig.font
            measure = lambda ln: _font_text_length(ffont, ln, size)
        except Exception:
            logger.debug("嵌入原字体失败，改用内置字体", exc_info=True)
    # 用户自己选的字体：系统里装着就把它（只含用到的字）嵌进去，存出来和编辑时看到的一样
    chosen = None
    line_font = orig.font if fontname is not None else None
    fake_bold = False
    fake_italic = False
    if fontname is None and use_original:
        chosen = _system_choice(item, text)
        if chosen is not None:
            try:
                # 整份文档里这款字体用到的所有字裁成一份；字体名带上这批字的标记
                shared = getattr(fpage.parent, "_pdfedit_font_chars", None) or {}
                chars = shared.get(chosen.key) or ()
                if not set(text) <= set(chars):
                    chars = set(text)
                candidate = f"SysF{chosen.key}{source_fonts.subset_tag(chars)}"
                done = getattr(fpage.parent, "_pdfedit_fonts_done", None)
                mark = (fpage.number, candidate)
                if done is None or mark not in done:
                    if not _has_page_font(fpage, candidate):
                        data = source_fonts.subset_bytes(chosen, chars)
                        if data is None:
                            raise RuntimeError("font subset failed")
                        fpage.insert_font(fontname=candidate, fontbuffer=data)
                    if done is not None:
                        done.add(mark)
                fontname = candidate
                sfont = chosen.font
                measure = lambda ln: _font_text_length(sfont, ln, size)
                line_font = sfont
                fake_bold = bool(item.bold) and not chosen.bold
                fake_italic = bool(item.italic) and not chosen.italic
            except Exception:
                logger.debug("嵌入系统字体失败，改用内置字体", exc_info=True)
                chosen = None
    if fontname is None:
        fontname = pick_font(text, item.font_name, item.bold, item.italic)
        measure = lambda ln: _text_width(ln, fontname, size)
        # 内置的中文字体没有粗体、斜体：描一圈边当粗体，倾斜一点当斜体
        fake_bold = bool(item.bold) and fontname.startswith("china")
        fake_italic = bool(item.italic) and fontname.startswith("china")

    lines = text.split("\n")
    need_w = max(measure(ln) for ln in lines) + 2
    # 行距 = 字号 × 行间距。insert_textbox 实际走的是 字号 × lineheight × 上升高度，所以先除掉它
    spacing = max(0.5, float(item.line_spacing or 1.2))
    ascender = _font_ascender(fpage, fontname, line_font)
    lineheight = spacing / ascender
    need_h = len(lines) * size * max(spacing, lineheight) + size * 0.4

    rect = _item_frect(item)
    if need_w > rect.width:
        extra = need_w - rect.width
        if align == 1:
            rect.x0 -= extra / 2
            rect.x1 += extra / 2
        elif align == 2:
            rect.x0 -= extra
        else:
            rect.x1 += extra
    if need_h > rect.height:
        rect.y1 = rect.y0 + need_h

    target = _derotate(fpage, rect)
    target.normalize()
    # 与画布一致，绕内容项本身（加宽之前）的中心旋转；morph 作用在写入用的未旋转坐标里
    pivot = _derotate(fpage, _item_frect(item))
    pivot.normalize()
    morph = _morph_for(pivot, item.rotation)
    # 多行、没旋转：一行一行倾斜（见 _write_slanted_lines）；其余情况整个框一起倾斜
    slant_by_line = fake_italic and len(lines) > 1 and morph is None
    if fake_italic:
        morph = _with_slant(morph, pivot, fpage.rotation)
    kwargs = dict(
        fontname=fontname, fontsize=size, color=color, align=align,
        rotate=fpage.rotation, morph=morph,
        lineheight=lineheight,
        fill_opacity=op, stroke_opacity=op,
    )
    if fake_bold:
        kwargs.update(render_mode=2, border_width=0.035)
    try:
        if slant_by_line:
            _write_slanted_lines(fpage, item, rect, lines, measure, kwargs, size, spacing, lineheight,
                                 ascender, color, op, align)
            return
        rc = fpage.insert_textbox(target, text, **kwargs)
    except Exception:
        if orig is None and chosen is None:
            raise
        logger.debug("用原字体 / 系统字体写入失败，改用内置字体", exc_info=True)
        _write_text(fpage, item, use_original=False)
        return
    if getattr(item, "underline", False) or getattr(item, "strikethrough", False):
        try:
            _write_text_lines(fpage, item, rect, lines, measure, size, color, op, align, morph,
                              ascender, spacing)
        except Exception:
            logger.debug("画下划线 / 删除线失败", exc_info=True)
    if rc < 0:
        # 放不下：加高后再试一次（在画面坐标里往下加高，再换算；带 /Rotate 的页面上方向才对）
        taller = fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y1 + (-rc) + size * 2)
        target = _derotate(fpage, taller)
        target.normalize()
        rc = fpage.insert_textbox(target, text, **kwargs)
    if rc < 0:
        # 仍放不下：按基线逐行写入，保证内容不丢
        point = fitz.Point(rect.x0, rect.y0 + size * 0.88)
        extra = dict(render_mode=2, border_width=0.035) if fake_bold else {}
        fpage.insert_text(
            _derotate(fpage, point), text, fontname=fontname, fontsize=size,
            color=color, rotate=fpage.rotation, morph=morph,
            fill_opacity=op, stroke_opacity=op, **extra,
        )


def _write_slanted_lines(fpage, item, rect, lines, measure, kwargs, size, spacing, lineheight,
                         ascender, color, op, align) -> None:
    """多行文字、字体又没有斜体：一行一行写，每行绕自己的中线倾斜。
    整个框一起倾斜的话，上面的行会往右跑、下面的行往左跑，和画面上看到的不一样。"""
    step = size * spacing
    box_h = size * max(spacing, lineheight) + size * 0.5
    decorate = getattr(item, "underline", False) or getattr(item, "strikethrough", False)
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        top = rect.y0 + i * step
        line_rect = fitz.Rect(rect.x0, top, rect.x1, top + box_h)
        # 倾斜的支点放在这行字的中线上（基线往上约 0.35 个字号），字基本留在原地
        middle = top + size * (ascender - 0.35)
        pivot = _derotate(fpage, fitz.Rect(rect.x0, middle, rect.x1, middle))
        pivot.normalize()
        morph = _with_slant(None, pivot, fpage.rotation)
        kw = dict(kwargs, morph=morph)
        target = _derotate(fpage, line_rect)
        target.normalize()
        rc = fpage.insert_textbox(target, line, **kw)
        if rc < 0:
            taller = fitz.Rect(line_rect.x0, line_rect.y0, line_rect.x1, line_rect.y1 + (-rc) + size)
            target = _derotate(fpage, taller)
            target.normalize()
            fpage.insert_textbox(target, line, **kw)
        if decorate:
            try:
                _write_text_lines(fpage, item, line_rect, [line], measure, size, color, op, align, morph,
                                  ascender, spacing)
            except Exception:
                logger.debug("画下划线 / 删除线失败", exc_info=True)


def _has_page_font(fpage, fontname: str) -> bool:
    try:
        return any(f[4] == fontname for f in fpage.get_fonts())
    except Exception:
        return False


def collect_font_chars(out, pages) -> None:
    """保存前先过一遍要写的文字：同一款系统字体在整份文档里用到了哪些字。
    这样每款字体只裁一次、只嵌一份，而不是每段文字各嵌一份。"""
    chars: Dict[str, set] = {}
    for page in pages:
        for item in page.content_items:
            if not isinstance(item, TextItem) or not (item.text or "").strip() or not et.needs_write(item):
                continue
            text = item.text
            if placeholders.has_placeholders(item):
                # 页码、日期换进去之后会出现的字也要算上
                text = placeholders.resolve(text, 1, 1) + placeholders.RESOLVED_CHARS
            try:
                if source_fonts.usable_font(item, text) is not None:
                    continue
                choice = _system_choice(item, text)
            except Exception:
                continue
            if choice is not None:
                chars.setdefault(choice.key, set()).update(text)
    try:
        out._pdfedit_font_chars = chars
        out._pdfedit_fonts_done = set()
    except Exception:
        pass


def _write_text_lines(fpage, item, rect, lines, measure, size, color, op, align, morph,
                      ascender: float, spacing: float) -> None:
    """下划线 / 删除线：PDF 里文字没有这两种属性，在每行文字的下面 / 中间画一条线。
    位置和排字时一样算：第一行基线在框顶往下一个“上升高度”，之后每行加 字号 × 行间距。"""
    line_height = size * spacing
    width = max(0.5, size * 0.06)
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        w = measure(line)
        if align == 1:
            x0 = rect.x0 + (rect.width - w) / 2
        elif align == 2:
            x0 = rect.x1 - w
        else:
            x0 = rect.x0
        baseline = rect.y0 + size * ascender + i * line_height
        ys = []
        if getattr(item, "underline", False):
            ys.append(baseline + size * 0.12)
        if getattr(item, "strikethrough", False):
            ys.append(baseline - size * 0.28)
        for y in ys:
            p1 = _derotate(fpage, fitz.Point(x0, y))
            p2 = _derotate(fpage, fitz.Point(x0 + w, y))
            fpage.draw_line(p1, p2, color=color, width=width, morph=morph, stroke_opacity=op)


def _insert_png(fpage: "fitz.Page", rect: "fitz.Rect", data: bytes, rotation: float) -> None:
    rotation = float(rotation or 0.0) % 360
    if rotation > 0.01:
        rotated = _rotate_png(data, rotation)
        if rotated is not None:
            data = rotated
            rect = _rotated_bbox(rect, rotation)
    fpage.insert_image(_derotate(fpage, rect), stream=data, keep_proportion=False,
                       rotate=fpage.rotation)


def _write_image(fpage: "fitz.Page", item: ImageItem) -> None:
    data = _image_bytes(item.image_data)
    if not data:
        return
    _insert_png(fpage, _item_frect(item), data, item.rotation)


def _write_formula(fpage: "fitz.Page", item: FormulaItem) -> None:
    data = item.rendered_data
    if isinstance(data, (bytes, bytearray)) and data:
        _insert_png(fpage, _item_frect(item), bytes(data), item.rotation)
    else:
        _write_raster(fpage, item)


def _write_shape(fpage: "fitz.Page", item: ShapeItem) -> None:
    rect = _item_frect(item)
    shape = fpage.new_shape()
    pts = [fitz.Point(rect.x0 + p.x, rect.y0 + p.y) for p in (item.points or [])]
    pts = [_derotate(fpage, p) for p in pts]
    drect = _derotate(fpage, rect)
    st = item.shape_type
    if st == ShapeType.RECTANGLE:
        shape.draw_rect(drect)
    elif st == ShapeType.ELLIPSE:
        shape.draw_oval(drect)
    elif st == ShapeType.LINE:
        if len(pts) >= 2:
            shape.draw_line(pts[0], pts[1])
        else:
            shape.draw_line(drect.tl, drect.br)
    elif len(pts) >= 2:
        shape.draw_polyline(pts)
    else:
        return
    dashes = None
    if item.line_style == "dashed":
        dashes = "[4 3] 0"
    elif item.line_style == "dotted":
        dashes = "[1 2] 0"
    op = et.effective_opacity(item)
    closed = bool(item.closed) and st not in (ShapeType.LINE, ShapeType.CURVE)
    shape.finish(
        width=float(item.stroke_width or 1.0),
        color=_rgb(item.stroke_color),
        fill=_rgb(item.fill_color) if item.is_fillable() else None,
        dashes=dashes,
        closePath=closed,
        morph=_morph_for(drect, item.rotation),
        stroke_opacity=op, fill_opacity=op,
    )
    shape.commit()


def _write_table(fpage: "fitz.Page", item: TableItem) -> None:
    if item.rotation and abs(item.rotation % 360) > 0.01:
        _write_raster(fpage, item)
        return
    rect = _item_frect(item)
    rows, cols = max(1, item.rows), max(1, item.cols)
    cw, ch = rect.width / cols, rect.height / rows
    shape = fpage.new_shape()
    if item.header_row:
        shape.draw_rect(_derotate(fpage, fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + ch)))
        shape.finish(color=None, fill=(230 / 255, 235 / 255, 245 / 255), width=0)
    for r in range(rows + 1):
        y = rect.y0 + r * ch
        shape.draw_line(_derotate(fpage, fitz.Point(rect.x0, y)), _derotate(fpage, fitz.Point(rect.x1, y)))
    for c in range(cols + 1):
        x = rect.x0 + c * cw
        shape.draw_line(_derotate(fpage, fitz.Point(x, rect.y0)), _derotate(fpage, fitz.Point(x, rect.y1)))
    shape.finish(color=_rgb(item.border_color) or (0.3, 0.3, 0.3), width=float(item.border_width or 0.5))
    shape.commit()
    pad = float(item.cell_padding or 2.0)
    for r in range(rows):
        for c in range(cols):
            try:
                text = item.cell_data[r][c]
            except (IndexError, TypeError):
                text = ""
            if not text:
                continue
            fontname = pick_font(text, "", bool(item.header_row and r == 0), False)
            cell = fitz.Rect(rect.x0 + c * cw + pad, rect.y0 + r * ch + pad * 0.5,
                             rect.x0 + (c + 1) * cw - pad, rect.y0 + (r + 1) * ch)
            fpage.insert_textbox(_derotate(fpage, cell), text, fontname=fontname,
                                 fontsize=10, rotate=fpage.rotation)


_LE_NONE = getattr(fitz, "PDF_ANNOT_LE_NONE", 0)
_LE_OPEN_ARROW = getattr(fitz, "PDF_ANNOT_LE_OPEN_ARROW", 4)


def _write_annotation(fpage: "fitz.Page", item: AnnotationItem) -> None:
    """把批注写成真正的 PDF 注释（阅读器里可以选中、查看说明、删除）。"""
    color = _rgb(item.color) or (1, 1, 0)
    width = max(0.1, float(getattr(item, "line_width", 1.5) or 1.5))
    t = item.annotation_type
    annot = None
    if t in (AnnotationType.HIGHLIGHT, AnnotationType.UNDERLINE, AnnotationType.STRIKEOUT):
        # 每行文字一个四边形；四边形随页面旋转，下划线 / 删除线方向才正确
        quads = [_derotate(fpage, _frect(q.x, q.y, q.width, q.height).quad)
                 for q in item.page_quads() if q.width > 0 and q.height > 0]
        if not quads:
            return
        if t == AnnotationType.HIGHLIGHT:
            annot = fpage.add_highlight_annot(quads)
        elif t == AnnotationType.UNDERLINE:
            annot = fpage.add_underline_annot(quads)
        else:
            annot = fpage.add_strikeout_annot(quads)
    elif t == AnnotationType.NOTE:
        r = item.rect
        annot = fpage.add_text_annot(_derotate(fpage, fitz.Point(r.x, r.y)), item.note_text or "",
                                     icon="Comment")
    elif t == AnnotationType.FREEHAND:
        strokes = [[tuple(_derotate(fpage, fitz.Point(p.x, p.y))) for p in s]
                   for s in item.page_strokes()]
        strokes = [s for s in strokes if len(s) >= 2]
        if strokes:
            annot = fpage.add_ink_annot(strokes)
    elif t in (AnnotationType.RECTANGLE, AnnotationType.ELLIPSE):
        rect = _derotate(fpage, _item_frect(item))
        annot = fpage.add_rect_annot(rect) if t == AnnotationType.RECTANGLE else fpage.add_circle_annot(rect)
    elif t in (AnnotationType.LINE, AnnotationType.ARROW):
        pts = item.page_strokes()
        if pts and len(pts[0]) >= 2:
            p0, p1 = pts[0][0], pts[0][-1]
            annot = fpage.add_line_annot(_derotate(fpage, fitz.Point(p0.x, p0.y)),
                                         _derotate(fpage, fitz.Point(p1.x, p1.y)))
    if annot is None:
        return
    try:
        fill = None
        if t in (AnnotationType.RECTANGLE, AnnotationType.ELLIPSE):
            fill = _rgb(item.fill_color)
        if fill is not None:
            annot.set_colors(stroke=color, fill=fill)
        else:
            annot.set_colors(stroke=color)
        if t in (AnnotationType.FREEHAND, AnnotationType.RECTANGLE, AnnotationType.ELLIPSE,
                 AnnotationType.LINE, AnnotationType.ARROW):
            annot.set_border(width=width)
        if t == AnnotationType.ARROW:
            annot.set_line_ends(_LE_NONE, _LE_OPEN_ARROW)
        op = et.effective_opacity(item)
        if 0.0 < op < 1.0:
            annot.set_opacity(op)
        info = {}
        if item.note_text and t != AnnotationType.NOTE:
            info["content"] = item.note_text
        if getattr(item, "author", ""):
            info["title"] = item.author
        if info:
            annot.set_info(**info)
        annot.update()
    except Exception as e:
        logger.debug("设置批注属性失败: %s", e)


def _erase_annotations(fpage: "fitz.Page", items: List[AnnotationItem]) -> int:
    """删掉被改过 / 删除的原批注。按读入时记下的 (类型, 外框, 名称) 在这一页上找回它。"""
    count = 0
    for item in items:
        sig = getattr(item, "_src_annot", None)
        if not sig:
            continue
        code, box, name = sig
        target = None
        try:
            for annot in fpage.annots():
                if annot.type[0] != code:
                    continue
                r = annot.rect
                if any(abs(a - b) > 0.6 for a, b in zip((r.x0, r.y0, r.x1, r.y1), box)):
                    continue
                if name:
                    try:
                        if ((annot.info or {}).get("id", "") or "") != name:
                            continue
                    except Exception:
                        pass
                target = annot
                break
            if target is not None:
                fpage.delete_annot(target)
                count += 1
        except Exception:
            logger.debug("删除原批注失败", exc_info=True)
    return count


def _write_link(fpage: "fitz.Page", item: LinkItem) -> None:
    rect = _derotate(fpage, _item_frect(item))
    if item.url:
        fpage.insert_link({"kind": fitz.LINK_URI, "from": rect, "uri": item.url})
    elif item.page_link is not None:
        fpage.insert_link({"kind": fitz.LINK_GOTO, "from": rect, "page": int(item.page_link)})


# ----------------------------------------------------------------------
# 表单域（AcroForm widget）
# ----------------------------------------------------------------------
_WIDGET_TYPES = {
    "text": getattr(fitz, "PDF_WIDGET_TYPE_TEXT", 7),
    "checkbox": getattr(fitz, "PDF_WIDGET_TYPE_CHECKBOX", 2),
    "radio": getattr(fitz, "PDF_WIDGET_TYPE_RADIOBUTTON", 5),
    "combobox": getattr(fitz, "PDF_WIDGET_TYPE_COMBOBOX", 3),
    "listbox": getattr(fitz, "PDF_WIDGET_TYPE_LISTBOX", 4),
}
_FIELD_READ_ONLY = getattr(fitz, "PDF_FIELD_IS_READ_ONLY", 1)
_FIELD_REQUIRED = getattr(fitz, "PDF_FIELD_IS_REQUIRED", 2)
_TX_MULTILINE = getattr(fitz, "PDF_TX_FIELD_IS_MULTILINE", 4096)


def _field_flags(item: FormFieldItem, old: int = 0) -> int:
    flags = int(old or 0) & ~(_FIELD_READ_ONLY | _FIELD_REQUIRED)
    if item.read_only:
        flags |= _FIELD_READ_ONLY
    if item.required:
        flags |= _FIELD_REQUIRED
    if item.field_type == "text":
        flags = (flags | _TX_MULTILINE) if item.multiline else (flags & ~_TX_MULTILINE)
    return flags


def _is_checked(item: FormFieldItem) -> bool:
    from .form_data import is_checked
    return is_checked(item)


def _set_widget_value(widget, item: FormFieldItem) -> None:
    if item.field_type in ("checkbox", "radio"):
        # PyMuPDF：True / False 设勾选状态（True 即该按钮自己的导出值）
        widget.field_value = bool(_is_checked(item))
    elif item.field_type in ("text", "combobox", "listbox"):
        widget.field_value = "" if item.default_value is None else str(item.default_value)


def _pdf_str(text: str) -> Optional[str]:
    """PDF 字面字符串（内置 Helv 只能写 Latin-1 字符；写不了返回 None）。"""
    try:
        text.encode("latin-1")
    except UnicodeEncodeError:
        return None
    return "(" + text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def _fix_listbox_appearance(widget, item: FormFieldItem) -> None:
    """MuPDF 给列表框重新生成外观时只写一个空文本块（选项全不见了），这里按选项重画：
    逐行写选项，选中的那行加浅蓝底。写不了的字（如中文）留给阅读器按 NeedAppearances 重画。"""
    try:
        doc = widget.parent.parent
        kind, val = doc.xref_get_key(widget.xref, "AP/N")
        if kind != "xref":
            return
        ap = int(val.split()[0])
        bbox = [float(v) for v in doc.xref_get_key(ap, "BBox")[1].strip("[] ").split()]
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        font = (widget.text_font or "Helv").lstrip("/")
        if doc.xref_get_key(ap, f"Resources/Font/{font}")[0] == "null":
            return
        size = float(widget.text_fontsize or 0) or min(12.0, max(6.0, h * 0.8))
        lh = size * 1.116
        r, g, b = (list(widget.text_color or (0, 0, 0)) + [0, 0, 0])[:3]
        value = "" if item.default_value is None else str(item.default_value)
        ops = ["/Tx BMC", "q", f"1 1 {w - 2:g} {h - 2:g} re W n"]
        y = h - 1
        for opt in (item.options or _plain_choices(widget)):
            if y - lh < 0:
                break
            if opt == value:
                ops.append(f"0.6 0.75 0.95 rg 1 {y - lh:.3f} {w - 2:g} {lh:.3f} re f")
            s = _pdf_str(opt)
            if s is not None:
                base = y - lh + (lh - size) / 2 + size * 0.22
                ops.append(f"BT {r:g} {g:g} {b:g} rg /{font} {size:g} Tf 2 {base:.3f} Td {s} Tj ET")
            y -= lh
        ops += ["Q", "EMC"]
        bc = widget.border_color
        bw = float(widget.border_width or 0)
        if bc and bw > 0:
            br, bg, bb = (list(bc) + [0, 0, 0])[:3]
            ops.insert(0, f"q {br:g} {bg:g} {bb:g} RG {bw:g} w {bw / 2:g} {bw / 2:g} "
                          f"{w - bw:g} {h - bw:g} re S Q")
        doc.update_stream(ap, "\n".join(ops).encode("latin-1"))
    except Exception:
        logger.debug("重画列表框外观失败", exc_info=True)


def _needs_reader_appearance(item: FormFieldItem) -> bool:
    """值或选项里有内置 Helv 字体写不出的字（如中文）时，才需要让阅读器重新生成外观。"""
    texts = [str(item.default_value or "")] + [str(o) for o in (item.options or [])]
    return any(_has_non_latin(t) for t in texts)


def _mark_need_appearances(fpage: "fitz.Page", item: Optional[FormFieldItem] = None) -> None:
    """表单值里有内置字体没有的字（中文等）时，让阅读器按值重新生成外观。

    只在需要时设置：设了 NeedAppearances 后 MuPDF（包括本编辑器的画面）打开文件时会
    重画所有表单域，而它画列表框只会得到空白。"""
    if item is not None and not _needs_reader_appearance(item):
        return
    try:
        fpage.parent._pdfedit_form_changed = True
    except Exception:
        pass


def _find_widget(widgets, sig) -> Optional[object]:
    code, name, box = sig
    for w in widgets:
        try:
            if int(w.field_type) != code or (w.field_name or "") != name:
                continue
            r = w.rect
            if all(abs(a - b) <= 0.6 for a, b in zip((r.x0, r.y0, r.x1, r.y1), box)):
                return w
        except Exception:
            continue
    return None


def sync_form_fields(fpage: "fitz.Page", page, items: List[FormFieldItem],
                     remove_changed: bool = False) -> int:
    """把改过 / 删除的原表单域同步到 fpage 上原来的 widget。

    原 widget 就地修改（名称、类型、外观样式、脚本等都保留），不会重复添加；
    删除或隐藏的域删掉原 widget。单选按钮先处理取消的，再处理选中的，
    避免后改的“取消”把整组的值清掉。
    """
    current = {id(it) for it in page.content_items}
    try:
        widgets = list(fpage.widgets())
    except Exception:
        logger.debug("读取表单域失败", exc_info=True)
        return 0
    deletes, updates = [], []
    for item in items:
        sig = getattr(item, "_src_widget", None)
        if not sig:
            continue
        w = _find_widget(widgets, sig)
        if w is None:
            logger.debug("没有找到原表单域 %s", sig)
            continue
        if remove_changed or id(item) not in current or not item.visible:
            deletes.append(w)
        else:
            updates.append((item, w))
    count = 0
    for w in deletes:
        try:
            fpage.delete_widget(w)
            count += 1
        except Exception:
            logger.debug("删除原表单域失败", exc_info=True)
    updates.sort(key=lambda iw: 1 if (iw[0].field_type == "radio" and _is_checked(iw[0])) else 0)
    for item, w in updates:
        try:
            orig = et.original_rect(item)
            r = item.rect
            if orig is None or any(abs(a - b) > 0.01 for a, b in zip(orig, (r.x, r.y, r.width, r.height))):
                nr = _derotate(fpage, _item_frect(item))
                nr.normalize()
                w.rect = nr
            if item.field_type in ("combobox", "listbox"):
                opts = list(item.options or [])
                if opts and opts != _plain_choices(w):
                    w.choice_values = opts
            w.field_flags = _field_flags(item, getattr(w, "field_flags", 0))
            _set_widget_value(w, item)
            w.update()
            if item.field_type == "listbox":
                _fix_listbox_appearance(w, item)
            _mark_need_appearances(fpage, item)
            count += 1
        except Exception:
            logger.exception("修改原表单域 %s 失败", item.field_name)
    return count


def _plain_choices(widget) -> List[str]:
    out = []
    for v in (getattr(widget, "choice_values", None) or []):
        if isinstance(v, (list, tuple)):
            v = v[-1] if v else ""
        out.append(str(v))
    return out


def _write_form_field(fpage: "fitz.Page", item: FormFieldItem) -> None:
    """新加的表单域写成真正的 AcroForm widget。原文件里的域由 sync_form_fields 就地修改。"""
    if et.is_form_original(item):
        return
    kind = _WIDGET_TYPES.get(item.field_type)
    if kind is None:
        logger.info("暂不支持写入 %s 类型的表单域，已跳过。", item.field_type)
        return
    widget = fitz.Widget()
    widget.field_type = kind
    rect = _derotate(fpage, _item_frect(item))
    rect.normalize()
    widget.rect = rect
    widget.field_name = item.field_name or f"field_{id(item)}"
    widget.field_flags = _field_flags(item)
    widget.border_color = (0.45, 0.45, 0.45)
    widget.border_width = 1
    if item.tooltip:
        widget.field_label = item.tooltip
    if item.field_type in ("text", "combobox", "listbox"):
        widget.text_font = "Helv"
        widget.text_fontsize = float(item.font_size or 0)
        widget.text_color = (0, 0, 0)
    if item.field_type in ("combobox", "listbox"):
        widget.choice_values = list(item.options or [])
    _set_widget_value(widget, item)
    fpage.add_widget(widget)
    if item.field_type == "listbox":
        # add_widget 返回的是 Annot（没有字体属性）；Widget 本身已绑定到新建的 xref
        _fix_listbox_appearance(widget, item)
    _mark_need_appearances(fpage, item)


def _write_raster(fpage: "fitz.Page", item: ContentItem) -> None:
    if _item_rasterizer is None:
        logger.warning("无法写入 %s：没有可用的栅格化器。", type(item).__name__)
        return
    data = _item_rasterizer(item, 3.0)
    if data:
        _insert_png(fpage, _item_frect(item), data, item.rotation)


_WRITERS = [
    (TextItem, _write_text),
    (ImageItem, _write_image),
    (FormulaItem, _write_formula),
    (ShapeItem, _write_shape),
    (TableItem, _write_table),
    (AnnotationItem, _write_annotation),
    (LinkItem, _write_link),
    (FormFieldItem, _write_form_field),
]


def write_items(fpage: "fitz.Page", page) -> int:
    """把需要写入的内容项（改过的原始内容 + 新增内容）按 Z 序写进页面。"""
    written = 0
    for item in page.content_items:
        if not et.needs_write(item):
            continue
        writer = None
        for cls, fn in _WRITERS:
            if isinstance(item, cls):
                writer = fn
                break
        try:
            if writer is not None:
                writer(fpage, item)
            else:
                _write_raster(fpage, item)
            written += 1
        except Exception:
            logger.exception("写入 %s 失败，尝试以图片方式写入。", type(item).__name__)
            try:
                _write_raster(fpage, item)
                written += 1
            except Exception:
                logger.exception("以图片方式写入也失败，已跳过该内容。")
    return written


# ----------------------------------------------------------------------
# 编辑画面用：抹掉改动区域后的原页面
# ----------------------------------------------------------------------
def page_for_display(page) -> Optional["fitz.Page"]:
    """返回用于编辑画面背景的 fitz 页面。若有被改动的原始内容，返回抹除后的副本。"""
    src = getattr(page, "_fitz_page", None)
    if src is None:
        return None
    sig = et.erase_signature(page)
    if not sig:
        return src
    cache = getattr(page, "_display_cache", None)
    if cache is not None and cache[0] == sig and cache[3] is src:
        return cache[2]
    try:
        tmp = fitz.open()
        tmp.insert_pdf(src.parent, from_page=src.number, to_page=src.number)
        fp = tmp[0]
        apply_erasures(fp, page, for_display=True)
        page._display_cache = (sig, tmp, fp, src)
        return fp
    except Exception:
        logger.exception("生成抹除后的背景失败，显示原页面。")
        return src


# ----------------------------------------------------------------------
# 裁剪页面
# ----------------------------------------------------------------------
def apply_view_crop(fpage: "fitz.Page", page) -> bool:
    """把编辑器里的裁剪框（页面坐标，含原文件的旋转）写成 PDF 的 CropBox。

    Page.set_cropbox 要的是“未旋转”的坐标，且以 MediaBox 左上角为原点；
    而页面坐标以当前可见区域（原 CropBox）左上角为原点，并且已按 /Rotate 转过方向。
    所以先用 derotation_matrix 转回未旋转方向，再加上原 CropBox 的左上角位置。
    """
    crop = getattr(page, "view_crop", None)
    if not crop:
        return False
    try:
        r = fitz.Rect(crop) & fpage.rect
        if r.is_empty or r.width < 1 or r.height < 1:
            logger.warning("裁剪框在页面之外，已忽略。")
            return False
        if fpage.rotation:
            r = r * fpage.derotation_matrix
            r.normalize()
        tl = fpage.cropbox.tl
        r = fitz.Rect(r.x0 + tl.x, r.y0 + tl.y, r.x1 + tl.x, r.y1 + tl.y)
        r = r & fpage.mediabox
        if r.is_empty:
            return False
        fpage.set_cropbox(r)
        return True
    except Exception:
        logger.exception("设置裁剪框失败，保留整页。")
        return False


# ----------------------------------------------------------------------
# 组装整份文档
# ----------------------------------------------------------------------
def _page_size(page) -> Tuple[float, float]:
    mb = page.media_box or (0, 0, 595.28, 841.89)
    return (mb[2] - mb[0], mb[3] - mb[1])


def _encryption_kwargs(document) -> Dict:
    settings = getattr(document, "security_settings", None)
    if settings is None or not settings.enabled:
        return {}
    if not (settings.user_password or settings.owner_password):
        return {}
    methods = {
        "40-bit RC4": getattr(fitz, "PDF_ENCRYPT_RC4_40", 2),
        "128-bit RC4": getattr(fitz, "PDF_ENCRYPT_RC4_128", 3),
        "128-bit AES": getattr(fitz, "PDF_ENCRYPT_AES_128", 4),
        "256-bit AES": getattr(fitz, "PDF_ENCRYPT_AES_256", 5),
    }
    perm = 0
    perm_map = [
        ("allow_print", ("PDF_PERM_PRINT", "PDF_PERM_PRINT_HQ")),
        ("allow_modify", ("PDF_PERM_MODIFY", "PDF_PERM_ASSEMBLE")),
        ("allow_copy", ("PDF_PERM_COPY",)),
        ("allow_annotate", ("PDF_PERM_ANNOTATE",)),
        ("allow_fill_forms", ("PDF_PERM_FORM",)),
        ("allow_accessibility", ("PDF_PERM_ACCESSIBILITY",)),
    ]
    for attr, consts in perm_map:
        if getattr(settings, attr, True):
            for c in consts:
                perm |= int(getattr(fitz, c, 0))
    owner = settings.owner_password or settings.user_password
    return dict(
        encryption=methods.get(settings.encryption_level, methods["256-bit AES"]),
        owner_pw=owner,
        user_pw=settings.user_password or "",
        permissions=perm,
    )


def _metadata(document) -> Dict[str, str]:
    meta: Dict[str, str] = {}
    src = getattr(document, "_fitz_doc", None)
    if src is not None:
        try:
            meta.update({k: v for k, v in (src.metadata or {}).items() if v})
        except Exception:
            pass
    pdf = getattr(document, "pdf", None)
    if pdf is not None:
        mapping = {
            "/Title": "title", "/Author": "author", "/Subject": "subject",
            "/Keywords": "keywords", "/Creator": "creator", "/Producer": "producer",
        }
        try:
            # 直接读文件尾部的 /Info；pikepdf 的 pdf.docinfo 第一次用要把整个文件过一遍
            # （2000 页的文件要 0.7 秒），而且文件里没有 /Info 时还会新建一个
            info = pdf.trailer.get("/Info")
            if info is not None:
                for key, name in mapping.items():
                    if key in info:
                        meta[name] = str(info[key])
                    else:
                        meta[name] = ""         # 用户把这一项清空了（留着空值，写的时候才会去掉它）
        except Exception:
            pass
    for k in ("format", "encryption"):
        meta.pop(k, None)
    return meta


def _same_doc(a, b) -> bool:
    try:
        return a is not None and b is not None and (a is b or a == b)
    except Exception:
        return False


def source_stamp(path) -> Optional[Tuple[int, int]]:
    """文件的大小和修改时间；打开时记下，保存时用来确认磁盘上的文件没被别的程序改过。"""
    try:
        st = os.stat(str(path))
        return (int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return None


def _source_path(document, src_doc) -> Optional[str]:
    """原文件的路径；磁盘上的文件和打开时不一样了（被别的程序改过）就返回 None。"""
    path = getattr(src_doc, "name", "") or ""
    stamp = getattr(document, "_source_stamp", None)
    if not path or stamp is None or source_stamp(path) != stamp:
        return None
    return path


def _reopen_source(document, src_doc, base_path: Optional[str] = None) -> Optional["fitz.Document"]:
    """以原文件为底稿另开一份（只读文件结构，几毫秒），在它上面改再另存。

    比“新建空文档再把所有页面复制进去”快几百倍（2000 页：7 毫秒对 1.7 秒），
    而且页面标签、命名目标、附件、表单的全局设置等文档级内容都原样保留。
    base_path 是原文件的一份副本时就打开那份副本（大文件保存用，见 _write_large）。
    磁盘上的文件和打开时不一样了、或者打不开时返回 None，由调用方改用复制的办法。
    """
    path = base_path or _source_path(document, src_doc)
    if not path:
        return None
    out = None
    try:
        out = fitz.open(path, filetype="pdf")     # 临时副本的扩展名不是 .pdf，要说明类型
        if out.needs_pass and not out.authenticate(getattr(document, "_open_password", None) or ""):
            out.close()
            return None
        if out.page_count != src_doc.page_count:
            out.close()
            return None
        return out
    except Exception:
        logger.debug("以原文件为底稿打开失败，改为复制页面", exc_info=True)
        if out is not None:
            try:
                out.close()
            except Exception:
                pass
        return None


def _source_rotation(page) -> Optional[int]:
    src = getattr(page, "_fitz_page", None)
    if src is None:
        return None
    try:
        return int(src.rotation) % 360
    except Exception:
        return None


def build_output(document, base_path: Optional[str] = None,
                 progress: Optional[Callable[[int, int], None]] = None) -> "fitz.Document":
    """按当前页面顺序组装输出文档（只改动过的地方会被重写）。

    以原文件为底稿（见 _reopen_source），再按新顺序挑选页面，这样页面之间的跳转链接、
    表单等跨页结构都能保留；新增页、复制出来的页和来自别的文件的页再单独补上。
    progress(已处理页数, 总页数) 在逐页写入改动时调用，界面用它保持响应。
    """
    src_doc = getattr(document, "_fitz_doc", None)
    index_map: Dict[int, int] = {}
    pages = list(document.pages)
    slot: List[int] = [-1] * len(pages)   # 每个页面在 out 中的位置

    out = _reopen_source(document, src_doc, base_path) if src_doc is not None else None
    reopened = out is not None
    if out is None:
        out = fitz.open()
        if src_doc is not None:
            try:
                # final=0：记住已经复制过的对象，后面再从同一个文件复制页面时不会重复复制字体、图片
                out.insert_pdf(src_doc, final=0)
            except Exception:
                logger.exception("整体复制原文件失败，改为逐页复制。")
                out.close()
                out = fitz.open()
    if out.page_count:
        used = set()
        for idx, page in enumerate(pages):
            src = getattr(page, "_fitz_page", None)
            if src is not None and _same_doc(src.parent, src_doc) and src.number not in used:
                used.add(src.number)
                slot[idx] = src.number
                index_map[src.number] = idx

    for idx, page in enumerate(pages):
        if slot[idx] >= 0:
            continue
        src = getattr(page, "_fitz_page", None)
        placed = False
        if src is not None:
            try:
                out.insert_pdf(src.parent, from_page=src.number, to_page=src.number, final=0)
                placed = True
            except Exception:
                logger.exception("复制第 %d 页失败，改为空白页后写入内容。", idx + 1)
        if not placed:
            w, h = _page_size(page)
            out.new_page(width=w, height=h)
        slot[idx] = out.page_count - 1

    same_order = slot == list(range(out.page_count))
    if not same_order:
        out.select(slot)

    # 还没解析过的页面不可能被编辑过
    edited_flags: List[bool] = []
    for idx, page in enumerate(pages):
        if progress is not None:
            progress(idx, len(pages))
        edited_flags.append(bool(getattr(page, "items_loaded", True)) and et.has_edits(page))
    collect_font_chars(out, [p for p, flag in zip(pages, edited_flags) if flag])

    for idx, page in enumerate(pages):
        desired = int(page.rotation or 0) % 360
        # 没改过、没裁剪、没旋转的页面原样保留，连页面都不用载入
        # （几千页的文件只改了一页时，保存不用把每一页都过一遍）
        if progress is not None:
            progress(idx, len(pages))
        edited = edited_flags[idx]
        if not edited and not getattr(page, "view_crop", None) and _source_rotation(page) == desired:
            continue
        fpage = out[idx]
        if edited:
            apply_erasures(fpage, page)
            write_items(fpage, page)
        # 裁剪框按写入内容时的页面坐标换算，必须在改旋转角度之前做
        apply_view_crop(fpage, page)
        if desired != fpage.rotation:
            fpage.set_rotation(desired)

    # 书签：书签面板里的书签直接按输出页码写入（面板记的是页面对象，页序已是输出顺序）
    provider = getattr(document, "_outline_provider", None)
    nodes = None
    if callable(provider):
        try:
            nodes = provider()
        except Exception:
            logger.exception("读取书签面板失败，改用原文件书签。")
    if nodes is not None:
        try:
            from .outline_io import apply_outline
            apply_outline(out, nodes)
        except Exception:
            logger.exception("写入书签失败，已跳过。")
    # 以原文件为底稿、页面顺序也没变：原来的书签已经在里面，原样保留
    elif reopened and same_order:
        pass
    # 否则按新页码重新映射原文件书签，指向已删除页面的书签会被去掉
    elif src_doc is not None:
        try:
            toc = []
            for entry in src_doc.get_toc(simple=True):
                level, title, pno = entry[0], entry[1], entry[2]
                if pno - 1 in index_map:
                    toc.append([level, title, index_map[pno - 1] + 1])
            if not toc:
                out.set_toc([])
            else:
                # 层级必须从 1 开始且逐级递增，修正可能断开的层级
                fixed, prev = [], 0
                for level, title, pno in toc:
                    level = min(level, prev + 1)
                    fixed.append([level, title, pno])
                    prev = level
                out.set_toc(fixed)
        except Exception:
            logger.exception("复制书签失败，已跳过。")

    if getattr(out, "_pdfedit_form_changed", False):
        try:
            out.need_appearances(True)
        except Exception:
            logger.debug("设置 NeedAppearances 失败", exc_info=True)

    if getattr(out, "_pdfedit_full_fonts", False):
        try:
            out.subset_fonts()
        except Exception:
            logger.debug("字体子集化失败，保留完整字体", exc_info=True)

    try:
        meta = _metadata(document)
        current = {k: v for k, v in (out.metadata or {}).items()
                   if v and k not in ("format", "encryption")} if reopened else None
        if {k: v for k, v in meta.items() if v} != current:
            out.set_metadata(meta)
            if reopened:
                # 文档信息改过了：去掉原文件里另一份（XMP）旧信息，免得阅读器显示旧标题
                try:
                    out.del_xml_metadata()
                except Exception:
                    logger.debug("删除 XMP 信息失败", exc_info=True)
    except Exception:
        logger.debug("写入文档信息失败", exc_info=True)
    return out


# “合并重复对象”（garbage=3）的耗时随对象个数按平方增长：400 页要 1 秒，2000 页要一分多钟，
# 界面会一直卡住。对象不多时才做；其余只清掉不用的对象、整理交叉引用表（很快，
# 文件大小几乎一样——我们自己写入时已经避免了重复，见 build_output 里的 final=0）。
_DEDUP_MAX_OBJECTS = 6000


def _save_options(out, document) -> Dict:
    try:
        small = out.xref_length() <= _DEDUP_MAX_OBJECTS
    except Exception:
        small = False
    options = dict(garbage=3 if small else 2, deflate=True)
    encryption = _encryption_kwargs(document)
    if encryption:
        options.update(encryption)
    elif getattr(document, "security_settings", None) is not None:
        # 底稿是原文件：用户取消了密码保护，就要明确写成不加密的（默认是沿用原文件的加密）。
        # 从没设置过的（只限制权限、不用密码就能打开的文件）保持原样，不悄悄去掉限制。
        options["encryption"] = fitz.PDF_ENCRYPT_NONE
    return options


class SaveHooks:
    """保存时让界面保持响应用的钩子。不带界面单独使用核心库时，就是直接执行。"""

    def run_io(self, fn: Callable[[], object]):
        """执行不碰 PDF 库的耗时操作（复制文件、等另一个进程）。界面那边会放到后台线程里跑。"""
        return fn()

    def progress(self, done: int, total: int) -> None:
        """逐页写入改动时调用。"""


# 超过这个规模的文件，把整个文件重写一遍要几百毫秒到几秒
_LARGE_PAGES = 300
_LARGE_BYTES = 16 * 1024 * 1024


def is_large(document) -> bool:
    stamp = getattr(document, "_source_stamp", None)
    return len(document.pages) > _LARGE_PAGES or (stamp is not None and stamp[0] > _LARGE_BYTES)


def _write_large(document, file_path: str, hooks: SaveHooks, compact: bool) -> bool:
    """大文件的保存办法：复制原文件 → 在副本上改 → 只把改动追加进去（增量保存，
    和文件大小无关，很快）→ 再由另一个进程把副本整理成最终文件（见 pdf_compact）。

    compact=False 时到“追加”为止，file_path 就是那份副本（自动保存的恢复文件用，
    不需要整理）。任何一步做不了都返回 False，由调用方改用直接保存。
    """
    src_doc = getattr(document, "_fitz_doc", None)
    path = _source_path(document, src_doc) if src_doc is not None else None
    if not path:
        return False
    raw = file_path + ".raw~" if compact else file_path
    try:
        hooks.run_io(lambda: shutil.copyfile(path, raw))
        out = build_output(document, base_path=raw, progress=hooks.progress)
        try:
            # 不用 can_save_incrementally()：抹掉过内容它就说不行（怕旧内容留在文件的历史里），
            # 而这里的副本只是中间文件，下一步整个重写时历史就没有了；修复过的文件才真的不能追加
            if os.path.normcase(os.path.abspath(out.name or "")) != os.path.normcase(os.path.abspath(raw)) \
                    or out.is_repaired:
                return False
            if not compact and _encryption_kwargs(document) and not out.is_encrypted:
                return False        # 这次才加的密码：副本不能是不加密的，改用直接保存（会加密）
            options = _save_options(out, document)
            out.save(raw, incremental=True, encryption=fitz.PDF_ENCRYPT_KEEP)
        finally:
            out.close()
        if not compact:
            return True
        from . import pdf_compact
        password = getattr(document, "_open_password", None)
        return bool(hooks.run_io(lambda: pdf_compact.run_in_subprocess(raw, file_path, options, password)))
    except Exception:
        logger.exception("大文件分步保存没有成功，改为直接保存")
        return False
    finally:
        if compact:
            try:
                os.unlink(raw)
            except OSError:
                pass


def write_document(document, file_path, hooks: Optional[SaveHooks] = None, compact: bool = True) -> None:
    """把文档当前内容（含未保存的编辑）写成 file_path 这个 PDF 文件。

    直接写文件，不经过内存里的字节串（大文件经 Python 一小块一小块转手会慢很多）。
    hooks：界面传进来，大文件就分步保存，界面一直能响应（见 _write_large）。
    compact=False：要的只是一份能打开的副本（自动保存），大文件不做最后的整理。
    """
    file_path = str(file_path)
    # 不要整理的副本：不管文件大小都只追加改动（最快）；正式保存：大文件、而且有界面在等时才分步
    if not compact or (hooks is not None and is_large(document)):
        if _write_large(document, file_path, hooks or SaveHooks(), compact):
            return
    out = build_output(document, progress=hooks.progress if hooks is not None else None)
    try:
        out.save(file_path, **_save_options(out, document))
    finally:
        out.close()


def render_document_bytes(document) -> bytes:
    """生成最终 PDF 的字节内容（要写成文件时用 write_document，更快）。"""
    out = build_output(document)
    try:
        return out.tobytes(**_save_options(out, document))
    finally:
        out.close()
