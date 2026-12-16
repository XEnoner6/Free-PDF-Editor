"""
PDF 解析器：基于 PyMuPDF 和 pikepdf 提取页面内容，构建 Page 对象及其 ContentItem 列表。
"""

import io
import logging
from typing import Optional, List, Tuple, Dict, Any

import fitz  # PyMuPDF
import pikepdf

from ..core.page import Page
from ..core.content_items import (
    ContentItem,
    TextItem,
    ImageItem,
    ShapeItem,
    ShapeType,
    LinkItem,
    FormFieldItem,
    AnnotationItem,
    AnnotationType,
)
from ..utils.geometry import Rect, Point
from .mupdf_utils import suppress_mupdf_errors, page_text_dict
from ..core import source_fonts

logger = logging.getLogger(__name__)


def _line_rotation(direction) -> int:
    """文字行方向（页面坐标，y 向下）→ 顺时针旋转角度。只认 0/90/180/270，斜排文字按水平处理。"""
    import math
    try:
        dx, dy = float(direction[0]), float(direction[1])
    except Exception:
        return 0
    ang = math.degrees(math.atan2(dy, dx)) % 360
    for a in (0, 90, 180, 270, 360):
        if abs(ang - a) < 2.0:
            return a % 360
    return 0


def _to_page_rect(fitz_page, r) -> "fitz.Rect":
    """PyMuPDF 未旋转坐标的矩形 → 页面坐标（已按 /Rotate 转好方向）。"""
    rect = fitz.Rect(r)
    if fitz_page.rotation:
        rect = rect * fitz_page.rotation_matrix
        rect.normalize()
    return rect


# 字体名称映射：将常见 PDF 基本字体映射为可在系统中使用的名称
_STANDARD_FONTS = {
    "Times-Roman": "Times New Roman",
    "Times-Bold": "Times New Roman",
    "Times-Italic": "Times New Roman",
    "Times-BoldItalic": "Times New Roman",
    "Helvetica": "Arial",
    "Helvetica-Bold": "Arial",
    "Helvetica-Oblique": "Arial",
    "Helvetica-BoldOblique": "Arial",
    "Courier": "Courier New",
    "Courier-Bold": "Courier New",
    "Courier-Oblique": "Courier New",
    "Courier-BoldOblique": "Courier New",
}

def _map_font_name(pdf_name: str) -> str:
    """将 PDF 字体名称映射为人类可读字体名，保留未知字体原名。"""
    return _STANDARD_FONTS.get(pdf_name, pdf_name)


def parse_page_content(
    pike_page: pikepdf.Page,
    fitz_page: Optional[fitz.Page] = None,
) -> Page:
    """
    解析页面内容，返回填充好内容项的 Page 对象。

    Args:
        pike_page: pikepdf 的 Page 对象，用于获取底层页面属性（旋转、裁剪框等）。
        fitz_page: PyMuPDF 的 Page 对象，用于提取文本、图片、矢量图形等。
                   如果为 None，则仅创建空页面。

    Returns:
        Page 实例，包含从 PDF 解析出的内容项。
    """
    page = Page()

    # 提取页面属性
    _extract_page_properties(page, pike_page)

    if fitz_page is None:
        logger.debug("未提供 fitz.Page，跳过内容解析。")
        return page

    _fill_page_items(page, fitz_page, pike_page)
    return page


def _fill_page_items(page: Page, fitz_page: "fitz.Page", pike_page) -> None:
    """把页面上的内容解析成内容项，并记下哪些是原始内容。"""
    try:
        with suppress_mupdf_errors():
            # 提取各类内容项。图片先加，叠放次序在文字下面：点文字时不会选中背后的图
            _extract_images(page, fitz_page, pike_page)
            _extract_text_blocks(page, fitz_page)
            _extract_shapes(page, fitz_page)
            _extract_links(page, fitz_page)
            _extract_form_fields(page, fitz_page)
            _extract_annotations(page, fitz_page)
    except Exception as e:
        logger.exception("解析页面内容时出错: %s", e)

    # 记录原始内容：保存时只重写被改过/删除的部分，其余保持原样
    from ..core.edit_tracking import mark_page_originals
    mark_page_originals(page)


def make_lazy_page(pike_page: pikepdf.Page, fitz_page: Optional[fitz.Page]) -> Page:
    """打开文件时用：只读页面大小、旋转等属性，页面上的文字、图片等内容
    等第一次用到（显示、点击、搜索、保存改动）时再解析。"""
    page = Page()
    _extract_page_properties(page, pike_page)
    page._original_pike_page = pike_page
    if fitz_page is not None:
        page._fitz_page = fitz_page
        page.set_items_loader(load_page_items)
    return page


def load_page_items(page: Page) -> None:
    """按需解析：用页面当前关联的原文件页面（保存失败重新接上原文件后也对）解析内容。"""
    fitz_page = getattr(page, "_fitz_page", None)
    if fitz_page is None:
        return
    pike_page = getattr(page, "_original_pike_page", None)
    _fill_page_items(page, fitz_page, pike_page)
    if pike_page is not None:
        annotate_text_with_fonts(page, pike_page)


# ----------------------------------------------------------------------
# 属性提取
# ----------------------------------------------------------------------
def _extract_page_properties(page: Page, pike_page: pikepdf.Page) -> None:
    """从 pikepdf 页面提取旋转、裁剪框、媒体框等信息。"""
    try:
        page.rotation = int(getattr(pike_page, 'Rotate', 0))
    except Exception:
        page.rotation = 0

    try:
        crop = pike_page.CropBox
        if crop is not None:
            page.crop_box = (float(crop[0]), float(crop[1]),
                             float(crop[2]), float(crop[3]))
    except Exception:
        pass

    try:
        media = pike_page.MediaBox
        if media is not None:
            page.media_box = (float(media[0]), float(media[1]),
                              float(media[2]), float(media[3]))
    except Exception:
        pass


# ----------------------------------------------------------------------
# 文本提取
# ----------------------------------------------------------------------
def _extract_text_blocks(page: Page, fitz_page: fitz.Page) -> None:
    """从 PyMuPDF 页面提取文本块，每个 span 创建独立的 TextItem。
    使用 fitz 原始 bbox 作为精确边界，不做任何扩展。"""
    try:
        # 页面坐标（已按 /Rotate 转好方向），不含表单域 / 批注外观里的文字
        text_dict = page_text_dict(fitz_page)
    except Exception as e:
        logger.warning("提取文本失败: %s", e)
        return

    font_index = source_fonts.page_font_index(fitz_page)

    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue

        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            # 文字方向：页面带 /Rotate 或竖排的文字，行方向不是水平向右
            line_rot = _line_rotation(line.get("dir"))

            # 每个 span 独立成为一个 TextItem（保持字体/大小/颜色准确）
            for span in spans:
                text = span.get("text", "")
                if not text or not text.strip():
                    continue

                bbox = span.get("bbox")
                if not bbox:
                    lbox = line.get("bbox")
                    if lbox:
                        bbox = lbox
                    else:
                        continue

                # 使用 fitz 原始 bbox 作为精确边界 — 不扩展！
                x0, y0, x1, y1 = bbox[0], bbox[1], bbox[2], bbox[3]
                if line_rot in (90, 270):
                    # 内容项的 rect 是“转正后”的文字框，绕中心旋转 rotation 度后正好盖住原文
                    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                    w, h = y1 - y0, x1 - x0
                    text_rect = Rect(cx - w / 2, cy - h / 2, w, h)
                else:
                    text_rect = Rect(x0, y0, x1 - x0, y1 - y0)

                font_name = _map_font_name(span.get("font", "Arial"))
                font_size = span.get("size", 12.0)
                color_rgb = span.get("color", 0)
                r = ((color_rgb >> 16) & 0xFF) / 255.0
                g = ((color_rgb >> 8) & 0xFF) / 255.0
                b = (color_rgb & 0xFF) / 255.0
                flags = span.get("flags", 0)
                bold = bool(flags & 262144) or "Bold" in (span.get("font") or "")
                italic = bool(flags & 2) or "Italic" in (span.get("font") or "") or "Oblique" in (span.get("font") or "")

                text_item = TextItem(
                    text=text,
                    rect=text_rect,
                    font_name=font_name,
                    font_size=font_size,
                    font_color=(r, g, b),
                    bold=bold,
                    italic=italic,
                    opacity=0.0,  # WPS风格：原文由fitZ背景渲染，覆盖层透明仅作命中
                )
                if line_rot:
                    text_item.rotation = float(line_rot)
                # 记下原文件里嵌入的字体，改字时用同一套字体显示和保存
                source_fonts.attach(text_item, fitz_page, font_index, span.get("font") or "")
                page.add_item(text_item)

    logger.debug("提取文本块完成，共添加 %d 个 TextItem。",
                 len(page.get_items_of_type(TextItem)))


# ----------------------------------------------------------------------
# 字体资源注解：将 TextItem 关联到原始 PDF 字体资源
# ----------------------------------------------------------------------
def annotate_text_with_fonts(page: Page, pike_page) -> None:
    """
    遍历页面上所有 TextItem，根据原始 PDF 页面的字体资源
    设置每个 TextItem 的 pdf_font_key / pdf_base_font / font_subtype / font_encoding。

    这是后续保存时直接复用原始字体的关键步骤，
    避免模糊匹配导致的字体错配问题。
    """
    try:
        fonts_res = pike_page.Resources.get('/Font', {})
    except Exception:
        return

    # 构建两套字体回查表：
    # - cjk_lookup: 优先 Type0/CID 字体（用于中文等非 ASCII 文本）
    # - latin_lookup: 优先 TrueType/Type1 字体（用于 ASCII 文本）
    cjk_lookup = {}
    latin_lookup = {}

    for fkey_str, fobj in fonts_res.items():
        bf = str(fobj.get('/BaseFont', ''))
        bf_clean = bf.lstrip('/')
        subtype = str(fobj.get('/Subtype', ''))
        encoding = str(fobj.get('/Encoding', ''))

        clean = bf_clean.split('+', 1)[-1] if '+' in bf_clean else bf_clean
        is_subset = '+' in bf_clean

        is_bold = '-Bold' in clean
        is_italic = '-Italic' in clean or '-Oblique' in clean

        base = clean
        for sfx in ('-BoldItalic', '-BoldOblique', '-Bold', '-Italic', '-Oblique'):
            if base.endswith(sfx):
                base = base[:-len(sfx)]
                break

        is_type0 = (subtype == '/Type0')
        is_identity = ('Identity' in encoding)

        info = (str(fkey_str), bf_clean, subtype, encoding)
        base_key = base.replace(' ', '')

        # CJK 优先级: Type0+Identity > Type0 > 其他
        cjk_prio = 4 if (is_type0 and is_identity) else (3 if is_type0 else (2 if is_subset else 1))
        # Latin 优先级: 非Type0(TrueType/Type1) > Type0
        latin_prio = 4 if not is_type0 else (3 if is_subset else (2 if is_type0 and is_identity else 1))

        for lookup, prio in [(cjk_lookup, cjk_prio), (latin_lookup, latin_prio)]:
            lookup_key = (base_key, is_bold, is_italic)
            if lookup_key not in lookup or prio > lookup[lookup_key][1]:
                lookup[lookup_key] = (info, prio)
            exact_key = (clean.replace(' ', ''), False, False)
            if exact_key not in lookup or prio > lookup[exact_key][1]:
                lookup[exact_key] = (info, prio)

    def find_match(item_fn, item_bold, item_italic, lookup):
        """在给定的 lookup 表中查找最佳匹配。"""
        fn = item_fn.replace(' ', '')
        key = (fn, item_bold, item_italic)
        entry = lookup.get(key)
        if entry:
            return entry[0]
        base_fn = fn
        for sfx in ('-BoldItalic', '-BoldOblique', '-Bold', '-Italic', '-Oblique'):
            if base_fn.endswith(sfx):
                base_fn = base_fn[:-len(sfx)]
                break
        entry = lookup.get((base_fn, item_bold, item_italic))
        if entry:
            return entry[0]
        entry = lookup.get((base_fn, False, False))
        if entry:
            return entry[0]
        for (lk_name, lk_b, lk_i), (info, _prio) in lookup.items():
            if base_fn.lower() in lk_name.lower():
                return info
        return None

    # 为每个 TextItem 匹配字体
    text_items = page.get_items_of_type(TextItem)
    for item in text_items:
        if item.pdf_font_key is not None:
            continue

        fn = item.font_name or "Helvetica"
        bold = item.bold
        italic = item.italic
        is_ascii = item.text.isascii() if item.text else True

        # ASCII 文本优先使用 TrueType/Type1（标准字形映射）
        # 非 ASCII 文本优先使用 Type0/CID（正确的中文映射）
        match = None
        if is_ascii:
            match = find_match(fn, bold, italic, latin_lookup)
        if not match:
            match = find_match(fn, bold, italic, cjk_lookup)
        if not match:
            match = find_match(fn, bold, italic, latin_lookup)  # fallback

        if match:
            item.pdf_font_key = match[0]
            item.pdf_base_font = match[1]
            item.font_subtype = match[2].lstrip('/')
            item.font_encoding = match[3].lstrip('/')

    logger.debug(
        "字体注解完成: %d/%d 个 TextItem 已关联原始字体资源",
        sum(1 for t in text_items if t.pdf_font_key is not None),
        len(text_items)
    )


# ----------------------------------------------------------------------
# 图像提取
# ----------------------------------------------------------------------
def _image_bytes_loader(doc: "fitz.Document", xref: int, smask: int):
    """返回一个函数：调用时才从 PDF 取出这张图片的字节（带透明蒙版的合成为 PNG）。"""
    def load() -> bytes:
        if getattr(doc, "is_closed", False):
            return b""
        with suppress_mupdf_errors():
            if smask:
                try:
                    base = fitz.Pixmap(doc, xref)
                    mask = fitz.Pixmap(doc, smask)
                    if base.alpha:
                        base = fitz.Pixmap(base, 0)
                    if base.colorspace and base.colorspace.n > 3:
                        base = fitz.Pixmap(fitz.csRGB, base)
                    return fitz.Pixmap(base, mask).tobytes("png")
                except Exception:
                    logger.debug("合成图片蒙版失败 (xref=%s)，改取原图", xref, exc_info=True)
            info = doc.extract_image(xref)
            return (info or {}).get("image") or b""
    return load


def _image_placements(fitz_page: fitz.Page, image_list) -> List[Tuple[int, "fitz.Quad"]]:
    """图片在页面上的位置：[(xref, 四边形（页面坐标，已按 /Rotate 转好方向）), ...]。

    先按图片的资源名对应（不用解码图片，扫描件也很快）；对不上时再用
    PyMuPDF 的 MD5 比对（要解码每张图片，较慢）。"""
    by_name: Dict[str, int] = {}
    dup = set()
    for info in image_list:
        name = info[7]
        if name in by_name and by_name[name] != info[0]:
            dup.add(name)
        by_name[name] = info[0]
    try:
        import pymupdf as _pm
        reporter = getattr(_pm, "JM_image_reporter", None)
        if reporter is not None and not dup:
            # 这里给出的位置已经是转过 /Rotate 之后的页面坐标
            found = []
            for name, quad in reporter(fitz_page._pdf_page()):
                xref = by_name.get(name)
                if xref is None:
                    raise LookupError(name)
                found.append((xref, fitz.Quad(quad)))
            return found
    except Exception:
        logger.debug("按资源名定位图片失败，改用逐张比对", exc_info=True)
    out = []
    try:
        # get_image_info 给的是未旋转坐标，要再按 /Rotate 转到页面坐标
        rot_m = fitz_page.rotation_matrix if fitz_page.rotation else fitz.Identity
        for info in fitz_page.get_image_info(xrefs=True):
            xref = info.get("xref") or 0
            if xref and info.get("bbox"):
                m = fitz.Matrix(info.get("transform") or (1, 0, 0, 1, 0, 0))
                out.append((xref, fitz.Rect(0, 0, 1, 1).quad * m * rot_m))
    except Exception:
        logger.debug("定位图片失败", exc_info=True)
    return out


def _extract_images(page: Page, fitz_page: fitz.Page,
                    pike_page: pikepdf.Page) -> None:
    """提取页面中的图像，创建 ImageItem（图片字节等到用时才读取）。"""
    import math
    try:
        # (xref, smask, width, height, bpc, colorspace, alt, name, filter, referencer)
        image_list = fitz_page.get_images(full=True)
    except Exception as e:
        logger.warning("提取图像列表失败: %s", e)
        return
    if not image_list:
        return
    meta = {info[0]: info for info in image_list}
    doc = fitz_page.parent
    page_rect = fitz_page.rect
    page_area = max(1.0, page_rect.width * page_rect.height)

    for n, (xref, q) in enumerate(_image_placements(fitz_page, image_list)):
        try:
            info = meta.get(xref)
            if info is None:
                continue
            bbox = q.rect
            if bbox.is_empty or bbox.width < 0.5 or bbox.height < 0.5:
                continue
            # 图片“上边”的方向就是它在页面上转过的角度（y 向下，顺时针为正，与 Qt 一致）
            angle = math.degrees(math.atan2(q.ur.y - q.ul.y, q.ur.x - q.ul.x)) % 360
            if min(abs(angle - a) for a in (0, 360)) < 0.5:
                angle = 0.0
            w = abs(q.ur - q.ul)
            h = abs(q.ll - q.ul)
            if angle:
                c = bbox.tl + (bbox.br - bbox.tl) * 0.5
                item_rect = Rect(c.x - w / 2, c.y - h / 2, w, h)
            else:
                item_rect = Rect(bbox.x0, bbox.y0, bbox.width, bbox.height)
            item = ImageItem(
                image_data=b"",
                rect=item_rect,
                original_size=(int(info[2] or 100), int(info[3] or 100)),
                keep_aspect_ratio=False,
                opacity=0.0,  # 原图由 PDF 背景显示
            )
            item.rotation = round(angle, 3) if angle else 0
            item.set_lazy_source(_image_bytes_loader(doc, xref, info[1]), (xref, n))
            # 铺满整页的图（扫描件、背景图）默认锁定，免得框选、点文字时被拖走
            if bbox.width * bbox.height >= page_area * 0.85:
                item.locked = True
            page.add_item(item)
        except Exception as e:
            logger.debug("处理图像 (xref=%s) 时出错: %s", xref, e)

    logger.debug("提取图像完成，共添加 %d 个 ImageItem。",
                 len(page.get_items_of_type(ImageItem)))


# ----------------------------------------------------------------------
# 矢量图形提取
# ----------------------------------------------------------------------
def _extract_shapes(page: Page, fitz_page: fitz.Page) -> None:
    """提取页面中的矢量图形（路径），转换为 ShapeItem。"""
    try:
        drawings = fitz_page.get_drawings()
    except Exception as e:
        logger.warning("提取矢量图形失败: %s", e)
        return

    for drawing in drawings:
        try:
            # drawing 是一个字典，包含 items (路径操作) 和 rect
            rect = drawing.get("rect")
            if rect is None:
                continue
            # get_drawings 是未旋转坐标，换成页面坐标
            rect = _to_page_rect(fitz_page, rect)

            # 转换 rect (fitz.Rect) 为我们的 Rect
            width = rect.x1 - rect.x0
            height = rect.y1 - rect.y0
            shape_rect = Rect(rect.x0, rect.y0, width, height)

            # 提取颜色和线宽（简化处理，取第一个描边/填充操作）
            stroke_color = (0, 0, 0)
            fill_color = None
            line_width = 1.0
            points = []

            for item in drawing.get("items", []):
                op = item[0]  # 操作符，如 "l", "c", "m", "re", "h", "S", "f" 等
                if op == "re":
                    # 矩形，我们保留为矩形类型
                    pass
                elif op in ("l", "m"):
                    # 直线/移动
                    point = item[1:]  # (x, y)
                    points.append(Point(point[0] - shape_rect.x,
                                        point[1] - shape_rect.y))
                elif op == "c":
                    # 贝塞尔曲线，仅记录控制点，简化存入 points
                    for i in range(3):
                        pt = item[1 + 2*i: 3 + 2*i]
                        points.append(Point(pt[0] - shape_rect.x,
                                            pt[1] - shape_rect.y))
                # 填充和描边颜色提取简化
                if op == "f" and fill_color is None:
                    fill_color = drawing.get("fill", (0, 0, 0))
                    fill_color = tuple(c for c in fill_color)  # RGB float
                if op in ("S", "s", "B", "b") and stroke_color == (0, 0, 0):
                    stroke = drawing.get("color", (0, 0, 0))
                    stroke_color = tuple(stroke)
                    line_width = drawing.get("width", 1.0)

            # 根据路径类型确定 ShapeType，这里简单以第一个操作决定
            shape_type = ShapeType.POLYGON
            if points:
                shape_item = ShapeItem(
                    shape_type=shape_type,
                    rect=shape_rect,
                    points=points,
                    fill_color=fill_color,
                    stroke_color=stroke_color,
                    stroke_width=line_width,
                    opacity=0.0,  # WPS风格：原图形由fitz背景渲染
                )
                page.add_item(shape_item)
        except Exception as e:
            logger.debug("处理矢量图形时出错: %s", e)

    logger.debug("提取矢量图形完成，共添加 %d 个 ShapeItem。",
                 len(page.get_items_of_type(ShapeItem)))


# ----------------------------------------------------------------------
# 链接提取
# ----------------------------------------------------------------------
def _extract_links(page: Page, fitz_page: fitz.Page) -> None:
    """提取页面上的超链接和内部跳转链接，创建 LinkItem。"""
    try:
        links = fitz_page.get_links()
    except Exception as e:
        logger.warning("提取链接失败: %s", e)
        return

    for link in links:
        try:
            kind = link.get("kind")
            rect = link.get("from")
            if rect is None:
                continue
            width = rect.x1 - rect.x0
            height = rect.y1 - rect.y0
            link_rect = Rect(rect.x0, rect.y0, width, height)

            if kind == fitz.LINK_URI:
                url = link.get("uri", "")
                if url:
                    link_item = LinkItem(url=url, rect=link_rect)
                    page.add_item(link_item)
            elif kind == fitz.LINK_GOTO:
                target_page = link.get("page")
                if target_page is not None:
                    link_item = LinkItem(page_link=target_page, rect=link_rect)
                    page.add_item(link_item)
            # 其他链接类型暂忽略
        except Exception as e:
            logger.debug("处理链接时出错: %s", e)

    logger.debug("提取链接完成，共添加 %d 个 LinkItem。",
                 len(page.get_items_of_type(LinkItem)))


# ----------------------------------------------------------------------
# 表单域提取
# ----------------------------------------------------------------------
def widget_signature(widget) -> tuple:
    """用来在复制出来的页面上找回同一个原表单域：(类型编号, 域名, 外框)。
    外框用 widget.rect 原值（未旋转坐标，与保存时比对用的是同一套坐标）。"""
    r = widget.rect
    return (int(widget.field_type), widget.field_name or "",
            (round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)))


_WIDGET_KINDS = {
    getattr(fitz, "PDF_WIDGET_TYPE_BUTTON", 1): "button",
    getattr(fitz, "PDF_WIDGET_TYPE_CHECKBOX", 2): "checkbox",
    getattr(fitz, "PDF_WIDGET_TYPE_COMBOBOX", 3): "combobox",
    getattr(fitz, "PDF_WIDGET_TYPE_LISTBOX", 4): "listbox",
    getattr(fitz, "PDF_WIDGET_TYPE_RADIOBUTTON", 5): "radio",
    getattr(fitz, "PDF_WIDGET_TYPE_SIGNATURE", 6): "signature",
    getattr(fitz, "PDF_WIDGET_TYPE_TEXT", 7): "text",
}
_FIELD_READ_ONLY = getattr(fitz, "PDF_FIELD_IS_READ_ONLY", 1)
_FIELD_REQUIRED = getattr(fitz, "PDF_FIELD_IS_REQUIRED", 2)
_TX_MULTILINE = getattr(fitz, "PDF_TX_FIELD_IS_MULTILINE", 4096)


def _choice_options(widget) -> List[str]:
    """下拉列表 / 列表框的选项。choice_values 可能是字符串，也可能是 [导出值, 显示文字]。"""
    out = []
    for v in (getattr(widget, "choice_values", None) or []):
        if isinstance(v, (list, tuple)):
            v = v[-1] if v else ""
        s = str(v)
        if s and s not in out:
            out.append(s)
    return out


def _extract_form_fields(page: Page, fitz_page: fitz.Page) -> None:
    """把页面上的表单域（widget）读成 FormFieldItem，记下原 widget 的位置以便保存时就地修改。

    与批注一样，坐标换算成按页面旋转后的坐标（页面上其它内容都是这套坐标）。
    """
    from ..core import form_data
    try:
        widgets = list(fitz_page.widgets())
    except Exception as e:
        logger.warning("提取表单域失败: %s", e)
        return
    to_page = fitz_page.rotation_matrix if fitz_page.rotation else None

    for widget in widgets:
        try:
            frect = fitz.Rect(widget.rect)
            if to_page is not None:
                frect = frect * to_page
            frect.normalize()
            field_rect = Rect(frect.x0, frect.y0, frect.width, frect.height)

            field_type_str = _WIDGET_KINDS.get(int(widget.field_type), "button")
            flags = int(getattr(widget, "field_flags", 0) or 0)
            raw_value = widget.field_value
            on_state = "Yes"
            options: List[str] = []
            if field_type_str in ("checkbox", "radio"):
                try:
                    on_state = str(widget.on_state() or "Yes").lstrip("/")
                except Exception:
                    on_state = "Yes"
                if on_state in ("", "Off", "True"):
                    on_state = "Yes"
                checked = form_data.read_check_state(raw_value, on_state, field_type_str)
                value = on_state if checked else form_data.OFF
            else:
                if isinstance(raw_value, (list, tuple)):
                    raw_value = raw_value[0] if raw_value else ""
                value = "" if raw_value is None else str(raw_value)
                if field_type_str in ("combobox", "listbox"):
                    options = _choice_options(widget)
            try:
                font_size = float(getattr(widget, "text_fontsize", 0) or 0)
            except Exception:
                font_size = 0.0

            form_item = FormFieldItem(
                field_type=field_type_str,
                rect=field_rect,
                field_name=widget.field_name or "",
                default_value=value,
                options=options,
                on_state=on_state,
                required=bool(flags & _FIELD_REQUIRED),
                read_only=bool(flags & _FIELD_READ_ONLY),
                multiline=field_type_str == "text" and bool(flags & _TX_MULTILINE),
                font_size=font_size,
                tooltip=str(getattr(widget, "field_label", "") or ""),
                name=form_data.TYPE_LABELS.get(field_type_str, "表单域"),
            )
            form_item._src_widget = widget_signature(widget)
            page.add_item(form_item)
        except Exception as e:
            logger.debug("处理表单域时出错: %s", e)

    logger.debug("提取表单域完成，共添加 %d 个 FormFieldItem。",
                 len(page.get_items_of_type(FormFieldItem)))

# ----------------------------------------------------------------------
# 批注提取
# ----------------------------------------------------------------------
# PDF 注释类型编号（与 PyMuPDF 的 PDF_ANNOT_* 常量一致）
_ANNOT_TEXT = getattr(fitz, "PDF_ANNOT_TEXT", 0)
_ANNOT_LINE = getattr(fitz, "PDF_ANNOT_LINE", 3)
_ANNOT_SQUARE = getattr(fitz, "PDF_ANNOT_SQUARE", 4)
_ANNOT_CIRCLE = getattr(fitz, "PDF_ANNOT_CIRCLE", 5)
_ANNOT_HIGHLIGHT = getattr(fitz, "PDF_ANNOT_HIGHLIGHT", 8)
_ANNOT_UNDERLINE = getattr(fitz, "PDF_ANNOT_UNDERLINE", 9)
_ANNOT_STRIKEOUT = getattr(fitz, "PDF_ANNOT_STRIKE_OUT", 11)
_ANNOT_INK = getattr(fitz, "PDF_ANNOT_INK", 15)
_ANNOT_HIDDEN = getattr(fitz, "PDF_ANNOT_IS_HIDDEN", 2)
_ANNOT_LOCKED = getattr(fitz, "PDF_ANNOT_IS_LOCKED", 128)
_LE_NONE = getattr(fitz, "PDF_ANNOT_LE_NONE", 0)

_ANNOT_KINDS = {
    _ANNOT_HIGHLIGHT: AnnotationType.HIGHLIGHT,
    _ANNOT_UNDERLINE: AnnotationType.UNDERLINE,
    _ANNOT_STRIKEOUT: AnnotationType.STRIKEOUT,
    _ANNOT_TEXT: AnnotationType.NOTE,
    _ANNOT_INK: AnnotationType.FREEHAND,
    _ANNOT_SQUARE: AnnotationType.RECTANGLE,
    _ANNOT_CIRCLE: AnnotationType.ELLIPSE,
    _ANNOT_LINE: AnnotationType.LINE,
}


def annot_signature(annot) -> tuple:
    """用来在复制出来的页面上重新找到同一条原批注：(类型编号, 外框, /NM 名称)。
    外框用 annot.rect 原值（与保存时比对用的是同一套坐标）。"""
    r = annot.rect
    try:
        name = (annot.info or {}).get("id", "") or ""
    except Exception:
        name = ""
    return (annot.type[0], (round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)), name)


def _annot_rgb(values) -> Optional[Tuple[float, float, float]]:
    """PDF 颜色数组（灰度 / RGB / CMYK）→ RGB 0~1。"""
    if not values:
        return None
    v = [float(c) for c in values]
    if len(v) == 1:
        return (v[0], v[0], v[0])
    if len(v) == 3:
        return (v[0], v[1], v[2])
    if len(v) == 4:
        c, m, y, k = v
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def _extract_annotations(page: Page, fitz_page: fitz.Page) -> None:
    """把原文件里已有的高亮、下划线、删除线、便签、墨迹和图形批注读成 AnnotationItem。

    读进来的批注与其它原始内容一样标记为“原始内容”：没改动时保存会原样保留
    原文件里的那条批注（不会重复写入）；改过或删除时，保存会删掉原来那条，
    再按新内容写一条（见 fitz_saver.apply_erasures）。
    """
    try:
        annots = list(fitz_page.annots())
    except Exception as e:
        logger.warning("读取批注失败: %s", e)
        return
    # PyMuPDF 的批注坐标是未旋转页面坐标；页面上其它内容（get_text 等）
    # 是按页面旋转后的坐标，这里统一换算过去
    to_page = fitz_page.rotation_matrix if fitz_page.rotation else None

    def conv_point(pt) -> Point:
        p = fitz.Point(pt)
        if to_page is not None:
            p = p * to_page
        return Point(p.x, p.y)

    count = 0
    for annot in annots:
        try:
            code = annot.type[0]
            kind = _ANNOT_KINDS.get(code)
            if kind is None:
                continue
            flags = int(getattr(annot, "flags", 0) or 0)
            if flags & _ANNOT_HIDDEN:
                continue
            frect = fitz.Rect(annot.rect)
            if to_page is not None:
                frect = frect * to_page
            frect.normalize()
            rect = Rect(frect.x0, frect.y0, frect.width, frect.height)

            colors = annot.colors or {}
            color = _annot_rgb(colors.get("stroke")) or (1.0, 0.9, 0.2)
            fill = _annot_rgb(colors.get("fill"))
            try:
                opacity = float(annot.opacity)
            except Exception:
                opacity = 1.0
            if opacity < 0 or opacity > 1:
                opacity = 1.0
            border = getattr(annot, "border", None) or {}
            width = float(border.get("width", 1.0) or 1.0)
            if width <= 0:
                width = 1.0
            info = annot.info or {}

            item = AnnotationItem(
                kind,
                rect=rect,
                color=color,
                fill_color=fill if kind in (AnnotationType.RECTANGLE, AnnotationType.ELLIPSE) else None,
                note_text=info.get("content", "") or "",
                author=info.get("title", "") or "",
                opacity=opacity,
                line_width=width,
                base_size=(rect.width, rect.height),
                locked=bool(flags & _ANNOT_LOCKED),
            )

            vertices = annot.vertices or []
            if kind in (AnnotationType.HIGHLIGHT, AnnotationType.UNDERLINE, AnnotationType.STRIKEOUT):
                # QuadPoints：每 4 个点一个四边形
                pts = [conv_point(v) for v in vertices]
                quads = []
                for i in range(0, len(pts) - 3, 4):
                    group = pts[i:i + 4]
                    xs = [p.x for p in group]
                    ys = [p.y for p in group]
                    quads.append(Rect(min(xs) - rect.x, min(ys) - rect.y,
                                      max(xs) - min(xs), max(ys) - min(ys)))
                item.quads = quads
            elif kind == AnnotationType.FREEHAND:
                strokes = []
                for stroke in vertices:
                    pts = [conv_point(v) for v in stroke]
                    strokes.append([Point(p.x - rect.x, p.y - rect.y) for p in pts])
                strokes = [s for s in strokes if s]
                if not strokes:
                    continue
                item.freehand_points = strokes[0]
                item.strokes = strokes[1:]
            elif kind == AnnotationType.LINE:
                pts = [conv_point(v) for v in vertices][:2]
                if len(pts) < 2:
                    continue
                item.freehand_points = [Point(p.x - rect.x, p.y - rect.y) for p in pts]
                try:
                    ends = annot.line_ends or (_LE_NONE, _LE_NONE)
                    start_le, end_le = int(ends[0]), int(ends[1])
                    if start_le != _LE_NONE or end_le != _LE_NONE:
                        item.annotation_type = AnnotationType.ARROW
                        if end_le == _LE_NONE:
                            # 只有起点带箭头：调换方向，箭头统一画在终点
                            item.freehand_points.reverse()
                except Exception:
                    pass

            item._src_annot = annot_signature(annot)
            page.add_item(item)
            count += 1
        except Exception as e:
            logger.debug("处理批注时出错: %s", e)

    if count:
        logger.debug("提取批注完成，共添加 %d 个 AnnotationItem。", count)
