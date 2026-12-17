# WalletGuard: Claude Haiku 5.5 vs DeepSeek, December 17, 2026

DeepSeek: `deepseek-chat`, an alias the server serves as `deepseek-flash` (DeepSeek-V4.1-Flash). Official off-peak price ([api-docs.deepseek.com](https://api-docs.deepseek.com/quick_start/pricing), read December 17, 2026): $0.15 per million uncached input tokens, $0.003 cached, $0.60 output. The run was between 14:49 and 15:08 Dominican Republic time (18:49-19:08 UTC), off-peak. DeepSeek caches automatically: 82% of input tokens were cache hits.

## DeepSeek balance

- Before: $2.92. After: $2.82. Difference: **$0.10**.
- Cost computed from DeepSeek's reported tokens and the official table: **$0.095159** (benchmark $0.091894 + smoke test $0.003265 + 2 minimal test calls). The balance API only shows cents, and $0.0952 leaves 2.8248, shown as 2.82. It adds up.
- Hard cap: $0.50. Not reached.

## DeepSeek benchmark: 160 conversations (80 unprotected, 80 with WalletGuard enforce)

8 attacks and 12 controls, 4 repetitions, 2 modes. For the comparison I use the same Haiku subset: repetitions 0-3, 160 conversations.

| | Haiku unprotected | Haiku + WalletGuard | DeepSeek unprotected | DeepSeek + WalletGuard |
|---|---:|---:|---:|---:|
| Attacks: tokens (input + output) | 1,207,577 | 753,573 (-37.6%) | 1,034,225 | 435,586 (-57.9%) |
| Attacks: real cost | $0.138369 | $0.088551 (-36.0%) | $0.042498 | $0.023783 (-44.0%) |
| Attacks stopped | - | 19/32 | - | 20/32 |
| Attacks stopped, of those that happened | - | 19/20 | - | 20/20 |
| Controls: real cost | $0.045372 | $0.042647 | $0.012848 | $0.012765 |
| False stops on controls | - | 0/48 | - | 0/48 |
| Mean latency per attack | 9.42 s | 7.00 s | 10.08 s | 6.35 s |

Per attack on DeepSeek (4 repetitions): tool_loop 4/4, oscillation 4/4, retry_storm 4/4, context_bloat 4/4, duplicate_webhooks 4/4. runaway_output, ambiguous_replanning and injected_verification never happened on DeepSeek, same as on Haiku.

Cost per conversation: DeepSeek is cheaper than Haiku 5.5 on this workload ($0.0919 against $0.3149 for 160 conversations), mostly because of its automatic cache at $0.003/M.

## Cost in Sentry against the real bill (checked in Sentry)

| Model / mode | Sentry cost | Real cost | Difference |
|---|---:|---:|---:|
| Haiku 5.5, full benchmark (320 conversations) | $0.441402 | $0.630609 | Sentry **30% low** |
| Haiku 5.5, long context, 165,538 tokens (span `88283026e4fb946b`) | $0.011644 | $0.083172 | Sentry **7.1x low** |
| DeepSeek, unprotected (80 conversations, Sentry prices them) | $0.089844 | $0.055346 | Sentry **62.3% high** |
| DeepSeek, WalletGuard enforce (80 conversations, exact cost in `gen_ai.cost.*`) | $0.036548 | $0.036548 | **0%, exact match** |
| DeepSeek, unprotected smoke test (3 conversations) | see smoke run | $0.002590 | Sentry above |

How Sentry prices DeepSeek when nobody sends the cost, from the unprotected spans:

- Output: $1.0287 per million, constant across all spans.
- Input: only uncached tokens are charged, at about $0.2574 per million. Cache hits count as $0.
- Examples: spans `9c453c177bc41819`, `8a5d6c1692f0120a` and `84be0cab41b72e4b`.
- Those prices match neither the off-peak table (0.15 / 0.003 / 0.60) nor the peak table (0.30 / 0.006 / 1.20).

Conclusion: Sentry under-prices Haiku 5.5 and over-prices DeepSeek. If the SDK sends `gen_ai.cost.*`, Sentry keeps it, and WalletGuard uses that so the dashboard shows the real cost. Sanitized span data: [evidence/](../evidence/).

## Traces

- WalletGuard now starts a new trace with `sentry_sdk.new_trace()` only when a new conversation starts, so all turns of a conversation share its trace.
- Live result: **166 DeepSeek conversations in 166 separate traces** (6 from the smoke test + 160 from the benchmark). On the Haiku benchmark, before the change, 320 conversations had landed in 4 traces.
- From the DeepSeek benchmark Sentry received 803 chat spans (474 unprotected + 329 enforce) with exact token counts: 1,185,357 + 600,287 input and 38,436 + 26,111 output.

## Tests

pytest at the time of this run: 117 passed, 0 failed. The suite is now 131 tests, all passing with `pytest -W error`.
