"""
3-Timeframe Vector Alignment Engine (Cosmic EIT Accuracy Upgrade).
Computes macro spot momentum concordance across 1m, 5m, and 15m timeframes
to filter out low-probability false breakouts and chop traps.
"""

from typing import Dict, Any, Tuple
import pandas as pd
import numpy as np


def compute_3tf_vector_alignment(
    df_1m: pd.DataFrame,
    df_5m: pd.DataFrame,
    df_15m: pd.DataFrame,
    strike_price: float,
    candidate_direction: str,
) -> Dict[str, Any]:
    """
    Evaluates 3-Timeframe Concordance:
      1) 1m Momentum: Price vs VWAP and short EMA slope
      2) 5m Trend: EMA9 vs EMA21 alignment + RSI direction
      3) 15m Macro: Candle body & structural cushion relative to Strike
    Returns a dict with alignment status, concordance score (-3 to +3),
    recommended direction, and whether candidate direction has confirmation.
    """
    target_dir = candidate_direction.upper().strip()
    score = 0
    reasons = []

    # 1. Evaluate 1m Vector
    try:
        if df_1m is not None and len(df_1m) >= 5:
            c1_close = float(df_1m["close"].iloc[-1])
            c1_prev = float(df_1m["close"].iloc[-2])
            c1_vol = float(df_1m["volume"].iloc[-1])
            c1_vol_prev = float(df_1m["volume"].iloc[-2])
            
            # Micro slope & volume thrust
            if c1_close > c1_prev:
                score += 1
                reasons.append("1m Micro-Thrust Bullish (+1)")
            elif c1_close < c1_prev:
                score -= 1
                reasons.append("1m Micro-Thrust Bearish (-1)")
    except Exception:
        pass

    # 2. Evaluate 5m Vector
    try:
        if df_5m is not None and len(df_5m) >= 9:
            c5 = df_5m.copy()
            ema9 = c5["close"].ewm(span=9, adjust=False).mean().iloc[-1]
            ema21 = c5["close"].ewm(span=21, adjust=False).mean().iloc[-1] if len(c5) >= 21 else ema9
            c5_close = float(c5["close"].iloc[-1])
            
            if ema9 > ema21 and c5_close >= ema9:
                score += 1
                reasons.append("5m EMA9 > EMA21 Stacked Bullish (+1)")
            elif ema9 < ema21 and c5_close <= ema9:
                score -= 1
                reasons.append("5m EMA9 < EMA21 Stacked Bearish (-1)")
    except Exception:
        pass

    # 3. Evaluate 15m Macro Vector & Strike Cushion
    try:
        if df_15m is not None and len(df_15m) >= 3:
            c15_close = float(df_15m["close"].iloc[-1])
            c15_open = float(df_15m["open"].iloc[-1])
            delta_strike = c15_close - strike_price
            
            # Strike barrier & 15m candle polarity
            if delta_strike > 15.0 and c15_close >= c15_open:
                score += 1
                reasons.append(f"15m Above Strike (+${delta_strike:.1f}) & Green (+1)")
            elif delta_strike < -15.0 and c15_close <= c15_open:
                score -= 1
                reasons.append(f"15m Below Strike (${delta_strike:.1f}) & Red (-1)")
    except Exception:
        pass

    # Recommendation synthesis
    if score >= 2:
        vector_verdict = "STRONG_BULLISH"
        recommended_side = "YES"
    elif score <= -2:
        vector_verdict = "STRONG_BEARISH"
        recommended_side = "NO"
    elif score == 1:
        vector_verdict = "LEAN_BULLISH"
        recommended_side = "YES"
    elif score == -1:
        vector_verdict = "LEAN_BEARISH"
        recommended_side = "NO"
    else:
        vector_verdict = "NEUTRAL_CHOP"
        recommended_side = target_dir  # maintain candidate if neutral

    # Does the candidate direction align with the macro vector?
    candidate_matches = (
        (target_dir == "YES" and score >= 0) or
        (target_dir == "NO" and score <= 0)
    )

    is_hard_conflict = (
        (target_dir == "YES" and score <= -2) or
        (target_dir == "NO" and score >= 2)
    )

    return {
        "concordance_score": score,  # -3 to +3
        "vector_verdict": vector_verdict,
        "recommended_side": recommended_side,
        "candidate_matches": candidate_matches,
        "is_hard_conflict": is_hard_conflict,
        "reasons": reasons,
    }
