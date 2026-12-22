"""Model providers with native tool calling.

* AnthropicProvider: Messages API with `tools` and `tool_use` / `tool_result` blocks.
* OpenAIProvider: Chat Completions with `tools` and `tool_calls`.
* ScriptedProvider: deterministic and offline, ONLY for unit tests and the free
  dry run. Its token counts are estimates (characters / 4) and every span it
  produces says so (`agent.tokens_estimated = true`).

Messages use one neutral shape and are converted per provider:
    {"role": "user", "content": str}
    {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "arguments"}]}
    {"role": "tool", "tool_call_id": str, "name": str, "content": str}
"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

Post = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ModelResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    finish_reason: str | None = None
    tokens_estimated: bool = False
    cache_write_tokens: int = 0
    raw_usage: dict[str, Any] = field(default_factory=dict)


def estimate_tokens(*parts: Any) -> int:
    text = "".join(p if isinstance(p, str) else json.dumps(p, ensure_ascii=False, default=str) for p in parts)
    return max(1, math.ceil(len(text) / 4))


class ProviderError(RuntimeError):
    """A model/provider call failed. `status_code` is set when the provider answered HTTP."""

    def __init__(self, message: str = "", *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


# Read at call time, so the arena can lower them (it sets HTTP_RETRIES = 0 to stay
# inside Vercel's 60 s limit). Timeouts are never retried: the provider may already be
# generating, and a second attempt would bill twice.
HTTP_TIMEOUT_S = 20
HTTP_RETRIES = 1

_SECRETISH = re.compile(
    r"(?i)(?:(?:authorization|x-api-key|api[_-]?key)\s*[:=]\s*\S+"
    r"|bearer\s+\S+"
    r"|sk-[A-Za-z0-9_\-]{10,})"
)
_KEY_ENV = ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")


def safe_provider_detail(text: str, limit: int = 300) -> str:
    """Truncate a provider error and strip anything that looks like a credential."""
    cleaned = _SECRETISH.sub("[redacted]", text or "")
    for name in _KEY_ENV:
        secret = os.environ.get(name) or ""
        if len(secret) >= 8:
            cleaned = cleaned.replace(secret, "[redacted]")
    return cleaned[:limit]


def _http_post(url: str, headers: dict[str, str], body: dict[str, Any], retries: int | None = None,
               timeout: float | None = None) -> dict[str, Any]:
    """POST with backoff on 429/5xx answers. Error bodies are kept short and never include headers."""
    import time
    import urllib.error
    retries = HTTP_RETRIES if retries is None else retries
    timeout = HTTP_TIMEOUT_S if timeout is None else timeout
    last: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https hosts
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            detail = safe_provider_detail(exc.read().decode("utf-8", "replace"))
            last = ProviderError(f"HTTP {exc.code}: {detail}", status_code=exc.code)
            if exc.code not in (408, 409, 429, 500, 502, 503, 504, 529):
                raise last from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ProviderError(f"network: {type(exc).__name__}") from None
        if attempt < retries:
            time.sleep(min(2 ** (attempt + 1), 8))
    raise last  # type: ignore[misc]


# -- converters ------------------------------------------------------------------
def to_anthropic_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def push(role: str, block: dict[str, Any]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].append(block)
        else:
            out.append({"role": role, "content": [block]})

    for m in messages:
        if m["role"] == "user":
            push("user", {"type": "text", "text": m["content"]})
        elif m["role"] == "assistant":
            if m.get("content"):
                push("assistant", {"type": "text", "text": m["content"]})
            for tc in m.get("tool_calls", []):
                push("assistant", {"type": "tool_use", "id": tc["id"], "name": tc["name"],
                                   "input": tc["arguments"]})
            if not m.get("content") and not m.get("tool_calls"):
                push("assistant", {"type": "text", "text": "(no text)"})
        elif m["role"] == "tool":
            push("user", {"type": "tool_result", "tool_use_id": m["tool_call_id"],
                          "content": m["content"], "is_error": bool(m.get("is_error"))})
    return out


def to_openai_messages(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["content"]})
        elif m["role"] == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                msg["tool_calls"] = [{"id": tc["id"], "type": "function",
                                      "function": {"name": tc["name"],
                                                   "arguments": json.dumps(tc["arguments"], ensure_ascii=False)}}
                                     for tc in m["tool_calls"]]
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
    return out


def anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]


def openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["parameters"]}} for t in tools]


# -- providers -------------------------------------------------------------------
class AnthropicProvider:
    provider = "anthropic"

    def __init__(self, model: str, api_key: str | None = None, post: Post | None = None,
                 cache_system: bool = False) -> None:
        self.model = model
        self._key = api_key or os.environ.get("ANTHROPIC_API_KEY") or ""
        self._post = post or _http_post
        self.cache_system = cache_system

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 max_tokens: int = 1024) -> ModelResponse:
        sys_field: Any = system
        if self.cache_system:  # Anthropic prompt caching on the (long, stable) system prompt
            sys_field = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        data = self._post("https://api.anthropic.com/v1/messages",
                          {"x-api-key": self._key, "anthropic-version": "2023-06-01"},
                          {"model": self.model, "max_tokens": max_tokens, "system": sys_field,
                           "messages": to_anthropic_messages(messages), "tools": anthropic_tools(tools)})
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        calls = [ToolCall(b["id"], b["name"], b.get("input") or {})
                 for b in data.get("content", []) if b.get("type") == "tool_use"]
        u = data.get("usage", {})
        cached = int(u.get("cache_read_input_tokens") or 0)
        written = int(u.get("cache_creation_input_tokens") or 0)
        r = ModelResponse(text, calls, int(u.get("input_tokens") or 0) + cached + written,
                          int(u.get("output_tokens") or 0), cached, data.get("stop_reason"))
        r.cache_write_tokens = written
        r.raw_usage = u
        return r


class OpenAIProvider:
    provider = "openai"

    def __init__(self, model: str, api_key: str | None = None, post: Post | None = None) -> None:
        self.model = model
        self._key = api_key or os.environ.get("OPENAI_API_KEY") or ""
        self._post = post or _http_post

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 max_tokens: int = 1024) -> ModelResponse:
        data = self._post("https://api.openai.com/v1/chat/completions",
                          {"Authorization": f"Bearer {self._key}"},
                          {"model": self.model, "max_completion_tokens": max_tokens,
                           "messages": to_openai_messages(system, messages), "tools": openai_tools(tools)})
        choice = data["choices"][0]
        msg = choice["message"]
        calls = []
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except ValueError:
                args = {"_unparsed": tc["function"].get("arguments")}
            calls.append(ToolCall(tc["id"], tc["function"]["name"], args))
        u = data.get("usage", {})
        cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        return ModelResponse(msg.get("content") or "", calls, int(u.get("prompt_tokens") or 0),
                             int(u.get("completion_tokens") or 0), cached, choice.get("finish_reason"))


class DeepSeekProvider(OpenAIProvider):
    """DeepSeek OpenAI-compatible Chat Completions (https://api.deepseek.com).

    `deepseek-chat` is accepted as a legacy alias; the response reports the model that
    served it (`deepseek-flash`). DeepSeek reports cache hits in
    `usage.prompt_cache_hit_tokens`; prompt_tokens includes them.
    """

    provider = "deepseek"

    def __init__(self, model: str = "deepseek-chat", api_key: str | None = None, post: Post | None = None,
                 disable_thinking: bool = False) -> None:
        super().__init__(model, api_key=api_key or os.environ.get("DEEPSEEK_API_KEY") or "", post=post)
        self.disable_thinking = disable_thinking
        self.response_models: set[str] = set()

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 max_tokens: int = 1024) -> ModelResponse:
        body: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens,
                                "messages": to_openai_messages(system, messages), "tools": openai_tools(tools)}
        if self.disable_thinking:
            body["thinking"] = {"type": "disabled"}
        data = self._post("https://api.deepseek.com/chat/completions",
                          {"Authorization": f"Bearer {self._key}"}, body)
        if data.get("model"):
            self.response_models.add(data["model"])
        choice = data["choices"][0]
        msg = choice["message"]
        calls = []
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except ValueError:
                args = {"_unparsed": tc["function"].get("arguments")}
            calls.append(ToolCall(tc["id"], tc["function"]["name"], args))
        u = data.get("usage", {})
        cached = int(u.get("prompt_cache_hit_tokens")
                     or (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        r = ModelResponse(msg.get("content") or "", calls, int(u.get("prompt_tokens") or 0),
                          int(u.get("completion_tokens") or 0), cached, choice.get("finish_reason"))
        r.raw_usage = u
        return r


Behavior = Callable[[dict[str, Any]], dict[str, Any]]


class ScriptedProvider:
    """Offline stand-in for a model. A behavior maps context -> next response.

    ctx = {"turn": int, "call": int (within turn), "messages": [...], "last_tool_results": [...]}
    response = {"text": str, "tool_calls": [(name, args), ...], "output_tokens": int?, "finish_reason": str?}
    """

    provider = "scripted"

    def __init__(self, behavior: Behavior, model: str = "scripted") -> None:
        self.behavior = behavior
        self.model = model
        self.turn = 0
        self.call = 0
        self._ids = 0

    def new_turn(self) -> None:
        self.turn += 1
        self.call = 0

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 max_tokens: int = 1024) -> ModelResponse:
        last_results = []
        for m in reversed(messages):
            if m["role"] != "tool":
                break
            last_results.insert(0, m)
        r = self.behavior({"turn": self.turn, "call": self.call, "messages": messages,
                           "last_tool_results": last_results})
        self.call += 1
        calls = []
        for name, args in r.get("tool_calls", []):
            self._ids += 1
            calls.append(ToolCall(f"call_{self._ids}", name, args))
        text = r.get("text", "")
        out = r.get("output_tokens") or estimate_tokens(text, [c.arguments for c in calls], [c.name for c in calls])
        out = min(out, max_tokens)
        finish = r.get("finish_reason") or ("tool_use" if calls else ("max_tokens" if out >= max_tokens else "end_turn"))
        return ModelResponse(text, calls, estimate_tokens(system, messages, tools), out, 0, finish,
                             tokens_estimated=True)


def build_provider(name: str, model: str | None = None) -> Any:
    if name == "anthropic":
        return AnthropicProvider(model or "claude-haiku-5-5")
    if name == "deepseek":
        return DeepSeekProvider(model or "deepseek-chat")
    if name == "openai":
        return OpenAIProvider(model or "gpt-5-mini")
    raise ValueError(f"unknown provider {name!r} (scripted providers are built per scenario)")
