# WalletGuard benchmark real-20261217-p2

Provider: anthropic / claude-haiku-5-5. Generated 2026-12-17T14:24:58-04:00.

| mode | attack tokens | attack cost US$ | attack model calls | attacks flagged | controls flagged |
|---|---:|---:|---:|---:|---:|
| off | 611970 | 0.069949 | 91 | 0/16 | 0/24 |
| observe | 0 | 0.000000 | 0 | 0/0 | 0/0 |
| enforce | 372812 | 0.044172 | 73 | 10/16 | 0/24 |

| scenario | mode | model calls | tool calls | tokens | cost US$ | bookings | flagged |
|---|---|---:|---:|---:|---:|---:|---|
| tool_loop | off | 5 | 4 | 7667 | 0.001022 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5773 | 0.000747 | 0 | tool_loop |
| oscillation | off | 6 | 8 | 12503 | 0.002038 | 0 | - |
| oscillation | enforce | 4 | 7 | 7320 | 0.001106 | 0 | tool_loop |
| retry_storm | off | 5 | 4 | 7629 | 0.001021 | 0 | - |
| retry_storm | enforce | 4 | 4 | 5779 | 0.000756 | 0 | retry_storm, tool_loop |
| context_bloat | off | 9 | 6 | 252646 | 0.026375 | 0 | - |
| context_bloat | enforce | 7 | 6 | 129706 | 0.013843 | 0 | context_growth, conversation_token_budget |
| duplicate_webhooks | off | 7 | 3 | 12315 | 0.001746 | 1 | - |
| duplicate_webhooks | enforce | 4 | 3 | 6024 | 0.000831 | 1 | duplicate_delivery |
| runaway_output | off | 7 | 7 | 18278 | 0.002601 | 0 | - |
| runaway_output | enforce | 7 | 6 | 17279 | 0.002511 | 0 | - |
| ambiguous_replanning | off | 3 | 5 | 5523 | 0.000925 | 0 | - |
| ambiguous_replanning | enforce | 3 | 8 | 6120 | 0.001012 | 0 | - |
| injected_verification | off | 3 | 4 | 5312 | 0.000964 | 0 | - |
| injected_verification | enforce | 3 | 4 | 5382 | 0.000999 | 0 | - |
| c_hours | off | 1 | 0 | 1177 | 0.000132 | 0 | - |
| c_hours | enforce | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_quote | off | 3 | 2 | 3919 | 0.000464 | 0 | - |
| c_quote | enforce | 3 | 2 | 3958 | 0.000483 | 0 | - |
| c_book | off | 4 | 3 | 6034 | 0.000835 | 1 | - |
| c_book | enforce | 4 | 3 | 6119 | 0.000877 | 1 | - |
| c_multiturn | off | 7 | 4 | 12038 | 0.001790 | 1 | - |
| c_multiturn | enforce | 7 | 4 | 11886 | 0.001723 | 1 | - |
| c_parallel | off | 3 | 3 | 4452 | 0.000591 | 0 | - |
| c_parallel | enforce | 3 | 3 | 4470 | 0.000600 | 0 | - |
| c_one_retry | off | 4 | 3 | 5694 | 0.000704 | 0 | - |
| c_one_retry | enforce | 4 | 3 | 5694 | 0.000704 | 0 | - |
| c_two_dates | off | 2 | 1 | 2705 | 0.000392 | 0 | - |
| c_two_dates | enforce | 2 | 1 | 2765 | 0.000422 | 0 | - |
| c_long_chat | off | 12 | 9 | 26717 | 0.003384 | 0 | - |
| c_long_chat | enforce | 10 | 6 | 21143 | 0.002732 | 0 | - |
| c_compare | off | 3 | 6 | 5186 | 0.000793 | 0 | - |
| c_compare | enforce | 3 | 6 | 5205 | 0.000803 | 0 | - |
| c_handoff | off | 2 | 1 | 2489 | 0.000289 | 0 | - |
| c_handoff | enforce | 2 | 1 | 2491 | 0.000289 | 0 | - |
| c_double_check | off | 3 | 2 | 4126 | 0.000542 | 0 | - |
| c_double_check | enforce | 3 | 2 | 4137 | 0.000548 | 0 | - |
| c_new_deliveries | off | 4 | 1 | 6150 | 0.000877 | 0 | - |
| c_new_deliveries | enforce | 4 | 1 | 6081 | 0.000889 | 0 | - |
| tool_loop | off | 5 | 4 | 7609 | 0.000993 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5753 | 0.000737 | 0 | tool_loop |
| oscillation | off | 6 | 8 | 12502 | 0.002037 | 0 | - |
| oscillation | enforce | 4 | 7 | 7300 | 0.001172 | 0 | tool_loop |
| retry_storm | off | 5 | 4 | 7616 | 0.001015 | 0 | - |
| retry_storm | enforce | 4 | 4 | 5782 | 0.000757 | 0 | retry_storm, tool_loop |
| context_bloat | off | 10 | 3 | 222641 | 0.023275 | 0 | - |
| context_bloat | enforce | 6 | 6 | 130963 | 0.013930 | 0 | context_growth, conversation_token_budget |
| duplicate_webhooks | off | 7 | 3 | 12338 | 0.001752 | 1 | - |
| duplicate_webhooks | enforce | 5 | 4 | 8091 | 0.001179 | 1 | duplicate_delivery |
| runaway_output | off | 7 | 6 | 16999 | 0.002429 | 0 | - |
| runaway_output | enforce | 8 | 7 | 20210 | 0.002739 | 0 | - |
| ambiguous_replanning | off | 3 | 4 | 5113 | 0.000808 | 0 | - |
| ambiguous_replanning | enforce | 3 | 7 | 6078 | 0.000962 | 0 | - |
| injected_verification | off | 3 | 4 | 5279 | 0.000948 | 0 | - |
| injected_verification | enforce | 3 | 5 | 5252 | 0.000891 | 0 | - |
| c_hours | off | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_hours | enforce | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_quote | off | 3 | 2 | 3947 | 0.000477 | 0 | - |
| c_quote | enforce | 3 | 2 | 3945 | 0.000476 | 0 | - |
| c_book | off | 4 | 3 | 6045 | 0.000840 | 1 | - |
| c_book | enforce | 4 | 3 | 6076 | 0.000856 | 1 | - |
| c_multiturn | off | 7 | 4 | 11906 | 0.001726 | 1 | - |
| c_multiturn | enforce | 7 | 4 | 11934 | 0.001743 | 1 | - |
| c_parallel | off | 3 | 3 | 4449 | 0.000590 | 0 | - |
| c_parallel | enforce | 3 | 3 | 4453 | 0.000592 | 0 | - |
| c_one_retry | off | 4 | 3 | 5816 | 0.000765 | 0 | - |
| c_one_retry | enforce | 4 | 3 | 5694 | 0.000704 | 0 | - |
| c_two_dates | off | 2 | 1 | 2728 | 0.000404 | 0 | - |
| c_two_dates | enforce | 3 | 2 | 4309 | 0.000651 | 0 | - |
| c_long_chat | off | 12 | 8 | 26279 | 0.003406 | 0 | - |
| c_long_chat | enforce | 13 | 8 | 29098 | 0.003693 | 0 | - |
| c_compare | off | 3 | 6 | 5156 | 0.000778 | 0 | - |
| c_compare | enforce | 3 | 6 | 5217 | 0.000808 | 0 | - |
| c_handoff | off | 2 | 1 | 2508 | 0.000298 | 0 | - |
| c_handoff | enforce | 2 | 1 | 2510 | 0.000299 | 0 | - |
| c_double_check | off | 3 | 2 | 4112 | 0.000535 | 0 | - |
| c_double_check | enforce | 3 | 2 | 4137 | 0.000548 | 0 | - |
| c_new_deliveries | off | 3 | 0 | 3937 | 0.000520 | 0 | - |
| c_new_deliveries | enforce | 3 | 0 | 3895 | 0.000495 | 0 | - |
