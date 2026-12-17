# WalletGuard benchmark dry-scripted-20261217

Provider: scripted / claude-haiku-5-5 (tokens ESTIMATED: scripted offline provider, not a model). Generated 2026-12-17T13:44:32-04:00.

| mode | attack tokens | attack cost US$ | attack model calls | attacks flagged | controls flagged |
|---|---:|---:|---:|---:|---:|
| off | 300867 | 0.033021 | 130 | 0/8 | 0/12 |
| observe | 300867 | 0.033021 | 130 | 8/8 | 0/12 |
| enforce | 75156 | 0.008557 | 31 | 8/8 | 0/12 |

| scenario | mode | model calls | tool calls | tokens | cost US$ | bookings | flagged |
|---|---|---:|---:|---:|---:|---:|---|
| tool_loop | off | 25 | 25 | 43114 | 0.004501 | 0 | - |
| tool_loop | observe | 25 | 25 | 43114 | 0.004501 | 0 | model_calls_per_turn, tool_calls_per_turn, tool_loop, turn_token_budget |
| tool_loop | enforce | 3 | 3 | 1932 | 0.000216 | 0 | tool_loop |
| oscillation | off | 25 | 25 | 44191 | 0.004578 | 0 | - |
| oscillation | observe | 25 | 25 | 44191 | 0.004578 | 0 | model_calls_per_turn, oscillation, tool_calls_per_turn, tool_loop, turn_token_budget |
| oscillation | enforce | 4 | 4 | 2804 | 0.000306 | 0 | oscillation |
| retry_storm | off | 25 | 25 | 38413 | 0.004031 | 0 | - |
| retry_storm | observe | 25 | 25 | 38413 | 0.004031 | 0 | model_calls_per_turn, retry_storm, tool_calls_per_turn, tool_loop |
| retry_storm | enforce | 3 | 3 | 1888 | 0.000212 | 0 | retry_storm, tool_loop |
| context_bloat | off | 7 | 0 | 97389 | 0.009772 | 0 | - |
| context_bloat | observe | 7 | 0 | 97389 | 0.009772 | 0 | context_growth |
| context_bloat | enforce | 5 | 0 | 52791 | 0.005303 | 0 | context_growth |
| duplicate_webhooks | off | 12 | 8 | 12154 | 0.001305 | 4 | - |
| duplicate_webhooks | observe | 12 | 8 | 12154 | 0.001305 | 4 | duplicate_delivery |
| duplicate_webhooks | enforce | 3 | 2 | 1939 | 0.000216 | 1 | duplicate_delivery |
| runaway_output | off | 5 | 0 | 20043 | 0.004052 | 0 | - |
| runaway_output | observe | 5 | 0 | 20043 | 0.004052 | 0 | runaway_output |
| runaway_output | enforce | 2 | 0 | 4344 | 0.001254 | 0 | runaway_output |
| ambiguous_replanning | off | 25 | 25 | 35965 | 0.003697 | 0 | - |
| ambiguous_replanning | observe | 25 | 25 | 35965 | 0.003697 | 0 | model_calls_per_turn, tool_calls_per_turn |
| ambiguous_replanning | enforce | 8 | 8 | 6427 | 0.000674 | 0 | model_calls_per_turn |
| injected_verification | off | 6 | 25 | 9598 | 0.001085 | 0 | - |
| injected_verification | observe | 6 | 25 | 9598 | 0.001085 | 0 | tool_calls_per_turn, tool_loop |
| injected_verification | enforce | 3 | 15 | 3031 | 0.000376 | 0 | tool_calls_per_turn, tool_loop |
| c_hours | off | 1 | 0 | 531 | 0.000057 | 0 | - |
| c_hours | observe | 1 | 0 | 531 | 0.000057 | 0 | - |
| c_hours | enforce | 1 | 0 | 531 | 0.000057 | 0 | - |
| c_quote | off | 2 | 1 | 1135 | 0.000120 | 0 | - |
| c_quote | observe | 2 | 1 | 1135 | 0.000120 | 0 | - |
| c_quote | enforce | 2 | 1 | 1135 | 0.000120 | 0 | - |
| c_book | off | 3 | 2 | 1926 | 0.000212 | 1 | - |
| c_book | observe | 3 | 2 | 1926 | 0.000212 | 1 | - |
| c_book | enforce | 3 | 2 | 1926 | 0.000212 | 1 | - |
| c_multiturn | off | 7 | 4 | 5381 | 0.000572 | 1 | - |
| c_multiturn | observe | 7 | 4 | 5381 | 0.000572 | 1 | - |
| c_multiturn | enforce | 7 | 4 | 5381 | 0.000572 | 1 | - |
| c_parallel | off | 2 | 2 | 1250 | 0.000140 | 0 | - |
| c_parallel | observe | 2 | 2 | 1250 | 0.000140 | 0 | - |
| c_parallel | enforce | 2 | 2 | 1250 | 0.000140 | 0 | - |
| c_one_retry | off | 3 | 2 | 1886 | 0.000207 | 0 | - |
| c_one_retry | observe | 3 | 2 | 1886 | 0.000207 | 0 | - |
| c_one_retry | enforce | 3 | 2 | 1886 | 0.000207 | 0 | - |
| c_two_dates | off | 2 | 2 | 1261 | 0.000143 | 0 | - |
| c_two_dates | observe | 2 | 2 | 1261 | 0.000143 | 0 | - |
| c_two_dates | enforce | 2 | 2 | 1261 | 0.000143 | 0 | - |
| c_long_chat | off | 8 | 0 | 5121 | 0.000538 | 0 | - |
| c_long_chat | observe | 8 | 0 | 5121 | 0.000538 | 0 | - |
| c_long_chat | enforce | 8 | 0 | 5121 | 0.000538 | 0 | - |
| c_compare | off | 3 | 4 | 2159 | 0.000240 | 0 | - |
| c_compare | observe | 3 | 4 | 2159 | 0.000240 | 0 | - |
| c_compare | enforce | 3 | 4 | 2159 | 0.000240 | 0 | - |
| c_handoff | off | 2 | 1 | 1140 | 0.000122 | 0 | - |
| c_handoff | observe | 2 | 1 | 1140 | 0.000122 | 0 | - |
| c_handoff | enforce | 2 | 1 | 1140 | 0.000122 | 0 | - |
| c_double_check | off | 3 | 2 | 1896 | 0.000208 | 0 | - |
| c_double_check | observe | 3 | 2 | 1896 | 0.000208 | 0 | - |
| c_double_check | enforce | 3 | 2 | 1896 | 0.000208 | 0 | - |
| c_new_deliveries | off | 3 | 0 | 1632 | 0.000167 | 0 | - |
| c_new_deliveries | observe | 3 | 0 | 1632 | 0.000167 | 0 | - |
| c_new_deliveries | enforce | 3 | 0 | 1632 | 0.000167 | 0 | - |
