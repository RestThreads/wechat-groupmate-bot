"""判断「是否 @ 了机器人」。

现状（第一期）：靠正文里出现 `@别名` 判断，沿用旧桥接「看正文含别名」的思路，
但默认要求带 `@`（require_at=True），避免别人聊天时顺嘴提到名字也触发。
预留：Event.mentions 里有机器人 wxid（读得到 atuserlist 时）就直接算被 @。
"""
from __future__ import annotations

import re
from typing import Sequence

from .transport import Event


def is_mentioned(
    ev: Event,
    aliases: Sequence[str],
    bot_ids: Sequence[str] = (),
    require_at: bool = True,
) -> bool:
    if bot_ids and any(m in bot_ids for m in ev.mentions):
        return True
    raw = ev.raw.casefold()
    for alias in aliases:
        a = alias.strip().casefold()
        if not a:
            continue
        if ("@" + a if require_at else a) in raw:
            return True
    return False


def strip_bot_mentions(text: str, aliases: Sequence[str]) -> str:
    """把正文里的 `@别名` 去掉，留下真正的问题。别名最长的先处理。"""
    out = text
    for a in sorted((x.strip() for x in aliases if x.strip()), key=len, reverse=True):
        out = re.sub("@" + re.escape(a) + r"\s?", " ", out, flags=re.IGNORECASE)
    return " ".join(out.split())
