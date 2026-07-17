"""
插件基类定义：所有插件必须继承此类，实现必需接口。
"""

from abc import ABC, abstractmethod
from typing import Any, Dict


class BasePlugin(ABC):
    """
    插件抽象基类。

    每个插件必须提供以下信息：
    - name (str)：唯一插件名称
    - version (str)：版本号
    - description (str)：简要描述

    子类需实现 activate() 和 deactivate() 方法，
    分别在插件加载和卸载时调用。
    """

    # ------------------------------------------------------------------
    # 元数据属性（子类通过类变量或属性重写）
    # ------------------------------------------------------------------
    @property
    @abstractmethod
    def name(self) -> str:
        """返回插件的唯一名称。"""
        ...

    @property
    @abstractmethod
    def version(self) -> str:
        """返回插件版本号。"""
        ...

    @property
    def description(self) -> str:
        """返回插件的简要描述（可重写）。"""
        return ""

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    @abstractmethod
    def activate(self, app: Any) -> None:
        """
        插件激活时调用。

        Args:
            app: 主应用程序实例或插件宿主对象，通过它可访问文档、UI、历史等。
        """
        ...

    @abstractmethod
    def deactivate(self) -> None:
        """插件停用时调用，应清理所有资源。"""
        ...

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------
    def get_info(self) -> Dict[str, str]:
        """返回插件元数据字典，用于 UI 显示等。"""
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
        }

    def __repr__(self) -> str:
        return f"<Plugin {self.name} v{self.version}>"