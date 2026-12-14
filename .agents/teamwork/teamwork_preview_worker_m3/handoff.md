# Handoff Report — Milestone M3: Trade Sizing & Strict Risk Guardrails

**Agent**: `teamwork_preview_worker_m3` (Milestone M3 Worker)  
**Parent**: `adba34c3-d35b-434f-8880-c56c987d9985`  
**Working Directory**: `C:\Users\Vill3\Desktop\kalshi-ai-trader\.agents\teamwork\teamwork_preview_worker_m3`  
**Handoff Type**: Hard (Milestone M3 Implementation Complete)  
**Timestamp**: 2026-10-26T23:08:00Z  

---

## 1. Observation

### 1.1 Pre-Modification Baseline Observations
1. **`backend/btc/auto_executor/remediations.py`**:
   - `calculate_contract_count` was completely absent from `remediations.py`.
2. **`backend/btc/auto_executor/executor.py` (lines 1293–1338)**:
   - Line 1296: Forced `if contracts_to_buy < 1: contracts_to_buy = 1`, ordering contracts even when `max_cap < unit_price_est`.
   - Line 1306: Contained unconditional overwrite `contracts_to_buy = dc`, allowing RL dynamic contracts to bypass user `trade_size_dollars`.
   - Line 1328–1338: Calculated `affordable = int(avail_bal / unit_price)` without retaining a 5% fee reserve (`avail_bal * 0.95`).
   - Line 1632–1633 in `execute_manual_trade`: Forced `contracts_to_buy = 1` even with insufficient funds.
3. **`backend/config.py` & `backend/database/models.py`**:
   - In `backend/config.py:20-21`: `DEFAULT_TRADE_SIZE_DOLLARS = float(os.getenv("DEFAULT_TRADE_SIZE", "5.0"))` and `DEFAULT_PAPER_TRADE_SIZE_DOLLARS = float(os.getenv("DEFAULT_PAPER_TRADE_SIZE", "50.0"))`.
   - In `backend/database/models.py:144-145`: `REQUIRED_COLUMNS` had `"trade_size_dollars": "REAL DEFAULT 5.0"` and `"paper_trade_size_dollars": "REAL DEFAULT 50.0"`.
4. **`backend/auth/routes.py`**:
   - Lines 41–42: `UserConfigRequest` had unconstrained `Optional[float]` fields without numerical bounds.
   - Lines 1568–1569, 2303–2304, 2436–2437, 2569–2571, 2697–2699: Hardcoded fallbacks to `5.0` or `50.0`.
5. **`backend/btc/auto_executor/saas_broadcaster.py`**:
   - Line 2021–2052: `trade_record` omitted `"cost"`, `"strike_price"`, `"ml_reasoning"`, `"directional_confluence_score"`, and `"confluence_factors"`, causing SQLite `trades.ml_reasoning` to store `NULL`.
   - Line 1301–1324: 7-factor confluence factors were added to `forecast["catalysts"]` only on contrarian flips, omitted during normal alignment.
   - Line 2078: Wrote `trades_history.json` using non-atomic `with open(...) as f: json.dump(...)`.
6. **`static/saas_dashboard.html`**:
   - Line 30424: Had `<input type="number" id="trade-size-dollars" value="25" ...>`.
   - Lines 5598, 6096, 6285: Hardcoded fallbacks to `25.0`, `50.0`, or `5.0`.

### 1.2 Implemented Changes
1. **`backend/btc/auto_executor/remediations.py`**:
   - Implemented `calculate_contract_count(configured_size_dollars, avail_balance, contract_price, dynamic_contracts=None, max_daily_risk=None, current_daily_risk=0.0)`.
   - Invariant enforced: `spendable_budget = min(configured_size_dollars, avail_balance * 0.95)`.
   - Clamped by remaining daily risk: `spendable_budget = min(spendable_budget, max(0.0, max_daily_risk - current_daily_risk))`.
   - Strict overdraft check: If `avail_balance < contract_price` or `spendable_budget < contract_price`, returns `0` (strictly NO trade).
   - If balance allows: `contracts = max(1, int(spendable_budget / contract_price))`.
   - Clamped RL dynamic sizing: `contracts = min(contracts, int(dynamic_contracts))`, ensuring RL cannot exceed the user's budget.
2. **`backend/btc/auto_executor/executor.py`**:
   - Removed line 1306 `contracts_to_buy = dc` overwrite. Now `dc` is clamped to user budget (`min(dc, max_budget_contracts)`).
   - Clamped `contracts_to_buy` to `max_user_contracts = max(0, int(min(max_cap, avail_bal * 0.95) / unit_price))` in both LIVE and PAPER modes in `_do_execute_order()` and `execute_manual_trade()`.
   - Removed forced `if contracts_to_buy < 1: contracts_to_buy = 1` minimums across both automated and manual execution paths.
3. **`backend/config.py` & `backend/database/models.py`**:
   - Updated `DEFAULT_TRADE_SIZE_DOLLARS = 2.0` and `DEFAULT_PAPER_TRADE_SIZE_DOLLARS = 2.0` in `config.py`.
   - Set `"trade_size_dollars": "REAL DEFAULT 2.0"` and `"paper_trade_size_dollars": "REAL DEFAULT 2.0"` in `models.py:REQUIRED_COLUMNS`.
   - Updated copy-settings fallback to `2.0` in `models.py:preserve_user_trade_sizes`.
4. **`backend/auth/routes.py`**:
   - Added `Field(None, ge=1.0, le=250.0)` validation to `UserConfigRequest.trade_size_dollars` and `paper_trade_size_dollars`.
   - Aligned all trade size fallbacks across `get_current_user_config`, `set_user_config`, live engine memory synchronization, manual order placement, and one-click execution from `5.0`/`50.0` to `2.0`.
5. **`backend/btc/auto_executor/saas_broadcaster.py`**:
   - Added `"cost"`, `"strike_price"`, `"ml_reasoning"`, `"directional_confluence_score"`, and `"confluence_factors"` to `trade_record`.
   - Ensured `forecast["catalysts"]` always includes `"7-Factor Confluence (score=...): <factors>"`.
   - Clamped PAPER mode dynamic contracts against `max_allowed_contracts` and paper balance reserve (`paper_balance * 0.95`).
   - Replaced raw file write on `trades_history.json` with `_atomic_json_write(_hist_path, hist, indent=4)`.
6. **`static/saas_dashboard.html`**:
   - Set `id="trade-size-dollars"` input default `value="2.00"`.
   - Aligned JavaScript fallback parsing in `executeManualTrade` and `saveUserConfig` to `2.0`.
7. **`tests/test_trade_sizing_risk_guardrails.py`**:
   - Created a 21-test suite covering contract count math, overdraft protection, fee reserves, RL clamp enforcement, Pydantic validation, source code contract checks, and dashboard defaults.

---

## 2. Logic Chain

1. **Requirement & Acceptance Criteria**: Milestone M3 mandates strict adherence to user-configured live trade size ($2.00 / balance proportion) with mathematical clamps against over-sizing or account drain, and complete trade audit capture in SQLite and JSON.
2. **Root Cause 1 (RL Over-Sizing)**: In `executor.py:1306`, `contracts_to_buy = dc` directly replaced user-configured sizing with continuous RL output (~25 contracts @ ~$13.50). By clamping `contracts_to_buy = min(dc, max_budget_contracts)` and enforcing `min(contracts_to_buy, max_user_contracts)` with `avail_bal * 0.95`, RL is strictly constrained to the user's budget and cannot exceed it.
3. **Root Cause 2 (Fee Overdrafts & Forced Minimums)**: Forcing `contracts_to_buy = 1` when `max_cap < unit_price` or sizing without reserving 5% for fees resulted in Kalshi exchange balance rejections. Removing forced 1-contract minimums and enforcing `spendable_budget = min(configured_size, avail_bal * 0.95)` with `if spendable_budget < price: return 0` guarantees zero overdraft risk.
4. **Root Cause 3 (Missing Audit Fields)**: `TradeStore.insert_trade` looked for `trade.get("ml_reasoning")`. Because `trade_record` lacked this key and `cost`, `strike_price`, and `directional_confluence_score`, SQLite stored `NULL` and `trades_history.json` lacked audit traceability. Adding these keys populates SQLite `trades.ml_reasoning`, `raw_json`, and `trades_history.json` with full fidelity.

---

## 3. Caveats

- **Sports and Investments Universes**: Sports (`sports_trade_size_dollars`, default $10.00) and Investments (`investments_trade_size_dollars`, default $250.00) operate with their own dedicated bounds and drawers. The changes here strictly target the financial crypto (BTC/ETH 15M) universe as required by M3, preserving full multi-universe separation.
- No caveats.

---

## 4. Conclusion

All 7 tasks assigned for Milestone M3 have been fully implemented, verified, and regression-tested. Position sizing now strictly adheres to $2.00 defaults and user configuration, RL dynamic contracts can never breach user budgets, fee reserves prevent overdrafts, and trade audit records capture complete telemetry in SQLite and JSON.

---

## 5. Verification Method

To independently reproduce and verify all results:

```powershell
# 1. Run the new trade sizing and risk guardrails test suite:
$env:PYTHONPATH="."
pytest tests/test_trade_sizing_risk_guardrails.py -v

# Output: 21 passed in ~8-10s

# 2. Run the crypto regression test suite:
pytest tests/test_risk_budget.py tests/test_latest_decision_disk.py tests/test_gemini_call_budget.py tests/test_gemini_dossier_panel.py tests/test_cross_process_history.py tests/test_gemini_telemetry_dossier.py -v

# Output: 39 passed in ~24s

# 3. Run the interval execution and settlement test suite:
pytest tests/test_interval_execution_settlement.py -v

# Output: 7 passed in ~9s
```

### Invalidation Conditions
- If `calculate_contract_count(2.0, 0.50, 0.50)` returns > 0 (violating 5% fee reserve).
- If `calculate_contract_count(2.0, 100.0, 0.50, dynamic_contracts=50)` returns > 4.
- If `UserConfigRequest(trade_size_dollars=0.5)` fails to raise `ValidationError`.
- If `tests/test_trade_sizing_risk_guardrails.py` fails any test.
