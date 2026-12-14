# Project: Comprehensive Crypto Universe Audit, Remediation & Institutional Grading

## Architecture
Institutional crypto algorithmic trading and execution architecture across BTC and ETH 15-minute binary contracts:
1. **Market Data & Ingestion Layer**:
   - Spot Price Streams: Kraken, Coinbase, Binance via WebSockets and REST fallbacks (`backend/btc/spot_streamer.py`, `backend/engine/multi_asset_fetcher.py`).
   - Kalshi Market & Orderbook Telemetry: `kalshi_ws.py`, `kalshi_market_cache.py`, `kalshi_client.py`.
   - Microstructure & Greeks: `microstructure_engine.py`, `intelligence_enhancer.py`.
2. **Signal Generation & Council Arbiter Layer**:
   - Directional Analysis: 7-Factor Directional Confluence (`saas_broadcaster.py`), 5-Tier Authority Gate (`gemini_15m_gate.py`).
   - Dual-Engine Council: Lead Tactical Trader vs Risk Challenger (`council_arbiter.py`).
   - Mathematical Safety Guards: Spot-Above-Strike, Oversold Shorting Ban, Bearish CVD Absorption, Cushion Boundaries.
3. **Execution & Order Routing Layer**:
   - Order Execution & Sizing: `saas_broadcaster.py`, `kalshi_trader.py`, `kelly_scaler.py`.
   - Strike Selection: Nearest At-The-Money (ATM) strike selector.
   - Slippage & Fee Protection: `fees.py`, `executor.py`.
4. **Position Lifecycle, Risk & Settlement Layer**:
   - Exit Management: `saas_settler.py`, `stop_manager.py`, `remediations.py` (Take-Profit, Dynamic Profit Ratchet, Breakeven Lock, Stop-Loss).
   - Risk Governance: `portfolio_governor.py`, `risk_manager.py`.
   - Synthetic & Official Settlement: `cf_synthetic_settler.py`, `saas_settler.py`.
5. **REST API & Telemetry Layer**:
   - `backend/routes/engine.py`, `backend/btc/gemini_panel.py`.
6. **Institutional Evaluation Layer**:
   - 7 Institutional Dimensions: Code Quality, Architecture, Strategy Calibration, Vision Engine, Risk Management, Execution Latency, Data Persistence.

---

## Feature Inventory
| # | Feature / Remediation Item | Description | Milestone | Source |
|---|----------------------------|-------------|-----------|--------|
| 1 | Restore Missing `SpikeDipScalper` Source | Recreate `backend/btc/strategies/spike_dip_scalper.py` from verified bytecode | M1 | Survey Explorer 3 |
| 2 | Root `pytest.ini` Setup | Add `pytest.ini` with `pythonpath = .` for seamless test execution | M1 | Survey Explorer 3 |
| 3 | Fix Confluence NameError (`cats`) | Fix `saas_broadcaster.py:2671` undefined `cats` breaking 7-Factor Confluence | M1 | Survey Explorer 3 |
| 4 | Fix Engine MTime Cache Collision | Fix `engine.py:277` float mtime collision serving stale decision reads | M1 | Survey Explorer 3 |
| 5 | Fix Bearish Trend Guard Chained Comparison | Fix `council_arbiter.py:646` `(0 < arb_e9 < arb_e21)` logic flaw | M1 | Survey Explorer 3 |
| 6 | Fix Gemini Panel Backwards Compatibility | Add `_load = _load_calls_from_db` and asset filtering in JSON fallback | M1 | Survey Explorer 3 |
| 7 | Restore AI Dynamic Exits & TP/SL | Fix `saas_settler.py:1336` and `remediations.py:355` exit suppression | M2 | Survey Explorer 1 & 2 |
| 8 | Fix Partial Exit Position Wiping | Fix `stop_manager.py:88, 112` wiping remaining position on partial fill | M2 | Survey Explorer 2 |
| 9 | Fix Inverted NO Contract P&L in Optimizer | Fix `tpsl_optimizer.py:65-71` inverted gain/loss on NO contracts | M2 | Survey Explorer 2 |
| 10 | Fix Live Retroactive Stop-Loss Fictitious Fills | Restrict retroactive stop-loss in `saas_settler.py:1051` to PAPER mode only | M2 | Survey Explorer 2 |
| 11 | Eliminate Settler Spin-Lock Churn | Resolve 1.5s spin-lock churn between `fast_exit_check` and `_settle_saas_trades_pass` | M2 | Survey Explorer 2 |
| 12 | Fix Coinbase 4h Granularity HTTP 400 | Remove invalid 14400 granularity in `multi_asset_fetcher.py:166` | M3 | Survey Explorer 1 |
| 13 | Fix Catastrophic $0.50 Ticker Default | Replace $0.50 default in `multi_asset_fetcher.py:372` with last cached price | M3 | Survey Explorer 1 |
| 14 | Thread-Safe WebSocket Queue Scheduling | Use `_loop.call_soon_threadsafe` in `kalshi_ws.py:134` | M3 | Survey Explorer 1 |
| 15 | Prune Expired Kalshi WS Subscriptions | Evict expired 15m tickers from `_subscribed_tickers` in `kalshi_ws.py:121` | M3 | Survey Explorer 1 |
| 16 | KalshiMarketCache Integer Cents Support | Parse `"price"`, `"yes_bid"`, `"yes_ask"`, `"volume"` in `kalshi_market_cache.py` | M3 | Survey Explorer 1 |
| 17 | Fix Settlement TWAP Window Pollution | Enforce strict `[T - 60s, T]` window in `cf_synthetic_settler.py:241` | M3 | Survey Explorer 1 |
| 18 | ATM Strike Selection | Sort candidate strikes by distance to spot in `kalshi_client.py` and `kalshi_trader.py` | M3 | Survey Explorer 1 |
| 19 | Council Arbiter Latency Refactor | Enforce parallel execution ceiling (<12s) and safe shutdown in `council_arbiter.py` | M3 | Survey Explorer 1 & 3 |
| 20 | Inverted Circuit Breaker Fix | Fix `portfolio_governor.py:168` `max()` -> `min()` risk budget capping | M4 | Survey Explorer 2 |
| 21 | Multi-Asset Threshold Calibration | Fix `remediations.py:15, 23` parameter shadowing on ETH/SOL thresholds | M4 | Survey Explorer 2 |
| 22 | Slippage Buffer Unit Mismatch Fix | Fix `executor.py:1445` integer cents vs float dollar unit mismatch | M4 | Survey Explorer 2 |
| 23 | Timezone Matching & Kelly Scaling Fix | Fix `risk_manager.py:51` UTC matching and clean Kelly duplication | M4 | Survey Explorer 2 |
| 24 | Connect Spot Streamer to Latency Sniper | Wire `spot_streamer.py` ticks into `LatencyArbitrageSniper.record_spot_tick` | M4 | Survey Explorer 1 |
| 25 | Comprehensive Regression & Unit Test Suite | Verify all unit & integration test suites in `tests/` pass with 0 failures | M5 | Acceptance Criteria |
| 26 | Institutional Evaluation Report & Scorecard | Generate publication-grade `app_grade_report.md` across 7 dimensions | M6 | Acceptance Criteria |

---

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Core Syntax, Test Infra & Cache Integrity | `spike_dip_scalper.py`, `pytest.ini`, `saas_broadcaster.py`, `engine.py`, `council_arbiter.py`, `gemini_panel.py` | None | DONE |
| M2 | Execution Engine, Settlement & TP/SL Restoration | `saas_settler.py`, `remediations.py`, `stop_manager.py`, `tpsl_optimizer.py` | M1 | DONE |
| M3 | Market Data Ingestion, WebSockets, TWAP & Strike Selection | `multi_asset_fetcher.py`, `kalshi_ws.py`, `kalshi_market_cache.py`, `cf_synthetic_settler.py`, `kalshi_client.py`, `kalshi_trader.py`, `council_arbiter.py` | M1 | DONE |
| M4 | Risk Controls, Sizing Calibration & Latency Wiring | `portfolio_governor.py`, `remediations.py`, `executor.py`, `risk_manager.py`, `spot_streamer.py`, `latency_arbitrage.py` | M2, M3 | DONE |
| M5 | Comprehensive Test Suite Verification & Zero Regression | Full `pytest tests/` test suite execution, regression test authoring | M1, M2, M3, M4 | IN_PROGRESS |
| M6 | Institutional Evaluation & Grading Deliverable | Detailed `app_grade_report.md` generation across all 7 dimensions | M5 | PLANNED |

---

## Code Layout
- `backend/btc/strategies/spike_dip_scalper.py`: 15M volatility spike & dip scalper strategy.
- `backend/btc/auto_executor/saas_broadcaster.py`: Signal broadcasting, 7-Factor Confluence, trade execution.
- `backend/btc/auto_executor/stop_manager.py`: Stop-loss, take-profit, partial position exits.
- `backend/btc/auto_executor/remediations.py`: Dynamic exit rules, multi-asset volatility thresholds.
- `backend/saas_settler.py`: Trade settlement, lifecycle tracking, exit loops.
- `backend/btc/tpsl_optimizer.py`: Take-profit and stop-loss optimization metrics.
- `backend/engine/multi_asset_fetcher.py`: Coinbase, Kraken, Binance spot & candle fetcher.
- `backend/btc/kalshi_ws.py`: Kalshi WebSocket streaming client.
- `backend/engine/kalshi_market_cache.py`: Kalshi orderbook and ticker cache.
- `backend/btc/cf_synthetic_settler.py`: CF Benchmarks RTI TWAP settlement engine.
- `backend/btc/kalshi_client.py` & `kalshi_trader.py`: Market strike lookup and order placement.
- `backend/btc/council_arbiter.py`: Dual-Engine Council and mathematical veto guards.
- `backend/portfolio_governor.py`: Global exposure and daily loss circuit breakers.
- `backend/routes/engine.py`: Core REST router.
- `app_grade_report.md`: Final institutional evaluation report and scorecard.
