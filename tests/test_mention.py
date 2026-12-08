from wechat_groupmate_bot.wechat.fake import make_group_event
from wechat_groupmate_bot.wechat.mention import is_mentioned, strip_bot_mentions
from wechat_groupmate_bot.wechat.transport import Event

ALIASES = ["小助手", "Bot"]


def test_at_alias_counts():
    assert is_mentioned(make_group_event("@小助手 今天天气"), ALIASES)


def test_case_insensitive():
    assert is_mentioned(make_group_event("@bot 在吗"), ALIASES)


def test_plain_name_without_at_does_not_count_by_default():
    assert not is_mentioned(make_group_event("小助手怎么还不说话"), ALIASES)


def test_plain_name_counts_when_require_at_false():
    assert is_mentioned(make_group_event("小助手怎么还不说话"), ALIASES, require_at=False)


def test_mentioning_someone_else_does_not_count():
    assert not is_mentioned(make_group_event("@小明 看这里"), ALIASES)


def test_empty_alias_is_ignored():
    assert not is_mentioned(make_group_event("@ 你好"), ["", "  "])


def test_bot_id_in_mentions_counts():
    base = make_group_event("你好")
    ev = Event(**{**base.__dict__, "mentions": ("wxid_bot",)})
    assert is_mentioned(ev, [], bot_ids=["wxid_bot"])
    assert not is_mentioned(ev, [], bot_ids=["wxid_other"])


def test_strip_removes_only_bot_mention():
    assert strip_bot_mentions("@小助手 帮我看看 @小明 的消息", ALIASES) == "帮我看看 @小明 的消息"


def test_strip_without_space_after_alias_keeps_question():
    assert strip_bot_mentions("@小助手你好", ALIASES) == "你好"
