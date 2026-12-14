# Handoff Report: Sports Universe Engines Audit

**Agent ID**: `explorer_survey_2`  
**Working Directory**: `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\explorer_survey_2\`  
**Target Recipient**: Parent Orchestrator (`521aabac-803b-4420-8e45-1638eb7de631`)  
**Timestamp**: 2026-11-10T04:18:00Z  
**Handoff Type**: Hard (Investigation complete)  

---

## 1. Observation

Direct observations and evidence gathered during audit:

1. **Dual Gemini API Key Rotation & Quota Consumption on Cache Hit**:
   - In `backend/sports_engine/gemini_sports_arbiter.py:303-314`:
     ```python
     # Acquire rotated healthy key with quota remaining
     api_key = get_next_available_shadow_key()
     if not api_key:
         return candidate_picks

     cache_key = "gemini_shadow_harvest_" + "_".join([
         str(p.get("ticker") or p.get("pick_name") or p.get("team")) for p in candidate_picks[:12]
     ])

     with _CACHE_LOCK:
         cached = _AUDIT_CACHE.get(cache_key)
         if cached and (time.time() - cached.get("timestamp", 0) < _CACHE_TTL_SECONDS):
             return cached["data"]
     ```
   - Reproduction test: When `audit_shadow_income_harvest` is called with identical candidates and a pre-populated cache entry, `_SHADOW_KEY_USAGE_TRACKER` increments from `{}` to `{'2026-11-09': {'xJKTeQ': 1}}` despite returning cached data immediately.
   - Live API verification command output:
     `Key len: 53 prefix: AQ.Ab8RN Status: 200`
     `models/gemini-3.6-flash` is listed in `https://generativelanguage.googleapis.com/v1beta/models`.
     Both configured keys in `SPORTS_GEMINI_SHADOW_KEY` returned `Status: 200` with text `"Pong! How can I help you today?"` using `gemini-3.6-flash`.
   - On error: `gemini-3.6-flash` returned HTTP 503 (`Model is currently experiencing high demand`), triggering cascade to `gemini-3.5-flash` which returned HTTP 429 (`You exceeded your current quota`). `_SHADOW_KEY_USAGE_TRACKER` was incremented to `{'xJKTeQ': 1, 'XPtTYw': 1}` despite zero successful API calls.

2. **Rollover 90 Arbiter Availability Bypass**:
   - In `backend/sports_engine/ladder_picker.py:2580-2582`:
     ```python
     from backend.sports_engine.claude_sports_arbiter import ClaudeSportsArbiter, is_sports_claude_available
     if not skip_claude and is_sports_claude_available() and len(pool) >= 5:
         claude_eval = ClaudeSportsArbiter.audit_ladder_step(
             step_number=1,
             ladder_type="ROLLOVER_90",
             candidate_legs=pool[:14],
             max_legs=best_combo.get("k", 5)
         )
     ```
   - In `backend/sports_engine/gemini_sports_arbiter.py:108-110`:
     ```python
     def is_sports_ai_available(strategy_tab: str = "STANDARD") -> bool:
         """Check if dedicated or fallback Gemini key is configured for the strategy tab."""
         return bool(get_sports_gemini_key(strategy_tab))
     ```
   - In `.env`: `SPORTS_GEMINI_PARLAY_KEY=` is empty.
   - Observed behavior: `is_sports_claude_available()` called with no arguments defaults to `"STANDARD"` and returns `False`. Rollover 90 never executes Gemini Arbiter step audits.

3. **Status String Mismatch in Daily Singles Execution**:
   - In `backend/sports_engine/singles_executor.py:58-72`:
     ```python
     res = api_sports_combo_execute(
         event_tickers=ticker,
         trade_size=wager,
         teams=team,
         sides=side,
         user_id=user_id
     )
     if isinstance(res, dict) and res.get("status") == "success":
         order_id = res.get("combo_id") or f"single_{int(time.time())}"
         DailySinglesManager.update_pick_status(...)
     else:
         err_msg = res.get("error") if isinstance(res, dict) else str(res)
         return {"status": "error", "message": err_msg or "Execution failed"}
     ```
   - In `backend/routes/engine_sports.py:3544, 3658, 3717`: `api_sports_combo_execute()` returns `{"status": "ok", "combo_executed": True, ...}`.
   - Observed behavior: `res.get("status") == "success"` is never True. Executed single legs are reported as failed, and database status is never updated to `PLACED`.

4. **Raw Comma-Separated Key Passing**:
   - In `gemini_sports_arbiter.py:71-100`: `get_sports_gemini_key(strategy_tab)` returns raw environment variable string without splitting commas. If multiple keys are set for `SPORTS_GEMINI_PARLAY_KEY` or `ROLLOVER_KEY`, `call_gemini_rest` passes `?key=k1,k2` into Google's API endpoint, returning HTTP 400.

5. **In-Memory Quota Tracking**:
   - `_SHADOW_KEY_USAGE_TRACKER` in `gemini_sports_arbiter.py:30` is a plain Python dict. No SQLite table exists to persist daily call counts across server restarts or multiple worker processes.

---

## 2. Logic Chain

1. **Premise 1**: `ShadowIncomeRanker.get_top_harvest_picks()` runs periodically in background worker loop every 4 seconds with a 120-second cache TTL. Every 120 seconds, it invokes `GeminiSportsArbiter.audit_shadow_income_harvest()`.
2. **Premise 2**: `audit_shadow_income_harvest()` calls `get_next_available_shadow_key()` at line 303 before checking `_AUDIT_CACHE` at line 312.
3. **Inference 1**: `get_next_available_shadow_key()` increments `daily_usage[tag]` by 1 on every invocation. When `_AUDIT_CACHE` hits (15-minute TTL), the quota count is still burned. 40 invocations consume all 40 calls across dual keys within 80 minutes on 100% cache hits.
4. **Premise 3**: In `ladder_picker.py:2581`, `is_sports_claude_available()` is called without `ladder_type="ROLLOVER_90"`, defaulting to `"STANDARD"`.
5. **Premise 4**: In `gemini_sports_arbiter.py:79-85`, `"STANDARD"` routes to `SPORTS_GEMINI_PARLAY_KEY`, which is currently unconfigured (`""`) in `.env`.
6. **Inference 2**: `is_sports_claude_available()` evaluates to `False`, causing Rollover 90 parlay generation to bypass AI vetting 100% of the time, falling back to pure mathematical candidate sorting.
7. **Premise 5**: In `singles_executor.py:58`, success validation requires `res.get("status") == "success"`, while `engine_sports.api_sports_combo_execute()` returns `{"status": "ok", "combo_executed": True}`.
8. **Inference 3**: Every successful Kalshi/paper order placed via `singles_executor.py` triggers the `else` branch, logging a failure and leaving the pick in `PENDING` status.

---

## 3. Caveats

- **External Live Order Execution**: Audit verified live Gemini REST connectivity and inspected Kalshi order-routing routes. Direct live monetary order execution was not executed during read-only investigation.
- **WebSocket Streaming**: `kalshi_market_cache.py` WebSocket connections depend on active network connectivity to `wss://api.elections.kalshi.com/trade-api/ws/v2`.
- **Database Concurrency**: Tested under single-instance SQLite WAL mode. Multi-process Gunicorn deployments will experience desynchronization of the in-memory `_SHADOW_KEY_USAGE_TRACKER`.

---

## 4. Conclusion

1. The sports engine core architecture (compounding ladder state machine, Dixon-Coles and Poisson simulators, MasterSportsCapper Kelly sizing, and Kalshi MVE auto-pruning) is sound and mathematically robust.
2. Three critical implementation defects must be resolved:
   - **Fix 1 (`gemini_sports_arbiter.py:303-314`)**: Inspect `_AUDIT_CACHE` **before** acquiring a key and incrementing quota in `audit_shadow_income_harvest()`.
   - **Fix 2 (`ladder_picker.py:2581`)**: Pass `"ROLLOVER_90"` to `is_sports_claude_available("ROLLOVER_90")`.
   - **Fix 3 (`singles_executor.py:58`)**: Update status check to `if isinstance(res, dict) and (res.get("status") in ("success", "ok") or res.get("combo_executed")):`.
3. Quota persistence should be stored in a SQLite table (`sports_gemini_quota_tracker`) to prevent multi-process desync or restart reset.

---

## 5. Verification Method

To independently verify the audit observations:

1. **Verify Cache Quota Burn**:
   ```bash
   python -c "import sys, time; sys.path.insert(0, r'C:\Users\Vill3\Desktop\kalshi-ai-trader'); from dotenv import load_dotenv; load_dotenv(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\.env'); from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter, _SHADOW_KEY_USAGE_TRACKER, _AUDIT_CACHE; cands = [{'ticker': 'TEST', 'pick_name': 'Test', 'team': 'Test'}]; cache_key = 'gemini_shadow_harvest_' + '_'.join([str(p.get('ticker') or p.get('pick_name') or p.get('team')) for p in cands[:12]]); _AUDIT_CACHE[cache_key] = {'timestamp': time.time(), 'data': [{'rank_num': 1, 'ticker': 'TEST'}]}; print('Initial:', _SHADOW_KEY_USAGE_TRACKER); GeminiSportsArbiter.audit_shadow_income_harvest(cands); print('After cache hit:', _SHADOW_KEY_USAGE_TRACKER)"
   ```
   *Expected result*: `Initial: {}`, `After cache hit: {'2026-11-09': {'xJKTeQ': 1}}` (verifying quota consumed on cache hit).

2. **Verify Rollover 90 AI Availability Bug**:
   ```bash
   python -c "import sys; sys.path.insert(0, r'C:\Users\Vill3\Desktop\kalshi-ai-trader'); from dotenv import load_dotenv; load_dotenv(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\.env'); from backend.sports_engine.claude_sports_arbiter import is_sports_claude_available; print('Default (STANDARD):', is_sports_claude_available()); print('Explicit ROLLOVER_90:', is_sports_claude_available('ROLLOVER_90'))"
   ```

3. **Verify Daily Singles Status String Mismatch**:
   Inspect line 58 of `backend/sports_engine/singles_executor.py` against lines 3544, 3658, and 3717 of `backend/routes/engine_sports.py`.

4. **Verify Live Gemini Keys & Model**:
   ```bash
   python -c "import sys, requests; sys.path.insert(0, r'C:\Users\Vill3\Desktop\kalshi-ai-trader'); from dotenv import load_dotenv; load_dotenv(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\.env'); import os; key = os.environ.get('SPORTS_GEMINI_SHADOW_KEY','').split(',')[0].strip(); payload = {'contents': [{'parts': [{'text': 'ping'}]}]}; r = requests.post('https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent?key=' + key, json=payload); print('HTTP', r.status_code)"
   ```
   *Expected result*: `HTTP 200`.
