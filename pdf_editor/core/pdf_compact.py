"""
把一份 PDF 重新整理着写出来：清掉不用的对象、压缩、按需加密。

保存大文件时，编辑器先把改动“追加”到原文件的一份副本里（很快），再用这个脚本
在另一个进程里把副本整理成最终文件。整理要把整个文件读一遍、写一遍，放在编辑器
自己的进程里做，界面会一直卡到写完为止——PDF 库干活时不让出 Python 的锁，
开线程也不管用，只有另起一个进程才行。

作为脚本运行时：从标准输入读 JSON {"src", "dst", "options", "password"}，
成功退出码为 0。密码走标准输入，不出现在命令行里。
这个文件只依赖标准库和 PyMuPDF，不要在这里导入编辑器的其他模块（启动要快）。
"""

import json
import os
import subprocess
import sys
from typing import Dict, Optional


def compact(src: str, dst: str, options: Dict, password: Optional[str] = None) -> None:
    import fitz  # PyMuPDF
    doc = fitz.open(src, filetype="pdf")      # 中间文件的扩展名不是 .pdf
    try:
        if doc.needs_pass and not doc.authenticate(password or ""):
            raise RuntimeError("cannot open the intermediate file: wrong password")
        doc.save(dst, **options)
    finally:
        doc.close()


def run_in_subprocess(src: str, dst: str, options: Dict, password: Optional[str] = None,
                      timeout: float = 3600.0) -> bool:
    """在另一个进程里整理 src → dst，等它做完。成功返回 True。
    调用方应当在后台线程里等（等的时候不占 Python 的锁），让界面继续响应。"""
    exe = sys.executable
    if getattr(sys, "frozen", False) or not exe:
        return False        # 打包成单个程序时没有单独的解释器可用，由调用方直接保存
    payload = json.dumps({"src": str(src), "dst": str(dst), "options": options,
                          "password": password}).encode("utf-8")
    try:
        # -I：不把脚本所在文件夹加进模块搜索路径（那里有 signature.py、cache.py 这类
        # 容易和别的包重名的文件），也不受 PYTHON* 环境变量影响
        proc = subprocess.run(
            [exe, "-I", os.path.abspath(__file__)], input=payload,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return False
    return proc.returncode == 0 and os.path.isfile(dst)


def _main() -> int:
    try:
        job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        compact(job["src"], job["dst"], job.get("options") or {}, job.get("password"))
        return 0
    except Exception as e:  # pragma: no cover - 在子进程里
        try:
            sys.stderr.write(f"{type(e).__name__}: {e}\n")
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(_main())
