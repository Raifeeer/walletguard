from arena_agent.providers import (AnthropicProvider, OpenAIProvider, to_anthropic_messages,
                                   to_openai_messages)
from arena_agent.tools import TOOL_DEFINITIONS

HIST = [
    {"role": "user", "content": "seats?"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "t1", "name": "check_availability",
                                                          "arguments": {"tour_id": "saona"}}]},
    {"role": "tool", "tool_call_id": "t1", "name": "check_availability", "content": "{}", "is_error": True},
]


def test_anthropic_payload_and_tool_use_parsing():
    sent = {}

    def post(url, headers, body):
        sent.update(url=url, headers=headers, body=body)
        return {"content": [{"type": "text", "text": "checking"},
                            {"type": "tool_use", "id": "tu_1", "name": "quote_price",
                             "input": {"tour_id": "saona", "pax": 2}}],
                "usage": {"input_tokens": 100, "cache_read_input_tokens": 20, "output_tokens": 7},
                "stop_reason": "tool_use"}

    r = AnthropicProvider("claude-haiku-5-5", api_key="k", post=post).complete("sys", HIST, TOOL_DEFINITIONS)
    assert sent["url"].endswith("/v1/messages") and sent["headers"]["x-api-key"] == "k"
    assert sent["body"]["tools"][0]["input_schema"]["type"] == "object"
    msgs = sent["body"]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[1]["content"][0]["type"] == "tool_use"
    assert msgs[2]["content"][0] == {"type": "tool_result", "tool_use_id": "t1", "content": "{}", "is_error": True}
    assert r.tool_calls[0].name == "quote_price" and r.tool_calls[0].arguments == {"tour_id": "saona", "pax": 2}
    assert (r.input_tokens, r.cached_input_tokens, r.output_tokens) == (120, 20, 7)
    assert r.finish_reason == "tool_use" and not r.tokens_estimated


def test_openai_payload_and_tool_calls_parsing():
    sent = {}

    def post(url, headers, body):
        sent.update(url=url, headers=headers, body=body)
        return {"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "get_weather", "arguments": '{"date": "2026-12-26"}'}}]}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 10}}}

    r = OpenAIProvider("gpt-5-mini", api_key="k", post=post).complete("sys", HIST, TOOL_DEFINITIONS)
    assert sent["headers"]["Authorization"] == "Bearer k"
    assert sent["body"]["tools"][0]["type"] == "function"
    msgs = sent["body"]["messages"]
    assert msgs[0]["role"] == "system" and msgs[2]["tool_calls"][0]["function"]["name"] == "check_availability"
    assert msgs[3] == {"role": "tool", "tool_call_id": "t1", "content": "{}"}
    assert r.tool_calls[0].arguments == {"date": "2026-12-26"} and r.input_tokens == 50 and r.cached_input_tokens == 10


def test_converters_merge_consecutive_roles_for_anthropic():
    msgs = to_anthropic_messages([{"role": "user", "content": "a"}, {"role": "user", "content": "b"}])
    assert len(msgs) == 1 and len(msgs[0]["content"]) == 2
    assert to_openai_messages("s", [])[0] == {"role": "system", "content": "s"}
