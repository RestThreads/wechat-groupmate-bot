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


# ---- 主人指令与 DSH ----
from wechat_groupmate_bot.core.dsh_worker import DshWorker  # noqa: E402
from wechat_groupmate_bot.core.grants import GrantStore  # noqa: E402
from wechat_groupmate_bot.core.llm import LLMReply, ToolCall  # noqa: E402


class ToolLLM(FakeLLM):
    def __init__(self, replies):
        super().__init__()
        self.replies, self.chats = list(replies), []

    def chat(self, messages, tools=None, tool_choice=None):
        self.chats.append({"tools": tools, "tool_choice": tool_choice})
        return self.replies.pop(0)


def owner_event(raw, **kw):
    ev = make_group_event(raw, **kw)
    return type(ev)(**{**ev.__dict__, "sender_id": "wxid_boss", "sender_name": "老板"})


def build_dsh(replies=(), dsh_enabled=True, max_pending=3, ping=None):
    cfg = Config.from_dict({
        "dry_run": False, "aliases": ["小助手"], "segment_delay_sec": 0,
        "groups": {"default_enabled": True}, "owners": ["wxid_boss"],
        "dsh": {"enabled": dsh_enabled, "max_pending": max_pending, "ack_text": "收到，稍等"},
    })
    transport, mem, logs = FakeTransport(), MemoryStore(), []
    llm = ToolLLM(replies)
    box = Outbox(transport, lambda: cfg, logs.append, lambda s: None)
    agent = Agent(llm, mem, logs.append)
    grants = GrantStore()
    worker = DshWorker(lambda c: None, agent, mem, box, lambda: cfg, logs.append)
    router = Router(lambda: cfg, mem, agent, Throttle(Clock()), box, logs.append,
                    grants=grants, dsh_worker=worker, dsh_ping=ping)
    router.logs = logs
    return router, box, transport, llm, grants, worker, mem


def sent_texts(box, transport):
    while box.run_once():
        pass
    return [text for _, text in transport.sent]


def test_owner_grants_revokes_and_queries_status():
    router, box, t, llm, grants, *_ = build_dsh(ping=lambda: (True, "DSH 插件在线（1.4.0）"))
    assert router.handle(owner_event("@小助手 授权DSH")) == R.COMMAND
    assert grants.is_granted("测试群@chatroom")
    assert router.handle(owner_event("@小助手 授权 dsh")) == R.COMMAND          # 重复授权
    assert router.handle(owner_event("@小助手 DSH状态")) == R.COMMAND
    assert router.handle(owner_event("@小助手 取消授权DSH")) == R.COMMAND
    assert not grants.is_granted("测试群@chatroom")
    texts = sent_texts(box, t)
    assert "已授权本群使用 DSH" in texts[0] and "任何人" in texts[0]
    assert "已经授权过" in texts[1]
    assert "已授权" in texts[2] and "在线" in texts[2]
    assert "已收回" in texts[3]
    assert llm.calls == [] and llm.chats == []                                  # 指令不经过模型


def test_non_owner_cannot_grant():
    router, box, t, _, grants, *_ = build_dsh()
    assert router.handle(make_group_event("@小助手 授权DSH")) == R.COMMAND
    assert not grants.is_granted("测试群@chatroom")
    assert sent_texts(box, t) == ["只有主人可以用这个指令"]


def test_owner_with_same_nickname_but_other_wxid_is_not_owner():
    router, _, _, _, grants, *_ = build_dsh()
    router.handle(make_group_event("@小助手 授权DSH", sender_name="老板"))
    assert not grants.is_granted("测试群@chatroom")


def test_ungranted_group_never_offers_tool():
    router, _, _, llm, *_ = build_dsh()
    assert router.handle(make_group_event("@小助手 查下天气")) == R.REPLIED
    assert llm.chats == [] and len(llm.calls) == 1                              # 走的是普通对话


def test_granted_group_queues_dsh_job_and_acks():
    call = LLMReply("", (ToolCall("c1", "ask_dsh", '{"task": "查上海天气"}'),))
    router, box, t, llm, grants, worker, mem = build_dsh(replies=[call])
    grants.grant("测试群@chatroom", "测试群", "wxid_boss")
    assert router.handle(make_group_event("@小助手 上海天气怎么样", sender_name="阿强")) == R.DSH_QUEUED
    assert llm.chats[0]["tools"] and worker.pending() == 1
    assert sent_texts(box, t) == ["收到，稍等"]
    assert [m.sender for m in mem.recent("测试群@chatroom", 5)] == ["阿强"]        # 「收到」不进记忆


def test_dsh_disabled_in_config_means_no_tool_even_if_granted():
    router, _, _, llm, grants, *_ = build_dsh(dsh_enabled=False)
    grants.grant("测试群@chatroom", "测试群", "wxid_boss")
    router.handle(make_group_event("@小助手 查下天气"))
    assert llm.chats == []


def test_busy_when_queue_full():
    call = lambda: LLMReply("", (ToolCall("c1", "ask_dsh", '{"task": "t"}'),))  # noqa: E731
    router, box, t, _, grants, worker, _ = build_dsh(replies=[call(), call()], max_pending=1)
    grants.grant("测试群@chatroom", "测试群", "wxid_boss")
    router._throttle = Throttle(lambda: 0)    # 关掉间隔影响：同一时刻两次
    cfg_free = router._get_cfg()
    cfg_free.throttle.min_interval_sec = 0
    assert router.handle(make_group_event("@小助手 一")) == R.DSH_QUEUED
    assert router.handle(make_group_event("@小助手 二")) == R.DSH_BUSY
    assert sent_texts(box, t)[-1].startswith("手上的活太多了")


def test_non_owner_command_spam_is_throttled():
    router, box, t, *_ = build_dsh()
    for _ in range(3):
        assert router.handle(make_group_event("@小助手 授权DSH")) == R.COMMAND
    assert sent_texts(box, t) == ["只有主人可以用这个指令"]


def test_mention_logs_sender_wxid():
    router, *_, logs = build()
    router.handle(make_group_event("@小助手 你好", sender_name="阿强"))
    assert any("阿强" in l and "wxid_" in l for l in logs), logs


def test_throttled_non_owner_command_is_logged():
    router, *_ = build_dsh()
    for _ in range(2):
        router.handle(make_group_event("@小助手 授权DSH"))
    assert any("节流" in l and "指令" in l for l in router.logs), router.logs


def test_ungranted_group_logs_why_no_dsh():
    router, *_ = build_dsh()
    router.handle(make_group_event("@小助手 查下天气"))
    assert any("未授权" in l for l in router.logs), router.logs


def test_dsh_disabled_does_not_spam_reason_log():
    router, *_ = build_dsh(dsh_enabled=False)
    router.handle(make_group_event("@小助手 查下天气"))
    assert not any("未授权" in l for l in router.logs)


def test_owner_resets_dsh_session():
    router, box, t, llm, grants, *_ = build_dsh()
    grants.set_session("测试群@chatroom", "session-x")
    assert router.handle(owner_event("@小助手 重置DSH会话")) == R.COMMAND
    assert grants.get_session("测试群@chatroom") == ""
    assert "新的 DSH 会话" in sent_texts(box, t)[-1]
    assert router.handle(make_group_event("@小助手 重置DSH会话")) == R.COMMAND      # 非主人
    assert sent_texts(box, t)[-1] == "只有主人可以用这个指令"


def test_owner_clears_memory_without_dsh():
    router, box, t, llm, mem, *_ = build({"owners": ["wxid_boss"]})
    router.handle(make_group_event("周末去爬山"))
    assert router.handle(owner_event("@小助手 清空记忆")) == R.COMMAND
    assert mem.recent("测试群@chatroom", 10) == []                     # 指令本身也不留
    assert "重新开始" in sent_texts(box, t)[-1] and llm.calls == []
    router.handle(owner_event("@小助手 我们刚才聊了啥"))
    assert "周末去爬山" not in llm.calls[-1][1]["content"]


def test_non_owner_cannot_clear_memory():
    router, box, t, _, mem, *_ = build({"owners": ["wxid_boss"]})
    router.handle(make_group_event("周末去爬山"))
    assert router.handle(make_group_event("@小助手 清空上下文", sender_name="老板")) == R.COMMAND
    assert [m.text for m in mem.recent("测试群@chatroom", 10)] == ["周末去爬山"]
    assert sent_texts(box, t) == ["只有主人可以用这个指令"]


def test_owner_is_not_throttled_and_model_knows_owner():
    router, box, t, llm, *_ = build({"owners": ["wxid_boss"], "throttle": {"min_interval_sec": 60}})
    for _ in range(3):
        assert router.handle(owner_event("@小助手 在吗")) == R.REPLIED
    assert "你的主人 老板" in llm.calls[0][1]["content"]
    assert router.handle(make_group_event("@小助手 在吗")) == R.REPLIED   # 主人没占群友的次数
    assert "主人" not in llm.calls[-1][0]["content"] + llm.calls[-1][1]["content"]
    assert router.handle(make_group_event("@小助手 在吗")) == R.THROTTLED
