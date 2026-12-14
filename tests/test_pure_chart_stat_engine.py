"""
Regression & Empirical Verification Suite for Pure Chart-Stat Probability & HTF Structure Engine.
"""

import math
import numpy as np
import pandas as pd
import pytest

from backend.btc.pure_chart_stat_engine import (
    compute_pure_chart_intelligence,
    compute_realized_annualized_vol,
)
from backend.btc.analyzer.confluence import compute_directional_confluence_score
from backend.btc.intelligence_enhancer import compute_odds_dislocation
import backend.btc.gemini_panel as gp


def _make_sample_15m_df(n: int = 80, base: float = 81000.0, bull_streak_end: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    closes = [base]
    opens = []
    highs = []
    lows = []
    vols = []
    for i in range(n):
        o = closes[-1]
        if bull_streak_end > 0 and i >= n - bull_streak_end - 1 and i < n - 1:
            move = abs(rng.normal(95.0, 25.0))
        else:
            move = rng.normal(8.0, 65.0)
        c = o + move
        h = max(o, c) + abs(rng.normal(20.0, 10.0))
        l = min(o, c) - abs(rng.normal(20.0, 10.0))
        opens.append(o)
        closes.append(c)
        highs.append(h)
        lows.append(l)
        vols.append(float(rng.uniform(40.0, 180.0)))
    df = pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes[1:],
            "volume": vols,
        }
    )
    from backend.btc.indicators import add_all_indicators
    return add_all_indicators(df)


def test_pure_chart_prob_is_100pct_independent_of_kalshi_prices():
    """pure_chart_yes_pct & pure_chart_no_pct must NEVER change when Kalshi yes_ask / no_ask changes."""
    df_15m = _make_sample_15m_df(96, base=81000.0)
    spot = float(df_15m["close"].iloc[-1]) + 55.0
    strike = float(df_15m["close"].iloc[-1])

    res_cheap = compute_pure_chart_intelligence(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=75.0,
        df_15m=df_15m,
        yes_ask=0.48,
        no_ask=0.53,
        fetch_missing_mtf=False,
    )
    res_expensive = compute_pure_chart_intelligence(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=75.0,
        df_15m=df_15m,
        yes_ask=0.88,
        no_ask=0.14,
        fetch_missing_mtf=False,
    )

    assert res_cheap["pure_chart_yes_pct"] == res_expensive["pure_chart_yes_pct"]
    assert res_cheap["pure_chart_no_pct"] == res_expensive["pure_chart_no_pct"]
    assert res_cheap["pure_chart_yes_pct"] > 55.0
    # Only the edge vs Kalshi ask changes!
    assert res_cheap["pure_stat_edge_yes_cents"] > res_expensive["pure_stat_edge_yes_cents"]
    assert len(res_cheap["candles_15m_3h"]) == 12
    assert "high_24h" in res_cheap["htf_structural_levels"]
    assert "resistance_4h" in res_cheap["htf_structural_levels"]


def test_streak_exhaustion_warning_on_3_green_bars_into_upper_bb():
    """3+ consecutive green closed 15m candles into BB %b >= 0.95 must flag HIGH_BULL_EXHAUSTION."""
    df_15m = _make_sample_15m_df(80, base=80000.0, bull_streak_end=4)
    df_15m.loc[df_15m.index[-1], "bb_pct_b"] = 1.03
    spot = float(df_15m["close"].iloc[-1])

    res = compute_pure_chart_intelligence(
        asset="BTC",
        spot=spot,
        strike=spot - 10.0,
        sec_elapsed=65.0,
        df_15m=df_15m,
        yes_ask=0.65,
        no_ask=0.37,
        fetch_missing_mtf=False,
    )
    streak = res["candle_streaks_and_base_rates"]
    assert streak["streak_15m_direction"] == "GREEN"
    assert streak["streak_15m_closed_bars"] >= 3
    assert "HIGH_BULL_EXHAUSTION" in streak["exhaustion_regime"]
    assert res["warning"] is not None and "exhaustion" in res["warning"].lower()


def test_pure_chart_confluence_strips_kalshi_echo_and_dampens_upper_bb():
    """pure_chart_score must strip Kalshi's +/-2.0 odds component and dampen BB %b >= 0.98 tops."""
    res_hi_k = compute_directional_confluence_score(
        spot_price=81100.0,
        strike_price=81000.0,
        atr=80.0,
        kalshi_yes_prob=68.0,
        bb_percent_b=1.01,
        bb_percent_b_lag_2=0.85,
        ema_9=81080.0,
        ema_21=81010.0,
        roc_15m=0.35,
        roc_1h=0.60,
        orderbook_imbalance=15.0,
    )
    res_lo_k = compute_directional_confluence_score(
        spot_price=81100.0,
        strike_price=81000.0,
        atr=80.0,
        kalshi_yes_prob=35.0,
        bb_percent_b=1.01,
        bb_percent_b_lag_2=0.85,
        ema_9=81080.0,
        ema_21=81010.0,
        roc_15m=0.35,
        roc_1h=0.60,
        orderbook_imbalance=15.0,
    )
    assert res_hi_k["score"] != res_lo_k["score"]
    # Pure chart score is 100% invariant to Kalshi price!
    assert res_hi_k["pure_chart_score"] == res_lo_k["pure_chart_score"]
    assert any("Upper BB ceiling" in f for f in res_hi_k["pure_chart_factors"])


def test_realized_ann_vol_powers_odds_dislocation_and_panel_summary():
    """Verify realized_ann_vol overrides static vol in compute_odds_dislocation and panel_summary renders 4 new rows."""
    low_vol = compute_odds_dislocation(80000.0, 80120.0, 450.0, 0.56, 0.45, "BTC", realized_ann_vol=0.22)
    high_vol = compute_odds_dislocation(80000.0, 80120.0, 450.0, 0.56, 0.45, "BTC", realized_ann_vol=1.10)
    assert low_vol["annualized_vol_used"] == 0.22
    assert high_vol["annualized_vol_used"] == 1.10
    assert low_vol["fair_prob_yes_pct"] > high_vol["fair_prob_yes_pct"]

    df_15m = _make_sample_15m_df(60, base=81000.0)
    spot = float(df_15m["close"].iloc[-1]) + 45.0
    pcs = compute_pure_chart_intelligence("BTC", spot, spot - 45.0, 70.0, df_15m, yes_ask=0.58, no_ask=0.44, fetch_missing_mtf=False)
    panel = gp.panel_summary({"contract": {"ticker": "KXBTC15M-TEST", "strike_price": spot - 45.0, "current_spot_price": spot}, "pure_chart_stat_engine": pcs})
    sig_names = [s["name"] for s in panel["signals"]]
    assert "Pure chart hit %" in sig_names
    assert "24h / 4h structure" in sig_names
    assert "15m / 5m streak" in sig_names
    assert "Realized volatility" in sig_names
    assert panel["models"]["pure_chart_yes_pct"] == pcs["pure_chart_yes_pct"]
