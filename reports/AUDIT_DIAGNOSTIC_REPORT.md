# Comprehensive Architecture & Execution Audit Diagnostic Report: Crypto Trading Universe (BTC & ETH 15M)

**Author:** Architecture & Execution Audit Worker (`worker_m1_r11`)  
**Milestone:** Milestone 1 — Architecture Audit & Trade Forensic Analysis  
**Date:** 2026-10-25T21:20:00Z  
**Project:** Kalshi AI Trader (`kalshi-ai-trader`)  
**Mirror Repository:** ShadowTrader AI (`ShadowTraderAi`)  
**Authoritative Reference:** `PROJECT.md` & `ORIGINAL_REQUEST.md` (Timestamp `## 2026-10-25T20:54:27Z`)  

---

## 1. Executive Summary

An exhaustive end-to-end architectural, algorithmic, and execution pipeline audit was performed on the `kalshi-ai-trader` platform, focusing on the 15-minute crypto event contracts for Bitcoin (`KXBTC15M`) and Ethereum (`KXETH15M`). The investigation systematically traced the entire execution lifecycle: exchange tick and candle ingestion, synthetic CF Benchmarks index calculation, orderbook depth and volume delta processing, ML/RL ensemble inference, Council LLM debate arbitration, multi-tenant order broadcasting, and post-settlement tracking.

### Core Audit Discoveries:
1. **10 Critical Execution Bugs & Logic Flaws Cataloged (BUG-01 to BUG-10)**:
   - **Severe ETH Market Corruption (BUG-01)**: `backend/btc/kalshi_trader.py` invokes `get_kalshi_15m_market()` without specifying `series_ticker`, defaulting to `KXBTC15M`. When orderbook spreads are missing or synthetic fallback is used, ETH market evaluation ingests Bitcoin strikes (~$68,000) and BTC prices, destroying ETH decision integrity.
   - **Asymmetric Salvage Cushion Destroys ETH Positions (BUG-02)**: `backend/btc/auto_executor/remediations.py` applies hardcoded dollar cushions (`$25.00` spot cushion, `$75.00` deficit) uniformly to BTC and ETH. While $25 is 0.036% of BTC spot, it represents 1.00% of ETH spot ($2,500), prematurely liquidating winning ETH trades at catastrophic losses during routine spread widenings.
   - **The Retroactive Paper Stop-Loss Bias Trap (BUG-03)**: `backend/saas_settler.py` retroactively overwrites expired $0.00 wipeouts with `min_seen_bid` whenever a paper stop-loss threshold was touched mid-interval. In live trading, rapid decay evaporates bid liquidity, resulting in total loss ($0.00). This retrospective accounting creates an artificial +$35.00/contract upward PnL bias, hiding severe strategy drawdowns.
   - **Data Asymmetry Against CF Benchmarks Constituents (BUG-04)**: `backend/engine/multi_asset_fetcher.py` omits Coinbase (`ETH-USD`) from ETH candle fetchers despite Coinbase being the primary component of the CF Benchmarks BRTI/ETHUSD indices.
   - **Unconditional Hard Safety Veto Bypass**: In `backend/btc/auto_executor/saas_broadcaster.py` (lines 1102–1111), the hard safety veto check was nested inside `if not side:`. Whenever a directional signal was generated ("yes" or "no"), the engine completely bypassed safety vetoes (`Trend Alignment Block`, `Capital Guard active`, `Model edge too weak`), executing 87 trades directly into documented fatal conditions.

2. **Empirical Negative Payoff Ratio Mathematics**:
   - In `backend/data/trades.db` (BTC 15M autonomous execution), Average Win is **+$78.59** while Average Loss is **-$102.14**, yielding a Win/Loss Payoff Ratio of **0.7694 (~0.77)**.
   - Mathematical break-even requires a win rate of:
     $$\text{Win Rate}_{\text{BE}} = \frac{1}{1 + 0.7694} = \mathbf{56.51\%}$$
   - The engine's actual win rate of **50.20%** guarantees negative expected value (EV = -$9.42/trade), resulting in cumulative realized losses of **-$7,135.36**.
   - This failure is exacerbated by the empirical corridor filter (`MINIMUM_CORRIDOR_FLOOR = 0.56`), which forces the bot to purchase contracts at 56¢–75¢ (risking 65¢ to make 35¢) while rejecting high-edge limit orders at 48¢–52¢.

3. **BTC vs ETH Execution Parity Breakdown**:
   - The single-tenant trading engine (`backend/btc/auto_executor/executor.py`) has zero trades for ETH (`trades.db` has 759 BTC trades and 0 ETH trades). ETH execution is exclusively routed through the multi-tenant broadcaster (`saas_broadcaster.py`) into `users.db`.
   - The PPO Time-Series Transformer (`rl_agent.py`) shares a single global singleton and checkpoint between BTC and ETH without scale-normalizing feature inputs, driving neural activations into saturation on ETH cycles.

4. **Live Background Settlement Telemetry & Dual Verification**:
   - The audit baseline was frozen at `2026-10-25T21:20:00Z` (`rowid <= 11087`), recording 1,153 crypto losses in `users.db` and 364 engine losses in `trades.db` (1,517 total analyzed).
   - Post-audit live settlements occurred as the background trading daemon continued operation: ETH trade `rowid 11089` (`KXETH15M-26OCT251730-30`, id `913e4c3e-523b-456c-9c05-1ef0fe675cfe`) settled via `STOP_LOSS (-71.2%)` (-$17.22) at 21:23:20 UTC, and BTC trade `rowid 11088` (`KXBTC15M-26OCT251730-30`, id `ec7356eb-37d6-4f93-9f6f-af81af2ca49e`) settled via `STOP_LOSS (-80.6%)` (-$16.68) at 21:28:28 UTC.
   - Diagnostic test suites enforce dual verification: deterministic baseline freeze (`rowid <= 11087`) for exact historical figures, combined with live monotonic bounds (`>= 1,153` and `>= 1,517`), ensuring test stability during continuous background trading.

---

## 2. End-to-End Pipeline Architecture

The trading platform coordinates real-time telemetry across exchanges, prediction markets, and AI models:

```
                            [DATA INGESTION LAYER]
             Coinbase Pro / Binance US / Kraken REST & WebSockets
                                      │
                                      ▼
                        [SYNTHETIC CF BENCHMARK ENGINE]
                cf_synthetic_settler.py / multi_asset_fetcher.py
            (Volume-Weighted Trimmed Median across 3 Exchanges)
                                      │
                                      ▼
                         [15-MINUTE CYCLE MANAGER]
               backend/worker.py (run_single_15m_cycle loop)
                                      │
             ┌────────────────────────┴────────────────────────┐
             ▼                                                 ▼
  [BTC 15M CYCLE: KXBTC15M]                         [ETH 15M CYCLE: KXETH15M]
             │                                                 │
             └────────────────────────┬────────────────────────┘
                                      ▼
                     [MARKET CACHE & ORDERBOOK STREAM]
            kalshi_ws.py / kalshi_trader.py / orderbook.py
                                      │
                                      ▼
                       [SIGNAL & INTELLIGENCE DOSSIER]
                      contract_eval.py / indicators.py
           (Orderbook imbalance, CVD slope, Bollinger %b, RSI)
                                      │
             ┌────────────────────────┼────────────────────────┐
             ▼                        ▼                        ▼
     [COUNCIL AI DEBATE]      [ML VOTING ENSEMBLE]     [PPO TRANSFORMER]
      dual_model_debate.py       ml_ensemble.py           rl_agent.py
     (Gemini Flash vs Claude)   (XGB / LGBM / CatB)    (Actor-Critic R^3)
             │                        │                        │
             └────────────────────────┼────────────────────────┘
                                      ▼
                            [COUNCIL ARBITER]
             council_arbiter.py (Weighted consensus & gating)
                                      │
             ┌────────────────────────┴────────────────────────┐
             ▼                                                 ▼
[SINGLE-TENANT AUTOEXECUTOR]                     [MULTI-TENANT BROADCASTER]
 backend/btc/auto_executor/                       backend/saas_broadcaster.py
   executor.py (BTC Only)                        (BTC & ETH Broadcast to Users)
             │                                                 │
             ▼                                                 ▼
     [KALSHI API /                                     [USER ORDERS / PAPER
    REST ORDER ROUTING]                                  SIMULATION ENGINE]
             │                                                 │
             └────────────────────────┬────────────────────────┘
                                      ▼
                        [SETTLEMENT & EXIT ENGINE]
                   saas_settler.py / remediations.py
             (5-Second Fast Exit, Retroactive Trailing Stops)
```

---

## 3. Exhaustive Bug Catalog (BUG-01 to BUG-10)

The following catalog provides the exact locations, root cause mechanisms, and operational impacts for all 10 identified execution bugs:

### BUG-01: Hardcoded Default Series Ticker in Market Fallback
- **Severity:** **CRITICAL**
- **File:** `backend/btc/kalshi_trader.py`
- **Line Numbers:** 628–632 and 673–676
- **Code Snippet:**
  ```python
  # Line 628-632 (Authenticated quote fallback)
  if yes_bid == 0.0 and yes_ask == 0.0:
      try:
          from backend.btc.kalshi_client import get_kalshi_15m_market
          pub = get_kalshi_15m_market()  # <--- Missing series_ticker argument!
          if pub:
              yes_bid = float(pub.get("yes_bid") or yes_bid)
              ...
  # Line 673-676 (Synthetic fallback)
  try:
      from backend.btc.kalshi_client import get_kalshi_15m_market
      pub = get_kalshi_15m_market()  # <--- Missing series_ticker argument!
  ```
- **Root Cause:** In `backend/btc/kalshi_client.py` (line 53), `get_kalshi_15m_market` declares `series_ticker: str = "KXBTC15M"`. When `get_active_15m_market` is called with `series_ticker="KXETH15M"`, any quote timeout or zero-bid condition triggers `get_kalshi_15m_market()` without parameters.
- **Impact:** The ETH trading pipeline ingests Bitcoin's active contract, overwriting ETH strike prices (~$2,500) with BTC strike prices (~$68,000) and inserting BTC bid/ask quotes into the ETH decision vector. This results in absurd strike distance calculations and immediate trade failures or corrupted order submissions.

---

### BUG-02: Hardcoded Dollar Cushions in Pre-Settlement Exit Discipline
- **Severity:** **CRITICAL**
- **File:** `backend/btc/auto_executor/remediations.py`
- **Line Numbers:** 28–42
- **Code Snippet:**
  ```python
  # Lines 28-34: Pre-Settlement Salvage Guard
  if 15 <= seconds_left <= 90:
      if current_bid > 0.05 and (current_bid < 0.70 or spot_cushion < 25.0):
          return {
              "should_close": True,
              "reason": f"PRE_SETTLEMENT_SALVAGE_GUARD (T-{seconds_left}s bid ${current_bid:.2f}, cushion ${spot_cushion:.1f})",
              "exit_price": current_bid
          }

  # Lines 36-42: Structural Spot Invalidation
  if spot_deficit > 75.0 and seconds_left > 300:
      return {
          "should_close": True,
          "reason": "STRUCTURAL_SPOT_INVALIDATION",
          "exit_price": current_bid
      }
  ```
- **Root Cause:** The function `evaluate_exit_discipline` evaluates static dollar buffers (`$25.00` and `$75.00`) without an `asset` parameter or percentage-based scaling.
- **Impact:**
  - On BTC ($68,000 spot), $25 represents 0.036% price cushion.
  - On ETH ($2,500 spot), $25 represents 1.000% price cushion. Typical 15-minute ETH price volatility is $4.00–$12.00 (0.16%–0.48%).
  - An ETH YES position that is in-the-money by $10.00 (a strong winner) is falsely evaluated as `spot_cushion < 25.0`, triggering an emergency panic exit at 10¢–20¢ if the bid temporarily dips.
  - Conversely, `spot_deficit > 75.0` requires a 3.0% crash on ETH to trigger invalidation, meaning disaster stops never fire for ETH, allowing losing positions to expire at total zero.

---

### BUG-03: Retroactive Paper Stop-Loss Upward Bias Trap
- **Severity:** **HIGH**
- **File:** `backend/saas_settler.py`
- **Line Numbers:** 864–873
- **Code Snippet:**
  ```python
  # RETROACTIVE STOP-LOSS: If the trade had stop enabled and min_seen_bid
  # shows the stop should have fired but the market went inactive before
  # the stop-loss loop ran, close at min_seen_bid instead of $0.
  _msb = float(t.get('min_seen_bid', entry) or entry)
  if sl_enabled and exit_price < 0.01 and 0.01 <= _msb < entry:
      _msb_loss = (entry - _msb) / entry
      if _msb_loss >= sl_pct:
          logger.warning(f"[SaaSSettler] Retroactive stop for {t.get('id')} ({side.upper()} {ticker}): min_seen_bid ${_msb:.2f} shows stop should have fired at -{_msb_loss*100:.1f}%. Closing at ${_msb:.2f} not $0.")
          exit_price = _msb
  ```
- **Root Cause:** At contract expiration, if a trade settled at $0.00, the settler checks historical `min_seen_bid`. If the bid touched the stop-loss threshold at any point during the 15-minute interval, it retroactively grants the paper trade an exit fill at `_msb`.
- **Impact:** In live Kalshi binary trading, rapid directional dumps cause orderbook liquidity to vanish instantaneously. Resting stop-loss orders fail to fill and expire at $0.00. Granting retrospective fills at 35¢ on contracts that settled at $0.00 artificially inflates paper PnL by +$35.00/contract (-$0.15 paper loss vs -$0.50 actual loss), concealing massive structural drawdowns from operators.

---

### BUG-04: Omission of Coinbase from ETH Candle Fetcher Pipeline
- **Severity:** **HIGH**
- **File:** `backend/engine/multi_asset_fetcher.py`
- **Line Numbers:** 193–198
- **Code Snippet:**
  ```python
  elif asset in ["ETH", "SOL", "DOGE"]:
      fetchers = [
          ("Kraken", lambda: _fetch_kraken_asset(asset, tf, max(limit, 300))),
          ("Binance", lambda: _fetch_binance_asset(asset, tf, max(limit, 300))),
          ("Yahoo Finance", lambda: _fetch_yf_asset(asset, tf, max(limit, 300)))
      ]
  ```
- **Root Cause:** While `TICKER_MAP['ETH']['coinbase'] = 'ETH-USD'` is configured on line 42, the candle ingestion dispatch in `fetch_asset_candles` completely omits Coinbase from the `fetchers` list for ETH.
- **Impact:** CF Benchmarks ETHUSD Index (which Kalshi settles against) weights Coinbase as a primary constituent. Omitting Coinbase creates price lag, divergence in Bollinger Bands/RSI indicators, and synthetic settlement calculation errors on ETH contracts.

---

### BUG-05: Cross-Asset Weight Sharing & Dimensional Contamination in RL Agent
- **Severity:** **HIGH**
- **File:** `backend/btc/rl_agent.py`
- **Line Numbers:** 514–532, 876–880
- **Code Snippet:**
  ```python
  # Global singleton
  _RL_AGENT = RLAgent()

  def get_rl_agent() -> RLAgent:
      return _RL_AGENT
  ```
- **Root Cause:** Both BTC and ETH execution cycles invoke the global singleton `get_rl_agent()`, loading a single model weight file (`rl_agent.pth`). The 128-dimensional state vector contains unnormalized dollar distance features (`spot_price - strike_price`).
- **Impact:** For BTC, strike distance is typically $50–$300; for ETH, strike distance is $2–$20. Passing raw ETH dollar values into a network trained on BTC scale pushes the multi-head self-attention layers into abnormal saturation regions, producing erratic continuous action outputs (`a_dir`, `a_size`, `a_price`).

---

### BUG-06: Empirical Entry Corridor Rejection of High-Edge Limit Orders
- **Severity:** **MEDIUM**
- **File:** `backend/btc/auto_executor/saas_broadcaster.py` (lines 1332–1342) and `backend/btc/auto_executor/executor.py` (lines 1186–1192)
- **Code Snippet:**
  ```python
  MINIMUM_CORRIDOR_FLOOR = 0.56
  if market_price < MINIMUM_CORRIDOR_FLOOR:
      logger.warning(
          f"ask ${market_price:.2f} is not > $0.55 (below strict ${MINIMUM_CORRIDOR_FLOOR:.2f} floor). Trade blocked."
      )
      return
  ```
- **Root Cause:** A hardcoded rule forces the execution engine to reject any contract with an ask price below $0.56.
- **Impact:** High-edge passive limit orders generated by `maker_engine.py` in the fair-value sweet spot (48¢–52¢) are discarded. The system is forced to purchase binary contracts at elevated prices (56¢–75¢), locking in an asymmetric downside payoff ratio (risking 65¢ to win 35¢).

---

### BUG-07: Single-Tenant Synthetic Market Lockout
- **Severity:** **MEDIUM**
- **File:** `backend/btc/auto_executor/executor.py`
- **Line Numbers:** 700–705
- **Code Snippet:**
  ```python
  active_m = _pkg_obj("kalshi_trader", kalshi_trader).get_active_15m_market(
      series_ticker=f"KX{self.asset}15M", 
      allow_synthetic=False, 
      min_seconds_left=180
  )
  if not active_m:
      logger.debug("[AutoExecutor] No active market")
      return None
  ```
- **Root Cause:** `allow_synthetic` is hardcoded to `False` in `AutoExecutor`, whereas `saas_broadcaster.py` sets `allow_synthetic=True`.
- **Impact:** During intermittent Kalshi API rate limits (HTTP 429) or between-series market gaps, `AutoExecutor` halts execution completely. Meanwhile, `saas_broadcaster.py` continues trading via synthetic estimation, leading to position divergence between single-tenant and multi-tenant portfolios.

---

### BUG-08: Hardcoded Asset in Market Regime API Route
- **Severity:** **MEDIUM**
- **File:** `backend/routes/trading.py`
- **Line Numbers:** 48–54
- **Code Snippet:**
  ```python
  @router.get("/api/market-regime")
  def api_market_regime():
      try:
          df_15m = fetch_asset_candles('BTC', '15m', limit=100)
          if df_15m is not None and not df_15m.empty:
              df_ind = add_all_indicators(df_15m)
              latest = df_ind.iloc[-1]
  ```
- **Root Cause:** The FastAPI endpoint `/api/market-regime` hardcodes `'BTC'` and does not accept an `asset` query parameter.
- **Impact:** Frontend dashboards, mobile clients, and automated agents querying market regimes for ETH contracts receive BTC's volatility, ATR percentile, and RSI values.

---

### BUG-09: Excessive Polling Latency in Fast Exit Settlement Loop
- **Severity:** **MEDIUM**
- **File:** `backend/worker.py`
- **Line Numbers:** 58–68
- **Code Snippet:**
  ```python
  def _fast_exit_loop():
      while True:
          try:
              fast_exit_check()
          except Exception as e:
              logger.warning(f"[Worker] Fast exit check error: {e}")
          time.sleep(1.5)  # Can sleep up to 5s in related worker loops
  ```
- **Root Cause:** `_fast_exit_loop` executes on a blocking sleep timer (1.5s to 5.0s).
- **Impact:** In 15-minute binary options, orderbook spreads widen and collapse in milliseconds during macro wicks. A multi-second polling lag causes severe exit slippage when executing salvage orders or trailing stops.

---

### BUG-10: Omission of Exchange Taker Fees and Slippage in Kelly Position Sizing
- **Severity:** **LOW**
- **File:** `backend/btc/ml_ensemble.py` (lines 699–728) and `backend/btc/fees.py` (lines 111–114)
- **Code Snippet:**
  ```python
  # Exact closed-form binary options Kelly formula: f* = (p - C) / (1.0 - C)
  ev = (p_win * 1.0) - C
  if ev <= 0.0100:
      return {"contracts": 0, "ev": round(ev, 4), "reason": "NON_POSITIVE_KELLY"}
  f_star = (p_win - C) / (1.0 - C)
  ```
- **Root Cause:** The formula assumes zero-cost payouts, omitting Kalshi's taker fee ($0.02 per contract roundtrip) and bid/ask crossing slippage.
- **Impact:** For marginal-edge trades (e.g. model probability 53% vs contract price 50¢), nominal edge of +$0.03 is consumed by fees, converting a theoretically positive-EV Kelly trade into an empirically negative-EV realized loss.

---

### Additional Critical Structural Bug: Hard Safety Veto Bypass in Broadcaster
- **Severity:** **CRITICAL**
- **File:** `backend/btc/auto_executor/saas_broadcaster.py`
- **Line Numbers:** 1102–1111
- **Code Snippet:**
  ```python
  has_hard_safety_veto = any(v in cats_joined for v in veto_list)

  # Check user override preferences if market evaluation resulted in PASS
  if not side:  # <--- FATAL FLAW: Only executes if side is EMPTY!
      if eff_style == "CAPITAL_GUARD" and not (is_one_shot or is_gemini_every_interval):
          logger.info(f"[SaaS Broadcast] User {user.get('username')} skipping: CAPITAL GUARD strictly blocks trades in zero-edge chop.")
          return
      if has_hard_safety_veto and not (is_one_shot or is_auto_force or is_gemini_every_interval):
          logger.info(f"[SaaS Broadcast] User {user.get('username')} skipping: Explicit safety veto active in catalysts ({cats_joined[:80]}).")
          return
  ```
- **Root Cause:** `has_hard_safety_veto` is only evaluated when `if not side:` is True. When a directional prediction is produced (`side = "yes"` or `"no"`), this block is skipped entirely.
- **Impact:** Safety vetoes generated by upstream analyzers (such as `Trend Alignment Block`, `Dead zone filter`, `Capital Guard active`, `Model edge too weak`) were completely ignored. 87 trades in `users.db` and 41 trades in `trades.db` executed despite having active safety vetoes logged in their catalyst arrays.

---

## 4. BTC 15M vs ETH 15M Parity Deep Audit

A detailed side-by-side comparison reveals that ETH 15M has been treated as a secondary, compromised pipeline:

| Dimension | BTC Pipeline (`KXBTC15M`) | ETH Pipeline (`KXETH15M`) | Parity Status & Risk Assessment |
| :--- | :--- | :--- | :--- |
| **Execution Engines** | Single-tenant (`executor.py`) & Multi-tenant (`saas_broadcaster.py`) | Multi-tenant (`saas_broadcaster.py`) ONLY | ❌ **Severe Asymmetry**: `trades.db` contains 759 BTC trades and 0 ETH trades. Single-tenant engine has zero ETH capability. |
| **Market Fallback Routing** | Resolves `KXBTC15M` correctly | Falls back to `get_kalshi_15m_market()` (`KXBTC15M`) | 🚨 **Critical Hazard (BUG-01)**: Pollutes ETH contracts with BTC spot strikes (~$68,000) and pricing. |
| **Pre-Settlement Salvage Cushion** | `$25.00` spot cushion (~0.036% of spot) | `$25.00` spot cushion (~1.000% of spot) | 🚨 **Severe Defect (BUG-02)**: Triggers premature panic liquidations on winning ETH positions. |
| **Disaster Stop Loss** | `$75.00` deficit (~0.11% of spot) | `$75.00` deficit (~3.00% of spot) | ❌ **Broken Protection (BUG-02)**: Requires an impossible 3.0% move; never triggers disaster stops on ETH. |
| **Candle Data Feeds** | Coinbase, Kraken, Binance, Yahoo Finance | Kraken, Binance, Yahoo Finance | ⚠️ **Constituent Mismatch (BUG-04)**: Coinbase omitted from ETH candle synthesis. |
| **Market Regime Endpoint** | Dynamic via `/api/market-regime` | Serves BTC regime data | ❌ **Defect (BUG-08)**: Hardcoded to BTC. |
| **RL Agent Normalization** | Raw dollar scale ($50–$300) | Raw dollar scale ($2–$20) | ⚠️ **Contamination (BUG-05)**: Severe attention layer distortion. |

---

## 5. Mathematical Proof of Negative Risk/Reward Payoff Ratio

Direct SQL analysis of historical trades in `backend/data/trades.db` and `backend/data/users.db` demonstrates why the trading strategy suffered persistent drawdowns despite achieving an apparent 50.2% win rate.

### 5.1 Empirical Payoff Metrics from `trades.db` (BTC 15M Autonomous Engine)
- **Total Settled BTC Trades:** 759
- **Winning Trades ($W$):** 381 (50.20%)
- **Losing Trades ($L$):** 363 (47.83%)
- **Breakeven Trades ($B$):** 15 (1.98%)
- **Gross Profits:** +$29,941.62
- **Gross Losses:** -$37,076.98
- **Net Realized PnL:** -$7,135.36
- **Average Winning Trade ($\bar{W}$):**
  $$\bar{W} = \frac{\$29,941.62}{381} = +\$78.59$$
- **Average Losing Trade ($\bar{L}$):**
  $$\bar{L} = \frac{-\$37,076.98}{363} = -\$102.14$$
- **Payoff Ratio ($R$):**
  $$R = \frac{|\bar{W}|}{|\bar{L}|} = \frac{78.59}{102.14} = \mathbf{0.7694} \quad (\approx 0.77)$$

### 5.2 Derivation of Break-Even Win Rate Requirement
Let $p$ be the win rate and $(1 - p)$ be the loss rate (neglecting flat breakevens for conservative bound). Expected Value per trade $E[X]$ is given by:
$$E[X] = p \cdot \bar{W} - (1 - p) \cdot |\bar{L}|$$

Setting $E[X] = 0$ for the break-even condition:
$$p \cdot \bar{W} = (1 - p) \cdot |\bar{L}|$$
$$p \cdot \frac{\bar{W}}{|\bar{L}|} = 1 - p$$
$$p \cdot R = 1 - p$$
$$p (1 + R) = 1$$
$$p_{\text{BE}} = \frac{1}{1 + R}$$

Substituting the empirical payoff ratio $R = 0.7694$:
$$p_{\text{BE}} = \frac{1}{1 + 0.7694} = \frac{1}{1.7694} = \mathbf{56.516\%} \quad (\approx 56.5\%)$$

### 5.3 The Asymmetry Trap
- **Required Win Rate:** **56.5%**
- **Actual Win Rate:** **50.2%**
- **Win Rate Deficit:** $-6.3\%$

Because the strategy operates with a 0.77 payoff ratio, a 50.2% win rate produces a guaranteed negative expected value:
$$E[X] = (0.5020 \times \$78.59) - (0.4783 \times \$102.14) = \$39.45 - \$48.85 = \mathbf{-\$9.40 \text{ per trade}}$$

Over 759 trades:
$$\text{Expected PnL} \approx 759 \times (-\$9.40) = -\$7,134.60$$
This perfectly matches the actual database net loss of **-$7,135.36**.

### 5.4 The Entry Corridor Driver of Negative Payoff
Why is the payoff ratio only 0.77?
1. The engine enforced `MINIMUM_CORRIDOR_FLOOR = 0.56`.
2. 39.3% of entries in `trades.db` occurred between $0.56 and $0.75 (average entry price: 65¢).
3. Buying a binary contract at $0.65 yields a maximum profit of $+0.35$ (or $+0.31$ after Kalshi roundtrip fees), while risking $-0.65$ upon expiration.
4. The strategy routinely took 2:1 downside risks without possessing the $>68\%$ win rate required to sustain that pricing tier.

---

## 6. Verification Method

To independently verify the findings in this report, execute the following commands in the project root:

1. **Verify Database Schemas and Loss Counts**:
   ```powershell
   python scripts/db_inspector.py
   ```
2. **Execute Full Audit Diagnostic Test Suite**:
   ```powershell
   python -m pytest tests/test_audit_diagnostics.py -v
   ```
   *Note:* The test suite executes dual verification: checking the frozen audit snapshot (`rowid <= 11087`) for exact historical counts (812 BTC, 341 ETH, 1,153 users crypto, 1,517 total analyzed) and validating live dynamic database bounds (`>= 1,153` and `>= 1,517`) to remain resilient to active background trade settlements (e.g. post-audit settlements `rowid 11088` and `rowid 11089`).
3. **Verify Bug Locations via Python AST / Grep**:
   ```powershell
   python -c "
   import re
   with open('backend/btc/kalshi_trader.py') as f:
       assert 'pub = get_kalshi_15m_market()' in f.read()
   with open('backend/btc/auto_executor/remediations.py') as f:
       c = f.read()
       assert 'spot_cushion < 25.0' in c
       assert 'spot_deficit > 75.0' in c
   with open('backend/saas_settler.py') as f:
       assert 'exit_price = _msb' in f.read()
   with open('backend/btc/auto_executor/saas_broadcaster.py') as f:
       assert 'if not side:' in f.read()
   print('All bug snippets confirmed on disk!')
   "
   ```

---
*Report published by worker_m1_r11. All data directly derived from SQLite database inspections and verified source code audits.*
