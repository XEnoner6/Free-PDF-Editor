"""
导出引擎：将文档模型导出为 PDF 文件（全量重写模式）。
处理页面属性、内容流生成及资源嵌入。
"""

from __future__ import annotations
import io
import zlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Optional

import pikepdf
from pikepdf import Pdf, Page as PikePage, Dictionary, Name, Stream

from ..io_utils.pdf_writer import generate_content_stream

if TYPE_CHECKING:
    from .document import Document

logger = logging.getLogger(__name__)


class PDFExporter:
    """
    将文档模型转换为全新的 PDF 文件。
    适用于全量保存或另存为操作。
    """

    # 字体名称映射：显示名称 → PDF 标准 Type1 字体名
    _FONT_MAP_DISPLAY_TO_PDF = {
        "Arial": "Helvetica",
        "Helvetica": "Helvetica",
        "Times New Roman": "Times-Roman",
        "Times": "Times-Roman",
        "Courier New": "Courier",
        "Courier": "Courier",
        "SimSun": "Helvetica",
        "Microsoft YaHei": "Helvetica",
        "宋体": "Helvetica",
    }

    @staticmethod
    def _get_pdf_font_name(display_name: str, bold: bool = False, italic: bool = False) -> str:
        """将显示字体名 + 样式转换为 PDF 标准 Type1 字体名。"""
        base = PDFExporter._FONT_MAP_DISPLAY_TO_PDF.get(display_name, "Helvetica")
        if bold and italic:
            return f"{base}-BoldOblique" if base == "Helvetica" else f"{base}-BoldItalic"
        elif bold:
            return f"{base}-Bold"
        elif italic:
            return f"{base}-Oblique" if base == "Helvetica" else f"{base}-Italic"
        return base

    def __init__(self, document: Document):
        self.document = document
        self.pdf = Pdf.new()
        self._embedded_images: Dict[str, Stream] = {}
        self._image_counter = 0
        self._font_counter = 0

    def export(self, file_path: Path) -> None:
        logger.info(f"开始全量导出到 {file_path}")
        try:
            self._build_pdf()
            file_path.parent.mkdir(parents=True, exist_ok=True)
            self.pdf.save(str(file_path))
            logger.info("全量导出完成。")
        except Exception as e:
            logger.exception("全量导出失败")
            raise

    def _build_pdf(self) -> None:
        """遍历文档页面，构建 PDF 对象树。"""
        for page_index, page in enumerate(self.document.pages):
            self._create_pike_page(page, page_index)

    def _create_pike_page(self, page, page_index: int) -> PikePage:
        """根据 Page 模型创建对应的 pikepdf.Page 对象。"""
        media_box = page.media_box
        if media_box is None:
            media_box = (0, 0, 595.28, 841.89)

        w = media_box[2] - media_box[0]
        h = media_box[3] - media_box[1]
        pike_page = self.pdf.add_blank_page(page_size=(w, h))

        if page.crop_box:
            pike_page.CropBox = page.crop_box
        if page.rotation and page.rotation != 0:
            pike_page.Rotate = page.rotation

        # ── 第一步：构建资源映射（统一命名） ──
        # 为每个内容项分配一致的资源名称，同时嵌入图像
        resource_mapping, fonts_dict, xobjects_dict = self._build_resource_mapping(page)

        # ── 第二步：用统一的资源映射生成内容流 ──
        content_stream = generate_content_stream(
            page.content_items, media_box, resource_mapping=resource_mapping
        )
        pike_page.Contents = self.pdf.make_stream(content_stream)

        # ── 第三步：设置页面资源字典 ──
        if fonts_dict or xobjects_dict:
            resources = Dictionary()
            if fonts_dict:
                resources[Name("/Font")] = fonts_dict
            if xobjects_dict:
                resources[Name("/XObject")] = xobjects_dict
            pike_page.Resources = resources

        return pike_page

    def _build_resource_mapping(self, page):
        """
        为页面上的所有内容项分配资源名称，嵌入图像，返回:
          - resource_mapping: {id(item): {"font": "/F0", "image": "/Im0"}}
          - fonts: pikepdf.Dictionary of font resources
          - xobjects: pikepdf.Dictionary of image XObjects
        """
        resource_mapping: Dict[int, dict] = {}
        fonts = Dictionary()
        xobjects = Dictionary()
        font_idx = 0
        font_key_cache = {}

        for item in page.content_items:
            cls_name = item.__class__.__name__
            info = {}

            if cls_name == "TextItem":
                font_display = getattr(item, "font_name", "Helvetica") or "Helvetica"
                bold = getattr(item, "bold", False)
                italic = getattr(item, "italic", False)
                pdf_font = self._get_pdf_font_name(font_display, bold, italic)
                if pdf_font not in font_key_cache:
                    fkey = f"/F{font_idx}"
                    font_idx += 1
                    font_key_cache[pdf_font] = fkey
                    if Name(fkey) not in fonts:
                        fonts[Name(fkey)] = Dictionary(
                            Type=Name("/Font"),
                            Subtype=Name("/Type1"),
                            BaseFont=Name(f"/{pdf_font}"),
                        )
                info["font"] = font_key_cache[pdf_font]

            elif cls_name == "ImageItem":
                ikey = f"/Im{self._image_counter}"
                self._image_counter += 1
                if ikey not in self._embedded_images:
                    image_stream = self._embed_image(item)
                    if image_stream:
                        self._embedded_images[ikey] = image_stream
                        xobjects[Name(ikey)] = image_stream
                        info["image"] = ikey
                else:
                    if Name(ikey) not in xobjects:
                        xobjects[Name(ikey)] = self._embedded_images[ikey]
                    info["image"] = ikey

            elif cls_name == "FormulaItem":
                ikey = f"/Im{self._image_counter}"
                self._image_counter += 1
                if ikey not in self._embedded_images:
                    image_stream = self._embed_formula(item)
                    if image_stream:
                        self._embedded_images[ikey] = image_stream
                        xobjects[Name(ikey)] = image_stream
                        info["image"] = ikey
                else:
                    if Name(ikey) not in xobjects:
                        xobjects[Name(ikey)] = self._embedded_images[ikey]
                    info["image"] = ikey

            if info:
                resource_mapping[id(item)] = info

        return resource_mapping, fonts, xobjects

    def _embed_image(self, image_item) -> Optional[Stream]:
        """将 ImageItem 的图片数据嵌入 PDF，返回 XObject Stream。"""
        try:
            from PIL import Image as PILImage

            data = image_item.image_data
            if isinstance(data, str):
                with open(data, "rb") as f:
                    img_bytes = f.read()
            else:
                img_bytes = data

            pil_img = PILImage.open(io.BytesIO(img_bytes))
            width, height = pil_img.size
            mode = pil_img.mode

            if mode == "RGB":
                color_space = Name("/DeviceRGB")
                bits = 8
            elif mode == "RGBA":
                pil_img = pil_img.convert("RGB")
                buf = io.BytesIO()
                pil_img.save(buf, format="PNG")
                img_bytes = buf.getvalue()
                pil_img = PILImage.open(io.BytesIO(img_bytes))
                width, height = pil_img.size
                color_space = Name("/DeviceRGB")
                bits = 8
            elif mode == "L":
                color_space = Name("/DeviceGray")
                bits = 8
            else:
                pil_img = pil_img.convert("RGB")
                buf = io.BytesIO()
                pil_img.save(buf, format="PNG")
                img_bytes = buf.getvalue()
                pil_img = PILImage.open(io.BytesIO(img_bytes))
                width, height = pil_img.size
                color_space = Name("/DeviceRGB")
                bits = 8

            raw_rgb = pil_img.tobytes("raw", "RGB")
            compressed = zlib.compress(raw_rgb)

            stream = Stream(self.pdf, compressed)
            # pikepdf 10.x: Stream 对象通过 stream_dict 属性设置字典条目
            stream.stream_dict.update({
                Name("/Type"): Name("/XObject"),
                Name("/Subtype"): Name("/Image"),
                Name("/Width"): width,
                Name("/Height"): height,
                Name("/ColorSpace"): color_space,
                Name("/BitsPerComponent"): bits,
                Name("/Filter"): Name("/FlateDecode"),
            })
            return stream
        except Exception as e:
            logger.error(f"嵌入图像失败: {e}")
            return None

    def _embed_formula(self, formula_item) -> Optional[Stream]:
        """将 FormulaItem 的渲染数据嵌入 PDF，返回 XObject Stream。"""
        try:
            data = getattr(formula_item, "rendered_data", None)
            if data is None:
                return None
            if isinstance(data, str):
                with open(data, "rb") as f:
                    raw = f.read()
            else:
                raw = data
            compressed = zlib.compress(raw)
            stream = Stream(self.pdf, compressed)
            stream.stream_dict.update({
                Name("/Type"): Name("/XObject"),
                Name("/Subtype"): Name("/Image"),
                Name("/Width"): getattr(formula_item, 'rect', None) and int(formula_item.rect.width) or 100,
                Name("/Height"): getattr(formula_item, 'rect', None) and int(formula_item.rect.height) or 30,
                Name("/ColorSpace"): Name("/DeviceRGB"),
                Name("/BitsPerComponent"): 8,
                Name("/Filter"): Name("/FlateDecode"),
            })
            return stream
        except Exception as e:
            logger.error(f"嵌入公式图像失败: {e}")
            return None
