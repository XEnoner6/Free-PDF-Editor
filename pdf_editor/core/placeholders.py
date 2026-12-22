"""
页眉页脚里的占位符：{page} 页码、{total} 总页数、{date} 日期、{time} 时间。

文字对象里保存的是带占位符的原文（这样页面增删、调换顺序之后页码仍然是对的），
显示和保存时才换成实际内容。本模块不依赖项目里的其他模块，渲染和保存两边都能用。
"""

from datetime import datetime
from typing import Optional

HEADER_KEY = "is_header"
FOOTER_KEY = "is_footer"

# 换成实际内容之后可能出现的字符（保存时要保证字体里有这些字）
RESOLVED_CHARS = "0123456789-: "


def has_placeholders(item) -> bool:
    """这个文字对象是不是带占位符的页眉 / 页脚。"""
    text = getattr(item, "text", None)
    if not text or "{" not in text:
        return False
    data = getattr(item, "custom_data", None) or {}
    return bool(data.get(HEADER_KEY) or data.get(FOOTER_KEY))


def resolve(text: str, page_number: int, total: int, now: Optional[datetime] = None) -> str:
    """把占位符换成实际内容。"""
    if not text or "{" not in text:
        return text
    now = now or datetime.now()
    return (text.replace("{page}", str(page_number))
                .replace("{total}", str(total))
                .replace("{date}", now.strftime("%Y-%m-%d"))
                .replace("{time}", now.strftime("%H:%M")))


def item_text(item, page_number: int, total: int) -> str:
    """文字对象实际要显示 / 写入的内容。"""
    text = getattr(item, "text", "") or ""
    if has_placeholders(item):
        return resolve(text, page_number, total)
    return text
