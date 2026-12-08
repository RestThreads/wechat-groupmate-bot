from types import SimpleNamespace

import pytest

from wechat_groupmate_bot.core.llm import DeepSeekClient, LLMError


class FakeOpenAI:
    """依次执行 script 里的动作：Exception 就抛，字符串就当回复。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=step))])


def make(script, retries=2):
    fake = FakeOpenAI(script)
    sleeps = []
    client = DeepSeekClient("http://x", "k", "deepseek-chat", retries=retries,
                            _client=fake, _sleep=sleeps.append)
    return client, fake, sleeps


def test_returns_stripped_reply_and_sends_model_and_messages():
    client, fake, _ = make(["  你好呀 \n"])
    msgs = [{"role": "user", "content": "hi"}]
    assert client.complete(msgs) == "你好呀"
    assert fake.calls == [{"model": "deepseek-chat", "messages": msgs}]


def test_retries_then_succeeds_with_backoff():
    client, fake, sleeps = make([RuntimeError("boom"), RuntimeError("boom"), "好了"])
    assert client.complete([]) == "好了"
    assert len(fake.calls) == 3
    assert sleeps == [1, 2]


def test_raises_llmerror_after_all_retries():
    client, fake, _ = make([RuntimeError("a"), RuntimeError("b"), RuntimeError("c")])
    with pytest.raises(LLMError):
        client.complete([])
    assert len(fake.calls) == 3


def test_none_content_becomes_empty_string():
    client, _, _ = make([None])
    assert client.complete([]) == ""


# ---- 工具调用 ----

def tool_resp(content, calls):
    tc = [SimpleNamespace(id=i, type="function", function=SimpleNamespace(name=n, arguments=a))
          for i, n, a in calls]
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tc or None))])


class ToolFake(FakeOpenAI):
    def _create(self, **kw):
        self.calls.append(kw)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def test_chat_passes_tools_and_parses_tool_calls():
    fake = ToolFake([tool_resp(None, [("c1", "ask_dsh", '{"task": "查天气"}')])])
    client = DeepSeekClient("http://x", "k", "m", _client=fake, _sleep=lambda s: None)
    tools = [{"type": "function", "function": {"name": "ask_dsh"}}]
    r = client.chat([{"role": "user", "content": "hi"}], tools=tools, tool_choice="auto")
    assert fake.calls[0]["tools"] == tools and fake.calls[0]["tool_choice"] == "auto"
    assert r.text == ""
    assert [(c.id, c.name, c.arguments) for c in r.tool_calls] == [("c1", "ask_dsh", '{"task": "查天气"}')]
    assert r.assistant_message() == {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "c1", "type": "function",
                        "function": {"name": "ask_dsh", "arguments": '{"task": "查天气"}'}}],
    }


def test_chat_without_tool_calls_and_retry():
    fake = ToolFake([RuntimeError("x"), tool_resp(" 你好 ", [])])
    client = DeepSeekClient("http://x", "k", "m", _client=fake, _sleep=lambda s: None)
    r = client.chat([])
    assert r.text == "你好" and r.tool_calls == ()
    assert r.assistant_message() == {"role": "assistant", "content": "你好"}
    assert "tools" not in fake.calls[1]
