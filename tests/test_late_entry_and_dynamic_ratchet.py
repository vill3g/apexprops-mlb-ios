import sys, os
sys.path.insert(0, os.path.abspath("."))

from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits
from backend.btc.shadow_ai_engine import evaluate_p15_chop_strategy, resolve_shadow_ai_eit

def test_discounted_contract_dynamic_ratchet():
    """Test that sub-50c contracts (e.g. $0.35) peaking at $0.55 (+57% ROI) trigger dynamic mid-tier ratchet on pullback to $0.48."""
    trade = {
        "entry_price": 0.35,
        "direction": "NO",
        "side": "NO",
        "trading_style": "SHADOW_AI",
        "model": "Shadow_AI",
        "pure_ai_mode": True,
        "count": 50,
    }
    
    # Peak was $0.55 (+57.1% ROI), current bid pulled back to $0.48
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.48,
        current_ask=0.50,
        spot_price=70.80,
        strike_price=70.82,
        seconds_left=300,
        asset="SOL",
        max_seen_bid=0.55,
        trade_age_seconds=400.0,
    )
    
    assert res["should_close"] is True, f"Expected should_close=True, got {res}"
    assert "AI_HARVEST_MID_TIER_RATCHET" in res["reason"], f"Expected AI_HARVEST_MID_TIER_RATCHET, got {res['reason']}"
    assert res["exit_price"] == 0.48
    print("✅ test_discounted_contract_dynamic_ratchet PASSED")

def test_standard_contract_ratchet():
    """Test that standard $0.55 contracts peaking at $0.75 still trigger mid-tier ratchet on pullback to $0.62."""
    trade = {
        "entry_price": 0.55,
        "direction": "YES",
        "side": "YES",
        "trading_style": "SHADOW_AI",
        "model": "Shadow_AI",
        "pure_ai_mode": True,
        "count": 39,
    }
    
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.62,
        current_ask=0.64,
        spot_price=59600.0,
        strike_price=59580.0,
        seconds_left=250,
        asset="BTC",
        max_seen_bid=0.75,
        trade_age_seconds=450.0,
    )
    
    assert res["should_close"] is True, f"Expected should_close=True, got {res}"
    assert "AI_HARVEST_MID_TIER_RATCHET" in res["reason"]
    print("✅ test_standard_contract_ratchet PASSED")

def test_discounted_contract_no_premature_exit():
    """Test that discounted contract with small gain (+20% peak) does NOT prematurely exit."""
    trade = {
        "entry_price": 0.35,
        "direction": "NO",
        "side": "NO",
        "trading_style": "SHADOW_AI",
        "model": "Shadow_AI",
        "pure_ai_mode": True,
        "count": 50,
    }
    
    # Peak was only $0.42 (+20% ROI < 45% floor), current bid $0.38
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.38,
        current_ask=0.40,
        spot_price=70.80,
        strike_price=70.82,
        seconds_left=400,
        asset="SOL",
        max_seen_bid=0.42,
        trade_age_seconds=200.0,
    )
    
    assert res["should_close"] is False, f"Expected should_close=False, got {res}"
    print("✅ test_discounted_contract_no_premature_exit PASSED")

def test_p15_chop_late_entry_cutoff():
    """Test that evaluate_p15_chop_strategy returns PASS when sec_elapsed > 660s (T < 240s remaining)."""
    res = evaluate_p15_chop_strategy(
        asset="BTC",
        spot=59200.0,
        strike=59190.0,
        sec_elapsed=680.0, # > 660s (only 220s left)
    )
    
    assert res is not None
    assert res["direction"] == "PASS"
    assert "Late-Entry Cutoff" in res["reason"]
    assert "< 240s remaining" in res["reason"]
    print("✅ test_p15_chop_late_entry_cutoff PASSED")

def test_pure_ai_late_entry_cutoff():
    """Test that resolve_shadow_ai_eit returns PASS when sec_elapsed > 660s."""
    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=59200.0,
        strike=59190.0,
        sec_elapsed=720.0, # > 660s
        yes_ask=0.40,
        no_ask=0.60,
    )
    
    assert res is not None
    assert res["direction"] == "PASS"
    assert "Late-Entry Cutoff" in res["reason"]
    print("✅ test_pure_ai_late_entry_cutoff PASSED")

if __name__ == "__main__":
    test_discounted_contract_dynamic_ratchet()
    test_standard_contract_ratchet()
    test_discounted_contract_no_premature_exit()
    test_p15_chop_late_entry_cutoff()
    test_pure_ai_late_entry_cutoff()
    print("\n🎉 ALL 5 UNIT TESTS PASSED SUCCESSFULLY!")
