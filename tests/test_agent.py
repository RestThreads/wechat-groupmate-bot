from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core.agent import Agent, build_messages, split_reply
from wechat_groupmate_bot.core.llm import LLMError
from wechat_groupmate_bot.core.memory import MemoryStore, StoredMessage
from wechat_groupmate_bot.wechat.fake import make_group_event


class FakeLLM:
    def __init__(self, reply="好的", error=None):
        self.reply, self.error, self.calls = reply, error, []

    def complete(self, messages):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return self.reply


def msg(sender, text, is_bot=False):
    return StoredMessage(1, "g", sender, text, 0.0, is_bot)


def test_build_messages_includes_persona_summary_history_and_question():
    m = build_messages("你是群友", "之前聊过旅行", [msg("甲", "周末去哪"), msg("我", "爬山吧", True)],
                       "乙", "我也想去")
    assert m[0]["role"] == "system"
    assert "你是群友" in m[0]["content"] and "之前聊过旅行" in m[0]["content"]
    u = m[1]["content"]
    assert "甲: 周末去哪" in u and "我: 爬山吧" in u
    assert "乙 @ 了你，说】\n我也想去" in u


def test_build_messages_empty_question_has_placeholder():
    u = build_messages("p", "", [], "乙", "")[1]["content"]
    assert "只 @ 了你" in u and "最近的群聊记录" not in u


def test_split_reply_by_paragraph_and_sentence():
    assert split_reply("第一段\n\n第二段") == ["第一段", "第二段"]
    assert split_reply("一二三。四五六。七八九。", max_chars=5) == ["一二三。", "四五六。", "七八九。"]


def test_split_reply_hard_cuts_overlong_sentence_and_caps_segments():
    assert split_reply("甲" * 12, max_chars=5) == ["甲" * 5, "甲" * 5, "甲" * 2]
    assert len(split_reply("\n".join("x" * 3 for _ in range(10)), max_segments=4)) == 4
    assert split_reply("") == []


def make_agent(llm):
    mem = MemoryStore()
    logs = []
    return Agent(llm, mem, logs.append), mem, logs


def test_reply_uses_history_and_strips_bot_prefix():
    llm = FakeLLM("我：好呀，一起去")
    agent, mem, _ = make_agent(llm)
    ev = make_group_event("@小助手 周末去哪", sender_name="乙")
    mem.add(ev.chat_id, "甲", "有人想爬山吗")
    out = agent.reply(ev, Config(), "周末去哪", "你是群友")
    assert out == ["好呀，一起去"]
    assert "甲: 有人想爬山吗" in llm.calls[0][1]["content"]


def test_reply_returns_empty_on_llm_error_and_logs():
    agent, _, logs = make_agent(FakeLLM(error=LLMError("挂了")))
    ev = make_group_event("@小助手 在吗")
    assert agent.reply(ev, Config(), "在吗", "p") == []
    assert any("模型调用失败" in l for l in logs)


def test_summarize_passes_old_summary_and_lines():
    llm = FakeLLM("新摘要")
    agent, _, _ = make_agent(llm)
    out = agent.summarize("旧摘要", [msg("甲", "说了A"), msg("我", "回了B", True)])
    assert out == "新摘要"
    u = llm.calls[0][1]["content"]
    assert "旧摘要" in u and "甲: 说了A" in u and "我: 回了B" in u
