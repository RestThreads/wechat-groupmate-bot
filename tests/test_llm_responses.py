from types import SimpleNamespace as NS

import pytest

from wechat_groupmate_bot.config import Config, ConfigError, LLMConfig
from wechat_groupmate_bot.core.agent import ASK_DSH_TOOL
from wechat_groupmate_bot.core.llm import (
    DeepSeekClient, LLMError, LLMReply, ResponsesClient, ToolCall, client_from_config,
    to_responses_input, to_responses_tools,
)


class FakeResponses:
    def __init__(self, outputs):
        self.outputs, self.requests = list(outputs), []

    def create(self, **kw):
        self.requests.append(kw)
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return NS(output=out)


def text_item(text):
    return NS(type="message", content=[NS(type="output_text", text=text)])


def make(outputs):
    fake = FakeResponses(outputs)
    client = ResponsesClient("http://x", "k", "grok", retries=1,
                             _client=NS(responses=fake), _sleep=lambda s: None)
    return client, fake


def test_complete_moves_system_to_instructions_and_joins_text():
    client, fake = make([[NS(type="reasoning"), text_item("在"), text_item("的 ")]])
    assert client.complete([{"role": "system", "content": "人设"},
                            {"role": "user", "content": "在吗"}]) == "在的"
    req = fake.requests[0]
    assert req["model"] == "grok" and req["instructions"] == "人设" and req["store"] is False
    assert req["input"] == [{"role": "user", "content": "在吗"}]
    assert "tools" not in req


def test_chat_converts_tools_and_parses_function_call():
    call = NS(type="function_call", call_id="call_1", id="fc_1", name="ask_dsh", arguments='{"task": "t"}')
    client, fake = make([[call]])
    r = client.chat([{"role": "user", "content": "查"}], tools=[ASK_DSH_TOOL], tool_choice="auto")
    assert r == LLMReply("", (ToolCall("call_1", "ask_dsh", '{"task": "t"}'),))
    tool = fake.requests[0]["tools"][0]
    assert tool["type"] == "function" and tool["name"] == "ask_dsh" and "parameters" in tool
    assert "function" not in tool and fake.requests[0]["tool_choice"] == "auto"


def test_tool_round_trip_is_converted_to_responses_items():
    reply = LLMReply("", (ToolCall("call_1", "ask_dsh", '{"task": "t"}'),))
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
            reply.assistant_message(),
            {"role": "tool", "tool_call_id": "call_1", "content": "结果"}]
    instructions, items = to_responses_input(msgs)
    assert instructions == "s"
    assert items == [
        {"role": "user", "content": "u"},
        {"type": "function_call", "call_id": "call_1", "name": "ask_dsh", "arguments": '{"task": "t"}'},
        {"type": "function_call_output", "call_id": "call_1", "output": "结果"},
    ]


def test_plain_assistant_history_is_kept():
    _, items = to_responses_input([{"role": "assistant", "content": "hi"}])
    assert items == [{"role": "assistant", "content": "hi"}]


def test_non_function_tools_pass_through():
    assert to_responses_tools([{"type": "web_search"}]) == [{"type": "web_search"}]


def test_retries_then_raises():
    client, fake = make([RuntimeError("a"), RuntimeError("b")])
    with pytest.raises(LLMError):
        client.complete([{"role": "user", "content": "x"}])
    assert len(fake.requests) == 2


def test_factory_picks_protocol_and_config_validates():
    assert type(client_from_config(LLMConfig(api="responses", api_key="k"))) is ResponsesClient
    assert type(client_from_config(LLMConfig(api_key="k"))) is DeepSeekClient
    assert Config.from_dict({"llm": {"api": "Responses"}}).llm.api == "responses"
    assert Config.from_dict({}).llm.api == "chat"
    with pytest.raises(ConfigError):
        Config.from_dict({"llm": {"api": "completion"}})
