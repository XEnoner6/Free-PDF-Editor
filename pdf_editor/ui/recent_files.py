"""
最近文件管理器：记录最近打开的 PDF 文件路径，支持持久化和信号通知。
"""

import os
from typing import List, Optional

from PyQt6.QtCore import QObject, QSettings, pyqtSignal


class RecentFilesManager(QObject):
    """
    最近文件管理器（单例）。
    使用 QSettings 在本地存储最近文件列表。
    """

    # 当最近文件列表改变时发射此信号
    recent_files_changed = pyqtSignal()

    _instance: Optional["RecentFilesManager"] = None

    def __init__(self, max_files: int = 10, parent=None):
        super().__init__(parent)
        self._max_files = max_files
        self._settings = QSettings("PDFEditor", "RecentFiles")
        self._files: List[str] = []
        self._load()

    @classmethod
    def instance(cls, max_files: int = 10) -> "RecentFilesManager":
        """获取全局单例实例。"""
        if cls._instance is None:
            cls._instance = cls(max_files)
        return cls._instance

    def _load(self):
        """从设置中加载最近文件列表。"""
        files = self._settings.value("files", [])
        if isinstance(files, list):
            # 仅保留仍然存在的文件
            self._files = [f for f in files if os.path.isfile(f)][: self._max_files]
        else:
            self._files = []

    def _save(self):
        """将当前列表保存到设置。"""
        self._settings.setValue("files", self._files)
        self._settings.sync()

    def add_file(self, file_path: str):
        """添加文件路径到最近文件列表顶端。如果已存在则移至顶端。"""
        file_path = os.path.abspath(file_path)
        if file_path in self._files:
            self._files.remove(file_path)
        self._files.insert(0, file_path)
        # 保持上限
        if len(self._files) > self._max_files:
            self._files = self._files[: self._max_files]
        self._save()
        self.recent_files_changed.emit()

    def files(self) -> List[str]:
        """返回当前最近文件列表的副本。"""
        return list(self._files)

    def clear(self):
        """清空所有最近文件记录。"""
        self._files.clear()
        self._settings.remove("files")
        self._settings.sync()
        self.recent_files_changed.emit()

    def most_recent_dir(self) -> str:
        """返回最近文件的所在目录，若列表为空则返回用户主目录。"""
        if self._files:
            return os.path.dirname(self._files[0])
        return os.path.expanduser("~")

    def remove_file(self, file_path: str):
        """从列表中移除指定文件。"""
        abs_path = os.path.abspath(file_path)
        if abs_path in self._files:
            self._files.remove(abs_path)
            self._save()
            self.recent_files_changed.emit()

    def set_max_files(self, max_files: int):
        """修改最大记录数并修剪列表。"""
        self._max_files = max_files
        if len(self._files) > self._max_files:
            self._files = self._files[: self._max_files]
            self._save()
            self.recent_files_changed.emit()