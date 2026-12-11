"""
格式转换工具：PDF 转 Word / 图片 / 文本，图片转 PDF，压缩 PDF，文字识别（OCR）。

全部是不依赖界面的纯函数，方便在后台线程里跑。耗时的函数都接受一个进度回调
``callback(done, total)``，回调返回 False 表示用户点了取消，函数会抛出
:class:`ConvertCancelled` 并尽量不留下写了一半的文件。

可选依赖：
- PDF 转 Word 需要 ``pdf2docx``；
- 文字识别需要 ``rapidocr_onnxruntime``（或新版 ``rapidocr``），与截图翻译共用；
- 图片转 PDF 会用 Pillow 处理手机照片的旋转方向（没装也能用）。
"""

from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import threading
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Union

try:  # 没装 PyMuPDF 时模块仍可导入（页码解析等小工具不依赖它）
    import fitz  # type: ignore
except ImportError:  # pragma: no cover - 运行环境一定装了 PyMuPDF
    fitz = None  # type: ignore

logger = logging.getLogger(__name__)

Progress = Optional[Callable[[int, int], Optional[bool]]]


class ConvertError(Exception):
    """转换失败，消息可直接给用户看。"""


class ConvertCancelled(ConvertError):
    """用户取消。"""

    def __init__(self, msg: str = "已取消"):
        super().__init__(msg)


# ----------------------------------------------------------------------
# 小工具（不依赖 PyMuPDF，可单独测试）
# ----------------------------------------------------------------------
def _report(callback: Progress, done: int, total: int) -> None:
    """调用进度回调；回调明确返回 False 时视为取消。"""
    if callback is None:
        return
    if callback(done, total) is False:
        raise ConvertCancelled()


_RANGE_SPLIT = re.compile(r"[,，;；、\s]+")
_DASH = re.compile(r"\s*[-－–—~～]\s*")


def parse_page_range(text: str, page_count: int) -> List[int]:
    """把“1-3,5”这样的页码范围解析成从 0 开始的页码列表（保持输入顺序、去重）。

    空白表示全部页面。支持中文逗号、“-”或“~”连接，以及“5-”（到最后一页）、
    “-3”（从第一页起）的写法。页码超出范围时抛出 ValueError，消息可直接显示。
    """
    if page_count <= 0:
        raise ValueError("文档没有页面")
    text = (text or "").strip()
    if not text:
        return list(range(page_count))
    text = _DASH.sub("-", text)          # “4 ~ 5”“4－5” 统一成 “4-5”
    result: List[int] = []
    seen = set()
    for part in _RANGE_SPLIT.split(text):
        if not part:
            continue
        bounds = part.split("-")
        try:
            if len(bounds) == 1:
                start = end = int(bounds[0])
            elif len(bounds) == 2:
                start = int(bounds[0]) if bounds[0] else 1
                end = int(bounds[1]) if bounds[1] else page_count
            else:
                raise ValueError
        except ValueError:
            raise ValueError(f"页码范围写得不对：“{part}”。例如：1-3,5") from None
        if start < 1 or end < 1 or start > page_count or end > page_count:
            raise ValueError(f"页码超出范围：“{part}”。本文档共 {page_count} 页")
        step = 1 if end >= start else -1
        for p in range(start, end + step, step):
            if p - 1 not in seen:
                seen.add(p - 1)
                result.append(p - 1)
    if not result:
        raise ValueError("没有选中任何页面")
    return result


def format_size(num: int) -> str:
    """文件大小转成好读的文字，例如 1.5 MB。"""
    num = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(num)} B"
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"  # pragma: no cover


def _need_fitz():
    if fitz is None:
        raise ConvertError("缺少 PyMuPDF，请先安装：pip install PyMuPDF")


def _pages_or_all(fitz_doc, pages: Optional[Sequence[int]]) -> List[int]:
    n = fitz_doc.page_count
    if pages is None:
        return list(range(n))
    out = [int(p) for p in pages if 0 <= int(p) < n]
    if not out:
        raise ConvertError("没有可处理的页面")
    return out


def _atomic_write(path: str, data: bytes) -> None:
    """先写临时文件再改名，写失败时不会留下半个文件。"""
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp~"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise ConvertError(f"无法写入文件：{path}\n{e}") from e


def _save_pdf(doc, out_path: str, **extra) -> None:
    """把 fitz 文档压紧后写到 out_path（先在内存生成，成功后再落盘）。"""
    kwargs = dict(garbage=3, deflate=True)
    kwargs.update(extra)
    try:
        data = doc.tobytes(**kwargs)
    except TypeError:
        # 旧版 PyMuPDF 不认识某些参数（例如 use_objstms），去掉再试
        for k in ("use_objstms", "deflate_images", "deflate_fonts", "clean"):
            kwargs.pop(k, None)
        data = doc.tobytes(**kwargs)
    _atomic_write(out_path, data)


def _pix_bytes(pix, fmt: str, quality: int = 90) -> bytes:
    """Pixmap 转 PNG / JPEG 字节。"""
    if fmt == "png":
        return pix.tobytes("png")
    # JPEG 不支持透明和 CMYK：去掉透明通道、转成 RGB
    if pix.alpha:
        pix = fitz.Pixmap(pix, 0)
    if pix.colorspace is not None and pix.colorspace.n > 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    try:
        return pix.tobytes("jpg", jpg_quality=quality)
    except TypeError:
        pass
    except Exception:
        logger.debug("PyMuPDF 输出 JPEG 失败，改用 Pillow", exc_info=True)
    try:
        return pix.pil_tobytes(format="JPEG", quality=quality, optimize=True)
    except Exception:
        return pix.tobytes("jpg")


# ----------------------------------------------------------------------
# PDF 转图片
# ----------------------------------------------------------------------
def export_images(fitz_doc, out_dir: str, dpi: int = 150, fmt: str = "png",
                  pages: Optional[Sequence[int]] = None, callback: Progress = None,
                  name_prefix: str = "page", quality: int = 90) -> List[str]:
    """每页导出一张图片，返回生成的文件路径列表。

    文件名形如 ``<name_prefix>_001.png``，页码从 1 开始、按文档页数补零。
    """
    _need_fitz()
    fmt = (fmt or "png").lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("png", "jpg"):
        raise ConvertError(f"不支持的图片格式：{fmt}")
    dpi = max(36, min(int(dpi), 1200))
    todo = _pages_or_all(fitz_doc, pages)
    os.makedirs(out_dir, exist_ok=True)
    width = max(3, len(str(fitz_doc.page_count)))
    written: List[str] = []
    total = len(todo)
    _report(callback, 0, total)
    try:
        for i, pno in enumerate(todo):
            page = fitz_doc[pno]
            try:
                pix = page.get_pixmap(dpi=dpi, alpha=False)
            except TypeError:  # 很旧的 PyMuPDF 没有 dpi 参数
                z = dpi / 72.0
                pix = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
            path = os.path.join(out_dir, f"{name_prefix}_{pno + 1:0{width}d}.{fmt}")
            _atomic_write(path, _pix_bytes(pix, fmt, quality))
            written.append(path)
            pix = None
            _report(callback, i + 1, total)
    except ConvertCancelled:
        # 取消时已经导出的图片保留（与常见软件一致），只告诉调用方
        logger.info("导出图片已取消，已生成 %d 张", len(written))
        raise
    return written


# ----------------------------------------------------------------------
# PDF 转文本
# ----------------------------------------------------------------------
def page_break_marker(page_number: int) -> str:
    return f"\n\n———————— 第 {page_number} 页 ————————\n\n"


def export_text(fitz_doc, path: str, pages: Optional[Sequence[int]] = None,
                callback: Progress = None, page_breaks: bool = True) -> int:
    """导出纯文本（UTF-8 带 BOM，Windows 记事本也能正确识别中文）。

    page_breaks 为 True 时在每页前加一行“第 N 页”分隔。返回写入的字符数。
    """
    _need_fitz()
    todo = _pages_or_all(fitz_doc, pages)
    parts: List[str] = []
    total = len(todo)
    _report(callback, 0, total)
    for i, pno in enumerate(todo):
        page = fitz_doc[pno]
        try:
            text = page.get_text("text", sort=True)
        except TypeError:
            text = page.get_text("text")
        text = (text or "").replace("\r\n", "\n").rstrip()
        if page_breaks:
            parts.append(page_break_marker(pno + 1).lstrip("\n") if i == 0 else page_break_marker(pno + 1))
        elif i:
            parts.append("\n\f\n")
        parts.append(text)
        _report(callback, i + 1, total)
    content = "".join(parts) + "\n"
    _atomic_write(path, content.encode("utf-8-sig"))
    return len(content)


# ----------------------------------------------------------------------
# PDF 转 Word
# ----------------------------------------------------------------------
class _StopConversion(BaseException):
    """从 pdf2docx 的日志回调里中断转换。

    继承 BaseException 而不是 Exception：pdf2docx 会用 ``except Exception``
    吞掉单页出错继续转换，取消信号不能被它吞掉。
    """


_PHASE = re.compile(r"\[(\d)\s*/\s*(\d)\]")
_PAGE = re.compile(r"\((\d+)\s*/\s*(\d+)\)")


class _Pdf2DocxProgress(logging.Handler):
    """pdf2docx 没有进度回调，只会打日志：“[3/4] Parsing pages...”“(2/10) Page 2”。
    这里从日志里读出进度，并借此实现取消。只处理当前线程发出的日志。"""

    def __init__(self, callback: Progress, n_pages: int):
        super().__init__(level=logging.DEBUG)
        self._callback = callback
        self._thread = threading.get_ident()
        self._n = max(1, n_pages)
        self._phase = 0
        self._done = 0
        self._cancelled = False
        self.addFilter(self._watch)

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def _watch(self, record: logging.LogRecord) -> bool:
        if record.thread != self._thread:
            return False
        try:
            msg = record.getMessage()
        except Exception:
            return False
        m = _PHASE.search(msg)
        if m:
            self._phase = int(m.group(1))
            if self._phase >= 4:
                self._done = max(self._done, self._n)
        m = _PAGE.search(msg)
        if m:
            # 第 3 步解析页面占前一半进度，第 4 步生成 Word 占后一半
            cur = int(m.group(1))
            self._done = max(self._done, cur + (self._n if self._phase >= 4 else 0))
        if self._callback is not None:
            res = self._callback(min(self._done, 2 * self._n), 2 * self._n)
            if res is False:
                self._cancelled = True
                raise _StopConversion()
        return False  # 不真正输出，免得刷屏

    def emit(self, record):  # pragma: no cover - 过滤器总是返回 False
        pass


def pdf2docx_available() -> bool:
    try:
        import importlib
        importlib.import_module("pdf2docx")
        return True
    except Exception:
        return False


def export_word(pdf_path: str, docx_path: str, pages: Optional[Sequence[int]] = None,
                callback: Progress = None, password: Optional[str] = None) -> str:
    """用 pdf2docx 把 PDF 转成 Word（.docx）。pages 为从 0 开始的页码列表。"""
    try:
        from pdf2docx import Converter  # type: ignore
    except ImportError as e:
        raise ConvertError("PDF 转 Word 需要安装 pdf2docx 组件：\npip install pdf2docx") from e
    except Exception as e:  # pdf2docx 依赖的 opencv 等装坏了
        raise ConvertError(f"pdf2docx 组件加载失败：{e}\n可以试试重新安装：pip install -U pdf2docx") from e

    if not os.path.isfile(pdf_path):
        raise ConvertError(f"找不到文件：{pdf_path}")
    page_list = [int(p) for p in pages] if pages is not None else None
    n = len(page_list) if page_list is not None else 0
    if not n and fitz is not None:
        try:
            with fitz.open(pdf_path) as d:
                n = d.page_count
        except Exception:
            n = 1
    _report(callback, 0, 2 * max(1, n))

    out = os.path.abspath(docx_path)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    tmp = out + ".tmp~.docx"
    watcher = _Pdf2DocxProgress(callback, n)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(watcher)
    if root.level > logging.INFO:
        root.setLevel(logging.INFO)  # 否则 pdf2docx 的进度日志根本不会产生
    cv = None
    try:
        try:
            cv = Converter(pdf_path, password=password) if password else Converter(pdf_path)
        except TypeError:
            cv = Converter(pdf_path)
        kwargs = {}
        if page_list is not None:
            kwargs["pages"] = page_list
        cv.convert(tmp, **kwargs)
    except _StopConversion:
        _remove_quiet(tmp)
        raise ConvertCancelled() from None
    except ConvertCancelled:
        _remove_quiet(tmp)
        raise
    except Exception as e:
        _remove_quiet(tmp)
        logger.exception("PDF 转 Word 失败")
        raise ConvertError(f"PDF 转 Word 失败：{e}") from e
    finally:
        root.removeHandler(watcher)
        root.setLevel(old_level)
        if cv is not None:
            try:
                cv.close()
            except Exception:
                pass
    if watcher.cancelled:
        _remove_quiet(tmp)
        raise ConvertCancelled()
    try:
        os.replace(tmp, out)
    except OSError as e:
        _remove_quiet(tmp)
        raise ConvertError(f"无法写入文件：{out}\n文件可能正被 Word 等程序打开。\n{e}") from e
    _report(callback, 2 * max(1, n), 2 * max(1, n))
    return out


def _remove_quiet(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# ----------------------------------------------------------------------
# 图片转 PDF
# ----------------------------------------------------------------------
A4 = (595.28, 841.89)
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff",
                    ".webp", ".pnm", ".pgm", ".ppm", ".jxr", ".jpx", ".jp2")


def fit_rect(img_w: float, img_h: float, box: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
    """按比例把 img_w×img_h 放进 box(x0,y0,x1,y1) 并居中，返回放置矩形。"""
    bx0, by0, bx1, by1 = box
    bw, bh = bx1 - bx0, by1 - by0
    if img_w <= 0 or img_h <= 0 or bw <= 0 or bh <= 0:
        return box
    s = min(bw / img_w, bh / img_h)
    w, h = img_w * s, img_h * s
    x0 = bx0 + (bw - w) / 2
    y0 = by0 + (bh - h) / 2
    return (x0, y0, x0 + w, y0 + h)


def _load_image(path: str) -> Tuple[bytes, float, float]:
    """读图片，返回 (可插入 PDF 的字节, 宽度pt, 高度pt)。

    手机照片常带 EXIF 旋转标记，PDF 里不认，这里用 Pillow 先转正；
    PyMuPDF 不认识的格式（如 webp）也用 Pillow 转成 PNG/JPEG。
    """
    with open(path, "rb") as f:
        raw = f.read()
    try:
        from PIL import Image, ImageOps  # type: ignore
    except ImportError:
        Image = None  # type: ignore
    if Image is not None:
        try:
            img = Image.open(io.BytesIO(raw))
            fmt = (img.format or "").upper()
            dpi = img.info.get("dpi") or (0, 0)
            try:
                xdpi = float(dpi[0]) or 0.0
                ydpi = float(dpi[1]) or xdpi
            except Exception:
                xdpi = ydpi = 0.0
            if not (50 <= xdpi <= 2400):
                xdpi = ydpi = 96.0
            if not (50 <= ydpi <= 2400):
                ydpi = xdpi
            orientation = 1
            try:
                orientation = int(img.getexif().get(0x0112, 1) or 1)
            except Exception:
                pass
            if getattr(img, "n_frames", 1) > 1:
                img.seek(0)
            if orientation != 1:
                img = ImageOps.exif_transpose(img)
                if orientation in (5, 6, 7, 8):
                    xdpi, ydpi = ydpi, xdpi
            w_pt = img.width * 72.0 / xdpi
            h_pt = img.height * 72.0 / ydpi
            if orientation == 1 and fmt in ("JPEG", "PNG"):
                return raw, w_pt, h_pt            # 原样插入，不重新压缩
            buf = io.BytesIO()
            has_alpha = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
            if fmt == "JPEG" and not has_alpha:
                img.convert("RGB" if img.mode not in ("L", "RGB", "CMYK") else img.mode).save(
                    buf, "JPEG", quality=92)
            else:
                if img.mode not in ("1", "L", "LA", "RGB", "RGBA", "P"):
                    img = img.convert("RGBA" if has_alpha else "RGB")
                img.save(buf, "PNG")
            return buf.getvalue(), w_pt, h_pt
        except Exception:
            logger.debug("Pillow 读取 %s 失败，改用 PyMuPDF", path, exc_info=True)
    _need_fitz()
    try:
        pix = fitz.Pixmap(raw)
    except Exception as e:
        raise ConvertError(f"无法读取图片：{os.path.basename(path)}\n{e}") from e
    xres = getattr(pix, "xres", 0) or 96
    yres = getattr(pix, "yres", 0) or xres
    if not (50 <= xres <= 2400):
        xres = yres = 96
    return raw, pix.width * 72.0 / xres, pix.height * 72.0 / yres


def images_to_pdf(image_paths: Sequence[str], out_path: str, page_size: str = "A4",
                  margin: float = 0.0, callback: Progress = None) -> int:
    """把多张图片合成一个 PDF，每张一页。返回页数。

    page_size: "A4" 每页 A4（横图自动用横向 A4，图片按比例居中）；
               "fit" 页面大小与图片一致。
    """
    _need_fitz()
    paths = [p for p in image_paths if p]
    if not paths:
        raise ConvertError("没有选择图片")
    mode = (page_size or "A4").lower()
    out = fitz.open()
    total = len(paths)
    try:
        _report(callback, 0, total)
        for i, path in enumerate(paths):
            data, w_pt, h_pt = _load_image(path)
            if mode == "fit":
                page = out.new_page(width=max(w_pt, 1), height=max(h_pt, 1))
                rect = page.rect
            else:
                pw, ph = A4
                if w_pt > h_pt:
                    pw, ph = ph, pw
                page = out.new_page(width=pw, height=ph)
                m = max(0.0, float(margin))
                rect = fitz.Rect(*fit_rect(w_pt, h_pt, (m, m, pw - m, ph - m)))
            try:
                page.insert_image(rect, stream=data, keep_proportion=True)
            except Exception as e:
                raise ConvertError(f"无法插入图片：{os.path.basename(path)}\n{e}") from e
            _report(callback, i + 1, total)
        _save_pdf(out, out_path)
        return out.page_count
    finally:
        out.close()


# ----------------------------------------------------------------------
# 压缩 PDF
# ----------------------------------------------------------------------
# 图片高于 threshold DPI 的降到 target DPI；quality 是 JPEG 质量。threshold=None 不动图片。
COMPRESS_LEVELS: Dict[str, Dict] = {
    "轻度": dict(threshold=None, target=None, quality=None,
               desc="只清理冗余数据、压缩字体，画质不变"),
    "标准": dict(threshold=200, target=150, quality=75,
               desc="图片降到 150 DPI，适合屏幕阅读和打印"),
    "强力": dict(threshold=120, target=96, quality=55,
               desc="图片降到 96 DPI，文件最小，适合传输"),
}
COMPRESS_LEVEL_NAMES = list(COMPRESS_LEVELS)


def _level_params(level) -> Dict:
    if isinstance(level, int):
        level = COMPRESS_LEVEL_NAMES[max(0, min(level, len(COMPRESS_LEVEL_NAMES) - 1))]
    if level not in COMPRESS_LEVELS:
        raise ConvertError(f"不认识的压缩级别：{level}")
    return COMPRESS_LEVELS[level]


def _open_input(src):
    """src 可以是路径、PDF 字节或 fitz.Document；返回 (新打开的文档, 原大小)。
    总是在副本上操作，不改动调用方的文档；也不占着原文件（输出可以覆盖原文件）。"""
    if isinstance(src, (bytes, bytearray)):
        data = bytes(src)
    elif isinstance(src, (str, os.PathLike)):
        try:
            with open(src, "rb") as f:
                data = f.read()
        except OSError as e:
            raise ConvertError(f"无法读取文件：{src}\n{e}") from e
    else:  # fitz.Document
        data = src.tobytes(garbage=3, deflate=True)
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:
        raise ConvertError(f"无法打开 PDF：{e}") from e
    if doc.needs_pass:
        doc.close()
        raise ConvertError("这个 PDF 有打开密码，请先在编辑器里打开它再压缩")
    return doc, data


def _image_dpi(width_px: int, height_px: int, rect) -> float:
    """图片在页面上的实际分辨率（取两个方向里较大的那个）。"""
    w_in = abs(rect.width) / 72.0
    h_in = abs(rect.height) / 72.0
    if w_in <= 0 or h_in <= 0:
        return 0.0
    return max(width_px / w_in, height_px / h_in)


def _scaled_image_bytes(pix, new_w: int, new_h: int, quality: int) -> Optional[bytes]:
    """把 Pixmap 缩小到 new_w×new_h，无透明的存 JPEG，有透明的存 PNG。

    优先用 Pillow（缩放质量好、能控制 JPEG 质量），没有 Pillow 时用 PyMuPDF 自带的缩放。
    """
    try:
        from PIL import Image  # type: ignore
        modes = {(1, 0): "L", (2, 1): "LA", (3, 0): "RGB", (4, 1): "RGBA"}
        mode = modes.get((pix.n, int(bool(pix.alpha))))
        if mode is not None and pix.stride == pix.width * pix.n:
            img = Image.frombytes(mode, (pix.width, pix.height), bytes(pix.samples))
            img = img.resize((new_w, new_h), getattr(Image, "LANCZOS", 1))
            buf = io.BytesIO()
            if pix.alpha:
                img.save(buf, "PNG", optimize=True)
            else:
                img.save(buf, "JPEG", quality=quality, optimize=True)
            return buf.getvalue()
    except ImportError:
        pass
    except Exception:
        logger.debug("Pillow 缩放图片失败，改用 PyMuPDF", exc_info=True)
    try:
        small = fitz.Pixmap(pix, new_w, new_h, None)   # 缩放副本
    except Exception:
        # 个别版本不支持任意缩放，退而求其次按 2 的倍数缩小
        try:
            small = fitz.Pixmap(pix)
            factor = 0
            while (small.width >> (factor + 1)) >= new_w and factor < 6:
                factor += 1
            if factor == 0:
                return None
            small.shrink(factor)
        except Exception:
            return None
    return small.tobytes("png") if small.alpha else _pix_bytes(small, "jpg", quality)


def _downsample_manual(doc, threshold: float, target: float, quality: int,
                       callback: Progress, base: int, total: int) -> int:
    """逐张检查图片，分辨率过高的缩小后用 Page.replace_image 替换。返回替换的张数。"""
    done_xrefs = set()
    replaced = 0
    for pno in range(doc.page_count):
        page = doc[pno]
        try:
            images = page.get_images(full=True)
        except Exception:
            images = []
        for info in images:
            xref, smask, width, height, bpc = info[0], info[1], info[2], info[3], info[4]
            filt = info[8] if len(info) > 8 else ""
            if xref in done_xrefs:
                continue
            done_xrefs.add(xref)
            # 黑白扫描件（JBIG2 / CCITT / 1 位）本身已经很小，转 JPEG 反而变大
            if bpc == 1 or filt in ("JBIG2Decode", "CCITTFaxDecode"):
                continue
            if width * height < 64 * 64:
                continue
            try:
                rects = page.get_image_rects(xref)
            except Exception:
                rects = []
            if not rects:
                continue  # 图片在表单对象里或无法定位，跳过
            # 同一张图出现多次时，按显示得最大的那次算（保证清晰）
            biggest = max(rects, key=lambda r: abs(r.width * r.height))
            dpi = _image_dpi(width, height, biggest)
            if dpi <= threshold:
                continue
            try:
                pix = fitz.Pixmap(doc, xref)
                if smask:
                    try:
                        pix = fitz.Pixmap(pix, fitz.Pixmap(doc, smask))
                    except Exception:
                        continue  # 透明通道合不上就不动它
                if pix.colorspace is not None and pix.colorspace.n > 3:
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                scale = target / dpi
                new_w = max(1, int(round(pix.width * scale)))
                new_h = max(1, int(round(pix.height * scale)))
                data = _scaled_image_bytes(pix, new_w, new_h, quality)
                if data is None:
                    continue
                try:
                    old_len = len(doc.xref_stream_raw(xref) or b"")
                except Exception:
                    old_len = 0
                if old_len and len(data) >= old_len:
                    continue  # 缩小后反而更大（例如原来就是高压缩率的图），保留原图
                page.replace_image(xref, stream=data)
                replaced += 1
            except Exception:
                logger.debug("压缩第 %d 页的图片 %s 失败，保留原图", pno + 1, xref, exc_info=True)
        _report(callback, base + pno + 1, total)
    return replaced


def compress_pdf(in_path_or_doc, out_path: str, level="标准", callback: Progress = None,
                 save_kwargs: Optional[Dict] = None) -> Tuple[int, int]:
    """压缩 PDF，返回 (原大小, 新大小)，单位字节。

    level: “轻度” / “标准” / “强力”（也可传 0/1/2）。
      - 所有级别：清理无用对象、压缩数据流、字体只保留用到的字；
      - 标准、强力：另外把分辨率过高的图片缩小并重新压缩。
    save_kwargs: 额外的保存参数（例如保留加密用的 encryption/owner_pw/user_pw/permissions）。
    压缩后反而变大时，直接输出原文件内容。
    """
    _need_fitz()
    params = _level_params(level)
    doc, original = _open_input(in_path_or_doc)
    old_size = len(original)
    try:
        n = doc.page_count
        do_images = params["threshold"] is not None
        total = (n if do_images else 0) + 2
        _report(callback, 0, total)

        if do_images:
            handled = False
            rewrite = getattr(doc, "rewrite_images", None)
            if callable(rewrite):
                # PyMuPDF 1.25.5 起有 Document.rewrite_images（MuPDF 自带的图片重采样）
                try:
                    # 黑白（1 位）图片不动：重新压缩反而会变大
                    try:
                        rewrite(dpi_threshold=params["threshold"], dpi_target=params["target"],
                                quality=params["quality"], bitonal=False)
                    except TypeError:
                        rewrite(dpi_threshold=params["threshold"], dpi_target=params["target"],
                                quality=params["quality"])
                    handled = True
                    _report(callback, n, total)
                except ConvertCancelled:
                    raise
                except Exception:
                    logger.debug("rewrite_images 失败，改为逐张处理", exc_info=True)
            if not handled:
                if not hasattr(fitz.Page, "replace_image"):
                    logger.info("PyMuPDF 版本过旧（没有 replace_image），跳过图片压缩")
                    _report(callback, n, total)
                else:
                    _downsample_manual(doc, params["threshold"], params["target"],
                                       params["quality"], callback, 0, total)

        if hasattr(doc, "subset_fonts"):
            try:
                doc.subset_fonts()
            except Exception:
                logger.debug("字体子集化失败，保留完整字体", exc_info=True)
        _report(callback, total - 1, total)

        kwargs = dict(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True,
                      clean=True, use_objstms=1)
        if save_kwargs:
            kwargs.update(save_kwargs)
        try:
            data = doc.tobytes(**kwargs)
        except TypeError:
            for k in ("use_objstms", "deflate_images", "deflate_fonts"):
                kwargs.pop(k, None)
            data = doc.tobytes(**kwargs)
        except Exception:
            # clean=True 偶尔会被个别畸形文件卡住，退一步再试
            kwargs.pop("clean", None)
            kwargs.pop("use_objstms", None)
            data = doc.tobytes(**kwargs)
    finally:
        doc.close()

    if len(data) >= old_size and not save_kwargs:
        data = original  # 已经压到头了，不能让文件变大
    _atomic_write(out_path, data)
    _report(callback, total, total)
    return old_size, len(data)


# ----------------------------------------------------------------------
# 文字识别（OCR）：生成可搜索、可选中文字的 PDF
# ----------------------------------------------------------------------
OcrItem = Tuple[List[Tuple[float, float]], str, float]


def normalize_ocr_result(kind: str, raw) -> List[OcrItem]:
    """把 RapidOCR 不同版本的结果统一成 [(四个角点, 文字, 置信度), ...]。

    - rapidocr_onnxruntime 1.x：``(result, elapse)``，result 为 [[box, text, score], ...] 或 None；
    - rapidocr 2.x：结果对象有 .boxes (N×4×2) / .txts / .scores。
    """
    items: List[OcrItem] = []
    if raw is None:
        return items
    if kind == "v1":
        result = raw[0] if isinstance(raw, tuple) else raw
        for entry in result or []:
            try:
                box, txt = entry[0], entry[1]
                score = float(entry[2]) if len(entry) > 2 else 1.0
            except Exception:
                continue
            pts = _box_points(box)
            if pts and str(txt).strip():
                items.append((pts, str(txt), score))
        return items
    boxes = getattr(raw, "boxes", None)
    txts = getattr(raw, "txts", None)
    scores = getattr(raw, "scores", None)
    if boxes is None or txts is None:
        return items
    boxes = list(boxes)
    txts = list(txts)
    scores = list(scores) if scores is not None else [1.0] * len(txts)
    for box, txt, score in zip(boxes, txts, scores):
        pts = _box_points(box)
        if pts and str(txt).strip():
            try:
                score = float(score)
            except Exception:
                score = 1.0
            items.append((pts, str(txt), score))
    return items


def _box_points(box) -> Optional[List[Tuple[float, float]]]:
    try:
        pts = [(float(p[0]), float(p[1])) for p in box]
    except Exception:
        return None
    return pts if len(pts) >= 2 else None


def ocr_boxes(png: bytes) -> List[OcrItem]:
    """识别图片里的文字，返回每个文字块的四个角点（像素坐标）、文字和置信度。"""
    try:
        from . import offline_translate as ot
    except Exception as e:  # pragma: no cover
        raise ConvertError(f"无法加载识字模块：{e}") from e
    try:
        kind, engine = ot._load_ocr()
    except Exception as e:
        raise ConvertError("文字识别需要安装识字组件：\npip install rapidocr_onnxruntime") from e
    try:
        import numpy as np  # type: ignore
        from PIL import Image  # type: ignore
        img = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
    except Exception as e:
        raise ConvertError(f"读取页面图像失败：{e}") from e
    lock = getattr(ot, "_ocr_lock", None) or threading.Lock()
    with lock:
        raw = engine(img)
    return normalize_ocr_result(kind, raw)


def ocr_line_geometry(pts: Sequence[Tuple[float, float]], scale: float) -> Tuple[float, float, float, float, bool]:
    """由识别框角点算出 (左, 上, 宽, 高, 是否竖排)，单位已乘 scale（像素→pt）。"""
    xs = [p[0] * scale for p in pts]
    ys = [p[1] * scale for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    w, h = x1 - x0, y1 - y0
    return x0, y0, w, h, h > w * 1.5


def page_text_amount(text: str) -> int:
    """页面已有文字的有效字符数（不计空白）。"""
    return len(re.sub(r"\s+", "", text or ""))


_CJK_FONT = "china-s"


def _text_length(font, text: str, size: float) -> float:
    if font is not None:
        try:
            return float(font.text_length(text, fontsize=size))
        except Exception:
            pass
    # 估算：汉字一个字宽，其余半个字宽
    return sum(size if ord(c) > 0x2E80 else size * 0.5 for c in text)


def _insert_invisible_line(page, shape, font, pts, text: str, scale: float) -> bool:
    """在页面上写一行不可见文字（render_mode=3），位置和大小贴合识别框。"""
    x0, y0, w, h, vertical = ocr_line_geometry(pts, scale)
    if w <= 0.5 or h <= 0.5:
        return False
    rot = int(page.rotation or 0) % 360
    if vertical and len(text) > 1:
        # 竖排文字：逐字从上往下写，字号取框宽
        size = w
        step = h / len(text)
        ok = False
        for k, ch in enumerate(text):
            if ch.isspace():
                continue
            cell_top = y0 + k * step
            base = fitz.Point(x0, cell_top + min(step, size) * 0.88)
            ok = _put(page, shape, font, base, ch, size, w, rot) or ok
        return ok
    size = h
    base = fitz.Point(x0, y0 + h * 0.88)  # 基线大约在框高 88% 处
    return _put(page, shape, font, base, text, size, w, rot)


def _put(page, shape, font, base_visible, text: str, size: float, target_w: float, rot: int) -> bool:
    size = max(1.0, min(size, 400.0))
    natural = _text_length(font, text, size)
    sx = target_w / natural if natural > 0 else 1.0
    sx = max(0.2, min(sx, 5.0))
    # 识别用的是旋转后（屏幕上看到的）的坐标，写入要换回页面未旋转的坐标
    point = base_visible * page.derotation_matrix if rot else base_visible
    # 文字沿行方向横向拉伸，让选中区域和原图上的字对齐
    scale_m = fitz.Matrix(sx, 1) if rot in (0, 180) else fitz.Matrix(1, sx)
    try:
        shape.insert_text(point, text, fontsize=size, fontname=_CJK_FONT,
                          render_mode=3, rotate=rot, morph=(point, scale_m))
        return True
    except Exception:
        logger.debug("写入识别文字失败：%r", text, exc_info=True)
        return False


def ocr_searchable(fitz_doc, out_path: str, pages: Optional[Sequence[int]] = None,
                   dpi: int = 300, callback: Progress = None, min_text_chars: int = 20,
                   min_score: float = 0.5, in_place: bool = False) -> Dict[str, int]:
    """把扫描件变成可搜索、可选中文字的 PDF，另存到 out_path。

    只处理几乎没有文字的页面（有效字符少于 min_text_chars）：把页面渲染成图片做离线识字，
    再在识别出的位置写入看不见的文字（外观完全不变）。
    默认在副本上操作，不改动传入的文档；in_place=True 时直接改传入的文档（省内存）。
    返回统计：{"pages": 识别的页数, "skipped": 已有文字而跳过的页数, "lines": 写入的文字行数}。
    """
    _need_fitz()
    todo = _pages_or_all(fitz_doc, pages)
    dpi = max(100, min(int(dpi), 600))
    doc = fitz_doc if in_place else fitz.open(stream=fitz_doc.tobytes(), filetype="pdf")
    stats = {"pages": 0, "skipped": 0, "lines": 0}
    try:
        try:
            font = fitz.Font(_CJK_FONT)
        except Exception:
            font = None
        total = len(todo)
        _report(callback, 0, total)
        for i, pno in enumerate(todo):
            page = doc[pno]
            if page_text_amount(page.get_text("text")) >= min_text_chars:
                stats["skipped"] += 1
                _report(callback, i + 1, total)
                continue
            try:
                pix = page.get_pixmap(dpi=dpi, alpha=False)
            except TypeError:
                z = dpi / 72.0
                pix = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
            # 像素→pt：按页面（可见）尺寸与图像尺寸之比，避免 DPI 取整误差
            scale_x = page.rect.width / pix.width if pix.width else 72.0 / dpi
            png = pix.tobytes("png")
            pix = None
            items = ocr_boxes(png)
            stats["pages"] += 1
            # 一页的文字先都画进同一个 Shape，最后一次写入页面内容
            shape = page.new_shape() if hasattr(page, "new_shape") else page.newShape()
            written = 0
            for pts, txt, score in items:
                if score < min_score:
                    continue
                if _insert_invisible_line(page, shape, font, pts, txt.strip(), scale_x):
                    written += 1
            if written:
                shape.commit(overlay=True)
                stats["lines"] += written
            _report(callback, i + 1, total)
        _save_pdf(doc, out_path)
    finally:
        if not in_place:
            doc.close()
    return stats


# ----------------------------------------------------------------------
# 供界面用：把 PDF 字节写成临时文件（pdf2docx 只认路径）
# ----------------------------------------------------------------------
def write_temp_pdf(data: bytes) -> str:
    fd, path = tempfile.mkstemp(suffix=".pdf", prefix="pdfedit_convert_")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return path


PdfSource = Union[str, bytes]


def open_source(src: PdfSource):
    """路径或 PDF 字节 → 新打开的 fitz.Document（调用方负责 close）。"""
    _need_fitz()
    try:
        if isinstance(src, (bytes, bytearray)):
            return fitz.open(stream=bytes(src), filetype="pdf")
        doc = fitz.open(src)
    except Exception as e:
        raise ConvertError(f"无法打开 PDF：{e}") from e
    if doc.needs_pass:
        doc.close()
        raise ConvertError("这个 PDF 有打开密码，无法直接转换")
    return doc
