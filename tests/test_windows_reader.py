"""用假的 wechatauto 验证 Windows 收发层「读库 → Event」这条新写的路径。

发送代码是原样搬来的，只能在 Windows 真机上验证（见 README 的冒烟测试）。
"""
import sys
import time
import types

import pytest


class FakeDB:
    wxid = "wxid_me"

    def group_id_to_name(self, username):
        return {"123@chatroom": "周末群"}.get(username, "")

    def get_nickname(self, username):
        return {"wxid_a": "阿强", "wxid_me": "我自己"}.get(username, "")


class FakeListener:
    last = None

    def __init__(self, db, interval=0.4):
        self.callbacks = []
        self._thread = None
        FakeListener.last = self

    def add_all(self, cb):
        self.callbacks.append(cb)

    def start(self):
        pass

    def stop(self):
        pass

    def push(self, msg):
        for cb in self.callbacks:
            cb(msg, self)


@pytest.fixture
def backend(monkeypatch):
    pkg = types.ModuleType("wechatauto")
    pkg.WeChatDB = FakeDB
    pkg.WeChatGUI = object
    db_mod = types.ModuleType("wechatauto.db")
    db_mod.Listener = FakeListener
    pkg.db = db_mod
    monkeypatch.setitem(sys.modules, "wechatauto", pkg)
    monkeypatch.setitem(sys.modules, "wechatauto.db", db_mod)

    from wechat_groupmate_bot.wechat.windows_backend import WindowsTransport

    events = []
    t = WindowsTransport(log=lambda s: None)
    t.start(events.append)
    yield t, events, FakeListener.last
    t.stop()


def msg(**kw):
    base = {"username": "123@chatroom", "type": "文本", "content": "wxid_a:\n@小助手 你好",
            "sender_username": "wxid_a", "create_time": time.time()}
    return {**base, **kw}


def test_group_text_becomes_event(backend):
    t, events, listener = backend
    listener.push(msg())
    assert len(events) == 1
    ev = events[0]
    assert (ev.chat_id, ev.chat_name, ev.sender_name) == ("123@chatroom", "周末群", "阿强")
    assert ev.text == "@小助手 你好" and "@小助手" in ev.raw
    assert ev.is_group and not ev.is_self
    assert t.is_connected()


def test_private_chat_old_and_duplicate_messages_are_dropped(backend):
    _, events, listener = backend
    listener.push(msg(username="wxid_a"))                      # 私聊
    listener.push(msg(create_time=time.time() - 3600))         # 启动前的旧消息
    m = msg()
    listener.push(m)
    listener.push(m)                                           # 重复投递
    assert len(events) == 1


def test_own_message_is_marked_is_self(backend):
    _, events, listener = backend
    listener.push(msg(sender_username="wxid_me"))
    assert events[0].is_self is True


def test_image_and_unknown_types(backend):
    _, events, listener = backend
    listener.push(msg(type="图片", content="<msg><img/></msg>", create_time=time.time()))
    listener.push(msg(type="语音", content="<voice/>", sender_username="wxid_b"))
    assert [e.text for e in events] == ["（发来一张图片）"]


def test_quote_reply_mention_uses_only_the_title_not_the_quoted_text(backend):
    _, events, listener = backend
    xml = ("<msg><appmsg><title>@小助手 帮我看看</title>"
           "<refermsg><content>别人之前说过 @小助手 的坏话</content></refermsg></appmsg></msg>")
    listener.push(msg(type="文件/链接/卡片", content=xml))
    quote = "<msg><appmsg><title>好的呀</title><refermsg><content>@小助手 在吗</content></refermsg></appmsg></msg>"
    listener.push(msg(type="文件/链接/卡片", content=quote, create_time=time.time() + 1))
    assert "@小助手" in events[0].raw and events[0].text.endswith("帮我看看")
    assert "@小助手" not in events[1].raw                     # 被引用的话不算 @
    assert events[1].text == "（引用：@小助手 在吗）好的呀"
