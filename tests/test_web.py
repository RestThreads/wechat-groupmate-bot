from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from wechat_groupmate_bot.config import Config, ConfigStore
from wechat_groupmate_bot.core.grants import GrantStore
from wechat_groupmate_bot.core.outbox import Outbox
from wechat_groupmate_bot.runtime import RuntimeState
from wechat_groupmate_bot.web.server import create_app, load_or_create_token
from wechat_groupmate_bot.wechat.fake import FakeTransport

TOKEN = "t0ken-for-tests"
BASE = "http://127.0.0.1:8765"
H = {"X-Token": TOKEN}

YAML = """# 顶部注释
dry_run: true
aliases: ["小助手"]   # 机器人在群里的称呼
llm:
  api_key: "sk-secret"
  model: deepseek-chat
groups:
  default_enabled: false
  overrides:
    周末群:
      enabled: true   # 这个群开着
dsh:
  enabled: false
"""


def make(cfg=None, grants=None, **kw):
    cfg = cfg or Config()
    t = FakeTransport()
    t.start(lambda e: None)
    app = create_app(RuntimeState(), lambda: cfg, t, Outbox(t, lambda: cfg), grants, token=TOKEN, **kw)
    return TestClient(app, base_url=BASE)


@pytest.fixture
def live(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text(YAML, encoding="utf-8")
    store = ConfigStore(path, log=lambda m: None)
    t = FakeTransport()
    t.start(lambda e: None)
    state = RuntimeState()
    app = create_app(state, store.get, t, Outbox(t, store.get), GrantStore(), token=TOKEN,
                     config_path=path, reload_cfg=lambda: store.reload_if_changed(force=True))
    return TestClient(app, base_url=BASE), path, store, state


def test_api_requires_token():
    c = make()
    assert c.get("/api/state").status_code == 401
    assert c.get("/api/state", headers={"X-Token": "wrong"}).status_code == 401
    assert c.get("/api/state", headers=H).status_code == 200


def test_page_itself_needs_no_token_but_has_security_headers():
    r = make().get("/")
    assert r.status_code == 200 and "wechat-groupmate-bot" in r.text
    assert r.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("host", ["evil.example.com", "evil.example.com:8765", "192.168.1.5:8765"])
def test_foreign_host_rejected(host):
    c = make()
    assert c.get("/", headers={"Host": host}).status_code == 403
    assert c.get("/api/state", headers={**H, "Host": host}).status_code == 403


@pytest.mark.parametrize("host", ["localhost:8765", "127.0.0.1", "[::1]:8765"])
def test_local_hosts_allowed(host):
    assert make().get("/api/state", headers={**H, "Host": host}).status_code == 200


def test_state_reports_status_without_secrets():
    cfg = Config.from_dict({
        "llm": {"api_key": "sk-secret"},
        "groups": {"overrides": {"周末群": {"enabled": True}, "关着的": {"enabled": False}}},
    })
    c = make(cfg)
    body = c.get("/api/state", headers=H).json()
    assert body["connected"] is True and body["dry_run"] is True
    assert body["groups"] == ["周末群"]
    assert "sk-secret" not in c.get("/api/state", headers=H).text


def test_state_lists_dsh_grants_with_ids():
    grants = GrantStore()
    grants.grant("a@chatroom", "周末群", "wxid_boss")
    body = make(Config.from_dict({"dsh": {"enabled": True}}), grants).get("/api/state", headers=H).json()
    assert body["dsh_enabled"] is True
    assert [(g["chat_id"], g["chat_name"]) for g in body["dsh_grants"]] == [("a@chatroom", "周末群")]


def test_config_view_masks_secrets(live):
    c, *_ = live
    r = c.get("/api/config", headers=H)
    body = r.json()
    assert "sk-secret" not in r.text
    assert body["llm"]["api_key_set"] is True and body["dsh"]["permission_mode"] == "read-only"
    assert body["editable"] is True


def test_save_writes_file_keeps_comments_and_reloads(live):
    c, path, store, state = live
    r = c.post("/api/config", headers=H, json={
        "aliases": ["小助手", "阿助"],
        "groups": {"overrides": {"周末群": {"enabled": True}, "新群": {"enabled": True, "persona": ""}}},
        "llm": {"api_key": "", "model": "deepseek-reasoner"},
    })
    assert r.status_code == 200, r.text
    text = path.read_text(encoding="utf-8")
    assert "# 顶部注释" in text and "# 这个群开着" in text and "# 机器人在群里的称呼" in text
    assert "sk-secret" in text                       # 留空的 key 保持原样
    cfg = store.get()                                # 不用等 5 秒，保存后立刻生效
    assert cfg.aliases == ["小助手", "阿助"] and cfg.llm.model == "deepseek-reasoner"
    assert cfg.group_enabled("新群", "x@chatroom")
    assert "sk-secret" not in r.text
    assert any("设置页保存" in l for l in state.snapshot()["logs"])


def test_bad_config_rejected_and_file_untouched(live):
    c, path, store, _ = live
    before = path.read_text(encoding="utf-8")
    for bad in ({"web_port": 1}, {"nope": 1}, {"llm": {"timeout": "很久"}}, ["not", "a", "dict"]):
        r = c.post("/api/config", headers=H, json=bad)
        assert r.status_code in (400, 422), (bad, r.text)
    assert path.read_text(encoding="utf-8") == before


def test_save_without_config_path_is_refused():
    assert make().post("/api/config", headers=H, json={"dry_run": False}).status_code == 400


def test_revoke_grant(live):
    c, *_ = live
    grants = GrantStore()
    grants.grant("a@chatroom", "周末群", "wxid_boss")
    c2 = make(Config(), grants)
    r = c2.post("/api/dsh/revoke", headers=H, json={"chat_id": "a@chatroom"})
    assert r.json() == {"ok": True, "removed": True}
    assert grants.list() == []
    assert c2.post("/api/dsh/revoke", headers=H, json={"chat_id": "a@chatroom"}).json()["removed"] is False
    assert c2.post("/api/dsh/revoke", headers=H, json={}).status_code == 400


def test_no_grant_endpoint_exists():
    assert make(Config(), GrantStore()).post("/api/dsh/grant", headers=H, json={"chat_id": "x"}).status_code in (404, 405)


def test_test_buttons():
    def boom():
        raise RuntimeError("网络不通")
    c = make(test_llm=lambda: (True, "模型已回复：在的"), test_dsh=boom)
    assert c.post("/api/test/llm", headers=H).json() == {"ok": True, "message": "模型已回复：在的"}
    r = c.post("/api/test/dsh", headers=H).json()
    assert r["ok"] is False and "网络不通" in r["message"]
    assert make().post("/api/test/llm", headers=H).json()["ok"] is False


def test_recent_chats_in_state():
    cfg = Config()
    t = FakeTransport()
    state = RuntimeState()
    state.seen_chat("a@chatroom", "新来的群")
    c = TestClient(create_app(state, lambda: cfg, t, Outbox(t, lambda: cfg), token=TOKEN), base_url=BASE)
    assert c.get("/api/state", headers=H).json()["recent_chats"][0]["chat_name"] == "新来的群"


def test_token_file_created_once(tmp_path):
    a = load_or_create_token(tmp_path)
    assert len(a) >= 24 and load_or_create_token(tmp_path) == a
    assert (tmp_path / "web_token").read_text().strip() == a


def test_empty_token_refused():
    t = FakeTransport()
    with pytest.raises(ValueError):
        create_app(RuntimeState(), Config, t, Outbox(t, Config), token="")


def test_empty_value_rejected_not_silently_defaulted(live):
    c, path, *_ = live
    before = path.read_text(encoding="utf-8")
    for bad in ({"context_messages": None}, {"throttle": {"max_per_hour": None}}):
        r = c.post("/api/config", headers=H, json=bad)
        assert r.status_code == 400 and "不能为空" in r.json()["error"], r.text
    assert path.read_text(encoding="utf-8") == before
    assert c.post("/api/config", headers=H, json={"llm": {"api_key": None}}).status_code == 200  # 密钥留空 = 不改


def test_grants_show_session_and_can_reset():
    grants = GrantStore()
    grants.grant("a@chatroom", "周末群", "wxid_boss")
    grants.set_session("a@chatroom", "session-abc")
    c = make(Config(), grants)
    g = c.get("/api/state", headers=H).json()["dsh_grants"][0]
    assert g["session_id"] == "session-abc"
    assert c.post("/api/dsh/reset", headers=H, json={"chat_id": "a@chatroom"}).json() == {"ok": True, "removed": True}
    assert grants.get_session("a@chatroom") == ""
    assert grants.is_granted("a@chatroom")                     # 重置会话不影响授权


def test_dsh_runs_list_and_view(tmp_path):
    folder = tmp_path / "dsh-logs" / "a_chatroom"
    folder.mkdir(parents=True)
    (folder / "20261208-180000.jsonl").write_text(
        '{"type":"session","sessionId":"s1"}\n'
        '{"type":"tool_call","name":"ego_navigate","url":"https://aramkit.cn/x"}\n'
        'not json\n'
        '{"type":"final","sessionId":"s1","reason":{"kind":"completed"},"text":"三场都赢了"}\n',
        encoding="utf-8")
    c = make(Config(), GrantStore(), dsh_logs_dir=tmp_path / "dsh-logs")
    runs = c.get("/api/dsh/runs", headers=H, params={"chat_id": "a@chatroom"}).json()["runs"]
    assert [r["name"] for r in runs] == ["20261208-180000.jsonl"]
    body = c.get("/api/dsh/run", headers=H, params={"chat_id": "a@chatroom", "name": runs[0]["name"]}).json()
    assert any("ego_navigate" in s and "aramkit" in s for s in body["steps"])
    assert body["final"] == "三场都赢了"
    for bad in ("../../config.yaml", "x.txt", "..\\a.jsonl"):
        assert c.get("/api/dsh/run", headers=H, params={"chat_id": "a@chatroom", "name": bad}).status_code == 400
