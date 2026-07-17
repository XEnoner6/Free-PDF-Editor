"""
数字签名管理：创建、验证签名，设置签名外观图章。
签名数据以 FormFieldItem（field_type='signature'）为载体，
实际签名信息存储在 custom_data 中，通过命令历史支持撤销。
"""

from __future__ import annotations
import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .content_items import FormFieldItem
from .page import Page
from .operators import (
    AddContentCommand,
    DeleteContentCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 签名信息数据类
# ----------------------------------------------------------------------
@dataclass
class SignatureInfo:
    """存储数字签名的详细信息，持久化在 FormFieldItem.custom_data 中。"""
    signed: bool = False
    signer: str = ""
    reason: str = ""
    date: str = ""               # ISO 格式日期字符串
    contact: str = ""
    location: str = ""
    # 外观图章图片数据（bytes），可选
    appearance_image: Optional[bytes] = None
    # 模拟签名哈希（简化验证，实际应为 PKCS#7 等）
    signature_hash: str = ""


# ----------------------------------------------------------------------
# 签名管理器
# ----------------------------------------------------------------------
class SignatureManager:
    """
    管理 PDF 文档中的数字签名域。

    签名域本身是一个 FormFieldItem（field_type='signature'），
    签名信息通过 custom_data 字典中的 SignatureInfo 字段存储。
    """

    # custom_data 中存储签名信息的键名
    SIGNATURE_INFO_KEY = "signature_info"

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 添加签名域
    # ------------------------------------------------------------------
    def add_signature_field(
        self,
        page: Page,
        rect: Rect,
        field_name: str = "",
    ) -> FormFieldItem:
        """
        在页面上添加一个未签名的签名域。

        Args:
            page: 目标页面。
            rect: 签名域的位置和大小。
            field_name: 域名称，为空时自动生成。

        Returns:
            创建的 FormFieldItem（类型为 signature）。
        """
        if not field_name:
            field_name = f"Signature_{datetime.now().strftime('%Y%m%d%H%M%S')}"

        new_item = FormFieldItem(
            field_type="signature",
            rect=rect,
            field_name=field_name,
        )
        # 初始化签名信息（未签名）
        info = SignatureInfo()
        new_item.custom_data[self.SIGNATURE_INFO_KEY] = info

        cmd = AddContentCommand(page, new_item)
        self.history.execute(cmd)
        logger.info(f"添加签名域 '{field_name}' 到页面")
        return new_item

    # ------------------------------------------------------------------
    # 签名操作
    # ------------------------------------------------------------------
    def sign_field(
        self,
        item: FormFieldItem,
        signer: str,
        reason: str = "",
        appearance_image: Optional[bytes] = None,
        location: str = "",
        contact: str = "",
    ) -> None:
        """
        对指定的签名域进行签名（模拟签名过程）。
        签名后外观图章将替换为提供的图片，或保留默认占位。

        操作通过复合命令记录，支持撤销。

        Args:
            item: 签名域对象（field_type 必须为 'signature'）。
            signer: 签名者姓名。
            reason: 签名原因。
            appearance_image: 外观图章图片（可选，bytes）。
            location: 签名位置描述。
            contact: 联系方式。
        """
        if item.field_type != "signature":
            raise ValueError("只能对签名域执行签名操作")

        old_info = item.custom_data.get(self.SIGNATURE_INFO_KEY)
        if old_info is None:
            old_info = SignatureInfo()

        # 构建新的签名信息
        new_info = SignatureInfo(
            signed=True,
            signer=signer,
            reason=reason,
            date=datetime.now().isoformat(),
            contact=contact,
            location=location,
            appearance_image=appearance_image,
        )
        # 模拟签名哈希（通常是对文档摘要的加密签名，这里简化）
        raw = f"{signer}{reason}{new_info.date}{location}{contact}".encode()
        new_info.signature_hash = hashlib.sha256(raw).hexdigest()

        # 更新 custom_data（整个字典替换，以便命令模式可撤销）
        old_custom_data = dict(item.custom_data)
        new_custom_data = dict(item.custom_data)
        new_custom_data[self.SIGNATURE_INFO_KEY] = new_info

        if old_custom_data == new_custom_data:
            return

        cmd = ChangePropertyCommand(item, "custom_data", old_custom_data, new_custom_data)
        self.history.execute(cmd)
        logger.info(f"签名域 '{item.field_name}' 已由 {signer} 签名")

    # ------------------------------------------------------------------
    # 清除签名
    # ------------------------------------------------------------------
    def clear_signature(self, item: FormFieldItem) -> None:
        """
        移除签名域上的签名，恢复到未签名状态。

        Args:
            item: 要清除的签名域。
        """
        if item.field_type != "signature":
            raise ValueError("只能对签名域执行清除操作")

        old_info = item.custom_data.get(self.SIGNATURE_INFO_KEY)
        if old_info is None or not old_info.signed:
            logger.debug("该域尚未签名，无需清除")
            return

        new_info = SignatureInfo()  # 默认未签名
        old_custom_data = dict(item.custom_data)
        new_custom_data = dict(item.custom_data)
        new_custom_data[self.SIGNATURE_INFO_KEY] = new_info

        cmd = ChangePropertyCommand(item, "custom_data", old_custom_data, new_custom_data)
        self.history.execute(cmd)
        logger.info(f"签名域 '{item.field_name}' 的签名已清除")

    # ------------------------------------------------------------------
    # 验证签名
    # ------------------------------------------------------------------
    def verify_signature(self, item: FormFieldItem) -> Tuple[bool, str]:
        """
        验证签名域的有效性（模拟验证）。
        由于实现是模拟的，仅检查签名哈希是否存在且与原始信息匹配。

        Returns:
            (是否有效, 说明信息)
        """
        if item.field_type != "signature":
            return False, "不是签名域"

        info = item.custom_data.get(self.SIGNATURE_INFO_KEY)
        if info is None or not info.signed:
            return False, "未签名"

        # 重新计算哈希，看是否被篡改
        raw = f"{info.signer}{info.reason}{info.date}{info.location}{info.contact}".encode()
        computed_hash = hashlib.sha256(raw).hexdigest()
        if computed_hash != info.signature_hash:
            return False, "签名数据已被篡改"
        return True, f"签名有效，签名者: {info.signer}，日期: {info.date}"

    # ------------------------------------------------------------------
    # 外观图章管理
    # ------------------------------------------------------------------
    def set_appearance_image(self, item: FormFieldItem, image_data: bytes) -> None:
        """设置签名域的外观图章图片。"""
        if item.field_type != "signature":
            raise ValueError("只能对签名域设置外观图片")

        old_info = item.custom_data.get(self.SIGNATURE_INFO_KEY)
        if old_info is None:
            old_info = SignatureInfo()
        new_info = SignatureInfo(
            signed=old_info.signed,
            signer=old_info.signer,
            reason=old_info.reason,
            date=old_info.date,
            contact=old_info.contact,
            location=old_info.location,
            appearance_image=image_data,
            signature_hash=old_info.signature_hash,
        )
        old_custom = dict(item.custom_data)
        new_custom = dict(item.custom_data)
        new_custom[self.SIGNATURE_INFO_KEY] = new_info
        cmd = ChangePropertyCommand(item, "custom_data", old_custom, new_custom)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_signature_fields_on_page(self, page: Page) -> List[FormFieldItem]:
        """返回页面上所有的签名域。"""
        return [item for item in page.content_items
                if isinstance(item, FormFieldItem) and item.field_type == "signature"]

    def find_signature_at_point(self, page: Page, point: Point) -> Optional[FormFieldItem]:
        """返回指定点最上层的签名域。"""
        item = page.find_item_at_point(point)
        if isinstance(item, FormFieldItem) and item.field_type == "signature":
            return item
        return None

    # ------------------------------------------------------------------
    # 帮助方法
    # ------------------------------------------------------------------
    def get_signature_info(self, item: FormFieldItem) -> Optional[SignatureInfo]:
        """获取签名域的签名详细信息。"""
        if item.field_type != "signature":
            return None
        return item.custom_data.get(self.SIGNATURE_INFO_KEY)