# CONTRACT — shared definitions for every agent working in this repo

Project: **RISA Labs Growth APM assignment, Challenge A (Attendee Growth)**, festival set in **Bengaluru**.
Candidate: **Ritankar Mondal** (IIT Madras). Assignment brief: `docs/assignment.pdf` (read it).
Source data: `data/raw/attendee_dataset.xlsx` (CampusFest 2025, synthetic; sheets: Read me, Field guide,
Event, Targets, Campaigns, Daily Marketing, People, Interest and Engagement, Registrations,
Registration History, Check-ins). Read the "Read me" and "Field guide" sheets fully: the data has traps.

Stack: Python 3.12, FastAPI, SQLite (stdlib `sqlite3`), pandas/openpyxl for ETL, vanilla JS + Chart.js
(CDN) frontend served by FastAPI from `app/static/`. LLM via Hugging Face Inference Providers
(`huggingface_hub.InferenceClient`, OpenAI-style tool calling). Deployed as a Docker HF Space.
Env: `.venv` made with `uv venv -p 3.12`; install with `uv pip install -e .[dev]`.
Run: `uvicorn app.main:app --reload --port 7860`. Tests: `python -m pytest -q`.

## 1. File ownership (only edit files you own; read anything)

| Owner agent | Files |
|---|---|
| backend | `app/db.py`, `app/etl.py`, `app/metrics.py`, `app/api.py`, `app/main.py`, `app/storage_sync.py`, `tests/test_metrics.py`, `tests/test_api.py` |
| copilot | `app/chat/**`, `tests/test_chat*.py`, `evals/**` |
| frontend | `app/static/**` |
| strategy | `strategy/**`, `deliverables/**`, `docs/STRATEGY.md` |
| lead (orchestrator) | `README.md`, `Dockerfile`, `pyproject.toml`, `docs/CONTRACT.md`, `.gitignore` |

Never run `git` commands that change state (commit, checkout, reset, stash). The lead commits.
If you need a contract change, write it in `docs/requests/<your-agent>-<slug>.md` and keep going with
the best assumption; the lead resolves it.

## 2. Time semantics (critical, graders test this)

- Every metric takes `as_of` = a date `YYYY-MM-DD` meaning **end of that day in Asia/Kolkata**
  (`<= YYYY-MM-DDT23:59:59+05:30`). Default `as_of` = `event.history_end` (2025-04-20).
- Nothing dated after `as_of` may influence the result (no look-ahead).
- Versioned tables (`targets`, `registration_history`): use the **latest version with effective_at <= as_of**
  per entity (`registration_id` for history; the whole table for targets).
- Store timestamps in SQLite as ISO-8601 text with `+05:30` so string comparison works; dates as `YYYY-MM-DD`.

## 3. SQLite schema (owned by backend; others rely on it)

Source tables mirror the field guide names and columns exactly (snake_case, same column names as the sheet):
`event`, `targets`, `campaigns`, `campaign_daily` (sheet "Daily Marketing"), `people`,
`lead_interactions` (sheet "Interest and Engagement"), `registrations`, `registration_history`, `checkins`.

ETL rules: deduplicate exact repeated stable IDs (`activity_id`, `history_id`, `event_id`, `interaction_id`,
`registration_id`, `person_id`), recording counts dropped in table `etl_report(table_name, rows_in, rows_out, duplicates_dropped, notes)`.

App-owned columns/tables (not in source, clearly labelled as app data):
- `campaigns` extra columns: `status TEXT DEFAULT 'active'` (`planned|active|paused|stopped`),
  `planned_budget_inr INTEGER NULL` (app-side allocation, an assumption, not source data), `notes TEXT`, `updated_at TEXT`.
- `tasks(id INTEGER PK, title, description, campaign_id NULL, owner_name, due_date, status
  ('todo'|'in_progress'|'done'|'blocked'), priority ('P0'|'P1'|'P2'), source ('manual'|'copilot'),
  linked_insight TEXT NULL, created_at, updated_at)`.
- `audit_log(id INTEGER PK, at, actor ('user'|'copilot'|'system'), entity, entity_id, action, diff_json)`.
  Every write through the API appends one row.
- Users may add/edit/delete `campaign_daily` rows, add a new `targets` version, add campaigns, edit
  campaigns/tasks. All analytics read live from the DB, so changes show up immediately.

## 4. Metric definitions (owned by backend in `app/metrics.py`; copilot and frontend consume them)

- **identified_external_people**: distinct `people.person_id` with `person_type='external'` and `first_seen_at <= as_of`.
- **registered_external**: distinct external person_id having a registration with `registered_at <= as_of`.
- **registration status as of**: latest `registration_history` version per `registration_id` (effective_at <= as_of);
  counts by `interested|confirmed|cancelled|waitlisted`. **active_registrations** = confirmed + interested + waitlisted (not cancelled).
- **unique_external_visitors**: distinct external person_id with a check-in where `result='admitted' AND verification='verified'`
  and `occurred_at <= as_of`. Walk-ins count (they are external visitors) but have no campaign.
- **spend**: `SUM(marketing_spend_inr)` over `campaign_daily` with `activity_date <= as_of` (negatives are credits).
- **targets in effect**: latest `targets` row with effective_at <= as_of (goal + `marketing_budget_inr`).
- **Attribution (default = registration source)**: registrations and visitors are attributed to `registrations.campaign_id`.
  Alternative `first_touch` = `people.first_campaign_id`. Visitors without registration = `unattributed (walk-in/event access)`.
  Every campaign-level response states which attribution it used (`attribution` field).
- Derived: CTR = clicks/impressions, session→reg-start = registration_starts/landing_page_sessions,
  lead→registration = registered/identified (per campaign by first_touch), registration→visit (show-up) = visitors/registered,
  CPL = spend/identified, CPR = spend/registered, CPV (cost per verified visitor) = spend/visitors.
  Return `null` (never 0, never inf) when a denominator is 0.
- Anonymous counts (impressions, clicks, reach, sessions, registration_starts) are **events, not people**; never sum reach
  as unique people. Label these "anonymous events" in UI and copilot answers.
- **Projection** (meaningful when as_of < event start): registrations at event = current + trailing-14-day daily pace × days left
  (also report the low/high band from the trailing 7/28-day pace), visitors = projected active registrations × show-up rate
  (historical show-up rate if known as of, else an explicit assumption constant `ASSUMED_SHOW_UP = 0.70` flagged `assumed: true`).

### Required functions in `app/metrics.py` (signature is the contract; conn = `sqlite3.Connection` from `app.db.get_conn()`)

```python
def targets_at(conn, as_of: str | None = None) -> dict
def overview(conn, as_of: str | None = None) -> dict          # see shape below
def funnel(conn, as_of=None, campaign_id: str | None = None, attribution: str = "registration") -> dict
def campaign_table(conn, as_of=None, attribution: str = "registration") -> list[dict]
def timeseries(conn, metric: str, as_of=None, campaign_id=None, cumulative: bool = False) -> list[dict]  # [{date, value}]
def diagnostics(conn, as_of=None) -> list[dict]   # [{severity:'high'|'medium'|'low', kind, campaign_id|None, title, evidence:{...}, suggestion}]
def recommendations(conn, as_of=None) -> list[dict]  # per campaign: {campaign_id, verdict:'scale'|'keep'|'fix'|'stop', score, reasons[], thresholds{...}}
def budget_reallocation(conn, as_of=None, total_budget_inr: int | None = None) -> dict  # marginal-CPR based proposal
def data_quality(conn) -> dict
```
`timeseries` metrics: `impressions, clicks, reported_reach, landing_page_sessions, registration_starts, spend,
identified, registrations, visitors, confirmed`.

`overview` shape (frontend binds to these keys):
```json
{"as_of":"2025-03-15","event":{...},"targets":{"version":"...","identified_external_people_goal":0,"registration_goal":0,
 "unique_external_visitors_goal":0,"marketing_budget_inr":0},
 "kpis":{"identified_external_people":0,"registered_external":0,"active_registrations":0,"status_counts":{},
 "unique_external_visitors":0,"spend_inr":0,"cpr_inr":0,"cpv_inr":null},
 "progress":{"identified_pct":0,"registration_pct":0,"visitors_pct":0,"budget_used_pct":0},
 "funnel":[{"stage":"Impressions","value":0,"kind":"anonymous_events"}, {"stage":"Identified people","value":0,"kind":"people"}, ...],
 "projection":{"registrations":{"base":0,"low":0,"high":0},"visitors":{"base":0,"low":0,"high":0},"assumptions":[...]},
 "days_to_event":0}
```
`campaign_table` row keys: `campaign_id, campaign_name, channel, owner_name, status, spend_inr, planned_budget_inr,
impressions, clicks, ctr, landing_page_sessions, registration_starts, identified, registered, confirmed, visitors,
lead_to_reg, show_up_rate, cpl_inr, cpr_inr, cpv_inr, share_of_registrations, trend_7d, verdict, attribution`.

## 5. HTTP API (owned by backend except `/api/chat*`)

All JSON. Query `as_of` optional everywhere.
- `GET /api/health`, `GET /api/meta` (event, min/max dates, campaigns, owners, statuses)
- `GET /api/overview`, `GET /api/funnel?campaign_id&attribution`, `GET /api/campaigns?attribution`,
  `GET /api/timeseries?metric&campaign_id&cumulative`, `GET /api/diagnostics`, `GET /api/recommendations`,
  `GET /api/budget-reallocation?total_budget_inr`, `GET /api/data-quality`
- Campaigns: `POST /api/campaigns`, `PATCH /api/campaigns/{campaign_id}` (status, planned_budget_inr, owner_name, notes, planned_end_at)
- Tasks: `GET /api/tasks?status&campaign_id`, `POST /api/tasks`, `PATCH /api/tasks/{id}`, `DELETE /api/tasks/{id}`
- Targets: `GET /api/targets` (all versions), `POST /api/targets` (new version)
- Daily marketing: `GET /api/daily?campaign_id&start&end&limit`, `POST /api/daily`, `PATCH /api/daily/{activity_id}`, `DELETE /api/daily/{activity_id}`
- `GET /api/audit?limit`
- Admin: `POST /api/admin/reset` (reload original xlsx, wipe app edits), `POST /api/admin/upload` (multipart xlsx with same sheets → reload)
- Errors: HTTP 4xx with `{"detail": "..."}`.

Copilot (owned by copilot agent, router in `app/chat/router.py` exposing `router = APIRouter()`; backend's
`app/main.py` does `app.include_router(chat_router)` inside a try/except ImportError):
- `POST /api/chat` body `{"messages":[{"role":"user"|"assistant","content":str}], "as_of": str|null}` →
  `{"reply": markdown str, "tool_trace":[{"tool":str,"args":{},"summary":str}], "proposed_actions":[{"id":str,"type":str,"payload":{},"summary":str}], "model": str}`
- `POST /api/chat/confirm` body `{"action": {type,payload}}` → executes an approved action (create_task, update_campaign
  status/budget, add_note) through the same DB functions as the API, writes `audit_log` with actor `copilot`, returns result.
  The copilot never writes without this explicit confirmation.

## 6. Persistence on HF Spaces

`DB_PATH` env (default `var/app.db`). On first start with no DB: run ETL from `data/raw/attendee_dataset.xlsx`.
`app/storage_sync.py`: if `HF_TOKEN` and `DB_BACKUP_REPO` (a private HF dataset repo, e.g. `Rik0411/risa-growth-center-db`) are set,
download the backup DB on startup if present, and upload it (debounced ~20 s, background thread) after writes.
No-op locally when env vars are missing.

## 7. LLM

`LLM_MODEL` env, default `Qwen/Qwen3.8-27B:cerebras`; fallbacks `openai/gpt-oss-120b:cerebras`, `Qwen/Qwen3-235B-A22B-Instruct-2507`, `openai/gpt-oss-120b`, `meta-llama/Llama-3.3-70B-Instruct`
(all verified to do tool calling via HF Inference Providers with our token). Token from env `HF_TOKEN`. For local dev the lead sets
`HF_TOKEN` from the user's token file; never print, log or commit tokens.

## 8. Quality bar

The grader rubric (from the brief): 20% ambition/quant reasoning, 20% ideas & prioritization, 15% experimentation, 20% dashboard &
management functionality, 20% copilot utility (grounded, correct calculations, recommendations, execution with confirmation,
honest uncertainty), 5% communication. Graders WILL change data and ask unfamiliar questions. Correctness of numbers beats looks.
