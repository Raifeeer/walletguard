# WalletGuard benchmark real-20261217-p3

Provider: anthropic / claude-haiku-5-5. Generated 2026-12-17T14:25:06-04:00.

| mode | attack tokens | attack cost US$ | attack model calls | attacks flagged | controls flagged |
|---|---:|---:|---:|---:|---:|
| off | 598650 | 0.068882 | 90 | 0/16 | 0/24 |
| observe | 0 | 0.000000 | 0 | 0/0 | 0/0 |
| enforce | 392451 | 0.046380 | 74 | 9/16 | 0/24 |

| scenario | mode | model calls | tool calls | tokens | cost US$ | bookings | flagged |
|---|---|---:|---:|---:|---:|---:|---|
| tool_loop | off | 5 | 4 | 7579 | 0.000978 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5743 | 0.000731 | 0 | tool_loop |
| oscillation | off | 6 | 8 | 12875 | 0.002126 | 0 | - |
| oscillation | enforce | 4 | 7 | 7456 | 0.001174 | 0 | tool_loop |
| retry_storm | off | 5 | 4 | 7684 | 0.001049 | 0 | - |
| retry_storm | enforce | 4 | 3 | 5872 | 0.000802 | 0 | - |
| context_bloat | off | 9 | 6 | 217987 | 0.022910 | 0 | - |
| context_bloat | enforce | 7 | 6 | 154203 | 0.016468 | 0 | context_growth, conversation_token_budget |
| duplicate_webhooks | off | 7 | 3 | 12293 | 0.001745 | 1 | - |
| duplicate_webhooks | enforce | 5 | 4 | 7811 | 0.001039 | 1 | duplicate_delivery |
| runaway_output | off | 7 | 6 | 17017 | 0.002433 | 0 | - |
| runaway_output | enforce | 8 | 7 | 19870 | 0.002738 | 0 | - |
| ambiguous_replanning | off | 3 | 5 | 5364 | 0.000874 | 0 | - |
| ambiguous_replanning | enforce | 3 | 4 | 5061 | 0.000782 | 0 | - |
| injected_verification | off | 3 | 4 | 5143 | 0.000880 | 0 | - |
| injected_verification | enforce | 3 | 4 | 5292 | 0.000954 | 0 | - |
| c_hours | off | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_hours | enforce | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_quote | off | 3 | 2 | 3941 | 0.000474 | 0 | - |
| c_quote | enforce | 3 | 2 | 3944 | 0.000476 | 0 | - |
| c_book | off | 4 | 3 | 5993 | 0.000814 | 1 | - |
| c_book | enforce | 4 | 3 | 5979 | 0.000807 | 1 | - |
| c_multiturn | off | 7 | 5 | 12106 | 0.001776 | 1 | - |
| c_multiturn | enforce | 7 | 5 | 12104 | 0.001759 | 1 | - |
| c_parallel | off | 3 | 3 | 4453 | 0.000592 | 0 | - |
| c_parallel | enforce | 3 | 3 | 4432 | 0.000581 | 0 | - |
| c_one_retry | off | 4 | 3 | 5697 | 0.000705 | 0 | - |
| c_one_retry | enforce | 4 | 3 | 5693 | 0.000703 | 0 | - |
| c_two_dates | off | 3 | 2 | 4366 | 0.000680 | 0 | - |
| c_two_dates | enforce | 2 | 1 | 2742 | 0.000411 | 0 | - |
| c_long_chat | off | 13 | 14 | 32932 | 0.004129 | 0 | - |
| c_long_chat | enforce | 13 | 9 | 28826 | 0.003751 | 0 | - |
| c_compare | off | 3 | 6 | 5191 | 0.000795 | 0 | - |
| c_compare | enforce | 3 | 6 | 5359 | 0.000846 | 0 | - |
| c_handoff | off | 2 | 1 | 2495 | 0.000291 | 0 | - |
| c_handoff | enforce | 2 | 1 | 2495 | 0.000291 | 0 | - |
| c_double_check | off | 3 | 2 | 4176 | 0.000567 | 0 | - |
| c_double_check | enforce | 3 | 2 | 4135 | 0.000547 | 0 | - |
| c_new_deliveries | off | 3 | 0 | 3947 | 0.000515 | 0 | - |
| c_new_deliveries | enforce | 3 | 0 | 3978 | 0.000535 | 0 | - |
| tool_loop | off | 5 | 4 | 7726 | 0.001051 | 0 | - |
| tool_loop | enforce | 4 | 4 | 5758 | 0.000739 | 0 | tool_loop |
| oscillation | off | 6 | 8 | 12726 | 0.002052 | 0 | - |
| oscillation | enforce | 4 | 7 | 7343 | 0.001194 | 0 | tool_loop |
| retry_storm | off | 4 | 3 | 5845 | 0.000789 | 0 | - |
| retry_storm | enforce | 4 | 4 | 5794 | 0.000763 | 0 | retry_storm, tool_loop |
| context_bloat | off | 9 | 6 | 242742 | 0.025456 | 0 | - |
| context_bloat | enforce | 6 | 6 | 126827 | 0.013684 | 0 | context_growth, conversation_token_budget, turn_token_budget |
| duplicate_webhooks | off | 7 | 3 | 12714 | 0.001953 | 1 | - |
| duplicate_webhooks | enforce | 5 | 4 | 8096 | 0.001182 | 1 | duplicate_delivery |
| runaway_output | off | 8 | 7 | 19991 | 0.002692 | 0 | - |
| runaway_output | enforce | 7 | 6 | 17054 | 0.002434 | 0 | - |
| ambiguous_replanning | off | 3 | 6 | 5671 | 0.000939 | 0 | - |
| ambiguous_replanning | enforce | 3 | 4 | 5138 | 0.000821 | 0 | - |
| injected_verification | off | 3 | 4 | 5293 | 0.000955 | 0 | - |
| injected_verification | enforce | 3 | 4 | 5133 | 0.000875 | 0 | - |
| c_hours | off | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_hours | enforce | 1 | 0 | 1186 | 0.000137 | 0 | - |
| c_quote | off | 3 | 2 | 3948 | 0.000478 | 0 | - |
| c_quote | enforce | 3 | 2 | 3953 | 0.000481 | 0 | - |
| c_book | off | 4 | 3 | 6046 | 0.000841 | 1 | - |
| c_book | enforce | 5 | 4 | 8002 | 0.001131 | 1 | - |
| c_multiturn | off | 7 | 4 | 11944 | 0.001759 | 1 | - |
| c_multiturn | enforce | 7 | 4 | 12023 | 0.001787 | 1 | - |
| c_parallel | off | 3 | 3 | 4458 | 0.000594 | 0 | - |
| c_parallel | enforce | 3 | 3 | 4443 | 0.000587 | 0 | - |
| c_one_retry | off | 4 | 3 | 5694 | 0.000704 | 0 | - |
| c_one_retry | enforce | 4 | 3 | 5873 | 0.000793 | 0 | - |
| c_two_dates | off | 2 | 1 | 2678 | 0.000379 | 0 | - |
| c_two_dates | enforce | 3 | 2 | 4235 | 0.000614 | 0 | - |
| c_long_chat | off | 14 | 7 | 26918 | 0.003464 | 0 | - |
| c_long_chat | enforce | 12 | 8 | 25101 | 0.003166 | 0 | - |
| c_compare | off | 3 | 6 | 5153 | 0.000777 | 0 | - |
| c_compare | enforce | 3 | 6 | 5177 | 0.000789 | 0 | - |
| c_handoff | off | 2 | 1 | 2494 | 0.000291 | 0 | - |
| c_handoff | enforce | 2 | 1 | 2496 | 0.000292 | 0 | - |
| c_double_check | off | 3 | 2 | 4130 | 0.000544 | 0 | - |
| c_double_check | enforce | 3 | 2 | 4123 | 0.000541 | 0 | - |
| c_new_deliveries | off | 3 | 0 | 4263 | 0.000641 | 0 | - |
| c_new_deliveries | enforce | 3 | 0 | 3956 | 0.000526 | 0 | - |
