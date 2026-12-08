from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core import router as R
from wechat_groupmate_bot.core.agent import Agent
from wechat_groupmate_bot.core.llm import LLMError
from wechat_groupmate_bot.core.memory import MemoryStore
from wechat_groupmate_bot.core.outbox import Outbox
from wechat_groupmate_bot.core.router import Router
from wechat_groupmate_bot.core.throttle import Throttle
from wechat_groupmate_bot.wechat.fake import FakeTransport, make_group_event


class FakeLLM:
    def __init__(self, reply="收到"):
        self.reply, self.calls, self.error = reply, [], None

    def complete(self, messages):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return self.reply


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def build(cfg_dict=None):
    cfg = Config.from_dict({
        "dry_run": False,
        "aliases": ["小助手"],
        "segment_delay_sec": 0,
        "groups": {"default_enabled": True},
        **(cfg_dict or {}),
    })
    transport, llm, mem, clock = FakeTransport(), FakeLLM(), MemoryStore(), Clock()
    logs = []
    box = Outbox(transport, lambda: cfg, logs.append, lambda s: None)
    router = Router(lambda: cfg, mem, Agent(llm, mem, logs.append), Throttle(clock), box, logs.append)
    return router, box, transport, llm, mem, clock, logs


def test_mentioned_message_gets_reply_sent():
    router, box, t, llm, *_ = build()
    assert router.handle(make_group_event("@小助手 今天吃啥")) == R.REPLIED
    box.run_once()
    assert t.sent == [("测试群", "收到")]
    assert "今天吃啥" in llm.calls[0][1]["content"]
    assert "@小助手" not in llm.calls[0][1]["content"].split("说】")[1]


def test_not_mentioned_is_recorded_without_calling_model():
    router, box, t, llm, mem, *_ = build()
    ev = make_group_event("大家晚上好")
    assert router.handle(ev) == R.RECORDED
    assert llm.calls == [] and box.pending() == 0
    assert [m.text for m in mem.recent(ev.chat_id, 5)] == ["大家晚上好"]


def test_owner_must_also_mention_but_self_messages_are_ignored():
    router, *_ = build()
    assert router.handle(make_group_event("@小助手 hi", is_self=True)) == R.IGNORED_SELF


def test_private_chat_ignored():
    router, *_ = build()
    ev = make_group_event("@小助手 hi")
    private = type(ev)(**{**ev.__dict__, "is_group": False})
    assert router.handle(private) == R.IGNORED_PRIVATE


def test_blocked_sender_and_disabled_group_do_nothing():
    router, box, _, llm, mem, *_ = build({"blocklist": ["小坏"]})
    assert router.handle(make_group_event("@小助手 hi", sender_name="小坏")) == R.BLOCKED
    router2, _, _, llm2, mem2, *_ = build({"groups": {"default_enabled": False}})
    ev = make_group_event("@小助手 hi")
    assert router2.handle(ev) == R.GROUP_DISABLED
    assert llm.calls == [] and llm2.calls == [] and mem2.recent(ev.chat_id, 5) == []


def test_history_excludes_current_message_and_order_is_question_then_reply():
    router, box, _, llm, mem, *_ = build()
    router.handle(make_group_event("先说一句", sender_name="甲"))
    ev = make_group_event("@小助手 你怎么看", sender_name="乙")
    router.handle(ev)
    prompt = llm.calls[0][1]["content"]
    assert "甲: 先说一句" in prompt
    assert prompt.count("你怎么看") == 1          # 当前问题只出现在「现在…说」里
    texts = [(m.sender, m.text) for m in mem.recent(ev.chat_id, 10)]
    assert texts == [("甲", "先说一句"), ("乙", "@小助手 你怎么看"), ("我", "收到")]


def test_throttle_blocks_second_mention_and_sends_one_notice():
    router, box, t, llm, _, clock, _ = build({"throttle": {"min_interval_sec": 30, "notice": "歇会儿"}})
    assert router.handle(make_group_event("@小助手 一")) == R.REPLIED
    clock.t += 5
    assert router.handle(make_group_event("@小助手 二")) == R.THROTTLED
    clock.t += 5
    assert router.handle(make_group_event("@小助手 三")) == R.THROTTLED   # 提示冷却中，不再重复
    while box.run_once():
        pass
    assert t.sent == [("测试群", "收到"), ("测试群", "歇会儿")]
    assert len(llm.calls) == 1


def test_llm_failure_stays_silent():
    router, box, t, llm, mem, *_ = build()
    llm.error = LLMError("down")
    ev = make_group_event("@小助手 在吗")
    assert router.handle(ev) == R.LLM_FAILED
    assert box.pending() == 0
    assert [m.sender for m in mem.recent(ev.chat_id, 5)] == ["小明"]    # 提问仍被记录，没有机器人回复


def test_compress_runs_after_reply_when_overflow_is_large():
    router, box, _, llm, mem, *_ = build({"context_messages": 3, "summary_trigger": 2})
    for i in range(6):
        router.handle(make_group_event(f"闲聊{i}"))
    llm.reply = "这是摘要"
    router.handle(make_group_event("@小助手 总结下"))
    assert mem.get_summary(make_group_event("x").chat_id) == "这是摘要"


def test_per_group_persona_is_used():
    router, _, _, llm, *_ = build({"groups": {"default_enabled": True,
                                              "overrides": {"测试群": {"persona": "你是段子手"}}}})
    router.handle(make_group_event("@小助手 讲个笑话"))
    assert llm.calls[0][0]["content"].startswith("你是段子手")
