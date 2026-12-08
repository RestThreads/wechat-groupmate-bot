from fastapi.testclient import TestClient

from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core.outbox import Outbox
from wechat_groupmate_bot.runtime import RuntimeState
from wechat_groupmate_bot.web.server import create_app
from wechat_groupmate_bot.wechat.fake import FakeTransport


def test_state_endpoint_reports_status_without_secrets():
    cfg = Config.from_dict({
        "llm": {"api_key": "sk-secret"},
        "groups": {"overrides": {"周末群": {"enabled": True}, "关着的": {"enabled": False}}},
    })
    state, transport = RuntimeState(), FakeTransport()
    transport.start(lambda e: None)
    state.log("hello")
    state.count("replied")
    app = create_app(state, lambda: cfg, transport, Outbox(transport, lambda: cfg))
    client = TestClient(app)

    body = client.get("/api/state").json()
    assert body["connected"] is True and body["dry_run"] is True
    assert body["groups"] == ["周末群"]
    assert body["counters"] == {"replied": 1}
    assert any("hello" in l for l in body["logs"])
    assert "sk-secret" not in client.get("/api/state").text


def test_index_serves_html():
    cfg = Config()
    t = FakeTransport()
    client = TestClient(create_app(RuntimeState(), lambda: cfg, t, Outbox(t, lambda: cfg)))
    r = client.get("/")
    assert r.status_code == 200 and "wechat-groupmate-bot" in r.text


def test_state_lists_dsh_grants():
    from wechat_groupmate_bot.core.grants import GrantStore

    cfg = Config.from_dict({"dsh": {"enabled": True}})
    t, grants = FakeTransport(), GrantStore()
    grants.grant("a@chatroom", "周末群", "wxid_boss")
    client = TestClient(create_app(RuntimeState(), lambda: cfg, t, Outbox(t, lambda: cfg), grants))
    body = client.get("/api/state").json()
    assert body["dsh_enabled"] is True and body["dsh_groups"] == ["周末群"]
