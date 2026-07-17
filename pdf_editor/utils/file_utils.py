"""
文件工具：提供文件路径处理、临时文件创建、文件类型检测、安全文件名生成等通用功能。
"""

import hashlib
import logging
import mimetypes
import os
import shutil
import tempfile
from pathlib import Path
from typing import List, Optional, Union

logger = logging.getLogger(__name__)


class FileUtils:
    """
    静态文件工具方法集。
    """

    # ------------------------------------------------------------------
    # 文件类型检测
    # ------------------------------------------------------------------
    @staticmethod
    def guess_mime_type(file_path: Union[str, Path]) -> Optional[str]:
        """
        根据文件扩展名猜测 MIME 类型。

        Args:
            file_path: 文件路径。

        Returns:
            MIME 类型字符串，如 'application/pdf'，若未知则返回 None。
        """
        path = Path(file_path)
        mime, _ = mimetypes.guess_type(str(path))
        return mime

    @staticmethod
    def is_pdf(file_path: Union[str, Path]) -> bool:
        """判断文件是否为 PDF（通过扩展名和魔术字节）。"""
        path = Path(file_path)
        if path.suffix.lower() != ".pdf":
            return False
        try:
            with open(path, "rb") as f:
                header = f.read(5)
            # PDF 头部通常以 %PDF- 开头
            return header.startswith(b"%PDF-")
        except Exception:
            return False

    @staticmethod
    def is_image(file_path: Union[str, Path]) -> bool:
        """判断文件是否为常见图像格式。"""
        path = Path(file_path)
        ext = path.suffix.lower()
        return ext in {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tiff", ".webp"}

    @staticmethod
    def get_file_size(file_path: Union[str, Path]) -> int:
        """获取文件大小（字节）。"""
        return os.path.getsize(file_path)

    # ------------------------------------------------------------------
    # 临时文件管理
    # ------------------------------------------------------------------
    @staticmethod
    def create_temp_file(suffix: str = "", prefix: str = "pdf_editor_",
                         directory: Optional[str] = None) -> Path:
        """
        创建临时文件并返回路径。

        Args:
            suffix: 文件后缀（如 '.pdf'）。
            prefix: 文件名前缀。
            directory: 指定目录，None 则使用系统临时目录。

        Returns:
            临时文件的 Path 对象。
        """
        fd, path = tempfile.mkstemp(suffix=suffix, prefix=prefix, dir=directory)
        os.close(fd)  # 立即关闭文件描述符，调用者会重新打开
        return Path(path)

    @staticmethod
    def create_temp_dir(prefix: str = "pdf_editor_",
                        directory: Optional[str] = None) -> Path:
        """创建临时目录。"""
        return Path(tempfile.mkdtemp(prefix=prefix, dir=directory))

    @staticmethod
    def clean_temp_files(directory: Path, pattern: str = "pdf_editor_*",
                         older_than_hours: Optional[int] = None) -> int:
        """
        清理匹配模式的临时文件。

        Args:
            directory: 目标目录。
            pattern: 文件名 glob 模式。
            older_than_hours: 仅删除创建时间超过指定小时的文件；None 则全部删除。

        Returns:
            删除的文件数量。
        """
        import time
        count = 0
        now = time.time()
        for f in directory.glob(pattern):
            try:
                if older_than_hours is not None:
                    mtime = f.stat().st_mtime
                    if (now - mtime) < older_than_hours * 3600:
                        continue
                if f.is_file():
                    f.unlink()
                elif f.is_dir():
                    shutil.rmtree(f, ignore_errors=True)
                count += 1
            except Exception as e:
                logger.warning("清理临时文件 %s 失败: %s", f, e)
        return count

    # ------------------------------------------------------------------
    # 路径与文件名
    # ------------------------------------------------------------------
    @staticmethod
    def unique_filename(directory: Union[str, Path], base_name: str,
                        extension: str = "") -> Path:
        """
        在目录中生成不重复的文件名。

        Args:
            directory: 目标目录。
            base_name: 基础文件名（不含扩展名）。
            extension: 扩展名（可包含点，如 '.pdf'）。

        Returns:
            完整的可用文件路径。
        """
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        name = base_name
        counter = 1
        while True:
            candidate = directory / f"{name}{extension}"
            if not candidate.exists():
                return candidate
            name = f"{base_name}_{counter}"
            counter += 1

    @staticmethod
    def safe_filename(filename: str) -> str:
        """
        将字符串清理为安全的文件名（移除非法字符，限制长度）。
        """
        import re
        # 移除或替换非法字符
        safe = re.sub(r'[\\/*?:"<>|]', "_", filename)
        # 去除首尾空格和点
        safe = safe.strip(". ")
        # 限制长度（保留扩展名）
        if len(safe) > 200:
            stem, ext = os.path.splitext(safe)
            safe = stem[:200 - len(ext)] + ext
        return safe if safe else "unnamed"

    # ------------------------------------------------------------------
    # 文件哈希
    # ------------------------------------------------------------------
    @staticmethod
    def file_sha256(file_path: Union[str, Path]) -> str:
        """计算文件的 SHA-256 哈希值。"""
        sha = hashlib.sha256()
        with open(file_path, "rb") as f:
            while chunk := f.read(8192):
                sha.update(chunk)
        return sha.hexdigest()

    @staticmethod
    def file_md5(file_path: Union[str, Path]) -> str:
        """计算文件的 MD5 哈希值（不建议用于安全目的）。"""
        md5 = hashlib.md5()
        with open(file_path, "rb") as f:
            while chunk := f.read(8192):
                md5.update(chunk)
        return md5.hexdigest()

    # ------------------------------------------------------------------
    # 通用操作
    # ------------------------------------------------------------------
    @staticmethod
    def copy_with_dirs(src: Path, dst: Path) -> None:
        """复制文件，自动创建目标目录。"""
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    @staticmethod
    def move_with_dirs(src: Path, dst: Path) -> None:
        """移动文件，自动创建目标目录。"""
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))