"""
图像输入/输出工具：图片解码、格式转换、尺寸获取与基本压缩。
依赖 Pillow；若未安装，功能将降级或抛出明确错误。
"""

import io
import logging
from typing import Optional, Tuple, Union

logger = logging.getLogger(__name__)

try:
    from PIL import Image, ImageOps
    HAS_PIL = True
except ImportError:
    HAS_PIL = False
    logger.warning("Pillow 未安装，图像处理功能将不可用。")

# 支持的输出格式
SUPPORTED_FORMATS = {"PNG", "JPEG", "TIFF", "BMP", "GIF"}


def get_image_size(image_data: Union[str, bytes]) -> Tuple[int, int]:
    """
    获取图片的原始尺寸（宽度, 高度），单位像素。

    Args:
        image_data: 图片文件路径或字节流。

    Returns:
        (width, height) 元组；如果读取失败返回 (0, 0)。
    """
    if not HAS_PIL:
        logger.error("需要 Pillow 才能获取图片尺寸")
        return 0, 0
    try:
        if isinstance(image_data, str):
            with Image.open(image_data) as img:
                return img.size
        elif isinstance(image_data, bytes):
            with Image.open(io.BytesIO(image_data)) as img:
                return img.size
        else:
            raise TypeError("image_data 必须是 str 或 bytes")
    except Exception as e:
        logger.error("获取图片尺寸失败: %s", e)
        return 0, 0


def convert_image(
    image_data: Union[str, bytes],
    target_format: str = "PNG",
    quality: int = 95,
    max_size: Optional[Tuple[int, int]] = None,
    keep_aspect_ratio: bool = True,
) -> bytes:
    """
    将图片转换为指定格式的字节流。

    Args:
        image_data: 源图片（路径或字节）。
        target_format: 目标格式，如 'PNG', 'JPEG', 'TIFF'。
        quality: JPEG 输出质量 (1-100)。
        max_size: 最大尺寸 (宽, 高)，若提供则等比缩放至该范围内。
        keep_aspect_ratio: 缩放时是否保持宽高比。

    Returns:
        转换后的图片字节流。
    """
    if not HAS_PIL:
        raise RuntimeError("需要 Pillow 才能执行图像转换")
    target_format = target_format.upper()
    if target_format not in SUPPORTED_FORMATS:
        raise ValueError(f"不支持的输出格式: {target_format}，可选: {SUPPORTED_FORMATS}")

    try:
        img = _load_image(image_data)
        # 缩放处理
        if max_size is not None:
            img.thumbnail(max_size, Image.Resampling.LANCZOS if keep_aspect_ratio else Image.Resampling.NEAREST)
        # 转换模式以确保兼容性（JPEG 不支持 RGBA）
        if target_format == "JPEG" and img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        save_kwargs = {"format": target_format}
        if target_format == "JPEG":
            save_kwargs["quality"] = quality
        elif target_format == "PNG":
            save_kwargs["compress_level"] = 6
        img.save(buf, **save_kwargs)
        return buf.getvalue()
    except Exception as e:
        logger.error("图像转换失败: %s", e)
        raise


def compress_image(
    image_data: Union[str, bytes],
    target_format: str = "JPEG",
    quality: int = 85,
    max_size: Optional[Tuple[int, int]] = None,
) -> bytes:
    """
    压缩图片，返回字节流。JPEG 格式可获得较小体积，PNG 可保留透明度。

    Args:
        image_data: 源图片。
        target_format: 压缩后格式。
        quality: 质量（仅对 JPEG 有效）。
        max_size: 缩放限制。

    Returns:
        压缩后的图片字节流。
    """
    return convert_image(image_data, target_format, quality, max_size)


def get_image_format(image_data: Union[str, bytes]) -> Optional[str]:
    """获取图片的格式名称（如 'PNG', 'JPEG'），失败返回 None。"""
    if not HAS_PIL:
        return None
    try:
        img = _load_image(image_data)
        fmt = img.format
        img.close()
        return fmt
    except Exception:
        return None


def is_lossy_format(image_data: Union[str, bytes]) -> bool:
    """判断图片格式是否为有损（JPEG）。"""
    fmt = get_image_format(image_data)
    return fmt == "JPEG"


def create_thumbnail(
    image_data: Union[str, bytes],
    size: Tuple[int, int] = (128, 128),
    fit: bool = True,
) -> bytes:
    """
    生成缩略图，返回 PNG 字节流。

    Args:
        image_data: 源图片。
        size: 缩略图最大尺寸。
        fit: 如果为 True，则等比例缩放并居中裁剪至目标尺寸；否则仅缩放至最大边。

    Returns:
        PNG 格式缩略图字节流。
    """
    if not HAS_PIL:
        raise RuntimeError("需要 Pillow 才能生成缩略图")
    img = _load_image(image_data)
    if fit:
        # 填充裁剪方式
        img = ImageOps.fit(img, size, Image.Resampling.LANCZOS)
    else:
        img.thumbnail(size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def rgba_to_rgb(image_data: Union[str, bytes]) -> bytes:
    """将 RGBA 图片转换为 RGB（白色背景），返回 PNG 字节流。"""
    if not HAS_PIL:
        raise RuntimeError("需要 Pillow")
    img = _load_image(image_data)
    if img.mode == "RGBA":
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[3])  # 使用 alpha 通道
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _load_image(image_data: Union[str, bytes]) -> Image.Image:
    """根据类型加载 PIL Image 对象（调用方需确保 HAS_PIL 为 True）。"""
    if isinstance(image_data, str):
        return Image.open(image_data)
    elif isinstance(image_data, bytes):
        return Image.open(io.BytesIO(image_data))
    else:
        raise TypeError("image_data 必须是文件路径 (str) 或字节流 (bytes)")