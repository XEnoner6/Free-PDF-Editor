"""
单页模型：管理页面内的内容对象、页面属性（旋转、裁剪框等），
并提供与底层 pikepdf 页面同步的方法。
"""

from __future__ import annotations
import copy
import logging
from typing import List, Optional, Tuple

from .content_items import ContentItem

logger = logging.getLogger(__name__)


class Page:
    """
    表示一个 PDF 页面，包含该页上的所有可编辑内容项。

    属性:
        content_items (List[ContentItem]): 页面上的内容项列表（按 Z 序从底到顶）。
        rotation (int): 页面旋转角度，取值 0, 90, 180, 270。
        crop_box (Optional[Tuple[float, float, float, float]]): 裁剪框，格式为 (x0, y0, x1, y1)，单位 points。
        media_box (Optional[Tuple[float, float, float, float]]): 媒体框。
        original_page (Optional[any]): 保存原始 pikepdf 页面的引用，用于增量保存时未修改对象的复用。
    """

    def __init__(self, content_items: Optional[List[ContentItem]] = None):
        # 从文件打开的页面先不解析内容（打开几百页的文件也很快），
        # 第一次用到 content_items 时才由 _items_loader 解析出来
        self._items_loader = None
        self._content_items: List[ContentItem] = content_items if content_items else []
        self.rotation: int = 0
        self.crop_box: Optional[Tuple[float, float, float, float]] = None
        self.media_box: Optional[Tuple[float, float, float, float]] = None
        # 编辑器里设置的裁剪框（页面坐标，与内容项相同；None 表示不裁剪），保存时写成 CropBox
        self.view_crop: Optional[Tuple[float, float, float, float]] = None
        # 用于增量保存：保留原始页面对象，以便在 apply_to_pikepdf 中只修改内容流而不重建整个页面
        self._original_pike_page: Optional["pikepdf.Page"] = None  # type: ignore
        # 原 PDF 中对应的 fitz 页面（新建页面为 None），以及解析时得到的原始内容项
        self._fitz_page = None
        self._original_items: List[ContentItem] = []

    # ------------------------------------------------------------------
    # 按需解析
    # ------------------------------------------------------------------
    @property
    def content_items(self) -> List[ContentItem]:
        loader = self._items_loader
        if loader is not None:
            self._items_loader = None   # 先清掉：解析过程中再访问 content_items 不会重复进来
            try:
                loader(self)
            except Exception:
                logger.exception("解析页面内容失败")
        return self._content_items

    @content_items.setter
    def content_items(self, items: List[ContentItem]) -> None:
        if self._items_loader is not None:
            # 整体替换前先解析：记下原始内容，被替换掉的原内容保存时才会从页面上抹掉
            self.content_items
        self._content_items = items

    @property
    def items_loaded(self) -> bool:
        """内容是否已经解析（没解析的页面一定没有被编辑过）。"""
        return self._items_loader is None

    def loaded_items(self) -> List[ContentItem]:
        """已经解析出的内容项；页面还没解析时返回空列表，不会为此去解析。"""
        return self._content_items if self._items_loader is None else []

    def set_items_loader(self, loader) -> None:
        """内容等第一次用到时再由 loader(page) 解析（loader 往 page 里添加内容项）。"""
        self._content_items = []
        self._items_loader = loader

    # ------------------------------------------------------------------
    # 工厂方法：从 pikepdf 页面创建 Page 实例
    # ------------------------------------------------------------------
    @classmethod
    def from_pikepdf(cls, pike_page: "pikepdf.Page") -> "Page":
        """
        解析 pikepdf 页面对象，提取页面属性与内容项，返回 Page 实例。
        解析逻辑委托给 io_utils.pdf_reader，避免本模块直接处理底层内容流。

        Args:
            pike_page: pikepdf.Page 对象。

        Returns:
            填充好内容项的 Page 实例。
        """
        from ..io_utils.pdf_reader import parse_page_content
        page = parse_page_content(pike_page)  # 该函数应返回 Page 对象
        # 保留原始页面引用，用于增量保存
        page._original_pike_page = pike_page
        return page

    # ------------------------------------------------------------------
    # 内容项管理
    # ------------------------------------------------------------------
    def add_item(self, item: ContentItem, index: Optional[int] = None) -> None:
        """
        向页面添加内容项。

        Args:
            item: 要添加的内容项。
            index: 插入位置（0 为最底层，None 表示最顶层）。
        """
        if index is None:
            self.content_items.append(item)
        else:
            self.content_items.insert(index, item)
        logger.debug(f"添加内容项 {item.__class__.__name__} (id={id(item)}) 到页面，当前共 {len(self.content_items)} 项")

    def remove_item(self, item: ContentItem) -> None:
        """移除指定的内容项。如果该项不在页面中，无操作。"""
        if item in self.content_items:
            self.content_items.remove(item)
            logger.debug(f"移除内容项 (id={id(item)})，剩余 {len(self.content_items)} 项")

    def get_item_at(self, index: int) -> ContentItem:
        """获取指定索引的内容项。"""
        return self.content_items[index]

    def get_items_of_type(self, item_type) -> List[ContentItem]:
        """返回页面中所有指定类型的内容项。"""
        return [item for item in self.content_items if isinstance(item, item_type)]

    def clear_items(self) -> None:
        """清空所有内容项。"""
        self.content_items.clear()

    def reorder_item(self, item: ContentItem, new_index: int) -> None:
        """
        将内容项移动到指定的 Z 序位置。

        Args:
            item: 要移动的内容项（必须在页面中）。
            new_index: 新的索引（0 为最底层）。

        Raises:
            ValueError: 如果 item 不在页面内，或索引无效。
        """
        if item not in self.content_items:
            raise ValueError("内容项不属于此页面")
        if new_index < 0 or new_index >= len(self.content_items):
            raise ValueError(f"索引 {new_index} 超出范围 0..{len(self.content_items)-1}")
        old_index = self.content_items.index(item)
        if old_index == new_index:
            return
        self.content_items.pop(old_index)
        # 如果移除后列表变短，需要调整插入位置
        if new_index > old_index:
            # 因为移除后索引会前移，所以 new_index 现在实际上应该是 new_index-1
            self.content_items.insert(new_index - 1, item)
        else:
            self.content_items.insert(new_index, item)
        logger.debug(f"内容项 Z 序移动: {old_index} -> {new_index}")

    def find_item_at_point(self, point: Tuple[float, float]) -> Optional[ContentItem]:
        """
        查找位于指定点（页面坐标）最上层的内容项。

        Args:
            point: (x, y) 页面坐标。

        Returns:
            命中的内容项，如果没有则返回 None。
        """
        # 从顶层向下查找
        for item in reversed(self.content_items):
            if item.contains_point(point):
                return item
        return None

    # ------------------------------------------------------------------
    # 应用编辑到 pikepdf 页面（增量保存关键）
    # ------------------------------------------------------------------
    def apply_to_pikepdf(self, pike_page: "pikepdf.Page",
                          pdf: "pikepdf.Pdf" = None) -> None:
        """
        将当前页面内容（包括所有内容项）写回给定的 pikepdf 页面。
        这会替换页面的内容流（Contents）。

        Args:
            pike_page: 需要同步的 pikepdf.Page 对象。
            pdf: 所属的 pikepdf.Pdf 对象，用于创建内容流（pikepdf >= 9 必需）。
        """
        if self._original_pike_page is None or self._original_pike_page is not pike_page:
            # 如果没有原始页面引用，或对象不同，执行全量写入
            self._rewrite_content_stream(pike_page, pdf)
        else:
            # 尝试增量更新：只修改内容流，并复用原始页面中的其他资源（字体等）
            # 此处简化为全量重写内容流，实际可做更精细的增量处理
            self._rewrite_content_stream(pike_page, pdf)

        # 更新页面属性（旋转、裁剪框）
        if self.rotation:
            pike_page.Rotate = self.rotation
        if self.crop_box:
            pike_page.CropBox = self.crop_box

    def _rewrite_content_stream(self, pike_page: "pikepdf.Page",
                                 pdf: "pikepdf.Pdf" = None) -> None:
        """
        根据当前内容项列表重新生成 PDF 内容流，并将其设置为页面的 Contents。
        同时构建并更新页面的 Resources 字典（字体、图像 XObject），
        确保保存后的 PDF 可以正确渲染文本和图像。
        """
        from ..io_utils.pdf_writer import generate_content_stream

        # ── 第一步：构建资源映射（字体 + 图像 XObject） ──
        resource_mapping, fonts_dict, xobjects_dict = self._build_resource_mapping(pdf)

        # ── 第二步：使用资源映射生成内容流 ──
        content_stream = generate_content_stream(
            self.content_items, self.media_box, resource_mapping=resource_mapping
        )

        # ── 第三步：设置页面 Contents ──
        if pdf is not None:
            pike_page.Contents = pdf.make_stream(content_stream)
        else:
            # 回退：使用 pikepdf.Stream，适用于无 Pdf 引用的场景
            import pikepdf as _pikepdf
            try:
                pike_page.Contents = _pikepdf.Stream(pike_page.obj, content_stream)
            except RuntimeError:
                raise RuntimeError(
                    "无法创建内容流：缺少 Pdf 引用。请通过 Document._apply_edits_to_pikepdf() 调用。"
                )

        # ── 第四步：设置页面 Resources（合并而非替换，保留 ExtGState 等） ──
        if fonts_dict or xobjects_dict:
            import pikepdf as _pikepdf
            # 获取现有资源字典（如果存在）
            try:
                existing = pike_page.Resources
            except Exception:
                existing = _pikepdf.Dictionary()

            # 确保现有资源是可变字典
            if not isinstance(existing, _pikepdf.Dictionary):
                existing = _pikepdf.Dictionary()

            # 合并字体
            if fonts_dict:
                if _pikepdf.Name("/Font") in existing:
                    for fk, fv in fonts_dict.items():
                        existing[_pikepdf.Name("/Font")][fk] = fv
                else:
                    existing[_pikepdf.Name("/Font")] = fonts_dict

            # 合并 XObject
            if xobjects_dict:
                if _pikepdf.Name("/XObject") in existing:
                    for xk, xv in xobjects_dict.items():
                        existing[_pikepdf.Name("/XObject")][xk] = xv
                else:
                    existing[_pikepdf.Name("/XObject")] = xobjects_dict

            pike_page.Resources = existing

    # ------------------------------------------------------------------
    # 字体名称映射：显示名称 → PDF 标准 Type1 字体名
    # ------------------------------------------------------------------
    _FONT_MAP_DISPLAY_TO_PDF = {
        "Arial": "Helvetica",
        "Helvetica": "Helvetica",
        "Times New Roman": "Times-Roman",
        "Times": "Times-Roman",
        "Courier New": "Courier",
        "Courier": "Courier",
        "SimSun": "Helvetica",       # 中文字体回退
        "Microsoft YaHei": "Helvetica",
        "宋体": "Helvetica",
    }

    @staticmethod
    def _get_pdf_font_name(display_name: str, bold: bool = False, italic: bool = False) -> str:
        """将显示字体名 + 样式转换为 PDF 标准 Type1 字体名。"""
        base = Page._FONT_MAP_DISPLAY_TO_PDF.get(display_name, "Helvetica")
        # 应用 Bold / Italic 后缀
        if bold and italic:
            return f"{base}-BoldOblique" if base == "Helvetica" else f"{base}-BoldItalic"
        elif bold:
            return f"{base}-Bold"
        elif italic:
            return f"{base}-Oblique" if base == "Helvetica" else f"{base}-Italic"
        return base

    @staticmethod
    def _find_alt_font(base_name: str, want_truetype: bool, original_fonts: dict) -> str:
        """在原始字体中寻找同族但类型匹配的替代字体键。"""
        clean = base_name.split('+', 1)[-1] if '+' in base_name else base_name
        for sfx in ('-BoldItalic', '-BoldOblique', '-Bold', '-Italic', '-Oblique'):
            if clean.endswith(sfx):
                clean = clean[:-len(sfx)]
                break
        best_key, best_prio = None, -1
        for fkey, fobj in original_fonts.items():
            bf = str(fobj.get('/BaseFont', '')).lstrip('/')
            bf_clean = bf.split('+', 1)[-1] if '+' in bf else bf
            if clean.lower() not in bf_clean.lower():
                continue
            is_type0 = (str(fobj.get('/Subtype', '')) == '/Type0')
            prio = 2 if (want_truetype and not is_type0) or (not want_truetype and is_type0) else 1
            if prio > best_prio:
                best_prio, best_key = prio, str(fkey)
        return best_key

    @staticmethod
    def _apply_style_to_name(base_name: str, bold: bool, italic: bool) -> str:
        """将样式信息附加到字体名称上，用于与原始 PDF 字体名称比较。"""
        name = base_name
        if '-' in name:
            # 名称中已有样式后缀，剥离后重新应用
            parts = name.rsplit('-', 1)
            name = parts[0]
        if bold and italic:
            name = f"{name}-BoldItalic"
        elif bold:
            name = f"{name}-Bold"
        elif italic:
            name = f"{name}-Italic"
        return name

    @staticmethod
    def _match_original_font(
        font_display: str, bold: bool, italic: bool,
        original_lookup: dict,
    ) -> str:
        """
        尝试在原始 PDF 字体资源中找到匹配的字体键。
        按优先级依次尝试：精确匹配 → 去样式匹配 → 近似匹配。
        返回匹配的原始字体键（如 "/FT9"），若无匹配返回 None。
        original_lookup 的值现在是 (font_key, priority) 元组。
        """
        # 辅助：尝试从名称中去除样式后缀
        def strip_style(name: str):
            for sfx in ('-BoldItalic', '-BoldOblique', '-Bold', '-Italic', '-Oblique'):
                if name.endswith(sfx):
                    return name[:-len(sfx)]
            return name

        # 移除空格以便匹配
        clean_display = font_display.replace(' ', '')
        base_name = strip_style(clean_display)

        # 匹配策略（按优先级），收集所有候选
        candidates = [
            (clean_display, bold, italic),              # 精确匹配
            (base_name, bold, italic),                  # 基础名 + 样式
            (clean_display, False, False),              # 忽略样式
            (base_name, False, False),                  # 基础名，忽略样式
        ]
        
        best_key = None
        best_priority = -1
        for key in candidates:
            if key in original_lookup:
                entry = original_lookup[key]
                fkey = entry[0] if isinstance(entry, tuple) else entry
                prio = entry[1] if isinstance(entry, tuple) else 0
                if prio > best_priority:
                    best_priority = prio
                    best_key = fkey

        if best_key:
            return best_key

        # 模糊匹配：在所有原始字体名中查找包含 base_name 的
        for (name, b, i), entry in original_lookup.items():
            fkey = entry[0] if isinstance(entry, tuple) else entry
            prio = entry[1] if isinstance(entry, tuple) else 0
            if base_name.lower() in name.lower():
                if prio > best_priority:
                    best_priority = prio
                    best_key = fkey

        return best_key

    def _build_resource_mapping(self, pdf):
        """
        为页面上的所有内容项分配资源名称，嵌入图像，返回：
          - resource_mapping: {id(item): {"font": "/F0", "image": "/Im0"}}
          - fonts: pikepdf.Dictionary of font resources
          - xobjects: pikepdf.Dictionary of image XObjects

        核心策略:
        1. 优先复用原始 PDF 中的嵌入字体（尤其对中文等非拉丁字体至关重要）
        2. 未匹配的字体回退到标准 Type1 字体（Helvetica, Times, Courier）
        """
        import pikepdf as _pikepdf

        # ── 读取原始页面的字体资源（仅用于通过 pdf_font_key 直接访问） ──
        original_fonts = {}        # {"/FT9": font_object, ...}
        if self._original_pike_page is not None:
            try:
                orig_res = self._original_pike_page.Resources
                if '/Font' in orig_res:
                    for fkey, fobj in orig_res['/Font'].items():
                        original_fonts[str(fkey)] = fobj
            except Exception:
                pass

        resource_mapping = {}
        fonts = _pikepdf.Dictionary()
        xobjects = _pikepdf.Dictionary()
        font_idx = 0
        image_idx = 0
        font_key_cache = {}  # internal_key → "/F{N}" or original key

        for item in self.content_items:
            cls_name = item.__class__.__name__
            info = {}

            if cls_name == "TextItem":
                font_display = getattr(item, "font_name", "Helvetica") or "Helvetica"
                bold = getattr(item, "bold", False)
                italic = getattr(item, "italic", False)

                # ── 策略 1: 直接复用原始 PDF 字体资源键（注解阶段已匹配） ──
                font_key = getattr(item, "pdf_font_key", None)
                if font_key and font_key in original_fonts:
                    orig_font = original_fonts[font_key]
                    subtype = str(orig_font.get('/Subtype', ''))
                    text_is_ascii = item.text.isascii() if item.text else True
                    # 如果文本内容类型与字体类型不匹配，尝试切换
                    # 纯 ASCII 文本用 TrueType 字体（标准字形），非 ASCII 用 Type0（CID）
                    need_switch = (text_is_ascii and subtype == '/Type0') or (not text_is_ascii and subtype != '/Type0')
                    if need_switch:
                        # 尝试在同一字体族中找到更合适的字体
                        base_name = getattr(item, "pdf_base_font", "")
                        alt_key = self._find_alt_font(base_name, text_is_ascii, original_fonts)
                        if alt_key:
                            font_key = alt_key
                            orig_font = original_fonts[alt_key]
                            subtype = str(orig_font.get('/Subtype', ''))

                    info["font"] = font_key
                    info["is_cid"] = (subtype == '/Type0')
                    if _pikepdf.Name(font_key) not in fonts:
                        fonts[_pikepdf.Name(font_key)] = original_fonts[font_key]
                    if info:
                        resource_mapping[id(item)] = info
                    continue

                # ── 策略 2: 标准 Type1 字体回退 ──
                pdf_font = self._get_pdf_font_name(font_display, bold, italic)
                if pdf_font not in font_key_cache:
                    fkey = f"/F{font_idx}"
                    font_idx += 1
                    font_key_cache[pdf_font] = fkey
                    fonts[_pikepdf.Name(fkey)] = _pikepdf.Dictionary(
                        Type=_pikepdf.Name("/Font"),
                        Subtype=_pikepdf.Name("/Type1"),
                        BaseFont=_pikepdf.Name(f"/{pdf_font}"),
                    )
                info["font"] = font_key_cache[pdf_font]
                info["is_cid"] = False

            elif cls_name == "ImageItem":
                ikey = f"/Im{image_idx}"
                image_idx += 1
                if pdf is not None:
                    stream = self._embed_image_to_stream(item, pdf)
                    if stream:
                        xobjects[_pikepdf.Name(ikey)] = stream
                        info["image"] = ikey

            elif cls_name == "FormulaItem":
                ikey = f"/Im{image_idx}"
                image_idx += 1
                if pdf is not None:
                    stream = self._embed_formula_to_stream(item, pdf)
                    if stream:
                        xobjects[_pikepdf.Name(ikey)] = stream
                        info["image"] = ikey

            if info:
                resource_mapping[id(item)] = info

        return resource_mapping, fonts, xobjects

    def _embed_image_to_stream(self, image_item, pdf):
        """将 ImageItem 的图像数据嵌入为 PDF Stream XObject。"""
        import io as _io
        import zlib
        import pikepdf as _pikepdf
        try:
            from PIL import Image as PILImage
        except ImportError:
            logger.warning("PIL 未安装，无法嵌入图像。")
            return None

        try:
            data = image_item.image_data
            if isinstance(data, str):
                with open(data, "rb") as f:
                    img_bytes = f.read()
            elif isinstance(data, bytes):
                img_bytes = data
            else:
                return None

            pil_img = PILImage.open(_io.BytesIO(img_bytes))
            width, height = pil_img.size
            mode = pil_img.mode

            if mode in ("RGBA", "P", "LA", "PA"):
                pil_img = pil_img.convert("RGB")
                buf = _io.BytesIO()
                pil_img.save(buf, format="PNG")
                img_bytes = buf.getvalue()
                pil_img = PILImage.open(_io.BytesIO(img_bytes))
                width, height = pil_img.size
                mode = pil_img.mode

            if mode == "L":
                color_space = _pikepdf.Name("/DeviceGray")
                bits = 8
                raw_data = pil_img.tobytes("raw", "L")
            else:
                color_space = _pikepdf.Name("/DeviceRGB")
                bits = 8
                try:
                    raw_data = pil_img.tobytes("raw", "RGB")
                except Exception:
                    pil_img = pil_img.convert("RGB")
                    raw_data = pil_img.tobytes("raw", "RGB")

            compressed = zlib.compress(raw_data)
            stream = _pikepdf.Stream(pdf, compressed)
            stream.stream_dict.update({
                _pikepdf.Name("/Type"): _pikepdf.Name("/XObject"),
                _pikepdf.Name("/Subtype"): _pikepdf.Name("/Image"),
                _pikepdf.Name("/Width"): width,
                _pikepdf.Name("/Height"): height,
                _pikepdf.Name("/ColorSpace"): color_space,
                _pikepdf.Name("/BitsPerComponent"): bits,
                _pikepdf.Name("/Filter"): _pikepdf.Name("/FlateDecode"),
            })
            return stream
        except Exception as e:
            logger.warning(f"嵌入图像失败: {e}")
            return None

    def _embed_formula_to_stream(self, formula_item, pdf):
        """将 FormulaItem 的渲染数据嵌入为 PDF Stream XObject。"""
        import zlib
        import pikepdf as _pikepdf
        try:
            data = getattr(formula_item, "rendered_data", None)
            if data is None:
                return None
            if isinstance(data, str):
                with open(data, "rb") as f:
                    raw = f.read()
            elif isinstance(data, bytes):
                raw = data
            else:
                return None
            compressed = zlib.compress(raw)
            stream = _pikepdf.Stream(pdf, compressed)
            w = int(getattr(formula_item, "rect", None).width) if hasattr(formula_item, 'rect') and formula_item.rect else 100
            h = int(getattr(formula_item, "rect", None).height) if hasattr(formula_item, 'rect') and formula_item.rect else 30
            stream.stream_dict.update({
                _pikepdf.Name("/Type"): _pikepdf.Name("/XObject"),
                _pikepdf.Name("/Subtype"): _pikepdf.Name("/Image"),
                _pikepdf.Name("/Width"): max(1, w),
                _pikepdf.Name("/Height"): max(1, h),
                _pikepdf.Name("/ColorSpace"): _pikepdf.Name("/DeviceRGB"),
                _pikepdf.Name("/BitsPerComponent"): 8,
                _pikepdf.Name("/Filter"): _pikepdf.Name("/FlateDecode"),
            })
            return stream
        except Exception as e:
            logger.warning(f"嵌入公式失败: {e}")
            return None

    # ------------------------------------------------------------------
    # 深拷贝
    # ------------------------------------------------------------------
    def copy(self) -> "Page":
        """
        创建页面的深拷贝，内容项也会被复制。
        """
        new_page = Page()
        new_page.rotation = self.rotation
        new_page.crop_box = self.crop_box
        new_page.media_box = self.media_box
        new_page.view_crop = getattr(self, "view_crop", None)
        new_page._original_pike_page = self._original_pike_page  # 原始页面引用保留（非深拷贝）
        # 保留原页面引用与“原始内容”标记，复制出的页面同样只重写改动过的地方
        new_page._fitz_page = getattr(self, "_fitz_page", None)
        if self._items_loader is not None:
            # 还没解析的页面：副本同样等用到时再从同一个原页面解析，内容互不影响
            new_page.set_items_loader(self._items_loader)
            return new_page
        new_page.content_items = [item.copy() for item in self.content_items]
        mapping = {}
        for src, dst in zip(self.content_items, new_page.content_items):
            if hasattr(src, "_orig_state"):
                dst._orig_state = src._orig_state
                dst._orig_rect = src._orig_rect
            mapping[id(src)] = dst
        new_page._original_items = [
            mapping.get(id(o), o) for o in getattr(self, "_original_items", [])
        ]
        return new_page

    def __repr__(self) -> str:
        items = len(self._content_items) if self.items_loaded else "?"
        return f"<Page items={items} rot={self.rotation}>"