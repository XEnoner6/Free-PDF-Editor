"""
打印任务管理：管理打印参数、页面范围、副本数、预览数据获取。
不直接执行打印操作，而是提供必要的配置和数据接口供 UI 层调用。
"""

import logging
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple, Union

from ..core.document import Document

logger = logging.getLogger(__name__)


@dataclass
class PrintSettings:
    """打印参数配置。"""
    copies: int = 1                         # 份数
    page_range: Optional[Tuple[int, int]] = None  # 页面范围 (start, end)，从 1 开始
    all_pages: bool = True                  # 是否打印所有页面
    duplex: bool = False                    # 双面打印（长边翻转）
    color_mode: str = "color"               # "color" 或 "grayscale"
    paper_size: str = "A4"                  # 纸张尺寸名称
    orientation: str = "portrait"           # "portrait" 或 "landscape"
    scale_to_fit: bool = True               # 是否缩放以适合纸张
    page_margin: float = 10.0               # 边距（毫米）
    reverse_order: bool = False             # 逆序打印


class PrintHandler:
    """
    封装打印任务所需的配置与数据准备。

    Args:
        document: 要打印的文档。
        settings: 打印参数，默认使用 PrintSettings()。
    """

    def __init__(self, document: Document, settings: Optional[PrintSettings] = None):
        self.document = document
        self.settings = settings or PrintSettings()

    # ------------------------------------------------------------------
    # 获取待打印的页面索引列表
    # ------------------------------------------------------------------
    def get_page_indices(self) -> List[int]:
        """
        根据设置返回需要打印的页面索引（从 0 开始）。

        Returns:
            整数列表，表示待打印页面的顺序索引。
        """
        total = len(self.document.pages)
        if self.settings.all_pages or self.settings.page_range is None:
            indices = list(range(total))
        else:
            start, end = self.settings.page_range
            start = max(1, start) - 1
            end = min(total, end)
            indices = list(range(start, end))

        if self.settings.reverse_order:
            indices.reverse()
        return indices

    # ------------------------------------------------------------------
    # 生成预览数据（由 UI 提供渲染函数）
    # ------------------------------------------------------------------
    def generate_preview_images(
        self,
        render_func: Callable[[int, float], object],
        zoom: float = 1.0,
    ) -> List[object]:
        """
        为所有待打印页面生成预览图像。

        Args:
            render_func: 渲染回调，接受 (page_index, zoom) 并返回图像对象（如 QImage）。
            zoom: 预览缩放系数。

        Returns:
            图像对象列表，顺序与打印顺序一致。
        """
        indices = self.get_page_indices()
        images = []
        for idx in indices:
            try:
                img = render_func(idx, zoom)
                images.append(img)
            except Exception as e:
                logger.error("渲染页面 %d 预览失败: %s", idx, e)
                images.append(None)  # 占位
        return images

    # ------------------------------------------------------------------
    # 设置管理
    # ------------------------------------------------------------------
    def set_page_range(self, start: int, end: int) -> None:
        """设置打印页面范围（页码从 1 开始）。"""
        self.settings.page_range = (start, end)
        self.settings.all_pages = False

    def set_all_pages(self) -> None:
        self.settings.all_pages = True
        self.settings.page_range = None

    def set_copies(self, copies: int) -> None:
        if copies < 1:
            raise ValueError("份数必须至少为 1")
        self.settings.copies = copies

    def set_duplex(self, duplex: bool) -> None:
        self.settings.duplex = duplex

    def set_color_mode(self, mode: str) -> None:
        if mode not in ("color", "grayscale"):
            raise ValueError("color_mode 必须为 'color' 或 'grayscale'")
        self.settings.color_mode = mode

    def set_paper_size(self, size: str) -> None:
        self.settings.paper_size = size

    def set_orientation(self, orientation: str) -> None:
        if orientation not in ("portrait", "landscape"):
            raise ValueError("orientation 必须为 'portrait' 或 'landscape'")
        self.settings.orientation = orientation