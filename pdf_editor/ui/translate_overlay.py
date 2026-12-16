"""
框选翻译的“原位显示”：译文直接盖在原文所在的位置上，关掉框后原文照旧。

- TranslateSession：一个框的翻译状态（段落块、译文、方向、忙/完成/出错），
  在后台线程里识字、合段、取色、翻译，结果回到界面线程。
- PageTranslateBox：PDF 页面上的框（页面坐标），由画布负责画和响应鼠标；
  框可以移动、拉大缩小，松手或拖动中都会重新读出框里的文字并翻译。
- 屏幕上的实时框见 translate_ui.LiveScreenBox。

PyMuPDF 不是线程安全的：读文字、渲染底图都在界面线程做，后台线程只做识字、取色和翻译。
"""

from __future__ import annotations

import logging
import sys
from collections import OrderedDict
from dataclasses import replace
from typing import Dict, List, Optional, Sequence, Tuple

from PyQt6.QtCore import QObject, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen

from ..core import offline_translate as ot
from ..core.translate_layout import (
    Line, TextBlock, clip_line_from_chars, estimate_colors, group_lines,
)

logger = logging.getLogger(__name__)

ACCENT = QColor(31, 95, 191)
TARGETS = [None, "zh", "en"]
TARGET_LABELS = {None: "自动", "zh": "译成中文", "en": "译成英文"}

_WRAP = Qt.TextFlag.TextWordWrap
_DRAW_FLAGS = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | _WRAP
# 原文只有一行的块：译文在这一行里上下居中（和原文同一条基线附近）
_ONE_LINE_FLAGS = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | _WRAP


# ----------------------------------------------------------------------
# 排版：译文字号适配原文框
# ----------------------------------------------------------------------
def ui_families(lang: str) -> List[str]:
    if sys.platform == "win32":
        return ["Microsoft YaHei UI", "Microsoft YaHei", "SimHei"] if lang == "zh" \
            else ["Segoe UI", "Arial", "Microsoft YaHei UI"]
    if sys.platform == "darwin":
        return ["PingFang SC", "Heiti SC"] if lang == "zh" else ["Helvetica Neue", "Helvetica"]
    return ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "DejaVu Sans"]


class BlockLayout:
    """一个段落块译文的排版结果（坐标已乘以参考倍数 scale）。"""
    __slots__ = ("rect", "cover", "font", "text", "bg", "fg", "flags")

    def __init__(self, rect: QRectF, cover: QRectF, font: QFont, text: str, bg: QColor, fg: QColor,
                 flags=_DRAW_FLAGS):
        self.rect, self.cover, self.font, self.text, self.bg, self.fg = rect, cover, font, text, bg, fg
        self.flags = flags


def _text_height(font: QFont, width: float, text: str) -> Tuple[float, float]:
    br = QFontMetricsF(font).boundingRect(QRectF(0, 0, width, 1e6), int(_DRAW_FLAGS), text)
    return br.height(), br.width()


def fit_font(text: str, width: float, height: float, start_px: float,
             min_px: float, families: Sequence[str]) -> Tuple[QFont, float]:
    """找出能把 text 放进 width × height 的最大字号（像素），返回 (字体, 需要的高度)。
    最小字号也放不下时返回最小字号和实际需要的高度（调用方把框往下延长）。"""
    font = QFont()
    font.setFamilies(list(families))
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    lo, hi = int(max(1, min_px)), int(max(min_px, start_px))
    best = None
    while lo <= hi:
        mid = (lo + hi) // 2
        font.setPixelSize(mid)
        h, w = _text_height(font, width, text)
        if h <= height + 0.5 and w <= width + 0.5:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    px = best if best is not None else int(max(1, min_px))
    font.setPixelSize(px)
    return font, _text_height(font, width, text)[0]


def _room_right(b: TextBlock, blocks: Sequence[TextBlock], max_right: Optional[float]) -> float:
    """单行的块，译文最多能往右写到哪里：同一行右边下一块的左边（表格的下一格），或者框的右边。"""
    limit = max_right if max_right is not None else b.x1
    for o in blocks:
        if o is b or o.x0 < b.x1 - 1:
            continue
        if min(b.y1, o.y1) - max(b.y0, o.y0) > 0.3 * min(b.height, o.height):
            limit = min(limit, o.x0 - 0.3 * (b.line_height or b.height))
    return max(b.x1, limit)


def layout_blocks(blocks: Sequence[TextBlock], lang: str, scale: float = 1.0,
                  min_px: float = 8.0, max_right: Optional[float] = None) -> List[BlockLayout]:
    """把各块译文排进原文所在的框（坐标、字号都乘以 scale）。
    原文只有一行的块，译文比原文长时先往右边的空白处写（不缩小字号），
    max_right 是框的右边（与块同一坐标）。"""
    fams = ui_families(lang)
    out = []
    for b in blocks:
        text = (b.translated or "").strip()
        if not text:
            continue
        lh = max(1.0, b.line_height or b.height)
        width = b.width
        if len(b.lines) <= 1:
            width = _room_right(b, blocks, max_right) - b.x0
        r = QRectF(b.x0 * scale, b.y0 * scale, max(1.0, width) * scale, max(1.0, b.height) * scale)
        # 单行的块允许略宽一点（译文常比原文长），多行的按原段落宽度折行
        start = lh * 0.86 * scale
        font, need = fit_font(text, r.width(), r.height(), start, min_px * scale, fams)
        if need > r.height():
            r.setHeight(need)
        pad = max(1.0, lh * 0.12) * scale
        cover = r.adjusted(-pad, -pad * 0.6, pad, pad * 0.6)
        flags = _ONE_LINE_FLAGS if len(b.lines) <= 1 else _DRAW_FLAGS
        out.append(BlockLayout(r, cover, font, text, QColor(*b.bg), QColor(*b.fg), flags))
    return out


def paint_layouts(painter: QPainter, layouts: Sequence[BlockLayout]) -> None:
    """先用底色盖住原文，再写译文。"""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    for lay in layouts:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(lay.bg)
        painter.drawRect(lay.cover)
        painter.setPen(lay.fg)
        painter.setFont(lay.font)
        painter.drawText(lay.rect, int(lay.flags), lay.text)
    painter.restore()


# ----------------------------------------------------------------------
# 后台：识字 → 合段 → 取色 → 翻译
# ----------------------------------------------------------------------
class BlockJob(QThread):
    progress = pyqtSignal(int, object, int)        # 序号, [TextBlock]（已译完的块带译文）, 已译完几块
    done = pyqtSignal(int, object, str, str)       # 序号, [TextBlock], 方向（没有文字时为空串）, 引擎
    failed = pyqtSignal(int, str, object)          # 序号, 提示, 缺的模型语言对(或 None)

    def __init__(self, gen: int, target: Optional[str], *, lines: Optional[List[Line]] = None,
                 blocks: Optional[List[TextBlock]] = None, image=None, ocr: bool = False,
                 origin: Tuple[float, float] = (0.0, 0.0), scale: float = 1.0,
                 should_stop=None, parent=None):
        super().__init__(parent)
        self.gen = gen
        self._target = target
        self._lines = lines
        self._blocks = blocks
        self._image = image
        self._ocr = ocr
        self._origin = origin
        self._scale = scale or 1.0
        self._should_stop = should_stop or (lambda: False)

    def run(self):
        try:
            ox, oy = self._origin
            s = self._scale
            blocks = self._blocks
            if blocks is None:
                lines = list(self._lines or [])
                if self._ocr and self._image is not None:
                    lines += [(x0 / s + ox, y0 / s + oy, x1 / s + ox, y1 / s + oy, t)
                              for x0, y0, x1, y1, t in ot.ocr_lines(self._image)]
                blocks = group_lines(lines)
                if self._image is not None:
                    for b in blocks:
                        b.bg, b.fg = estimate_colors(
                            self._image, ((b.x0 - ox) * s, (b.y0 - oy) * s, (b.x1 - ox) * s, (b.y1 - oy) * s))
            if self._should_stop():
                return
            if not blocks:
                self.done.emit(self.gen, [], "", "")
                return
            got: Dict[int, str] = {}

            def on_block(i: int, text: str):
                # 每译完一块就交给界面显示（AI 引擎一块要一两秒，不用等全部译完）
                got[i] = text
                if len(got) < len(blocks):
                    self.progress.emit(self.gen, [replace(b, translated=got.get(k, ""))
                                                  for k, b in enumerate(blocks)], len(got))

            outs, direction, engine = ot.translate_blocks(
                [b.text for b in blocks], self._target, should_stop=self._should_stop, on_block=on_block)
            self.done.emit(self.gen, [replace(b, translated=t) for b, t in zip(blocks, outs)],
                           direction, engine)
        except ot.Cancelled:
            return
        except ot.ModelMissing as e:
            self.failed.emit(self.gen, str(e), e.pair)
        except ot.TranslateError as e:
            self.failed.emit(self.gen, str(e), None)
        except Exception as e:  # pragma: no cover - 兜底
            logger.exception("框选翻译失败")
            self.failed.emit(self.gen, f"翻译失败：{e}", None)


class TranslateSession(QObject):
    """一个翻译框的状态。同一时间只跑一个后台任务，期间来的新请求只保留最新的一个。"""

    changed = pyqtSignal()
    model_missing = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.target: Optional[str] = None
        self.blocks: List[TextBlock] = []
        self.direction = ""
        self.engine = ""               # 这次译文用的引擎：ai / fast
        self.state = "idle"            # idle / busy / done / empty / error / model
        self.message = ""
        self.show_original = False
        self.missing_pair: Optional[Tuple[str, str]] = None
        self._fresh = False            # blocks 里的译文属于当前这次翻译（换了内容、方向后先不显示旧的）
        self._gen = 0
        self._job: Optional[BlockJob] = None
        self._pending: Optional[dict] = None
        self._layout_cache: Dict[float, List[BlockLayout]] = {}
        from .translate_ui import downloads
        downloads().installed.connect(self._on_model_installed)

    # -- 外部 --
    @property
    def translation_ready(self) -> bool:
        """有可以盖在原文上的译文（翻译中先译完的几块也算）。"""
        return (self._fresh and self.state in ("busy", "done")
                and any(b.translated for b in self.blocks))

    def cancel_current(self, message: str = ""):
        """内容已经变了：正在进行的翻译作废（后台任务会尽快停下），旧译文先不显示。"""
        self._gen += 1
        self._pending = None
        self._fresh = False
        if message:
            self.message = message

    def hide_translation(self):
        """内容要变了（移动、改大小）：先不显示旧译文，免得盖到别的文字上。"""
        if self._fresh:
            self._fresh = False
            self.changed.emit()

    @property
    def translated_text(self) -> str:
        return "\n".join(b.translated for b in self.blocks if b.translated.strip())

    @property
    def original_text(self) -> str:
        return "\n".join(b.text for b in self.blocks)

    @property
    def target_lang(self) -> str:
        if self.direction:
            return self.direction.split("→")[-1]
        return self.target or "zh"

    def direction_pair(self) -> Optional[Tuple[str, str]]:
        a, _, b = self.direction.partition("→")
        return (a, b) if a and b else None

    @property
    def fell_back_to_fast(self) -> bool:
        """选了 AI 翻译但 AI 模型没下载，这次用快速模型译的。"""
        return self.state == "done" and self.engine == ot.ENGINE_FAST and ot.ai_wanted_but_missing()

    def status_text(self) -> str:
        if self.state == "busy":
            return self.message or "翻译中…"
        if self.state == "done":
            a, _, b = self.direction.partition("→")
            if not b:
                return ""
            label = ot.ENGINE_LABELS.get(self.engine, "")
            text = f"{ot.LANG_NAMES.get(a, a)}→{ot.LANG_NAMES.get(b, b)}"
            return f"{label} · {text}" if label else text
        if self.state == "empty":
            return "框里没有文字"
        return self.message

    def cycle_target(self):
        self.target = TARGETS[(TARGETS.index(self.target) + 1) % len(TARGETS)]
        self.retranslate()

    def retranslate(self):
        """换了翻译方向、装好了模型：用已经读出的文字重新翻译（不再识字）。"""
        if self.blocks:
            self.run(blocks=[replace(b, translated="") for b in self.blocks], message="翻译中…")
        else:
            self.refresh()

    def refresh(self):  # pragma: no cover - 由子类实现
        """重新读出框里的文字并翻译。"""

    def layout_right(self) -> Optional[float]:
        """框的右边（与块同一坐标），单行译文最多写到这里。"""
        return None

    def layouts(self, scale: float = 1.0, min_px: float = 8.0) -> List[BlockLayout]:
        key = (scale, min_px)
        lays = self._layout_cache.get(key)
        if lays is None:
            lays = layout_blocks(self.blocks, self.target_lang, scale, min_px, self.layout_right())
            self._layout_cache = {key: lays}
        return lays

    def shutdown(self):
        self._pending = None
        self._gen += 1          # 正在跑的任务看到序号变了会马上停下
        job = self._job
        if job is not None and job.isRunning():
            job.wait(3000)

    # -- 内部 --
    def run(self, message: str = "翻译中…", **job_args):
        self._gen += 1
        self.state = "busy"
        self.message = message
        self._fresh = False
        if self._job is not None and self._job.isRunning():
            # 正在跑的任务会因为序号变了而尽快停下，停下后再跑这个最新的请求
            self._pending = dict(job_args, message=message)
            self.changed.emit()
            return
        gen = self._gen
        job = BlockJob(gen, self.target, parent=self, should_stop=lambda: self._gen != gen, **job_args)
        job.progress.connect(self._on_progress)
        job.done.connect(self._on_done)
        job.failed.connect(self._on_failed)
        job.finished.connect(lambda j=job: self._job_finished(j))
        self._job = job
        job.start()
        self.changed.emit()

    def set_empty(self):
        self._gen += 1
        self._pending = None
        self.blocks = []
        self._layout_cache = {}
        self.state = "empty"
        self.message = ""
        self.changed.emit()

    def _job_finished(self, job):
        if self._job is job:
            self._job = None
        job.deleteLater()
        if self._pending is not None:
            args = self._pending
            self._pending = None
            message = args.pop("message", "翻译中…")
            self.run(message, **args)

    def _on_progress(self, gen: int, blocks, n_done: int):
        if gen != self._gen:
            return
        self.blocks = list(blocks)
        self._layout_cache = {}
        self._fresh = True
        self.message = f"翻译中… {n_done}/{len(self.blocks)}"
        self.changed.emit()

    def _on_done(self, gen: int, blocks, direction: str, engine: str = ""):
        if gen != self._gen:
            return
        self.blocks = list(blocks)
        self.direction = direction
        self.engine = engine
        self._layout_cache = {}
        self._fresh = True
        self.missing_pair = None
        self.state = "done" if blocks else "empty"
        self.message = ""
        self.changed.emit()

    def _on_failed(self, gen: int, msg: str, pair):
        if gen != self._gen:
            return
        if pair is not None:
            self.state = "model"
            self.missing_pair = tuple(pair)
            from .translate_ui import pair_name
            self.message = ("缺少 AI 翻译模型" if ot.ai_wanted_but_missing()
                            else f"缺少{pair_name(self.missing_pair)}离线模型")
            self.changed.emit()
            self.model_missing.emit(self.missing_pair)
            return
        self.state = "error"
        self.message = msg
        self.changed.emit()

    def _on_model_installed(self, key):
        # 缺模型时装好了就翻；先用快速模型顶着的，装好 AI 模型后换成 AI 译文
        if self.state == "model" or (key == ot.ENGINE_AI and self.engine == ot.ENGINE_FAST
                                     and ot.preferred_engine() == ot.ENGINE_AI):
            self.retranslate()

    def engine_changed(self):
        """用户换了翻译引擎：已经有译文的框用新引擎重新翻译。"""
        if self.state in ("model", "error"):
            self.retranslate()
        elif self.state == "done" and self.engine != ot.preferred_engine() and not ot.ai_wanted_but_missing():
            self.retranslate()


# ----------------------------------------------------------------------
# PDF 页面上的框
# ----------------------------------------------------------------------
_REF = 4.0            # 页面框的排版参考倍数：按 4 倍排好，任何缩放下折行都一样
_BAR_H = 24.0         # 工具条高度（屏幕像素）
_BTN_PAD = 8.0
_GRIP = 9.0           # 右下角拉大缩小的手柄
_EDGE = 5.0           # 边框可拖动的宽度

_chars_cache: "OrderedDict[int, tuple]" = OrderedDict()


def _page_lines_with_chars(fpage) -> List[List[Tuple[float, float, float, float, str]]]:
    """页面上每一行文字的逐字外框（页面坐标）。同一页面对象只读一次。"""
    key = id(fpage)
    hit = _chars_cache.get(key)
    if hit is not None and hit[0] is fpage:
        _chars_cache.move_to_end(key)
        return hit[1]
    from ..io_utils.mupdf_utils import page_text_dict, suppress_mupdf_errors
    lines = []
    try:
        with suppress_mupdf_errors():
            data = page_text_dict(fpage, raw=True)
        for block in data.get("blocks", []):
            for line in block.get("lines", []):
                chars = []
                for span in line.get("spans", []):
                    size = float(span.get("size") or 0.0)
                    # 粗体：字体标志第 4 位，或字体名里带 Bold / Black / Heavy
                    font = str(span.get("font") or "").lower()
                    bold = bool(int(span.get("flags") or 0) & 16) or any(
                        k in font for k in ("bold", "black", "heavy", "semibold"))
                    for ch in span.get("chars", []):
                        c = ch.get("c", "")
                        bb = ch.get("bbox")
                        if c and bb:
                            chars.append((bb[0], bb[1], bb[2], bb[3], c, size, bold))
                if chars:
                    lines.append(chars)
    except Exception:
        logger.debug("读取页面文字失败", exc_info=True)
    _chars_cache[key] = (fpage, lines)
    while len(_chars_cache) > 6:
        _chars_cache.popitem(last=False)
    return lines


class PageTranslateBox(TranslateSession):
    """PDF 页面上的翻译框。rect 是页面坐标 (x0, y0, x1, y1)。"""

    def __init__(self, document, page_index: int, rect: Tuple[float, float, float, float], parent=None):
        super().__init__(parent)
        self.document = document
        self.page_index = page_index
        self.rect = tuple(rect)
        self.peek = False                  # 按住框时临时看原文
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)

    @property
    def showing_translation(self) -> bool:
        return self.translation_ready and not self.show_original and not self.peek

    def layout_right(self) -> Optional[float]:
        return self.rect[2] - 1.0

    def schedule_refresh(self, delay_ms: int = 120):
        self._timer.start(delay_ms)

    def move_to(self, rect: Tuple[float, float, float, float]):
        self.rect = tuple(rect)
        # 移动中先不显示旧译文（会盖到别的文字上），新译文很快就来
        self._fresh = False
        if self.state == "done":
            self.state = "busy"
            self.message = "翻译中…"
        self.schedule_refresh()
        self.changed.emit()

    def refresh(self):
        self._timer.stop()
        doc = self.document
        if doc is None or not (0 <= self.page_index < len(doc.pages)):
            self.set_empty()
            return
        page = doc.pages[self.page_index]
        x0, y0, x1, y1 = self.rect
        if x1 - x0 < 2 or y1 - y0 < 2:
            self.set_empty()
            return
        from ..core.fitz_saver import page_for_display
        from ..core import edit_tracking as et
        from ..core.content_items import TextItem
        fpage = page_for_display(page)
        lines: List[Line] = []
        if fpage is not None:
            for chars in _page_lines_with_chars(fpage):
                ln = clip_line_from_chars(chars, self.rect)
                if ln is not None:
                    lines.append(ln)
        # 新加的、改过的文字不在原页面里，单独补上
        for it in page.content_items:
            if not (isinstance(it, TextItem) and it.visible and it.text) or \
                    (et.is_original(it) and not et.is_dirty(it)):
                continue
            r = it.rect
            cx, cy = r.x + r.width / 2, r.y + r.height / 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue
            parts = [p for p in it.text.split("\n")]
            lh = r.height / max(1, len(parts))
            for i, p in enumerate(parts):
                if p.strip():
                    lines.append((r.x, r.y + i * lh, r.x + r.width, r.y + (i + 1) * lh, p))
        image, scale = self._render(fpage, hi_res=not lines)
        if lines:
            self.run(lines=lines, image=image, origin=(x0, y0), scale=scale)
        elif image is not None:
            # 扫描件、图片里的字：识字
            self.run(message="识字中…", image=image, ocr=True, origin=(x0, y0), scale=scale)
        else:
            self.set_empty()

    def _render(self, fpage, hi_res: bool):
        """渲染框里的底图（取底色、字色；没有文字层时用来识字）。"""
        if fpage is None:
            return None, 1.0
        import fitz
        import numpy as np
        scale = 300.0 / 72.0 if hi_res else 2.0
        try:
            from ..io_utils.mupdf_utils import suppress_mupdf_errors
            with suppress_mupdf_errors():
                pix = fpage.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=fitz.Rect(*self.rect),
                                       alpha=False)
            if pix.width < 2 or pix.height < 2:
                return None, scale
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            return np.ascontiguousarray(arr[:, :, :3]), scale
        except Exception:
            logger.debug("渲染框内底图失败", exc_info=True)
            return None, scale

    # -- 画面（view 坐标，由画布传入页面原点和缩放） --
    def view_rect(self, origin: Tuple[float, float], zoom: float) -> QRectF:
        x0, y0, x1, y1 = self.rect
        return QRectF(origin[0] + x0 * zoom, origin[1] + y0 * zoom, (x1 - x0) * zoom, (y1 - y0) * zoom)

    def chrome(self, origin: Tuple[float, float], zoom: float, metrics: QFontMetricsF) -> Dict[str, QRectF]:
        """工具条、按钮、手柄在画面上的位置。"""
        r = self.view_rect(origin, zoom)
        labels = [("dir", TARGET_LABELS[self.target]),
                  ("orig", "译文" if self.show_original else "原文"),
                  ("copy", "复制"), ("close", "✕")]
        widths = [metrics.horizontalAdvance(t) + 2 * _BTN_PAD for _, t in labels]
        status_w = max(metrics.horizontalAdvance("英文→中文 "), metrics.horizontalAdvance(self.status_text()) + 12)
        bar_w = max(r.width(), sum(widths) + status_w + 8)
        top = r.top() - _BAR_H - 2 if r.top() - _BAR_H - 2 >= 0 else r.bottom() + 2
        out = {"bar": QRectF(r.left(), top, bar_w, _BAR_H)}
        x = r.left() + bar_w - 2
        for (name, _), w in zip(reversed(labels), reversed(widths)):
            x -= w
            out[name] = QRectF(x, top + 2, w, _BAR_H - 4)
        out["resize"] = QRectF(r.right() - _GRIP, r.bottom() - _GRIP, _GRIP * 2, _GRIP * 2)
        return out

    def hit(self, pos, origin, zoom, metrics) -> Optional[str]:
        """鼠标位置落在框的哪一部分：按钮名 / resize / move / body，不在框上返回 None。"""
        ch = self.chrome(origin, zoom, metrics)
        for name in ("close", "copy", "orig", "dir"):
            if ch[name].contains(pos):
                return name
        if ch["resize"].contains(pos):
            return "resize"
        if ch["bar"].contains(pos):
            return "move"
        r = self.view_rect(origin, zoom)
        outer = r.adjusted(-_EDGE, -_EDGE, _EDGE, _EDGE)
        if outer.contains(pos):
            inner = r.adjusted(_EDGE, _EDGE, -_EDGE, -_EDGE)
            return "body" if inner.contains(pos) else "move"
        return None

    def paint(self, painter: QPainter, origin: Tuple[float, float], zoom: float,
              metrics: QFontMetricsF, font: QFont, hover: Optional[str] = None):
        r = self.view_rect(origin, zoom)
        if self.showing_translation:
            painter.save()
            painter.translate(origin[0], origin[1])
            painter.scale(zoom / _REF, zoom / _REF)
            paint_layouts(painter, self.layouts(_REF, 5.0))
            painter.restore()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.state == "busy":
            painter.fillRect(r, QColor(31, 95, 191, 16))
        painter.setPen(QPen(ACCENT, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(r)
        ch = self.chrome(origin, zoom, metrics)
        bar = ch["bar"]
        painter.setPen(QPen(QColor(31, 95, 191, 160), 1))
        painter.setBrush(QColor(255, 255, 255, 245))
        painter.drawRoundedRect(bar, 3, 3)
        painter.setFont(font)
        color = {"error": QColor(200, 60, 40), "model": QColor(180, 110, 0)}.get(self.state, QColor(90, 90, 90))
        painter.setPen(color)
        painter.drawText(bar.adjusted(8, 0, 0, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                         self.status_text())
        for name in ("dir", "orig", "copy", "close"):
            b = ch[name]
            if hover == name:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(31, 95, 191, 30))
                painter.drawRoundedRect(b, 3, 3)
            painter.setPen(ACCENT if name != "close" else QColor(110, 110, 110))
            text = {"dir": TARGET_LABELS[self.target], "orig": "译文" if self.show_original else "原文",
                    "copy": "复制", "close": "✕"}[name]
            painter.drawText(b, int(Qt.AlignmentFlag.AlignCenter), text)
        # 右下角手柄
        g = QRectF(r.right() - 4, r.bottom() - 4, 8, 8)
        painter.setPen(QPen(ACCENT, 1))
        painter.setBrush(QColor(255, 255, 255))
        painter.drawRect(g)
        painter.restore()


__all__ = [
    "BlockJob", "TranslateSession", "PageTranslateBox", "BlockLayout",
    "fit_font", "layout_blocks", "paint_layouts", "ui_families", "TARGETS", "TARGET_LABELS",
]
