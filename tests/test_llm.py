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
