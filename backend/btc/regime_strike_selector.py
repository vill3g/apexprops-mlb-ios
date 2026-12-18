"""
Regime-Adaptive Strike & Playbook Selector for 15-Minute Crypto Binary Contracts.

Provides quantitative classification for continuous every-interval trading:
1. Dynamic Strike & Delta Strategy: ATM Momentum ($0.56-$0.68) vs Defensive ITM Buffer ($0.60-$0.78).
2. Four Interval Playbooks:
   - TREND_EXPANSION: Directional momentum continuation.
   - LIQUIDITY_FADE: Reversal after range boundary sweep / wick rejection.
   - DELTA_DEFENSE: Capital preservation via existing ITM strike cushion in dead chop.
   - EXHAUSTION_COUNTER: Fade parabolic blow-off into mean reversion.
3. Wick Rejection & Micro-Curvature Detection:
   - Upper/Lower wick absorption ratios (> 45%).
   - 2nd-derivative trajectory curvature (Dome rollover vs Cup curling).
"""

import logging
from typing import Any, Dict, Optional
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)


def evaluate_dynamic_strike_regime(
    df_ind: Any,
    spot: float,
    strike: float,
    sec_elapsed: float,
    asset: str = "BTC"
) -> Dict[str, Any]:
    """
    Evaluates market regime, wick absorption, and micro-curvature to output
    optimal strike strategy and recommended structural Playbook.
    """
    a_up = str(asset or "BTC").upper()
    sec_left = max(0.0, 900.0 - float(sec_elapsed or 0.0))
    spot_f = float(spot or 0.0)
    strike_f = float(strike or 0.0)
    delta_pts = spot_f - strike_f

    # Default fallback response
    default_res: Dict[str, Any] = {
        "volatility_regime": "EQUILIBRIUM_TRANSITION",
        "recommended_strike_strategy": "BALANCED_CONFLUENCE",
        "recommended_playbook": "TREND_EXPANSION",
        "target_corridor": {"min_ask": 0.56, "max_ask": 0.70},
        "wick_rejection": {
            "upper_wick_ratio": 0.0,
            "lower_wick_ratio": 0.0,
            "verdict": "BALANCED_BODY",
            "warning": "None"
        },
        "micro_curvature": {
            "trajectory": "LINEAR",
            "score": 0.0,
            "warning": "None"
        },
        "delta_buffer_status": {
            "spot_minus_strike": round(delta_pts, 2),
            "has_cushion_yes": delta_pts >= (max(0.50, spot_f * 0.0008) if spot_f > 0 else (35.0 if a_up == "BTC" else 1.2)),
            "has_cushion_no": delta_pts <= -(max(0.50, spot_f * 0.0008) if spot_f > 0 else (35.0 if a_up == "BTC" else 1.2)),
        },
        "reason": "Default equilibrium evaluation."
    }

    if df_ind is None or not isinstance(df_ind, pd.DataFrame) or len(df_ind) < 5:
        return default_res

    try:
        last_row = df_ind.iloc[-1]

        # 1. Volatility & Trend Strength Metrics
        # ATR calculation (use 'atr' column if present or compute from high-low)
        if "atr" in df_ind.columns and pd.notna(last_row["atr"]):
            atr_val = float(last_row["atr"])
        elif "atr_14" in df_ind.columns and pd.notna(last_row["atr_14"]):
            atr_val = float(last_row["atr_14"])
        else:
            hl = (df_ind["high"] - df_ind["low"]).tail(14).mean()
            atr_val = float(hl) if pd.notna(hl) and hl > 0 else (spot_f * 0.003)

        # ADX
        adx_val = float(last_row["adx"]) if ("adx" in df_ind.columns and pd.notna(last_row["adx"])) else 20.0

        # Bollinger Band Width: (upper - lower) / middle
        bb_width = 0.02
        if "bb_upper" in df_ind.columns and "bb_lower" in df_ind.columns and "bb_middle" in df_ind.columns:
            b_up = float(last_row["bb_upper"])
            b_low = float(last_row["bb_lower"])
            b_mid = float(last_row["bb_middle"])
            if b_mid > 0:
                bb_width = (b_up - b_low) / b_mid
        elif "bb_pct_b" in df_ind.columns:
            bb_width = 0.02

        # RSI
        rsi_val = float(last_row["rsi"]) if ("rsi" in df_ind.columns and pd.notna(last_row["rsi"])) else 50.0

        # 2. Wick Rejection Metrics (on last 1-2 completed/active candles)
        recent_candles = df_ind.tail(2)
        c_open = float(recent_candles["open"].iloc[-1])
        c_close = float(recent_candles["close"].iloc[-1])
        c_high = float(recent_candles["high"].iloc[-1])
        c_low = float(recent_candles["low"].iloc[-1])
        c_range = max(c_high - c_low, 1e-5)

        upper_wick = max(0.0, c_high - max(c_open, c_close))
        lower_wick = max(0.0, min(c_open, c_close) - c_low)
        upper_wick_ratio = round(upper_wick / c_range, 3)
        lower_wick_ratio = round(lower_wick / c_range, 3)

        wick_verdict = "BALANCED_BODY"
        wick_warning = "None"
        if upper_wick_ratio >= 0.45:
            wick_verdict = "BEARISH_UPPER_WICK_REJECTION"
            wick_warning = f"Heavy selling absorption at high ({upper_wick_ratio*100:.0f}% upper wick). Upward drive rejected."
        elif lower_wick_ratio >= 0.45:
            wick_verdict = "BULLISH_LOWER_WICK_REJECTION"
            wick_warning = f"Heavy buying absorption at low ({lower_wick_ratio*100:.0f}% lower wick). Downward drive rejected."

        # 3. Micro-Curvature (2nd derivative of last 5 bar closes)
        last_closes = df_ind["close"].tail(5).values
        curvature_trend = "LINEAR"
        curv_score = 0.0
        curv_warning = "None"
        if len(last_closes) >= 5:
            # 1st differences (velocity)
            v = np.diff(last_closes)
            # 2nd differences (acceleration / curvature)
            acc = np.diff(v).mean()
            curv_score = round(float(acc), 4)
            # Threshold normalized by ATR
            threshold = (atr_val * 0.03) if atr_val > 0 else 0.5
            if acc < -threshold:
                curvature_trend = "DOME_ROLLOVER_DOWN"
                curv_warning = "Micro-price trajectory is curving downwards (concave dome). Loss of upward velocity."
            elif acc > threshold:
                curvature_trend = "CURL_CUP_UP"
                curv_warning = "Micro-price trajectory is curling upwards (convex cup). Accumulation velocity."

        # 4. Volatility Regime Classification (percentage-of-spot scaled for BTC & ETH)
        min_cushion = max(0.50, spot_f * 0.0008) if spot_f > 0 else (35.0 if a_up == "BTC" else 1.2)
        has_cushion_yes = delta_pts >= min_cushion
        has_cushion_no = delta_pts <= -min_cushion

        if adx_val >= 25.0 and (bb_width >= 0.012 or atr_val > (spot_f * 0.0025)):
            vol_regime = "VOLATILITY_EXPANSION"
            strike_strat = "ATM_MOMENTUM"
            target_corridor = {"min_ask": 0.56, "max_ask": 0.68}
            # Determine playbook
            if wick_verdict == "BEARISH_UPPER_WICK_REJECTION" and delta_pts > 0:
                playbook = "LIQUIDITY_FADE"
            elif wick_verdict == "BULLISH_LOWER_WICK_REJECTION" and delta_pts < 0:
                playbook = "LIQUIDITY_FADE"
            elif rsi_val >= 75 or rsi_val <= 25:
                playbook = "EXHAUSTION_COUNTER"
            else:
                playbook = "TREND_EXPANSION"
        elif adx_val < 20.0 and bb_width < 0.015:
            vol_regime = "VOLATILITY_COMPRESSION"
            strike_strat = "DEFENSIVE_ITM_BUFFER"
            target_corridor = {"min_ask": 0.45, "max_ask": 0.70}
            playbook = "DELTA_DEFENSE"
        else:
            vol_regime = "EQUILIBRIUM_TRANSITION"
            strike_strat = "BALANCED_CONFLUENCE"
            target_corridor = {"min_ask": 0.50, "max_ask": 0.70}
            if wick_verdict != "BALANCED_BODY":
                playbook = "LIQUIDITY_FADE"
            else:
                playbook = "TREND_EXPANSION"

        res = {
            "volatility_regime": vol_regime,
            "recommended_strike_strategy": strike_strat,
            "recommended_playbook": playbook,
            "target_corridor": target_corridor,
            "wick_rejection": {
                "upper_wick_ratio": upper_wick_ratio,
                "lower_wick_ratio": lower_wick_ratio,
                "verdict": wick_verdict,
                "warning": wick_warning
            },
            "micro_curvature": {
                "trajectory": curvature_trend,
                "score": curv_score,
                "warning": curv_warning
            },
            "delta_buffer_status": {
                "spot_minus_strike": round(delta_pts, 2),
                "has_cushion_yes": has_cushion_yes,
                "has_cushion_no": has_cushion_no,
                "min_cushion_pts": min_cushion
            },
            "metrics": {
                "adx": round(adx_val, 1),
                "atr": round(atr_val, 2),
                "bb_width_pct": round(bb_width * 100.0, 3),
                "rsi": round(rsi_val, 1)
            },
            "reason": f"Regime: {vol_regime} ({strike_strat}) | Recommended Playbook: {playbook} | Wick: {wick_verdict} | Curvature: {curvature_trend}"
        }
        return res

    except Exception as e:
        logger.error(f"[RegimeStrikeSelector] Error evaluating dynamic strike regime: {e}")
        return default_res
