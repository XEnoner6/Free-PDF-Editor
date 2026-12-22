"""
公式编辑器：负责数学公式（LaTeX）的添加、编辑与渲染管理。
通过命令模式记录所有修改到 CommandHistory，支持撤销 / 重做。
"""

from __future__ import annotations
import logging
from typing import Optional, Tuple, Union

from .content_items import FormulaItem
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

# 延迟导入渲染器，避免循环依赖
from ..rendering.formula_editor import FormulaRenderer

logger = logging.getLogger(__name__)


class FormulaEditor:
    """
    封装所有与公式编辑相关的核心逻辑。

    公式采用 LaTeX 源码表示，由 FormulaRenderer 负责渲染为矢量图形数据。
    添加、修改公式属性均通过命令历史实现可撤销。
    """

    def __init__(self, document, history: CommandHistory):
        """
        Args:
            document: pdf_editor.core.document.Document 实例。
            history: CommandHistory 实例，用于记录和执行命令。
        """
        self.document = document
        self.history = history
        self.renderer = FormulaRenderer()  # 渲染引擎实例

    # ------------------------------------------------------------------
    # 添加与删除公式
    # ------------------------------------------------------------------
    def add_formula(
        self,
        page: Page,
        latex_source: str,
        position: Point,
        font_size: float = 14.0,
        color: Tuple[float, float, float] = (0, 0, 0),
    ) -> Optional[FormulaItem]:
        """
        在页面指定位置添加一个公式（通过命令）。

        公式先进行渲染以获取自然尺寸，然后创建 FormulaItem 并添加到页面。
        若渲染失败，则不会添加，返回 None。

        Args:
            page: 目标页面。
            latex_source: LaTeX 源码。
            position: 公式左上角放置位置（页面坐标）。
            font_size: 字体大小（用于渲染）。
            color: RGB 颜色元组 (0~1)。

        Returns:
            创建的 FormulaItem，或 None（渲染失败时）。
        """
        # 先渲染获取尺寸和数据
        rendered_data, width, height = self._render(latex_source, font_size, color)
        if rendered_data is None:
            logger.error("公式渲染失败，无法添加。")
            return None

        rect = Rect(position.x, position.y, width, height)
        new_item = FormulaItem(
            latex_source=latex_source,
            rect=rect,
            font_size=font_size,
            color=color,
        )
        new_item.rendered_data = rendered_data

        cmd = AddContentCommand(page, new_item)
        self.history.execute(cmd)
        logger.info(f"添加公式: '{latex_source[:30]}...' 位置 {position}")
        return new_item

    def delete_formula(self, page: Page, item: FormulaItem) -> None:
        """从页面删除一个公式。"""
        cmd = DeleteContentCommand(page, item)
        self.history.execute(cmd)
        logger.info(f"删除公式: {item}")

    # ------------------------------------------------------------------
    # 修改公式源码（触发重新渲染）
    # ------------------------------------------------------------------
    def set_latex_source(self, item: FormulaItem, new_source: str) -> None:
        """
        修改公式的 LaTeX 源码，并重新渲染。
        渲染成功后更新 rendered_data 和包围盒尺寸；失败则保持原样。

        Args:
            item: 目标 FormulaItem。
            new_source: 新的 LaTeX 源码。
        """
        if new_source == item.latex_source:
            return

        # 尝试渲染新的源码
        rendered_data, width, height = self._render(new_source, item.font_size, item.color)
        if rendered_data is None:
            logger.warning(f"渲染新公式失败，源码保持不变: {new_source}")
            return

        old_source = item.latex_source
        old_data = item.rendered_data
        old_rect = item.rect

        # 新的 rect，保持左上角不变，尺寸更新为渲染后的尺寸
        new_rect = Rect(item.rect.x, item.rect.y, width, height)

        cmd1 = ChangePropertyCommand(item, "latex_source", old_source, new_source)
        cmd2 = ChangePropertyCommand(item, "rendered_data", old_data, rendered_data)
        cmd3 = ChangePropertyCommand(item, "rect", old_rect, new_rect)
        composite = CompositeCommand([cmd1, cmd2, cmd3], description="修改公式源码")
        self.history.execute(composite)
        logger.debug(f"修改公式源码: '{old_source[:20]}...' -> '{new_source[:20]}...'")

    # ------------------------------------------------------------------
    # 修改渲染样式（字体大小、颜色）– 会触发重新渲染
    # ------------------------------------------------------------------
    def set_font_size(self, item: FormulaItem, font_size: float) -> None:
        """修改公式渲染字号，并重新渲染。"""
        if font_size == item.font_size:
            return

        rendered_data, width, height = self._render(item.latex_source, font_size, item.color)
        if rendered_data is None:
            logger.warning("重新渲染失败，字号保持不变。")
            return

        old_size = item.font_size
        old_data = item.rendered_data
        old_rect = item.rect
        new_rect = Rect(item.rect.x, item.rect.y, width, height)

        cmd1 = ChangePropertyCommand(item, "font_size", old_size, font_size)
        cmd2 = ChangePropertyCommand(item, "rendered_data", old_data, rendered_data)
        cmd3 = ChangePropertyCommand(item, "rect", old_rect, new_rect)
        composite = CompositeCommand([cmd1, cmd2, cmd3], description="修改公式字号")
        self.history.execute(composite)

    def set_color(self, item: FormulaItem, color: Tuple[float, float, float]) -> None:
        """修改公式颜色，并重新渲染。"""
        if color == item.color:
            return

        rendered_data, width, height = self._render(item.latex_source, item.font_size, color)
        if rendered_data is None:
            logger.warning("重新渲染失败，颜色保持不变。")
            return

        old_color = item.color
        old_data = item.rendered_data
        old_rect = item.rect
        new_rect = Rect(item.rect.x, item.rect.y, width, height)

        cmd1 = ChangePropertyCommand(item, "color", old_color, color)
        cmd2 = ChangePropertyCommand(item, "rendered_data", old_data, rendered_data)
        cmd3 = ChangePropertyCommand(item, "rect", old_rect, new_rect)
        composite = CompositeCommand([cmd1, cmd2, cmd3], description="修改公式颜色")
        self.history.execute(composite)

    # ------------------------------------------------------------------
    # 强制重新渲染（例如渲染引擎配置更改后）
    # ------------------------------------------------------------------
    def refresh_render(self, item: FormulaItem) -> None:
        """强制重新渲染当前公式，并更新 rendered_data 和包围盒。"""
        # 不能重用 set_latex_source：源码没变时它直接返回，根本不会重新渲染
        rendered_data, width, height = self._render(item.latex_source, item.font_size, item.color)
        if rendered_data is None:
            logger.warning("重新渲染失败，公式保持原样。")
            return

        old_data = item.rendered_data
        old_rect = item.rect
        new_rect = Rect(item.rect.x, item.rect.y, width, height)
        if rendered_data == old_data and new_rect == old_rect:
            return  # 渲染结果和原来一样，不必记入历史

        cmd1 = ChangePropertyCommand(item, "rendered_data", old_data, rendered_data)
        cmd2 = ChangePropertyCommand(item, "rect", old_rect, new_rect)
        composite = CompositeCommand([cmd1, cmd2], description="重新渲染公式")
        self.history.execute(composite)

    # ------------------------------------------------------------------
    # 移动和调整大小（通用方法，直接委托给相应命令）
    # ------------------------------------------------------------------
    def move_formula(self, item: FormulaItem, delta: Point) -> None:
        """相对移动公式位置。"""
        from .operators import MoveContentCommand
        cmd = MoveContentCommand(item, delta)
        self.history.execute(cmd)

    def resize_formula(self, item: FormulaItem, new_size: Tuple[float, float],
                       anchor: str = "top-left") -> None:
        """调整公式显示区域大小（可能会拉伸渲染内容，通常建议通过修改字号调整）。"""
        from .operators import ResizeContentCommand
        cmd = ResizeContentCommand(item, new_size, anchor)
        self.history.execute(cmd)

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def get_formula_items_on_page(self, page: Page) -> list:
        """返回页面上所有的 FormulaItem。"""
        return page.get_items_of_type(FormulaItem)

    def find_formula_at_point(self, page: Page, point: Point) -> Optional[FormulaItem]:
        """返回位于指定点最上层的 FormulaItem。"""
        item = page.find_item_at_point(point)
        if isinstance(item, FormulaItem):
            return item
        return None

    # ------------------------------------------------------------------
    # 内部渲染封装
    # ------------------------------------------------------------------
    def _render(self, latex_source: str, font_size: float,
                color: Tuple[float, float, float]) -> Tuple[Optional[Union[str, bytes]], float, float]:
        """
        调用 FormulaRenderer 渲染公式，返回 (rendered_data, width, height)。
        若渲染失败，返回 (None, 0, 0)。
        """
        try:
            # 假设 renderer.render 返回一个字典或元组
            result = self.renderer.render(latex_source, font_size, color)
            if result is None:
                return None, 0, 0
            data = result.get("data")
            width = result.get("width", 100)
            height = result.get("height", 30)
            return data, width, height
        except Exception as e:
            logger.exception(f"公式渲染异常: {e}")
            return None, 0, 0