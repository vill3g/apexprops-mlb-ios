## 2026-10-26T19:50:55Z
You are teamwork_preview_worker_m1, the specialist implementation worker for Milestone M1 (Autonomous Interval Execution & Zero-Pass Guarantee).
Working directory: C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_worker_m1
Parent Orchestrator: orchestrator_12 (adba34c3-d35b-434f-8880-c56c987d9985)

MANDATORY FIRST STEPS:
1. Read C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\ORIGINAL_REQUEST.md under header ## 2026-10-26T19:18:25Z before doing any work.
2. Read C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\PROJECT.md.
3. Read the three M1 Explorer analysis and blueprint reports:
   - C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m1_1\analysis_m1_1.md (Features 1 & 2)
   - C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m1_2\analysis_m1_2.md (Feature 3)
   - C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_explorer_m1_3\analysis_m1_3.md (Feature 4)

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_preview_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

EXCLUSIVE WRITE OWNERSHIP:
You exclusively own and may edit the following files:
- `backend/worker.py`
- `backend/saas_settler.py`
- `backend/btc/cf_synthetic_settler.py`
- `backend/btc/spot_streamer.py`
- `backend/btc/kalshi_trader.py`
- `backend/database/order_intents.py`
- `backend/btc/council_arbiter.py`
- `backend/btc/auto_executor/saas_broadcaster.py`
- `tests/test_interval_execution_settlement.py`
- `tests/test_order_intent_recovery.py`
- `tests/test_gemini_every_interval.py`

TASKS TO EXECUTE:
1. Feature 1 (Decoupled Asynchronous Settlement Worker):
   - In `backend/worker.py`: Move `settle_saas_trades()` off the main financial execution loop. Launch dedicated daemon `SaasSettlerLoop` that runs `settle_saas_trades(blocking=False)` every 2.0s and `archive_old_trades()` periodically.
   - In `backend/saas_settler.py`: Lower `user_lock` acquisition timeout to 0.5s; pass `fail_fast=True` on live position sync.
   - In `backend/btc/kalshi_trader.py`: Add `fail_fast=True` and `timeout_sec=2.0` parameters to `get_market_result()` to prevent retry sleep blocks on HTTP 429/500 errors.
2. Feature 2 (Sub-5-Second Settlement Resolution via CF Benchmarks TWAP):
   - In `backend/btc/cf_synthetic_settler.py`: Expand `_SETTLEMENT_SAMPLES` buffer to `maxlen=1200` with 120s time pruning; implement `resolve_cf_settlement(ticker, strike, close_epoch)`. Add `clear_settlement_samples()`.
   - In `backend/btc/spot_streamer.py`: Record spot ticks into `record_spot_sample` on every Kraken WS tick and REST fallback.
   - In `backend/saas_settler.py`: When a market is expired, call `resolve_cf_settlement()` to settle trades immediately (:00s) within 5 seconds without waiting 30-90s for Kalshi's external API.
3. Feature 3 (Order Intent Recovery & Lock Resilience):
   - In `backend/database/order_intents.py`: Add `reconcile_stale_sending_intents(max_age_seconds=60.0)` that inspects SQLite `trades` table and broker positions, transitioning confirmed trades to `'filled'` and releasing unconfirmed claims. Update `claim()` to allow reclaiming rows in `'abandoned'` state. Add `abandon()`.
   - In `backend/worker.py`: Update `CrossProcessLock("worker_singleton", timeout=5.0)` to allow clean restarts. Call `reconcile_stale_sending_intents()` during startup and periodic maintenance.
4. Feature 4 (Every-Interval Trading Zero-Pass Guarantee):
   - In `backend/btc/auto_executor/saas_broadcaster.py`: Define `is_gemini_every_interval` early. Ensure `is_gemini_every_interval` bypasses gating in `MOMENTUM_SURFER` (lines 1074, 1080) and `PREDICTION` (lines 1084, 1090), bypasses `check_entry_rules()` (line 1716), and bypasses paper sub-45¢ order limit block (line 1908, allowing it to clamp to 0.45).
   - In `backend/btc/council_arbiter.py`: Align mode strings to `"EVERY_INTERVAL_GEMINI_LEAD"` (line 261) and `"EVERY_INTERVAL_FORCED_COUNCIL"` (line 337).
5. Tests & Verification:
   - Create `tests/test_interval_execution_settlement.py` (all 7 test cases from blueprint).
   - Create `tests/test_order_intent_recovery.py` (all 6 test cases from blueprint).
   - Execute pytest on:
     - `pytest tests/test_interval_execution_settlement.py -v`
     - `pytest tests/test_order_intent_recovery.py -v`
     - `pytest tests/test_gemini_every_interval.py -v`
   - Ensure 100% pass rate with zero failures.
