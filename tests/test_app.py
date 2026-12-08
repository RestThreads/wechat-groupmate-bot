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
