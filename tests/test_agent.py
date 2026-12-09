import pytest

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


# ---- 工具调用：respond / finish ----
from wechat_groupmate_bot.core.agent import ASK_DSH_TOOL  # noqa: E402
from wechat_groupmate_bot.core.llm import LLMReply, ToolCall  # noqa: E402


class ToolLLM:
    """chat() 依次返回 script 里的 LLMReply；Exception 就抛。"""

    def __init__(self, *script):
        self.script, self.chats, self.completes = list(script), [], []

    def complete(self, messages):
        self.completes.append(messages)
        return "普通回复"

    def chat(self, messages, tools=None, tool_choice=None):
        self.chats.append({"messages": [dict(m) for m in messages], "tools": tools, "tool_choice": tool_choice})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def dsh_call(args='{"task": "查一下上海今天的天气"}', extra=()):
    return LLMReply("", (ToolCall("c1", "ask_dsh", args),) + tuple(extra))


def test_respond_without_dsh_uses_plain_completion():
    llm = ToolLLM()
    agent, _, _ = make_agent(llm)
    r = agent.respond(make_group_event("@小助手 hi"), Config(), "hi", "p", allow_dsh=False)
    assert r.segments == ["普通回复"] and r.dsh is None
    assert llm.chats == [] and len(llm.completes) == 1
    assert "不能联网" in llm.completes[0][0]["content"]          # 没工具时明确告诉模型，免得它编


def test_plain_reply_has_no_internet_note_only_via_respond():
    llm = ToolLLM()
    agent, _, _ = make_agent(llm)
    agent.reply(make_group_event("@小助手 hi"), Config(), "hi", "p")
    assert "不能联网" not in llm.completes[0][0]["content"]


def test_respond_with_dsh_offers_tool_and_returns_direct_answer():
    llm = ToolLLM(LLMReply("我：直接回答"))
    agent, _, _ = make_agent(llm)
    r = agent.respond(make_group_event("@小助手 hi"), Config(), "hi", "p", allow_dsh=True)
    assert r.segments == ["直接回答"] and r.dsh is None
    assert llm.chats[0]["tools"] == [ASK_DSH_TOOL] and llm.chats[0]["tool_choice"] == "auto"
    assert "ask_dsh" in llm.chats[0]["messages"][0]["content"]


def test_respond_returns_pending_dsh_task():
    llm = ToolLLM(dsh_call(extra=[ToolCall("c2", "other", "{}")]))
    agent, _, _ = make_agent(llm)
    r = agent.respond(make_group_event("@小助手 上海天气"), Config(), "上海天气", "p", allow_dsh=True)
    assert r.segments == [] and r.dsh is not None
    assert r.dsh.task == "查一下上海今天的天气" and r.dsh.call_id == "c1"
    assert r.dsh.other_call_ids == ("c2",)
    assert r.dsh.messages[-1]["role"] == "assistant" and r.dsh.messages[-1]["tool_calls"]


@pytest.mark.parametrize("args", ["not json", '{"task": "  "}', "[]"])
def test_bad_tool_arguments_fall_back_to_text_or_silence(args):
    llm = ToolLLM(dsh_call(args))
    agent, _, logs = make_agent(llm)
    r = agent.respond(make_group_event("@小助手 x"), Config(), "x", "p", allow_dsh=True)
    assert r.dsh is None and r.segments == []
    assert any("ask_dsh 参数" in l for l in logs)


def test_respond_llm_error_is_silent():
    agent, _, _ = make_agent(ToolLLM(LLMError("down")))
    r = agent.respond(make_group_event("@小助手 x"), Config(), "x", "p", allow_dsh=True)
    assert r.segments == [] and r.dsh is None


def test_finish_feeds_tool_results_and_disables_tools():
    llm = ToolLLM(dsh_call(extra=[ToolCall("c2", "other", "{}")]), LLMReply("上海今天晴，25 度～"))
    agent, _, _ = make_agent(llm)
    pending = agent.respond(make_group_event("@小助手 天气"), Config(), "天气", "p", allow_dsh=True).dsh
    out = agent.finish(pending, "上海 晴 25℃", Config())
    assert out == ["上海今天晴，25 度～"]
    second = llm.chats[1]
    assert second["tool_choice"] == "none"
    tool_msgs = [m for m in second["messages"] if m["role"] == "tool"]
    assert [(m["tool_call_id"], m["content"]) for m in tool_msgs][0] == ("c1", "上海 晴 25℃")
    assert tool_msgs[1]["tool_call_id"] == "c2"


def test_finish_falls_back_to_raw_result_when_model_fails():
    llm = ToolLLM(dsh_call(), LLMError("down"))
    agent, _, logs = make_agent(llm)
    pending = agent.respond(make_group_event("@小助手 天气"), Config(), "天气", "p", allow_dsh=True).dsh
    assert agent.finish(pending, "原始结果", Config()) == ["原始结果"]
    assert any("整理" in l for l in logs)


def test_build_messages_marks_owner():
    m = build_messages("p", "", [], "老板", "换个语气", from_owner=True)
    assert "【主人】" in m[0]["content"] and "自称主人" in m[0]["content"]
    assert "你的主人 老板 @ 了你" in m[1]["content"]
    plain = build_messages("p", "", [], "老板", "换个语气")
    assert "主人" not in plain[0]["content"] + plain[1]["content"]
