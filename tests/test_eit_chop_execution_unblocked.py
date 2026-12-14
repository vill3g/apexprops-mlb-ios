import pytest
import pandas as pd
import numpy as np
from backend.btc.shadow_ai_engine import resolve_shadow_ai_eit, evaluate_p15_chop_strategy

def test_p15_chop_strategy_in_range_unblocked():
    """Verify that inside P15 range with delta=-0.077%, evaluate_p15_chop_strategy resolves rather than returning None."""
    # Construct 15m dataframe
    df = pd.DataFrame({
        "open": [91000.0, 91050.0],
        "high": [91200.0, 91250.0],
        "low": [90800.0, 90850.0],
        "close": [91100.0, 91000.0],
        "volume": [100.0, 90.0],
        "adx": [35.0, 35.0],
        "roc_15m": [-0.07, -0.07],
        "roc_30m": [-0.15, -0.15],
        "roc_1h": [-0.25, -0.25],
    })
    spot = 91020.0
    strike = 91090.0  # delta_pct = (91020 - 91090)/91090 = -0.0768%
    
    res = evaluate_p15_chop_strategy(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=555.0,
        df_ind=df,
        yes_ask=0.26,
        no_ask=0.74,
        shadow_decision={"adx_15m": 35.0, "rvol": 0.85}
    )
    assert res is not None
    assert res["direction"] in ("YES", "NO")
    assert res["is_eit_trade"] is True
    assert res["is_chop_trade"] is True

def test_resolve_shadow_ai_eit_sub45_ask_not_blocked():
    """Verify that baseline EIT permits contracts in the $0.20 - $0.45 corridor."""
    df = pd.DataFrame({
        "open": [91000.0],
        "high": [91200.0],
        "low": [90800.0],
        "close": [91100.0],
        "volume": [100.0],
        "adx": [35.0],
        "roc_15m": [0.02],
        "roc_30m": [0.08],
        "roc_1h": [0.05],
    })
    # When delta is positive (+0.05%) and ask is $0.35, it should approve YES without being blocked by sub-$0.45
    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=91050.0,
        strike=91000.0,
        sec_elapsed=400.0,
        df_ind=df,
        yes_ask=0.35,
        no_ask=0.65,
    )
    assert res["decision"] == "APPROVE"
    assert res["direction"] in ("YES", "NO")
    assert res["is_eit_trade"] is True
