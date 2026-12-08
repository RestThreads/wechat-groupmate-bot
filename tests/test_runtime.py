from wechat_groupmate_bot.runtime import RuntimeState


def test_recent_chats_sorted_by_last_seen_and_counted():
    s = RuntimeState()
    s.seen_chat("a@chatroom", "甲群", ts=100)
    s.seen_chat("b@chatroom", "乙群", ts=200)
    s.seen_chat("a@chatroom", "甲群改名了", ts=300)
    chats = s.snapshot()["recent_chats"]
    assert [(c["chat_id"], c["chat_name"], c["count"]) for c in chats] == [
        ("a@chatroom", "甲群改名了", 2), ("b@chatroom", "乙群", 1)]


def test_recent_chats_capped():
    s = RuntimeState(max_chats=3)
    for i in range(5):
        s.seen_chat(f"{i}@chatroom", f"群{i}", ts=i)
    assert [c["chat_name"] for c in s.snapshot()["recent_chats"]] == ["群4", "群3", "群2"]
