# Project: Kalshi Sports Universe Production Hardening & Institutional Audit

## Architecture
- **API & Route Layer**: `backend/routes/engine_sports.py` provides REST endpoints for sports gameboard, ladders (Standard, Speedrun, Rollover 90), alternate leg swapping, daily singles, shadow income harvest, and Kalshi execution.
- **Engine Layer**: `backend/sports_engine/` houses core computational and arbitration engines:
  - `gemini_sports_arbiter.py`: Dual-key rotation pool (`SPORTS_GEMINI_SHADOW_KEY`) at 20 calls/key/day = 40 total/day with Gemini 3.6 Flash, caching, rate limiting, and candidate vetting.
  - `ladder_picker.py` & `ladder_executor.py`: Multi-step compounding parlay roadmap generation, candidate vetting, and auto-deployment.
  - `singles_executor.py` & `daily_singles_manager.py`: Autonomous single-leg order execution and settlement.
  - `shadow_income_ranker.py`: Risk-adjusted high-probability yield harvesting.
  - `gameboard_service.py` & `espn_client.py`: Real-time odds, matchups, and live gameboard generation.
- **Frontend Layer**: `static/saas_dashboard.html`, `static/js/sports-open-bar.js`, unified parlay gameboard cards, step roadmap, and alternate leg candidate swap modals with smooth scrolling containment.
- **Data Persistence**: `sports_data.db` (SQLite WAL mode) for ladders, steps, singles, and quota persistence.
- **Test Infrastructure**: `tests/` directory with pytest test runners.

## Feature Inventory
Every feature identified during the survey phase is mapped to a milestone below:
| # | Feature / Area | Description | Milestone | Source |
|---|----------------|-------------|-----------|--------|
| 1 | Gemini Key Rotation & Cache Quota | Fix quota burn before cache hit in `audit_shadow_income_harvest` (`gemini_sports_arbiter.py`) | M1 | Survey (Exp 1 & 2) |
| 2 | Gemini Quota Persistence & 429 Failover | Persist daily call counts in SQLite and failover to key 2 on HTTP 429 quota exhaustion | M1 | Survey (Exp 2 & 3) |
| 3 | Rollover 90 Arbiter Integration | Fix key routing bug where `is_sports_claude_available()` defaults to `"STANDARD"` in `ladder_picker.py` | M1 | Survey (Exp 2) |
| 4 | Daily Singles Execution Status Check | Fix status string check (`res.get("status") == "success"` vs `"ok"`) in `singles_executor.py` | M1 | Survey (Exp 2) |
| 5 | Engine Corridor Consistency | Align price corridor bounds (0.70 - 0.77 vs 0.70 - 0.75) across `ladder_executor.py` and step loaders | M1 | Survey (Exp 1 & 2) |
| 6 | Information Leak & Auth Fallback | Remove hardcoded `uid = ... or 7` in `engine_sports.py` to prevent unauthorized account data exposure | M2 | Survey (Exp 1) |
| 7 | Route Corridor Consistency | Align candidate endpoint filter with step loader staleness checks (`engine_sports.py:4748` vs `4119`) | M2 | Survey (Exp 1) |
| 8 | POST Body Parameter Shadowing | Fix query param default overriding POST body `ladder_type` in start/deploy/reset/toggle routes | M2 | Survey (Exp 1) |
| 9 | Duplicate Leg Validation in Swap | Prevent swapping in a leg whose ticker already exists in the active parlay step | M2 | Survey (Exp 1) |
| 10 | State Mutation Method Hardening | Prevent unintended live/paper order execution via HTTP GET on predict/execute/combo routes | M2 | Survey (Exp 1) |
| 11 | Frontend Swap Modal API & Auth | Add `API_BASE_URL`, `Authorization`, and `user_id` to `/candidates` and `/swap_leg` in `saas_dashboard.html` | M3 | Survey (Exp 1 & 3) |
| 12 | Frontend Swap Modal State & Loading | Fix loading text reset on open, fix `loadSportsLadder` signature call, escape quotes in `esc()` | M3 | Survey (Exp 3) |
| 13 | Frontend Shadow Income Auth | Add `Authorization: Bearer <token>` to Shadow Income toggle, execute, and daily calls | M3 | Survey (Exp 3) |
| 14 | Frontend DOM & Preview Contract | Fix placeholder text and formula compounding badge to align with UI expectations | M3 | Survey (Exp 3) |
| 15 | Existing Sports Test Suite Fixes | Fix `test_sports_ladder_ui_sync.py`, `test_sports_ladder_execution.py:318`, and `test_daily_singles.py` socket hang | M4 | Survey (Exp 1 & 3) |
| 16 | Targeted E2E Sports Tests | Create comprehensive tests for Rollover 90, Leg Swap endpoints, and Dual Gemini Key Rotation | M4 | Survey (Exp 1, 2, 3) |
| 17 | Institutional Evaluation & Report | Generate `sports_universe_grade_report.md` evaluating stability, latency, accuracy, UX, and risk controls | M5 | User Request R3 |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Sports Engines & Gemini Quota Hardening | Fix cache quota burn, persist quota in SQLite, implement 429 failover, fix Rollover 90 bypass & singles status | none | PLANNED |
| M2 | Backend Routes & Security Hardening | Eliminate User 7 fallback, fix corridor bounds, fix POST body shadowing, validate duplicate legs | none | PLANNED |
| M3 | Frontend Dashboard Integration Hardening | Fix leg swap modal fetch/auth/payload, modal loading reset, formula badges, shadow income auth | M1, M2 | PLANNED |
| M4 | Test Suite Remediation & Targeted E2E Suite | Fix existing test failures/hangs and implement comprehensive tests for Rollover 90, Swap, and Gemini Quota | M1, M2, M3 | PLANNED |
| M5 | Institutional Evaluation & Grade Report | Evaluate stability, latency, accuracy, UX, risk controls; generate `sports_universe_grade_report.md` | M1, M2, M3, M4 | PLANNED |

## Interface Contracts
### `gemini_sports_arbiter` ↔ `ShadowIncomeRanker` / `LadderPicker`
- `audit_shadow_income_harvest(candidate_picks: List[Dict]) -> List[Dict]`:
  - Must check `_AUDIT_CACHE` BEFORE acquiring key or incrementing quota tracker.
  - Quota tracker persists daily call counts by key hash in SQLite table `sports_gemini_quota_tracker`.
  - Max calls per key per day: 20 calls/key/day (40 total/day for dual pool).
  - On HTTP 429 or quota limit, must rotate to secondary key in pool before failing over to cache.
- `is_sports_ai_available(strategy_tab: str = "STANDARD") -> bool`:
  - Recognizes `"STANDARD"`, `"ROLLOVER_90"`, `"SHADOW_INCOME"`, and `"SPEEDRUN_3H"`.

### Frontend `saas_dashboard.html` ↔ Backend `/api/engine/sports/*`
- `GET /api/engine/sports/ladder/candidates`:
  - Query params: `step_number`, `ladder_type`, `current_ticker`, `user_id`.
  - Headers: `Authorization: Bearer <token>`.
  - Corridor filtering: Matches step loader staleness corridor `[0.70, 0.77]`.
- `POST /api/engine/sports/ladder/swap_leg`:
  - Body: `{"step_number": int, "old_ticker": str, "new_leg": dict, "ladder_type": str, "user_id": int}`.
  - Headers: `Authorization: Bearer <token>`, `Content-Type: application/json`.
  - Return: `{"status": "ok", "message": "Leg swapped successfully", "step": dict}`.

## Code Layout
- `backend/sports_engine/gemini_sports_arbiter.py`: Quota tracker, dual-key pool, model rotation, cache checking.
- `backend/sports_engine/ladder_picker.py`: Roadmap generation, candidate selection, Rollover 90 arbiter calls.
- `backend/sports_engine/ladder_executor.py`: Execution state machine, corridor bounds, stale leg validation.
- `backend/sports_engine/singles_executor.py`: Single leg order routing and status verification.
- `backend/routes/engine_sports.py`: Sports API route endpoints, parameter parsing, authorization, corridor checks.
- `static/saas_dashboard.html`: Frontend dashboard, leg swap modals, DOM data binding, CSS styling.
- `tests/`: Existing test files and new targeted sports universe test suites.
- `sports_universe_grade_report.md`: Institutional grade report deliverable at project root.
