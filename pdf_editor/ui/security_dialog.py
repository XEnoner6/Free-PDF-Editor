"""
文档加密对话框（对应 WPS “保护 → 文档加密”）。
设置在下次保存时生效。
"""

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QGroupBox, QCheckBox, QLineEdit,
    QComboBox, QDialogButtonBox, QMessageBox, QLabel,
)


class SecurityDialog(QDialog):
    def __init__(self, security_manager, parent=None):
        super().__init__(parent)
        self.setWindowTitle("文档加密")
        self.setMinimumWidth(420)
        self._mgr = security_manager
        s = security_manager.get_settings()

        layout = QVBoxLayout(self)

        self.open_pwd_box = QGroupBox("设置打开密码")
        self.open_pwd_box.setCheckable(True)
        self.open_pwd_box.setChecked(bool(s.enabled and s.user_password))
        f1 = QFormLayout(self.open_pwd_box)
        self.user_pwd = QLineEdit(s.user_password)
        self.user_pwd.setEchoMode(QLineEdit.EchoMode.Password)
        self.user_pwd2 = QLineEdit(s.user_password)
        self.user_pwd2.setEchoMode(QLineEdit.EchoMode.Password)
        f1.addRow("密码：", self.user_pwd)
        f1.addRow("确认密码：", self.user_pwd2)
        layout.addWidget(self.open_pwd_box)

        self.perm_box = QGroupBox("设置编辑及页面提取权限")
        self.perm_box.setCheckable(True)
        self.perm_box.setChecked(bool(s.enabled and s.owner_password))
        f2 = QFormLayout(self.perm_box)
        self.owner_pwd = QLineEdit(s.owner_password)
        self.owner_pwd.setEchoMode(QLineEdit.EchoMode.Password)
        self.owner_pwd2 = QLineEdit(s.owner_password)
        self.owner_pwd2.setEchoMode(QLineEdit.EchoMode.Password)
        f2.addRow("权限密码：", self.owner_pwd)
        f2.addRow("确认密码：", self.owner_pwd2)
        self.allow_print = QCheckBox("允许打印")
        self.allow_print.setChecked(s.allow_print)
        self.allow_modify = QCheckBox("允许修改内容")
        self.allow_modify.setChecked(s.allow_modify)
        self.allow_copy = QCheckBox("允许复制文字和图片")
        self.allow_copy.setChecked(s.allow_copy)
        self.allow_annotate = QCheckBox("允许添加批注")
        self.allow_annotate.setChecked(s.allow_annotate)
        for cb in (self.allow_print, self.allow_modify, self.allow_copy, self.allow_annotate):
            f2.addRow(cb)
        layout.addWidget(self.perm_box)

        f3 = QFormLayout()
        self.level = QComboBox()
        self.level.addItems(["256-bit AES", "128-bit AES", "128-bit RC4", "40-bit RC4"])
        self.level.setCurrentText(s.encryption_level)
        f3.addRow("加密方式：", self.level)
        layout.addLayout(f3)

        hint = QLabel("设置将在保存文档时生效。请牢记密码，忘记后无法找回。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#666;")
        layout.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _apply(self):
        use_user = self.open_pwd_box.isChecked()
        use_owner = self.perm_box.isChecked()
        if use_user and self.user_pwd.text() != self.user_pwd2.text():
            QMessageBox.warning(self, "文档加密", "两次输入的打开密码不一致。")
            return
        if use_owner and self.owner_pwd.text() != self.owner_pwd2.text():
            QMessageBox.warning(self, "文档加密", "两次输入的权限密码不一致。")
            return
        if (use_user and not self.user_pwd.text()) or (use_owner and not self.owner_pwd.text()):
            QMessageBox.warning(self, "文档加密", "密码不能为空。")
            return

        if not use_user and not use_owner:
            self._mgr.remove_passwords()
            self.accept()
            return

        self._mgr.set_passwords(
            user_password=self.user_pwd.text() if use_user else "",
            owner_password=self.owner_pwd.text() if use_owner else "",
        )
        self._mgr.set_encryption_level(self.level.currentText())
        self._mgr.set_permissions(
            allow_print=self.allow_print.isChecked(),
            allow_modify=self.allow_modify.isChecked(),
            allow_copy=self.allow_copy.isChecked(),
            allow_annotate=self.allow_annotate.isChecked(),
        )
        self._mgr.enable_encryption(True)
        self.accept()
