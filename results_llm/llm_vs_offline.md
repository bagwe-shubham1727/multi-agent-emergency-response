
## surge (seeds 1001, 1002, 1003, 1004, 1005; n = 5)
| condition | backend | served_rate | red_in_window_rate | survival_weighted_score | unserved_critical | response_time_mean_min | conflicts | messages_total | fallbacks | agent_calls |
| b0 | offline | 0.857 | 0.301 | 0.560 | 3.400 | 33.5 | 0.000 | 0.000 | 0.000 | 0.000 |
| b0-cues | offline | 0.714 | 0.271 | 0.468 | 6.600 | 30.4 | 0.000 | 0.000 | 0.000 | 0.000 |
| b1 | offline | 0.783 | 0.389 | 0.560 | 5.000 | 31.6 | 2.200 | 122.6 | 0.000 | 122.0 |
| b1 | llm-assist-gpt-4.1-mini | 0.736 | 0.289 | 0.484 | 6.400 | 30.6 | 0.800 | 109.0 | 10.6 | 112.2 |
| b1 | llm-gpt-4.1-mini | 0.764 | 0.287 | 0.505 | 5.400 | 30.4 | 1.600 | 115.4 | 8.400 | 115.8 |
| full | offline | 0.762 | 0.372 | 0.541 | 5.400 | 29.1 | 10.2 | 131.6 | 0.000 | 130.2 |
| full | llm-assist-gpt-4.1-mini | 0.773 | 0.364 | 0.546 | 5.000 | 30.6 | 8.800 | 130.6 | 15.6 | 126.8 |
| full | llm-gpt-4.1-mini | 0.757 | 0.353 | 0.517 | 6.800 | 27.5 | 2.000 | 116.0 | 11.6 | 120.8 |

| treatment | baseline | metric | mean diff | W/T/L | sign-test p |
| full/llm-assist-gpt-4.1-mini | full/offline | served_rate | +0.011 | 1/1/3 | 0.6250 |
| full/llm-assist-gpt-4.1-mini | full/offline | red_in_window_rate | -0.009 | 2/1/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | full/offline | survival_weighted_score | +0.005 | 2/1/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | full/offline | unserved_critical | -0.400 | 1/1/3 | 0.6250 |
| full/llm-assist-gpt-4.1-mini | full/offline | response_time_mean_min | +1.549 | 1/0/4 | 0.3750 |
| full/llm-gpt-4.1-mini | full/offline | served_rate | -0.005 | 1/2/2 | 1.0000 |
| full/llm-gpt-4.1-mini | full/offline | red_in_window_rate | -0.019 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | full/offline | survival_weighted_score | -0.024 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | full/offline | unserved_critical | +1.400 | 1/2/2 | 1.0000 |
| full/llm-gpt-4.1-mini | full/offline | response_time_mean_min | -1.594 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0/offline | served_rate | -0.084 | 0/0/5 | 0.0625 |
| full/llm-assist-gpt-4.1-mini | b0/offline | red_in_window_rate | +0.063 | 4/0/1 | 0.3750 |
| full/llm-assist-gpt-4.1-mini | b0/offline | survival_weighted_score | -0.014 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0/offline | unserved_critical | +1.600 | 0/1/4 | 0.1250 |
| full/llm-assist-gpt-4.1-mini | b0/offline | response_time_mean_min | -2.932 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | served_rate | +0.059 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | red_in_window_rate | +0.093 | 4/1/0 | 0.1250 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | survival_weighted_score | +0.078 | 4/0/1 | 0.3750 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | unserved_critical | -1.600 | 2/1/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | response_time_mean_min | +0.210 | 3/0/2 | 1.0000 |
| full/llm-gpt-4.1-mini | b0/offline | served_rate | -0.100 | 1/1/3 | 0.6250 |
| full/llm-gpt-4.1-mini | b0/offline | red_in_window_rate | +0.052 | 3/0/2 | 1.0000 |
| full/llm-gpt-4.1-mini | b0/offline | survival_weighted_score | -0.043 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b0/offline | unserved_critical | +3.400 | 1/1/3 | 0.6250 |
| full/llm-gpt-4.1-mini | b0/offline | response_time_mean_min | -6.075 | 4/0/1 | 0.3750 |
| full/llm-gpt-4.1-mini | b0-cues/offline | served_rate | +0.043 | 1/1/3 | 0.6250 |
| full/llm-gpt-4.1-mini | b0-cues/offline | red_in_window_rate | +0.082 | 2/1/2 | 1.0000 |
| full/llm-gpt-4.1-mini | b0-cues/offline | survival_weighted_score | +0.049 | 2/1/2 | 1.0000 |
| full/llm-gpt-4.1-mini | b0-cues/offline | unserved_critical | +0.200 | 1/1/3 | 0.6250 |
| full/llm-gpt-4.1-mini | b0-cues/offline | response_time_mean_min | -2.933 | 2/0/3 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | served_rate | +0.038 | 2/2/1 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | red_in_window_rate | +0.075 | 4/1/0 | 0.1250 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | survival_weighted_score | +0.062 | 4/0/1 | 0.3750 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | unserved_critical | -1.400 | 2/2/1 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | response_time_mean_min | -0.001 | 3/0/2 | 1.0000 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | served_rate | -0.007 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | red_in_window_rate | +0.066 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | survival_weighted_score | +0.012 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | unserved_critical | +1.400 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | response_time_mean_min | -2.903 | 3/0/2 | 1.0000 |

## constrained (seeds 1001, 1002, 1003, 1004, 1005; n = 5)
| condition | backend | served_rate | red_in_window_rate | survival_weighted_score | unserved_critical | response_time_mean_min | conflicts | messages_total | fallbacks | agent_calls |
| b0 | offline | 0.787 | 0.270 | 0.512 | 5.000 | 41.6 | 0.000 | 0.000 | 0.000 | 0.000 |
| b0-cues | offline | 0.694 | 0.283 | 0.460 | 7.400 | 33.3 | 0.000 | 0.000 | 0.000 | 0.000 |
| b1 | offline | 0.726 | 0.335 | 0.508 | 6.200 | 34.8 | 4.400 | 118.0 | 0.000 | 118.2 |
| b1 | llm-assist-gpt-4.1-mini | 0.687 | 0.303 | 0.467 | 7.800 | 35.0 | 2.200 | 110.4 | 8.600 | 119.6 |
| b1 | llm-gpt-4.1-mini | 0.676 | 0.234 | 0.432 | 8.000 | 33.7 | 2.000 | 106.4 | 9.400 | 114.2 |
| full | offline | 0.732 | 0.361 | 0.523 | 6.400 | 32.8 | 11.6 | 133.6 | 0.000 | 129.4 |
| full | llm-assist-gpt-4.1-mini | 0.633 | 0.274 | 0.428 | 8.000 | 30.4 | 7.600 | 123.0 | 12.2 | 120.6 |
| full | llm-gpt-4.1-mini | 0.600 | 0.308 | 0.428 | 9.600 | 34.0 | 4.400 | 107.2 | 9.400 | 110.2 |

| treatment | baseline | metric | mean diff | W/T/L | sign-test p |
| full/llm-assist-gpt-4.1-mini | full/offline | served_rate | -0.099 | 1/0/4 | 0.3750 |
| full/llm-assist-gpt-4.1-mini | full/offline | red_in_window_rate | -0.087 | 1/1/3 | 0.6250 |
| full/llm-assist-gpt-4.1-mini | full/offline | survival_weighted_score | -0.096 | 1/0/4 | 0.3750 |
| full/llm-assist-gpt-4.1-mini | full/offline | unserved_critical | +1.600 | 1/0/4 | 0.3750 |
| full/llm-assist-gpt-4.1-mini | full/offline | response_time_mean_min | -2.433 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | full/offline | served_rate | -0.133 | 1/0/4 | 0.3750 |
| full/llm-gpt-4.1-mini | full/offline | red_in_window_rate | -0.053 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | full/offline | survival_weighted_score | -0.095 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | full/offline | unserved_critical | +3.200 | 1/0/4 | 0.3750 |
| full/llm-gpt-4.1-mini | full/offline | response_time_mean_min | +1.212 | 4/0/1 | 0.3750 |
| full/llm-assist-gpt-4.1-mini | b0/offline | served_rate | -0.154 | 0/0/5 | 0.0625 |
| full/llm-assist-gpt-4.1-mini | b0/offline | red_in_window_rate | +0.004 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0/offline | survival_weighted_score | -0.085 | 0/0/5 | 0.0625 |
| full/llm-assist-gpt-4.1-mini | b0/offline | unserved_critical | +3.000 | 1/0/4 | 0.3750 |
| full/llm-assist-gpt-4.1-mini | b0/offline | response_time_mean_min | -11.180 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | served_rate | -0.060 | 2/0/3 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | red_in_window_rate | -0.009 | 2/1/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | survival_weighted_score | -0.032 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | unserved_critical | +0.600 | 1/1/3 | 0.6250 |
| full/llm-assist-gpt-4.1-mini | b0-cues/offline | response_time_mean_min | -2.952 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b0/offline | served_rate | -0.187 | 0/0/5 | 0.0625 |
| full/llm-gpt-4.1-mini | b0/offline | red_in_window_rate | +0.039 | 3/0/2 | 1.0000 |
| full/llm-gpt-4.1-mini | b0/offline | survival_weighted_score | -0.084 | 1/0/4 | 0.3750 |
| full/llm-gpt-4.1-mini | b0/offline | unserved_critical | +4.600 | 0/0/5 | 0.0625 |
| full/llm-gpt-4.1-mini | b0/offline | response_time_mean_min | -7.535 | 4/0/1 | 0.3750 |
| full/llm-gpt-4.1-mini | b0-cues/offline | served_rate | -0.094 | 1/0/4 | 0.3750 |
| full/llm-gpt-4.1-mini | b0-cues/offline | red_in_window_rate | +0.025 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b0-cues/offline | survival_weighted_score | -0.032 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b0-cues/offline | unserved_critical | +2.200 | 1/0/4 | 0.3750 |
| full/llm-gpt-4.1-mini | b0-cues/offline | response_time_mean_min | +0.693 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | served_rate | -0.054 | 1/1/3 | 0.6250 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | red_in_window_rate | -0.029 | 2/0/3 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | survival_weighted_score | -0.039 | 2/0/3 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | unserved_critical | +0.200 | 3/0/2 | 1.0000 |
| full/llm-assist-gpt-4.1-mini | b1/llm-assist-gpt-4.1-mini | response_time_mean_min | -4.600 | 3/0/2 | 1.0000 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | served_rate | -0.076 | 1/0/4 | 0.3750 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | red_in_window_rate | +0.074 | 4/0/1 | 0.3750 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | survival_weighted_score | -0.004 | 2/0/3 | 1.0000 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | unserved_critical | +1.600 | 1/0/4 | 0.3750 |
| full/llm-gpt-4.1-mini | b1/llm-gpt-4.1-mini | response_time_mean_min | +0.370 | 2/0/3 | 1.0000 |
