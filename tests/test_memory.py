from wechat_groupmate_bot.core.memory import MemoryStore


def fill(store, chat, n, prefix="m"):
    for i in range(n):
        store.add(chat, "甲", f"{prefix}{i}", ts=float(i))


def test_recent_returns_oldest_first_and_limits():
    s = MemoryStore()
    fill(s, "g1", 5)
    assert [m.text for m in s.recent("g1", 3)] == ["m2", "m3", "m4"]
    assert s.recent("g1", 0) == []


def test_chats_are_isolated():
    s = MemoryStore()
    fill(s, "g1", 2, "a")
    fill(s, "g2", 2, "b")
    assert [m.text for m in s.recent("g1", 10)] == ["a0", "a1"]


def test_bot_flag_roundtrip():
    s = MemoryStore()
    s.add("g1", "我", "好的", is_bot=True)
    assert s.recent("g1", 1)[0].is_bot is True


def test_persists_across_reopen(tmp_path):
    p = str(tmp_path / "m.db")
    a = MemoryStore(p)
    a.add("g1", "甲", "你好")
    a.close()
    b = MemoryStore(p)
    assert [m.text for m in b.recent("g1", 5)] == ["你好"]


def test_compress_not_triggered_below_threshold():
    s = MemoryStore()
    fill(s, "g1", 8)
    calls = []
    assert s.compress_if_needed("g1", keep=5, trigger=10,
                                summarizer=lambda o, m: calls.append(1) or "x") is False
    assert calls == []


def test_compress_summarizes_overflow_only_once():
    s = MemoryStore()
    fill(s, "g1", 15)            # keep=5 → 前 10 条是溢出
    seen = {}

    def summarizer(old, msgs):
        seen["old"], seen["texts"] = old, [m.text for m in msgs]
        return "摘要一"

    assert s.compress_if_needed("g1", keep=5, trigger=10, summarizer=summarizer) is True
    assert seen["old"] == "" and seen["texts"] == [f"m{i}" for i in range(10)]
    assert s.get_summary("g1") == "摘要一"
    # 已经摘要过的不会再摘一遍
    assert s.compress_if_needed("g1", keep=5, trigger=10,
                                summarizer=lambda o, m: "不该被调用") is False
    assert s.get_summary("g1") == "摘要一"


def test_second_compress_passes_previous_summary():
    s = MemoryStore()
    fill(s, "g1", 15)
    s.compress_if_needed("g1", keep=5, trigger=10, summarizer=lambda o, m: "摘要一")
    fill(s, "g1", 10, "n")       # 再来 10 条 → 新溢出 10 条
    seen = {}

    def summarizer(old, msgs):
        seen["old"], seen["n"] = old, len(msgs)
        return "摘要二"

    assert s.compress_if_needed("g1", keep=5, trigger=10, summarizer=summarizer) is True
    assert seen == {"old": "摘要一", "n": 10}
    assert s.get_summary("g1") == "摘要二"


def test_empty_summary_does_not_advance():
    s = MemoryStore()
    fill(s, "g1", 15)
    assert s.compress_if_needed("g1", keep=5, trigger=10, summarizer=lambda o, m: "  ") is False
    assert s.get_summary("g1") == ""


def test_clear_hides_old_messages_and_summary_but_keeps_rows():
    s = MemoryStore()
    fill(s, "g1", 15)
    s.compress_if_needed("g1", keep=5, trigger=10, summarizer=lambda o, m: "旧摘要")
    fill(s, "g2", 2, "b")
    s.clear("g1")
    assert s.recent("g1", 10) == [] and s.get_summary("g1") == ""
    assert [m.text for m in s.recent("g2", 10)] == ["b0", "b1"]          # 别的群不受影响
    s.add("g1", "甲", "新的开始")
    assert [m.text for m in s.recent("g1", 10)] == ["新的开始"]
    with s._lock:
        assert s._conn.execute("SELECT COUNT(*) FROM messages WHERE chat_id='g1'").fetchone()[0] == 16


def test_compress_after_clear_only_sees_new_messages():
    s = MemoryStore()
    fill(s, "g1", 15, "old")
    s.clear("g1")
    fill(s, "g1", 15, "new")
    seen = {}
    s.compress_if_needed("g1", keep=5, trigger=10,
                         summarizer=lambda o, m: seen.setdefault("t", [x.text for x in m]) and "摘要")
    assert seen["t"] == [f"new{i}" for i in range(10)]


def test_summary_finished_after_clear_is_dropped():
    s = MemoryStore()
    fill(s, "g1", 15)

    def summarizer(old, msgs):
        s.clear("g1")                    # 摘要还没写回，主人清空了记忆
        return "过期摘要"

    assert s.compress_if_needed("g1", keep=5, trigger=10, summarizer=summarizer) is False
    assert s.get_summary("g1") == ""


def test_clear_persists_across_reopen(tmp_path):
    p = str(tmp_path / "m.db")
    a = MemoryStore(p)
    a.add("g1", "甲", "你好")
    a.clear("g1")
    a.close()
    assert MemoryStore(p).recent("g1", 5) == []
