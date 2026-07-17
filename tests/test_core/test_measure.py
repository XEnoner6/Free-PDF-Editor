"""
test_measure.py - 测量工具模块的单元测试。
测试 MeasurementTools 的校准、距离、路径长度、面积、周长及单位获取。
"""

import math
import pytest
from pdf_editor.core.measure import MeasurementTools
from pdf_editor.utils.geometry import Point


@pytest.fixture
def measure() -> MeasurementTools:
    """提供一个未校准的测量工具实例。"""
    return MeasurementTools()


class TestDefaultAndCalibration:
    def test_default_scale(self, measure):
        """默认比例因子为 1，单位为 pt。"""
        assert measure.get_scale_factor() == 1.0
        assert measure.get_unit() == "pt"

    def test_calibrate_sets_factor_and_unit(self, measure):
        """校准后比例因子 = known / pdf_distance，单位改变。"""
        measure.calibrate(point_distance=100.0, known_distance=50.0, unit="mm")
        assert measure.get_scale_factor() == 0.5
        assert measure.get_unit() == "mm"

    def test_calibrate_invalid_distance_raises(self, measure):
        """PDF 距离非正数抛出 ValueError。"""
        with pytest.raises(ValueError):
            measure.calibrate(0, 10)
        with pytest.raises(ValueError):
            measure.calibrate(-5, 10)

    def test_set_scale_directly(self, measure):
        """直接设置比例因子。"""
        measure.set_scale(2.5, unit="cm")
        assert measure.get_scale_factor() == 2.5
        assert measure.get_unit() == "cm"

    def test_reset_calibration(self, measure):
        """重置校准后恢复默认值。"""
        measure.calibrate(72, 25.4, "mm")
        measure.reset_calibration()
        assert measure.get_scale_factor() == 1.0
        assert measure.get_unit() == "pt"


class TestDistance:
    def test_measure_distance_pdf_units(self, measure):
        """未校准时实际距离等于 PDF 距离。"""
        p1 = Point(0, 0)
        p2 = Point(3, 4)
        pdf_dist, real_dist = measure.measure_distance(p1, p2)
        assert pdf_dist == 5.0  # 3-4-5 三角形
        assert real_dist == 5.0  # 比例因子 1

    def test_measure_distance_with_calibration(self, measure):
        """校准后实际距离按比例缩放。"""
        measure.calibrate(100, 200, "m")
        p1 = Point(10, 10)
        p2 = Point(10, 20)
        pdf_dist, real_dist = measure.measure_distance(p1, p2)
        assert pdf_dist == 10.0
        assert real_dist == 20.0  # 10 * (200/100) = 20 m

    def test_measure_distance_zero(self, measure):
        """相同点距离为0。"""
        p = Point(5, 5)
        pdf_dist, real_dist = measure.measure_distance(p, p)
        assert pdf_dist == 0.0
        assert real_dist == 0.0


class TestPathLength:
    def test_measure_path_length_two_points(self, measure):
        """两个点的路径长度等于两点距离。"""
        points = [Point(0, 0), Point(3, 4)]
        pdf_len, real_len = measure.measure_path_length(points)
        assert pdf_len == 5.0

    def test_measure_path_length_multiple_segments(self, measure):
        """多个点的折线总长。"""
        points = [Point(0, 0), Point(0, 3), Point(4, 0)]
        # 距离: 3 + sqrt(4^2+3^2)=3+5=8
        pdf_len, _ = measure.measure_path_length(points)
        assert pdf_len == 8.0

    def test_measure_path_length_calibrated(self, measure):
        """校准后实际长度缩放。"""
        measure.set_scale(0.1, "cm")
        points = [Point(0, 0), Point(10, 0)]
        _, real_len = measure.measure_path_length(points)
        assert real_len == 1.0  # 10 * 0.1

    def test_measure_path_length_less_than_two_points(self, measure):
        """少于两个点返回 0。"""
        assert measure.measure_path_length([Point(0, 0)]) == (0.0, 0.0)
        assert measure.measure_path_length([]) == (0.0, 0.0)


class TestPolygonAreaAndPerimeter:
    def test_area_simple_triangle(self, measure):
        """三角形面积计算（鞋带公式）。"""
        # 直角三角形 (0,0) (4,0) (0,3)
        pts = [Point(0, 0), Point(4, 0), Point(0, 3)]
        pdf_area, real_area = measure.measure_polygon_area(pts)
        assert pdf_area == 6.0  # 4*3/2
        assert real_area == 6.0

    def test_area_rectangle(self, measure):
        """矩形面积。"""
        pts = [Point(0, 0), Point(5, 0), Point(5, 4), Point(0, 4)]
        pdf_area, _ = measure.measure_polygon_area(pts)
        assert pdf_area == 20.0

    def test_area_with_calibration(self, measure):
        """校准后实际面积为 PDF 面积 * scale^2。"""
        measure.set_scale(2.0, "sqm")
        pts = [Point(0, 0), Point(3, 0), Point(0, 4)]
        pdf_area, real_area = measure.measure_polygon_area(pts)
        assert pdf_area == 6.0
        assert real_area == 24.0  # 6 * 4

    def test_area_less_than_three_points(self, measure):
        """少于3个点返回 0。"""
        assert measure.measure_polygon_area([Point(0, 0), Point(1, 1)]) == (0.0, 0.0)

    def test_perimeter_simple(self, measure):
        """三角形周长（含闭合边）。"""
        # 点已经闭合？我们的 points 如果不闭合，会自动闭合。
        pts = [Point(0, 0), Point(3, 0), Point(0, 4)]
        # 边: 3, 5, 4 => 周长12
        pdf_peri, _ = measure.measure_perimeter(pts)
        assert pdf_peri == 12.0

    def test_perimeter_already_closed(self, measure):
        """如果首尾相同，不会重复添加闭合边。"""
        pts = [Point(0, 0), Point(4, 0), Point(4, 3), Point(0, 3), Point(0, 0)]
        pdf_peri, _ = measure.measure_perimeter(pts)
        assert pdf_peri == 14.0

    def test_perimeter_calibrated(self, measure):
        """校准后周长也缩放。"""
        measure.set_scale(0.5, "mm")
        pts = [Point(0, 0), Point(10, 0), Point(10, 10), Point(0, 10)]
        _, real = measure.measure_perimeter(pts)
        assert real == 20.0  # 40 * 0.5