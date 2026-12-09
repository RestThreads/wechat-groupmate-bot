"""主人指令解析：用固定规则匹配，不经过模型，模型怎么被诱导都无法替主人授权。"""
from __future__ import annotations

import re

GRANT = "grant"
REVOKE = "revoke"
STATUS = "status"
RESET = "reset"
CLEAR_MEMORY = "clear_memory"

_PATTERNS = (
    (re.compile(r"^授权dsh$"), GRANT),
    (re.compile(r"^(取消|收回|撤销)授权dsh$"), REVOKE),
    (re.compile(r"^dsh状态$"), STATUS),
    (re.compile(r"^(重置|清空|新建)dsh会话$"), RESET),
    (re.compile(r"^(清空|清除|重置)(记忆|上下文)$"), CLEAR_MEMORY),
)


def parse_command(question: str) -> str | None:
    """question 是去掉 `@机器人` 之后的正文。整句必须正好是指令（忽略空格和大小写）。"""
    t = "".join(str(question or "").split()).casefold()
    for pattern, cmd in _PATTERNS:
        if pattern.match(t):
            return cmd
    return None
