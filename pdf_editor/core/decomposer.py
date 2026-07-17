"""
PDF 元素分解器：将 PDF 页面中的每个字符和每张图片分离为独立可编辑元素。

支持两种分解模式：
- "chars" 模式：每个字符一个独立的 TextItem
- "words" 模式：每个词一个独立的 TextItem（默认）
"""

import logging
from typing import List, Optional

import fitz

from ..core.page import Page
from ..core.content_items import TextItem, ImageItem, ContentItem
from ..core.document import Document
from ..utils.geometry import Rect, Point
from ..io_utils.mupdf_utils import suppress_mupdf_errors

logger = logging.getLogger(__name__)


class PDFDecomposer:
    """将 PDF 页面内容分解为独立的最小粒度可编辑元素。"""

    @staticmethod
    def decompose_document(document: Document, mode: str = "words") -> int:
        """
        将整个文档的所有页面分解为独立元素。

        Args:
            document: 要分解的文档。
            mode: "chars" 或 "words"。

        Returns:
            分解后生成的总元素数量。
        """
        total_items = 0
        for page_idx, page in enumerate(document.pages):
            fitz_page = getattr(page, '_fitz_page', None)
            if fitz_page is None:
                logger.warning(f"页面 {page_idx} 没有 fitz 引用，跳过")
                continue
            count = PDFDecomposer.decompose_page(page, fitz_page, mode)
            total_items += count
            logger.debug(f"页面 {page_idx}: 分解为 {count} 个独立元素")

        document.modified = True
        logger.info(f"全文档分解完成，共 {total_items} 个独立元素")
        return total_items

    @staticmethod
    def decompose_page(page: Page, fitz_page: fitz.Page,
                       mode: str = "words") -> int:
        """
        将单个 fitz 页面分解为独立的 ContentItem 列表，
        替换 page.content_items。

        Args:
            page: 目标页面对象。
            fitz_page: PyMuPDF 页面引用。
            mode: "chars" 或 "words"。

        Returns:
            生成的元素数量。
        """
        items: List[ContentItem] = []

        with suppress_mupdf_errors():
            text_dict = fitz_page.get_text("dict")

            for block in text_dict.get("blocks", []):
                block_type = block.get("type", -1)

                if block_type == 0:  # 文本块
                    PDFDecomposer._decompose_text_block(
                        block, items, mode
                    )
                elif block_type == 1:  # 图像块
                    PDFDecomposer._decompose_image_block(
                        block, fitz_page, items
                    )

        page.content_items = items
        return len(items)

    @staticmethod
    def _decompose_text_block(block: dict, items: List[ContentItem],
                              mode: str) -> None:
        """分解文本块为字符级或词级元素。"""
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                font_name = span.get("font", "Arial")
                font_size = span.get("size", 12.0)
                color_rgb = span.get("color", 0)
                r = ((color_rgb >> 16) & 0xFF) / 255.0
                g = ((color_rgb >> 8) & 0xFF) / 255.0
                b = (color_rgb & 0xFF) / 255.0
                flags = span.get("flags", 0)
                bold = bool(flags & 262144) or "Bold" in font_name
                italic = bool(flags & 2) or "Italic" in font_name or "Oblique" in font_name

                if mode == "chars":
                    chars = span.get("chars", [])
                    if chars:
                        for ch in chars:
                            bbox = ch["bbox"]
                            items.append(TextItem(
                                text=ch["c"],
                                rect=Rect(bbox[0], bbox[1],
                                          (bbox[2] - bbox[0]) * 1.1,
                                          bbox[3] - bbox[1] + 2),
                                font_name=font_name,
                                font_size=font_size,
                                font_color=(r, g, b),
                                bold=bold,
                                italic=italic,
                            ))
                    else:
                        # 无字符级信息，使用整个 span
                        bbox = span.get("bbox", (0, 0, 100, 20))
                        items.append(TextItem(
                            text=span.get("text", ""),
                            rect=Rect(bbox[0], bbox[1],
                                      (bbox[2] - bbox[0]) * 1.1,
                                      bbox[3] - bbox[1] + 2),
                            font_name=font_name,
                            font_size=font_size,
                            font_color=(r, g, b),
                            bold=bold,
                            italic=italic,
                        ))
                else:  # words mode
                    text = span.get("text", "").strip()
                    if not text:
                        continue
                    bbox = span.get("bbox", (0, 0, 100, 20))
                    # 使用 fitz 精确度量宽度
                    try:
                        ffont = fitz.Font(fontname=font_name)
                        exact_w = ffont.text_length(text, fontsize=font_size)
                    except Exception:
                        exact_w = font_size * len(text) * 0.6
                    width = max(bbox[2] - bbox[0], exact_w) * 1.05 + 3
                    items.append(TextItem(
                        text=text,
                        rect=Rect(bbox[0], bbox[1],
                                  width, bbox[3] - bbox[1] + 2),
                        font_name=font_name,
                        font_size=font_size,
                        font_color=(r, g, b),
                        bold=bold,
                        italic=italic,
                    ))

    @staticmethod
    def _decompose_image_block(block: dict, fitz_page: fitz.Page,
                               items: List[ContentItem]) -> None:
        """分解图像块为独立的 ImageItem。"""
        # 图像块在 text_dict 中的 type=1
        # 尝试从页面提取实际图像
        try:
            image_list = fitz_page.get_images(full=True)
            for img_info in image_list:
                xref = img_info[0]
                rects = fitz_page.get_image_rects(xref)
                if not rects:
                    continue
                base_image = fitz_page.parent.extract_image(xref)
                if base_image is None:
                    continue
                image_bytes = base_image.get("image")
                orig_w = base_image.get("width", 100)
                orig_h = base_image.get("height", 100)

                for image_rect in rects:
                    items.append(ImageItem(
                        image_data=image_bytes,
                        rect=Rect(image_rect.x0, image_rect.y0,
                                  image_rect.x1 - image_rect.x0,
                                  image_rect.y1 - image_rect.y0),
                        original_size=(orig_w, orig_h),
                        keep_aspect_ratio=True,
                    ))
        except Exception as e:
            logger.debug(f"提取图像块失败: {e}")

    @staticmethod
    def decomposite_single_element(page: Page, element_index: int) -> bool:
        """
        将页面上的单个元素分解为其子元素。
        适用于选中一个 TextItem 后，将其按字符分解。

        Args:
            page: 目标页面。
            element_index: 要分解的元素在 page.content_items 中的索引。

        Returns:
            True 表示成功分解。
        """
        if element_index < 0 or element_index >= len(page.content_items):
            return False

        item = page.content_items[element_index]
        if not isinstance(item, TextItem):
            return False

        # 按字符分解
        chars = list(item.text)
        if len(chars) <= 1:
            return False  # 已是单字符，无需分解

        char_width = item.rect.width / max(len(chars), 1)
        new_items = []
        for i, ch in enumerate(chars):
            new_items.append(TextItem(
                text=ch,
                rect=Rect(item.rect.x + i * char_width, item.rect.y,
                          char_width, item.rect.height),
                font_name=item.font_name,
                font_size=item.font_size,
                font_color=item.font_color,
                bold=item.bold,
                italic=item.italic,
            ))

        # 替换原元素
        page.content_items[element_index:element_index + 1] = new_items
        return True
