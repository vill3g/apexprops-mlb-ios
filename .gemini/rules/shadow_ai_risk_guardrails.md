---
description: "Shadow AI Risk & Payoff Guardrails: Decoupled Physics Asset Tuning, Dynamic ATR Cushion, Anti-Chop Squeeze Filter, Sniper Micro-Pullback Entry Engine, 1-Hour Macro Trend Confluence Filter, US Market Open Blackout, and Settlement Runner Preservation"
globs: ["backend/btc/shadow_ai_engine.py", "backend/btc/auto_executor/saas_broadcaster.py", "backend/btc/auto_executor/remediations.py", "backend/saas_settler.py"]
---

# Shadow AI Risk & Payoff Guardrails

Mandated by empirical trade audit (84 crypto trades), user approvals (`1= let them run for now`, `2= yes`, `3= yes`), and God-Tier Quantitative Architecture upgrades.

1. **Asset-Specific Calibrated Tuning (Decoupled Physics in `shadow_ai_engine.py`)**:
   - Decoupled physical thresholds replace one-size-fits-all parameters to match asset-specific volatility profiles:
     - **BTC**: Cushion floor `0.09%` (higher noise, avoids false wicks), 15m ROC min `0.12%`, 1h ROC macro hurdle `0.40%`.
     - **ETH**: Cushion floor `0.07%`, 15m ROC min `0.10%`, 1h ROC macro hurdle `0.35%`.
     - **SOL**: Cushion floor `0.05%`, 15m ROC min `0.08%`, 1h ROC macro hurdle `0.30%`.
   - `evaluate_momentum_core` and `evaluate_shadow_ai` dynamically apply these asset-specific clearance and ROC hurdles rather than hardcoded global minimums.

2. **Volatility-Adjusted Dynamic Cushion & Anti-Chop Squeeze Filter (`shadow_ai_engine.py`)**:
   - **Dynamic Cushion Scaling**: 15m Average True Range (ATR over 14 candles) dynamically scales the cushion floor in high-volatility regimes:
     $$\text{effective\_cushion} = \max\left(\text{asset\_base\_cushion},\; 0.35 \times \frac{\text{ATR}_{15\text{m}}}{\text{strike}} \times 100\right)$$
     The cushion widens during volatility expansions to prevent entering when noise/wicks exceed structural clearance, while respecting base floors during calm periods.
   - **Anti-Chop / Volatility Squeeze Filter**: Evaluates 15m candles for severe compression (ADX < 18 or Bollinger Band Width BBW < 0.20%). When compression indicates price is sine-waving across strike without trend conviction, stands down immediately with:
     `Shadow AI Stand Down: Low-volatility chop/compression regime detected (anti-chop filter)`.

3. **The Sniper Micro-Pullback Entry Engine (`shadow_ai_engine.py`)**:
   - Inspects 1m/3m micro range positioning (`micro_pos`, 0.0=bottom, 1.0=top) before entry:
     - **YES direction**: If contract ask is elevated (> $0.58) and micro-candle is extended at the top of its range (`micro_pos >= 0.75`), engine stands down and waits for a micro-pullback (or enforces a $0.58 sniper pricing cap) to prevent buying at the peak of green wicks.
     - **NO direction**: If contract ask is elevated (> $0.58) and micro-candle is extended at the bottom of its range (`micro_pos <= 0.25`), engine stands down and waits for a micro-bounce (or enforces a $0.58 sniper pricing cap) to avoid shorting into extended red wicks.
     - **Peak Wick Protection**: Rejects all contract asks $\ge \$0.62$ (`$0.62–$0.65`) where asymmetric risk/reward is degraded.
     - **Sniper Pricing Corridor**: Favors entries inside `$0.42–$0.58` with confidence bonuses (+2.0%). Absolute floor strictly rejects all asks $< \$0.40$ (including penny contracts $\le \$0.05$). Automatically normalizes ask pricing whether provided in dollars ($0.58) or cents ($58.0). Micro range high/low dynamically encompasses current live spot.

4. **1-Hour Macro Trend Confluence Filter (`shadow_ai_engine.py`)**:
   - Every 15-minute crypto trade (`BTC`, `ETH`, `SOL`) calculates the 1-hour Rate of Change (`roc_1h`).
   - Counter-trend entries against strong macro momentum are strictly prohibited based on asset-specific hurdles:
     - If `roc_1h >= +macro_hurdle` (Bullish Macro: BTC 0.40%, ETH 0.35%, SOL 0.30%): `NO` entries are forbidden (`direction = PASS`).
     - If `roc_1h <= -macro_hurdle` (Bearish Macro: BTC -0.40%, ETH -0.35%, SOL -0.30%): `YES` entries are forbidden (`direction = PASS`).
   - Confluence between 15m delta cushion and 1h macro trend provides empirical win probability edge (+4.0% confidence boost).

5. **US Market Open Blackout Window (`saas_broadcaster.py` & `shadow_ai_engine.py`)**:
   - On weekdays (Monday through Friday), new 15M crypto entries are paused between **09:15:00 AM ET and 09:44:59 AM ET**.
   - Protects against opening bell whipsaws (-$115+ net loss in empirical audit).
   - Broadcaster and Shadow AI stand down cleanly with `PASS` during this window.

6. **Symmetric Payoff Preservation & Settlement Runner (`remediations.py` & `saas_settler.py`)**:
   - Winning Pure AI and Shadow AI trades run toward full settlement profits ($0.92–$1.00).
   - Early harvest triggers that cap profits at +50% ROI ($0.75 floor), minor $0.06 orderbook ratchets, and mid-candle breakeven cuts are disabled for `is_pure_ai` / `is_trade_pure_ai`.
   - Near-parity exit (`AI_HARVEST_MAX_PARITY`) is permitted only at `bid >= $0.92` to capture 84%–96% gains without settlement coin-flip risk.
   - High-water protection triggers only if the contract reached an extreme peak (`max_peak >= $0.90`) and pulls back severely (`pullback >= $0.12`).
   - When stop-loss is turned off (`stop_loss_enabled == 0`), positions run to settlement to ensure symmetric payoff distribution.

7. **Dynamic Empirical Confidence Calibration**:
   - Confidence must never be hardcoded to static values.
   - Dynamically computed from base empirical winrate (~65.0%) modulated by:
     - 1h macro alignment (+4.0%)
     - Delta cushion quality bonus (+3.0% if delta $\ge 1.5\times$ effective cushion)
     - Sniper pricing sweet spot `$0.42–$0.58` (+2.0%)
     - Closed-loop streak history (-4.0% to +3.0%).
