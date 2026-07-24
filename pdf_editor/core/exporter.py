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

    import unicodedata, re

    @staticmethod
    def _is_cjk_text(text: str) -> bool:
        """检测文本是否包含 CJK 字符（中日韩统一表意文字）。"""
        for ch in text:
            cp = ord(ch)
            if (0x4E00 <= cp <= 0x9FFF or   # CJK Unified
                0x3400 <= cp <= 0x4DBF or   # CJK Ext-A
                0x20000 <= cp <= 0x2A6DF or # CJK Ext-B
                0xF900 <= cp <= 0xFAFF or   # CJK Compat
                0x3040 <= cp <= 0x309F or   # Hiragana
                0x30A0 <= cp <= 0x30FF or   # Katakana
                0xAC00 <= cp <= 0xD7AF):    # Hangul
                return True
        return False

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
        # 保存原始 PDF 引用，用于复制字体资源
        self._source_pdf = document.pdf if document.pdf and len(document.pdf.pages) > 0 else None
        # 缓存已复制的字体：{original_font_name: new_font_key}
        self._copied_fonts: Dict[str, Stream] = {}

    def _try_copy_original_font(self, item, page, fonts) -> Optional[str]:
        """尝试从原始 PDF 复制 CJK 字体。成功返回字体键名，失败返回 None。"""
        if self._source_pdf is None:
            return None
        try:
            # 查找该页面在原始 PDF 中的索引
            page_idx = None
            for i, p in enumerate(self.document.pages):
                if p is page:
                    page_idx = i
                    break
            if page_idx is None or page_idx >= len(self._source_pdf.pages):
                return None

            src_page = self._source_pdf.pages[page_idx]
            if Name("/Resources") not in src_page:
                return None
            src_res = src_page.Resources
            if Name("/Font") not in src_res:
                return None
            src_fonts = src_res.Font

            # 获取 item 中存储的原始字体名
            orig_font_key = getattr(item, 'font_name', '')
            if not orig_font_key or orig_font_key in ('Helvetica', 'Arial', 'Times New Roman'):
                return None

            # 查找匹配的字体（通常以 CIDFont+ 或类似前缀开头）
            matched_key = None
            for k in src_fonts:
                font_obj = src_fonts[k]
                base = font_obj.get(Name("/BaseFont"), "")
                base_str = str(base).lstrip("/")
                # 匹配：原始字体名可能包含在 BaseFont 中
                if orig_font_key.lower() in base_str.lower() or base_str.lower() in orig_font_key.lower():
                    matched_key = k
                    break

            if matched_key is None:
                # 回退：取第一个 CID 字体
                for k in src_fonts:
                    font_obj = src_fonts[k]
                    if font_obj.get(Name("/Subtype")) == Name("/Type0"):
                        matched_key = k
                        break

            if matched_key is None:
                return None

            cache_key = f"copied:{str(matched_key)}"
            if cache_key in self._copied_fonts:
                return self._copied_fonts[cache_key]

            # 复制字体对象到新 PDF
            font_obj = src_fonts[matched_key]
            copied = self.pdf.copy_foreign(font_obj)
            
            # 修复 CIDToGIDMap：原字体可能使用非 Unicode 字形索引，
            # 需要用 fontTools 从嵌入字体中提取 Unicode cmap 并构建正确的映射
            self._fix_cid_to_gid_map(copied)
            
            fkey = f"/FCJK{self._font_counter}"
            self._font_counter += 1
            fonts[Name(fkey)] = copied
            self._copied_fonts[cache_key] = fkey
            logger.debug(f"已复制原始字体 {matched_key} → {fkey}")
            return fkey
        except Exception as e:
            logger.debug(f"复制原始字体失败: {e}")
            return None

    def _fix_cid_to_gid_map(self, font_obj) -> None:
        """修复 CID 字体的 CIDToGIDMap，确保 Identity-H 编码能正确映射字形。
        从嵌入的 TrueType 字体文件中提取 Unicode cmap 并构建正确的映射数组。"""
        try:
            from fontTools.ttLib import TTFont
            import io, struct

            descendant_fonts = font_obj.get(Name("/DescendantFonts"))
            if not descendant_fonts or len(descendant_fonts) == 0:
                return
            desc = descendant_fonts[0]
            fd = desc.get(Name("/FontDescriptor"))
            if fd is None:
                return
            font_file = fd.get(Name("/FontFile2"))
            if font_file is None:
                return

            font_data = font_file.read_bytes()
            tt = TTFont(io.BytesIO(font_data))
            cmap = tt.getBestCmap()
            if not cmap:
                tt.close()
                return

            max_cid = max(cmap.keys()) if cmap else 0
            if max_cid > 0xFFFF:
                tt.close()
                return

            map_data = bytearray((max_cid + 1) * 2)
            for cp in range(max_cid + 1):
                gid = cmap.get(cp, 0)
                struct.pack_into('>H', map_data, cp * 2, gid)

            cid_map_stream = pikepdf.Stream(self.pdf, bytes(map_data))
            desc[Name("/CIDToGIDMap")] = cid_map_stream
            tt.close()
            logger.debug(f"已修复 CIDToGIDMap: max_cid={max_cid}")
        except Exception as e:
            logger.debug(f"修复 CIDToGIDMap 失败: {e}")

    def _embed_cjk_font(self, page) -> Optional[Dictionary]:
        """嵌入子集化的系统 CJK 字体（SimHei），返回 CID Type0 字体字典。"""
        try:
            from fontTools.ttLib import TTFont
            from fontTools.subset import Subsetter
            import io, os as _os

            from .content_items import TextItem
            chars = set()
            for item in page.content_items:
                if isinstance(item, TextItem) and self._is_cjk_text(item.text):
                    chars.update(item.text)
            if not chars:
                return None

            font_path = "C:/Windows/Fonts/simhei.ttf"
            if not _os.path.exists(font_path):
                return None

            tt = TTFont(font_path)
            subsetter = Subsetter()
            subsetter.populate(unicodes=[ord(c) for c in chars])
            subsetter.subset(tt)

            buf = io.BytesIO()
            tt.save(buf)
            font_bytes = buf.getvalue()
            tt.close()

            cid_font = Dictionary()
            cid_font[Name("/Type")] = Name("/Font")
            cid_font[Name("/Subtype")] = Name("/Type0")
            cid_font[Name("/BaseFont")] = Name("/SimHei")
            cid_font[Name("/Encoding")] = Name("/Identity-H")
            descendant = Dictionary()
            descendant[Name("/Type")] = Name("/Font")
            descendant[Name("/Subtype")] = Name("/CIDFontType2")
            descendant[Name("/BaseFont")] = Name("/SimHei")
            cid_info = Dictionary()
            cid_info[Name("/Registry")] = pikepdf.String("Adobe")
            cid_info[Name("/Ordering")] = pikepdf.String("Identity")
            cid_info[Name("/Supplement")] = 0
            descendant[Name("/CIDSystemInfo")] = cid_info
            descendant[Name("/DW")] = 1000
            cid_font[Name("/DescendantFonts")] = pikepdf.Array([descendant])
            fd = Dictionary()
            fd[Name("/Type")] = Name("/FontDescriptor")
            fd[Name("/FontName")] = Name("/SimHei")
            fd[Name("/Flags")] = 4
            fd[Name("/FontBBox")] = pikepdf.Array([-500, -200, 1500, 1000])
            fd[Name("/StemV")] = 80
            fd[Name("/ItalicAngle")] = 0
            fd[Name("/Ascent")] = 880
            fd[Name("/Descent")] = -120
            font_stream = pikepdf.Stream(self.pdf, font_bytes)
            font_stream.stream_dict[Name("/Length1")] = len(font_bytes)
            fd[Name("/FontFile2")] = font_stream
            descendant[Name("/FontDescriptor")] = fd

            logger.debug(f"已嵌入 CJK 子集字体: {len(chars)} 字符, {len(font_bytes)} 字节")
            return cid_font
        except Exception as e:
            logger.debug(f"嵌入 CJK 字体失败: {e}")
            return None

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
                text = getattr(item, "text", "")
                is_cjk = self._is_cjk_text(text) or self._is_cjk_text(font_display)

                if is_cjk:
                    # ── CJK 文本：嵌入子集系统字体（最可靠）──
                    cjk_key = "CJK:embedded"
                    if cjk_key not in font_key_cache:
                        fkey = f"/F{font_idx}"
                        font_idx += 1
                        font_key_cache[cjk_key] = fkey
                        cid_font = self._embed_cjk_font(page)
                        if cid_font is None:
                            # 回退：标准 CID Type0（Acrobat 可用）
                            cjk_base = "STSong-Light"
                            cid_font = Dictionary()
                            cid_font[Name("/Type")] = Name("/Font")
                            cid_font[Name("/Subtype")] = Name("/Type0")
                            cid_font[Name("/BaseFont")] = Name(f"/{cjk_base}")
                            cid_font[Name("/Encoding")] = Name("/Identity-H")
                            descendant = Dictionary()
                            descendant[Name("/Type")] = Name("/Font")
                            descendant[Name("/Subtype")] = Name("/CIDFontType2")
                            descendant[Name("/BaseFont")] = Name(f"/{cjk_base}")
                            cid_info = Dictionary()
                            cid_info[Name("/Registry")] = pikepdf.String("Adobe")
                            cid_info[Name("/Ordering")] = pikepdf.String("GB1")
                            cid_info[Name("/Supplement")] = 0
                            descendant[Name("/CIDSystemInfo")] = cid_info
                            descendant[Name("/DW")] = 1000
                            cid_font[Name("/DescendantFonts")] = pikepdf.Array([descendant])
                            fd = Dictionary()
                            fd[Name("/Type")] = Name("/FontDescriptor")
                            fd[Name("/FontName")] = Name(f"/{cjk_base}")
                            fd[Name("/Flags")] = 4
                            fd[Name("/FontBBox")] = pikepdf.Array([-500, -200, 1500, 1000])
                            fd[Name("/StemV")] = 80
                            fd[Name("/ItalicAngle")] = 0
                            fd[Name("/Ascent")] = 880
                            fd[Name("/Descent")] = -120
                            descendant[Name("/FontDescriptor")] = fd
                        fonts[Name(fkey)] = cid_font
                    info["font"] = font_key_cache[cjk_key]
                    info["is_cid"] = True
                else:
                    # ── 拉丁文本：使用 Type1 字体 ──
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
                    info["is_cid"] = False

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
