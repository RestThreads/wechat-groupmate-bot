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


def test_dsh_session_per_group_and_cleared_on_revoke():
    g = GrantStore()
    assert g.get_session("a@chatroom") == ""
    g.set_session("a@chatroom", "session-a")
    g.set_session("b@chatroom", "session-b")
    g.set_session("a@chatroom", "session-a2")
    assert g.get_session("a@chatroom") == "session-a2" and g.get_session("b@chatroom") == "session-b"
    assert g.reset_session("a@chatroom") is True and g.get_session("a@chatroom") == ""
    assert g.reset_session("a@chatroom") is False
    g.grant("b@chatroom", "乙群", "wxid_boss")
    g.revoke("b@chatroom")
    assert g.get_session("b@chatroom") == ""          # 收回授权连会话一起清掉
