"""
公式渲染器：将 LaTeX 源码渲染为 PNG 图像，用于 UI 预览和 PDF 嵌入。
依赖 matplotlib。若不可用，所有渲染操作返回 None。
"""

import io
import logging
import time
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple, Union

logger = logging.getLogger(__name__)

try:
    import matplotlib
    matplotlib.use("Agg")  # 非交互式后端
    import matplotlib.pyplot as plt
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False
    logger.warning("Matplotlib 未安装，公式渲染功能不可用。")

# 内部缓存最大条目数（可根据需要调整）
CACHE_MAXSIZE = 128


class FormulaRenderer:
    """
    将 LaTeX 数学公式渲染为 PNG 图像。

    Args:
        dpi: 输出图像分辨率（点/英寸）。
        use_latex: 是否尝试使用系统 LaTeX 引擎，若不可用则回退到 matplotlib 的 mathtext。
        latex_preamble: 额外的 LaTeX 宏包声明，如 r"\\usepackage{siunitx}"。
    """

    def __init__(self, dpi: int = 150, use_latex: bool = True, latex_preamble: str = ""):
        self.dpi = dpi
        self.latex_preamble = latex_preamble
        self.use_latex = use_latex and HAS_MATPLOTLIB

        if self.use_latex:
            # 测试 LaTeX 是否可用 — 必须实际渲染才能触发 tex 调用
            import matplotlib as _mpl
            _orig_usetex = _mpl.rcParams.get("text.usetex", False)
            try:
                _mpl.rcParams["text.usetex"] = True
                preamble = r"\usepackage{amsmath}"
                if latex_preamble:
                    preamble += "\n" + latex_preamble
                _mpl.rcParams["text.latex.preamble"] = preamble
                # 创建小图并实际渲染以测试 LaTeX
                fig = plt.figure(figsize=(0.5, 0.5))
                fig.text(0.5, 0.5, r"$x$", fontsize=10, usetex=True)
                fig.canvas.draw()  # ← 必须 draw() 才能触发 tex 调用
                plt.close(fig)
            except Exception as e:
                logger.warning("LaTeX 不可用，将使用 matplotlib mathtext: %s", e)
                _mpl.rcParams["text.usetex"] = _orig_usetex
                self.use_latex = False
        else:
            import matplotlib as _mpl
            _mpl.rcParams["text.usetex"] = False

    # ------------------------------------------------------------------
    # 渲染（带缓存）
    # ------------------------------------------------------------------
    def render(
        self,
        latex_source: str,
        font_size: float = 14.0,
        color: Union[Tuple[float, float, float], Tuple[int, int, int]] = (0, 0, 0),
    ) -> Optional[Dict[str, Any]]:
        """
        将 LaTeX 源码渲染为 PNG 图像字节流。

        Args:
            latex_source: LaTeX 数学表达式（不需要外围 $...$，会自动包裹）。
            font_size: 字体大小（pt）。
            color: RGB 颜色，可接受归一化 (0~1) 或整数 (0~255) 元组。

        Returns:
            dict: {
                "data": bytes,       # PNG 图像数据
                "width": int,        # 图像宽（像素）
                "height": int,       # 图像高（像素）
            }
            若渲染失败返回 None。
        """
        if not HAS_MATPLOTLIB:
            logger.error("Matplotlib 不可用，无法渲染公式。")
            return None

        # 颜色归一化
        norm_color = self._normalize_color(color)
        # 使用缓存（参数必须是可哈希的）
        return self._render_cached(latex_source, font_size, norm_color)

    @lru_cache(maxsize=CACHE_MAXSIZE)
    def _render_cached(
        self,
        latex_source: str,
        font_size: float,
        color: Tuple[float, float, float],
    ) -> Optional[Dict[str, Any]]:
        """实际渲染方法（带缓存）。"""
        fig = None
        try:
            start_time = time.time()
            rgba = color + (1.0,)  # 添加 alpha 通道

            # 创建临时图形，文字自动居中
            fig = plt.figure(figsize=(2, 1), dpi=self.dpi)
            text_obj = fig.text(
                0.5, 0.5,
                f"${latex_source}$",
                fontsize=font_size,
                color=rgba,
                ha="center",
                va="center",
                usetex=self.use_latex,
            )

            # 精确计算文本边界（与 savefig 的 bbox_inches='tight' 一致）
            fig.canvas.draw()
            bbox = text_obj.get_window_extent(renderer=fig.canvas.get_renderer())
            # 扩展到整个图形区域（防止裁剪）
            fig.subplots_adjust(left=0, right=1, bottom=0, top=1)

            # 设置图形尺寸为文本实际像素尺寸（加上边距）
            margin_pt = 2  # 边距（pt）
            width_pt = bbox.width / self.dpi * 72 + 2 * margin_pt
            height_pt = bbox.height / self.dpi * 72 + 2 * margin_pt
            fig.set_size_inches(width_pt / 72, height_pt / 72)

            # 重新调整文本位置以居中
            text_obj.set_position((0.5, 0.5))

            # 渲染到内存
            buf = io.BytesIO()
            fig.savefig(
                buf,
                format="png",
                dpi=self.dpi,
                transparent=True,
                bbox_inches="tight",
                pad_inches=0.05,
            )
            img_bytes = buf.getvalue()
            buf.close()

            # 获取实际尺寸
            width_px = int(bbox.width * self.dpi / 72 + 2 * margin_pt * self.dpi / 72)
            height_px = int(bbox.height * self.dpi / 72 + 2 * margin_pt * self.dpi / 72)

            logger.debug(
                "公式渲染完成: '%s' 耗时 %.3fms, 尺寸 %dx%d",
                latex_source[:20] + ("..." if len(latex_source) > 20 else ""),
                (time.time() - start_time) * 1000,
                width_px,
                height_px,
            )

            return {"data": img_bytes, "width": width_px, "height": height_px}

        except Exception as e:
            logger.exception("公式渲染异常: %s", e)
            return None
        finally:
            if fig is not None:
                plt.close(fig)

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_color(color: Union[Tuple[float, float, float], Tuple[int, int, int]]) -> Tuple[float, float, float]:
        """将颜色统一转换为归一化 RGB 元组 (0~1)。"""
        if len(color) != 3:
            raise ValueError("颜色必须为长度为 3 的元组 (R, G, B)")
        # 如果第一个元素 > 1，假定为 0-255 整数
        if isinstance(color[0], (int, float)) and color[0] > 1:
            return tuple(c / 255.0 for c in color)  # type: ignore
        return tuple(float(c) for c in color)  # type: ignore

    # ------------------------------------------------------------------
    # 缓存控制（可选）
    # ------------------------------------------------------------------
    @classmethod
    def clear_cache(cls) -> None:
        """清空渲染缓存（释放内存）。"""
        cls._render_cached.cache_clear()
        logger.info("渲染缓存已清空")