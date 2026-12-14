"""
剪贴板工具：封装系统剪贴板的读写，支持文本以及 PDF 内容项的复制粘贴。
基于 PyQt6 的 QClipboard，通过自定义 MIME 类型传输序列化对象。
"""

import logging
import pickle
from typing import List, Optional, Union

from PyQt6.QtCore import QByteArray, QMimeData
from PyQt6.QtGui import QClipboard, QPixmap
from PyQt6.QtWidgets import QApplication

# 避免循环导入，仅在类型标注时使用
from ..core.content_items import ContentItem

logger = logging.getLogger(__name__)

# 自定义 MIME 类型，用于在剪贴板中存储内容项列表
MIME_TYPE_PDF_ITEMS = "application/x-pdf-editor-items"


class Clipboard:
    """
    系统剪贴板交互工具。
    所有方法均为静态方法，因为剪贴板是全局单例。
    """

    @staticmethod
    def _get_clipboard() -> QClipboard:
        """获取应用程序的剪贴板对象。"""
        app = QApplication.instance()
        if app is None:
            raise RuntimeError("必须在 QApplication 创建之后才能使用剪贴板")
        return app.clipboard()

    # ------------------------------------------------------------------
    # 文本操作
    # ------------------------------------------------------------------
    @staticmethod
    def copy_text(text: str) -> None:
        """将纯文本复制到剪贴板。"""
        clipboard = Clipboard._get_clipboard()
        clipboard.setText(text)
        logger.debug("已将文本复制到剪贴板")

    @staticmethod
    def paste_text() -> str:
        """
        从剪贴板获取纯文本。

        Returns:
            剪贴板中的文本，若无文本则返回空字符串。
        """
        clipboard = Clipboard._get_clipboard()
        return clipboard.text()

    # ------------------------------------------------------------------
    # 内容项序列化操作
    # ------------------------------------------------------------------
    @staticmethod
    def copy_items(items: List[ContentItem]) -> None:
        """
        将 PDF 内容项列表序列化后复制到剪贴板。
        同时也会放置一份文本表示（项目数量提示）。

        Args:
            items: 要复制的 ContentItem 列表。
        """
        if not items:
            return
        try:
            data = pickle.dumps(items)
        except Exception as e:
            logger.error("序列化内容项失败: %s", e)
            return

        mime_data = QMimeData()
        # 设置自定义 MIME 数据
        mime_data.setData(MIME_TYPE_PDF_ITEMS, QByteArray(data))
        # 同时设置纯文本提示（方便查看剪贴板内容）
        text_preview = f"PDF 编辑器内容项 ({len(items)} 个对象)"
        mime_data.setText(text_preview)

        clipboard = Clipboard._get_clipboard()
        clipboard.setMimeData(mime_data)
        logger.debug("已将 %d 个内容项复制到剪贴板", len(items))

    @staticmethod
    def paste_items() -> Optional[List[ContentItem]]:
        """
        从剪贴板尝试获取之前复制的内容项列表。

        Returns:
            反序列化的 ContentItem 列表，若剪贴板中没有我们的自定义数据则返回 None。
        """
        clipboard = Clipboard._get_clipboard()
        mime_data = clipboard.mimeData()
        if mime_data is None:
            return None

        if mime_data.hasFormat(MIME_TYPE_PDF_ITEMS):
            raw = mime_data.data(MIME_TYPE_PDF_ITEMS)
            if raw is not None:
                try:
                    items = pickle.loads(raw.data())
                    # 确保类型正确（可选）
                    if isinstance(items, list) and all(isinstance(it, ContentItem) for it in items):
                        logger.debug("从剪贴板粘贴了 %d 个内容项", len(items))
                        return items
                    else:
                        logger.warning("剪贴板中的数据不是有效的 ContentItem 列表")
                        return None
                except Exception as e:
                    logger.error("反序列化剪贴板内容失败: %s", e)
                    return None
        return None

    @staticmethod
    def has_custom_data() -> bool:
        """检查剪贴板中是否包含 PDF 编辑器内容项数据。"""
        clipboard = Clipboard._get_clipboard()
        mime_data = clipboard.mimeData()
        return mime_data is not None and mime_data.hasFormat(MIME_TYPE_PDF_ITEMS)

    # ------------------------------------------------------------------
    # 图片操作（预留，可通过路径或字节流实现）
    # ------------------------------------------------------------------
    @staticmethod
    def copy_image_from_path(image_path: str) -> None:
        """将图片文件复制为剪贴板图像（使用 QPixmap）。"""
        from PyQt6.QtGui import QPixmap
        pixmap = QPixmap(image_path)
        if pixmap.isNull():
            logger.error("无法加载图像: %s", image_path)
            return
        clipboard = Clipboard._get_clipboard()
        clipboard.setPixmap(pixmap)
        logger.debug("已将图片 %s 复制到剪贴板", image_path)

    @staticmethod
    def paste_image() -> Optional[QPixmap]:
        """从剪贴板获取图像。"""
        clipboard = Clipboard._get_clipboard()
        pixmap = clipboard.pixmap()
        if not pixmap.isNull():
            return pixmap
        return None