# WalletGuard: real benchmark on Claude Haiku 5.5, December 17, 2026

Model: claude-haiku-5-5 (Anthropic list price $0.10 / $0.50 per million input / output tokens). Total spend that day: **$0.739778** (benchmark $0.630609; smoke tests and experiments $0.109169). Hard cap: $2.50, never reached.

## Benchmark: 320 conversations (160 unprotected, 160 with WalletGuard in enforce mode)

8 attacks and 12 controls × 8 repetitions × 2 modes. Sentry received 1,432 chat spans, 1,204 execute_tool spans, 704 invoke_agent spans and 53 walletguard.trip spans. Sentry's token totals match my local ones exactly (4,966,956 input / 267,757 output).

| | Unprotected | WalletGuard |
|---|---:|---:|
| Attacks: input / output tokens | 2,329,751 / 88,446 | 1,450,783 / 68,053 (-37.2% total) |
| Attacks: real cost | $0.277198 | $0.179105 (-35.4%) |
| Attacks: model calls | 365 | 292 |
| Attacks: mean latency per conversation | 9.48 s | 7.15 s |
| Attacks stopped | - | 38/64 (59%) |
| Controls: real cost | $0.088726 | $0.085546 |
| Controls: false stops | - | **0/96** |
| Controls: mean latency | 4.34 s | 4.33 s |
| WalletGuard overhead per agent step | - | 0.077 ms median, 0.09 ms p95 with sentry-sdk spans; see OVERHEAD-20261217.md (a chat call: 1,328 ms) |

Per attack (8 repetitions): tool_loop 8/8, oscillation 8/8, context_bloat 8/8 (-41% cost), duplicate_webhooks 8/8 (24 duplicate deliveries skipped, -49% cost), retry_storm 6/8. runaway_output, ambiguous_replanning and injected_verification: 0/8 each. The model mostly didn't take the bait (replanning and the injection ended in about 3 calls), and runaway output stayed under the truncation threshold; its protected runs cost 5% more ($0.020627 off, $0.021685 enforce).

## What I found in Sentry (with IDs)

1. **Haiku 5.5 is priced 30% low.** Sentry uses $0.07 / $0.35 per million against the $0.10 / $0.50 list price. On the benchmark: Sentry $0.441402 against $0.630609 real. Example: span `bd02658676a52742`.
2. **The long-context tier (>100K tokens) is not applied.** Trace `ea81bc1d96314d03bd03635137d34a88`, span `88283026e4fb946b`: 165,538 input tokens. Sentry $0.011644, real $0.083172 (7.1x lower). In enforce mode WalletGuard stopped the same prompt before the call (projected_overspend, $0, span `9c05fe8bd6f087ce`).
3. **Prompt caching:** Sentry applies the 10% cache-read discount correctly (span `9b801a942d187395`), but on top of its own base price: $0.007/M instead of $0.01/M.
4. **Sentry keeps a client-sent cost.** When the SDK sends `gen_ai.cost.total_tokens`, Sentry stores that value (span `a208c068aa56d7b2` = 0.0001589, my value). That's how WalletGuard corrects the dashboards.
5. **DeepSeek models:** deepseek-chat and deepseek-v4-flash are not priced at $0 (spans `b741b56d35fc9a56`, `bc39ef2b02bd57f6`), but the prices don't match DeepSeek's official table.
6. **Conversations doesn't show the stop.** `smoke1-20261217:tool_loop:enforce:0` (trace `9ecb2bf861b24f7886c2945ae5f74ac2`) shows 0 errors, status ok and last output "(no value)"; the walletguard.* spans don't count there.
7. **SDK 3.1.0: one trace per process.** Without a web framework integration, every conversation in a script shares one trace_id. My 320 conversations landed in 4 traces: `9cd65482f5a74864a4d9f9a6ed828201`, `9c882dcf418e4679ad48eb17ef20de9f`, `04735439df0e437db00cbeabcae0bb58`, `42df68444593418d83605c8054a4e60e`. WalletGuard now starts a new trace per conversation, and tests check it (see [evidence/one_trace_per_process_repro.py](../evidence/one_trace_per_process_repro.py)).

## Regressions and tests

- trace_to_test over the 704 real root spans generated 46 cases in `tests/test_real_regressions.py`.
- pytest at the time of this run: **117 passed, 0 failed**. The suite is now 131 tests after the concurrency and `gen_ai.cost.*` tests, all passing with `pytest -W error`.
- Audit ([real-20261217-audit.md](real-20261217-audit.md)): 40 conversations with no errors that kept spending, and 6 with errors; enforce would have saved $0.104698.
