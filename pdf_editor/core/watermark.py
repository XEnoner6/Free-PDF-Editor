"""
水印引擎：支持文字水印和图片水印的添加、平铺、透明度、旋转及批量移除。
水印通过普通的 TextItem 或 ImageItem 表示，并在 custom_data 中标记 'is_watermark' 以便识别。
所有操作通过命令模式记录到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import copy
import logging
from typing import List, Optional, Tuple, Union

from .content_items import ContentItem, TextItem, ImageItem
from .page import Page
from .operators import (
    Command,
    AddContentCommand,
    DeleteContentCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from ..utils.geometry import Rect, Point

logger = logging.getLogger(__name__)


class WatermarkEngine:
    """
    封装水印的创建、修改和移除逻辑。

    水印以普通内容项形式存在，通过 custom_data["is_watermark"] = True 标识。
    """

    WATERMARK_KEY = "is_watermark"

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 添加文字水印
    # ------------------------------------------------------------------
    def add_text_watermark(
        self,
        page: Page,
        text: str,
        font_name: str = "Helvetica",
        font_size: float = 48,
        color: Tuple[float, float, float] = (0.8, 0.8, 0.8),
        opacity: float = 0.3,
        rotation: float = 45.0,
        tiled: bool = False,
        spacing_x: Optional[float] = None,
        spacing_y: Optional[float] = None,
    ) -> List[TextItem]:
        """
        向页面添加文字水印（单个或平铺）。

        Args:
            page: 目标页面。
            text: 水印文本。
            font_name: 字体名称。
            font_size: 字号。
            color: RGB 颜色 (0~1)。
            opacity: 不透明度 (0~1)。
            rotation: 旋转角度（度）。
            tiled: 是否平铺（重复）。
            spacing_x: 平铺时水平间距（points）。默认按文本宽度 + 50。
            spacing_y: 平铺时垂直间距（points）。默认按文本高度 + 80。

        Returns:
            创建的所有水印项列表。
        """
        items = []
        if tiled:
            # 计算平铺网格
            media_box = page.media_box or (0, 0, 595.28, 841.89)
            # 先创建一个临时 item 以估算尺寸
            temp_item = TextItem(
                text=text,
                font_name=font_name,
                font_size=font_size,
                rect=Rect(0, 0, 100, 100),  # 占位，实际尺寸会自动适配
            )
            # 估算文本宽高（简单估算，假设字体平均宽度为 font_size*0.6）
            est_width = len(text) * font_size * 0.6
            est_height = font_size * 1.2
            step_x = spacing_x if spacing_x else est_width + 50
            step_y = spacing_y if spacing_y else est_height + 80

            page_width = media_box[2] - media_box[0]
            page_height = media_box[3] - media_box[1]

            y = 0
            while y < page_height + est_height:
                x = 0
                while x < page_width + est_width:
                    # 创建实际水印项
                    item = TextItem(
                        text=text,
                        font_name=font_name,
                        font_size=font_size,
                        font_color=color,
                        rect=Rect(x, y, est_width, est_height),
                    )
                    item.rotation = rotation
                    item.opacity = opacity
                    item.locked = True
                    item.custom_data[self.WATERMARK_KEY] = True
                    items.append(item)
                    x += step_x
                y += step_y
        else:
            # 单个居中水印
            media_box = page.media_box or (0, 0, 595.28, 841.89)
            page_width = media_box[2] - media_box[0]
            page_height = media_box[3] - media_box[1]
            # 估算尺寸
            est_width = len(text) * font_size * 0.6
            est_height = font_size * 1.2
            center_x = (page_width - est_width) / 2
            center_y = (page_height - est_height) / 2
            item = TextItem(
                text=text,
                font_name=font_name,
                font_size=font_size,
                font_color=color,
                rect=Rect(center_x, center_y, est_width, est_height),
            )
            item.rotation = rotation
            item.opacity = opacity
            item.locked = True
            item.custom_data[self.WATERMARK_KEY] = True
            items.append(item)

        # 将所有水印项的添加操作组合为一个复合命令
        if items:
            add_commands = [AddContentCommand(page, it) for it in items]
            composite = CompositeCommand(add_commands, description=f"添加文字水印 '{text[:20]}'")
            self.history.execute(composite)
            logger.info(f"添加了 {len(items)} 个文字水印")
        return items

    # ------------------------------------------------------------------
    # 添加图片水印
    # ------------------------------------------------------------------
    def add_image_watermark(
        self,
        page: Page,
        image_data: Union[str, bytes],
        scale: float = 0.3,
        opacity: float = 0.3,
        rotation: float = 45.0,
        tiled: bool = False,
        spacing_x: Optional[float] = None,
        spacing_y: Optional[float] = None,
    ) -> List[ImageItem]:
        """
        添加图片水印（单个或平铺）。

        Args:
            page: 目标页面。
            image_data: 图片文件路径或字节流。
            scale: 相对于页面宽度的比例（0~1），用于计算水印图片显示尺寸。
            opacity: 不透明度。
            rotation: 旋转角度。
            tiled: 是否平铺。
            spacing_x: 平铺水平间距（points），默认图片宽度 + 40。
            spacing_y: 平铺垂直间距（points），默认图片高度 + 40。

        Returns:
            创建的所有水印 ImageItem 列表。
        """
        # 先获取图片原始尺寸以确定水印大小
        from ..io_utils.image_io import get_image_size
        orig_width, orig_height = get_image_size(image_data)

        media_box = page.media_box or (0, 0, 595.28, 841.89)
        page_width = media_box[2] - media_box[0]
        page_height = media_box[3] - media_box[1]

        # 水印显示尺寸（按页面宽度比例缩放）
        target_w = page_width * scale
        aspect = orig_height / orig_width if orig_width > 0 else 1
        target_h = target_w * aspect

        items = []
        if tiled:
            step_x = spacing_x if spacing_x else target_w + 40
            step_y = spacing_y if spacing_y else target_h + 40
            y = 0.0
            while y < page_height + target_h:
                x = 0.0
                while x < page_width + target_w:
                    item = ImageItem(
                        image_data=image_data,
                        rect=Rect(x, y, target_w, target_h),
                        keep_aspect_ratio=True,
                        original_size=(orig_width, orig_height),
                    )
                    item.rotation = rotation
                    item.opacity = opacity
                    item.locked = True
                    item.custom_data[self.WATERMARK_KEY] = True
                    items.append(item)
                    x += step_x
                y += step_y
        else:
            # 居中单个水印
            cx = (page_width - target_w) / 2
            cy = (page_height - target_h) / 2
            item = ImageItem(
                image_data=image_data,
                rect=Rect(cx, cy, target_w, target_h),
                keep_aspect_ratio=True,
                original_size=(orig_width, orig_height),
            )
            item.rotation = rotation
            item.opacity = opacity
            item.locked = True
            item.custom_data[self.WATERMARK_KEY] = True
            items.append(item)

        if items:
            add_commands = [AddContentCommand(page, it) for it in items]
            composite = CompositeCommand(add_commands, description="添加图片水印")
            self.history.execute(composite)
            logger.info(f"添加了 {len(items)} 个图片水印")

        return items

    # ------------------------------------------------------------------
    # 移除水印
    # ------------------------------------------------------------------
    def remove_watermarks(self, page: Page) -> int:
        """
        移除指定页面上所有标记为水印的内容项。

        Returns:
            移除的水印项数量。
        """
        to_remove = [item for item in page.content_items
                     if item.custom_data.get(self.WATERMARK_KEY, False)]
        if not to_remove:
            return 0

        delete_commands = [DeleteContentCommand(page, item) for item in to_remove]
        composite = CompositeCommand(delete_commands, description="移除所有水印")
        self.history.execute(composite)
        logger.info(f"移除了 {len(to_remove)} 个水印")
        return len(to_remove)

    # ------------------------------------------------------------------
    # 修改单个水印属性（通用方法）
    # ------------------------------------------------------------------
    def set_opacity(self, item: ContentItem, opacity: float) -> None:
        """修改水印项的不透明度。"""
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("不透明度必须在 0.0 到 1.0 之间")
        self._change_property(item, "opacity", item.opacity, opacity)

    def set_rotation(self, item: ContentItem, angle: float) -> None:
        """修改水印项的旋转角度。"""
        self._change_property(item, "rotation", item.rotation, angle)

    def set_text(self, item: TextItem, new_text: str) -> None:
        """修改文字水印的文本内容（仅对 TextItem 有效）。"""
        if not isinstance(item, TextItem):
            raise TypeError("只能对文字水印修改文本")
        self._change_property(item, "text", item.text, new_text)

    def set_image_data(self, item: ImageItem, new_data: Union[str, bytes]) -> None:
        """替换图片水印的数据（仅对 ImageItem 有效）。"""
        if not isinstance(item, ImageItem):
            raise TypeError("只能对图片水印修改图片数据")
        self._change_property(item, "image_data", item.image_data, new_data)

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------
    def _change_property(self, item: ContentItem, prop: str, old_val, new_val) -> None:
        """通过命令修改属性。"""
        if old_val == new_val:
            return
        cmd = ChangePropertyCommand(item, prop, old_val, new_val)
        self.history.execute(cmd)
        logger.debug(f"水印属性变更: {prop}")