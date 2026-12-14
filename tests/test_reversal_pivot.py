import pytest
import pandas as pd
import numpy as np
import time
from backend.btc.shadow_ai_engine import (
    extract_p15_levels,
    evaluate_p15_chop_strategy,
    resolve_shadow_ai_eit,
)


def create_mock_15m_df(
    p15_high: float = 95200.0,
    p15_low: float = 94800.0,
    curr_close: float = 95000.0,
    rvol: float = 1.0,
    rsi_val: float = 50.0,
    bb_b: float = 0.50,
    cvd_val: float = 0.0,
    num_bars: int = 30,
) -> pd.DataFrame:
    now = int(time.time())
    times = [now - (num_bars - i) * 900 for i in range(num_bars)]
    volumes = [100.0] * num_bars
    volumes[-1] = 100.0 * rvol
    
    highs = [curr_close + 50.0] * num_bars
    lows = [curr_close - 50.0] * num_bars
    closes = [curr_close] * num_bars
    opens = [curr_close] * num_bars
    
    highs[-2] = p15_high
    lows[-2] = p15_low
    closes[-2] = (p15_high + p15_low) / 2.0
    opens[-2] = (p15_high + p15_low) / 2.0
    
    highs[-1] = max(curr_close, p15_high * 0.9995)
    lows[-1] = min(curr_close, p15_low * 1.0005)
    closes[-1] = curr_close
    opens[-1] = closes[-2]
    
    df = pd.DataFrame({
        "time": times,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
        "rsi": [rsi_val] * num_bars,
        "bb_percent_b": [bb_b] * num_bars,
        "cvd": [cvd_val] * num_bars,
        "cvd_value": [cvd_val] * num_bars,
    })
    return df


def test_p15_chop_low_volume_exhaustion_bounces_yes():
    """Verify low volume exhaustion at P15L support with oversold RSI (<= 32) bounces to YES despite macro bear."""
    df = create_mock_15m_df(
        p15_high=95200.0,
        p15_low=94800.0,
        curr_close=94810.0,
        rvol=0.70,
        rsi_val=28.0,
    )
    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=94810.0,
        strike=95000.0,
        sec_elapsed=400.0,
        df_ind=df,
        yes_ask=0.42,
        no_ask=0.60,
        shadow_decision={"roc_1h": -0.35, "roc_15m": -0.01, "rsi": 28.0, "rsi_15m": 28.0},
    )
    assert res["decision"] == "APPROVE"
    assert res["direction"] == "YES"
    assert res["confidence"] >= 72.0
    assert "P15L Low-Volume Bounce" in res["reason"]


def test_resolve_shadow_ai_eit_reversal_pivot_extreme_oversold():
    """Extreme oversold RSI < 32 & BB %b < 0.15 with buyer absorption flips NO -> YES."""
    # Spot 95,995 vs strike 96,000 (delta -5.0, delta_pct -0.005%)
    df = create_mock_15m_df(
        p15_high=96500.0,
        p15_low=95500.0,
        curr_close=95995.0,
        rvol=1.1,
        rsi_val=26.4,
        bb_b=0.03,
        cvd_val=500.0,
    )
    # Add candle wicks: long lower wick
    df.loc[df.index[-1], "low"] = 95950.0
    df.loc[df.index[-1], "open"] = 95998.0
    df.loc[df.index[-1], "high"] = 96002.0

    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=95995.0,
        strike=96000.0,
        sec_elapsed=450.0,
        df_ind=df,
        yes_ask=0.42,
        no_ask=0.60,
        shadow_decision={
            "rsi": 26.4,
            "rsi_15m": 26.4,
            "bb_percent_b": 0.03,
            "lower_wick_ratio": 0.45,
            "roc_15m": -0.01,
            "roc_1h": -0.15,
            "cvd": 500.0,
            "cvd_value": 500.0,
        },
    )
    assert res["decision"] == "APPROVE"
    assert res["direction"] == "YES", f"Expected Active Reversal Pivot to YES, got {res['direction']} ({res.get('reason')})"
    assert res["confidence"] >= 72.0
    assert "Active Reversal Pivot" in res.get("reason", "") or "P15" in res.get("reason", "")


def test_resolve_shadow_ai_eit_reversal_pivot_sol_cvd_accumulation():
    """Strong institutional CVD accumulation on SOL (+12,000) flips NO -> YES despite bearish macro."""
    # Spot 138.48 vs strike 138.50 (delta -0.02, delta_pct -0.014%)
    df = create_mock_15m_df(
        p15_high=142.0,
        p15_low=135.0,
        curr_close=138.48,
        rvol=1.1,
        rsi_val=38.0,
        bb_b=0.30,
        cvd_val=12500.0,
    )
    res = resolve_shadow_ai_eit(
        asset="SOL",
        spot=138.48,
        strike=138.50,
        sec_elapsed=450.0,
        df_ind=df,
        yes_ask=0.45,
        no_ask=0.57,
        shadow_decision={
            "rsi": 38.0,
            "bb_percent_b": 0.30,
            "lower_wick_ratio": 0.38,
            "roc_15m": -0.01,
            "roc_1h": -0.30,  # Bearish macro would force NO, but CVD accumulation inverts to YES!
            "cvd": 12500.0,
            "cvd_value": 12500.0,
        },
    )
    assert res["decision"] == "APPROVE"
    assert res["direction"] == "YES", f"Expected CVD accumulation pivot to YES, got {res['direction']} ({res.get('reason')})"
    assert res["confidence"] >= 72.0
    assert "Active Reversal Pivot" in res.get("reason", "")


def test_resolve_shadow_ai_eit_oversold_underwater_stands_down():
    """When oversold but delta is deeply underwater (knife falling), stand down to PASS instead of catching knife."""
    # Spot 95,700 vs strike 96,000 (delta -300, delta_pct -0.31%)
    df = create_mock_15m_df(
        p15_high=96500.0,
        p15_low=95500.0,
        curr_close=95700.0,
        rvol=1.1,
        rsi_val=22.0,
        bb_b=0.02,
        cvd_val=200.0,
    )
    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=95700.0,
        strike=96000.0,
        sec_elapsed=450.0,
        df_ind=df,
        yes_ask=0.10,
        no_ask=0.92,
        shadow_decision={
            "rsi": 22.0,
            "bb_percent_b": 0.02,
            "lower_wick_ratio": 0.10,
            "roc_15m": -0.15,
            "roc_1h": -0.40,
            "cvd": 200.0,
            "cvd_value": 200.0,
        },
    )
    # Deeply underwater (-0.31%), it must NOT blindly catch a falling knife! It must either PASS or stay NO.
    assert res["direction"] in ("PASS", "NO"), f"Expected PASS or NO, got {res['direction']}"
    if res["direction"] == "PASS":
        assert "Stand Down" in res.get("reason", "") or "Oversold" in res.get("reason", "")


def test_resolve_shadow_ai_eit_two_sided_overbought_pivot():
    """Two-sided symmetry: Overbought RSI >= 68 with negative CVD and upper wick rejection pivots to NO despite bullish macro."""
    # Spot 96,008 vs strike 96,000 (delta +8.0, delta_pct +0.008%)
    df = create_mock_15m_df(
        p15_high=96500.0,
        p15_low=95500.0,
        curr_close=96008.0,
        rvol=1.0,
        rsi_val=72.0,
        bb_b=0.92,
        cvd_val=-800.0,
    )
    df.loc[df.index[-1], "high"] = 96060.0
    df.loc[df.index[-1], "open"] = 96005.0
    df.loc[df.index[-1], "close"] = 96008.0

    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=96008.0,
        strike=96000.0,
        sec_elapsed=450.0,
        df_ind=df,
        yes_ask=0.62,
        no_ask=0.42,
        shadow_decision={
            "rsi": 72.0,
            "bb_percent_b": 0.92,
            "upper_wick_ratio": 0.45,
            "roc_15m": 0.01,
            "roc_1h": 0.30,  # Bullish macro would force YES, but overbought rejection inverts to NO!
            "cvd": -800.0,
            "cvd_value": -800.0,
        },
    )
    assert res["decision"] == "APPROVE"
    assert res["direction"] == "NO", f"Expected Active Reversal Pivot to NO, got {res['direction']} ({res.get('reason')})"
    assert res["confidence"] >= 72.0
    assert "Active Reversal Pivot" in res.get("reason", "")
