"""
渲染缓存与图像缓存池：加速页面渲染预览、图像解码以及公式/资源的重用。
提供线程安全的 LRU 缓存，可根据内存限制自动淘汰旧条目。
"""

from __future__ import annotations
import logging
import threading
from collections import OrderedDict
from typing import Any, Optional, Dict, Tuple

logger = logging.getLogger(__name__)


class _LRUCache:
    """线程安全的简单 LRU 缓存。"""

    def __init__(self, max_size: int = 50):
        self._max_size = max_size
        self._cache: OrderedDict[str, Any] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            if key in self._cache:
                # 移动到末尾（最近使用）
                self._cache.move_to_end(key)
                return self._cache[key]
            return None

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            self._cache[key] = value
            while len(self._cache) > self._max_size:
                # 弹出最久未使用的项
                self._cache.popitem(last=False)

    def remove(self, key: str) -> None:
        with self._lock:
            self._cache.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._cache)


class RenderCache:
    """
    管理文档渲染过程中的各种缓存，减少重复计算和 I/O。

    缓存层级：
        1. 页面预览图像缓存（按页面索引 + 缩放因子）
        2. 图像资源缓存（图片数据 -> PIL Image 或原始字节）
        3. 公式渲染结果缓存（LaTeX 源码 -> 渲染数据）
        4. 字体信息缓存（字体名称 -> 字体属性）

    所有操作都是线程安全的。
    """

    def __init__(self, max_pages: int = 20, max_images: int = 100):
        """
        Args:
            max_pages: 最多缓存的页面预览数量。
            max_images: 最多缓存的图像资源数量。
        """
        self._page_cache = _LRUCache(max_pages)
        self._image_cache = _LRUCache(max_images)
        self._formula_cache = _LRUCache(50)
        self._font_cache = _LRUCache(100)

    # ------------------------------------------------------------------
    # 页面预览缓存
    # ------------------------------------------------------------------
    def get_page_image(self, page_index: int, zoom: float = 1.0) -> Optional[bytes]:
        """获取缓存的页面预览图像（PNG 字节流）。"""
        key = f"page_{page_index}_zoom_{zoom:.2f}"
        return self._page_cache.get(key)

    def set_page_image(self, page_index: int, zoom: float, image_data: bytes) -> None:
        """缓存页面预览图像。"""
        key = f"page_{page_index}_zoom_{zoom:.2f}"
        self._page_cache.put(key, image_data)

    def clear_page_cache(self, page_index: Optional[int] = None) -> None:
        """
        使页面缓存失效。如果指定 page_index，仅清除该页所有缩放级别的缓存；
        否则清除全部。
        """
        if page_index is not None:
            prefix = f"page_{page_index}_zoom_"
            with self._page_cache._lock:
                to_delete = [k for k in self._page_cache._cache if k.startswith(prefix)]
                for k in to_delete:
                    self._page_cache._cache.pop(k, None)
        else:
            self._page_cache.clear()

    # ------------------------------------------------------------------
    # 图像资源缓存
    # ------------------------------------------------------------------
    def get_image_resource(self, image_hash: str) -> Optional[Any]:
        """获取缓存的图像资源（可以是 PIL Image 或字节流）。"""
        return self._image_cache.get(image_hash)

    def set_image_resource(self, image_hash: str, data: Any) -> None:
        """缓存图像资源。"""
        self._image_cache.put(image_hash, data)

    def clear_image_cache(self) -> None:
        self._image_cache.clear()

    # ------------------------------------------------------------------
    # 公式渲染结果缓存
    # ------------------------------------------------------------------
    def get_formula_render(self, latex_source: str, font_size: float, color: Tuple[float, float, float]) -> Optional[dict]:
        """获取缓存的公式渲染结果（通常是包含 data, width, height 的字典）。"""
        key = f"formula_{latex_source}_{font_size}_{color}"
        return self._formula_cache.get(key)

    def set_formula_render(self, latex_source: str, font_size: float, color: Tuple[float, float, float], result: dict) -> None:
        """缓存公式渲染结果。"""
        key = f"formula_{latex_source}_{font_size}_{color}"
        self._formula_cache.put(key, result)

    def clear_formula_cache(self) -> None:
        self._formula_cache.clear()

    # ------------------------------------------------------------------
    # 字体信息缓存
    # ------------------------------------------------------------------
    def get_font_info(self, font_name: str) -> Optional[dict]:
        """获取缓存的字体信息（如是否粗体、斜体、字体文件路径等）。"""
        return self._font_cache.get(font_name)

    def set_font_info(self, font_name: str, info: dict) -> None:
        self._font_cache.put(font_name, info)

    def clear_font_cache(self) -> None:
        self._font_cache.clear()

    # ------------------------------------------------------------------
    # 全局清空
    # ------------------------------------------------------------------
    def clear_all(self) -> None:
        """清空所有缓存（通常在关闭文档时调用）。"""
        self._page_cache.clear()
        self._image_cache.clear()
        self._formula_cache.clear()
        self._font_cache.clear()
        logger.debug("所有渲染缓存已清空")