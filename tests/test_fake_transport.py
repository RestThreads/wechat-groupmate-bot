import io

import pytest

from wechat_groupmate_bot.wechat.fake import FakeTransport, make_group_event, run_console


def test_emit_reaches_handler_and_send_is_recorded():
    t = FakeTransport()
    got = []
    t.start(got.append)
    ev = make_group_event("@小助手 你好", chat_name="周末群", sender_name="阿强")
    t.emit(ev)
    assert got == [ev]
    assert ev.is_group and ev.chat_name == "周末群" and ev.text == "@小助手 你好"
    assert ev.raw == "@小助手 你好"

    assert t.send_text("周末群", "你好呀") is True
    assert t.sent == [("周末群", "你好呀")]


def test_fail_sends_returns_false_and_records_nothing():
    t = FakeTransport()
    t.fail_sends = True
    assert t.send_text("群", "x") is False
    assert t.sent == []


def test_connected_flag_follows_start_stop():
    t = FakeTransport()
    assert not t.is_connected()
    t.start(lambda e: None)
    assert t.is_connected()
    t.stop()
    assert not t.is_connected()


def test_emit_before_start_raises():
    with pytest.raises(RuntimeError):
        FakeTransport().emit(make_group_event("hi"))


def test_run_console_parses_lines():
    t = FakeTransport()
    got = []
    t.start(got.append)
    run_console(t, io.StringIO("测试群|小红|@小助手 在吗\n\n格式错误\n"))
    assert len(got) == 1
    assert (got[0].chat_name, got[0].sender_name, got[0].text) == ("测试群", "小红", "@小助手 在吗")
