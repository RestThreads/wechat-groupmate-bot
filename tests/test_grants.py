from wechat_groupmate_bot.core.grants import GrantStore


def test_grant_revoke_and_query():
    g = GrantStore()
    assert g.is_granted("a@chatroom") is False
    assert g.grant("a@chatroom", "周末群", "wxid_boss") is True
    assert g.grant("a@chatroom", "周末群", "wxid_boss") is False      # 已授权过
    assert g.is_granted("a@chatroom") is True
    assert [(x.chat_id, x.chat_name, x.granted_by) for x in g.list()] == [("a@chatroom", "周末群", "wxid_boss")]
    assert g.revoke("a@chatroom") is True
    assert g.revoke("a@chatroom") is False
    assert g.is_granted("a@chatroom") is False and g.list() == []


def test_grants_survive_reopen(tmp_path):
    p = str(tmp_path / "m.db")
    a = GrantStore(p)
    a.grant("a@chatroom", "周末群", "wxid_boss")
    a.close()
    assert GrantStore(p).is_granted("a@chatroom")


def test_shares_file_with_memory_store(tmp_path):
    from wechat_groupmate_bot.core.memory import MemoryStore

    p = str(tmp_path / "m.db")
    m, g = MemoryStore(p), GrantStore(p)
    m.add("a@chatroom", "甲", "hi")
    g.grant("a@chatroom", "周末群", "wxid_boss")
    assert m.recent("a@chatroom", 1)[0].text == "hi" and g.is_granted("a@chatroom")
