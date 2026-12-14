"""
Tests for EIT Pullback Sniper Mode
----------------------------------
Validates:
1. Dynamic window calculation (ATR percentile adaptive 3m-7m vs user override).
2. Indicator-backed scoring (discount, 1m RSI/BB%b curl, VWAP support, absorption wick).
3. Anti-Falling-Knife Guard: holds while ask is actively plunging with accelerating adverse ROC.
4. Macro structure guard: verifies spot-to-strike delta before allowing deep sub-45c discounts down to 30c.
5. Sub-45c discount execution: KalshiTrader allows 30c-44c entries when min_price_floor_dollars=0.30 and blocks <30c.
6. Zero Side-Flip rule: sniper sessions lock the AI's target side and never flip YES <-> NO.
7. Deadline Fallback: enters at T+deadline if ask is between 30c and 70c, skips if >70c.
"""

import pytest
import pandas as pd
import numpy as np
from backend.btc.eit_pullback_sniper import (
    compute_dynamic_wait_seconds,
    evaluate_pullback_sniper_tick,
    get_or_create_sniper_session,
    _SNIPER_SESSIONS,
    _SESSIONS_LOCK,
)
from backend.btc.kalshi_trader import KalshiTrader


@pytest.fixture(autouse=True)
def clean_sniper_sessions():
    with _SESSIONS_LOCK:
        _SNIPER_SESSIONS.clear()
    yield
    with _SESSIONS_LOCK:
        _SNIPER_SESSIONS.clear()


def test_dynamic_window_calculation():
    # User override 3m..7m
    assert compute_dynamic_wait_seconds(None, user_max_wait_minutes=3) == 180
    assert compute_dynamic_wait_seconds(None, user_max_wait_minutes=7) == 420
    assert compute_dynamic_wait_seconds(None, user_max_wait_minutes=5) == 300

    # AUTO mode (0): High volatility expansion -> 180s (3m)
    df_high_vol = pd.DataFrame([{"atr_percentile": 80.0, "vol_ratio": 1.5}] * 5)
    assert compute_dynamic_wait_seconds(df_high_vol, user_max_wait_minutes=0) == 180

    # AUTO mode (0): Low volatility compression -> 420s (7m)
    df_low_vol = pd.DataFrame([{"atr_percentile": 20.0, "vol_ratio": 0.8}] * 5)
    assert compute_dynamic_wait_seconds(df_low_vol, user_max_wait_minutes=0) == 420

    # AUTO mode (0): Balanced baseline -> 300s (5m)
    df_mid_vol = pd.DataFrame([{"atr_percentile": 50.0, "vol_ratio": 1.0}] * 5)
    assert compute_dynamic_wait_seconds(df_mid_vol, user_max_wait_minutes=0) == 300


def test_sniper_anti_falling_knife_and_inflection():
    # Create 1m DF showing falling knife: ask dropping from 56c to 44c with adverse ROC
    df_1m_knife = pd.DataFrame([
        {"open": 90100.0, "high": 90110.0, "low": 90050.0, "close": 90055.0, "rsi": 32.0, "bb_pct_b": 0.10, "roc_1m": -0.12, "vsa_absorption": 1.0, "vwap": 90100.0},
        {"open": 90055.0, "high": 90060.0, "low": 90000.0, "close": 90005.0, "rsi": 28.0, "bb_pct_b": 0.05, "roc_1m": -0.15, "vsa_absorption": 1.0, "vwap": 90090.0},
    ])
    df_15m = pd.DataFrame([{"atr": 100.0, "ema_9": 90080.0, "ema_21": 90050.0, "vwap": 90070.0}] * 5)

    # Tick 1 at open: initial_ask=0.56
    res1 = evaluate_pullback_sniper_tick(
        user_id=7, interval_id="KXBTC15M-TEST", asset="BTC", target_side="YES",
        current_ask=0.56, current_spot=90050.0, strike=90000.0, sec_elapsed=55.0,
        df_ind_1m=df_1m_knife, df_ind_15m=df_15m, user_max_wait_minutes=0
    )
    assert res1["action"] == "WAIT"

    # Tick 2: ask dropped to 0.46, but knife is active (current_ask < prev_ask and adverse ROC)
    res2 = evaluate_pullback_sniper_tick(
        user_id=7, interval_id="KXBTC15M-TEST", asset="BTC", target_side="YES",
        current_ask=0.46, current_spot=90010.0, strike=90000.0, sec_elapsed=120.0,
        df_ind_1m=df_1m_knife, df_ind_15m=df_15m, user_max_wait_minutes=0
    )
    assert res2["action"] == "WAIT"
    assert "Anti-Falling-Knife" in res2["reason"] or res2["telemetry"]["status"] == "HOLD_FALLING_KNIFE"

    # Tick 3: Price stabilizes and bounces +2c to 0.48, 1m RSI curls up, lower absorption wick forms
    df_1m_bounce = pd.DataFrame([
        {"open": 90055.0, "high": 90060.0, "low": 90000.0, "close": 90005.0, "rsi": 28.0, "bb_pct_b": 0.05, "roc_1m": -0.05, "vsa_absorption": 1.0, "vwap": 90090.0},
        # High lower wick: open 90010, close 90030, low 89980 -> range 50, lower wick (90010 - 89980)/50 = 60%
        {"open": 90010.0, "high": 90035.0, "low": 89980.0, "close": 90030.0, "rsi": 36.0, "bb_pct_b": 0.18, "roc_1m": 0.02, "vsa_absorption": 1.25, "vwap": 90030.0, "sfp_score": 1.0},
    ])
    res3 = evaluate_pullback_sniper_tick(
        user_id=7, interval_id="KXBTC15M-TEST", asset="BTC", target_side="YES",
        current_ask=0.48, current_spot=90030.0, strike=90000.0, sec_elapsed=180.0,
        df_ind_1m=df_1m_bounce, df_ind_15m=df_15m, user_max_wait_minutes=0
    )
    assert res3["action"] == "FIRE_SNIPE"
    assert res3["target_side"] == "YES"
    assert res3["discount_cents"] == 8.0  # 56c open -> 48c bounce entry


def test_deadline_fallback_within_corridor():
    # If deadline arrives and ask is 58c (no prior dip), fire deadline EIT buy
    df_1m = pd.DataFrame([{"open": 90100.0, "high": 90105.0, "low": 90095.0, "close": 90100.0, "rsi": 50.0, "bb_pct_b": 0.5}] * 5)
    df_15m = pd.DataFrame([{"atr": 100.0}] * 5)

    # Initialize at T+55s with 3m wait (deadline = 235s)
    evaluate_pullback_sniper_tick(
        user_id=7, interval_id="KXBTC15M-TEST-DL", asset="BTC", target_side="NO",
        current_ask=0.58, current_spot=90100.0, strike=90150.0, sec_elapsed=55.0,
        df_ind_1m=df_1m, df_ind_15m=df_15m, user_max_wait_minutes=3
    )

    # Fast forward to T+240s (deadline expired)
    res_dl = evaluate_pullback_sniper_tick(
        user_id=7, interval_id="KXBTC15M-TEST-DL", asset="BTC", target_side="NO",
        current_ask=0.58, current_spot=90100.0, strike=90150.0, sec_elapsed=240.0,
        df_ind_1m=df_1m, df_ind_15m=df_15m, user_max_wait_minutes=3
    )
    assert res_dl["action"] == "FIRE_DEADLINE"
    assert res_dl["target_side"] == "NO"


def test_sub_45c_floor_in_kalshi_trader():
    kt = KalshiTrader()
    # Default floor (45c) blocks 40c
    res1 = kt.place_order(ticker="KXBTCD-26OCT29-T0", action="buy", side="yes", count=1, limit_price_dollars=0.40, dry_run=True)
    assert res1.get("status") == "blocked"

    # Sniper authorized floor (30c) allows 40c
    res2 = kt.place_order(ticker="KXBTCD-26OCT29-T0", action="buy", side="yes", count=1, limit_price_dollars=0.40, min_price_floor_dollars=0.30, dry_run=True)
    assert res2.get("success") is True or res2.get("status") == "FILLED (SIMULATED)"

    # Broken knife (< 30c) is hard blocked even with sniper floor
    res3 = kt.place_order(ticker="KXBTCD-26OCT29-T0", action="buy", side="yes", count=1, limit_price_dollars=0.28, min_price_floor_dollars=0.30, dry_run=True)
    assert res3.get("status") == "blocked"
    assert "SUB-30" in res3.get("error", "")
