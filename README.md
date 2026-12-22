# WalletGuard

A cost circuit breaker for AI agents, built on top of Sentry Agent Tracing.

Sentry priced a 165K-token Haiku call 7.1x below Anthropic's long-context rate. That span, and a tool loop that never raised an error, are why this exists.

![WalletGuard Arena: the same tool-loop attack with the breaker off and on, with spans and real cost](assets/arena-live.png)

I built WalletGuard for the DEV x Sentry Agent Tracing Challenge. My agent kept producing traces with no errors and no failed spans while it spent money on nothing: a tool that answers "pending, call again", a customer who pastes the same group list on every message, a webhook delivered four times. Sentry shows that cost after the fact. WalletGuard runs inside the agent loop, checks every call against a budget and a set of detectors, and stops the conversation **before the next model call**. Every check and every stop is a span in the same Sentry trace.

**Try it live:** [walletguard-arena.vercel.app](https://walletguard-arena.vercel.app). No login. It opens with a real recorded run (breaker off, then on); press any attack to run your own.

## Install

WalletGuard is not on PyPI yet. Install it from GitHub:

```bash
pip install "git+https://github.com/Raifeeer/walletguard.git"
# or, from a clone:
pip install -e ".[dev]"
```

The only dependency is `sentry-sdk>=3.1.0,<4`.

## Quick start

One `Tracer`, shared by the guard and your agent code. `end_turn` goes in `finally` so the `walletguard.*` summary lands on the `invoke_agent` span even when the turn returns early. Pass `ok=False` when the turn failed, so a webhook `delivery_id` can be retried if no side-effecting tool ran.

```python
import sentry_sdk
from walletguard import BudgetPolicy, Tracer, WalletGuard

sentry_sdk.init(dsn=SENTRY_DSN, traces_sample_rate=1.0)   # sentry-sdk 3.1.0
tracer = Tracer()   # prompts and replies stay out of Sentry unless record_content=True
guard = WalletGuard(BudgetPolicy(max_usd_per_conversation=0.05), mode="enforce", tracer=tracer)
MODEL = "deepseek-chat"
MAX_TOKENS = 600   # what you send to the provider; WalletGuard reserves its worst-case cost


def handle(conversation_id, text, delivery_id=None):
    with tracer.invoke_agent(agent_name="My agent", conversation_id=conversation_id, user_text=text):
        turn_ok = False
        try:
            first = guard.begin_turn(conversation_id, delivery_id)
            if first.should_stop:          # a duplicate webhook (skip), or a conversation already stopped
                turn_ok = True
                return first.message if first.action == "stop" else None
            messages = [{"role": "user", "content": text}]
            while True:
                d = guard.before_model_call(conversation_id, MODEL, estimate_tokens(messages),
                                            max_output_tokens=MAX_TOKENS)
                if d.should_stop:                          # stays stopped until guard.reset()
                    turn_ok = True
                    return d.message
                with tracer.chat(provider="deepseek", model=MODEL, agent_name="My agent"):
                    try:
                        resp = call_model(messages, max_tokens=MAX_TOKENS)
                    except Exception:
                        guard.release_call(conversation_id, d.call_id)   # not billed: free the reservation
                        raise
                    # inside the chat span: usage and the exact gen_ai.cost.* land on it
                    guard.after_model_call(conversation_id, MODEL, resp.input_tokens, resp.output_tokens,
                                           resp.cached_input_tokens, resp.finish_reason, call_id=d.call_id)
                messages.append({"role": "assistant", "content": resp.text, "tool_calls": resp.tool_calls})
                if not resp.tool_calls:
                    turn_ok = True
                    return resp.text
                for call in resp.tool_calls:
                    if guard.before_tool_call(conversation_id, call.name, call.arguments).should_stop:
                        messages.append({"role": "tool", "name": call.name, "content": "skipped: tool limit"})
                        continue                                   # past max_tool_calls_per_turn
                    with tracer.execute_tool(tool_name=call.name, arguments=call.arguments,
                                             agent_name="My agent"):
                        ok, out = run_tool(call)
                    guard.after_tool_call(conversation_id, call.name, call.arguments, ok=ok)
                    messages.append({"role": "tool", "name": call.name, "content": out})
        finally:
            guard.end_turn(conversation_id, ok=turn_ok)   # walletguard.* on the invoke_agent span
```

`call_model`, `run_tool` and `estimate_tokens` are yours. [tests/test_readme_quickstart.py](tests/test_readme_quickstart.py) runs this exact snippet against the real sentry-sdk with an in-memory transport.

Start with `mode="observe"`. Nothing gets stopped, every breach is tagged in Sentry, and you can see what enforce would have done before turning it on.

### Defaults

* **Privacy.** `Tracer()` sends no prompts, replies, tool arguments or tool results to Sentry: not on spans, not in the `walletguard.trip` detail, not in the alert event (which goes out without the stack and its local variables), and not in `trace-to-test` output. Tool calls keep a short fingerprint of their arguments (`walletguard.tool.args_fingerprint`) so repeated identical calls can still be found later; it hides values from casual reading, it is not encryption. A test runs a leaky agent against an in-memory transport and checks that none of its content appears in any span or event. Pass `Tracer(record_content=True)` only for test or sandbox traffic.
* **Stops latch.** In enforce mode, once a conversation is stopped, every later `begin_turn`, `before_model_call` and `before_tool_call` answers stop until you call `guard.reset(conversation_id)` (for example after a person took over). Spend counters survive a reset unless you pass `clear_spend=True`.
* **Failed deliveries can be retried only before a side-effecting tool is attempted.** `begin_turn(conversation_id, delivery_id)` remembers the webhook id so a duplicate is skipped. Close the turn with `end_turn(conversation_id, ok=True)` on success, or `ok=False` when the turn failed. Retrying that same `delivery_id` is safe only when the turn failed before any `side_effect_tool` was attempted: the model timed out, a read-only tool failed, or a side-effecting tool was blocked and never ran. Once a side-effecting tool is attempted, even if it times out or errors without knowing whether it completed, `end_turn(..., ok=False)` keeps the id in `seen_deliveries`, so a webhook retry cannot double-book or double-handoff. The default list is `BudgetPolicy.side_effect_tools = ("create_booking", "handoff_to_human")`; set it to the irreversible tools in your agent.
* **Spend is reserved before the call.** `before_model_call` reserves the worst case of the call (estimated input plus `max_output_tokens` at list price) and checks spent + in flight + this call against the budget, under the lock. `after_model_call(..., call_id=)` swaps it for the real cost; `release_call` drops it if the call failed. In the tests, 50 concurrent calls (threads or asyncio) against a $0.05 cap let exactly 3 through.
* **Exact cost in Sentry.** When `after_model_call` runs inside a `gen_ai.chat` span, WalletGuard writes `gen_ai.cost.input_tokens`, `gen_ai.cost.output_tokens` and `gen_ai.cost.total_tokens` from the price table in `walletguard.pricing`. Sentry keeps client-sent values, so it shows the price-table cost instead of its own estimate. Turn it off with `WalletGuard(..., write_sentry_cost=False)`, or write it yourself with `span.record_usage(...)` or `walletguard.cost_attributes(...)`.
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

A breach is enforced at `before_model_call` (or `begin_turn` for duplicates). A running tool is never interrupted; past the tool limit, or once the conversation is stopped, `before_tool_call` answers skip and the agent returns a placeholder result, so every `tool_use` still gets a `tool_result`. Every hook is fail-open: if WalletGuard itself breaks, the agent keeps going and the error goes to Sentry.

## Results

![Benchmark: 480 conversations on Claude Haiku 5.5 and DeepSeek](assets/benchmark-results.png)

I ran 480 benchmark conversations against two models, Claude Haiku 5.5 (320) and DeepSeek (160), half unprotected and half with WalletGuard in enforce mode, over 8 cost attacks and 12 normal control conversations. Everything below comes from real model calls with provider-reported tokens. Every conversation is a row in [evidence/benchmark-rows.csv](evidence/benchmark-rows.csv) (tokens, cost, calls, stops, latency; no text).

| | Haiku 5.5, off | Haiku 5.5, WalletGuard | DeepSeek, off | DeepSeek, WalletGuard |
|---|---:|---:|---:|---:|
| Conversations | 160 | 160 | 80 | 80 |
| Attack tokens | 2,418,197 | 1,518,836 (-37%) | 1,034,225 | 435,586 (-58%) |
| Attack cost | $0.2772 | $0.1791 (-35%) | $0.0425 | $0.0238 (-44%) |
| Attacks stopped | - | 38/64 | - | 20/32 |
| False stops on controls | - | 0/96 | - | 0/48 |

What the 38/64 hides: three attacks (vague replanning, an injected "verify everything", runaway output) mostly didn't take with these models, and WalletGuard stopped none of them. Replanning and the injection ended in about three calls. Runaway output never crossed the truncation threshold, and the protected runs of it cost 5% more than the unprotected ones. Of the other five attacks it stopped 38 of 40 on Haiku (2 retry storms got through) and 20 of 20 on DeepSeek. The detectors, thresholds, attacks and controls are all mine, and the 12 controls are repeated, not a holdout set.

Overhead, measured with [bench/overhead.py](bench/overhead.py) over 5,000 steps: one agent step (the four hooks around a model call and a tool call) costs WalletGuard 0.031 ms median (0.04 ms p95) with the local recorder and 0.077 ms median (0.09 ms p95) with sentry-sdk 3.1.0 creating real spans. A Haiku call took 1.3 s. Details and what is included: [results/OVERHEAD-20261217.md](results/OVERHEAD-20261217.md).

I also found that Sentry's cost numbers were off for both models:

| finding | Sentry showed | real |
|---|---:|---:|
| Claude Haiku 5.5, whole benchmark | $0.4414 | $0.6306 (Sentry 30% low) |
| Haiku 5.5 call with 165,538 input tokens (span `88283026e4fb946b`) | $0.011644 | $0.083172 (7.1x low: long-context tier ignored, 5x, on top of a low base rate, 1.43x) |
| DeepSeek, unprotected benchmark runs | $0.0898 | $0.0553 (Sentry 62% high) |

The DeepSeek gap moves with the cache-hit share, because Sentry prices cached input at $0: +62% on the 80 unprotected benchmark conversations, +66% on the arena run shown on the live page, +59% on the 25-span sample in [evidence/README.md](evidence/README.md).

These are measurements from my own runs, compared against the published prices ([Anthropic](https://platform.claude.com/docs/en/about-claude/pricing), [DeepSeek](https://api-docs.deepseek.com/quick_start/pricing)) and the provider-reported usage on each span. The long-context span and a DeepSeek sample are in [evidence/](evidence/); the benchmark-wide Sentry totals come from Explore queries on a private org. When the SDK sends `gen_ai.cost.*`, Sentry keeps it: on the 80 DeepSeek enforce conversations it shows $0.036548, the value WalletGuard computed from usage and the price table. That shows Sentry stores the client value; it is only as right as the price table.

Details: [results/REAL-BENCHMARK-20261217.md](results/REAL-BENCHMARK-20261217.md) and [results/MULTIMODEL-COMPARISON-20261217.md](results/MULTIMODEL-COMPARISON-20261217.md).

## What shows up in Sentry

* The `gen_ai.invoke_agent` span gets `walletguard.state` (ok, warn, tripped), `walletguard.trip_reason`, `walletguard.cost_usd`, `walletguard.tokens_total`, `walletguard.model_calls`, `walletguard.tool_calls` and more. Filter Explore, Agents by `walletguard.state:tripped`.
* `walletguard.check` child spans before every model call, and a `walletguard.trip` span when a breach fires.
* A warning event `WalletGuard stopped a conversation: <reason>`, grouped per reason, so trips become issues and can alert.
* Each conversation gets its own trace. Without a web framework integration, sentry-sdk 3.1.0 keeps one propagation context per scope, so every conversation in a script or worker lands in one trace (in my Haiku benchmark, 320 conversations landed in 4 traces). The tracer forks an isolation scope per conversation and calls `sentry_sdk.new_trace()` the first time it sees it; later turns rejoin that trace. A 20-line repro is in [evidence/one_trace_per_process_repro.py](evidence/one_trace_per_process_repro.py).

## Audit traces you already have

```bash
walletguard audit spans.json          # error-free conversations that kept spending
walletguard trace-to-test spans.json -o tests/test_cost_regressions.py
```

The auditor replays recorded spans through the same detectors and lists conversations that kept spending after a breach, split by whether the trace had an error, plus how much was spent after the first breach (a breach queued by the last event of a turn counts too). On the 160 unprotected Haiku conversations it flagged 38, all attacks: 32 with no error anywhere in the trace and 6 with a failing tool. None of the 96 controls. Its replay estimate of what enforce would have saved is $0.1047; the paired benchmark measured $0.0981.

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

165 tests, all offline: detectors, pricing, the auditor, 46 regressions generated from real traces, concurrency (4 asyncio tasks and 4 threads on one tracer, checked against the real sentry-sdk), and the `gen_ai.cost.*` attributes as Sentry receives them. [tests/test_hardening.py](tests/test_hardening.py) holds the adversarial ones: a stop that must hold on the next call and the next turn, 50 concurrent calls (threads and asyncio) against a $0.05 cap, 5,000 tool calls in one turn, a leaky agent checked against an in-memory Sentry transport for any prompt, reply, tool argument or tool result, and 42 malformed arena requests that must not touch the daily budget. Some tests import the demo agent, so run them from a clone; the sdist ships only the library.

## Limits

* State is in memory, per process. Several workers each keep their own counters; a shared store is the next piece.
* The USD cap is as good as the estimate. Input is estimated by the caller (the demo agent uses characters / 4) and output is bounded by the `max_output_tokens` you pass, which should be the `max_tokens` you send to the provider.
* Tool calls have a count limit per turn but no USD cost of their own.
* Prices come from a table with sources and dates. DeepSeek peak hours double its price, and Anthropic's 1-hour cache writes cost 2x; check the table against your provider's terms.
* The benchmark ran before stops latched (v0.1.0 stopped the turn, not the conversation). Latching can only stop more, not less.

## License

MIT, (c) 2026 Cristian Dicen. Source: [github.com/Raifeeer/walletguard](https://github.com/Raifeeer/walletguard).
