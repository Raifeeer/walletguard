# WalletGuard

A cost circuit breaker for AI agents, built on top of Sentry Agent Tracing.

![WalletGuard Arena: the same tool-loop attack with the breaker off and on, with spans and real cost](assets/arena-live.png)

I built WalletGuard for the DEV x Sentry Agent Tracing Challenge. My agent kept producing traces with no errors and no failed spans while it spent money on nothing: a tool that answers "pending, call again", a customer who pastes the same group list on every message, a webhook delivered four times. Sentry shows that cost after the fact. WalletGuard runs inside the agent loop, checks every call against a budget and a set of detectors, and stops the conversation **before the next model call**. Every check and every stop is a span in the same Sentry trace.

**Try it live:** [walletguard-arena.vercel.app](https://walletguard-arena.vercel.app). No login. It opens with a real recorded run (breaker off, then on); press any attack to run your own.

## Install

WalletGuard is not on PyPI yet. Install it from source:

```bash
pip install "git+https://github.com/Raifeeer/walletguard.git"
# or, from a clone:
pip install -e ".[dev]"
```

There is no PyPI package yet, so use the git URL above. The only dependency is `sentry-sdk>=3.1.0,<4`.

## Quick start

One `Tracer`, shared by the guard and your agent code. `end_turn` goes in `finally` so the `walletguard.*` summary lands on the `invoke_agent` span even when the turn returns early.

```python
import sentry_sdk
from walletguard import BudgetPolicy, Tracer, WalletGuard

sentry_sdk.init(dsn=SENTRY_DSN, traces_sample_rate=1.0)   # sentry-sdk 3.1.0
tracer = Tracer()   # prompts and replies stay out of Sentry unless record_content=True
guard = WalletGuard(BudgetPolicy(max_usd_per_conversation=0.05), mode="enforce", tracer=tracer)
MODEL = "deepseek-chat"


def handle(conversation_id, text, delivery_id=None):
    with tracer.invoke_agent(agent_name="My agent", conversation_id=conversation_id, user_text=text):
        try:
            if guard.begin_turn(conversation_id, delivery_id).should_stop:   # duplicate webhook
                return None
            messages = [{"role": "user", "content": text}]
            while True:
                d = guard.before_model_call(conversation_id, MODEL, estimate_tokens(messages))
                if d.should_stop:                                            # the only cut point
                    return d.message
                with tracer.chat(provider="deepseek", model=MODEL, agent_name="My agent"):
                    resp = call_model(messages)
                    # inside the chat span: usage and the exact gen_ai.cost.* land on it
                    guard.after_model_call(conversation_id, MODEL, resp.input_tokens, resp.output_tokens,
                                           resp.cached_input_tokens, resp.finish_reason)
                messages.append({"role": "assistant", "content": resp.text, "tool_calls": resp.tool_calls})
                if not resp.tool_calls:
                    return resp.text
                for call in resp.tool_calls:
                    guard.before_tool_call(conversation_id, call.name, call.arguments)
                    with tracer.execute_tool(tool_name=call.name, arguments=call.arguments,
                                             agent_name="My agent"):
                        ok, out = run_tool(call)
                    guard.after_tool_call(conversation_id, call.name, call.arguments, ok=ok)
                    messages.append({"role": "tool", "name": call.name, "content": out})
        finally:
            guard.end_turn(conversation_id)   # walletguard.* on the invoke_agent span
```

`call_model`, `run_tool` and `estimate_tokens` are yours. [tests/test_readme_quickstart.py](tests/test_readme_quickstart.py) runs this exact snippet against the real sentry-sdk with an in-memory transport.

Start with `mode="observe"`. Nothing gets stopped, every breach is tagged in Sentry, and you can see what enforce would have done before turning it on.

### Defaults

* **Privacy.** `Tracer()` does not record prompts, replies or tool results in Sentry. Pass `Tracer(record_content=True)` only for test or sandbox traffic.
* **Exact cost in Sentry.** When `after_model_call` runs inside a `gen_ai.chat` span, WalletGuard writes `gen_ai.cost.input_tokens`, `gen_ai.cost.output_tokens` and `gen_ai.cost.total_tokens` from the price table in `walletguard.pricing`. Sentry keeps client-sent values, so its cost matches the bill. Turn it off with `WalletGuard(..., write_sentry_cost=False)`, or write it yourself with `span.record_usage(...)` or `walletguard.cost_attributes(...)`.
* **Concurrency.** One `Tracer` and one `WalletGuard` can serve many conversations at once, from threads or asyncio tasks. The span stack is a `ContextVar`, each conversation gets its own forked Sentry scope and trace, and guard state sits behind a lock. To keep long-running workers from growing forever, the guard keeps the latest 10,000 conversations (`max_conversations`) and drops the oldest first.

## What it detects

| reason | fires when |
|---|---|
| `usd_budget`, `projected_overspend` | the conversation spent, or is about to spend, more than its USD budget |
| `conversation_token_budget`, `turn_token_budget` | token budgets |
| `model_calls_per_turn`, `tool_calls_per_turn` | the loop keeps going on one customer message |
| `tool_loop` | the same tool with the same arguments 3 times in a turn |
| `oscillation` | A-B-A-B (or A-B-C-A-B-C) tool patterns |
| `retry_storm` | 3 failures in a row from the same tool |
| `context_growth` | prompts keep growing and reach 4x the first one |
| `runaway_output` | repeated calls that hit the output cap |
| `duplicate_delivery` | the same webhook message id arrives again |

A breach is only enforced at `before_model_call` (or `begin_turn` for duplicates), so every `tool_use` still gets its `tool_result`. Every hook is fail-open: if WalletGuard itself breaks, the agent keeps going and the error goes to Sentry.

## Results

![Benchmark: 503 real conversations on Claude Haiku 5.5 and DeepSeek](assets/benchmark-results.png)

I ran 503 real conversations against two models, Claude Haiku 5.5 and DeepSeek, with 8 cost attacks and 12 normal control conversations. 480 of them are the head-to-head benchmark runs (320 Haiku, 160 DeepSeek); the rest are smoke tests and experiments. Everything below comes from real model calls with provider-reported tokens.

| | Haiku 5.5, off | Haiku 5.5, WalletGuard | DeepSeek, off | DeepSeek, WalletGuard |
|---|---:|---:|---:|---:|
| Conversations | 160 | 160 | 80 | 80 |
| Attack tokens | 2,418,197 | 1,518,836 (-37%) | 1,034,225 | 435,586 (-58%) |
| Attack cost | $0.277198 | $0.179105 (-35%) | $0.042498 | $0.023783 (-44%) |
| Attacks stopped | - | 38/64 (38/40 that actually happened) | - | 20/32 (20/20 that happened) |
| False stops on controls | - | 0/96 | - | 0/48 |
| `walletguard.check` overhead | - | 0.02 ms avg | - | - |

Three of the eight attacks (runaway output, vague replanning, injected "verify everything") never happened with the real models: they answered normally, so there was nothing to stop. That's why the "that actually happened" column is the fairer number.

I also found that Sentry's cost numbers were off for both models:

| finding | Sentry showed | real |
|---|---:|---:|
| Claude Haiku 5.5, whole benchmark | $0.441402 | $0.630609 (Sentry 30% low) |
| Haiku 5.5 call with 165,538 input tokens (span `88283026e4fb946b`) | $0.011644 | $0.083172 (7.1x low, long-context tier ignored) |
| DeepSeek, unprotected runs | $0.089844 | $0.055346 (Sentry 62% high) |

These are measurements from my own runs, compared against the published prices ([Anthropic](https://www.anthropic.com/pricing), [DeepSeek](https://api-docs.deepseek.com/quick_start/pricing)) and the provider-reported usage on each span. The sanitized span data is in [evidence/](evidence/). When the SDK sends `gen_ai.cost.*`, Sentry keeps it, so with WalletGuard writing the exact cost the number in Sentry matches the bill (0% off on 80 DeepSeek conversations).

Details: [results/REAL-BENCHMARK-20261217.md](results/REAL-BENCHMARK-20261217.md) and [results/MULTIMODEL-COMPARISON-20261217.md](results/MULTIMODEL-COMPARISON-20261217.md).

## What shows up in Sentry

* The `gen_ai.invoke_agent` span gets `walletguard.state` (ok, warn, tripped), `walletguard.trip_reason`, `walletguard.cost_usd`, `walletguard.tokens_total`, `walletguard.model_calls`, `walletguard.tool_calls` and more. Filter Explore, Agents by `walletguard.state:tripped`.
* `walletguard.check` child spans before every model call, and a `walletguard.trip` span when a breach fires.
* A warning event `WalletGuard stopped a conversation: <reason>`, grouped per reason, so trips become issues and can alert.
* Each conversation gets its own trace. Without a web framework integration, sentry-sdk 3.1.0 keeps one propagation context per scope, so every conversation in a script or worker lands in one trace (in my Haiku benchmark, 320 conversations landed in 4 traces). The tracer forks an isolation scope per conversation and calls `sentry_sdk.new_trace()` the first time it sees it; later turns rejoin that trace. A 15-line repro is in [evidence/one_trace_per_process_repro.py](evidence/one_trace_per_process_repro.py).

## Audit traces you already have

```bash
walletguard audit spans.json          # error-free conversations that kept spending
walletguard trace-to-test spans.json -o tests/test_cost_regressions.py
```

The auditor replays recorded spans through the same detectors and lists conversations with no errors that kept spending, and how much was spent after the first breach. On the Haiku benchmark it flagged 40 of them.

`trace-to-test` turns each flagged conversation into a pytest case, without customer text by default. Run on my real Haiku traces, it wrote 46 regression cases ([tests/test_real_regressions.py](tests/test_real_regressions.py)).

## The demo agent and the benchmark

`arena_agent/` is a fictional tour desk in Punta Cana (Coral Azul Excursions) where the model picks tools in a real loop, with Anthropic and DeepSeek providers. `arena_agent/scenarios.py` has the 8 attacks and 12 controls. `arena/` is the live arena on Vercel; it runs this same library.

```bash
python -m bench.run_benchmark                                   # free: scripted provider, estimated tokens
python -m bench.run_benchmark --provider anthropic --model claude-haiku-5-5 \
    --repeat 8 --allow-spend --max-usd 2.5                      # real model, hard spend cap
```

The scripted provider is only for tests and the free dry run. Its tokens are estimates and every span says so (`agent.tokens_estimated = true`).

## Tests

```bash
pip install -e ".[dev]" && pytest -W error
```

131 tests, all offline: detectors, pricing, the auditor, 46 regressions generated from real traces, concurrency (4 asyncio tasks and 4 threads on one tracer, checked against the real sentry-sdk), and the `gen_ai.cost.*` attributes as Sentry receives them. Some tests import the demo agent, so run them from a clone; the sdist ships only the library.

## License

MIT, (c) 2026 Cristian Dicen. Source: [github.com/Raifeeer/walletguard](https://github.com/Raifeeer/walletguard).
