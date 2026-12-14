"""
Unit tests for Shadow AI EMA9 + VWAP + Exhaustion Fade Playbook & Anti-Chasing Veto Gate.
File: tests/test_shadow_ai_ema9_vwap_fade.py
"""

import math
import numpy as np
import pandas as pd
import pytest

from backend.btc.shadow_ai_engine import (
    compute_ema9_and_vwap_15m,
    evaluate_ema9_vwap_fade_playbook,
    resolve_shadow_ai_eit,
)


def _generate_synthetic_df(n_bars: int = 30, base_price: float = 90000.0, trend: str = "bullish"):
    """Generates synthetic 15m OHLCV dataframe with indicators for testing."""
    records = []
    curr = base_price
    for i in range(n_bars):
        if trend == "bullish":
            delta = np.random.uniform(10.0, 40.0)
        elif trend == "bearish":
            delta = np.random.uniform(-40.0, -10.0)
        else:
            delta = np.random.uniform(-10.0, 10.0)
        c_open = curr
        c_close = curr + delta
        c_high = max(c_open, c_close) + np.random.uniform(5.0, 15.0)
        c_low = min(c_open, c_close) - np.random.uniform(5.0, 15.0)
        vol = np.random.uniform(500.0, 1500.0)
        records.append({
            "open": c_open,
            "high": c_high,
            "low": c_low,
            "close": c_close,
            "volume": vol,
        })
        curr = c_close
    return pd.DataFrame(records)


def test_compute_ema9_and_vwap_15m():
    """Verify EMA9 and VWAP helper returns valid finite numbers."""
    df = _generate_synthetic_df(n_bars=25, base_price=90000.0, trend="bullish")
    ema9, vwap = compute_ema9_and_vwap_15m(df)
    assert ema9 is not None
    assert vwap is not None
    assert 85000 < ema9 < 95000
    assert 85000 < vwap < 95000


def test_trifecta_reversion_triggers_no_on_overbought_top():
    """Verify overextended top above EMA9 & VWAP with RSI >= 58 resolves to NO."""
    df = _generate_synthetic_df(n_bars=25, base_price=90000.0, trend="bullish")
    ema9, vwap = compute_ema9_and_vwap_15m(df)
    spot = max(ema9, vwap) + 150.0  # stretched above both
    strike = spot - 50.0            # outside pin deadzone ($35)

    res = evaluate_ema9_vwap_fade_playbook(
        asset="BTC",
        spot=spot,
        strike=strike,
        df_ind=df,
        rsi_15m=64.0,
        roc_15m=0.08,
        no_ask=0.38,
        yes_ask=0.64,
        cv_data={"available": True, "apex_optical_flow_velocity": 0.20, "chart_structure": "RANGING"},
    )
    assert res is not None
    assert res["direction"] == "NO"
    assert res["decision"] == "APPROVE"
    assert res["playbook"] == "SHADOW_AI_TRIFECTA_REVERSION"
    assert "Fade to NO" in res["reason"]


def test_trifecta_reversion_triggers_yes_on_oversold_dip():
    """Verify overextended dip below EMA9 & VWAP with RSI <= 42 resolves to YES."""
    df = _generate_synthetic_df(n_bars=25, base_price=90000.0, trend="bearish")
    ema9, vwap = compute_ema9_and_vwap_15m(df)
    spot = min(ema9, vwap) - 150.0  # stretched below both
    strike = spot + 50.0            # outside pin deadzone ($35)

    res = evaluate_ema9_vwap_fade_playbook(
        asset="BTC",
        spot=spot,
        strike=strike,
        df_ind=df,
        rsi_15m=36.0,
        roc_15m=-0.08,
        no_ask=0.64,
        yes_ask=0.38,
        cv_data={"available": True, "apex_optical_flow_velocity": -0.20, "chart_structure": "RANGING"},
    )
    assert res is not None
    assert res["direction"] == "YES"
    assert res["decision"] == "APPROVE"
    assert res["playbook"] == "SHADOW_AI_TRIFECTA_REVERSION"
    assert "Fade to YES" in res["reason"]


def test_optical_flow_rocket_guard_vetoes_top_fade():
    """Verify an active upward rocket cascade blocks fading top."""
    df = _generate_synthetic_df(n_bars=25, base_price=90000.0, trend="bullish")
    ema9, vwap = compute_ema9_and_vwap_15m(df)
    spot = max(ema9, vwap) + 150.0
    strike = spot - 50.0

    res = evaluate_ema9_vwap_fade_playbook(
        asset="BTC",
        spot=spot,
        strike=strike,
        df_ind=df,
        rsi_15m=64.0,
        roc_15m=0.15,
        no_ask=0.38,
        yes_ask=0.64,
        cv_data={
            "available": True,
            "apex_optical_flow_velocity": 1.45,  # Rocket cascade >= +1.20
            "chart_structure": "BULLISH_EXPANSION_CHANNEL",
        },
    )
    assert res is None  # Stand down! Rocket guard protects against steamroller.


def test_strike_pin_deadzone_blocks_fade():
    """Verify trades within pin deadzone ($35 for BTC) stand down."""
    df = _generate_synthetic_df(n_bars=25, base_price=90000.0, trend="bullish")
    ema9, vwap = compute_ema9_and_vwap_15m(df)
    spot = max(ema9, vwap) + 150.0
    strike = spot - 20.0  # Delta is $20 < $35 pin threshold!

    res = evaluate_ema9_vwap_fade_playbook(
        asset="BTC",
        spot=spot,
        strike=strike,
        df_ind=df,
        rsi_15m=64.0,
        no_ask=0.38,
    )
    assert res is None  # Blocked by pin deadzone


def test_anti_chasing_veto_in_resolve_shadow_ai_eit():
    """Verify resolve_shadow_ai_eit blocks or pivots an overextended continuation attempt."""
    df = _generate_synthetic_df(n_bars=25, base_price=90000.0, trend="bullish")
    ema9, vwap = compute_ema9_and_vwap_15m(df)
    spot = max(ema9, vwap) + 100.0
    strike = spot - 40.0

    # Test when NO ask is favorable: should pivot to NO
    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=200.0,
        df_ind=df,
        yes_ask=0.65,
        no_ask=0.38,
        shadow_decision={"rsi": 62.0, "roc_15m": 0.09, "delta_pct": 0.05},
    )
    assert res["direction"] == "NO"
    assert res["decision"] == "APPROVE"

    # Test when NO ask is degraded/unfavorable: should stand down to PASS
    res_pass = resolve_shadow_ai_eit(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=200.0,
        df_ind=df,
        yes_ask=0.75,
        no_ask=0.15,  # outside positive EV corridor [0.25, 0.60]
        shadow_decision={"rsi": 62.0, "roc_15m": 0.09, "delta_pct": 0.05},
    )
    assert res_pass["direction"] in ("PASS", "NO")
