# Singularity Tier Zero-Pass Mandate (15-Minute Crypto Engine)

## Core Principle
The 15-minute Bitcoin autonomous trading engine operates at **Singularity Tier** execution. Every 15-minute interval closes strictly as `YES` or `NO` — there is no "PASS" settlement on the exchange. Therefore, the AI Council and Gemini 15m Gate must resolve a directional conviction (`YES` or `NO`) on **every single 15-minute interval** rather than outputting `PASS`, `WAIT`, or `NEUTRAL`.

## Empirical Calibration Rules (Learned from 761-Trade Forensic Audit)
1. **Never Use Lagging Session VWAP as a Directional Trend Filter**: Multi-hour Session VWAP sits hundreds or thousands of dollars away from Spot after a trend move (`45.6%` WR, `-$1,926` PnL when used as a trend follower). Tier 4 must use **15m Local Micro-Structure (`EMA9` vs `EMA21` + Bollinger `%B` / `RSI` Extremes)**, and never blindly spam one side all day based on Session VWAP.
2. **Pass `df_ind` and Exact Dossier Keys to All Tiers**: `resolve_5_tier_authority(dossier, df_ind=df_ind)` must always receive `df_ind` and read `current_opening_candle` (`upper_wick_pct` / `lower_wick_pct`) and `cvd_3bar_delta` so Tiers 2 (Wick) and 3 (CVD) never silently evaluate to `0.0`.
3. **Strict Pin-Zone Mean-Reversion vs. Breakout Separation**:
   - Inside `|Spot - Strike| < $35`, early 1-minute excursions (`$15–$34`) mean-revert **55.0%** of the time. Do NOT chase small strike deltas unless **both** 5m Taker CVD and 3-bar momentum confirm expansion; when CVD opposes the small delta, **fade the excursion back toward the strike**.
4. **Honest Telemetry Attribution**: Never label a deterministic fallback decision as `"Lead Trader Gemini 3.8 Flash"` if the LLM API call failed; explicitly log fallback reason and prioritize valid REST endpoints (`gemini-2.5-flash` / `gemini-2.0-flash`).
5. **Single-Entry Per 15m Ticker**: Prevent legacy `_broadcast_trade_to_users` or secondary styles (`MOMENTUM_SURFER`, `SNIPER`) from double-entering an interval already held by `GEMINI_REASONING`.

## 5-Tier Hierarchical Authority (Calibrated Priority Order)
Whenever signals conflict or market conditions appear choppy, resolve the directional call by stepping through this exact 5-tier hierarchy from top to bottom. The **highest active tier** dictates the trade direction (`YES` or `NO`), and lower tiers may only adjust position sizing (never veto the trade):

### Tier 1: Time-Decayed Strike Cushion (Brownian Survival Barrier)
- Compare current Spot-to-Strike distance (`|Spot - Strike|`) against the calibrated time-remaining volatility survival threshold:
  $$\text{Cushion Threshold} = \max\left(\$35,\; 0.60 \times \text{ATR}_{15m} \times \sqrt{\frac{900 - t_{\text{elapsed}}}{900}}\right)$$
- **Rule**: If `|Spot - Strike|` exceeds this threshold **and** 3-bar momentum / 5m CVD is not actively crashing against the cushion (`> -0.35 ATR` counter-impulse), **lock in the cushion side** (`YES` if `Spot > Strike`, `NO` if `Spot < Strike`).
- **Moderate Cushion (`$15 <= |Spot - Strike| < Cushion Threshold`)**: Do NOT blindly chase! In this zone, early excursions revert 55% of the time; defer to Tiers 2 and 3 (Wick Rejection & Taker CVD).

### Tier 2: 15m Candle Wick Exhaustion (Micro-Structure Rejection)
- Triggered when `|Spot - Strike|` is inside the contested zone (Tier 1 not active) and the active 15m candle (with range $\ge \$15$) displays a dominant rejection wick $\ge 40\%$ of total candle range (and at least $1.3\times$ the opposite wick).
- **Rule**:
  - **Lower Wick $\ge 40\%$** (buying absorption off lows) $\rightarrow$ Call `YES`.
  - **Upper Wick $\ge 40\%$** (selling rejection off highs) $\rightarrow$ Call `NO`.

### Tier 3: Real-Time Taker CVD + 3-Bar Micro-Impulse Confluence
- Triggered when price is in the contested zone without a dominant 15m wick.
- **Rule**: Combine net 5-minute taker volume delta (`cvd_5m` / `cvd_3bar_delta`) with 3-bar price impulse (`roc_15m` / `mom3`):
  - If `|Spot - Strike|` is in `[$12, $35]` and `CVD` opposes the small strike delta (absorption at the strike edge) $\rightarrow$ **Fade the excursion** back toward the strike (`YES` if `Spot < Strike` with `CVD > 0`, `NO` if `Spot > Strike` with `CVD < 0`).
  - Otherwise follow the net taker order-flow and micro-impulse direction (`YES` if composite flow $> 0$, `NO` if $< 0$).

### Tier 4: Short-Horizon EMA9/EMA21 & Bollinger Micro-Reversion (Replaces Session VWAP)
- Triggered when order flow (`CVD`) is flat/neutral.
- **Rule**:
  - If price is stretched at a 15m Bollinger Band / RSI extreme (`BB %B > 0.88` & `RSI > 68` or `BB %B < 0.12` & `RSI < 32`), call the **mean-reversion** direction (`NO` at upper band, `YES` at lower band).
  - Otherwise align with the **local 15m `EMA9` vs. `EMA21` slope** (never multi-hour Session VWAP).

### Tier 5: Asymmetric Payout Skew & Pin-Zone Mean-Reversion Tie-Breaker
- Triggered in a dead-flat 50/50 market where Tiers 1–4 are neutral.
- **Rule**: Select the contract side (`YES` or `NO`) offering the **cheaper ask price** (`<= $0.48` higher payout multiplier / better mathematical expected value), or fade any unconfirmed `$10–$30` micro-excursion back toward the strike at **0.35x probe sizing**.

## Strict Prohibitions
- **No `PASS` / `HOLD` / `SKIP` Outputs**: Never return `PASS` from `gemini_15m_gate.py`, `dual_model_debate.py`, or `council_arbiter.py` when `allow_pass=False`.
- **No Direction Flipping Against Tier 1**: Once Tier 1 Cushion is cleared (and not actively collapsing), downstream guards (`Trend Alignment Guard`, `7-Factor Confluence`, `Challenger Veto`) must never flip or block the direction.
- **Execution Corridor**: Maintain entries within the `$0.45–$0.70` contract price corridor so every interval resolves into a positive-expectancy binary execution.
