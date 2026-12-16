"""
AI 翻译（准确模式）：本机运行的翻译专用大模型，完全离线。

- 模型：腾讯混元开源的翻译模型 HY-MT1.5-1.8B（GGUF，Q4_K_M 量化，约 1.1 GB）。
  许可：Tencent HY Community License（不适用于欧盟、英国和韩国）。
- 运行：llama.cpp 官方发布的 llama-server（Windows x64 CPU 版，约 27 MB）。它自带各代 CPU
  指令集的版本，运行时自动挑合适的，任何 x64 电脑都能跑。
  在后台以低优先级运行，只监听 127.0.0.1、带随机口令；编辑器退出（包括崩溃）时随之结束；
  空闲一段时间自动退出，释放内存，下次翻译时再启动（约 2 秒）。
- 除第一次下载模型和运行库外不访问网络。下载支持断点续传，下载完校验 SHA-256。

其他系统：装了 llama.cpp（PATH 里有 llama-server）也能用。
"""

from __future__ import annotations

import atexit
import hashlib
import http.client
import json
import logging
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)


class LlmError(Exception):
    """AI 翻译出错，消息可直接给用户看。"""


class Cancelled(Exception):
    """翻译任务已被更新的请求取代。"""


@dataclass(frozen=True)
class _Download:
    name: str
    size: int
    sha256: str
    urls: Tuple[str, ...]


MODEL = _Download(
    "HY-MT1.5-1.8B-Q4_K_M.gguf", 1133080512,
    "4383ac0c3c8e476de98ff979c2a3f069f8c4fb385e7860cf2d28da896cc477c7",
    ("https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF/resolve/main/HY-MT1.5-1.8B-Q4_K_M.gguf",
     "https://modelscope.cn/models/Tencent-Hunyuan/HY-MT1.5-1.8B-GGUF/resolve/master/HY-MT1.5-1.8B-Q4_K_M.gguf",
     "https://hf-mirror.com/tencent/HY-MT1.5-1.8B-GGUF/resolve/main/HY-MT1.5-1.8B-Q4_K_M.gguf"))

RUNTIME_BUILD = "b13361"
RUNTIME = _Download(
    f"llama-{RUNTIME_BUILD}-bin-win-cpu-x64.zip", 27350584,
    "1f5697de2e5a40aedc7ac3397603e1ff48babf8ee0e9fdabbb48155e68ba30dd",
    (f"https://github.com/ggml-org/llama.cpp/releases/download/{RUNTIME_BUILD}/"
     f"llama-{RUNTIME_BUILD}-bin-win-cpu-x64.zip",))

MODEL_TITLE = "AI 翻译模型（腾讯混元 HY-MT1.5，约 1.1 GB）"
LICENSE_NOTE = "模型来自腾讯混元 HY-MT1.5，遵循 Tencent HY Community License（不适用于欧盟、英国和韩国）。"

SLOTS = 4              # 同时翻译的段落数（CPU 上并行几段几乎不比一段慢）
SLOT_CTX = 2048        # 每段的上下文长度（提示 + 译文）
IDLE_EXIT_S = 600      # 空闲多久后退出后台进程
# 超过这个长度的段落按句子分几块同时翻（一块太长要等很久；几块并行快得多）
CHUNK_CHARS = {"en": 360, "zh": 180}


# ----------------------------------------------------------------------
# 文件位置、是否装好
# ----------------------------------------------------------------------
def _models_dir() -> Path:
    from .offline_translate import models_dir
    return models_dir()


def ai_dir() -> Path:
    d = _models_dir() / "ai"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_path() -> Path:
    return ai_dir() / MODEL.name


def runtime_dir() -> Path:
    return ai_dir() / f"runtime-{RUNTIME_BUILD}"


def _bundled_runtime_supported() -> bool:
    return sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64")


def server_exe() -> Optional[Path]:
    if _bundled_runtime_supported():
        exe = runtime_dir() / "llama-server.exe"
        return exe if exe.is_file() else None
    found = shutil.which("llama-server")
    return Path(found) if found else None


def supported() -> bool:
    """这台电脑能不能用 AI 翻译（Windows x64，或者自己装了 llama.cpp）。"""
    return _bundled_runtime_supported() or shutil.which("llama-server") is not None


def model_installed() -> bool:
    p = model_path()
    return p.is_file() and p.stat().st_size == MODEL.size


def is_installed() -> bool:
    return model_installed() and server_exe() is not None


def remaining_download_bytes() -> int:
    """还要下载多少字节（已装好的、下了一半的都扣掉）。"""
    total = 0
    for spec, done in ((MODEL, model_installed()),
                       (RUNTIME, not _bundled_runtime_supported() or server_exe() is not None)):
        if done:
            continue
        part = ai_dir() / (spec.name + ".part")
        total += spec.size - (part.stat().st_size if part.exists() else 0)
    return max(0, total)


# ----------------------------------------------------------------------
# 下载（断点续传、多个下载源、SHA-256 校验）
# ----------------------------------------------------------------------
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fetch(spec: _Download, dest: Path, progress: Callable[[int], bool]) -> None:
    """把 spec 下载到 dest。progress(本文件已下载字节) 返回 False 表示取消（保留已下载部分，下次接着下）。"""
    part = dest.with_name(dest.name + ".part")
    errors: List[str] = []
    for url in spec.urls:
        start = part.stat().st_size if part.exists() else 0
        if start > spec.size:
            part.unlink()
            start = 0
        if start == spec.size:
            break
        headers = {"User-Agent": "FreePDFEditor"}
        if start:
            headers["Range"] = f"bytes={start}-"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as resp:
                if start and resp.status != 206:
                    start = 0                       # 这个源不支持续传：从头下
                done = start
                with open(part, "ab" if start else "wb") as f:
                    while True:
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress(done) is False:
                            raise Cancelled()
            if part.stat().st_size >= spec.size:
                break
            errors.append(f"{url.split('/')[2]}：下载中断")
        except Cancelled:
            raise LlmError("已取消下载（已下载的部分会保留，下次接着下）")
        except Exception as e:
            logger.info("下载 %s 失败：%s", url, e)
            errors.append(f"{url.split('/')[2]}：{e}")
    if not part.exists() or part.stat().st_size != spec.size:
        raise LlmError("下载失败：" + ("；".join(errors[-2:]) or "网络不通"))
    if _sha256(part) != spec.sha256:
        part.unlink(missing_ok=True)
        raise LlmError("下载的文件校验不通过（可能被网络篡改或损坏），已删除，请重试")
    os.replace(part, dest)


def _install_runtime(zip_path: Path) -> None:
    target = runtime_dir()
    tmp = target.with_name(target.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for name in zf.namelist():
                base = Path(name).name
                # 只要 llama-server 和它用到的库
                if base == "llama-server.exe" or base.lower().endswith(".dll") or base.upper().startswith("LICENSE"):
                    with zf.open(name) as src, open(tmp / base, "wb") as dst:
                        shutil.copyfileobj(src, dst)
    except zipfile.BadZipFile as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise LlmError("AI 运行库文件已损坏，请重新下载") from e
    if not (tmp / "llama-server.exe").is_file():
        shutil.rmtree(tmp, ignore_errors=True)
        raise LlmError("AI 运行库里缺少 llama-server")
    shutil.rmtree(target, ignore_errors=True)
    tmp.rename(target)


def download(progress: Optional[Callable[[int, int], bool]] = None) -> None:
    """下载并装好 AI 翻译模型和运行库。progress(已下载, 总共) 返回 False 表示取消。"""
    if not supported():
        raise LlmError("这台电脑暂不支持 AI 翻译（需要 64 位 Windows，或自行安装 llama.cpp）")
    jobs = []
    if _bundled_runtime_supported() and server_exe() is None:
        jobs.append(RUNTIME)
    if not model_installed():
        jobs.append(MODEL)
    total = sum(s.size for s in jobs)
    base = 0
    for spec in jobs:
        dest = ai_dir() / spec.name

        def cb(done, _base=base):
            return True if progress is None else progress(_base + done, total)
        _fetch(spec, dest, cb)
        if spec is RUNTIME:
            try:
                _install_runtime(dest)
            finally:
                dest.unlink(missing_ok=True)
        base += spec.size
    if progress is not None:
        progress(total, total)


def import_file(path) -> Optional[str]:
    """导入在别处下载好的 AI 模型（HY-MT1.5-1.8B-Q4_K_M.gguf）或运行库
    （llama-…-bin-win-cpu-x64.zip）。返回 "model" / "runtime"；不是这两种文件返回 None。"""
    p = Path(path)
    name = p.name.lower()
    if name.endswith(".gguf"):
        if p.stat().st_size != MODEL.size or _sha256(p) != MODEL.sha256:
            raise LlmError(f"这不是支持的 AI 翻译模型文件（需要 {MODEL.name}）")
        tmp = model_path().with_name(MODEL.name + ".import")
        shutil.copyfile(p, tmp)
        os.replace(tmp, model_path())
        model_path().with_name(MODEL.name + ".part").unlink(missing_ok=True)    # 之前没下完的
        return "model"
    if name.endswith(".zip") and name.startswith("llama-") and "bin-win-cpu-x64" in name:
        if _sha256(p) != RUNTIME.sha256:
            raise LlmError(f"AI 运行库版本不对，需要 {RUNTIME.name}")
        _install_runtime(p)
        return "runtime"
    return None


def remove() -> None:
    """删除 AI 模型和运行库（释放磁盘空间）。"""
    stop()
    shutil.rmtree(ai_dir(), ignore_errors=True)


# ----------------------------------------------------------------------
# 后台进程
# ----------------------------------------------------------------------
def _kill_with_parent(proc: subprocess.Popen) -> None:
    """Windows：把进程放进“随父进程关闭”的作业对象，编辑器崩溃时它也会结束。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        k32.AssignProcessToJobObject(job, wintypes.HANDLE(int(proc._handle)))
        _server.job_handle = job          # 不关闭：编辑器进程结束时系统关闭它，后台进程随之结束
    except Exception:
        logger.debug("设置后台进程随编辑器退出失败", exc_info=True)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Server:
    def __init__(self):
        self.proc: Optional[subprocess.Popen] = None
        self.port = 0
        self.key = ""
        self.lock = threading.Lock()
        self.busy = 0
        self.last_used = 0.0
        self.job_handle = None
        self._watch: Optional[threading.Thread] = None

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ensure(self) -> None:
        with self.lock:
            if self.alive():
                return
            self._start()

    def _start(self) -> None:
        exe = server_exe()
        if exe is None or not model_installed():
            raise LlmError("还没有下载 AI 翻译模型")
        cpus = os.cpu_count() or 4
        self.port = _free_port()
        self.key = secrets.token_hex(16)
        args = [str(exe), "-m", str(model_path()), "--host", "127.0.0.1", "--port", str(self.port),
                "--api-key", self.key, "-c", str(SLOTS * SLOT_CTX), "-np", str(SLOTS),
                "-t", str(max(2, cpus // 2)), "-tb", str(max(2, cpus)), "--no-webui"]
        log_path = ai_dir() / "server.log"
        flags = 0
        if sys.platform == "win32":
            flags = 0x08000000 | 0x00004000          # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
        with open(log_path, "wb") as log:
            self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                         cwd=str(exe.parent), creationflags=flags)
        _kill_with_parent(self.proc)
        deadline = time.monotonic() + 120
        while True:
            if self.proc.poll() is not None:
                tail = ""
                try:
                    tail = log_path.read_text("utf-8", "replace").strip().splitlines()[-1][:200]
                except Exception:
                    pass
                self.proc = None
                raise LlmError(f"AI 翻译引擎启动失败{('：' + tail) if tail else ''}")
            try:
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
                conn.request("GET", "/health")
                ok = conn.getresponse().status == 200
                conn.close()
                if ok:
                    break
            except OSError:
                pass
            if time.monotonic() > deadline:
                self.stop_locked()
                raise LlmError("AI 翻译引擎启动超时")
            time.sleep(0.1)
        self.last_used = time.monotonic()
        if self._watch is None or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._idle_watch, name="AiTranslateIdle", daemon=True)
            self._watch.start()

    def _idle_watch(self):
        while True:
            time.sleep(15)
            with self.lock:
                if not self.alive():
                    return
                if self.busy == 0 and time.monotonic() - self.last_used > IDLE_EXIT_S:
                    self.stop_locked()
                    return

    def stop_locked(self):
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except Exception:
                p.kill()

    def stop(self):
        with self.lock:
            self.stop_locked()

    def complete(self, prompt: str, max_tokens: int, should_stop: Optional[Callable[[], bool]]) -> str:
        """发一段提示，流式读回结果；should_stop() 为真时立即中止（关闭连接，服务端随之停止生成）。"""
        self.ensure()
        with self.lock:
            self.busy += 1
            port, key = self.port, self.key
        try:
            body = {"messages": [{"role": "user", "content": prompt}], "temperature": 0, "top_k": 1,
                    "repeat_penalty": 1.05, "max_tokens": max_tokens, "stream": True, "cache_prompt": True}
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
            try:
                conn.request("POST", "/v1/chat/completions", json.dumps(body).encode("utf-8"),
                             {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
                resp = conn.getresponse()
                if resp.status != 200:
                    detail = resp.read(300).decode("utf-8", "replace")
                    raise LlmError(f"AI 翻译出错（{resp.status}）：{detail}")
                out: List[str] = []
                for raw in resp:
                    if should_stop is not None and should_stop():
                        raise Cancelled()
                    line = raw.strip()
                    if not line.startswith(b"data:"):
                        continue
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        break
                    try:
                        delta = json.loads(data)["choices"][0].get("delta", {}).get("content")
                    except (ValueError, KeyError, IndexError):
                        continue
                    if delta:
                        out.append(delta)
                return "".join(out).strip()
            except (OSError, http.client.HTTPException) as e:
                if not self.alive():
                    raise LlmError("AI 翻译引擎意外退出，请重试") from e
                raise LlmError(f"AI 翻译连接失败：{e}") from e
            finally:
                conn.close()
        finally:
            with self.lock:
                self.busy -= 1
                self.last_used = time.monotonic()


_server = _Server()
atexit.register(_server.stop)


def warm_up() -> None:
    """后台先把引擎启动、模型加载好。"""
    if is_installed():
        _server.ensure()


def stop() -> None:
    _server.stop()


# ----------------------------------------------------------------------
# 翻译
# ----------------------------------------------------------------------
_TARGET_NAMES = {"zh": "中文", "en": "英语"}


def _prompt(text: str, tgt: str) -> str:
    # 模型说明里给出的中外互译提示词
    return f"将以下文本翻译为{_TARGET_NAMES[tgt]}，注意只需要输出翻译后的结果，不要额外解释：\n\n{text}"


SHORT = 60             # 短于这个长度的单行文字（标题、列表项）几条编号后一起翻
LIST_MAX = 6           # 一次最多几条（几组同时翻；一组出错影响也小）
_LEAD = re.compile(r"^\s*(?:[•●○◦▪■◆►▶‣∙·*]|[-–—](?=\s))\s*")
_NUMBERED = re.compile(r"^\s*(\d{1,2})\s*[.、．)）:：]\s*(.*)$")


def _numbered_list(items: Sequence[str]) -> str:
    return "\n".join(f"{i + 1}. {t}" for i, t in enumerate(items))


def _parse_numbered(out: str, n: int, joiner: str) -> Dict[int, str]:
    """把编号译文拆回各条（序号从 0 开始）。小模型偶尔把两条并成一条：
    下一条的编号不见了的那条也不算数（它可能吞了下一条），交给调用方单独重翻。"""
    got: Dict[int, str] = {}
    last = None
    for ln in out.split("\n"):
        ln = ln.strip()
        if not ln:
            continue
        m = _NUMBERED.match(ln)
        if m and 1 <= int(m.group(1)) <= n and int(m.group(1)) not in got:
            last = int(m.group(1))
            got[last] = _LEAD.sub("", m.group(2)).strip()
        elif last is not None:
            got[last] = (got[last] + joiner + ln).strip()       # 一条译文折成了两行
    return {k - 1: v for k, v in got.items() if v and (k == n or (k + 1) in got)}


def _chunks(text: str, src: str) -> List[str]:
    """太长的段落按句子分成几块（每块都在模型的上下文长度以内）。"""
    limit = CHUNK_CHARS.get(src, 600)
    if len(text) <= limit:
        return [text]
    from .offline_translate import split_sentences
    out: List[str] = []
    for para in text.split("\n"):
        cur = ""
        for s in split_sentences(para, src) or [para]:
            if cur and len(cur) + len(s) + 1 > limit:
                out.append(cur)
                cur = s
            else:
                cur = f"{cur}{'' if src == 'zh' or not cur else ' '}{s}"
        if cur:
            out.append(cur)
    return out


_CACHE_MAX = 3000
_cache: "OrderedDict[Tuple[str, str, str], str]" = OrderedDict()
_cache_lock = threading.Lock()


def translate(texts: Sequence[str], src: str, tgt: str, should_stop: Optional[Callable[[], bool]] = None,
              on_done: Optional[Callable[[int, str], None]] = None) -> List[str]:
    """翻译若干段（已整理好的）文字，同时跑 SLOTS 个请求；每段译完调用 on_done(序号, 译文)。

    - 长段落按句子拆成几块同时翻，再拼回去；
    - 相邻的短文字（标题、列表项）几条合成一个列表一起翻：单独翻一个词容易译错
      （“Servers”会译成“服务员”），放在列表里有上下文；译文行数对不上时改为一条一条翻。
    should_stop() 为真时抛出 Cancelled。"""
    results: List[Optional[str]] = [None] * len(texts)
    todo: Dict[str, List[int]] = {}
    with _cache_lock:
        for i, t in enumerate(texts):
            if not t.strip():
                results[i] = ""
                continue
            hit = _cache.get((src, tgt, t))
            if hit is not None:
                _cache.move_to_end((src, tgt, t))
                results[i] = hit
            else:
                todo.setdefault(t, []).append(i)
    for i, r in enumerate(results):
        if r is not None and on_done is not None:
            on_done(i, r)
    if not todo:
        return [r or "" for r in results]
    _server.ensure()

    # 拆成请求：("text", 块文字, 段落号) 或 ("list", [段落号…])；一个段落的块都译完才算这段完成
    uniq = list(todo)
    pieces: List[tuple] = []
    run: List[int] = []

    def flush_run():
        if len(run) >= 2:
            pieces.append(("list", list(run)))
        elif run:
            pieces.append(("text", uniq[run[0]], run[0]))
        run.clear()

    for k, t in enumerate(uniq):
        if len(t) < SHORT and "\n" not in t:
            run.append(k)
            if len(run) >= LIST_MAX:
                flush_run()
            continue
        flush_run()
        for c in _chunks(t, src):
            pieces.append(("text", c, k))
    flush_run()
    need = [0] * len(uniq)
    for p in pieces:
        if p[0] == "text":
            need[p[2]] += 1
        else:
            for k in p[1]:
                need[k] += 1
    parts: List[Dict[int, str]] = [dict() for _ in uniq]
    stop = threading.Event()

    def stopped() -> bool:
        return stop.is_set() or (should_stop is not None and should_stop())

    def tokens_for(text: str) -> int:
        return min(SLOT_CTX - 64, 64 + int(len(text) * (1.6 if tgt == "zh" else 2.2)))

    def work(idx: int) -> List[Tuple[int, int, str]]:
        """返回 [(段落号, 块序号, 译文)]。"""
        if stopped():
            raise Cancelled()
        p = pieces[idx]
        if p[0] == "text":
            return [(p[2], idx, _server.complete(_prompt(p[1], tgt), tokens_for(p[1]), stopped))]
        ks = p[1]
        joined = _numbered_list([uniq[k] for k in ks])
        got = _parse_numbered(_server.complete(_prompt(joined, tgt), tokens_for(joined), stopped),
                              len(ks), joiner)
        out = []
        for j, k in enumerate(ks):
            text = got.get(j)
            if text is None:        # 这条没对上：单独翻
                text = _server.complete(_prompt(uniq[k], tgt), tokens_for(uniq[k]), stopped)
            out.append((k, idx, text))
        return out

    joiner = "" if tgt == "zh" else " "
    with ThreadPoolExecutor(max_workers=SLOTS, thread_name_prefix="AiTranslate") as ex:
        futures = {ex.submit(work, i) for i in range(len(pieces))}
        try:
            while futures:
                done, futures = wait(futures, timeout=0.2, return_when=FIRST_COMPLETED)
                if should_stop is not None and should_stop():
                    raise Cancelled()
                for f in done:
                    for k, idx, out in f.result():
                        parts[k][idx] = out
                        if len(parts[k]) < need[k]:
                            continue
                        text = joiner.join(parts[k][i] for i in sorted(parts[k]))
                        with _cache_lock:
                            _cache[(src, tgt, uniq[k])] = text
                            while len(_cache) > _CACHE_MAX:
                                _cache.popitem(last=False)
                        for i in todo[uniq[k]]:
                            results[i] = text
                            if on_done is not None:
                                on_done(i, text)
        except BaseException:
            stop.set()
            for f in futures:
                f.cancel()
            raise
    return [r or "" for r in results]


__all__ = ["LlmError", "Cancelled", "MODEL", "MODEL_TITLE", "LICENSE_NOTE", "supported", "is_installed",
           "model_installed", "download", "remove", "remaining_download_bytes", "translate", "warm_up", "stop"]
