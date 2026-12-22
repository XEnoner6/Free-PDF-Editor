"""
安全模块：管理 PDF 文档的打开密码、权限密码、加密算法与权限设置。
所有修改通过命令模式记录到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import logging
from dataclasses import dataclass, field
from typing import Optional, Dict, Any

import pikepdf
from pikepdf import Pdf, Permissions, Encryption

from .document import Document
from .operators import Command, CommandHistory

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 加密设置数据类
# ----------------------------------------------------------------------
@dataclass
class SecuritySettings:
    """存储文档的加密参数。"""
    enabled: bool = False                     # 是否启用加密（保存时生效）
    user_password: str = ""                   # 打开密码
    owner_password: str = ""                  # 权限密码（所有者密码）
    encryption_level: str = "256-bit AES"     # 加密算法：40-bit RC4, 128-bit RC4, 128-bit AES, 256-bit AES
    allow_print: bool = True                  # 允许打印
    allow_modify: bool = True                 # 允许修改文档内容
    allow_copy: bool = True                   # 允许复制文本/图像
    allow_annotate: bool = True               # 允许添加注释
    allow_fill_forms: bool = True             # 允许填写表单
    allow_accessibility: bool = True          # 允许内容提取（辅助功能）

    def clone(self) -> "SecuritySettings":
        return SecuritySettings(
            enabled=self.enabled,
            user_password=self.user_password,
            owner_password=self.owner_password,
            encryption_level=self.encryption_level,
            allow_print=self.allow_print,
            allow_modify=self.allow_modify,
            allow_copy=self.allow_copy,
            allow_annotate=self.allow_annotate,
            allow_fill_forms=self.allow_fill_forms,
            allow_accessibility=self.allow_accessibility,
        )


# ----------------------------------------------------------------------
# 加密命令
# ----------------------------------------------------------------------
class SetEncryptionCommand(Command):
    """修改整个加密设置，支持撤销。"""

    def __init__(self, document: Document, new_settings: SecuritySettings):
        self.document = document
        self.new_settings = new_settings
        # 在执行时保存旧设置
        self.old_settings: Optional[SecuritySettings] = None

    def execute(self) -> None:
        # 从文档获取当前安全设置，若无则创建默认的
        if not hasattr(self.document, 'security_settings'):
            self.document.security_settings = SecuritySettings()
        self.old_settings = self.document.security_settings.clone()
        self.document.security_settings = self.new_settings.clone()
        logger.debug("已更新文档安全设置")

    def undo(self) -> None:
        if self.old_settings is not None:
            self.document.security_settings = self.old_settings.clone()
            logger.debug("已撤销安全设置更改")


# ----------------------------------------------------------------------
# 安全管理器
# ----------------------------------------------------------------------
class SecurityManager:
    """
    封装 PDF 文档加密设置的查看与修改。
    所有修改通过命令历史执行，支持撤销。
    """

    # 支持的加密等级
    ENCRYPTION_LEVELS = {"40-bit RC4", "128-bit RC4", "128-bit AES", "256-bit AES"}

    def __init__(self, document: Document, history: CommandHistory):
        self.document = document
        self.history = history
        # 确保文档有安全设置属性
        if not hasattr(self.document, 'security_settings'):
            self.document.security_settings = SecuritySettings()

    # ------------------------------------------------------------------
    # 获取当前设置
    # ------------------------------------------------------------------
    def get_settings(self) -> SecuritySettings:
        return self.document.security_settings.clone()

    # ------------------------------------------------------------------
    # 启用/禁用加密
    # ------------------------------------------------------------------
    def enable_encryption(self, enable: bool = True) -> None:
        """启用或禁用保存时的加密。"""
        settings = self.get_settings()
        if settings.enabled == enable:
            return
        new_settings = settings.clone()
        new_settings.enabled = enable
        cmd = SetEncryptionCommand(self.document, new_settings)
        self.history.execute(cmd)
        logger.info(f"加密已{'启用' if enable else '禁用'}")

    # ------------------------------------------------------------------
    # 设置密码
    # ------------------------------------------------------------------
    def set_passwords(self, user_password: Optional[str] = None,
                      owner_password: Optional[str] = None) -> None:
        """
        设置打开密码（用户密码）和权限密码（所有者密码）。
        如果传入 None，则保持原值不变。
        """
        settings = self.get_settings()
        new_settings = settings.clone()
        if user_password is not None:
            new_settings.user_password = user_password
        if owner_password is not None:
            new_settings.owner_password = owner_password
        if new_settings == settings:
            return
        cmd = SetEncryptionCommand(self.document, new_settings)
        self.history.execute(cmd)

    def set_user_password(self, password: str) -> None:
        self.set_passwords(user_password=password)

    def set_owner_password(self, password: str) -> None:
        self.set_passwords(owner_password=password)

    def remove_passwords(self) -> None:
        """移除所有密码（同时禁用加密）。"""
        settings = self.get_settings()
        new_settings = SecuritySettings(enabled=False)  # 重置为无密码且不加密
        if new_settings == settings:
            return
        cmd = SetEncryptionCommand(self.document, new_settings)
        self.history.execute(cmd)
        logger.info("已移除文档密码保护")

    # ------------------------------------------------------------------
    # 设置加密算法
    # ------------------------------------------------------------------
    def set_encryption_level(self, level: str) -> None:
        if level not in self.ENCRYPTION_LEVELS:
            raise ValueError(f"不支持的加密等级: {level}，可选值: {self.ENCRYPTION_LEVELS}")
        settings = self.get_settings()
        if settings.encryption_level == level:
            return
        new_settings = settings.clone()
        new_settings.encryption_level = level
        cmd = SetEncryptionCommand(self.document, new_settings)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 设置权限（批量或单个）
    # ------------------------------------------------------------------
    def set_permissions(self, **kwargs: Any) -> None:
        """设置权限，传入关键字参数：allow_print, allow_modify, ..."""
        settings = self.get_settings()
        new_settings = settings.clone()
        changed = False
        for key in ['allow_print', 'allow_modify', 'allow_copy',
                    'allow_annotate', 'allow_fill_forms', 'allow_accessibility']:
            if key in kwargs and getattr(new_settings, key) != kwargs[key]:
                setattr(new_settings, key, kwargs[key])
                changed = True
        if not changed:
            return
        cmd = SetEncryptionCommand(self.document, new_settings)
        self.history.execute(cmd)

    def set_allow_print(self, allow: bool) -> None:
        self.set_permissions(allow_print=allow)

    def set_allow_modify(self, allow: bool) -> None:
        self.set_permissions(allow_modify=allow)

    def set_allow_copy(self, allow: bool) -> None:
        self.set_permissions(allow_copy=allow)

    def set_allow_annotate(self, allow: bool) -> None:
        self.set_permissions(allow_annotate=allow)

    # ------------------------------------------------------------------
    # 将当前设置转换为 pikepdf 可用的加密对象
    # ------------------------------------------------------------------
    def build_encryption(self) -> Optional[Encryption]:
        """
        如果加密已启用，基于当前设置生成 pikepdf.Encryption 对象；
        否则返回 None。
        """
        settings = self.document.security_settings
        if not settings.enabled:
            return None

        # 构建权限掩码（与 fitz_saver._encryption_kwargs 的对应关系保持一致）
        perms = Permissions(
            extract=settings.allow_copy,
            print_lowres=settings.allow_print,
            print_highres=settings.allow_print,
            modify_other=settings.allow_modify,
            modify_assembly=settings.allow_modify,
            modify_annotation=settings.allow_annotate,
            modify_form=settings.allow_fill_forms,
            accessibility=settings.allow_accessibility,
        )

        # 加密算法映射：(R 版本号, 是否使用 AES)
        algorithm_map = {
            "40-bit RC4": (2, False),
            "128-bit RC4": (3, False),
            "128-bit AES": (4, True),
            "256-bit AES": (6, True),
        }
        revision, use_aes = algorithm_map.get(settings.encryption_level, (6, True))

        return Encryption(
            user=settings.user_password,
            # 没有单独设置权限密码时，用打开密码兼作权限密码（否则任何人都能解除限制）
            owner=settings.owner_password or settings.user_password,
            R=revision,
            allow=perms,
            aes=use_aes,
            # pikepdf 规定：RC4（R < 4）没有“单独加密元数据”这个选项，必须关掉
            metadata=use_aes,
        )

    # ------------------------------------------------------------------
    # 检查当前文档是否已有密码保护
    # ------------------------------------------------------------------
    def is_encrypted(self) -> bool:
        """判断当前文档是否已有加密设置（通过 pikepdf 检查）。"""
        if self.document.pdf is None:
            return False
        return self.document.pdf.is_encrypted