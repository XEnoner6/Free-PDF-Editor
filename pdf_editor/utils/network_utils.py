"""
网络工具：提供网络连通性检查、版本更新查询、文件下载等辅助功能。
基于标准库 urllib，无额外依赖，所有网络操作均带超时与错误处理。
"""

import logging
import urllib.request
import urllib.error
import urllib.parse
import json
import os
from pathlib import Path
from typing import Optional, Tuple
from socket import timeout as SocketTimeout
import shutil
logger = logging.getLogger(__name__)

# 默认超时（秒）
DEFAULT_TIMEOUT = 10


class NetworkUtils:
    """
    网络工具方法集（静态方法）。
    """

    # ------------------------------------------------------------------
    # 连通性检查
    # ------------------------------------------------------------------
    @staticmethod
    def is_connected(url: str = "https://www.baidu.com", timeout: int = DEFAULT_TIMEOUT) -> bool:
        """
        尝试访问指定 URL 以判断网络是否可达。

        Args:
            url: 测试 URL（默认百度）。
            timeout: 超时秒数。

        Returns:
            是否成功建立连接。
        """
        try:
            urllib.request.urlopen(url, timeout=timeout)
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # 获取文本内容（通常用于 API）
    # ------------------------------------------------------------------
    @staticmethod
    def fetch_text(url: str, timeout: int = DEFAULT_TIMEOUT, encoding: str = "utf-8") -> Optional[str]:
        """
        下载 URL 内容并解码为字符串。

        Args:
            url: 目标 URL。
            timeout: 超时秒数。
            encoding: 字符编码。

        Returns:
            文本内容，失败返回 None。
        """
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                data = response.read()
                return data.decode(encoding)
        except Exception as e:
            logger.warning("获取 %s 失败: %s", url, e)
            return None

    # ------------------------------------------------------------------
    # JSON API 调用
    # ------------------------------------------------------------------
    @staticmethod
    def fetch_json(url: str, timeout: int = DEFAULT_TIMEOUT) -> Optional[dict]:
        """
        下载并解析 JSON 数据。

        Args:
            url: API 地址。
            timeout: 超时。

        Returns:
            解析后的字典，失败返回 None。
        """
        text = NetworkUtils.fetch_text(url, timeout)
        if text is None:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            logger.warning("JSON 解析失败: %s", e)
            return None

    # ------------------------------------------------------------------
    # 版本检查（示例：从 GitHub API 获取最新版本）
    # ------------------------------------------------------------------
    @staticmethod
    def check_update(current_version: str,
                     release_url: str = "https://api.github.com/repos/user/repo/releases/latest",
                     timeout: int = DEFAULT_TIMEOUT) -> Tuple[bool, str]:
        """
        检查是否有新版本可用。

        Args:
            current_version: 当前程序的版本字符串（如 "0.1.0"）。
            release_url: 提供最新版本信息的 API 地址，应返回 JSON 且包含 "tag_name" 字段。
            timeout: 超时。

        Returns:
            (has_update, latest_version) 元组。如果检查失败，latest_version 为 "unknown"。
        """
        data = NetworkUtils.fetch_json(release_url, timeout)
        if data is None:
            return False, "unknown"

        try:
            latest = data.get("tag_name", "")
        except Exception:
            latest = ""
        # 简单比较：去掉前缀 'v' 再比较
        def parse(v: str) -> tuple:
            v = v.lstrip("v")
            try:
                return tuple(map(int, v.split(".")))
            except Exception:
                return (0, 0, 0)

        has_update = parse(latest) > parse(current_version)
        return has_update, latest

    # ------------------------------------------------------------------
    # 文件下载
    # ------------------------------------------------------------------
    @staticmethod
    def download_file(url: str, destination: Path,
                     timeout: int = DEFAULT_TIMEOUT,
                     resume: bool = False) -> bool:
        """
        下载文件到指定路径。

        Args:
            url: 文件 URL。
            destination: 本地保存路径（会自动创建父目录）。
            timeout: 超时秒数。
            resume: 是否支持断点续传（基于 Range 请求）。若为 True 且文件已存在，
                    则从已下载字节末尾继续；否则覆盖。

        Returns:
            是否下载成功。
        """
        destination.parent.mkdir(parents=True, exist_ok=True)

        try:
            # 如果需要续传且文件已存在
            if resume and destination.exists():
                existing_size = destination.stat().st_size
                req = urllib.request.Request(url)
                req.add_header("Range", f"bytes={existing_size}-")
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        # 服务器返回 206 Partial Content 表示支持续传
                        if resp.status == 206:
                            with open(destination, "ab") as f:
                                shutil.copyfileobj(resp, f)
                            logger.info("续传完成: %s", destination)
                            return True
                        else:
                            # 不支持续传，重新下载
                            logger.debug("服务器不支持断点续传，将重新下载")
                except Exception:
                    pass  # 失败则回退到完整下载

            # 完整下载
            urllib.request.urlretrieve(url, str(destination))
            logger.info("下载成功: %s", destination)
            return True
        except Exception as e:
            logger.error("下载文件 %s 失败: %s", url, e)
            # 删除不完整的文件
            try:
                destination.unlink(missing_ok=True)
            except Exception:
                pass
            return False

    # ------------------------------------------------------------------
    # 下载在线模板（预留）
    # ------------------------------------------------------------------
    @staticmethod
    def download_template(template_url: str, destination: Path,
                          timeout: int = DEFAULT_TIMEOUT) -> bool:
        """
        下载 PDF 模板文件。实际上是 download_file 的别名。
        """
        return NetworkUtils.download_file(template_url, destination, timeout=timeout)

    # ------------------------------------------------------------------
    # 通用 HTTP 请求（预留扩展）
    # ------------------------------------------------------------------
    @staticmethod
    def http_get(url: str, params: Optional[dict] = None,
                 timeout: int = DEFAULT_TIMEOUT) -> Optional[bytes]:
        """
        发送 GET 请求并返回原始字节。

        Args:
            url: 基础 URL。
            params: 参数字典（将使用 urlencode 添加）。
            timeout: 超时。

        Returns:
            响应体字节，失败返回 None。
        """
        if params:
            query = urllib.parse.urlencode(params)
            url = f"{url}?{query}"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return resp.read()
        except Exception as e:
            logger.warning("GET %s 失败: %s", url, e)
            return None