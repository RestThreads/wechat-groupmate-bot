import json

import httpx

from wechat_groupmate_bot.core.dsh import PREFIX, DshClient


class FakePlugin:
    """模拟 dsh-wechat-bridge 插件：/receive 收任务，几轮之后把结果放进 /outbox。"""

    def __init__(self, receive_ok=True, reply_after=1, reply_text="查到了：晴", stray=None, outbox_items=None):
        self.receive_ok, self.reply_after, self.reply_text = receive_ok, reply_after, reply_text
        self.stray = stray or []
        self.received, self.acks, self.headers = [], [], []
        self.polls = 0
        self.outbox_items = outbox_items

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.headers.append(dict(request.headers))
        path = request.url.path
        if path == PREFIX + "/state":
            return httpx.Response(200, json={"ok": True, "版本": "1.4.0"})
        if path == PREFIX + "/receive":
            body = json.loads(request.content)
            self.received.append(body)
            if not self.receive_ok:
                return httpx.Response(200, json={"ok": False, "说": "总开关关着"})
            return httpx.Response(200, json={"ok": True})
        if path == PREFIX + "/outbox":
            self.polls += 1
            items = list(self.stray) if self.polls == 1 else []
            if self.received and self.polls >= self.reply_after and self.reply_text is not None:
                items.append({"chat": self.received[-1]["chat"], "text": self.reply_text, "images": ["a.png"]})
                self.reply_text = None
            return httpx.Response(200, json={"ok": True, "消息": items})
        if path == PREFIX + "/outbox/ack":
            self.acks.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def make(plugin, timeout=10, token=""):
    clock, logs = Clock(), []
    http = httpx.Client(base_url="http://dsh", transport=httpx.MockTransport(plugin))
    client = DshClient("http://dsh", token=token, timeout_sec=timeout, poll_sec=2, log=logs.append,
                       http=http, clock=clock, sleep=clock.sleep)
    return client, clock, logs


def test_ping():
    client, _, _ = make(FakePlugin())
    assert client.ping() == (True, "DSH 插件在线（1.4.0）")


def test_ask_success_matches_own_tag_and_drops_strays():
    plugin = FakePlugin(reply_after=2, stray=[{"chat": "wgb-old", "text": "上次超时的结果"}])
    client, clock, logs = make(plugin, token="secret")
    r = client.ask("查上海天气", "阿强", "wxid_a", "周末群")
    assert r.ok and r.text == "查到了：晴"
    sent = plugin.received[0]
    assert sent["chat"].startswith("wgb-") and sent["chat"] == sent["chatId"]
    assert sent["sender"] == "阿强" and sent["senderId"] == "wxid_a" and sent["chatType"] == "private"
    assert "周末群" in sent["text"] and "查上海天气" in sent["text"]
    assert plugin.acks == [{"ok": True, "chat": sent["chat"]}]
    assert any("wgb-old" in l for l in logs) and any("图片" in l for l in logs)
    assert all(h.get("x-bridge-token") == "secret" for h in plugin.headers)
    assert clock.t == 4          # 轮询了两次


def test_ask_rejected_by_plugin():
    client, _, _ = make(FakePlugin(receive_ok=False))
    r = client.ask("x", "阿强", "wxid_a", "群")
    assert not r.ok and not r.timed_out and "总开关" in r.error


def test_ask_times_out():
    client, clock, _ = make(FakePlugin(reply_text=None), timeout=10)
    r = client.ask("x", "阿强", "wxid_a", "群")
    assert not r.ok and r.timed_out and clock.t >= 10


def test_connection_error_is_reported():
    def boom(request):
        raise httpx.ConnectError("refused")

    client, _, _ = make(boom)
    assert client.ping()[0] is False
    r = client.ask("x", "阿强", "wxid_a", "群")
    assert not r.ok and "refused" in r.error


def test_transient_poll_error_keeps_waiting():
    plugin = FakePlugin(reply_after=3)
    calls = {"n": 0}

    def flaky(request):
        if request.url.path.endswith("/outbox"):
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ReadTimeout("slow")
        return plugin(request)

    client, _, _ = make(flaky)
    assert client.ask("x", "阿强", "wxid_a", "群").ok


def test_timeout_result_carries_tag_and_drain_waits_for_late_result():
    plugin = FakePlugin(reply_text=None)
    client, clock, logs = make(plugin, timeout=4)
    r = client.ask("慢任务", "阿强", "wxid_a", "群")
    assert r.timed_out and r.tag.startswith("wgb-")
    # 迟到的结果在第 2 次轮询时出现
    plugin.stray = []
    late = {"n": 0}
    orig = plugin.__call__

    def handler(request):
        if request.url.path.endswith("/outbox"):
            late["n"] += 1
            if late["n"] == 2:
                return httpx.Response(200, json={"ok": True, "消息": [{"chat": r.tag, "text": "迟到的答案"}]})
            return httpx.Response(200, json={"ok": True, "消息": []})
        return orig(request)

    client2, _, logs2 = make(handler, timeout=10)
    assert client2.drain({r.tag}, wait_sec=10) == set()
    assert any("迟到" in l for l in logs2)


def test_drain_gives_up_after_wait():
    client, clock, _ = make(FakePlugin(reply_text=None))
    assert client.drain({"wgb-x"}, wait_sec=5) == {"wgb-x"}
    assert clock.t >= 5
