"""
国际化（i18n）支持模块：提供多语言文本管理。
内置简体中文与英语翻译，可通过配置文件切换。
使用单例模式便于全局访问。
"""

from typing import Dict, Optional, Any

# 默认语言代码
DEFAULT_LANGUAGE = "zh_CN"

# ----------------------------------------------------------------------
# 内置翻译字典：结构 { key: { lang_code: text } }
# 若某种语言未定义则回退到键本身
# ----------------------------------------------------------------------
_TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "app.title": {"zh_CN": "PDF 编辑器", "en_US": "PDF Editor"},
    "file": {"zh_CN": "文件", "en_US": "File"},
    "edit": {"zh_CN": "编辑", "en_US": "Edit"},
    "view": {"zh_CN": "视图", "en_US": "View"},
    "insert": {"zh_CN": "插入", "en_US": "Insert"},
    "tools": {"zh_CN": "工具", "en_US": "Tools"},
    "help": {"zh_CN": "帮助", "en_US": "Help"},
    "new": {"zh_CN": "新建", "en_US": "New"},
    "open": {"zh_CN": "打开", "en_US": "Open"},
    "save": {"zh_CN": "保存", "en_US": "Save"},
    "save_as": {"zh_CN": "另存为", "en_US": "Save As"},
    "close": {"zh_CN": "关闭", "en_US": "Close"},
    "print": {"zh_CN": "打印", "en_US": "Print"},
    "exit": {"zh_CN": "退出", "en_US": "Exit"},
    "undo": {"zh_CN": "撤销", "en_US": "Undo"},
    "redo": {"zh_CN": "重做", "en_US": "Redo"},
    "cut": {"zh_CN": "剪切", "en_US": "Cut"},
    "copy": {"zh_CN": "复制", "en_US": "Copy"},
    "paste": {"zh_CN": "粘贴", "en_US": "Paste"},
    "delete": {"zh_CN": "删除", "en_US": "Delete"},
    "select_all": {"zh_CN": "全选", "en_US": "Select All"},
    "find": {"zh_CN": "查找", "en_US": "Find"},
    "zoom_in": {"zh_CN": "放大", "en_US": "Zoom In"},
    "zoom_out": {"zh_CN": "缩小", "en_US": "Zoom Out"},
    "fit_page": {"zh_CN": "适合页面", "en_US": "Fit Page"},
    "fit_width": {"zh_CN": "适合宽度", "en_US": "Fit Width"},
    "actual_size": {"zh_CN": "实际大小", "en_US": "Actual Size"},
    "properties": {"zh_CN": "属性", "en_US": "Properties"},
    "thumbnails": {"zh_CN": "页面缩略图", "en_US": "Page Thumbnails"},
    "toolbar": {"zh_CN": "工具栏", "en_US": "Toolbar"},
    "annotations": {"zh_CN": "注释", "en_US": "Annotations"},
    "text": {"zh_CN": "文本", "en_US": "Text"},
    "image": {"zh_CN": "图片", "en_US": "Image"},
    "formula": {"zh_CN": "公式", "en_US": "Formula"},
    "watermark": {"zh_CN": "水印", "en_US": "Watermark"},
    "header_footer": {"zh_CN": "页眉页脚", "en_US": "Header & Footer"},
    "link": {"zh_CN": "超链接", "en_US": "Link"},
    "merge": {"zh_CN": "合并文档", "en_US": "Merge Documents"},
    "split": {"zh_CN": "拆分文档", "en_US": "Split Document"},
    "security": {"zh_CN": "文档安全", "en_US": "Document Security"},
    "metadata": {"zh_CN": "文档信息", "en_US": "Document Info"},
    "measure": {"zh_CN": "测量", "en_US": "Measure"},
    "spellcheck": {"zh_CN": "拼写检查", "en_US": "Spell Check"},
    "about": {"zh_CN": "关于", "en_US": "About"},
    "dialog.ok": {"zh_CN": "确定", "en_US": "OK"},
    "dialog.cancel": {"zh_CN": "取消", "en_US": "Cancel"},
    "dialog.apply": {"zh_CN": "应用", "en_US": "Apply"},
    "dialog.close": {"zh_CN": "关闭", "en_US": "Close"},
    "dialog.browse": {"zh_CN": "浏览...", "en_US": "Browse..."},
    "settings": {"zh_CN": "设置", "en_US": "Settings"},
    "general": {"zh_CN": "通用", "en_US": "General"},
    "language": {"zh_CN": "语言", "en_US": "Language"},
    "theme": {"zh_CN": "主题", "en_US": "Theme"},
    "default_zoom": {"zh_CN": "默认缩放", "en_US": "Default Zoom"},
    "recent_files": {"zh_CN": "最近文件", "en_US": "Recent Files"},
    "autosave": {"zh_CN": "自动保存", "en_US": "Auto Save"},
    "temp_dir": {"zh_CN": "临时目录", "en_US": "Temp Directory"},
    "unsaved_changes": {"zh_CN": "未保存的更改", "en_US": "Unsaved Changes"},
    "msg.save_changes": {"zh_CN": "文档已被修改，是否保存？", "en_US": "The document has been modified. Do you want to save?"},
    "msg.open_failed": {"zh_CN": "无法打开文件", "en_US": "Cannot open file"},
    "msg.save_failed": {"zh_CN": "保存失败", "en_US": "Save failed"},
    "msg.no_results": {"zh_CN": "未找到匹配项", "en_US": "No matches found"},
}


class I18n:
    """
    国际化字符串管理器（单例）。
    使用方式:
        i18n = I18n()
        i18n.set_language("en_US")
        print(i18n.tr("file"))  # 输出 "File"
    """

    _instance: Optional["I18n"] = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._lang = DEFAULT_LANGUAGE
        self._translations = _TRANSLATIONS  # 可扩展：加载外部 JSON 文件合并
        self._initialized = True

    # ------------------------------------------------------------------
    # 语言切换
    # ------------------------------------------------------------------
    def set_language(self, lang_code: str) -> None:
        """设置当前语言（如 'zh_CN', 'en_US'）。"""
        self._lang = lang_code

    def current_language(self) -> str:
        return self._lang

    # ------------------------------------------------------------------
    # 翻译接口
    # ------------------------------------------------------------------
    def tr(self, key: str, default: Optional[str] = None) -> str:
        """
        获取指定键的翻译文本。

        Args:
            key: 翻译键名。
            default: 如果键不存在且当前语言未定义，则返回此默认值；
                    若未提供默认值，则返回键本身。

        Returns:
            翻译后的字符串。
        """
        if key in self._translations:
            entry = self._translations[key]
            return entry.get(self._lang, entry.get(DEFAULT_LANGUAGE, default or key))
        return default if default is not None else key

    # ------------------------------------------------------------------
    # 添加自定义翻译（允许外部扩展）
    # ------------------------------------------------------------------
    def add_translations(self, translations: Dict[str, Dict[str, str]]) -> None:
        """合并外部翻译字典，重复键将被覆盖。"""
        self._translations.update(translations)

    def load_from_json(self, path: str) -> bool:
        """
        从 JSON 文件加载翻译并合并。文件格式：
            { "key": { "zh_CN": "...", "en_US": "..." }, ... }
        """
        import json
        from pathlib import Path
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._translations.update(data)
                return True
        except Exception as e:
            import logging
            logging.getLogger(__name__).error("加载翻译文件失败: %s", e)
        return False