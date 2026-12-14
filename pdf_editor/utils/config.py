"""
应用全局配置管理：使用 JSON 文件持久化用户设置。
支持读取、写入、默认值，并提供类似字典的访问接口。
"""

import json
import logging
import os
import sys
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

DEFAULT_CONFIG: Dict[str, Any] = {
    "language": "zh_CN",
    "recent_files_count": 10,
    "default_zoom": "fit_page",
    "check_recovery": True,
    "autosave_enabled": True,
    "autosave_interval": 300,  # 秒
    "temp_dir": os.path.expanduser("~"),
    "snap_to_grid": False,
    "grid_size": 10,
    "default_font": "Arial",
    "default_font_size": 12,
    "theme": "default",
    "icon_size": "medium",
    "thumbnails_side": "left",
}

class AppConfig:
    """
    应用程序配置管理器（线程安全）。

    配置数据存储在用户目录下的 JSON 文件中：
        - Windows: %APPDATA%/PDFEditor/config.json
        - macOS: ~/Library/Application Support/PDFEditor/config.json
        - Linux: ~/.config/PDFEditor/config.json
    """

    def __init__(self, app_name: str = "PDFEditor"):
        self._app_name = app_name
        self._config: Dict[str, Any] = dict(DEFAULT_CONFIG)
        self._file_path: Optional[Path] = None
        self._lock = Lock()
        self._loaded = True   # Start with defaults loaded

    # ------------------------------------------------------------------
    # 路径计算
    # ------------------------------------------------------------------
    def _get_config_dir(self) -> Path:
        """根据操作系统返回配置文件目录。"""
        if os.name == "nt":
            base = Path(os.environ.get("APPDATA", os.path.expanduser("~")))
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support"
        else:
            base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        return base / self._app_name

    def _get_config_path(self) -> Path:
        return self._get_config_dir() / "config.json"

    # ------------------------------------------------------------------
    # 加载与保存
    # ------------------------------------------------------------------
    def load(self) -> None:
        """从文件加载配置，若文件不存在则使用默认值。"""
        with self._lock:
            self._file_path = self._get_config_path()
            if self._file_path.exists():
                try:
                    with open(self._file_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    # 合并默认值，确保缺失的键仍存在
                    self._config = {**DEFAULT_CONFIG, **loaded}
                    logger.debug("配置已加载自 %s", self._file_path)
                except (json.JSONDecodeError, IOError) as e:
                    logger.warning("加载配置文件失败 (%s)，使用默认值", e)
                    self._config = DEFAULT_CONFIG.copy()
            else:
                self._config = DEFAULT_CONFIG.copy()
                # 主动保存一次，确保目录和文件创建
                self.save()
            self._loaded = True

    def save(self) -> None:
        """将当前配置保存到文件。"""
        if not self._loaded:
            logger.warning("配置尚未加载，保存可能覆盖默认值。")
        with self._lock:
            if self._file_path is None:
                self._file_path = self._get_config_path()
            self._file_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with open(self._file_path, "w", encoding="utf-8") as f:
                    json.dump(self._config, f, indent=2, ensure_ascii=False)
                logger.debug("配置已保存到 %s", self._file_path)
            except IOError as e:
                logger.error("无法保存配置文件: %s", e)

    # ------------------------------------------------------------------
    # 读写接口
    # ------------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        """获取配置值，若无则返回提供的默认值（不修改内部默认值）。"""
        if not self._loaded:
            self.load()
        with self._lock:
            return self._config.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """设置配置值。注意：不会自动保存，需显式调用 save()。"""
        if not self._loaded:
            self.load()
        with self._lock:
            self._config[key] = value

    def update(self, settings: Dict[str, Any]) -> None:
        """批量更新配置。"""
        if not self._loaded:
            self.load()
        with self._lock:
            self._config.update(settings)

    def reset(self) -> None:
        """重置为默认值并保存。"""
        with self._lock:
            self._config = DEFAULT_CONFIG.copy()
        self.save()

    @property
    def as_dict(self) -> Dict[str, Any]:
        """返回配置的完整字典副本。"""
        if not self._loaded:
            self.load()
        with self._lock:
            return self._config.copy()