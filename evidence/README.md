# Evidence

Sanitized span data behind the cost numbers in the README and the write-up. Span ids, trace ids, token counts and costs only: no prompts, replies, tool results, DSNs or tokens. The Sentry org is private; these files let anyone check the arithmetic against the published prices.

| file | what it shows |
|---|---|
| `haiku-long-context-88283026e4fb946b.json` | One Claude Haiku 5.5 call with a 165,538-token prompt. Sentry stored $0.011644 (its $0.07 / $0.35 rate, below even the short-context list price, which would be $0.016634). Anthropic's long-context rates for prompts over 100K tokens give $0.0831715, 7.1x more: 5x from the ignored tier, 1.43x from the low base rate. |
| `deepseek-tool-loop-off-vs-on.json` | The same tool-loop attack on deepseek-chat. Off: 25 chat spans, Sentry stored $0.003262 against $0.002049 at DeepSeek's published off-peak prices (+59%). On: WalletGuard stopped it after 4 calls and sent `gen_ai.cost.*`; Sentry stored $0.000303282, the exact cost. |
| `benchmark-rows.csv` | All 480 benchmark conversations, one row each: model, scenario, mode, repetition, turns, model and tool calls, provider-reported input / cached / output tokens, cost at list price, stops, flagged reasons, wall time and trace ids. No text. The README tables are sums of these rows. Sentry's own per-conversation cost is not in it; the Sentry totals come from Explore queries. |
| `deepseek-tool-loop-on-trace.json` | The local record of that enforce conversation, span by span, with the `walletguard.*` attributes on `invoke_agent` and the `walletguard.check` / `walletguard.trip` spans. |
| `one_trace_per_process_repro.py` | 20 lines that show sentry-sdk 3.1.0 putting two separate conversations in one trace when there's no web framework integration, and `sentry_sdk.new_trace()` fixing it. Uses an in-memory transport and a placeholder DSN on the reserved `.invalid` domain, so nothing is sent. |

## How the Sentry values were read

Sentry Explore, spans dataset, queried on 2026-12-17 through the Sentry MCP server (`search_traces`) with these fields: `id`, `trace`, `span.op`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.input_tokens.cached`, `gen_ai.usage.output_tokens`, `gen_ai.cost.input_tokens`, `gen_ai.cost.output_tokens`, `gen_ai.cost.total_tokens`.

The "published prices" column is recomputed from the token counts with `walletguard.cost_attributes` and the price table in `src/walletguard/pricing.py`:

* Anthropic: https://platform.claude.com/docs/en/about-claude/pricing (read 2026-12-17). Haiku 5.5 at $0.10 / $0.50 per million input / output tokens, and $0.50 / $2.50 for prompts over 100K tokens.
* DeepSeek: https://api-docs.deepseek.com/quick_start/pricing (read 2026-12-17). deepseek-chat off-peak at $0.15 input, $0.003 cached input, $0.60 output per million. The run was at 18:49-19:08 UTC, off-peak.

## Reproduce the trace grouping

```bash
python evidence/one_trace_per_process_repro.py            # same trace_id twice
python evidence/one_trace_per_process_repro.py new_trace  # one trace_id per conversation
```
