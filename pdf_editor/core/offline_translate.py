"""
离线翻译与离线识字（OCR）。

- 识字：RapidOCR（ONNX 模型随 pip 包一起装好，中英文都能认，不联网）。
- 翻译：Argos Translate 的开源模型（.argosmodel），用 CTranslate2 + SentencePiece
  直接推理，不需要装 PyTorch。模型第一次用时下载（或从文件导入），之后完全离线。

需要的包（写在 requirements.txt 里）：rapidocr_onnxruntime、ctranslate2、sentencepiece。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import threading
import urllib.request
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Argos 官方模型索引（argospm-index）中的下载地址
MODEL_LINKS: Dict[Tuple[str, str], str] = {
    ("en", "zh"): "https://argos-net.com/v1/translate-en_zh-1_9.argosmodel",
    ("zh", "en"): "https://argos-net.com/v1/translate-zh_en-1_9.argosmodel",
}
LANG_NAMES = {"zh": "中文", "en": "英文"}


class TranslateError(Exception):
    """翻译/识字失败，消息可直接给用户看。"""


class ModelMissing(TranslateError):
    def __init__(self, pair: Tuple[str, str]):
        self.pair = pair
        super().__init__(f"还没有{LANG_NAMES[pair[0]]}→{LANG_NAMES[pair[1]]}离线翻译模型")


# ----------------------------------------------------------------------
# 语言判断、分句
# ----------------------------------------------------------------------
_CJK = re.compile(r"[㐀-鿿豈-﫿]")


def detect_lang(text: str) -> str:
    """简单判断：中文字符占比较高就当中文，否则当英文。"""
    cjk = len(_CJK.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    # 一个汉字大约相当于一个英文单词（约 4 个字母）
    return "zh" if cjk and cjk * 4 >= latin else "en"


_INVISIBLE = dict.fromkeys(map(ord, "­​‌‍⁠﻿"), None)
_SPACES = re.compile(r"[   -   ]")


def normalize_text(text: str) -> str:
    """整理 PDF / 识字得到的文字：去掉软连字符、零宽字符，各种特殊空格换成普通空格，
    全角字母数字换成半角，ﬁ ﬂ 之类的连字拆开。中文标点保持不变。"""
    import unicodedata
    text = _SPACES.sub(" ", text.translate(_INVISIBLE))

    def fold(m):
        return unicodedata.normalize("NFKC", m.group(0))
    # 全角 0-9 A-Z a-z（U+FF10–FF5A 中的字母数字）、拉丁连字（U+FB00–FB06）
    return re.sub(r"[０-９Ａ-Ｚａ-ｚﬀ-ﬆ]", fold, text)


_SENT_END = "。！？!?.:：；;"


def tidy_lines(text: str, lang: str) -> str:
    """把识字或 PDF 里按行断开的文字拼回段落（空行保留为分段）。

    明显比其他行短、又没有接着往下写的行（标题、条款编号行、列表项）单独成段，
    不和下一行拼在一起，免得“第一章 总则”和下一条连成一句话。"""
    paras = re.split(r"\n\s*\n", normalize_text(text).replace("\r", ""))
    out = []
    for p in paras:
        lines = [" ".join(ln.split()) for ln in p.split("\n") if ln.strip()]
        if not lines:
            continue
        longest = max(len(ln) for ln in lines)
        cur = ""
        for i, ln in enumerate(lines):
            if not cur:
                cur = ln
            elif lang == "zh":
                cur += ln
            elif cur.endswith("-") and ln[:1].islower():
                cur = cur[:-1] + ln       # 行尾连字符断词
            else:
                cur += " " + ln
            last = i == len(lines) - 1
            short = len(ln) < longest * 0.6 and len(lines) > 1
            continues = ln.endswith(("-", ",", "，", "、")) or (
                not last and lang != "zh" and lines[i + 1][:1].islower())
            if last or (short and not continues):
                out.append(cur)
                cur = ""
    return "\n".join(out)


# 句点后面不算句子结束的常见缩写
_ABBREV = re.compile(
    r"(?:\b(?:e\.g|i\.e|etc|vs|cf|al|fig|figs|eq|eqs|no|nos|vol|pp|p|ch|sec|ref|refs|approx|"
    r"dept|est|inc|ltd|co|corp|jr|sr|mr|mrs|ms|dr|prof|st|jan|feb|mar|apr|jun|jul|aug|sep|sept|"
    r"oct|nov|dec)|\b[A-Z])\.$", re.IGNORECASE)


def split_sentences(text: str, lang: str) -> List[str]:
    """按句子切开（逐句翻译更准）。英文不在分号、缩写（Fig. e.g. Dr.）和数字前切开；
    特别长的句子才在分号处再切。"""
    if lang == "zh":
        parts = [p for p in re.split(r"(?<=[。！？!?])", text) if p.strip()]
        limit, soft = 150, r"(?<=[；;])"
    else:
        raw = [p for p in re.split(r"(?<=[.!?])\s+(?=[\"'“‘(\[]?[A-Z])", text) if p.strip()]
        parts = []
        for p in raw:
            if parts and _ABBREV.search(parts[-1].rstrip()):
                parts[-1] = parts[-1] + " " + p
            else:
                parts.append(p)
        limit, soft = 400, r"(?<=;)\s+"
    out = []
    for p in parts:
        if len(p) > limit:
            out.extend(s for s in re.split(soft, p) if s.strip())
        else:
            out.append(p)
    return [p.strip() for p in out if p.strip()]


_CJK_CHAR = r"[㐀-鿿豈-﫿　-〿＀-￯]"
_HALF_TO_FULL = {",": "，", ":": "：", ";": "；", "!": "！", "?": "？"}


def polish_zh(text: str) -> str:
    """整理译成中文的结果：汉字旁的半角标点换成全角，去掉汉字之间多余的空格。"""
    # 汉字之间、汉字与全角标点之间的空格
    text = re.sub(rf"(?<={_CJK_CHAR})\s+(?={_CJK_CHAR})", "", text)
    # 汉字后面的半角 , : ; ! ?（后面接的空格一起去掉）
    text = re.sub(rf"(?<={_CJK_CHAR})\s*([,:;!?])\s*",
                  lambda m: _HALF_TO_FULL[m.group(1)], text)
    # 汉字后面的句点 → 句号（3.5、v1.2 这类数字里的点不动）
    text = re.sub(rf"(?<={_CJK_CHAR})\s*\.(?!\d)\s*", "。", text)
    # 括号里是中文时用全角括号
    text = re.sub(r"\(\s*([^()]*[㐀-鿿][^()]*?)\s*\)", r"（\1）", text)
    text = re.sub(r"。{2,}", "。", text)
    return text.strip()


# ----------------------------------------------------------------------
# 模型存放位置
# ----------------------------------------------------------------------
def models_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / "FreePDFEditor" / "translate_models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _package_dir(pair: Tuple[str, str]) -> Path:
    return models_dir() / f"{pair[0]}_{pair[1]}"


def _find_model_files(root: Path) -> Optional[Tuple[Path, Path]]:
    """在解压出的模型包里找 CTranslate2 模型目录和 sentencepiece 模型。"""
    model_dir = None
    sp_file = None
    for p in root.rglob("model.bin"):
        model_dir = p.parent
        break
    for p in root.rglob("sentencepiece.model"):
        sp_file = p
        break
    if model_dir and sp_file:
        return model_dir, sp_file
    return None


def is_installed(pair: Tuple[str, str]) -> bool:
    d = _package_dir(pair)
    return d.exists() and _find_model_files(d) is not None


def _read_pair_from_package(zip_path: Path) -> Optional[Tuple[str, str]]:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for name in zf.namelist():
                if name.endswith("metadata.json"):
                    meta = json.loads(zf.read(name).decode("utf-8"))
                    return meta.get("from_code"), meta.get("to_code")
    except Exception:
        logger.debug("读取模型包信息失败", exc_info=True)
    return None


def install_package(zip_path: Path, pair: Optional[Tuple[str, str]] = None) -> Tuple[str, str]:
    """安装一个 .argosmodel 文件（下载的或用户自己选的）。返回语言对。"""
    zip_path = Path(zip_path)
    found = _read_pair_from_package(zip_path)
    if found and all(found):
        pair = (found[0], found[1])
    if pair not in MODEL_LINKS:
        raise TranslateError("这个模型包不是中英互译模型，暂不支持")
    target = _package_dir(pair)
    tmp = target.with_name(target.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            root = tmp.resolve()
            for member in zf.namelist():
                dest = (tmp / member).resolve()
                if root not in dest.parents and dest != root:
                    raise TranslateError("模型包里有不安全的路径，已拒绝安装")
            zf.extractall(tmp)
    except zipfile.BadZipFile as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise TranslateError("模型文件已损坏，请重新下载") from e
    if _find_model_files(tmp) is None:
        shutil.rmtree(tmp, ignore_errors=True)
        raise TranslateError("模型包里缺少翻译模型文件")
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    tmp.rename(target)
    _engines.pop(pair, None)
    return pair


def download_package(pair: Tuple[str, str],
                     progress: Optional[Callable[[int, int], bool]] = None) -> None:
    """下载并安装模型。progress(已下载, 总大小) 返回 False 表示取消。"""
    url = MODEL_LINKS[pair]
    part = models_dir() / f"{pair[0]}_{pair[1]}.argosmodel.part"
    req = urllib.request.Request(url, headers={"User-Agent": "FreePDFEditor"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp, open(part, "wb") as f:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress is not None and progress(done, total) is False:
                    raise TranslateError("已取消下载")
    except TranslateError:
        part.unlink(missing_ok=True)
        raise
    except Exception as e:
        part.unlink(missing_ok=True)
        raise TranslateError(f"下载模型失败：{e}") from e
    try:
        install_package(part, pair)
    finally:
        part.unlink(missing_ok=True)


# ----------------------------------------------------------------------
# 翻译
# ----------------------------------------------------------------------
class _Engine:
    def __init__(self, pair: Tuple[str, str]):
        try:
            import ctranslate2
            import sentencepiece
        except ImportError as e:
            raise TranslateError("缺少离线翻译组件，请先安装：pip install ctranslate2 sentencepiece") from e
        files = _find_model_files(_package_dir(pair))
        if files is None:
            raise ModelMissing(pair)
        model_dir, sp_file = files
        threads = max(1, min(4, (os.cpu_count() or 2) - 1))
        self.translator = ctranslate2.Translator(str(model_dir), device="cpu", inter_threads=1,
                                                 intra_threads=threads)
        self.sp = sentencepiece.SentencePieceProcessor(model_file=str(sp_file))
        self.lock = threading.Lock()

    def translate(self, sentences: List[str]) -> List[str]:
        if not sentences:
            return []
        tokens = [self.sp.encode(s, out_type=str) for s in sentences]
        with self.lock:
            results = self.translator.translate_batch(
                tokens, beam_size=4, max_batch_size=16, max_decoding_length=512,
                replace_unknowns=True, no_repeat_ngram_size=4)
        out = []
        for r in results:
            text = self.sp.decode(r.hypotheses[0]) if r.hypotheses else ""
            out.append(text.replace("▁", " ").strip())
        return out


_engines: Dict[Tuple[str, str], _Engine] = {}
_engines_lock = threading.Lock()


def _engine(pair: Tuple[str, str]) -> _Engine:
    with _engines_lock:
        eng = _engines.get(pair)
        if eng is None:
            if not is_installed(pair):
                raise ModelMissing(pair)
            eng = _Engine(pair)
            _engines[pair] = eng
        return eng


def _pair_for(text: str, target: Optional[str]) -> Tuple[str, str]:
    src = detect_lang(text)
    tgt = target or ("en" if src == "zh" else "zh")
    if tgt == src:
        tgt = "en" if src == "zh" else "zh"
    return src, tgt


# 句子级缓存：实时翻译时内容滚动、框移动，大部分句子都翻过，直接取结果
_CACHE_MAX = 4000
_cache: "OrderedDict[Tuple[str, str, str], str]" = OrderedDict()
_cache_lock = threading.Lock()


def _translate_sentences(pair: Tuple[str, str], sentences: List[str]) -> List[str]:
    out: List[Optional[str]] = [None] * len(sentences)
    todo: Dict[str, List[int]] = {}
    with _cache_lock:
        for i, s in enumerate(sentences):
            hit = _cache.get((pair[0], pair[1], s))
            if hit is not None:
                _cache.move_to_end((pair[0], pair[1], s))
                out[i] = hit
            else:
                todo.setdefault(s, []).append(i)
    if todo:
        uniq = list(todo)
        # 所有句子一次送进模型（成批翻译比一句一句快得多）
        done = _engine(pair).translate(uniq)
        with _cache_lock:
            for s, t in zip(uniq, done):
                for i in todo[s]:
                    out[i] = t
                _cache[(pair[0], pair[1], s)] = t
            while len(_cache) > _CACHE_MAX:
                _cache.popitem(last=False)
    return [t or "" for t in out]


def _translate_clean(clean_texts: List[str], pair: Tuple[str, str]) -> List[str]:
    """翻译已整理过的若干段文字（每段可含多个自然段），一次成批送进模型，再按原样拼回去。"""
    src, tgt = pair
    shapes = []
    flat: List[str] = []
    for clean in clean_texts:
        paras = [split_sentences(para, src) for para in clean.split("\n")]
        shapes.append([len(s) for s in paras])
        for sents in paras:
            flat.extend(sents)
    outs = iter(_translate_sentences(pair, flat) if flat else [])
    joiner = "" if tgt == "zh" else " "
    result = []
    for shape in shapes:
        out_paras = []
        for n in shape:
            para = joiner.join(next(outs) for _ in range(n))
            out_paras.append(polish_zh(para) if tgt == "zh" else para)
        result.append("\n".join(out_paras))
    return result


def translate(text: str, target: Optional[str] = None) -> Tuple[str, str, str]:
    """翻译一段文字。返回 (整理后的原文, 译文, 语言方向如 "en→zh")。"""
    src, tgt = _pair_for(text, target)
    clean = tidy_lines(text, src)
    if not clean.strip():
        return clean, "", f"{src}→{tgt}"
    return clean, _translate_clean([clean], (src, tgt))[0], f"{src}→{tgt}"


def translate_many(texts: List[str], target: Optional[str] = None) -> Tuple[List[str], str]:
    """翻译若干块文字（框选区域里的各个段落），返回 (各块译文, 语言方向)。
    语言方向按全部文字一起判断，各块译文与原文一一对应。"""
    src, tgt = _pair_for("\n".join(texts), target)
    cleans = [tidy_lines(t, src) if t.strip() else "" for t in texts]
    if not any(c.strip() for c in cleans):
        return ["" for _ in texts], f"{src}→{tgt}"
    return _translate_clean(cleans, (src, tgt)), f"{src}→{tgt}"


def warm_up(pairs=None) -> None:
    """后台预先加载已装好的翻译模型，第一次翻译时不用再等模型加载。"""
    for pair in pairs or list(MODEL_LINKS):
        if is_installed(pair):
            try:
                _engine(pair)
            except Exception:
                logger.debug("预加载翻译模型失败 %s", pair, exc_info=True)


# ----------------------------------------------------------------------
# 识字
# ----------------------------------------------------------------------
_ocr = None
_ocr_lock = threading.Lock()


def _load_ocr():
    global _ocr
    with _ocr_lock:
        if _ocr is not None:
            return _ocr
        try:
            from rapidocr_onnxruntime import RapidOCR  # 1.x
            _ocr = ("v1", RapidOCR())
        except ImportError:
            try:
                from rapidocr import RapidOCR  # 2.x 及以后
                _ocr = ("v2", RapidOCR())
            except ImportError as e:
                raise TranslateError("缺少离线识字组件，请先安装：pip install rapidocr_onnxruntime") from e
        return _ocr


def _ocr_items(image) -> list:
    """识字，返回 [(四角坐标, 文字)]。image 可以是 PNG 字节，也可以是 RGB 的 numpy 数组。"""
    kind, engine = _load_ocr()
    if isinstance(image, (bytes, bytearray)):
        try:
            import numpy as np
            from PIL import Image
            import io
            image = np.array(Image.open(io.BytesIO(image)).convert("RGB"))
        except Exception as e:
            raise TranslateError(f"读取截图失败：{e}") from e
    with _ocr_lock:
        if kind == "v1":
            result, _ = engine(image)
            return [(box, txt) for box, txt, _score in (result or [])]
        out = engine(image)
        boxes = getattr(out, "boxes", None)
        txts = getattr(out, "txts", None)
        return list(zip(boxes if boxes is not None else [], txts or []))


def ocr_png(png: bytes) -> str:
    """识别图片里的文字，按从上到下、从左到右拼成多行文本。"""
    return _join_ocr_lines(_ocr_items(png))


def ocr_lines(image) -> List[Tuple[float, float, float, float, str]]:
    """识别图片里的文字行，返回 [(x0, y0, x1, y1, 文字)]，坐标是图片像素。"""
    out = []
    for box, txt in _ocr_items(image):
        try:
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
        except Exception:
            continue
        txt = str(txt).strip()
        if txt:
            out.append((min(xs), min(ys), max(xs), max(ys), txt))
    return out


def _join_ocr_lines(items) -> str:
    """把识别出的文字块按行归并。同一行的块用空格连接，行距明显变大处空一行分段。"""
    rows = []
    for box, txt in items:
        try:
            ys = [float(p[1]) for p in box]
            xs = [float(p[0]) for p in box]
        except Exception:
            continue
        rows.append((min(ys), max(ys), min(xs), str(txt)))
    if not rows:
        return ""
    rows.sort(key=lambda r: (r[0], r[2]))
    lines: List[List] = []
    for top, bottom, left, txt in rows:
        h = bottom - top
        if lines and abs(top - lines[-1][0]) < h * 0.5:
            lines[-1][3].append((left, txt))
            lines[-1][1] = max(lines[-1][1], bottom)
        else:
            lines.append([top, bottom, h, [(left, txt)]])
    out = []
    prev_bottom = None
    for top, bottom, h, parts in lines:
        if prev_bottom is not None and top - prev_bottom > h * 1.2:
            out.append("")
        parts.sort()
        out.append(" ".join(t for _, t in parts))
        prev_bottom = bottom
    return "\n".join(out)
