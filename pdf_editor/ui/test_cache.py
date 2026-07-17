"""
test_cache.py - 渲染缓存模块的单元测试。
测试 RenderCache 中各层缓存的存取、LRU淘汰、清除操作。
"""

import threading
import time
import pytest
from pdf_editor.core.cache import RenderCache


@pytest.fixture
def cache():
    """创建一个小容量缓存以便测试 LRU。"""
    return RenderCache(max_pages=3, max_images=3)


# ----------------------------------------------------------------------
# 页面预览缓存测试
# ----------------------------------------------------------------------
class TestPageCache:
    def test_set_and_get_page_image(self, cache):
        data = b"page_image_data_0"
        cache.set_page_image(0, 1.0, data)
        assert cache.get_page_image(0, 1.0) == data

    def test_get_nonexistent(self, cache):
        assert cache.get_page_image(0, 1.0) is None

    def test_different_zoom_same_page(self, cache):
        data1 = b"data_zoom1"
        data2 = b"data_zoom2"
        cache.set_page_image(0, 1.0, data1)
        cache.set_page_image(0, 2.0, data2)
        assert cache.get_page_image(0, 1.0) == data1
        assert cache.get_page_image(0, 2.0) == data2

    def test_lru_eviction(self, cache):
        """设置超过max_pages(3)的页面，最旧的应被移除。"""
        cache.set_page_image(0, 1.0, b"p0")
        cache.set_page_image(1, 1.0, b"p1")
        cache.set_page_image(2, 1.0, b"p2")
        # 此时已满，再添加新页面淘汰最旧的页面0
        cache.set_page_image(3, 1.0, b"p3")
        assert cache.get_page_image(0, 1.0) is None
        assert cache.get_page_image(1, 1.0) == b"p1"
        assert cache.get_page_image(2, 1.0) == b"p2"
        assert cache.get_page_image(3, 1.0) == b"p3"

    def test_lru_access_updates_order(self, cache):
        """访问旧项使其变为最近使用，不会被淘汰。"""
        cache.set_page_image(0, 1.0, b"p0")
        cache.set_page_image(1, 1.0, b"p1")
        cache.set_page_image(2, 1.0, b"p2")
        # 访问最旧的 p0，使其变为最近
        _ = cache.get_page_image(0, 1.0)
        # 现在添加新页，应淘汰 p1
        cache.set_page_image(3, 1.0, b"p3")
        assert cache.get_page_image(0, 1.0) == b"p0"
        assert cache.get_page_image(1, 1.0) is None
        assert cache.get_page_image(2, 1.0) == b"p2"
        assert cache.get_page_image(3, 1.0) == b"p3"

    def test_clear_all_pages(self, cache):
        cache.set_page_image(0, 1.0, b"d0")
        cache.set_page_image(1, 2.0, b"d1")
        cache.clear_page_cache()
        assert cache.get_page_image(0, 1.0) is None
        assert cache.get_page_image(1, 2.0) is None

    def test_clear_specific_page(self, cache):
        cache.set_page_image(0, 1.0, b"d0")
        cache.set_page_image(0, 2.0, b"d0z2")
        cache.set_page_image(1, 1.0, b"d1")
        cache.clear_page_cache(page_index=0)
        assert cache.get_page_image(0, 1.0) is None
        assert cache.get_page_image(0, 2.0) is None
        # 其他页不受影响
        assert cache.get_page_image(1, 1.0) == b"d1"


# ----------------------------------------------------------------------
# 图像资源缓存测试
# ----------------------------------------------------------------------
class TestImageCache:
    def test_set_and_get_image_resource(self, cache):
        import io
        data = io.BytesIO(b"fake_image")
        h = "hash123"
        cache.set_image_resource(h, data)
        assert cache.get_image_resource(h) is data

    def test_get_nonexistent_image(self, cache):
        assert cache.get_image_resource("nohash") is None

    def test_lru_image_eviction(self, cache):
        """max_images=3，添加4个图像后第一个应被淘汰。"""
        cache.set_image_resource("a", "imgA")
        cache.set_image_resource("b", "imgB")
        cache.set_image_resource("c", "imgC")
        cache.set_image_resource("d", "imgD")
        assert cache.get_image_resource("a") is None
        assert cache.get_image_resource("b") == "imgB"
        assert cache.get_image_resource("c") == "imgC"
        assert cache.get_image_resource("d") == "imgD"

    def test_clear_image_cache(self, cache):
        cache.set_image_resource("x", "imgX")
        cache.clear_image_cache()
        assert cache.get_image_resource("x") is None


# ----------------------------------------------------------------------
# 公式渲染缓存测试
# ----------------------------------------------------------------------
class TestFormulaCache:
    def test_set_and_get_formula_render(self, cache):
        latex = r"x^2"
        font_size = 14.0
        color = (0, 0, 0)
        result = {"data": b"render_data", "width": 100, "height": 30}
        cache.set_formula_render(latex, font_size, color, result)
        cached = cache.get_formula_render(latex, font_size, color)
        assert cached == result

    def test_different_params_are_separate(self, cache):
        latex = "a"
        cache.set_formula_render(latex, 12, (0, 0, 0), {"d": 1})
        cache.set_formula_render(latex, 14, (0, 0, 0), {"d": 2})
        cache.set_formula_render(latex, 14, (1, 0, 0), {"d": 3})
        assert cache.get_formula_render(latex, 12, (0, 0, 0)) == {"d": 1}
        assert cache.get_formula_render(latex, 14, (0, 0, 0)) == {"d": 2}
        assert cache.get_formula_render(latex, 14, (1, 0, 0)) == {"d": 3}

    def test_clear_formula_cache(self, cache):
        latex = "test"
        cache.set_formula_render(latex, 10, (0, 0, 0), {"d": "x"})
        cache.clear_formula_cache()
        assert cache.get_formula_render(latex, 10, (0, 0, 0)) is None


# ----------------------------------------------------------------------
# 字体信息缓存测试
# ----------------------------------------------------------------------
class TestFontCache:
    def test_set_and_get_font_info(self, cache):
        info = {"file": "/path/to/font.ttf", "bold": True}
        cache.set_font_info("Arial", info)
        assert cache.get_font_info("Arial") == info

    def test_clear_font_cache(self, cache):
        cache.set_font_info("Helvetica", {})
        cache.clear_font_cache()
        assert cache.get_font_info("Helvetica") is None


# ----------------------------------------------------------------------
# 全局清空测试
# ----------------------------------------------------------------------
class TestClearAll:
    def test_clear_all_clears_everything(self, cache):
        cache.set_page_image(0, 1.0, b"page")
        cache.set_image_resource("img", "data")
        cache.set_formula_render("x", 10, (0, 0, 0), {"d": 1})
        cache.set_font_info("f", {})
        cache.clear_all()
        assert cache.get_page_image(0, 1.0) is None
        assert cache.get_image_resource("img") is None
        assert cache.get_formula_render("x", 10, (0, 0, 0)) is None
        assert cache.get_font_info("f") is None


# ----------------------------------------------------------------------
# 线程安全简单测试（不测试竞态正确性，仅确保不崩溃）
# ----------------------------------------------------------------------
class TestThreadSafety:
    def test_concurrent_access(self, cache):
        """多线程同时读写不应引发异常。"""
        errors = []

        def worker():
            try:
                for i in range(10):
                    cache.set_page_image(i, 1.0, b"data")
                    _ = cache.get_page_image(i, 1.0)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(errors) == 0