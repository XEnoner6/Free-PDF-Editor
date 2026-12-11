"""
打印对话框：提供打印范围、份数、双面、颜色模式等设置，并调用系统打印。
依赖 PyMuPDF 将 PDF 页面渲染为图像，再通过 QPrinter 输出。
"""

import logging
from typing import Optional, List

from PyQt6.QtCore import Qt, QMarginsF
from PyQt6.QtGui import QPainter, QPixmap, QImage, QPageSize, QPageLayout
from PyQt6.QtPrintSupport import QPrinter, QPrintDialog, QPrintPreviewDialog
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox,
    QSpinBox, QComboBox, QCheckBox, QPushButton, QMessageBox,
    QLabel, QLineEdit, QButtonGroup, QRadioButton,
)

import fitz  # PyMuPDF

from ..core.document import Document
from ..io_utils.print_handler import PrintHandler, PrintSettings
from ..rendering.page_renderer import PageRenderer
from ..utils.config import AppConfig

logger = logging.getLogger(__name__)


class PrintDialog(QDialog):
    """
    自定义打印对话框，使用 PrintHandler 管理设置。

    用户点击“打印”后弹出系统打印预览/打印对话框 (QPrintDialog)，
    确认后执行打印。
    """

    def __init__(self, document: Document, parent=None):
        super().__init__(parent)
        self._document = document
        # 需要 PyMuPDF 文档对象用于渲染页面
        # 假定 document 中已存储 _fitz_doc，否则需要重新打开
        self._fitz_doc: Optional[fitz.Document] = getattr(document, '_fitz_doc', None)
        if self._fitz_doc is None and document.file_path:
            try:
                self._fitz_doc = fitz.open(str(document.file_path))
                self._own_fitz = True
            except Exception as e:
                logger.error("无法打开 fitz 文档用于打印: %s", e)
                self._fitz_doc = None
        else:
            self._own_fitz = False

        self._page_renderer = PageRenderer()  # 简单创建，可重用外部 renderer
        self._print_handler = PrintHandler(document)

        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        self.setWindowTitle("打印")
        self.setMinimumWidth(450)

        main_layout = QVBoxLayout(self)

        # 打印机信息（显示当前默认打印机，实际打印时会弹出系统对话框选择）
        printer_group = QGroupBox("打印机")
        printer_layout = QFormLayout(printer_group)
        # printerName 是实例方法；默认打印机名从一个临时 QPrinter 读取
        try:
            from PyQt6.QtPrintSupport import QPrinterInfo
            name = QPrinterInfo.defaultPrinterName() or QPrinter().printerName()
        except Exception:
            name = ""
        self._printer_label = QLabel(name or "（系统默认打印机）")
        printer_layout.addRow("名称:", self._printer_label)
        main_layout.addWidget(printer_group)

        # 份数与页面范围
        range_group = QGroupBox("页面范围")
        range_layout = QFormLayout(range_group)

        self._copies_spin = QSpinBox()
        self._copies_spin.setRange(1, 999)
        self._copies_spin.setValue(1)
        range_layout.addRow("份数:", self._copies_spin)

        # 范围选择
        range_radio_layout = QVBoxLayout()
        self._all_radio = QRadioButton("全部")
        self._all_radio.setChecked(True)
        self._range_radio = QRadioButton("指定页:")
        range_radio_layout.addWidget(self._all_radio)
        range_h_layout = QHBoxLayout()
        self._from_spin = QSpinBox()
        self._from_spin.setRange(1, max(1, len(self._document.pages)))
        self._from_spin.setValue(1)
        self._from_spin.setEnabled(False)
        self._to_spin = QSpinBox()
        self._to_spin.setRange(1, max(1, len(self._document.pages)))
        self._to_spin.setValue(len(self._document.pages))
        self._to_spin.setEnabled(False)
        range_h_layout.addWidget(self._from_spin)
        range_h_layout.addWidget(QLabel("-"))
        range_h_layout.addWidget(self._to_spin)
        range_radio_layout.addLayout(range_h_layout)
        self._range_radio.toggled.connect(lambda checked: self._from_spin.setEnabled(checked))
        self._range_radio.toggled.connect(lambda checked: self._to_spin.setEnabled(checked))
        range_radio_widget = QHBoxLayout()
        range_radio_widget.addWidget(self._range_radio)
        range_radio_widget.addLayout(range_radio_layout)
        range_layout.addRow(range_radio_widget)

        main_layout.addWidget(range_group)

        # 打印选项
        options_group = QGroupBox("选项")
        options_layout = QFormLayout(options_group)

        self._duplex_check = QCheckBox("双面打印（长边翻转）")
        options_layout.addRow(self._duplex_check)

        self._color_combo = QComboBox()
        self._color_combo.addItems(["彩色", "灰度"])
        options_layout.addRow("颜色:", self._color_combo)

        self._paper_combo = QComboBox()
        # 常用纸张尺寸
        paper_sizes = ["A4", "A3", "Letter", "Legal", "B5", "自定义"]
        self._paper_combo.addItems(paper_sizes)
        options_layout.addRow("纸张:", self._paper_combo)

        self._orient_combo = QComboBox()
        self._orient_combo.addItems(["纵向", "横向"])
        options_layout.addRow("方向:", self._orient_combo)

        self._scale_check = QCheckBox("缩放以适合纸张")
        self._scale_check.setChecked(True)
        options_layout.addRow(self._scale_check)

        self._reverse_check = QCheckBox("逆序打印")
        options_layout.addRow(self._reverse_check)

        main_layout.addWidget(options_group)

        # 按钮
        btn_layout = QHBoxLayout()
        self._print_btn = QPushButton("打印...")
        self._print_btn.clicked.connect(self._on_print)
        btn_layout.addWidget(self._print_btn)

        self._preview_btn = QPushButton("预览...")
        self._preview_btn.clicked.connect(self._on_preview)
        btn_layout.addWidget(self._preview_btn)

        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self._cancel_btn)
        main_layout.addLayout(btn_layout)

    def _load_settings(self):
        """从 PrintHandler 恢复设置。"""
        settings = self._print_handler.settings
        self._copies_spin.setValue(settings.copies)
        if settings.all_pages:
            self._all_radio.setChecked(True)
        else:
            self._range_radio.setChecked(True)
            if settings.page_range:
                self._from_spin.setValue(settings.page_range[0])
                self._to_spin.setValue(settings.page_range[1])
        self._duplex_check.setChecked(settings.duplex)
        self._color_combo.setCurrentIndex(0 if settings.color_mode == "color" else 1)
        # 纸张尺寸映射
        paper_map = {
            "A4": 0, "A3": 1, "Letter": 2, "Legal": 3, "B5": 4,
        }
        self._paper_combo.setCurrentIndex(paper_map.get(settings.paper_size, 4))
        self._orient_combo.setCurrentIndex(0 if settings.orientation == "portrait" else 1)
        self._scale_check.setChecked(settings.scale_to_fit)
        self._reverse_check.setChecked(settings.reverse_order)

    def _save_settings(self):
        """将界面设置写回 PrintHandler。"""
        settings = self._print_handler.settings
        settings.copies = self._copies_spin.value()
        settings.all_pages = self._all_radio.isChecked()
        if not settings.all_pages:
            start = self._from_spin.value()
            end = self._to_spin.value()
            if start > end:
                start, end = end, start
            settings.page_range = (start, end)
        else:
            settings.page_range = None
        settings.duplex = self._duplex_check.isChecked()
        settings.color_mode = "color" if self._color_combo.currentIndex() == 0 else "grayscale"
        paper_names = ["A4", "A3", "Letter", "Legal", "B5", "custom"]
        settings.paper_size = paper_names[self._paper_combo.currentIndex()]
        settings.orientation = "portrait" if self._orient_combo.currentIndex() == 0 else "landscape"
        settings.scale_to_fit = self._scale_check.isChecked()
        settings.reverse_order = self._reverse_check.isChecked()

    def _on_print(self):
        """执行打印：弹出系统打印对话框配置打印机，然后渲染并输出。"""
        if not self._fitz_doc:
            QMessageBox.warning(self, "无法打印", "打印所需的渲染数据不可用。")
            return

        self._save_settings()

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setCopyCount(self._print_handler.settings.copies)
        # 双面
        if self._print_handler.settings.duplex:
            printer.setDuplex(QPrinter.DuplexMode.DuplexLongSide)
        else:
            printer.setDuplex(QPrinter.DuplexMode.DuplexNone)

        # 色彩模式
        if self._print_handler.settings.color_mode == "grayscale":
            printer.setColorMode(QPrinter.ColorMode.GrayScale)
        else:
            printer.setColorMode(QPrinter.ColorMode.Color)

        # 纸张与方向
        page_size = self._to_qpagesize(self._print_handler.settings.paper_size)
        orientation = QPageLayout.Orientation.Portrait if self._print_handler.settings.orientation == "portrait" else QPageLayout.Orientation.Landscape
        page_layout = QPageLayout(page_size, orientation, QMarginsF(10, 10, 10, 10), QPageLayout.Unit.Millimeter)
        printer.setPageLayout(page_layout)

        # 弹出系统打印对话框
        print_dialog = QPrintDialog(printer, self)
        if print_dialog.exec() != QPrintDialog.DialogCode.Accepted:
            return

        # 获取待打印页面索引
        indices = self._print_handler.get_page_indices()

        # 开始绘制
        painter = QPainter(printer)
        try:
            for i, page_idx in enumerate(indices):
                if i > 0:
                    printer.newPage()
                # 渲染 PDF 页面为图像
                fitz_page = self._fitz_doc.load_page(page_idx)
                if fitz_page is None:
                    continue
                # 计算缩放：使 PDF 页面尽可能填充打印区域
                paper_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
                # 我们使用 PageRenderer 渲染，但需要指定缩放因子。
                # 简单起见，直接获取 fitz_page 的像素图并设置缩放使其适应纸张可打印区域。
                # 获取页面原始尺寸（points）
                pdf_rect = fitz_page.rect  # 坐标 x0,y0,x1,y1
                pdf_w = pdf_rect.width
                pdf_h = pdf_rect.height
                # 打印机可打印区域（像素）
                paint_rect = printer.pageRect(QPrinter.Unit.Point)
                # 缩放以适合纸张
                zoom_w = paint_rect.width() / pdf_w if pdf_w > 0 else 1
                zoom_h = paint_rect.height() / pdf_h if pdf_h > 0 else 1
                zoom = min(zoom_w, zoom_h) if self._print_handler.settings.scale_to_fit else 1.0
                mat = fitz.Matrix(zoom, zoom)
                pix = fitz_page.get_pixmap(matrix=mat, alpha=False)
                img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888)
                # 绘制图像
                painter.drawImage(0, 0, img)
        except Exception as e:
            logger.exception("打印过程中出错: %s", e)
            QMessageBox.critical(self, "打印失败", str(e))
        finally:
            painter.end()

        self.accept()  # 关闭对话框

    def _on_preview(self):
        """打印预览（简化：仅弹出预览对话框，使用 QPrintPreviewDialog）。"""
        if not self._fitz_doc:
            QMessageBox.warning(self, "无法预览", "预览所需的渲染数据不可用。")
            return

        self._save_settings()

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        preview = QPrintPreviewDialog(printer, self)
        preview.paintRequested.connect(self._preview_paint_request)
        preview.exec()

    def _preview_paint_request(self, printer: QPrinter):
        """预览绘制回调。"""
        self._save_settings()
        painter = QPainter(printer)
        try:
            indices = self._print_handler.get_page_indices()
            for i, page_idx in enumerate(indices):
                if i > 0:
                    printer.newPage()
                fitz_page = self._fitz_doc.load_page(page_idx)
                if not fitz_page:
                    continue
                pdf_rect = fitz_page.rect
                paint_rect = printer.pageRect(QPrinter.Unit.Point)
                zoom_w = paint_rect.width() / pdf_rect.width if pdf_rect.width > 0 else 1
                zoom_h = paint_rect.height() / pdf_rect.height if pdf_rect.height > 0 else 1
                zoom = min(zoom_w, zoom_h) if self._print_handler.settings.scale_to_fit else 1.0
                mat = fitz.Matrix(zoom, zoom)
                pix = fitz_page.get_pixmap(matrix=mat, alpha=False)
                img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888)
                painter.drawImage(0, 0, img)
        except Exception as e:
            logger.exception("打印预览失败: %s", e)
        finally:
            painter.end()

    def _to_qpagesize(self, paper_name: str) -> QPageSize:
        """将纸张名称转换为 QPageSize 对象。"""
        mapping = {
            "A4": QPageSize(QPageSize.PageSizeId.A4),
            "A3": QPageSize(QPageSize.PageSizeId.A3),
            "Letter": QPageSize(QPageSize.PageSizeId.Letter),
            "Legal": QPageSize(QPageSize.PageSizeId.Legal),
            "B5": QPageSize(QPageSize.PageSizeId.B5),
        }
        return mapping.get(paper_name, QPageSize(QPageSize.PageSizeId.A4))

    def closeEvent(self, event):
        """关闭对话框时释放临时 fitz 文档。"""
        if self._own_fitz and self._fitz_doc:
            self._fitz_doc.close()
        super().closeEvent(event)