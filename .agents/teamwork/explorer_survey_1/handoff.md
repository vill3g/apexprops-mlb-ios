# Sports Universe Backend Routes & API Layer Audit — Handoff Report

**Auditor Agent**: `explorer_survey_1`  
**Date**: 2026-11-10T04:19:00Z  
**Target Focus**: `backend/routes/engine_sports.py`, database models, alternate leg selection & `/swap_leg` endpoints, quota tracking, session management, and tests.

---

## 1. Observation

1. **Pre-Cache Quota Burn in Gemini Key Rotation**:
   - `backend/sports_engine/gemini_sports_arbiter.py:302-315`:
     ```python
     303: api_key = get_next_available_shadow_key()
     304: if not api_key:
     305:     return candidate_picks
     307: cache_key = "gemini_shadow_harvest_" + "_".join([...])
     311: with _CACHE_LOCK:
     312:     cached = _AUDIT_CACHE.get(cache_key)
     313:     if cached and (time.time() - cached.get("timestamp", 0) < _CACHE_TTL_SECONDS):
     314:         return cached["data"]
     ```
   - In `get_next_available_shadow_key()` (`gemini_sports_arbiter.py:61-63`):
     ```python
     61: if used < SHADOW_DAILY_CALL_LIMIT_PER_KEY:
     62:     daily_usage[tag] = used + 1
     63:     _SHADOW_KEY_ROTATION_INDEX = (idx + 1) % len(keys)
     64:     return k
     ```
   - Quota increment occurs at line 62 before checking `_AUDIT_CACHE` at line 312.

2. **Unauthenticated Information Leak and Hardcoded Fallback to User 7**:
   - Exact lines in `backend/routes/engine_sports.py`:
     - Line 4082 (`api_sports_ladder_current`): `uid = _resolve_user_id(user_id, request) or 7`
     - Line 4327 (`api_sports_ladder_all`): `uid = _resolve_user_id(user_id, request) or 7`
     - Line 4714 (`api_sports_ladder_candidates`): `uid = _resolve_user_id(user_id, request) or 7`
     - Line 4942 (`api_sports_singles_daily`): `uid = _resolve_user_id(user_id, request) or 7`
     - Line 5083 (`api_sports_shadow_income_daily`): `uid = _resolve_user_id(user_id, request) or 7`
   - User 7 is defined in `backend/routes/engine_sports.py:205-210` as `Vill3.G` (Admin).

3. **Corridor Inconsistency Between Candidates and Step Loader**:
   - `backend/routes/engine_sports.py:4748` (`api_sports_ladder_candidates`):
     ```python
     if norm_ladder_type == "STANDARD":
         if not (0.70 <= pr <= 0.77):
             continue
     ```
   - `backend/routes/engine_sports.py:4119` (`api_sports_ladder_current._step_has_stale_pending_legs`):
     ```python
     for _lg in legs_arr:
         _pr = float(_lg.get("price") or 0.0)
         if not (0.70 <= _pr <= 0.75):
             return True
     ```
   - `backend/sports_engine/ladder_executor.py:208` (`execute_step._are_legs_stale`):
     ```python
     for _l in legs_list:
         _p = float(_l.get("price") or 0.0)
         if not (0.70 <= _p <= 0.75):
             return True
     ```

4. **POST Body Parameter Shadowing in Ladder Endpoints**:
   - `backend/routes/engine_sports.py:4401`, `4425` (`api_sports_ladder_start`):
     ```python
     4401: ladder_type: Optional[str] = Query("STANDARD"),
     4419: body_ladder_type = body.get("ladder_type")
     4425: norm_ladder_type = str(ladder_type or body_ladder_type or "STANDARD").upper()
     ```
   - Identical shadowing pattern in `api_sports_ladder_deploy` (L4483, L4504), `api_sports_ladder_reset` (L4522, L4550), and `api_sports_ladder_toggle_auto` (L4621, L4641).

5. **Missing Duplicate Leg Validation in `/ladder/swap_leg`**:
   - `backend/routes/engine_sports.py:4861-4884`: Loop replaces `old_ticker` with `clean_new_leg` without verifying `clean_new_leg.get("ticker") not in [l["ticker"] for l in remaining_legs]`.

6. **Missing Authorization Header in Frontend Swap Leg Execution**:
   - `static/saas_dashboard.html:36832-36836`:
     ```javascript
     const res = await fetch('/api/engine/sports/ladder/swap_leg', {
       method: 'POST',
       headers: { 'Content-Type': 'application/json' },
       body: JSON.stringify(payload)
     });
     ```
     Lacks `headers: { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' }`.

7. **State-Mutating HTTP GET Endpoints**:
   - `backend/routes/engine_sports.py:3028-3032`:
     ```python
     3028: @sports_router.get("/api/engine/sports/predict", dependencies=[Depends(require_auth)])
     3029: @sports_router.post("/api/engine/sports/predict", dependencies=[Depends(require_auth)])
     3030: def api_sports_predict(
     3031:     event_ticker: str = Query(...),
     3032:     execute: bool = Query(True),
     ```
   - `backend/routes/engine_sports.py:3299` (`GET /api/engine/sports/execute`), `3361` (`GET /api/engine/sports/combo`), `3363` (`GET /api/engine/sports/combo/execute`), and `3933` (`GET /api/engine/sports/trade/manual`).

8. **Test Failures & Test Suite Issues**:
   - `tests/test_sports_ladder_execution.py:318`:
     ```
     FAILED tests/test_sports_ladder_execution.py::TestAutonomousBackgroundDeploymentLoop::test_pending_step_auto_deployed_when_candidates_available
     AssertionError: expected call not found.
     Expected: execute_step(challenge_id='lad_...', step_number=1, user_id=905)
     Actual: execute_step(challenge_id='lad_...', step_number=1, user_id=905, explicit_legs=[])
     ```
   - `tests/test_daily_singles.py:78-80` and `106-120`: Calls `urllib.request.urlopen("http://localhost:8058/...")` without a timeout and without `TestClient(app)`, hanging the test session if port 8058 is not running.
   - Zero test coverage in `tests/` for `/candidates`, `/swap_leg`, and all `/shadow-income/*` endpoints.

---

## 2. Logic Chain

1. **Quota Exhaustion**:
   - From Obs 1: `audit_shadow_income_harvest` calls `get_next_available_shadow_key()` at line 303.
   - Line 62 increments `daily_usage[tag]` before the cache check at line 312.
   - `ShadowIncomeRanker` caches results for 120 seconds (`shadow_income_ranker.py:53`), but `_AUDIT_CACHE` has a 900-second TTL.
   - Therefore, every 2 minutes, `audit_shadow_income_harvest` is re-entered, burns 1 quota call, and returns the cached AI result without making a network call.
   - At 2 calls/minute, all 40 calls across dual keys are exhausted in 20-40 minutes, causing `get_next_available_shadow_key()` to return `None` and blocking all subsequent AI evaluations for the rest of the day.

2. **Account State Leakage**:
   - From Obs 2: 5 endpoints use `_resolve_user_id(user_id, request) or 7`.
   - `_resolve_user_id` returns `None` when no JWT is provided and caller is not localhost owner (`engine_sports.py:197`).
   - The expression `None or 7` evaluates to `7`.
   - User 7 is `Vill3.G`. Therefore, any unauthorized external request directly queries and returns User 7's private bankroll, active parlay steps, and trade allocations.

3. **Manual Leg Swap Wipeout**:
   - From Obs 3: `api_sports_ladder_candidates` filters by `0.70 <= pr <= 0.77` and returns a candidate at $0.76.
   - User selects this leg, and `api_sports_ladder_swap_leg` saves it to `sports_ladder_steps`.
   - On the next page load or polling tick, `api_sports_ladder_current` runs `_step_has_stale_pending_legs()`.
   - `_step_has_stale_pending_legs` checks `not (0.70 <= _pr <= 0.75)` and evaluates to `True` for $0.76.
   - Consequently, `api_sports_ladder_current` discards `existing_step`, invokes `LadderPicker.generate_roadmap()`, and replaces the user's selected leg with newly generated default legs.

4. **Silent Ladder Type Override**:
   - From Obs 4: FastAPI populates `ladder_type` with its default `"STANDARD"`.
   - The code checks `str(ladder_type or body_ladder_type or "STANDARD")`.
   - Because `"STANDARD"` is truthy, `body_ladder_type` is never evaluated.
   - Any client sending `{"ladder_type": "SPEEDRUN_3H"}` in a POST body without query parameters is silently forced into `"STANDARD"`.

5. **Remote Swap Leg 401 Rejection**:
   - From Obs 6: `static/saas_dashboard.html:36832` fails to supply an `Authorization` header.
   - In `backend/routes/engine_sports.py:4831`, `_require_user_id` finds no token and, for remote callers, raises `HTTPException(401, "Session expired. Please log in again.")`.
   - Thus, leg replacement fails for all authenticated non-local users.

---

## 3. Caveats

- **Scope Boundary**: This audit was strictly READ-ONLY. No files in `backend/`, `static/`, or `tests/` were modified.
- **External API Quota**: Live Gemini API calls were verified through code analysis and quota tracker mechanics; live key rotation calls were not triggered to preserve live quota limits.
- **Web UI Rendering**: Static HTML review analyzed JavaScript fetch calls and DOM handlers; full browser rendering was not executed.

---

## 4. Conclusion

The sports universe API layer contains 15 identified defects, ranging from critical security vulnerabilities (trade execution on HTTP GET, unauthenticated account data leakage to User 7) to major reliability bugs (premature Gemini quota exhaustion on cached queries, leg swap wipeout due to corridor discrepancies, POST body parameter shadowing, and missing authorization headers). Automated test coverage for recent endpoints (`/swap_leg`, `/candidates`, `/shadow-income/*`) is currently 0%, and existing tests contain a blocking socket `urlopen` bug and a mock assertion regression.

All 15 findings are documented with exact file paths and line numbers in `analysis.md` and are ready for remediation.

---

## 5. Verification Method

1. **Verify Unit Test Mock Failure**:
   ```powershell
   cd C:\Users\Vill3\Desktop\kalshi-ai-trader
   pytest tests/test_sports_ladder_execution.py -k test_pending_step_auto_deployed_when_candidates_available
   ```
   *Expected result*: Fails with `AssertionError: Expected: execute_step(...) Actual: execute_step(..., explicit_legs=[])`.

2. **Verify Quota Burn Mechanics**:
   Inspect `backend/sports_engine/gemini_sports_arbiter.py:303` vs line 312. Note that `api_key = get_next_available_shadow_key()` runs before `_AUDIT_CACHE.get(cache_key)`.

3. **Verify Corridor Discrepancy**:
   Compare `backend/routes/engine_sports.py:4748` (`pr <= 0.77`) against `backend/routes/engine_sports.py:4119` (`_pr <= 0.75`).

4. **Verify User 7 Fallback**:
   Grep `or 7` in `backend/routes/engine_sports.py` at lines 4082, 4327, 4714, 4942, 5083.

5. **Verify Missing Authorization Header**:
   Inspect `static/saas_dashboard.html:36834`, observing absence of `Authorization` header in `confirmLadderLegSwap`.
