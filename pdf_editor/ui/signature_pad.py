"""
创建手写签名（WPS 式“签名”）：手写、输入姓名、导入图片三种方式，得到透明背景的 PNG。

注意：这里的签名是放在页面上的一张签名图片，不是带证书的数字签名。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional, Tuple

from PyQt6.QtCore import Qt, QPointF, QRectF, QSize, QBuffer, QIODevice
from PyQt6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QIcon, QImage, QPainter, QPainterPath,
    QPen, QPixmap,
)
from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton,
    QSlider, QTabWidget, QVBoxLayout, QWidget,
)

from ..core.signature_store import SignatureStore, smooth_stroke, strokes_bounds, thin_points

logger = logging.getLogger(__name__)

PEN_COLORS = [("黑色", (0.05, 0.05, 0.05)), ("蓝色", (0.10, 0.25, 0.75)), ("红色", (0.80, 0.10, 0.10))]
PEN_WIDTHS = [("细", 2.0), ("中", 3.2), ("粗", 5.0)]

# 常见的手写 / 楷书风格字体（有哪个用哪个，都没有就用系统默认字体）
HANDWRITING_FONTS = [
    "华文行楷", "STXingkai", "Xingkai SC", "华文新魏", "STXinwei", "方正舒体", "FZShuTi",
    "方正静蕾简体", "Hannotate SC", "Libian SC", "华文楷体", "STKaiti", "Kaiti SC", "楷体", "KaiTi",
    "AR PL UKai CN", "AR PL UKai TW", "AR PL New Kai",
    "Segoe Script", "Ink Free", "Lucida Handwriting", "Brush Script MT", "Bradley Hand",
    "Snell Roundhand", "Freestyle Script", "Mistral", "Comic Sans MS",
]


def _qcolor(rgb) -> QColor:
    return QColor.fromRgbF(*[max(0.0, min(1.0, float(c))) for c in rgb[:3]])


def image_to_png(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data().data())


def trim_transparent(img: QImage, pad: int = 4) -> QImage:
    """裁掉四周完全透明的部分。"""
    if img.isNull():
        return img
    w, h = img.width(), img.height()
    img = img.convertToFormat(QImage.Format.Format_ARGB32)
    xs, ys = [], []
    step = max(1, int((w * h / 60000.0) ** 0.5))
    for y in range(0, h, step):
        for x in range(0, w, step):
            if img.pixelColor(x, y).alpha() > 8:
                xs.append(x)
                ys.append(y)
    if not xs:
        return img
    x0, x1 = max(0, min(xs) - pad - step), min(w - 1, max(xs) + pad + step)
    y0, y1 = max(0, min(ys) - pad - step), min(h - 1, max(ys) + pad + step)
    return img.copy(x0, y0, x1 - x0 + 1, y1 - y0 + 1)


def remove_white_qimage(img: QImage, threshold: int = 225, soft: int = 25) -> QImage:
    """没有 Pillow 时的去白底（慢一些，先缩小到 800 像素以内）。"""
    if max(img.width(), img.height()) > 800:
        img = img.scaled(800, 800, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    img = img.convertToFormat(QImage.Format.Format_ARGB32)
    lo = max(0, threshold - soft)
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            g = int(0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())
            if g >= threshold:
                a = 0
            elif g <= lo:
                a = c.alpha()
            else:
                a = int(c.alpha() * (threshold - g) / max(1, threshold - lo))
            c.setAlpha(a)
            img.setPixelColor(x, y, c)
    return trim_transparent(img)


# ----------------------------------------------------------------------
# 手写板
# ----------------------------------------------------------------------
class SignaturePad(QWidget):
    """用鼠标（或手写笔）写签名。笔画经过平滑，导出时裁掉空白。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(460, 180)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_StaticContents)
        self.strokes: List[List[Tuple[float, float]]] = []
        self._current: Optional[List[Tuple[float, float]]] = None
        self.color = PEN_COLORS[0][1]
        self.width_px = PEN_WIDTHS[1][1]

    def is_empty(self) -> bool:
        return not self.strokes

    def clear(self):
        self.strokes = []
        self._current = None
        self.update()

    def undo_stroke(self):
        if self.strokes:
            self.strokes.pop()
            self.update()

    def set_color(self, rgb):
        self.color = rgb
        self.update()

    def set_pen_width(self, w: float):
        self.width_px = float(w)
        self.update()

    # 鼠标
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            p = e.position()
            self._current = [(p.x(), p.y())]
            self.strokes.append(self._current)
            self.update()

    def mouseMoveEvent(self, e):
        if self._current is not None:
            p = e.position()
            self._current.append((p.x(), p.y()))
            self.update()

    def mouseReleaseEvent(self, e):
        if self._current is not None and e.button() == Qt.MouseButton.LeftButton:
            self._current = None
            self.update()

    # 绘制
    @staticmethod
    def _path(points) -> QPainterPath:
        pts = smooth_stroke(thin_points(points, 1.2), 2)
        path = QPainterPath()
        if not pts:
            return path
        path.moveTo(QPointF(*pts[0]))
        if len(pts) == 1:
            path.lineTo(QPointF(pts[0][0] + 0.1, pts[0][1]))
        for x, y in pts[1:]:
            path.lineTo(QPointF(x, y))
        return path

    def _paint_strokes(self, painter: QPainter, scale: float = 1.0, dx: float = 0.0, dy: float = 0.0):
        painter.save()
        painter.translate(dx, dy)
        painter.scale(scale, scale)
        # 坐标已放大，线宽按未放大的值设即可
        painter.setPen(QPen(_qcolor(self.color), self.width_px, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for s in self.strokes:
            painter.drawPath(self._path(s))
        painter.restore()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(255, 255, 255))
        # 签名基线
        p.setPen(QPen(QColor(200, 200, 200), 1, Qt.PenStyle.DashLine))
        y = int(self.height() * 0.72)
        p.drawLine(24, y, self.width() - 24, y)
        if not self.strokes:
            p.setPen(QColor(170, 170, 170))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "在这里按住鼠标写下签名")
        self._paint_strokes(p)
        p.setPen(QPen(QColor(190, 190, 190)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()

    def to_png(self, scale: float = 3.0) -> Optional[bytes]:
        b = strokes_bounds(self.strokes, pad=self.width_px * 1.5 + 2)
        if b is None:
            return None
        x0, y0, x1, y1 = b
        w = max(1, int((x1 - x0) * scale))
        h = max(1, int((y1 - y0) * scale))
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_strokes(p, scale, -x0 * scale, -y0 * scale)
        p.end()
        return image_to_png(img)


# ----------------------------------------------------------------------
# 创建签名对话框
# ----------------------------------------------------------------------
class CreateSignatureDialog(QDialog):
    """创建签名：手写 / 输入 / 图片。确定后 png_bytes 为透明背景 PNG。"""

    def __init__(self, parent=None, save_default: bool = True):
        super().__init__(parent)
        self.setWindowTitle("创建签名")
        self.png_bytes: Optional[bytes] = None
        self._image_png: Optional[bytes] = None
        self._image_src: Optional[bytes] = None
        lay = QVBoxLayout(self)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_draw_tab(), "手写")
        self.tabs.addTab(self._build_type_tab(), "输入")
        self.tabs.addTab(self._build_image_tab(), "图片")
        lay.addWidget(self.tabs)

        note = QLabel("签名会作为图片放到页面上，可以拖动、缩放。这不是带证书的数字签名。")
        note.setStyleSheet("color:#777;")
        note.setWordWrap(True)
        lay.addWidget(note)

        self.save_check = QCheckBox("保存为常用签名，下次直接使用")
        self.save_check.setChecked(save_default)
        lay.addWidget(self.save_check)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    # 共用：颜色按钮
    def _color_row(self, on_pick) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("颜色："))
        group = QButtonGroup(self)
        for i, (name, rgb) in enumerate(PEN_COLORS):
            b = QRadioButton(name)
            pm = QPixmap(12, 12)
            pm.fill(_qcolor(rgb))
            b.setIcon(QIcon(pm))
            b.setChecked(i == 0)
            b.toggled.connect(lambda on, c=rgb: on and on_pick(c))
            group.addButton(b)
            row.addWidget(b)
        return row

    # 手写
    def _build_draw_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.pad = SignaturePad()
        lay.addWidget(self.pad, 1)
        row = self._color_row(self.pad.set_color)
        row.addSpacing(16)
        row.addWidget(QLabel("粗细："))
        self.width_combo = QComboBox()
        for name, width in PEN_WIDTHS:
            self.width_combo.addItem(name, width)
        self.width_combo.setCurrentIndex(1)
        self.width_combo.currentIndexChanged.connect(
            lambda _i: self.pad.set_pen_width(self.width_combo.currentData()))
        row.addWidget(self.width_combo)
        row.addStretch(1)
        undo = QPushButton("撤销一笔")
        undo.clicked.connect(self.pad.undo_stroke)
        clear = QPushButton("清除")
        clear.clicked.connect(self.pad.clear)
        row.addWidget(undo)
        row.addWidget(clear)
        lay.addLayout(row)
        return w

    # 输入
    def _build_type_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QHBoxLayout()
        form.addWidget(QLabel("姓名："))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("输入你的姓名")
        form.addWidget(self.name_edit, 1)
        lay.addLayout(form)
        frow = QHBoxLayout()
        frow.addWidget(QLabel("字体："))
        self.font_combo = QComboBox()
        families = set(QFontDatabase.families())
        found = [f for f in HANDWRITING_FONTS if f in families]
        for f in found:
            self.font_combo.addItem(f, f)
        self.font_combo.addItem("系统默认字体", "")
        frow.addWidget(self.font_combo, 1)
        lay.addLayout(frow)
        if not found:
            tip = QLabel("没有找到手写风格的字体，将用系统默认字体（安装“华文行楷”“楷体”等字体后可选用）。")
            tip.setWordWrap(True)
            tip.setStyleSheet("color:#777;")
            lay.addWidget(tip)
        self._type_color = PEN_COLORS[0][1]
        lay.addLayout(self._color_row(self._set_type_color))
        self.type_preview = QLabel()
        self.type_preview.setMinimumSize(460, 130)
        self.type_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.type_preview.setStyleSheet("background:white;border:1px solid #ccc;")
        lay.addWidget(self.type_preview, 1)
        self.name_edit.textChanged.connect(self._update_type_preview)
        self.font_combo.currentIndexChanged.connect(self._update_type_preview)
        self._update_type_preview()
        return w

    def _set_type_color(self, rgb):
        self._type_color = rgb
        self._update_type_preview()

    def _render_name(self, px: int = 120) -> Optional[QImage]:
        text = self.name_edit.text().strip()
        if not text:
            return None
        font = QFont(self.font_combo.currentData() or QFont().family())
        font.setPixelSize(px)
        fm = QFontMetricsF(font)
        br = fm.tightBoundingRect(text)
        pad = px * 0.15
        w = int(max(fm.horizontalAdvance(text), br.width()) + pad * 2 + px * 0.3)
        h = int(fm.height() + pad * 2)
        img = QImage(max(1, w), max(1, h), QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setFont(font)
        p.setPen(_qcolor(self._type_color))
        p.drawText(QPointF(pad, pad + fm.ascent()), text)
        p.end()
        # 按字形的实际范围裁掉空白（手写字体常有很大的上下留白）
        tight = br.translated(pad, pad + fm.ascent()).adjusted(-px * 0.06, -px * 0.06, px * 0.06, px * 0.06)
        tight = tight.intersected(QRectF(0, 0, img.width(), img.height()))
        if tight.width() >= 2 and tight.height() >= 2:
            img = img.copy(tight.toAlignedRect())
        return img

    def _update_type_preview(self):
        img = self._render_name(72)
        if img is None:
            self.type_preview.setText("预览")
            return
        pm = QPixmap.fromImage(img)
        size = self.type_preview.size() - QSize(20, 20)
        if pm.width() > size.width() or pm.height() > size.height():
            pm = pm.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.type_preview.setPixmap(pm)

    # 图片
    def _build_image_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        pick = QPushButton("选择图片...")
        pick.clicked.connect(self._pick_image)
        row.addWidget(pick)
        self.remove_bg_check = QCheckBox("去掉白色背景")
        self.remove_bg_check.setChecked(True)
        self.remove_bg_check.toggled.connect(lambda _v: self._process_image())
        row.addWidget(self.remove_bg_check)
        row.addWidget(QLabel("强度："))
        self.bg_slider = QSlider(Qt.Orientation.Horizontal)
        self.bg_slider.setRange(150, 250)
        self.bg_slider.setValue(225)
        self.bg_slider.setFixedWidth(120)
        self.bg_slider.setToolTip("越往左，去掉的浅色越多")
        self.bg_slider.sliderReleased.connect(self._process_image)
        row.addWidget(self.bg_slider)
        row.addStretch(1)
        lay.addLayout(row)
        self.image_preview = QLabel("可以用手机拍下纸上的签名，再选这张照片")
        self.image_preview.setMinimumSize(460, 160)
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 棋盘格背景，透明部分一目了然
        self.image_preview.setStyleSheet(
            "QLabel{border:1px solid #ccc;color:#888;background-color:#f4f4f4;}")
        lay.addWidget(self.image_preview, 1)
        return w

    def _pick_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择签名图片", "",
                                              "图片 (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
        if not path:
            return
        try:
            self._image_src = Path(path).read_bytes()
        except OSError as e:
            QMessageBox.warning(self, "签名", f"读取图片失败：{e}")
            return
        self._process_image()

    def _process_image(self):
        if not self._image_src:
            return
        data = self._image_src
        png = None
        if self.remove_bg_check.isChecked():
            try:
                from ..core.signature_store import remove_background
                png = remove_background(data, threshold=self.bg_slider.value())
            except ImportError:
                img = QImage()
                if img.loadFromData(data):
                    png = image_to_png(remove_white_qimage(img, self.bg_slider.value()))
            except Exception as e:
                logger.warning("去除背景失败: %s", e)
        if png is None:
            img = QImage()
            if not img.loadFromData(data) or img.isNull():
                QMessageBox.warning(self, "签名", "无法读取这张图片。")
                self._image_src = None
                return
            if max(img.width(), img.height()) > 1600:
                img = img.scaled(1600, 1600, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            png = image_to_png(img)
        self._image_png = png
        pm = QPixmap()
        pm.loadFromData(png)
        size = self.image_preview.size() - QSize(20, 20)
        self.image_preview.setPixmap(pm.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))

    # 确定
    def _accept(self):
        tab = self.tabs.currentIndex()
        png = None
        if tab == 0:
            if self.pad.is_empty():
                QMessageBox.information(self, "创建签名", "请先在框里写下签名。")
                return
            png = self.pad.to_png()
        elif tab == 1:
            img = self._render_name(120)
            if img is None:
                QMessageBox.information(self, "创建签名", "请输入姓名。")
                return
            png = image_to_png(img)
        else:
            if not self._image_png:
                QMessageBox.information(self, "创建签名", "请先选择一张签名图片。")
                return
            png = self._image_png
        if not png:
            return
        self.png_bytes = png
        self.accept()


# ----------------------------------------------------------------------
# 常用签名管理
# ----------------------------------------------------------------------
class SignatureManagerDialog(QDialog):
    """常用签名：选一个使用，或删除、新建。"""

    def __init__(self, store: SignatureStore, parent=None):
        super().__init__(parent)
        self.setWindowTitle("常用签名")
        self.store = store
        self.chosen: Optional[bytes] = None
        self.chosen_path: Optional[Path] = None
        lay = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(180, 70))
        self.list.setGridSize(QSize(200, 96))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setMinimumSize(440, 240)
        self.list.itemDoubleClicked.connect(lambda _it: self._use())
        lay.addWidget(self.list, 1)
        self.empty_label = QLabel("还没有常用签名，点“新建签名”创建一个。")
        self.empty_label.setStyleSheet("color:#777;")
        lay.addWidget(self.empty_label)
        row = QHBoxLayout()
        new_btn = QPushButton("新建签名...")
        new_btn.clicked.connect(self._new)
        del_btn = QPushButton("删除")
        del_btn.clicked.connect(self._delete)
        use_btn = QPushButton("使用")
        use_btn.setDefault(True)
        use_btn.clicked.connect(self._use)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        row.addWidget(new_btn)
        row.addWidget(del_btn)
        row.addStretch(1)
        row.addWidget(use_btn)
        row.addWidget(close_btn)
        lay.addLayout(row)
        self._reload()

    def _reload(self):
        self.list.clear()
        for path in self.store.list():
            pm = QPixmap(str(path))
            if pm.isNull():
                continue
            canvas = QPixmap(180, 70)
            canvas.fill(QColor(255, 255, 255))
            p = QPainter(canvas)
            scaled = pm.scaled(170, 60, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap((180 - scaled.width()) // 2, (70 - scaled.height()) // 2, scaled)
            p.end()
            item = QListWidgetItem(QIcon(canvas), "")
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            item.setToolTip(path.stem)
            self.list.addItem(item)
        self.empty_label.setVisible(self.list.count() == 0)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _current_path(self) -> Optional[Path]:
        item = self.list.currentItem()
        return Path(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    def _new(self):
        dlg = CreateSignatureDialog(self, save_default=True)
        dlg.save_check.setChecked(True)
        dlg.save_check.setEnabled(False)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.png_bytes:
            try:
                self.store.add(dlg.png_bytes)
            except OSError as e:
                QMessageBox.warning(self, "常用签名", f"保存签名失败：{e}")
            self._reload()

    def _delete(self):
        path = self._current_path()
        if path is None:
            return
        if QMessageBox.question(self, "常用签名", "删除这个常用签名吗？") != QMessageBox.StandardButton.Yes:
            return
        self.store.delete(path)
        self._reload()

    def _use(self):
        path = self._current_path()
        if path is None:
            return
        try:
            self.chosen = path.read_bytes()
            self.chosen_path = path
        except OSError as e:
            QMessageBox.warning(self, "常用签名", f"读取签名失败：{e}")
            return
        self.accept()


def signature_icon(path, size: QSize = QSize(96, 32)) -> QIcon:
    pm = QPixmap(str(path))
    if pm.isNull():
        return QIcon()
    canvas = QPixmap(size)
    canvas.fill(Qt.GlobalColor.white)
    p = QPainter(canvas)
    scaled = pm.scaled(size.width() - 4, size.height() - 4, Qt.AspectRatioMode.KeepAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    p.drawPixmap((size.width() - scaled.width()) // 2, (size.height() - scaled.height()) // 2, scaled)
    p.end()
    return QIcon(canvas)


__all__ = ["SignaturePad", "CreateSignatureDialog", "SignatureManagerDialog", "signature_icon"]
