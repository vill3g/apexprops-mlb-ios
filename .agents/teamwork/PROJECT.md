# Project: Autonomous BTC 15M Trading Pipeline Optimization & Verification

## Architecture
- **Autonomous Interval Execution & Settlement Engine (`backend/worker.py`, `backend/saas_settler.py`, `backend/btc/cf_synthetic_settler.py`)**:
  - Decoupled asynchronous settlement worker ensuring interval rollover loop never blocks on Kalshi API network latency or 429 retries.
  - Sub-5-second contract settlement post-expiration (:00s) powered by CF Benchmarks 60-second TWAP synthetic index resolution.
  - Startup reconciliation for `order_intents` table recovering orphaned `'sending'` claims on process crash/restart.
  - 100% zero-pass guarantee in Every-Interval Trading (EIT) mode, bypassing non-AUTO style gates, entry rules, and paper price ceilings.
- **Gemini Intelligence Dossier & Telemetry Engine (`backend/btc/gemini_15m_gate.py`, `backend/btc/indicators.py`, `backend/btc/analyzer/confluence.py`, `backend/engine/microstructure_engine.py`)**:
  - Elimination of runtime `NameError` (`c_ema9`, `c_ema21`) and zero-VWAP distortion in prompt construction.
  - Ingestion of multi-timeframe ROC (1m, 5m, 15m) alongside RSI, Bollinger Bands, and ATR percentiles.
  - Direct integration of 7-factor `compute_directional_confluence_score()` and deep `MicrostructureEngine` orderbook wall / institutional pressure metrics.
  - Guaranteed non-null fallback payloads and 195-second cache validity matching T+35s prefetch to T+65s execution.
- **Trade Sizing & Risk Guardrails (`backend/btc/auto_executor/sizing.py`, `saas_broadcaster.py`, `executor.py`, `trade_store.py`)**:
  - Unified mathematical sizing function `calculate_contract_count()` strictly adhering to $2.00 / configured limits with taker fee headroom.
  - Elimination of continuous RL `dynamic_contracts` overrides and forced 1-contract minimums.
  - Standardized $2.00 defaults across database schemas, config, and Pydantic validation.
  - End-to-end SQLite and JSON persistence populating `ml_reasoning`, `catalysts`, and `entry_price`.

---

## Feature Inventory
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| 1 | Asynchronous Settlement Loop | Decouple `settle_saas_trades()` into dedicated background worker so network latency/429s never block interval rollovers | M1 | Survey R1 |
| 2 | Sub-5s Settlement via TWAP | Integrate `cf_synthetic_settler.py` 60s TWAP benchmark into `saas_settler.py` for immediate settlement within 5s of expiration | M1 | Survey R1 |
| 3 | Order Intent Crash Recovery | Implement startup reconciliation in `order_intents.py` to clear/recover orphaned `'sending'` states on worker restart | M1 | Survey R1 |
| 4 | EIT Zero-Pass Guarantee | Bypass suppression in `MOMENTUM_SURFER`/`PREDICTION` styles, `check_entry_rules()`, and paper sub-45¢ limit; align arbiter string | M1 | Survey R1 |
| 5 | Fix `NameError` & VWAP Bug | Define `c_ema9`/`c_ema21` in `gemini_15m_gate.py`; fix zero-VWAP calculation delta in prompt generator | M2 | Survey R2 |
| 6 | Multi-Timeframe ROC Telemetry | Compute `roc_1m`, `roc_5m`, `roc_15m` in `indicators.py` and deliver in Gemini prompt dossier | M2 | Survey R2 |
| 7 | Confluence & Microstructure Wiring | Wire 7-factor `compute_directional_confluence_score` and `MicrostructureEngine` L2 depth skew/walls into `_build_intelligence_dossier` | M2 | Survey R2 |
| 8 | Guaranteed Non-Null Telemetry | Ensure Kalshi L2 depth fallback produces complete non-null dicts; align cache TTL to 195s for all fallback models | M2 | Survey R2 |
| 9 | Unified Sizing Function | Implement shared `calculate_contract_count()` enforcing $2.00 hard cap, taker fee inclusion, eliminating RL/1-contract bypasses | M3 | Survey R3 |
| 10 | Schema Defaults & Range Validation | Standardize $2.00 default in SQLite table schema, models, config; add Pydantic range validation | M3 | Survey R3 |
| 11 | Complete Trade Record Persistence | Explicitly set `ml_reasoning` in `saas_broadcaster.py` so SQLite column is never NULL; add dedicated columns in `TradeDB` | M3 | Survey R3 |
| 12 | Opaque-Box E2E Test Suite | Build comprehensive 4-tier test suite covering interval execution, 5s settlement, EIT trades, telemetry, and sizing | M4 / E2E | Top-Level |
| 13 | Adversarial Coverage & Integrity Audit | Stress-test edge conditions (zero-latency, balance boundaries, crash recovery) and run binary forensic integrity audit | M4 / E2E | Final Milestone |

---

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Autonomous Interval Execution & Zero-Pass Guarantee | Features 1, 2, 3, 4 (R1): Async settlement, 5s TWAP settlement, order intent recovery, EIT bypass | Survey complete | IN_PROGRESS |
| M2 | Gemini Intelligence Dossier & Telemetry Optimization | Features 5, 6, 7, 8 (R2): `NameError` fix, multi-timeframe ROC, confluence & microstructure wiring, non-null payload | M1 interface | PLANNED |
| M3 | Trade Sizing & Strict Risk Guardrails | Features 9, 10, 11 (R3): Unified sizing math, $2.00 schema defaults, complete `ml_reasoning` persistence | M1, M2 | PLANNED |
| M4 | Final Acceptance: E2E Suite, Adversarial Hardening & Audit | Features 12, 13: 100% test pass on Tiers 1-4, Tier 5 adversarial tests, forensic integrity audit | M1, M2, M3 | PLANNED |

---

## Interface Contracts

### Sizing Contract (`backend/btc/auto_executor/sizing.py`)
- `calculate_contract_count(trade_size_dollars: float, limit_price: float, avail_balance: float) -> tuple[int, float]`:
  - Input:
    - `trade_size_dollars`: user configured target trade size (default $2.00).
    - `limit_price`: Kalshi binary order limit price in [0.01, 0.99].
    - `avail_balance`: current account balance (LIVE or PAPER).
  - Output:
    - `contracts`: int $\ge 0$. Must satisfy: `contracts * max_cost + fee <= min(trade_size_dollars, avail_balance * 0.95)`.
    - `worst_case_cost`: float. Total cost including taker fee and slippage buffer ($+0.04). Returns `(0, 0.0)` if unaffordable.

### Order Intent Recovery Contract (`backend/database/order_intents.py`)
- `reconcile_stale_sending_intents(max_age_seconds: int = 60) -> int`:
  - Scans `order_intents` where `state = 'sending'` and `updated_at < (now - max_age_seconds)`.
  - Reconciles with broker/trade store: if unsubmitted, transitions to `'abandoned'` or releases claim so user is not locked out.

### Telemetry Dossier Contract (`backend/btc/gemini_15m_gate.py`)
- `_build_intelligence_dossier(...) -> dict`:
  - Must return complete non-null dictionary containing:
    - `indicators`: including `roc_1m`, `roc_5m`, `roc_15m`, `rsi`, `bb_pct_b`, `bb_squeeze`, `vwap`, `atr_percentile`.
    - `directional_confluence`: 7-factor institutional score from `confluence.py` [-100, +100].
    - `microstructure_metrics`: depth imbalance, institutional pressure, and wall detection from `MicrostructureEngine`.
    - `kalshi_microstructure_l2_oi_twap`: guaranteed non-null book metrics.

---

## Code Layout
- Execution & Settlement:
  - `backend/worker.py`: Worker daemon loops.
  - `backend/saas_settler.py`: Trade settlement engine.
  - `backend/btc/cf_synthetic_settler.py`: CF Benchmarks TWAP resolution.
  - `backend/database/order_intents.py`: Order intent claims and startup reconciler.
- Intelligence & Dossier:
  - `backend/btc/gemini_15m_gate.py`: Gemini prompt builder and decision engine.
  - `backend/btc/indicators.py`: Technical indicators (ROC 1m/5m/15m, RSI, Bollinger Bands).
  - `backend/btc/analyzer/confluence.py`: 7-factor directional confluence scorer.
  - `backend/engine/microstructure_engine.py`: L2 orderbook wall & pressure analyzer.
  - `backend/btc/council_arbiter.py`: Council decision arbiter.
- Sizing & Persistence:
  - `backend/btc/auto_executor/sizing.py`: Unified mathematical sizing.
  - `backend/btc/auto_executor/saas_broadcaster.py`: Multi-tenant execution.
  - `backend/btc/auto_executor/executor.py`: Single-tenant rollover engine.
  - `backend/database/trade_store.py`: SQLite `trades` persistence (`TradeStore`).
  - `backend/btc/trade_db.py`: SQLite `trades` persistence (`TradeDB`).
- Testing:
  - `tests/test_interval_execution_settlement.py`: M1 verification.
  - `tests/test_gemini_telemetry_dossier.py`: M2 verification.
  - `tests/test_trade_sizing_guardrails.py`: M3 verification.
  - `tests/test_autonomous_pipeline_e2e.py`: M4 E2E verification.
