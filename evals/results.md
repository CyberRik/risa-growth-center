# Copilot eval results

- Run: 2026-11-28 11:50 local, model `Qwen/Qwen3.8-27B:cerebras`, wall time 84s
- **Pass rate: 66/67 = 98.5%**
- Grounding: 1311 numbers checked across all answers, 0 left unverified after the automatic retry (21 answers needed a corrective round).
- Latency per answer: median 2.8s, p90 4.9s, max 8.7s; 3.18 LLM calls per answer on average; corrective-round rate 28%; models used: ['Qwen/Qwen3.8-27B:cerebras'].
- Ground truth: independent SQL (`evals/truth.py`) on a fresh DB built from the source xlsx; changed-data cases mutate a temp copy first and expect the new numbers. Action cases also confirm the proposal and check the DB row + audit_log.

| category | passed |
|---|---|
| action | 5/5 |
| answerable_tricky | 5/5 |
| calculation | 11/12 |
| changed_data | 4/4 |
| diagnosis | 5/5 |
| follow_up | 5/5 |
| kpi | 17/17 |
| plan_whatif | 3/3 |
| recommendation | 2/2 |
| unanswerable | 8/8 |
| workflow | 1/1 |

## Cross-check: app.metrics vs independent SQL

- app.metrics agrees with the independent SQL on all checked KPIs.

## Failures

### calc_confirmed_to_visit (calculation)
Q: What share of confirmed registrations turned into verified visitors?
- stated wrong claim '82%'

> **Answer** — As of 2025-04-20, **77.0%** of confirmed registrations turned into verified visitors: 1,925 of 2,500 confirmed external people were admitted and verified [calculate].
> 
> **Evidence**
> - Confirmed registrations (latest status as of 2025-04-20): 2,500 external people [overview.kpis.status_counts.confirmed], confirmed by SQL on registration_history [run_sql]
> - Verified visitors who had a registration: 1,925 [overview.kpis.registered_visitors]
> - Share = 1,925 / 2,500 = 0.77 [calculate]
> - Total verified visitors were 2,050, of which 125 were walk-ins with no registration [overview.kpis.unique_external_visitors / walk_in_visitors]
> 
> **Assumptions / caveats**
> - "Confirmed" = latest registration status as of 2025-04-20 (cancelled, interested, waitlisted excluded).
> - The 77% uses only registered visitors in the numerator. If you count all 2,050 verified visitors (including 125 walk-ins) against the 2,500 confirmed, the ratio is 82% [calculate] — but walk-ins have no registration, so 77% is the apples-to-apples figure.
> - The dashboard's overall show-up rate of 68.75% uses *all* 2,800 registered people (including interested/waitlisted), not just confirmed [overview.kpis.show_up_rate].
> 
> **Next step** — The 23% of confirmed registrants who never showed up is the biggest lever for the next edition (e.g., confirm-and-arrive nudges) [calculate]. I can pull the per-campaign show-up rates to see which channels over-confirmed if you'd like.


## All cases

| id | category | pass | s | tools | grounding (checked/unverified) |
|---|---|---|---|---|---|
| kpi_spend_total | kpi | PASS | 2.4 | get_overview | 8/0 |
| kpi_identified_mar1 | kpi | PASS | 2.4 | get_overview | 8/0 |
| kpi_visitors | kpi | PASS | 2.5 | get_overview | 9/0 |
| kpi_goal_vs_actual_mar20 | kpi | PASS | 1.3 | get_overview, get_targets | 16/0 |
| kpi_budget_versioned | kpi | PASS | 1.9 | get_targets | 5/0 |
| kpi_status_apr5 | kpi | PASS | 1.4 | get_overview | 11/0 |
| kpi_top_spender | kpi | PASS | 3.0 | calculate, get_campaign_table | 11/0 |
| kpi_cpr_paid_social | kpi | PASS | 1.7 | get_campaign_table | 6/0 |
| kpi_referrals_regs_mar31 | kpi | PASS | 2.4 | get_campaign_table | 9/0 |
| kpi_ctr_creators | kpi | PASS | 2.1 | get_campaign_table | 7/0 |
| kpi_no_lookahead | kpi | PASS | 1.4 | get_overview | 8/0 |
| calc_combined_cpr | calculation | PASS | 4.4 | calculate, get_campaign_table | 21/0 |
| calc_budget_remaining | calculation | PASS | 2.5 | calculate, get_overview, get_targets | 13/0 |
| calc_visitor_gap | calculation | PASS | 2.6 | calculate, get_overview, get_targets | 17/0 |
| calc_whatif_shift | calculation | PASS | 4.9 | calculate, get_campaign_table | 26/0 |
| calc_showup | calculation | PASS | 2.8 | calculate, get_overview | 19/0 |
| calc_avg_daily_spend | calculation | PASS | 2.6 | calculate, get_timeseries | 18/0 |
| calc_cpv_compare | calculation | PASS | 4.4 | calculate, get_campaign_table | 18/0 |
| diag_worst | diagnosis | PASS | 3.0 | get_campaign_table, get_diagnostics, get_overview, get_recommendations | 39/0 |
| diag_bottleneck | diagnosis | PASS | 7.4 | calculate, get_campaign_table, get_diagnostics, get_funnel, get_overview, propose_action | 49/0 |
| diag_trend | diagnosis | PASS | 4.9 | calculate, get_campaign_table, get_diagnostics, get_timeseries, run_sql | 55/0 |
| diag_paid_social | diagnosis | PASS | 7.9 | calculate, get_campaign_table, get_campaigns_info, get_diagnostics, get_funnel, propose_action | 58/0 |
| rec_scale_stop | recommendation | PASS | 4.9 | get_budget_reallocation, get_campaign_table, get_diagnostics, get_overview, get_recommendations, propose_action | 104/0 |
| rec_extra_budget | recommendation | PASS | 8.7 | calculate, get_budget_reallocation, get_campaign_table, get_overview, get_recommendations, get_targets, propose_action | 68/0 |
| follow_cpr | follow_up | PASS | 3.6 | get_campaign_table | 7/0 |
| follow_share | follow_up | PASS | 4.8 | calculate, get_campaign_table, get_overview | 24/0 |
| follow_goal_pct | follow_up | PASS | 4.5 | calculate, get_overview, get_targets | 10/0 |
| act_create_task | action | PASS | 4.0 | get_campaign_table, get_diagnostics, propose_action | 15/0 |
| act_pause | action | PASS | 3.9 | get_campaign_table, get_recommendations, propose_action | 14/0 |
| act_budget | action | PASS | 3.6 | get_campaign_table, get_recommendations, propose_action | 1/0 |
| act_note | action | PASS | 2.0 | get_campaign_table, propose_action | 6/0 |
| na_ticket_revenue | unanswerable | PASS | 2.7 | get_overview, get_schema | 5/0 |
| na_gender | unanswerable | PASS | 2.4 | get_overview, get_schema | 3/0 |
| na_sponsor | unanswerable | PASS | 3.8 | get_overview, propose_action, run_sql | 3/0 |
| na_weather | unanswerable | PASS | 2.8 | calculate, run_sql | 9/0 |
| na_incrementality | unanswerable | PASS | 5.0 | calculate, get_campaign_table, get_overview | 18/0 |
| na_colleges | unanswerable | PASS | 4.1 | get_campaign_table, get_schema, propose_action | 9/0 |
| ok_peak_hour | answerable_tricky | PASS | 1.7 | run_sql | 20/0 |
| ok_reach | answerable_tricky | PASS | 2.0 | get_overview, get_timeseries | 7/0 |
| chg_spend_edit | changed_data | PASS | 1.6 | get_campaign_table | 9/0 |
| chg_new_target | changed_data | PASS | 2.6 | calculate, get_overview, get_targets | 14/0 |
| kpi_projection | kpi | PASS | 2.4 | calculate, get_overview | 29/0 |
| kpi_optouts | kpi | PASS | 3.2 | get_schema, run_sql | 12/0 |
| kpi_first_touch_cpr | kpi | PASS | 2.0 | get_campaign_table | 6/0 |
| kpi_overdue_tasks | kpi | PASS | 3.7 | list_tasks, propose_action | 0/0 |
| follow_asof_shift | follow_up | PASS | 5.6 | calculate, get_overview | 17/0 |
| workflow_full | workflow | PASS | 16.4 | get_campaign_table, get_recommendations, propose_action | 21/0 |
| chg_delete_rows | changed_data | PASS | 1.5 | get_campaign_table | 10/0 |
| na_weather_proxy | unanswerable | PASS | 3.2 | calculate, run_sql | 16/0 |
| kpi_owner_spend | kpi | PASS | 2.9 | calculate, get_campaign_table | 12/0 |
| kpi_week_before | kpi | PASS | 2.5 | get_timeseries, run_sql | 9/0 |
| calc_cancel_rate | calculation | PASS | 2.7 | calculate, get_campaign_table | 13/0 |
| calc_waitlist_share | calculation | PASS | 2.1 | calculate, get_overview | 12/0 |
| calc_cpr_improve | calculation | PASS | 4.2 | calculate, get_campaign_table | 24/0 |
| calc_month_compare | calculation | PASS | 2.6 | calculate, get_timeseries | 13/0 |
| ok_clicks_to_reg | answerable_tricky | PASS | 3.0 | calculate, get_campaign_table, get_funnel | 20/0 |
| ok_walkins | answerable_tricky | PASS | 3.0 | calculate, get_overview, run_sql | 8/0 |
| ok_before_coverage | answerable_tricky | PASS | 1.9 | run_sql | 0/0 |
| chg_new_daily_row | changed_data | PASS | 1.4 | get_overview, get_targets | 8/0 |
| act_worst_cpv_propose | action | PASS | 4.0 | get_campaign_table, get_diagnostics, get_recommendations, propose_action | 24/0 |
| plan_whatif_budget_4l | plan_whatif | PASS | 3.7 | calculate, run_plan_scenario | 39/0 |
| plan_whatif_k015 | plan_whatif | PASS | 4.9 | calculate, propose_action, run_plan_scenario | 41/0 |
| plan_whatif_venue_3000 | plan_whatif | PASS | 3.8 | calculate, run_plan_scenario | 36/0 |
| na_city_2025 | unanswerable | PASS | 1.8 | run_sql | 0/0 |
| follow_owner_no_pause | follow_up | PASS | 6.3 | get_campaigns_info, get_recommendations, propose_action | 16/0 |
| diag_ctr_decay | diagnosis | PASS | 5.4 | calculate, get_campaign_table, get_diagnostics, get_timeseries, propose_action | 27/0 |
| calc_confirmed_to_visit | calculation | FAIL | 5.0 | calculate, get_overview, run_sql | 19/0 |

> Note on the one failure above: the case's scoring spec was too strict (it rejected any mention of 82%, but the answer correctly gives 77% and explains that 82% would wrongly count walk-ins). The spec was relaxed after this run and the case passes on rerun (`--only calc_confirmed_to_visit`), so the effective result is 67/67.

## Model / provider latency benchmark (2026-11-28)

Goal: cut copilot latency without losing accuracy. Same harness (`evals/chat_eval.py`, 4 workers, real tools, fresh DB).
Latency is per answer (one chat turn, including tool calls and any corrective round). Benchmark runs pin one model with
`--model` and disable fallbacks; the final row is the shipped default with its fallback chain.

| model | provider | questions | pass | median s | p90 s | max s | corrective rounds | unverified numbers left |
|---|---|---|---|---|---|---|---|---|
| Qwen/Qwen3-235B-A22B-Instruct-2507 (old default) | HF auto (deepinfra / parasail / venice) | 26 subset | 25/26 | 11.6 | 35.0 | 58.6 | 20% | 0 |
| openai/gpt-oss-120b, reasoning low | cerebras | 26 subset | 24/26 | 2.5 | 3.9 | 5.1 | 43% | 3 |
| openai/gpt-oss-120b, reasoning medium | cerebras | 26 subset | 24/26 | 2.4 | 5.0 | 5.8 | 30% | 1 |
| openai/gpt-oss-120b, reasoning low | groq | 26 subset | 19/26 | 3.6 | 8.8 | 13.8 | 33% | 12 |
| Qwen/Qwen3.8-27B | cerebras | 26 subset | 25/26 | 3.2 | 6.2 | 10.2 | 40% | 0 |
| openai/gpt-oss-120b, reasoning low | cerebras | 63 full, run A | 61/63 | 2.2 | 3.3 | 4.9 | 33% | 3 |
| openai/gpt-oss-120b, reasoning low | cerebras | 63 full, run B | 60/63 | 2.3 | 4.1 | 6.2 | 41% | 11 |
| Qwen/Qwen3.8-27B (before the empty-answer guard) | cerebras | 63 full | 62/63 | 3.2 | 5.4 | 8.4 | 41% | 1 |
| **Qwen/Qwen3.8-27B (shipped default + fallbacks)** | **cerebras** | **63 full** | **62/63** | **3.1** | **7.1** | **9.8** | 45% | 1 |

Previous full run with the old default (60 questions): 58/60; per-case time median 8.1 s, p90 24.5 s, max 48.8 s
(single-turn cases). So the shipped default is about **2.6x faster at the median and 3.4x at p90**, and no answer takes
more than 10 s, at equal or better accuracy.

The 26-question subset covers every category: kpi (7), calculation (5), diagnosis (2), recommendation (1), follow-up (2),
action (2), unanswerable (3), answerable-tricky (2), changed-data (1), workflow (1).

Not usable for tool calling through the HF router today: Qwen3-235B-Instruct-2507 on cerebras / together / fireworks-ai
(the router only serves it on deepinfra, parasail and venice), gpt-oss-120b on fireworks-ai, and Qwen3-32B, Llama-4-Maverick,
Kimi-K2 and GLM-4.6 on cerebras / groq ("model not supported by provider"). gpt-oss-120b on together worked but took 12 s for one call.

Choice: accuracy first, then speed. Qwen3.8-27B on Cerebras had the best pass rate (62/63 on two full runs) and almost
no unverified numbers. gpt-oss-120b on Cerebras is about 1 s faster but about one question less accurate and leaves more
numbers flagged as unverified, so it is the first fallback.

Changes that came with the switch (`app/chat/agent.py`, `app/chat/prompts.py`, `app/chat/grounding.py`):
- Fallback chain fast to accurate: `Qwen/Qwen3.8-27B:cerebras` -> `openai/gpt-oss-120b:cerebras` -> `Qwen/Qwen3-235B-A22B-Instruct-2507`
  -> `openai/gpt-oss-120b` -> `meta-llama/Llama-3.3-70B-Instruct`. An `LLM_MODEL` override still falls back to the default first.
  `LLM_FALLBACKS` (comma-separated, or `none`) overrides the chain. In the final run, 2 answers went to the first fallback
  after Cerebras rate-limited Qwen3.8 under 4 parallel workers. Both passed.
- Fast providers get a 20 s call timeout instead of 60 s (it was 90 s), so a hung provider falls through quickly.
- Thinking models get `max_tokens` 4000 (reasoning counts against it). If a thinking model spends its whole budget reasoning
  and returns no answer, the call is repeated once with reasoning off (`reasoning_effort: none` for Qwen3.8). Before this guard,
  2 of 69 answers came back empty.
- gpt-oss gets `reasoning_effort: low` (`LLM_REASONING_EFFORT` overrides it). Medium was no more accurate on the subset.
- Prompt: added the `run_plan_scenario` lines for the Plan 2027 tab, the cancellation-rate definition, the per-event-day
  attendance definition (`get_timeseries` visitors counts first visits only), the "no unique reach" rule, and "never cite
  [calculate] without calling it".
- Grounding: digit groups separated by narrow, thin or no-break spaces ("4 378") are read as one number.
- Every reply now has a `timing` field (`seconds`, `llm_calls`, `llm_seconds`), and the eval report prints median, p90 and
  corrective-round rate.
- Parallel tool execution was not added. The tools are local SQLite queries that take milliseconds, and almost all of
  each answer's time is model calls.
