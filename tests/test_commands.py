import pytest

from wechat_groupmate_bot.core.commands import GRANT, REVOKE, STATUS, parse_command


@pytest.mark.parametrize("text,expected", [
    ("授权DSH", GRANT),
    ("授权 dsh", GRANT),
    (" 授权Dsh ", GRANT),
    ("取消授权DSH", REVOKE),
    ("收回授权 DSH", REVOKE),
    ("DSH状态", STATUS),
    ("dsh 状态", STATUS),
])
def test_commands(text, expected):
    assert parse_command(text) == expected


@pytest.mark.parametrize("text", ["", "你能授权DSH吗", "授权DSH给我看看", "帮我查下天气", "授权"])
def test_non_commands(text):
    assert parse_command(text) is None
