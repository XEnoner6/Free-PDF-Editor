"""
PDF 解析器工具模块。提供 MuPDF 错误抑制等通用能力。
"""

import os
import sys
import logging
from contextlib import contextmanager

logger = logging.getLogger(__name__)

# Windows 上的 null 设备
_NULL_DEVICE = os.devnull


def page_text_dict(fitz_page, raw: bool = False) -> dict:
    """读页面文字层（"dict" / "rawdict" 结构），坐标为页面坐标（已按 /Rotate 转好方向，
    与 page.rect、批注、表单域以及编辑器里的内容项是同一套坐标）。

    不含批注和表单域外观里的文字：那些属于批注 / 表单域本身，不是页面正文。

    说明：PyMuPDF 的 page.get_text() 会临时把页面旋转设为 0，返回的是未旋转坐标，
    而且会把表单域的值、文本框批注的文字也当成正文；这里改用不含批注的显示列表取文字。
    """
    import fitz
    flags = fitz.TEXTFLAGS_RAWDICT if raw else fitz.TEXTFLAGS_DICT
    flags &= ~int(getattr(fitz, "TEXT_PRESERVE_IMAGES", 4))
    try:
        dl = fitz_page.get_displaylist(annots=False)
        tp = fitz.TextPage(dl.get_textpage(flags=flags))
        return tp.extractRAWDICT() if raw else tp.extractDICT()
    except Exception:
        logger.debug("用显示列表读取文字失败，改用 get_text 并换算坐标", exc_info=True)
    data = fitz_page.get_text("rawdict" if raw else "dict", flags=flags)
    rot = int(getattr(fitz_page, "rotation", 0) or 0) % 360
    if not rot:
        return data
    m = fitz_page.rotation_matrix

    def conv(bbox):
        r = fitz.Rect(bbox) * m
        r.normalize()
        return (r.x0, r.y0, r.x1, r.y1)

    vec = fitz.Matrix(m.a, m.b, m.c, m.d, 0, 0)
    for block in data.get("blocks", []):
        if "bbox" in block:
            block["bbox"] = conv(block["bbox"])
        for line in block.get("lines", []):
            line["bbox"] = conv(line["bbox"])
            d = fitz.Point(line.get("dir", (1, 0))) * vec
            line["dir"] = (d.x, d.y)
            for span in line.get("spans", []):
                span["bbox"] = conv(span["bbox"])
                if "origin" in span:
                    o = fitz.Point(span["origin"]) * m
                    span["origin"] = (o.x, o.y)
                for ch in span.get("chars", []):
                    ch["bbox"] = conv(ch["bbox"])
                    if "origin" in ch:
                        o = fitz.Point(ch["origin"]) * m
                        ch["origin"] = (o.x, o.y)
    return data


def page_text_in(fitz_page, clip) -> str:
    """读页面坐标（已旋转）中 clip 区域里的文字，按阅读顺序。"""
    import fitz
    r = fitz.Rect(clip)
    if int(getattr(fitz_page, "rotation", 0) or 0) % 360:
        # get_text 的 clip 用的是未旋转坐标
        r = r * fitz_page.derotation_matrix
        r.normalize()
    return fitz_page.get_text("text", clip=r, sort=True)


@contextmanager
def suppress_mupdf_errors():
    """
    上下文管理器：抑制 PyMuPDF (fitz) 向 stderr 输出的
    "syntax error: cannot find XObject resource" 等非致命警告。
    """
    old_stderr = sys.stderr
    try:
        sys.stderr = open(_NULL_DEVICE, 'w')
        yield
    finally:
        sys.stderr.close()
        sys.stderr = old_stderr


def page_plain_text(fitz_page) -> str:
    """页面正文的纯文字，和 page_text_dict 用的是同一套取字办法（不含批注、表单域里的字）。
    比解析成内容项快得多；查找时先用它判断“这一页有没有可能找到”，没有就不用解析这一页。"""
    import fitz
    flags = fitz.TEXTFLAGS_DICT & ~int(getattr(fitz, "TEXT_PRESERVE_IMAGES", 4))
    try:
        dl = fitz_page.get_displaylist(annots=False)
        return fitz.TextPage(dl.get_textpage(flags=flags)).extractText()
    except Exception:
        logger.debug("用显示列表读取文字失败，改用 get_text", exc_info=True)
    return fitz_page.get_text("text", flags=flags)
