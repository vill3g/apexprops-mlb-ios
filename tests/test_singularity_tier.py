import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

from backend.btc.gemini_15m_gate import (
    calculate_brownian_survival_buffer,
    resolve_5_tier_authority,
)
from backend.btc.chart_snapshot_renderer import render_gemini_chart_snapshot
from backend.btc.council_arbiter import reconcile_council_verdicts
from backend.btc.auto_executor.remediations import evaluate_exit_discipline

def test_brownian_physics():
    # 1. Brownian Survival Buffer at T+60s with 150 ATR
    res = calculate_brownian_survival_buffer(
        spot=65100.0, strike=65000.0, sec_elapsed=60.0, atr=150.0, asset="BTC"
    )
    assert res["is_tier1_cushion_cleared"] is True
    assert res["tier1_mandate"] == "YES"
    assert res["tau"] < 1.0 and res["tau"] > 0.9
    print("PASS: test_brownian_physics")

def test_5_tier_authority():
    # Tier 1: Cushion clearance
    r1 = resolve_5_tier_authority({}, spot=65100.0, strike=65000.0, sec_elapsed=60.0, asset="BTC")
    assert r1["tier"] == 1
    assert r1["direction"] == "YES"
    assert "Singularity Tier 1 Absolute Mandate" in r1["reason"]

    # Tier 2: Wick absorption
    df_wick = pd.DataFrame([{
        "open": 65000.0, "high": 65020.0, "low": 64900.0, "close": 65005.0, "volume": 100.0
    }])
    r2 = resolve_5_tier_authority({}, spot=65000.0, strike=65000.0, sec_elapsed=60.0, df_ind=df_wick, asset="BTC")
    assert r2["tier"] == 2
    assert r2["direction"] == "YES"
    assert "Tier 2 Wick Absorption" in r2["reason"]

    # Tier 3: Institutional CVD
    dossier_cvd = {
        "price_action_and_indicators": {
            "candle_summary": {"indicators": {"cvd": -45000.0}}
        }
    }
    r3 = resolve_5_tier_authority(dossier_cvd, spot=65000.0, strike=65000.0, sec_elapsed=60.0, asset="BTC")
    assert r3["tier"] == 3
    assert r3["direction"] == "NO"
    assert "Tier 3 Order Flow" in r3["reason"]

    # Tier 4: Session VWAP
    dossier_vwap = {
        "price_action_and_indicators": {
            "candle_summary": {"indicators": {"vwap": 64920.0}}
        }
    }
    r4 = resolve_5_tier_authority(dossier_vwap, spot=65000.0, strike=65000.0, sec_elapsed=60.0, asset="BTC")
    assert r4["tier"] == 4
    assert r4["direction"] == "YES"
    assert "Tier 4 VWAP" in r4["reason"]

    # Tier 5: Asymmetric Positive EV Skew (discounted barrier <= 45c)
    dossier_skew = {
        "kalshi_orderbook": {"yes_ask": 0.38, "no_ask": 0.65}
    }
    r5 = resolve_5_tier_authority(dossier_skew, spot=65000.0, strike=65000.0, sec_elapsed=60.0, asset="BTC")
    assert r5["tier"] == 5
    assert r5["direction"] == "YES"
    assert "Tier 5 Asymmetric Skew" in r5["reason"]
    print("PASS: test_5_tier_authority")

def test_council_zero_pass():
    dossier = {"contract": {"asset": "BTC", "current_spot": 65000.0, "strike_price": 65000.0}}
    # When both models pass, council resolves via 5-tier authority (Zero-PASS)
    c_res = reconcile_council_verdicts(
        {"direction": "PASS", "available": True},
        {"direction": "PASS", "available": False},
        dossier,
        allow_pass=False,
    )
    assert c_res["direction"] in ("YES", "NO")
    assert c_res["direction"] != "PASS"
    print("PASS: test_council_zero_pass ->", c_res["direction"], c_res.get("mode"))

def test_scalp_lock_engine():
    trade = {
        "id": "trade-001",
        "entry_price": 0.48,
        "count": 4,
        "direction": "YES",
        "side": "YES",
        "ticker": "KXBTC15M-TEST",
        "mode": "PAPER",
    }
    exit_eval = evaluate_exit_discipline(
        trade, current_bid=0.82, spot_price=65100.0, strike_price=65000.0, seconds_left=240
    )
    assert exit_eval["should_close"] is True
    assert exit_eval.get("is_scalp_lock") is True
    assert "SCALP_LOCK_FREE_ROLL" in exit_eval["reason"]
    print("PASS: test_scalp_lock_engine ->", exit_eval["reason"])

def test_chart_snapshot():
    df_15m = pd.DataFrame({
        "open": [65000 + i * 15 for i in range(16)],
        "high": [65040 + i * 15 for i in range(16)],
        "low": [64960 + i * 15 for i in range(16)],
        "close": [65025 + i * 15 for i in range(16)],
        "volume": [120 + i * 8 for i in range(16)],
        "rsi": [58.0 for _ in range(16)],
        "adx": [24.0 for _ in range(16)],
        "ema_9": [65020.0 for _ in range(16)],
        "ema_21": [65000.0 for _ in range(16)],
        "ema_50": [64970.0 for _ in range(16)],
        "bb_upper": [65220.0 for _ in range(16)],
        "bb_lower": [64820.0 for _ in range(16)],
        "vwap": [65010.0 for _ in range(16)],
        "atr": [130.0 for _ in range(16)],
    })
    snap = render_gemini_chart_snapshot(
        asset="BTC",
        ticker="KXBTC15M-TEST",
        strike=65000.0,
        spot=65120.0,
        sec_elapsed=80.0,
        df_15m=df_15m,
        df_5m=df_15m,
        df_1m=df_15m,
    )
    assert snap is not None
    assert snap["width"] == 1440
    assert snap["height"] == 750
    assert len(snap["png_bytes"]) > 1000
    assert "brownian_buffer" in snap
    print("PASS: test_chart_snapshot -> PNG size:", len(snap["png_bytes"]), "bytes, buffer:", snap["brownian_buffer"])

if __name__ == "__main__":
    test_brownian_physics()
    test_5_tier_authority()
    test_council_zero_pass()
    test_scalp_lock_engine()
    test_chart_snapshot()
    print("\n>>> ALL SINGULARITY TIER SUITE TESTS PASSED SUCCESSFULLY! <<<")
