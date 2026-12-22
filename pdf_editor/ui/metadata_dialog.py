"""
文档属性对话框（对应 WPS / Office 的“文件 → 属性”）。
"""

from PyQt6.QtWidgets import (
    QDialog, QFormLayout, QLineEdit, QDialogButtonBox, QVBoxLayout, QLabel,
)

from ..core.metadata import (
    FIELD_TITLE, FIELD_AUTHOR, FIELD_SUBJECT, FIELD_KEYWORDS,
    FIELD_CREATOR, FIELD_PRODUCER,
)

_FIELDS = [
    (FIELD_TITLE, "标题"),
    (FIELD_AUTHOR, "作者"),
    (FIELD_SUBJECT, "主题"),
    (FIELD_KEYWORDS, "关键词"),
    (FIELD_CREATOR, "创建程序"),
    (FIELD_PRODUCER, "PDF 生成器"),
]


class MetadataDialog(QDialog):
    """查看和编辑文档的标题、作者等信息。"""

    def __init__(self, metadata_editor, parent=None):
        super().__init__(parent)
        self.setWindowTitle("文档属性")
        self.setMinimumWidth(420)
        self._editor = metadata_editor

        try:
            current = metadata_editor.get_all_metadata()
        except Exception:
            current = {}

        layout = QVBoxLayout(self)
        doc = getattr(metadata_editor, "document", None)
        if doc is not None:
            path = str(doc.file_path) if doc.file_path else "（未保存）"
            info = QLabel(f"文件：{path}\n页数：{doc.page_count}")
            info.setWordWrap(True)
            layout.addWidget(info)

        form = QFormLayout()
        self._edits = {}
        for key, label in _FIELDS:
            edit = QLineEdit(current.get(key, ""))
            self._edits[key] = edit
            form.addRow(f"{label}：", edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._original = {k: current.get(k, "") for k, _ in _FIELDS}

    def _apply(self):
        changed = {}
        for key, edit in self._edits.items():
            value = edit.text().strip()
            if value != self._original.get(key, ""):
                changed[key] = value
        if changed:
            self._editor.set_fields(changed)    # 一次改完，撤销一步就全部还原
        self.accept()
