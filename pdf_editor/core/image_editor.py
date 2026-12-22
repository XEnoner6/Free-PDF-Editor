"""
图片编辑器：负责图片内容的添加、替换、变换、裁剪、滤镜等操作。
所有修改通过命令模式记录到 CommandHistory，支持撤销/重做。
"""

from __future__ import annotations
import io
import logging
from typing import Any, List, Optional, Tuple, Union

from .content_items import ContentItem, ImageItem
from .page import Page
from .operators import (
    Command,
    AddContentCommand,
    DeleteContentCommand,
    MoveContentCommand,
    ResizeContentCommand,
    ChangePropertyCommand,
    CompositeCommand,
    CommandHistory,
)
from ..utils.geometry import Rect, Point

# 尝试导入 PIL，若不可用则只提供基础功能并记录警告
try:
    from PIL import Image, ImageFilter, ImageOps
    HAS_PIL = True
except ImportError:
    HAS_PIL = False
    logging.warning("PIL (Pillow) 未安装，部分图片处理功能将不可用。")

logger = logging.getLogger(__name__)


class ImageEditor:
    """
    封装所有与图片编辑相关的核心逻辑。

    图片数据可以是文件路径 (str) 或字节流 (bytes)。
    内部统一处理为字节流用于操作和存储。
    """

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例，用于记录和执行命令。
        """
        self.document = document
        self.history = history

    # ------------------------------------------------------------------
    # 添加与删除图片
    # ------------------------------------------------------------------
    def add_image(
        self,
        page: Page,
        image_data: Union[str, bytes],
        rect: Rect,
        keep_aspect_ratio: bool = True,
    ) -> ImageItem:
        """
        向指定页面添加一张图片（通过命令）。

        Args:
            page: 目标页面。
            image_data: 图片文件路径或原始字节数据。
            rect: 图片的显示区域（位置和大小）。
            keep_aspect_ratio: 是否保持宽高比。

        Returns:
            创建的 ImageItem 对象。
        """
        # 读取图片基本信息（尺寸）
        orig_size = self._get_image_size(image_data)
        new_item = ImageItem(
            image_data=image_data,
            rect=rect,
            keep_aspect_ratio=keep_aspect_ratio,
            original_size=orig_size,
        )
        cmd = AddContentCommand(page, new_item)
        self.history.execute(cmd)
        logger.info(f"添加图片，原始尺寸 {orig_size}，显示区域 {rect}")
        return new_item

    def delete_image(self, page: Page, item: ImageItem) -> None:
        """从页面删除一张图片。"""
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"删除图片: {item}")

    # ------------------------------------------------------------------
    # 替换图片数据（保持位置尺寸不变）
    # ------------------------------------------------------------------
    def replace_image_data(self, item: ImageItem, new_image_data: Union[str, bytes]) -> None:
        """
        替换图片的底层数据（如换一张图），不改变显示属性。

        Args:
            item: 目标 ImageItem。
            new_image_data: 新的图片数据（路径或字节）。
        """
        old_data = item.image_data
        # 更新原始尺寸
        new_size = self._get_image_size(new_image_data)
        cmd = ChangePropertyCommand(item, "image_data", old_data, new_image_data)
        cmd_size = ChangePropertyCommand(item, "original_size", item.original_size, new_size)
        # 换图是一次操作：数据和尺寸合成一个命令，撤销一次就整体恢复
        composite = CompositeCommand([cmd, cmd_size], description="替换图片")
        self.history.execute(composite)
        logger.info(f"替换图片数据，新尺寸 {new_size}")

    # ------------------------------------------------------------------
    # 变换操作（位置、大小、旋转）
    # ------------------------------------------------------------------
    def move_image(self, item: ImageItem, delta: Point) -> None:
        """相对移动图片位置。"""
        cmd = MoveContentCommand(item, delta)
        self.history.execute(cmd)
        logger.debug(f"移动图片 delta={delta}")

    def resize_image(self, item: ImageItem, new_size: Tuple[float, float],
                     anchor: str = "top-left") -> None:
        """调整图片显示区域大小（拉伸/缩放）。"""
        cmd = ResizeContentCommand(item, new_size, anchor)
        self.history.execute(cmd)
        logger.debug(f"调整图片大小为 {new_size}")

    def set_rotation(self, item: ImageItem, angle: float) -> None:
        """
        设置图片旋转角度（绕中心旋转）。
        注意：这只会改变 content item 的 rotation 属性，影响绘制时的变换矩阵。
        """
        cmd = ChangePropertyCommand(item, "rotation", item.rotation, angle)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 裁剪操作（实际切割图片内容）
    # ------------------------------------------------------------------
    def crop_image_content(self, item: ImageItem, crop_rect: Rect) -> None:
        """
        裁剪图片的实际内容，并将显示区域同步为裁剪后的尺寸。

        crop_rect 是相对于图片原始坐标系的矩形（单位：像素）。
        操作后图片数据被替换为裁剪后的部分，rect 调整为对应尺寸。
        """
        if not HAS_PIL:
            logger.error("需要 PIL 支持才能执行裁剪操作。")
            return

        try:
            pil_image = self._get_pil_image(item.image_data)
        except Exception as e:
            logger.error(f"无法打开图片进行裁剪: {e}")
            return

        # 确保裁剪矩形在图片范围内
        left = max(0, int(crop_rect.x))
        top = max(0, int(crop_rect.y))
        right = min(pil_image.width, int(crop_rect.x + crop_rect.width))
        bottom = min(pil_image.height, int(crop_rect.y + crop_rect.height))
        if right <= left or bottom <= top:
            logger.warning("裁剪区域无效，操作取消。")
            return

        cropped = pil_image.crop((left, top, right, bottom))
        new_data = self._pil_to_bytes(cropped, pil_image.format or "PNG")

        # 构建命令：修改 image_data、original_size、rect
        old_data = item.image_data
        old_size = item.original_size
        old_rect = item.rect
        new_width = cropped.width
        new_height = cropped.height

        # 将 rect 调整为裁剪后的尺寸（保持左上角不变？也可以按比例调整位置，此处简单设为相同左上角）
        new_rect = Rect(old_rect.x, old_rect.y, new_width, new_height)

        cmd1 = ChangePropertyCommand(item, "image_data", old_data, new_data)
        cmd2 = ChangePropertyCommand(item, "original_size", old_size, (new_width, new_height))
        cmd3 = ChangePropertyCommand(item, "rect", old_rect, new_rect)

        composite = CompositeCommand([cmd1, cmd2, cmd3], description="裁剪图片内容")
        self.history.execute(composite)
        logger.info(f"裁剪图片完成，新尺寸 {new_width}x{new_height}")

    # ------------------------------------------------------------------
    # 显示裁剪（只改变 clip_rect，不修改原图）
    # ------------------------------------------------------------------
    def set_clip_rect(self, item: ImageItem, clip_rect: Optional[Rect]) -> None:
        """设置图片的显示裁剪矩形（视觉效果，不影响图片数据）。"""
        cmd = ChangePropertyCommand(item, "clip_rect", item.clip_rect, clip_rect)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 属性修改
    # ------------------------------------------------------------------
    def set_opacity(self, item: ImageItem, opacity: float) -> None:
        """设置图片透明度 (0.0 - 1.0)。"""
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("透明度必须介于 0.0 和 1.0 之间")
        cmd = ChangePropertyCommand(item, "opacity", item.opacity, opacity)
        self.history.execute(cmd)

    def set_keep_aspect_ratio(self, item: ImageItem, keep: bool) -> None:
        """设置是否保持宽高比。"""
        cmd = ChangePropertyCommand(item, "keep_aspect_ratio", item.keep_aspect_ratio, keep)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 滤镜效果
    # ------------------------------------------------------------------
    def apply_filter(self, item: ImageItem, filter_name: str, **params) -> None:
        """
        对图片应用滤镜（灰度、模糊、锐化等）。需要 PIL 支持。

        Args:
            item: 目标图片项。
            filter_name: 滤镜名称，支持 "grayscale", "blur", "sharpen", "invert" 等。
            **params: 滤镜参数，如 blur 的 radius。
        """
        if not HAS_PIL:
            logger.error("需要 PIL 支持才能应用滤镜。")
            return

        try:
            pil_image = self._get_pil_image(item.image_data)
        except Exception as e:
            logger.error(f"无法打开图片进行滤镜处理: {e}")
            return

        filter_map = {
            "grayscale": lambda img: ImageOps.grayscale(img).convert("RGB"),
            "blur": lambda img: img.filter(ImageFilter.GaussianBlur(params.get("radius", 2))),
            "sharpen": lambda img: img.filter(ImageFilter.SHARPEN),
            "invert": lambda img: ImageOps.invert(img.convert("RGB")),
        }

        if filter_name not in filter_map:
            logger.error(f"不支持的滤镜: {filter_name}，可用: {list(filter_map.keys())}")
            return

        processed = filter_map[filter_name](pil_image)
        new_data = self._pil_to_bytes(processed, pil_image.format or "PNG")
        old_data = item.image_data

        # 滤镜通常不改变原始尺寸，但 grayscale 可能改变模式
        cmd1 = ChangePropertyCommand(item, "image_data", old_data, new_data)
        # 尺寸可能不变，但为安全也记录一下
        old_size = item.original_size
        new_size = (processed.width, processed.height)
        cmd2 = ChangePropertyCommand(item, "original_size", old_size, new_size)
        composite = CompositeCommand([cmd1, cmd2], description=f"应用滤镜 {filter_name}")
        self.history.execute(composite)
        logger.info(f"对图片应用滤镜: {filter_name}")

    # ------------------------------------------------------------------
    # 旋转图片内容（实际旋转像素并替换数据）
    # ------------------------------------------------------------------
    def rotate_image_content(self, item: ImageItem, angle: float, expand: bool = True) -> None:
        """
        旋转图片实际内容（替换像素数据）。

        Args:
            item: 目标图片项。
            angle: 顺时针旋转角度（度）。
            expand: 是否扩展图像尺寸以容纳整个旋转后的图像。
        """
        if not HAS_PIL:
            logger.error("需要 PIL 支持才能旋转图片内容。")
            return

        try:
            pil_image = self._get_pil_image(item.image_data)
        except Exception as e:
            logger.error(f"无法打开图片进行旋转: {e}")
            return

        rotated = pil_image.rotate(angle, expand=expand, resample=Image.BICUBIC)
        new_data = self._pil_to_bytes(rotated, pil_image.format or "PNG")
        old_data = item.image_data
        old_size = item.original_size
        new_size = (rotated.width, rotated.height)

        cmd1 = ChangePropertyCommand(item, "image_data", old_data, new_data)
        cmd2 = ChangePropertyCommand(item, "original_size", old_size, new_size)
        composite = CompositeCommand([cmd1, cmd2], description=f"旋转图片 {angle}°")
        self.history.execute(composite)
        logger.info(f"旋转图片内容 {angle}°，新尺寸 {new_size}")

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def get_image_items_on_page(self, page: Page) -> List[ImageItem]:
        """返回页面上所有的 ImageItem。"""
        return page.get_items_of_type(ImageItem)

    def find_image_at_point(self, page: Page, point: Point) -> Optional[ImageItem]:
        """返回位于指定点最上层的 ImageItem。"""
        item = page.find_item_at_point(point)
        if isinstance(item, ImageItem):
            return item
        return None

    # ------------------------------------------------------------------
    # 内部图像处理工具
    # ------------------------------------------------------------------
    @staticmethod
    def _get_image_size(image_data: Union[str, bytes]) -> Tuple[int, int]:
        """获取图片的原始尺寸（宽, 高）。"""
        if not HAS_PIL:
            logger.warning("PIL 不可用，无法获取图片尺寸，返回默认值")
            return (100, 100)
        try:
            if isinstance(image_data, str):
                with Image.open(image_data) as img:
                    return img.size
            elif isinstance(image_data, bytes):
                with Image.open(io.BytesIO(image_data)) as img:
                    return img.size
        except Exception as e:
            logger.error(f"获取图片尺寸失败: {e}")
            return (100, 100)

    @staticmethod
    def _get_pil_image(image_data: Union[str, bytes]) -> Image.Image:
        """将 image_data 转换为 PIL Image 对象。"""
        if isinstance(image_data, str):
            return Image.open(image_data).copy()
        elif isinstance(image_data, bytes):
            return Image.open(io.BytesIO(image_data)).copy()
        else:
            raise TypeError("不支持的 image_data 类型")

    @staticmethod
    def _pil_to_bytes(pil_image: Image.Image, fmt: str = "PNG") -> bytes:
        """将 PIL Image 转换为字节流。"""
        buf = io.BytesIO()
        pil_image.save(buf, format=fmt)
        return buf.getvalue()