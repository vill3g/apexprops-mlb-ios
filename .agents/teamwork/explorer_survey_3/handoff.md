# Handoff Report: Frontend Dashboard Integration & Test Suite Infrastructure Audit

**Agent**: `explorer_survey_3`  
**Working Directory**: `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\explorer_survey_3\`  
**Target Subsystems**: Frontend (`static/saas_dashboard.html`, scripts, CSS) & Test Suite (`tests/`)  
**Associated Detailed Report**: `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\explorer_survey_3\analysis.md`

---

## 1. Observation

Direct observations with exact file paths, line numbers, and verbatim code/errors:

1. **Alternate Leg Candidates Fetch Call** (`static/saas_dashboard.html:36746-36747`):
   ```javascript
   const url = `/api/engine/sports/ladder/candidates?step_number=${stepNumber}&ladder_type=${encodeURIComponent(window.__ladderSwapState.ladder_type)}&current_ticker=${encodeURIComponent(oldTicker)}`;
   const res = await fetch(url);
   ```
   Directly observed: Missing `(window.API_BASE_URL || '')`, missing `user_id`, and missing `headers: token ? { 'Authorization': `Bearer ${token}` } : {}`.

2. **Alternate Leg Swap Confirmation Call** (`static/saas_dashboard.html:36825-36836`):
   ```javascript
   const payload = {
     step_number: window.__ladderSwapState.step_number,
     old_ticker: window.__ladderSwapState.old_ticker,
     new_leg: cand,
     ladder_type: window.__ladderSwapState.ladder_type
   };
   const res = await fetch('/api/engine/sports/ladder/swap_leg', {
     method: 'POST',
     headers: { 'Content-Type': 'application/json' },
     body: JSON.stringify(payload)
   });
   ```
   Directly observed: Payload omits `user_id`. Fetch omits `API_BASE_URL` and `Authorization` header.
   Backend observation (`backend/routes/engine_sports.py:4831`):
   `uid = _require_user_id(user_id or body.get("user_id"), request)` calls `_require_user_id` in `backend/routes/engine.py:2812-2819`, which raises `HTTPException(status_code=401, detail="Session expired. Please log in again.")` when both user_id and authorization session are absent.

3. **Wrong Signature Call to `loadSportsLadder` Post-Swap** (`static/saas_dashboard.html:36848`):
   ```javascript
   loadSportsLadder(window.__ladderSwapState.ladder_type);
   ```
   Direct observation: `loadSportsLadder` (`line 33646`) has signature `async function loadSportsLadder(force = false)`. It accepts a boolean `force`, not a string `ladder_type`.

4. **Permanent Mutation of Leg Swap Modal Loading Text** (`static/saas_dashboard.html:36821`):
   ```javascript
   loadingEl.querySelector('span') && (loadingEl.querySelector('span').textContent = 'Swapping leg in database...');
   ```
   Direct observation: When `openLadderLegSwapModal` opens later (`line 36733`), the text is never restored to `"Curating top 5 vetted high-probability legs..."`.

5. **Single Quote Escaping Vulnerability in `esc()`** (`static/saas_dashboard.html:35613 & 36638`):
   Line 35613: `const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));`
   Line 36638: `openLadderLegSwapModal(${s.step_number}, '${esc(l.ticker || '')}', '${esc(lt)}')`
   Single quotes `'` are not escaped by `esc()`.

6. **Shadow Income Operations Missing Auth Header** (`static/saas_dashboard.html:35942, 35957, 35985`):
   Calls to `/api/engine/sports/shadow-income/toggle`, `/execute`, and `/daily` lack `Authorization: Bearer ${token}`.

7. **Dual Gemini Key Daily Quota In-Memory Only** (`backend/sports_engine/gemini_sports_arbiter.py:30`):
   ```python
   _SHADOW_KEY_USAGE_TRACKER: Dict[str, Dict[str, int]] = {}
   ```
   Quota tracker is in-memory only. Restarts reset call counts to zero.
   `call_gemini_rest` (`lines 136-150`) does not failover to secondary key on HTTP 429 quota exhaustion.

8. **Failing Existing Tests in `tests/test_sports_ladder_ui_sync.py`**:
   Running `python -m pytest tests/test_sports_ladder_ui_sync.py` produced 4 failures:
   - `AssertionError: Placeholder must mention 'Custom'` (`saas_dashboard.html:3615` has `placeholder="5.00"`).
   - `AssertionError: Formula badge must display 1.78 compounding factor` (`saas_dashboard.html:3637` has `$5.00 × 2.80⁵ = $860.52`).
   - `ValueError: [TypeError("'coroutine' object is not iterable"), TypeError('vars() argument must have __dict__ attribute')]` at lines 278 & 307 due to unawaited coroutines in `test_client` route definitions (`lines 80-86`).

---

## 2. Logic Chain

1. **Tracing Leg Swap Failure**:
   - Observation 1 & 2 show that `openLadderLegSwapModal` and `confirmLadderLegSwap` issue requests to `/candidates` and `/swap_leg` without supplying `user_id` in the query/body or providing `Authorization: Bearer <token>`.
   - In `backend/routes/engine_sports.py:4831`, `api_sports_ladder_swap_leg` delegates user resolution to `_require_user_id()`.
   - Without `user_id` or session headers, `_require_user_id()` raises HTTP 401 Session Expired.
   - Therefore, any user clicking "Select Leg" in the alternate leg swap modal will experience a failed swap error ("Swap Error: Session expired. Please log in again.").

2. **Tracing Gemini Quota Limit Breaches**:
   - Observation 7 shows `_SHADOW_KEY_USAGE_TRACKER` is an in-memory dictionary.
   - When a server worker recycles or restarts, the tracker reinitializes to `{}`.
   - Therefore, the 20 calls/key/day limit is reset, allowing up to 20 additional calls per key, risking Gemini quota depletion and account throttling.
   - Furthermore, when Key 1 returns HTTP 429, `call_gemini_rest` retries with 3 other models using Key 1 rather than rotating to Key 2.

3. **Tracing Test Suite Failures**:
   - Observation 8 proves that existing automated tests in `tests/test_sports_ladder_ui_sync.py` fail immediately out-of-the-box.
   - Step A: `saas_dashboard.html:3615` was updated with `placeholder="5.00"`, breaking `assert "Custom" in placeholder`.
   - Step B: `saas_dashboard.html:3637` has static text from Speedrun/Rollover (`2.80⁵`), breaking `assert "1.78" in badge_text`.
   - Step C: Test fixture routes in lines 80-86 wrapped `async def` endpoints with synchronous `def`, causing FastAPI's encoder to crash on an unawaited coroutine.

---

## 3. Caveats

- Investigation was strictly READ-ONLY. No source files, HTML files, or test scripts were edited.
- Live API calls were analyzed against local configuration and contracts; live order placement on real money Kalshi markets was deliberately not executed during this survey.
- Live ESPN schedule API latency depends on external network connectivity and is governed by background prewarm caches in `backend/main.py`.

---

## 4. Conclusion

The Sports Universe frontend has implemented rich visual features (unified step cards, responsive HUD, modal scroll containment via MutationObserver, multi-tab switching), but contains **severe runtime integration defects** in the alternate leg candidate swap flow and Shadow Income auth bindings. Furthermore, the dual Gemini key quota tracker is vulnerable to quota leaks across process restarts, and 4 tests in the test suite currently fail.

Immediate, scoped remediation is required:
1. Patch `static/saas_dashboard.html` to supply `API_BASE_URL`, `user_id`, and `Authorization` headers in `/candidates` and `/swap_leg`, reset modal loading text, escape single quotes, and fix the HTML placeholder/preview text.
2. Patch `tests/test_sports_ladder_ui_sync.py` to declare alias routes as `async def` and `await` the target endpoints.
3. Persist Gemini call usage in `sports_data.db` and implement multi-key 429 failover.
4. Author dedicated test suites for **Rollover 90**, **Leg Swap Endpoints**, and **Gemini Key Rotation**.

---

## 5. Verification Method

To independently reproduce and verify all observations and test failures:

1. **Verify UI Dom & Test Failures in `test_sports_ladder_ui_sync.py`**:
   ```powershell
   python -m pytest C:\Users\Vill3\Desktop\kalshi-ai-trader\tests\test_sports_ladder_ui_sync.py -v
   ```
   *Expected Result*: 4 failures (2 DOM contract assertions, 2 FastAPI coroutine encoder crashes).

2. **Verify Frontend Fetch Defect Locations**:
   - Inspect `static/saas_dashboard.html` at lines 36746 (`openLadderLegSwapModal`) and 36832 (`confirmLadderLegSwap`). Observe omission of `window.API_BASE_URL`, `Authorization`, and `user_id`.
   - Inspect `backend/routes/engine_sports.py` at line 4831. Observe `_require_user_id` dependency.

3. **Verify Passing Core Sports Tests**:
   ```powershell
   python -m pytest C:\Users\Vill3\Desktop\kalshi-ai-trader\tests\test_master_sports_capper.py C:\Users\Vill3\Desktop\kalshi-ai-trader\tests\test_sports_fixes.py C:\Users\Vill3\Desktop\kalshi-ai-trader\tests\test_daily_singles.py -v
   ```
   *Expected Result*: All 14 tests pass.
