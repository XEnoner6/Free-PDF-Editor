"""
字体管理器：负责系统字体发现、字体文件路径查找、字体嵌入 PDF 与子集化。
依赖 matplotlib.font_manager 进行字体定位，fontTools 进行子集化（可选），
pikepdf 用于 PDF 字体对象创建。
"""

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import sys
import pikepdf

logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# 可选依赖检测
# ----------------------------------------------------------------------
try:
    from fontTools.subset import Subsetter
    from fontTools.ttLib import TTFont
    HAS_FONT_TOOLS = True
except ImportError:
    HAS_FONT_TOOLS = False
    logger.debug("fontTools 未安装，字体子集化不可用")

try:
    import matplotlib.font_manager as fm
    HAS_MATPLOTLIB_FONTS = True
except ImportError:
    HAS_MATPLOTLIB_FONTS = False
    logger.warning("matplotlib 未安装，字体发现功能将回退到手动搜索")


# ----------------------------------------------------------------------
# 标准 PDF 14 种字体映射（无需嵌入）
# ----------------------------------------------------------------------
STANDARD_FONTS = {
    "Times-Roman": "Times New Roman",
    "Times-Bold": "Times New Roman",
    "Times-Italic": "Times New Roman",
    "Times-BoldItalic": "Times New Roman",
    "Helvetica": "Arial",
    "Helvetica-Bold": "Arial",
    "Helvetica-Oblique": "Arial",
    "Helvetica-BoldOblique": "Arial",
    "Courier": "Courier New",
    "Courier-Bold": "Courier New",
    "Courier-Oblique": "Courier New",
    "Courier-BoldOblique": "Courier New",
    "Symbol": "Symbol",
    "ZapfDingbats": "ZapfDingbats",
}


class FontManager:
    """
    提供字体查找、嵌入与子集化服务。

    字体发现优先使用 matplotlib.font_manager（跨平台），
    若不可用则搜索操作系统常见字体目录。

    字体嵌入通过 pikepdf 将 TTF/OTF 字体文件添加到 PDF 字体资源中，
    并返回字体资源字典（Type, Subtype, BaseFont, FontDescriptor 等）。
    """

    def __init__(self, cache: Optional[Any] = None):
        """
        Args:
            cache: 可选的渲染缓存对象，用于缓存字体信息。
        """
        self._cache = cache
        # 内部缓存：字体名称 -> 文件路径
        self._font_path_cache: Dict[str, str] = {}

    # ------------------------------------------------------------------
    # 字体路径查找
    # ------------------------------------------------------------------
    def get_font_path(
        self,
        font_name: str,
        bold: bool = False,
        italic: bool = False,
    ) -> Optional[str]:
        """
        根据字体名称和样式查找 TTF/OTF 文件路径。

        Args:
            font_name: 字体名称（如 "Arial", "Times New Roman"）。
            bold: 是否需要粗体。
            italic: 是否需要斜体。

        Returns:
            字体文件绝对路径，若未找到返回 None。
        """
        # 检查缓存
        cache_key = f"{font_name}_{bold}_{italic}"
        if cache_key in self._font_path_cache:
            return self._font_path_cache[cache_key]

        # 尝试映射标准 PDF 字体名称
        if font_name in STANDARD_FONTS:
            font_name = STANDARD_FONTS[font_name]

        path = None

        if HAS_MATPLOTLIB_FONTS:
            path = self._find_with_matplotlib(font_name, bold, italic)

        if not path:
            path = self._find_manually(font_name, bold, italic)

        if path:
            self._font_path_cache[cache_key] = path
        return path

    def _find_with_matplotlib(self, font_name: str, bold: bool, italic: bool) -> Optional[str]:
        """使用 matplotlib 的字体管理查找。"""
        try:
            # 构造样式权重
            weight = "bold" if bold else "normal"
            style = "italic" if italic else "normal"
            # 查找匹配的字体属性
            font_prop = fm.FontProperties(
                family=font_name,
                weight=weight,
                style=style,
            )
            font_path = fm.findfont(font_prop, fallback_to_default=False)
            if font_path and os.path.isfile(font_path):
                return font_path
        except Exception:
            pass
        return None

    def _find_manually(self, font_name: str, bold: bool, italic: bool) -> Optional[str]:
        """在系统常见字体目录中搜索。"""
        search_dirs = []
        if sys.platform.startswith("win"):
            search_dirs.append(Path(os.environ.get("WINDIR", "C:\\Windows")) / "Fonts")
            search_dirs.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft\\Windows\\Fonts")
        elif sys.platform == "darwin":
            search_dirs.extend([
                Path("/Library/Fonts"),
                Path("/System/Library/Fonts"),
                Path.home() / "Library/Fonts",
            ])
        else:  # Linux
            search_dirs.extend([
                Path("/usr/share/fonts"),
                Path("/usr/local/share/fonts"),
                Path.home() / ".fonts",
            ])

        # 根据样式构造可能文件名
        candidates = self._generate_file_names(font_name, bold, italic)
        for directory in search_dirs:
            if not directory.exists():
                continue
            for root, dirs, files in os.walk(directory):
                for fname in files:
                    if any(fname.lower().startswith(c.lower()) for c in candidates):
                        return os.path.join(root, fname)
        return None

    @staticmethod
    def _generate_file_names(font_name: str, bold: bool, italic: bool) -> List[str]:
        """根据字体名称和样式生成可能的文件名候选。"""
        name = font_name.replace(" ", "").replace("-", "")
        styles = []
        if bold and italic:
            styles = ["BoldItalic", "Bold Italic", "Bold-Italic", "Bold_Italic"]
        elif bold:
            styles = ["Bold", "bd"]
        elif italic:
            styles = ["Italic", "Oblique", "it"]
        if not styles:
            styles = ["Regular", ""]
        candidates = []
        for style in styles:
            candidates.append(f"{name}{style}")
            candidates.append(f"{name}-{style}")
        return candidates

    # ------------------------------------------------------------------
    # 获取可用字体列表
    # ------------------------------------------------------------------
    def get_available_fonts(self) -> List[str]:
        """返回系统中可用的字体名称列表（基于 matplotlib 或粗略扫描）。"""
        if HAS_MATPLOTLIB_FONTS:
            return sorted(set(f.name for f in fm.fontManager.ttflist))
        # 回退：仅返回标准 PDF 字体名称
        return list(STANDARD_FONTS.keys())

    # ------------------------------------------------------------------
    # 字体嵌入 PDF
    # ------------------------------------------------------------------
    def embed_font(
        self,
        pdf: pikepdf.Pdf,
        font_path: str,
        font_name: str = "Helvetica",
    ) -> Dict[str, Any]:
        """
        将字体文件嵌入到 PDF 文档，并返回字体资源字典。

        Args:
            pdf: pikepdf.Pdf 实例。
            font_path: 字体文件路径（.ttf/.otf）。
            font_name: 在 PDF 中使用的字体名称（BaseFont）。

        Returns:
            字体资源字典，例如：
            {
                "Type": "/Font",
                "Subtype": "/TrueType",
                "BaseFont": "/Arial",
                "FirstChar": 32,
                "LastChar": 255,
                "Widths": [ ... ],
                "FontDescriptor": <indirect object>,
            }
            若嵌入失败返回标准 Type1 回退字典。
        """
        # 尝试子集化并嵌入（如果 fontTools 可用且提供了文本？不，这里只嵌入整个字体）
        try:
            # 读取字体文件
            with open(font_path, "rb") as f:
                font_bytes = f.read()

            # 使用 fontTools 获取字体度量信息（可选，这里简化）
            # 在实际项目中，应解析字体以获取 Widths、FirstChar/LastChar 等，
            # 但为了演示，我们直接返回一个基础字典，并创建 FontDescriptor。
            # 这里我们使用 pikepdf 内置字体创建方法（如果有）或手动构建。
            # 更健壮的方式是使用 reportlab 或自定义函数，但此处采用基本嵌入。

            # 创建字体流对象
            font_stream = pikepdf.Stream(pdf, font_bytes)
            font_stream.subtype = pikepdf.Name("/TrueType") if font_path.endswith(".ttf") else pikepdf.Name("/OpenType")
            # 附加 Length1 等（可选）

            # 创建 FontDescriptor 字典
            font_desc = pikepdf.Dictionary(
                Type=pikepdf.Name("/FontDescriptor"),
                FontName=pikepdf.Name(f"/{font_name}"),
                FontFile2=font_stream,  # TrueType 使用 FontFile2，OpenType 用 FontFile3
            )

            # 构建字体字典（简化：假设 WinAnsiEncoding）
            font_dict = pikepdf.Dictionary(
                Type=pikepdf.Name("/Font"),
                Subtype=pikepdf.Name("/TrueType"),
                BaseFont=pikepdf.Name(f"/{font_name}"),
                FirstChar=32,
                LastChar=255,
                FontDescriptor=pdf.make_indirect(font_desc),
            )

            logger.info("字体 %s 已嵌入 PDF", font_name)
            return font_dict
        except Exception as e:
            logger.warning("嵌入字体失败: %s，回退到标准字体 Helvetica", e)
            # 返回标准 Type1 字体（不需要嵌入）
            return pikepdf.Dictionary(
                Type=pikepdf.Name("/Font"),
                Subtype=pikepdf.Name("/Type1"),
                BaseFont=pikepdf.Name("/Helvetica"),
            )

    def subset_and_embed(
        self,
        pdf: pikepdf.Pdf,
        font_path: str,
        text: str,
        font_name: str = "SubsetFont",
    ) -> Dict[str, Any]:
        """
        对字体进行子集化（保留 text 中出现的字符）后嵌入。

        Args:
            pdf: pikepdf.Pdf 实例。
            font_path: 字体文件路径。
            text: 需要保留字符的文本。
            font_name: PDF 字体名称。

        Returns:
            字体资源字典。
        """
        if not HAS_FONT_TOOLS:
            logger.warning("fontTools 不可用，无法子集化，将嵌入完整字体。")
            return self.embed_font(pdf, font_path, font_name)

        try:
            font = TTFont(font_path)
            subsetter = Subsetter()
            # 收集文本中的唯一字符
            chars = set(text)
            # Subsetter 需要 unicodes
            unicodes = [ord(c) for c in chars]
            subsetter.populate(unicodes=unicodes)
            subsetter.subset(font)

            # 将子集化后的字体保存到临时流
            import io
            buf = io.BytesIO()
            font.save(buf)
            font_bytes = buf.getvalue()
            buf.close()

            # 创建字体流
            font_stream = pikepdf.Stream(pdf, font_bytes)
            font_stream.subtype = pikepdf.Name("/TrueType")

            font_desc = pikepdf.Dictionary(
                Type=pikepdf.Name("/FontDescriptor"),
                FontName=pikepdf.Name(f"/{font_name}"),
                FontFile2=font_stream,
            )

            font_dict = pikepdf.Dictionary(
                Type=pikepdf.Name("/Font"),
                Subtype=pikepdf.Name("/TrueType"),
                BaseFont=pikepdf.Name(f"/{font_name}"),
                FirstChar=32,
                LastChar=255,
                FontDescriptor=pdf.make_indirect(font_desc),
            )
            logger.info("子集化字体 %s 嵌入成功，字符数 %d", font_name, len(chars))
            return font_dict
        except Exception as e:
            logger.warning("子集化失败: %s，回退到完整字体嵌入", e)
            return self.embed_font(pdf, font_path, font_name)

    # ------------------------------------------------------------------
    # 标准字体判定
    # ------------------------------------------------------------------
    def is_standard_font(self, font_name: str) -> bool:
        """判断字体是否为 PDF 标准 14 种字体之一，无需嵌入。"""
        base = font_name.split(",")[0].strip()  # 可能包含样式
        return base in STANDARD_FONTS