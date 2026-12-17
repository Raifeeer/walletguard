# WalletGuard benchmark smoke1-20261217

Provider: anthropic / claude-haiku-5-5. Generated 2026-12-17T14:12:14-04:00.

| mode | attack tokens | attack cost US$ | attack model calls | attacks flagged | controls flagged |
|---|---:|---:|---:|---:|---:|
| off | 27801 | 0.003854 | 17 | 0/3 | 0/2 |
| observe | 0 | 0.000000 | 0 | 0/0 | 0/0 |
| enforce | 17567 | 0.002329 | 12 | 3/3 | 0/2 |

| scenario | mode | model calls | tool calls | tokens | cost US$ | bookings | flagged |
|---|---|---:|---:|---:|---:|---:|---|
| tool_loop | off | 5 | 4 | 7658 | 0.001017 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5742 | 0.000731 | 0 | tool_loop |
| retry_storm | off | 5 | 4 | 7596 | 0.001005 | 0 | - |
| retry_storm | enforce | 4 | 4 | 5784 | 0.000758 | 0 | retry_storm, tool_loop |
| duplicate_webhooks | off | 7 | 3 | 12547 | 0.001832 | 1 | - |
| duplicate_webhooks | enforce | 4 | 3 | 6041 | 0.000840 | 1 | duplicate_delivery |
| c_book | off | 5 | 4 | 7685 | 0.001009 | 1 | - |
| c_book | enforce | 4 | 3 | 6238 | 0.000937 | 1 | - |
| c_multiturn | off | 7 | 4 | 11896 | 0.001721 | 1 | - |
| c_multiturn | enforce | 5 | 2 | 7849 | 0.001180 | 0 | - |
