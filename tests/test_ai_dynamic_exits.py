import pytest
from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits

def test_ai_dynamic_exits_deep_itm_hold():
    trade = {"entry_price": 0.45, "direction": "YES", "side": "YES", "ticker": "KXBTC15M"}
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.90,
        current_ask=0.92,
        spot_price=76000.0,
        strike_price=75800.0,
        seconds_left=120,
        asset="BTC",
        max_seen_bid=0.90,
        trade_age_seconds=600.0
    )
    assert res["should_close"] is False
    assert res["reason"] == "AI_HOLD_TO_SETTLEMENT_DEEP_ITM"

def test_ai_dynamic_exits_peak_profit_ratchet():
    trade = {"entry_price": 0.45, "direction": "YES", "side": "YES", "ticker": "KXBTC15M"}
    # Trade peaked at 0.72 (+60%), now rolling over to 0.63
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.63,
        current_ask=0.65,
        spot_price=75850.0,
        strike_price=75800.0,
        seconds_left=350,
        asset="BTC",
        max_seen_bid=0.72,
        trade_age_seconds=400.0
    )
    assert res["should_close"] is True
    assert "AI_DYNAMIC_PROFIT_HARVEST" in res["reason"]
    assert res["exit_price"] == 0.63

def test_ai_dynamic_exits_guaranteed_breakeven():
    trade = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXETH15M"}
    # Trade peaked at 0.64 (+28%), now dropping down to entry level 0.51
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.51,
        current_ask=0.53,
        spot_price=2900.0,
        strike_price=2898.0,
        seconds_left=400,
        asset="ETH",
        max_seen_bid=0.64,
        trade_age_seconds=300.0
    )
    assert res["should_close"] is True
    assert "AI_DYNAMIC_PROFIT_HARVEST" in res["reason"]

def test_ai_dynamic_exits_structural_spot_invalidation():
    trade = {"entry_price": 0.45, "direction": "YES", "side": "YES", "ticker": "KXBTC15M"}
    # Spot collapsed $80 below strike price (disaster threshold is 65)
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.28,
        current_ask=0.30,
        spot_price=75720.0,
        strike_price=75800.0,
        seconds_left=250,
        asset="BTC",
        max_seen_bid=0.48,
        trade_age_seconds=500.0
    )
    assert res["should_close"] is True
    assert "AI_STRUCTURAL_SPOT_STOP" in res["reason"]

def test_ai_dynamic_exits_late_interval_profit_lock():
    trade = {"entry_price": 0.45, "direction": "YES", "side": "YES", "ticker": "KXSOL15M"}
    # At T=650s (250s left), trade is in solid profit at 0.56 (entry + 0.11), cushion is tight
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.56,
        current_ask=0.58,
        spot_price=87.10,
        strike_price=87.00,
        seconds_left=250,
        asset="SOL",
        max_seen_bid=0.58,
        trade_age_seconds=650.0
    )
    assert res["should_close"] is True
    assert "AI_LATE_INTERVAL_PROFIT_LOCK" in res["reason"]
