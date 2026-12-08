import time

from wechat_groupmate_bot.app import build_bot, main
from wechat_groupmate_bot.wechat.fake import FakeTransport, make_group_event

CONFIG = """
dry_run: false
aliases: ["小助手"]
segment_delay_sec: 0
groups:
  default_enabled: false
  overrides:
    "测试群": {enabled: true}
"""


class FakeLLM:
    def complete(self, messages):
        return "在的"


def test_end_to_end_with_fake_transport(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)            # data/ 目录落在临时目录
    cfg = tmp_path / "config.yaml"
    cfg.write_text(CONFIG, encoding="utf-8")
    t = FakeTransport()
    bot = build_bot(cfg, t, llm=FakeLLM())
    bot.start()
    try:
        t.emit(make_group_event("@小助手 在吗"))
        t.emit(make_group_event("@小助手 在吗", chat_name="没启用的群"))
        t.emit(make_group_event("随便聊聊"))
        bot.outbox.run_once()
        assert t.sent == [("测试群", "在的")]
        assert bot.state.snapshot()["counters"] == {"replied": 1, "group_disabled": 1, "recorded": 1}
        assert (tmp_path / "data" / "memory.db").exists()
        recent = {c["chat_name"]: c["count"] for c in bot.state.snapshot()["recent_chats"]}
        assert recent == {"测试群": 2, "没启用的群": 1}   # 没启用的群也要出现，方便一键加
        assert bot.llm_ping() == (True, "模型已回复：在的")
    finally:
        bot.stop()


def test_main_without_config_exits_2(tmp_path, capsys):
    assert main(["--config", str(tmp_path / "nope.yaml"), "--fake"]) == 2
    assert "config.example.yaml" in capsys.readouterr().out


def test_main_with_bad_config_exits_2(tmp_path, capsys):
    p = tmp_path / "c.yaml"
    p.write_text("aliases: 坏的\n", encoding="utf-8")
    assert main(["--config", str(p), "--fake", "--no-web"]) == 2
    assert "配置有误" in capsys.readouterr().out


DSH_CONFIG = CONFIG + """
owners: ["wxid_boss"]
dsh:
  enabled: true
  ack_text: "收到"
"""


class ToolLLM:
    def complete(self, messages):
        return "在的"

    def chat(self, messages, tools=None, tool_choice=None):
        from wechat_groupmate_bot.core.llm import LLMReply, ToolCall

        if tool_choice == "none":
            return LLMReply("上海今天晴～")
        return LLMReply("", (ToolCall("c1", "ask_dsh", '{"task": "查上海天气"}'),))


class FakeDsh:
    def __init__(self):
        self.asked = []

    def ask(self, task, sender_name, sender_id, group_name, chat_id="", session_id=""):
        from wechat_groupmate_bot.core.dsh import DshResult

        self.asked.append((task, group_name, session_id))
        return DshResult(True, text="上海 晴", session_id="session-e2e")

    def ping(self):
        return True, "DSH 可用（测试）"


def test_end_to_end_grant_then_dsh_query(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(DSH_CONFIG, encoding="utf-8")
    t, dsh = FakeTransport(), FakeDsh()
    bot = build_bot(cfg, t, llm=ToolLLM(), dsh_client_factory=lambda c: dsh)
    bot.start()
    try:
        ev = make_group_event("@小助手 授权DSH")
        t.emit(type(ev)(**{**ev.__dict__, "sender_id": "wxid_boss"}))
        t.emit(make_group_event("@小助手 上海天气如何", sender_name="阿强"))
        deadline = time.time() + 5
        while len(t.sent) < 3 and time.time() < deadline:
            time.sleep(0.05)
        texts = [x for _, x in t.sent]
        assert texts[0].startswith("已授权本群使用 DSH")
        assert texts[1:] == ["收到", "上海今天晴～"]
        assert dsh.asked == [("查上海天气", "测试群", "")]
        assert bot.grants.get_session("测试群@chatroom") == "session-e2e"   # 下次就续用这个会话
        assert any("已授权的群" in l for l in bot.state.snapshot()["logs"])
    finally:
        bot.stop()
