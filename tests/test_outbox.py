from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core.outbox import Outbox, OutItem
from wechat_groupmate_bot.wechat.fake import FakeTransport


def make(**cfg):
    t = FakeTransport()
    logs, sleeps = [], []
    conf = Config.from_dict({"dry_run": False, "segment_delay_sec": 1.5, **cfg})
    return Outbox(t, lambda: conf, logs.append, sleeps.append), t, logs, sleeps


def test_sends_segments_in_order_with_delay_between():
    box, t, _, sleeps = make()
    box.put(OutItem("群", ["一", "二", "三"]))
    assert box.run_once() is True
    assert t.sent == [("群", "一"), ("群", "二"), ("群", "三")]
    assert sleeps == [1.5, 1.5]
    assert box.sent_count == 3


def test_run_once_on_empty_queue_returns_false():
    box, *_ = make()
    assert box.run_once() is False


def test_dry_run_logs_but_does_not_send():
    box, t, logs, _ = make(dry_run=True)
    box.put(OutItem("群", ["你好"]))
    box.run_once()
    assert t.sent == []
    assert any("[试运行]" in l and "你好" in l for l in logs)


def test_failure_drops_remaining_segments_of_that_item_only():
    box, t, logs, _ = make()
    t.fail_sends = True
    box.put(OutItem("群", ["一", "二"]))
    box.put(OutItem("群2", ["三"]))
    box.run_once()
    t.fail_sends = False
    box.run_once()
    assert t.sent == [("群2", "三")]
    assert any("发送失败" in l for l in logs)


def test_transport_exception_is_caught():
    box, t, logs, _ = make()

    def boom(chat, text):
        raise RuntimeError("uia dead")

    t.send_text = boom
    box.put(OutItem("群", ["一"]))
    assert box.run_once() is True
    assert any("发送异常" in l for l in logs)
