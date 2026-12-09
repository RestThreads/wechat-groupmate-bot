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


class ScriptLLM:
    """complete() 依次返回 script；只支持纯文本，没有 chat()（模拟不支持函数调用的服务）。"""

    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def complete(self, messages):
        self.calls.append([dict(m) for m in messages])
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


TEXT_CFG = Config.from_dict({"llm": {"tool_mode": "text"}})


@pytest.mark.parametrize("raw,task", [
    ("[[DSH]] 打开 aramkit.cn 查对局", "打开 aramkit.cn 查对局"),
    ("福州今天天气怎么样？\n[[DSH]] 去天气网站查福州今天天气", "去天气网站查福州今天天气"),
    ("[[ dsh ]]查股价", "查股价"),
    ("[[DSH]] 任务：去 aramkit.cn 查", "去 aramkit.cn 查"),
    ("好的～【[DSH]] 去 aramkit.cn 查", "去 aramkit.cn 查"),
    ("【DSH】截个屏", "截个屏"),
])
def test_parse_dsh_mark(raw, task):
    from wechat_groupmate_bot.core.agent import parse_dsh_mark

    assert parse_dsh_mark(raw) == task


def test_text_mode_returns_pending_and_finish_uses_complete():
    llm = ScriptLLM("好嘞\n[[DSH]] 去 aramkit.cn 查对局", "我：你那局打得不错")
    agent, _, _ = make_agent(llm)
    r = agent.respond(make_group_event("@小助手 查对局"), TEXT_CFG, "查对局", "p", allow_dsh=True)
    assert r.segments == [] and r.dsh.task == "去 aramkit.cn 查对局" and r.dsh.text_mode
    assert "[[DSH]]" in llm.calls[0][0]["content"] and "不能联网" not in llm.calls[0][0]["content"]
    assert llm.calls[0][1]["content"].endswith("不要加“我：”之类的前缀。") and "先判断" in llm.calls[0][1]["content"]
    assert agent.finish(r.dsh, "胜 12/3/8", TEXT_CFG) == ["你那局打得不错"]
    last = llm.calls[1]
    assert last[-2] == {"role": "assistant", "content": "[[DSH]] 去 aramkit.cn 查对局"}
    assert last[-1]["role"] == "user" and "胜 12/3/8" in last[-1]["content"]


def test_text_mode_plain_chat_and_stray_mark():
    agent, _, logs = make_agent(ScriptLLM("在的", "[[DSH]]   "))
    ev = make_group_event("@小助手 在吗")
    assert agent.respond(ev, TEXT_CFG, "在吗", "p", allow_dsh=True).segments == ["在的"]
    r = agent.respond(ev, TEXT_CFG, "在吗", "p", allow_dsh=True)
    assert r.dsh is None and r.segments == [] and any("没写任务" in l for l in logs)


def test_text_mode_finish_falls_back_and_strips_mark():
    agent, _, _ = make_agent(ScriptLLM("[[DSH]] t", LLMError("x"), "[[DSH]] t", "结果是晴[[DSH]]"))
    ev = make_group_event("@小助手 q")
    p = agent.respond(ev, TEXT_CFG, "q", "p", allow_dsh=True).dsh
    assert agent.finish(p, "原文结果", TEXT_CFG) == ["原文结果"]
    p = agent.respond(ev, TEXT_CFG, "q", "p", allow_dsh=True).dsh
    assert agent.finish(p, "晴", TEXT_CFG) == ["结果是晴"]


def test_tool_mode_validated():
    from wechat_groupmate_bot.config import ConfigError

    assert Config.from_dict({}).llm.tool_mode == "native"
    with pytest.raises(ConfigError):
        Config.from_dict({"llm": {"tool_mode": "magic"}})


def test_text_mode_retries_once_on_empty():
    llm = ScriptLLM("  ", "[[DSH]] 查天气")
    agent, _, logs = make_agent(llm)
    r = agent.respond(make_group_event("@小助手 天气"), TEXT_CFG, "天气", "p", allow_dsh=True)
    assert r.dsh.task == "查天气" and len(llm.calls) == 2 and any("空内容" in l for l in logs)
    agent2, _, _ = make_agent(ScriptLLM("", ""))
    assert agent2.respond(make_group_event("@小助手 天气"), TEXT_CFG, "天气", "p", allow_dsh=True).segments == []


@pytest.mark.parametrize("q,task", [
    ("DSH 查福州天气", "查福州天气"), ("让dsh打开 aramkit.cn", "打开 aramkit.cn"),
    ("dsh：截个屏", "截个屏"), ("DSH状态", None), ("dsh", None), ("dshabc", None), ("问问 DSH 吧", None),
])
def test_explicit_dsh_task(q, task):
    from wechat_groupmate_bot.core.agent import explicit_dsh_task

    assert explicit_dsh_task(q) == task


@pytest.mark.parametrize("cfg", [Config(), TEXT_CFG])
def test_explicit_dsh_skips_model_in_both_modes(cfg):
    llm = ScriptLLM("天气晴，挺好")
    agent, _, _ = make_agent(llm)
    r = agent.respond(make_group_event("@小助手 DSH 查福州天气"), cfg, "DSH 查福州天气", "p", allow_dsh=True)
    assert r.dsh.task == "查福州天气" and r.dsh.text_mode and llm.calls == []
    assert agent.finish(r.dsh, "福州 晴 23℃", cfg) == ["天气晴，挺好"]       # 整理走 complete，两种协议都行


def test_explicit_dsh_ignored_when_not_allowed():
    llm = ScriptLLM("查不了")
    agent, _, _ = make_agent(llm)
    r = agent.respond(make_group_event("@小助手 DSH 查天气"), TEXT_CFG, "DSH 查天气", "p", allow_dsh=False)
    assert r.dsh is None and r.segments == ["查不了"]
