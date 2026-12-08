from wechat_groupmate_bot.wechat.text import clean_text


def test_strips_wxid_prefix():
    assert clean_text("wxid_abc123:\n大家好") == "大家好"


def test_collapses_whitespace_including_wechat_at_space():
    assert clean_text("@小助手 你好   呀") == "@小助手 你好 呀"


def test_keeps_other_mentions():
    assert clean_text("@小明 看这里") == "@小明 看这里"


def test_none_and_empty():
    assert clean_text(None) == ""
    assert clean_text("") == ""
