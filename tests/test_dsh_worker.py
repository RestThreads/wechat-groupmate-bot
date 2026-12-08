from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core.agent import Agent, PendingDsh
from wechat_groupmate_bot.core.dsh import DshResult
from wechat_groupmate_bot.core.dsh_worker import FAIL_TEXT, TIMEOUT_TEXT, DshJob, DshWorker
from wechat_groupmate_bot.core.llm import LLMReply
from wechat_groupmate_bot.core.memory import MemoryStore
from wechat_groupmate_bot.core.outbox import Outbox
from wechat_groupmate_bot.wechat.fake import FakeTransport


class FakeLLM:
    def complete(self, messages):
        return "x"

    def chat(self, messages, tools=None, tool_choice=None):
        return LLMReply("整理后：" + messages[-1]["content"])


class FakeClient:
    def __init__(self, result):
        self.result, self.asked, self.closed = result, [], False

    def ask(self, task, sender_name, sender_id, group_name, chat_id="", session_id=""):
        self.asked.append((task, sender_name, sender_id, group_name))
        self.sessions = getattr(self, "sessions", []) + [(chat_id, session_id)]
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def close(self):
        self.closed = True


def make(result, max_pending=2):
    cfg = Config.from_dict({"dry_run": False, "segment_delay_sec": 0, "dsh": {"max_pending": max_pending}})
    mem, transport, logs, counts = MemoryStore(), FakeTransport(), [], []
    box = Outbox(transport, lambda: cfg, logs.append, lambda s: None)
    client = FakeClient(result)
    worker = DshWorker(lambda c: client, Agent(FakeLLM(), mem, logs.append), mem, box,
                       lambda: cfg, logs.append, counts.append)
    return worker, client, box, transport, mem, logs, counts


def job(task="查天气"):
    pending = PendingDsh(task=task, call_id="c1", messages=[{"role": "user", "content": "q"}])
    return DshJob(chat_id="g@chatroom", chat_name="周末群", sender_name="阿强", sender_id="wxid_a", pending=pending)


def drain(box):
    while box.run_once():
        pass


def test_success_formats_result_sends_and_remembers():
    worker, client, box, t, mem, _, counts = make(DshResult(True, text="晴 25 度"))
    assert worker.submit(job()) is True
    assert worker.run_once() is True
    drain(box)
    assert client.asked == [("查天气", "阿强", "wxid_a", "周末群")] and client.closed
    assert t.sent == [("周末群", "整理后：晴 25 度")]
    last = mem.recent("g@chatroom", 1)[0]
    assert last.is_bot and last.text == "整理后：晴 25 度"
    assert counts == ["dsh_ok"]


def test_failure_and_timeout_send_fixed_notice():
    for result, text in [(DshResult(False, error="总开关关着"), FAIL_TEXT),
                         (DshResult(False, error="超时", timed_out=True), TIMEOUT_TEXT),
                         (RuntimeError("boom"), FAIL_TEXT)]:
        worker, _, box, t, _, logs, counts = make(result)
        worker.submit(job())
        worker.run_once()
        drain(box)
        assert t.sent == [("周末群", text)]
        assert counts == ["dsh_failed"] and any("DSH" in l for l in logs)


def test_submit_rejects_when_queue_full():
    worker, *_ = make(DshResult(True, text="ok"), max_pending=2)
    assert worker.submit(job()) and worker.submit(job())
    assert worker.submit(job()) is False
    assert worker.pending() == 2


def test_run_once_on_empty_queue():
    worker, *_ = make(DshResult(True, text="ok"))
    assert worker.run_once() is False


def test_timeout_then_next_job_runs_normally():
    cfg = Config.from_dict({"dry_run": False, "segment_delay_sec": 0})
    mem, transport, logs = MemoryStore(), FakeTransport(), []
    box = Outbox(transport, lambda: cfg, logs.append, lambda s: None)
    results = [DshResult(False, error="超时", timed_out=True), DshResult(True, text="ok")]

    class Seq(FakeClient):
        def ask(self, task, sender_name, sender_id, group_name, chat_id="", session_id=""):
            self.asked.append(task)
            return results.pop(0)

    client = Seq(None)
    worker = DshWorker(lambda c: client, Agent(FakeLLM(), mem, logs.append), mem, box, lambda: cfg, logs.append)
    worker.submit(job("一"))
    worker.submit(job("二"))
    worker.run_once()
    worker.run_once()
    box.run_once()
    box.run_once()
    texts = [t for _, t in transport.sent]
    assert texts[0] == TIMEOUT_TEXT and texts[1].startswith("整理后") and len(client.asked) == 2


def test_default_factory_builds_headless_from_config(tmp_path):
    from wechat_groupmate_bot.core.dsh import DshHeadless
    from wechat_groupmate_bot.core.dsh_worker import default_client_factory

    cfg = Config.from_dict({"data_dir": str(tmp_path), "llm": {"api_key": "sk-x"},
                            "dsh": {"command": "C:/dsh.cmd", "permission_mode": "workspace-write", "timeout_sec": 60}})
    c = default_client_factory(lambda m: None)(cfg)
    assert isinstance(c, DshHeadless)
    assert (c._command, c._mode, c._timeout, c._fallback_key) == ("C:/dsh.cmd", "workspace-write", 60, "sk-x")
    assert c._workdir == tmp_path / "dsh-work"


def test_group_session_saved_and_reused_and_completion_logged():
    from wechat_groupmate_bot.core.grants import GrantStore

    cfg = Config.from_dict({"dry_run": False, "segment_delay_sec": 0})
    mem, transport, logs = MemoryStore(), FakeTransport(), []
    box = Outbox(transport, lambda: cfg, logs.append, lambda s: None)
    store = GrantStore()
    client = FakeClient(DshResult(True, text="ok", session_id="session-1", elapsed_sec=42.3))
    worker = DshWorker(lambda c: client, Agent(FakeLLM(), mem, logs.append), mem, box, lambda: cfg,
                       logs.append, sessions=store)
    worker.submit(job("一"))
    worker.run_once()
    assert client.sessions == [("g@chatroom", "")]                 # 第一次：新建
    assert store.get_session("g@chatroom") == "session-1"
    worker.submit(job("二"))
    worker.run_once()
    assert client.sessions[-1] == ("g@chatroom", "session-1")      # 之后：续用
    assert any("DSH 完成" in l and "42" in l for l in logs), logs


def test_failed_run_with_new_session_still_remembers_it():
    from wechat_groupmate_bot.core.grants import GrantStore

    cfg = Config.from_dict({"dry_run": False, "segment_delay_sec": 0})
    mem, transport, logs = MemoryStore(), FakeTransport(), []
    box = Outbox(transport, lambda: cfg, logs.append, lambda s: None)
    store = GrantStore()
    client = FakeClient(DshResult(False, error="超时", timed_out=True, session_id="session-2"))
    worker = DshWorker(lambda c: client, Agent(FakeLLM(), mem, logs.append), mem, box, lambda: cfg,
                       logs.append, sessions=store)
    worker.submit(job())
    worker.run_once()
    assert store.get_session("g@chatroom") == "session-2"
