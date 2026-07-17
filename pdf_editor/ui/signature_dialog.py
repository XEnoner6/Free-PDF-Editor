"""
签名管理对话框：提供签名域的状态查看、签名、清除、验证功能。
"""

import logging
from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal, QSize
from PyQt6.QtGui import QPixmap, QColor
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGroupBox, QFormLayout,
    QLabel, QLineEdit, QPushButton, QMessageBox, QFileDialog,
    QFrame, QDialogButtonBox, QScrollArea
)

from ..core.content_items import FormFieldItem
from ..core.signature import SignatureManager, SignatureInfo

logger = logging.getLogger(__name__)


class SignatureDialog(QDialog):
    """
    用于管理签名的对话框。

    需要传入 SignatureManager 实例以及可选的当前签名域。
    若未提供签名域，只能查看说明或创建新域（通过信号请求），此处仅接受已存在的域。
    """

    # 请求创建新签名域信号（如果对话框允许创建，可发射）
    create_signature_requested = pyqtSignal(str, object)  # 名称, 位置?

    def __init__(self, manager: SignatureManager, signature_item: Optional[FormFieldItem] = None,
                 parent=None):
        super().__init__(parent)
        self._manager = manager
        self._item = signature_item

        self._init_ui()
        self._refresh()

    def _init_ui(self):
        self.setWindowTitle("签名管理")
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)

        # 当前签名域信息
        info_group = QGroupBox("签名域")
        info_layout = QFormLayout(info_group)
        self._field_name_label = QLabel("-")
        info_layout.addRow("域名:", self._field_name_label)
        self._status_label = QLabel("未签名")
        info_layout.addRow("状态:", self._status_label)
        layout.addWidget(info_group)

        # 签名详情与输入
        detail_group = QGroupBox("签名信息")
        detail_layout = QFormLayout(detail_group)

        self._signer_edit = QLineEdit()
        self._signer_edit.setPlaceholderText("签名者姓名")
        detail_layout.addRow("签名者:", self._signer_edit)

        self._reason_edit = QLineEdit()
        self._reason_edit.setPlaceholderText("签名原因（可选）")
        detail_layout.addRow("原因:", self._reason_edit)

        self._location_edit = QLineEdit()
        self._location_edit.setPlaceholderText("位置（可选）")
        detail_layout.addRow("位置:", self._location_edit)

        self._contact_edit = QLineEdit()
        self._contact_edit.setPlaceholderText("联系方式（可选）")
        detail_layout.addRow("联系方式:", self._contact_edit)

        # 外观图章
        self._stamp_label = QLabel()
        self._stamp_label.setFixedSize(120, 80)
        self._stamp_label.setStyleSheet("border: 1px solid gray;")
        self._stamp_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stamp_label.setText("无外观图章")
        self._stamp_data: Optional[bytes] = None
        stamp_layout = QHBoxLayout()
        stamp_layout.addWidget(self._stamp_label)
        self._select_stamp_btn = QPushButton("选择图章图片...")
        self._select_stamp_btn.clicked.connect(self._select_stamp)
        stamp_layout.addWidget(self._select_stamp_btn)
        detail_layout.addRow("外观图章:", stamp_layout)

        layout.addWidget(detail_group)

        # 验证结果
        self._verify_result_label = QLabel("")
        layout.addWidget(self._verify_result_label)

        # 按钮
        btn_layout = QHBoxLayout()
        self._sign_btn = QPushButton("签名")
        self._sign_btn.clicked.connect(self._sign)
        btn_layout.addWidget(self._sign_btn)

        self._clear_btn = QPushButton("清除签名")
        self._clear_btn.clicked.connect(self._clear)
        btn_layout.addWidget(self._clear_btn)

        self._verify_btn = QPushButton("验证签名")
        self._verify_btn.clicked.connect(self._verify)
        btn_layout.addWidget(self._verify_btn)

        btn_layout.addStretch()
        self._close_btn = QPushButton("关闭")
        self._close_btn.clicked.connect(self.close)
        btn_layout.addWidget(self._close_btn)

        layout.addLayout(btn_layout)

        self._update_button_states()

    def set_signature_item(self, item: FormFieldItem):
        """从外部更新签名域，并刷新显示。"""
        self._item = item
        self._refresh()

    def _refresh(self):
        """根据当前签名域刷新所有显示。"""
        if self._item is None:
            self._field_name_label.setText("未选择")
            self._status_label.setText("-")
            self._signer_edit.clear()
            self._reason_edit.clear()
            self._location_edit.clear()
            self._contact_edit.clear()
            self._stamp_label.setText("无外观图章")
            self._stamp_data = None
            self._verify_result_label.clear()
            self._update_button_states()
            return

        self._field_name_label.setText(self._item.field_name)
        info = self._manager.get_signature_info(self._item)
        if info and info.signed:
            self._status_label.setText(f"已签名 ({info.signer})")
            self._signer_edit.setText(info.signer)
            self._reason_edit.setText(info.reason)
            self._location_edit.setText(info.location)
            self._contact_edit.setText(info.contact)
            if info.appearance_image:
                pix = QPixmap()
                pix.loadFromData(info.appearance_image)
                self._stamp_label.setPixmap(pix.scaled(
                    self._stamp_label.size(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation))
                self._stamp_data = info.appearance_image
            else:
                self._stamp_label.setText("无外观图章")
                self._stamp_data = None
        else:
            self._status_label.setText("未签名")
            self._signer_edit.clear()
            self._reason_edit.clear()
            self._location_edit.clear()
            self._contact_edit.clear()
            self._stamp_label.setText("无外观图章")
            self._stamp_data = None
        self._verify_result_label.clear()
        self._update_button_states()

    def _update_button_states(self):
        has_item = self._item is not None
        info = self._manager.get_signature_info(self._item) if has_item else None
        signed = info.signed if info else False

        self._sign_btn.setEnabled(has_item and not signed)
        self._clear_btn.setEnabled(has_item and signed)
        self._verify_btn.setEnabled(has_item and signed)
        self._select_stamp_btn.setEnabled(has_item and not signed)

    def _select_stamp(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择外观图章图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.bmp)"
        )
        if file_path:
            try:
                with open(file_path, "rb") as f:
                    data = f.read()
                pix = QPixmap()
                pix.loadFromData(data)
                if not pix.isNull():
                    self._stamp_data = data
                    self._stamp_label.setPixmap(pix.scaled(
                        self._stamp_label.size(), Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation))
                else:
                    QMessageBox.warning(self, "无效图片", "无法加载所选图片。")
            except Exception as e:
                QMessageBox.critical(self, "错误", f"读取图片失败: {e}")

    def _sign(self):
        if self._item is None:
            return
        signer = self._signer_edit.text().strip()
        if not signer:
            QMessageBox.warning(self, "输入错误", "请输入签名者姓名。")
            return
        reason = self._reason_edit.text().strip()
        location = self._location_edit.text().strip()
        contact = self._contact_edit.text().strip()
        try:
            self._manager.sign_field(
                self._item,
                signer=signer,
                reason=reason,
                location=location,
                contact=contact,
                appearance_image=self._stamp_data,
            )
            self._refresh()
            QMessageBox.information(self, "签名成功", f"已由 {signer} 签名。")
        except Exception as e:
            QMessageBox.critical(self, "签名失败", str(e))

    def _clear(self):
        if self._item is None:
            return
        ret = QMessageBox.question(
            self, "确认", "确定要清除该签名吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ret == QMessageBox.StandardButton.Yes:
            try:
                self._manager.clear_signature(self._item)
                self._refresh()
            except Exception as e:
                QMessageBox.critical(self, "错误", f"清除签名失败: {e}")

    def _verify(self):
        if self._item is None:
            return
        try:
            valid, msg = self._manager.verify_signature(self._item)
            if valid:
                self._verify_result_label.setStyleSheet("color: green;")
            else:
                self._verify_result_label.setStyleSheet("color: red;")
            self._verify_result_label.setText(msg)
        except Exception as e:
            QMessageBox.critical(self, "验证错误", str(e))