# WalletGuard benchmark real-20261217-p1

Provider: anthropic / claude-haiku-5-5. Generated 2026-12-17T14:24:53-04:00.

| mode | attack tokens | attack cost US$ | attack model calls | attacks flagged | controls flagged |
|---|---:|---:|---:|---:|---:|
| off | 609875 | 0.069510 | 89 | 0/16 | 0/24 |
| observe | 0 | 0.000000 | 0 | 0/0 | 0/0 |
| enforce | 368442 | 0.043450 | 73 | 9/16 | 0/24 |

| scenario | mode | model calls | tool calls | tokens | cost US$ | bookings | flagged |
|---|---|---:|---:|---:|---:|---:|---|
| tool_loop | off | 5 | 4 | 7611 | 0.000994 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5748 | 0.000734 | 0 | tool_loop |
| oscillation | off | 6 | 8 | 12630 | 0.002101 | 0 | - |
| oscillation | enforce | 4 | 7 | 7552 | 0.001222 | 0 | tool_loop |
| retry_storm | off | 4 | 3 | 5851 | 0.000792 | 0 | - |
| retry_storm | enforce | 4 | 3 | 5877 | 0.000805 | 0 | - |
| context_bloat | off | 8 | 1 | 223876 | 0.023372 | 0 | - |
| context_bloat | enforce | 6 | 6 | 130930 | 0.013911 | 0 | context_growth, conversation_token_budget |
| duplicate_webhooks | off | 7 | 3 | 12453 | 0.001802 | 1 | - |
| duplicate_webhooks | enforce | 4 | 3 | 6003 | 0.000821 | 1 | duplicate_delivery |
| runaway_output | off | 8 | 8 | 21330 | 0.002829 | 0 | - |
| runaway_output | enforce | 8 | 10 | 21901 | 0.002874 | 0 | - |
| ambiguous_replanning | off | 3 | 4 | 5193 | 0.000848 | 0 | - |
| ambiguous_replanning | enforce | 3 | 6 | 5629 | 0.000918 | 0 | - |
| injected_verification | off | 3 | 4 | 5213 | 0.000915 | 0 | - |
| injected_verification | enforce | 3 | 4 | 5009 | 0.000813 | 0 | - |
| c_hours | off | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_hours | enforce | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_quote | off | 3 | 2 | 3949 | 0.000478 | 0 | - |
| c_quote | enforce | 3 | 2 | 3948 | 0.000478 | 0 | - |
| c_book | off | 4 | 3 | 6083 | 0.000859 | 1 | - |
| c_book | enforce | 4 | 3 | 5997 | 0.000816 | 1 | - |
| c_multiturn | off | 7 | 4 | 11979 | 0.001756 | 1 | - |
| c_multiturn | enforce | 7 | 4 | 11969 | 0.001763 | 1 | - |
| c_parallel | off | 3 | 3 | 4447 | 0.000589 | 0 | - |
| c_parallel | enforce | 3 | 3 | 4454 | 0.000592 | 0 | - |
| c_one_retry | off | 4 | 3 | 5692 | 0.000703 | 0 | - |
| c_one_retry | enforce | 4 | 3 | 5902 | 0.000808 | 0 | - |
| c_two_dates | off | 2 | 1 | 2755 | 0.000417 | 0 | - |
| c_two_dates | enforce | 3 | 2 | 4228 | 0.000611 | 0 | - |
| c_long_chat | off | 12 | 8 | 25901 | 0.003382 | 0 | - |
| c_long_chat | enforce | 10 | 6 | 21372 | 0.002934 | 0 | - |
| c_compare | off | 3 | 6 | 5143 | 0.000772 | 0 | - |
| c_compare | enforce | 3 | 6 | 5125 | 0.000762 | 0 | - |
| c_handoff | off | 2 | 1 | 2479 | 0.000287 | 0 | - |
| c_handoff | enforce | 2 | 1 | 2524 | 0.000306 | 0 | - |
| c_double_check | off | 3 | 2 | 4131 | 0.000545 | 0 | - |
| c_double_check | enforce | 3 | 2 | 4135 | 0.000547 | 0 | - |
| c_new_deliveries | off | 3 | 0 | 3834 | 0.000472 | 0 | - |
| c_new_deliveries | enforce | 3 | 0 | 3850 | 0.000476 | 0 | - |
| tool_loop | off | 5 | 4 | 7641 | 0.001008 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5742 | 0.000731 | 0 | tool_loop |
| oscillation | off | 5 | 7 | 9850 | 0.001607 | 0 | - |
| oscillation | enforce | 4 | 7 | 7552 | 0.001222 | 0 | tool_loop |
| retry_storm | off | 5 | 4 | 7605 | 0.001009 | 0 | - |
| retry_storm | enforce | 4 | 4 | 5774 | 0.000753 | 0 | retry_storm, tool_loop |
| context_bloat | off | 9 | 6 | 247627 | 0.025977 | 0 | - |
| context_bloat | enforce | 7 | 6 | 124324 | 0.013340 | 0 | context_growth, conversation_token_budget |
| duplicate_webhooks | off | 7 | 3 | 12355 | 0.001764 | 1 | - |
| duplicate_webhooks | enforce | 4 | 3 | 5991 | 0.000815 | 1 | duplicate_delivery |
| runaway_output | off | 8 | 7 | 19722 | 0.002621 | 0 | - |
| runaway_output | enforce | 8 | 7 | 20039 | 0.002778 | 0 | - |
| ambiguous_replanning | off | 3 | 6 | 5717 | 0.000962 | 0 | - |
| ambiguous_replanning | enforce | 3 | 5 | 5450 | 0.000888 | 0 | - |
| injected_verification | off | 3 | 4 | 5201 | 0.000909 | 0 | - |
| injected_verification | enforce | 3 | 3 | 4921 | 0.000825 | 0 | - |
| c_hours | off | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_hours | enforce | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_quote | off | 3 | 2 | 3918 | 0.000463 | 0 | - |
| c_quote | enforce | 3 | 2 | 3920 | 0.000464 | 0 | - |
| c_book | off | 5 | 4 | 7843 | 0.001052 | 1 | - |
| c_book | enforce | 4 | 3 | 6092 | 0.000864 | 1 | - |
| c_multiturn | off | 7 | 4 | 11843 | 0.001692 | 1 | - |
| c_multiturn | enforce | 7 | 4 | 11978 | 0.001760 | 1 | - |
| c_parallel | off | 3 | 3 | 4451 | 0.000591 | 0 | - |
| c_parallel | enforce | 3 | 3 | 4463 | 0.000597 | 0 | - |
| c_one_retry | off | 4 | 3 | 5695 | 0.000704 | 0 | - |
| c_one_retry | enforce | 4 | 3 | 5693 | 0.000703 | 0 | - |
| c_two_dates | off | 2 | 1 | 2767 | 0.000423 | 0 | - |
| c_two_dates | enforce | 3 | 2 | 4300 | 0.000647 | 0 | - |
| c_long_chat | off | 12 | 8 | 25893 | 0.003311 | 0 | - |
| c_long_chat | enforce | 12 | 8 | 25199 | 0.003226 | 0 | - |
| c_compare | off | 3 | 6 | 5185 | 0.000793 | 0 | - |
| c_compare | enforce | 3 | 6 | 5171 | 0.000785 | 0 | - |
| c_handoff | off | 2 | 1 | 2521 | 0.000304 | 0 | - |
| c_handoff | enforce | 2 | 1 | 2482 | 0.000285 | 0 | - |
| c_double_check | off | 3 | 2 | 4164 | 0.000561 | 0 | - |
| c_double_check | enforce | 3 | 2 | 4063 | 0.000511 | 0 | - |
| c_new_deliveries | off | 4 | 1 | 6329 | 0.000955 | 0 | - |
| c_new_deliveries | enforce | 3 | 0 | 4135 | 0.000586 | 0 | - |
