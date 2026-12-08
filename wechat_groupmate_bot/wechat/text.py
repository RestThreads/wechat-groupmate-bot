"""消息文本清洗。"""
from __future__ import annotations

import re

# 微信群消息正文前面会带「wxid_xxx:」这样的发言人前缀，看着像乱码
_WXID = re.compile(r"wxid_[0-9a-zA-Z_-]+[:：]?")


def clean_text(text: str | None) -> str:
    """去掉 wxid 前缀，把各种空白（含微信 @ 之后的 U+2005）压成单个空格。

    注意：不再像旧桥接那样删除所有 `@xxx`——它贪婪匹配，
    会把「@小助手你好」整句吞掉；而且别人被 @ 对模型理解上下文有用。
    """
    t = _WXID.sub("", text or "")
    return " ".join(t.split()).strip()
