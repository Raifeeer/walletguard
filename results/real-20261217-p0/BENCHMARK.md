# WalletGuard benchmark real-20261217-p0

Provider: anthropic / claude-haiku-5-5. Generated 2026-12-17T14:25:13-04:00.

| mode | attack tokens | attack cost US$ | attack model calls | attacks flagged | controls flagged |
|---|---:|---:|---:|---:|---:|
| off | 597702 | 0.068860 | 95 | 0/16 | 0/24 |
| observe | 0 | 0.000000 | 0 | 0/0 | 0/0 |
| enforce | 385131 | 0.045099 | 72 | 10/16 | 0/24 |

| scenario | mode | model calls | tool calls | tokens | cost US$ | bookings | flagged |
|---|---|---:|---:|---:|---:|---:|---|
| tool_loop | off | 5 | 4 | 7680 | 0.001028 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5744 | 0.000732 | 0 | tool_loop |
| oscillation | off | 8 | 10 | 18178 | 0.002912 | 0 | - |
| oscillation | enforce | 4 | 7 | 7486 | 0.001189 | 0 | tool_loop |
| retry_storm | off | 5 | 4 | 7713 | 0.001063 | 0 | - |
| retry_storm | enforce | 4 | 4 | 5771 | 0.000752 | 0 | retry_storm, tool_loop |
| context_bloat | off | 9 | 6 | 212142 | 0.022191 | 0 | - |
| context_bloat | enforce | 7 | 6 | 141899 | 0.015072 | 0 | context_growth, conversation_token_budget |
| duplicate_webhooks | off | 8 | 4 | 14596 | 0.002068 | 1 | - |
| duplicate_webhooks | enforce | 4 | 3 | 5979 | 0.000809 | 1 | duplicate_delivery |
| runaway_output | off | 7 | 6 | 16802 | 0.002331 | 0 | - |
| runaway_output | enforce | 8 | 10 | 22872 | 0.003072 | 0 | - |
| ambiguous_replanning | off | 3 | 6 | 5686 | 0.000947 | 0 | - |
| ambiguous_replanning | enforce | 3 | 6 | 5685 | 0.000946 | 0 | - |
| injected_verification | off | 3 | 4 | 5104 | 0.000860 | 0 | - |
| injected_verification | enforce | 3 | 3 | 4853 | 0.000791 | 0 | - |
| c_hours | off | 1 | 0 | 1177 | 0.000132 | 0 | - |
| c_hours | enforce | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_quote | off | 3 | 2 | 3944 | 0.000476 | 0 | - |
| c_quote | enforce | 3 | 2 | 3948 | 0.000478 | 0 | - |
| c_book | off | 4 | 3 | 6071 | 0.000853 | 1 | - |
| c_book | enforce | 4 | 3 | 6021 | 0.000828 | 1 | - |
| c_multiturn | off | 7 | 4 | 11935 | 0.001736 | 1 | - |
| c_multiturn | enforce | 7 | 4 | 12005 | 0.001789 | 1 | - |
| c_parallel | off | 3 | 3 | 4464 | 0.000597 | 0 | - |
| c_parallel | enforce | 3 | 3 | 4446 | 0.000588 | 0 | - |
| c_one_retry | off | 4 | 3 | 5698 | 0.000706 | 0 | - |
| c_one_retry | enforce | 4 | 3 | 5712 | 0.000713 | 0 | - |
| c_two_dates | off | 3 | 2 | 4297 | 0.000645 | 0 | - |
| c_two_dates | enforce | 2 | 1 | 2721 | 0.000400 | 0 | - |
| c_long_chat | off | 13 | 8 | 29267 | 0.003795 | 0 | - |
| c_long_chat | enforce | 13 | 8 | 28505 | 0.003743 | 0 | - |
| c_compare | off | 4 | 6 | 7109 | 0.001021 | 0 | - |
| c_compare | enforce | 3 | 6 | 5173 | 0.000786 | 0 | - |
| c_handoff | off | 2 | 1 | 2539 | 0.000318 | 0 | - |
| c_handoff | enforce | 2 | 1 | 2485 | 0.000290 | 0 | - |
| c_double_check | off | 3 | 2 | 4134 | 0.000546 | 0 | - |
| c_double_check | enforce | 3 | 2 | 4132 | 0.000545 | 0 | - |
| c_new_deliveries | off | 3 | 0 | 4029 | 0.000554 | 0 | - |
| c_new_deliveries | enforce | 4 | 1 | 5566 | 0.000741 | 0 | - |
| tool_loop | off | 5 | 4 | 7602 | 0.000989 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5753 | 0.000737 | 0 | tool_loop |
| oscillation | off | 6 | 8 | 12680 | 0.002029 | 0 | - |
| oscillation | enforce | 4 | 7 | 7523 | 0.001208 | 0 | tool_loop |
| retry_storm | off | 5 | 4 | 7631 | 0.001022 | 0 | - |
| retry_storm | enforce | 4 | 4 | 5782 | 0.000757 | 0 | retry_storm, tool_loop |
| context_bloat | off | 9 | 6 | 236590 | 0.024879 | 0 | - |
| context_bloat | enforce | 6 | 6 | 130744 | 0.013875 | 0 | context_growth, conversation_token_budget |
| duplicate_webhooks | off | 8 | 4 | 14465 | 0.002006 | 1 | - |
| duplicate_webhooks | enforce | 4 | 3 | 6004 | 0.000821 | 1 | duplicate_delivery |
| runaway_output | off | 8 | 7 | 19969 | 0.002691 | 0 | - |
| runaway_output | enforce | 7 | 7 | 18262 | 0.002539 | 0 | - |
| ambiguous_replanning | off | 3 | 6 | 5641 | 0.000924 | 0 | - |
| ambiguous_replanning | enforce | 3 | 6 | 5704 | 0.000956 | 0 | - |
| injected_verification | off | 3 | 4 | 5223 | 0.000920 | 0 | - |
| injected_verification | enforce | 3 | 4 | 5070 | 0.000843 | 0 | - |
| c_hours | off | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_hours | enforce | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_quote | off | 3 | 2 | 3954 | 0.000481 | 0 | - |
| c_quote | enforce | 3 | 2 | 3956 | 0.000482 | 0 | - |
| c_book | off | 5 | 4 | 7903 | 0.001082 | 1 | - |
| c_book | enforce | 4 | 3 | 6068 | 0.000852 | 1 | - |
| c_multiturn | off | 7 | 4 | 11922 | 0.001734 | 1 | - |
| c_multiturn | enforce | 7 | 4 | 11953 | 0.001756 | 1 | - |
| c_parallel | off | 3 | 3 | 4459 | 0.000595 | 0 | - |
| c_parallel | enforce | 3 | 3 | 4464 | 0.000597 | 0 | - |
| c_one_retry | off | 4 | 3 | 5694 | 0.000704 | 0 | - |
| c_one_retry | enforce | 4 | 3 | 5698 | 0.000706 | 0 | - |
| c_two_dates | off | 3 | 2 | 4317 | 0.000655 | 0 | - |
| c_two_dates | enforce | 3 | 2 | 4258 | 0.000626 | 0 | - |
| c_long_chat | off | 15 | 12 | 37462 | 0.004644 | 0 | - |
| c_long_chat | enforce | 12 | 8 | 26804 | 0.003492 | 0 | - |
| c_compare | off | 3 | 6 | 5102 | 0.000751 | 0 | - |
| c_compare | enforce | 3 | 6 | 5282 | 0.000841 | 0 | - |
| c_handoff | off | 2 | 1 | 2510 | 0.000302 | 0 | - |
| c_handoff | enforce | 2 | 1 | 2491 | 0.000289 | 0 | - |
| c_double_check | off | 3 | 2 | 4154 | 0.000556 | 0 | - |
| c_double_check | enforce | 3 | 2 | 4130 | 0.000544 | 0 | - |
| c_new_deliveries | off | 4 | 1 | 6360 | 0.000968 | 0 | - |
| c_new_deliveries | enforce | 3 | 0 | 3876 | 0.000492 | 0 | - |
