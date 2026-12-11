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


def tidy_lines(text: str, lang: str) -> str:
    """把识字或 PDF 里按行断开的文字拼回段落（空行保留为分段）。"""
    paras = re.split(r"\n\s*\n", text.replace("\r", ""))
    out = []
    for p in paras:
        lines = [ln.strip() for ln in p.split("\n") if ln.strip()]
        if not lines:
            continue
        if lang == "zh":
            out.append("".join(lines))
        else:
            joined = ""
            for ln in lines:
                if joined.endswith("-") and ln[:1].islower():
                    joined = joined[:-1] + ln       # 行尾连字符断词
                else:
                    joined = (joined + " " + ln).strip()
            out.append(joined)
    return "\n".join(out)


def split_sentences(text: str, lang: str) -> List[str]:
    if lang == "zh":
        parts = re.split(r"(?<=[。！？；!?;])", text)
    else:
        parts = re.split(r"(?<=[.!?;])\s+(?=[A-Z0-9\"'(])", text)
    return [p.strip() for p in parts if p.strip()]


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
                tokens, beam_size=4, max_decoding_length=512, replace_unknowns=True)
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


def translate(text: str, target: Optional[str] = None) -> Tuple[str, str, str]:
    """翻译一段文字。返回 (整理后的原文, 译文, 语言方向如 "en→zh")。"""
    src = detect_lang(text)
    tgt = target or ("en" if src == "zh" else "zh")
    if tgt == src:
        tgt = "en" if src == "zh" else "zh"
    pair = (src, tgt)
    clean = tidy_lines(text, src)
    if not clean.strip():
        return clean, "", f"{src}→{tgt}"
    eng = _engine(pair)
    out_paras = []
    for para in clean.split("\n"):
        sents = split_sentences(para, src)
        outs = eng.translate(sents)
        joiner = "" if tgt == "zh" else " "
        out_paras.append(joiner.join(outs))
    return clean, "\n".join(out_paras), f"{src}→{tgt}"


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


def ocr_png(png: bytes) -> str:
    """识别图片里的文字，按从上到下、从左到右拼成多行文本。"""
    kind, engine = _load_ocr()
    try:
        import numpy as np
        from PIL import Image
        import io
        img = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
    except Exception as e:
        raise TranslateError(f"读取截图失败：{e}") from e
    with _ocr_lock:
        if kind == "v1":
            result, _ = engine(img)
            items = [(box, txt) for box, txt, _score in (result or [])]
        else:
            out = engine(img)
            boxes = getattr(out, "boxes", None)
            txts = getattr(out, "txts", None)
            items = list(zip(boxes if boxes is not None else [], txts or []))
    return _join_ocr_lines(items)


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
