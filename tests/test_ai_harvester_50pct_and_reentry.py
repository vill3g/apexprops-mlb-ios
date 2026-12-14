"""Regression tests for +50% AI Harvester profit target (capped at $0.90)
and confluence/corridor-gated same-interval second entries.
"""
import time
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import backend.saas_settler as settler
from backend.btc.auto_executor.remediations import (
    classify_exit_for_reentry,
    evaluate_ai_dynamic_exits,
    evaluate_second_entry_gate,
    get_ai_harvest_profit_target,
)
from backend.btc.auto_executor.shared import (
    _user_last_traded_cache,
    _user_last_traded_lock,
)
from backend.database import models, order_intents
from backend.database.trade_store import TradeStore


BTC_TICKER = "KXBTC15M-26NOV132015-15"


def _active_market(ticker: str = BTC_TICKER, *, yes_bid: float = 0.50, yes_ask: float = 0.52,
                   no_bid: float = 0.46, no_ask: float = 0.48, spot: float = 90100.0,
                   strike: float = 90000.0, seconds_left: int = 420) -> dict:
    exp_iso = (datetime.now(timezone.utc) + timedelta(seconds=seconds_left)).isoformat()
    return {
        "ticker": ticker,
        "status": "active",
        "yes_bid": yes_bid,
        "yes_ask": yes_ask,
        "no_bid": no_bid,
        "no_ask": no_ask,
        "price": spot,
        "spot": spot,
        "strike_price": strike,
        "floor_strike": strike,
        "expiration_time": exp_iso,
        "close_time": exp_iso,
        "seconds_left": seconds_left,
    }


def _create_test_user(*, second_entry_enabled: int = 1, reentry_after_stop_loss: int = 0,
                      pure_ai_mode: int = 1, ai_dynamic_exits_enabled: int = 1,
                      stop_loss_enabled: int = 0, second_entry_max_ask: float = 0.62) -> dict:
    uid = models.create_user(f"test_ai50_{uuid.uuid4().hex[:8]}", "hash")
    models.update_user_config(
        uid,
        trade_size_dollars=50.0,
        paper_trade_size_dollars=50.0,
        stop_loss_pct=55.0,
        stop_loss_enabled=bool(stop_loss_enabled),
        take_profit_pct=50.0,
        take_profit_enabled=True,
        second_entry_enabled=bool(second_entry_enabled),
        second_entry_max_ask=second_entry_max_ask,
        reentry_after_stop_loss=bool(reentry_after_stop_loss),
    )
    models.update_user_pure_ai_mode(uid, bool(pure_ai_mode))
    models.update_user_paper_balance(uid, 500.0)
    conn = models.get_db_connection()
    conn.execute(
        """
        UPDATE users
        SET ai_dynamic_exits_enabled = ?,
            is_active = 1
        WHERE id = ?
        """,
        (int(ai_dynamic_exits_enabled), uid),
    )
    conn.commit()
    return models.get_user_by_id(uid)


def _deactivate_test_user(uid: int) -> None:
    conn = models.get_db_connection()
    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (uid,))
    conn.commit()


def _insert_open_btc_trade(uid: int, *, entry_price: float = 0.50, count: int = 50,
                           side: str = "YES", max_seen_bid: float = 0.50,
                           strike: float = 90000.0) -> dict:
    ts = (datetime.now(timezone.utc) - timedelta(seconds=240)).isoformat()
    trade = {
        "id": f"t_{uuid.uuid4().hex[:10]}",
        "ticker": BTC_TICKER,
        "asset": "BTC",
        "side": side,
        "direction": "ABOVE" if side == "YES" else "BELOW",
        "entry_price": entry_price,
        "max_seen_bid": max_seen_bid,
        "count": count,
        "status": "OPEN",
        "mode": "PAPER",
        "trading_mode": "PAPER",
        "pure_ai_mode": True,
        "trading_style": "PURE_AI",
        "reason": "PURE_AI test trade",
        "strike": strike,
        "pnl": 0.0,
        "timestamp": ts,
        "created_at": time.time() - 240.0,
    }
    TradeStore.insert_trade(uid, trade)
    return trade


def test_profit_target_50pct_formula_and_90c_cap():
    assert get_ai_harvest_profit_target(0.45) == 0.675
    assert get_ai_harvest_profit_target(0.50) == 0.75
    assert get_ai_harvest_profit_target(0.58) == 0.87
    assert get_ai_harvest_profit_target(0.60) == 0.90
    assert get_ai_harvest_profit_target(0.66) == 0.90
    assert get_ai_harvest_profit_target(0.70) == 0.90


def test_evaluate_ai_dynamic_exits_50pct_target_low_mid_high_entries():
    # Entry $0.50 -> holds at $0.74 (even deep ITM), harvests at $0.75 (+50%)
    trade_50 = {"entry_price": 0.50, "direction": "ABOVE", "side": "YES", "pure_ai_mode": True, "max_seen_bid": 0.74}
    hold_74 = evaluate_ai_dynamic_exits(trade_50, 0.74, 0.76, 90120.0, 90000.0, 360, asset="BTC", max_seen_bid=0.74)
    assert hold_74["should_close"] is False

    trade_50["max_seen_bid"] = 0.75
    hit_75 = evaluate_ai_dynamic_exits(trade_50, 0.75, 0.77, 90120.0, 90000.0, 360, asset="BTC", max_seen_bid=0.75)
    assert hit_75["should_close"] is True
    assert hit_75["reason"].startswith("AI_HARVEST_50PCT_TARGET")
    assert hit_75["exit_price"] == 0.75

    # Entry $0.58 -> harvests at $0.87 (+50%)
    trade_58 = {"entry_price": 0.58, "direction": "ABOVE", "side": "YES", "pure_ai_mode": True, "max_seen_bid": 0.87}
    hit_87 = evaluate_ai_dynamic_exits(trade_58, 0.87, 0.89, 90100.0, 90000.0, 360, asset="BTC", max_seen_bid=0.87)
    assert hit_87["should_close"] is True
    assert hit_87["reason"].startswith("AI_HARVEST_50PCT_TARGET")
    assert hit_87["exit_price"] == 0.87

    # Entry $0.66 -> capped at $0.90 (holds $0.89, exits $0.90)
    trade_66 = {"entry_price": 0.66, "direction": "ABOVE", "side": "YES", "pure_ai_mode": True, "max_seen_bid": 0.89}
    hold_89 = evaluate_ai_dynamic_exits(trade_66, 0.89, 0.91, 90100.0, 90000.0, 360, asset="BTC", max_seen_bid=0.89)
    assert hold_89["should_close"] is False
    trade_66["max_seen_bid"] = 0.90
    hit_90 = evaluate_ai_dynamic_exits(trade_66, 0.90, 0.92, 90100.0, 90000.0, 360, asset="BTC", max_seen_bid=0.90)
    assert hit_90["should_close"] is True
    assert hit_90["reason"].startswith("AI_HARVEST_50PCT_TARGET")
    assert hit_90["exit_price"] == 0.90

    # Tier 1 High-Water Lock ($0.94 -> $0.80) retains priority when already past peak
    trade_hw = {"entry_price": 0.50, "direction": "ABOVE", "side": "YES", "pure_ai_mode": True, "max_seen_bid": 0.94}
    hw_res = evaluate_ai_dynamic_exits(trade_hw, 0.80, 0.82, 90120.0, 90000.0, 360, asset="BTC", max_seen_bid=0.94)
    assert hw_res["should_close"] is True
    assert hw_res["reason"].startswith("AI_HARVEST_HIGH_WATER_LOCK")


def test_classify_exit_for_reentry_cases():
    assert classify_exit_for_reentry("AI_HARVEST_50PCT_TARGET (+50.0%)", 12.0)["is_profit_harvest"] is True
    assert classify_exit_for_reentry("AI_HARVEST_50PCT_TARGET (+0.0%)", 0.0)["is_profit_harvest"] is False

    shield = classify_exit_for_reentry("AI_HARVEST_BREAKEVEN_SHIELD (saved)", 0.50)
    assert shield["is_defensive_shield"] is True
    assert shield["is_profit_harvest"] is False

    for stop_reason in (
        "AI_STRUCTURAL_STOP (-38.0%)",
        "AI_CATASTROPHE_DISASTER_STOP (-42.0%)",
        "AI_POST_EXPANSION_REVERSAL_STOP (-31.0%)",
        "STOP_LOSS (-45.0%)",
        "PRE_SETTLEMENT_SALVAGE_GUARD",
    ):
        cls = classify_exit_for_reentry(stop_reason, -18.0)
        assert cls["is_stop_exit"] is True
        assert cls["is_profit_harvest"] is False

    trail = classify_exit_for_reentry("TRAILING_STOP (+28.0%)", 14.0)
    assert trail["is_stop_exit"] is False
    assert trail["is_profit_harvest"] is True

    manual = classify_exit_for_reentry("MANUAL_CLOSE", 10.0)
    assert manual["is_manual_close"] is True
    assert manual["is_profit_harvest"] is False


def test_second_entry_gate_post_harvest_and_stop_lockouts():
    harvest_trade = {"side": "YES", "entry_price": 0.50, "exit_price": 0.75, "exit_reason": "AI_HARVEST_50PCT_TARGET (+50.0%)", "pnl": 11.80}

    # Valid continuation pullback: ask $0.58 (>=5c pullback, in $0.45-$0.62, >=3.5m left, DCS +1.5, CVD +10)
    ok_res = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.58, sec_left=360,
        last_trade=harvest_trade, dc_score=1.5, cvd_acceleration=10.0,
    )
    assert ok_res["allowed"] is True

    # Valid AI reversal after profitable harvest
    flip_res = evaluate_second_entry_gate(
        side="NO", entry_num=2, market_price=0.56, sec_left=360,
        last_trade=harvest_trade, dc_score=-2.0, cvd_acceleration=-8.0,
    )
    assert flip_res["allowed"] is True
    assert flip_res["is_reversal"] is True

    # Stopped / shield / manual trades block BOTH same-side and flip-side re-entries when reentry_after_stop_loss=False
    for blocked_reason, blocked_pnl in (
        ("AI_STRUCTURAL_STOP (-38.0%)", -19.0),
        ("AI_CATASTROPHE_DISASTER_STOP (-42.0%)", -21.0),
        ("AI_POST_EXPANSION_REVERSAL_STOP (-30.0%)", -15.0),
        ("STOP_LOSS (-45.0%)", -22.5),
        ("AI_HARVEST_BREAKEVEN_SHIELD (saved)", 0.25),
        ("MANUAL_CLOSE", 10.0),
    ):
        prior = {"side": "YES", "entry_price": 0.50, "exit_price": 0.30, "exit_reason": blocked_reason, "pnl": blocked_pnl}
        same = evaluate_second_entry_gate(side="YES", entry_num=2, market_price=0.52, sec_left=400, last_trade=prior, dc_score=2.0, cvd_acceleration=15.0)
        opp = evaluate_second_entry_gate(side="NO", entry_num=2, market_price=0.52, sec_left=400, last_trade=prior, dc_score=-2.0, cvd_acceleration=-15.0)
        assert same["allowed"] is False, blocked_reason
        assert opp["allowed"] is False, blocked_reason


def test_second_entry_gate_corridor_pullback_time_count_and_confluence():
    harvest_trade = {"side": "YES", "entry_price": 0.50, "exit_price": 0.60, "exit_reason": "AI_HARVEST_50PCT_TARGET", "pnl": 4.50}

    # Corridor $0.45-$0.62 enforced even if config passed higher reentry_max_ask=0.75
    hi = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.64, sec_left=400,
        last_trade={"side": "YES", "entry_price": 0.50, "exit_price": 0.75, "exit_reason": "AI_HARVEST_50PCT_TARGET", "pnl": 12.0},
        dc_score=2.0, cvd_acceleration=10.0, reentry_max_ask=0.75,
    )
    assert hi["allowed"] is False and hi["code"] == "OUTSIDE_REENTRY_CORRIDOR"

    lo = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.44, sec_left=400,
        last_trade=harvest_trade, dc_score=2.0, cvd_acceleration=10.0,
    )
    assert lo["allowed"] is False and lo["code"] == "OUTSIDE_REENTRY_CORRIDOR"

    # Pullback >= 5c required below harvest exit ($0.60 -> $0.56 blocked, $0.55 allowed)
    shallow = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.56, sec_left=400,
        last_trade=harvest_trade, dc_score=2.0, cvd_acceleration=10.0,
    )
    assert shallow["allowed"] is False and shallow["code"] == "PULLBACK_TOO_SHALLOW"

    exact_pb = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.55, sec_left=400,
        last_trade=harvest_trade, dc_score=2.0, cvd_acceleration=10.0,
    )
    assert exact_pb["allowed"] is True

    # Time left >= 210s (3.5m)
    late = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.52, sec_left=209,
        last_trade=harvest_trade, dc_score=2.0, cvd_acceleration=10.0,
    )
    assert late["allowed"] is False and late["code"] == "INSUFFICIENT_TIME_LEFT"

    # Max 2 trades per 15M candle
    third = evaluate_second_entry_gate(
        side="YES", entry_num=3, market_price=0.52, sec_left=400,
        last_trade=harvest_trade, dc_score=2.0, cvd_acceleration=10.0,
    )
    assert third["allowed"] is False and third["code"] == "MAX_ENTRIES_REACHED"

    # Open position in interval blocks concurrent 2nd entry
    open_blk = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.52, sec_left=400,
        last_trade=harvest_trade, dc_score=2.0, cvd_acceleration=10.0, has_open_prior=True,
    )
    assert open_blk["allowed"] is False and open_blk["code"] == "OPEN_POSITION_EXISTS"

    # Weak/opposing DCS blocks
    chop = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.52, sec_left=400,
        last_trade=harvest_trade, dc_score=0.2, cvd_acceleration=10.0,
    )
    assert chop["allowed"] is False and chop["code"] == "DCS_NOT_ALIGNED"

    # Opposing CVD acceleration blocks
    cvd_bad = evaluate_second_entry_gate(
        side="YES", entry_num=2, market_price=0.52, sec_left=400,
        last_trade=harvest_trade, dc_score=2.0, cvd_acceleration=-12.0,
    )
    assert cvd_bad["allowed"] is False and cvd_bad["code"] == "CVD_OPPOSING"


def test_settler_e2e_50pct_harvest_and_no_blind_reentry():
    user = _create_test_user(second_entry_enabled=1, reentry_after_stop_loss=0, pure_ai_mode=1)
    uid = user["id"]
    trade = _insert_open_btc_trade(uid, entry_price=0.50, count=50, side="YES", max_seen_bid=0.74)

    with _user_last_traded_lock:
        _user_last_traded_cache[(uid, "BTC")] = BTC_TICKER
    acc_key = order_intents.account_key_for_user(uid)
    order_intents.claim(acc_key, BTC_TICKER, "YES")

    sub_target_mkt = _active_market(yes_bid=0.74, yes_ask=0.76)
    hit_target_mkt = _active_market(yes_bid=0.75, yes_ask=0.77)
    try:
        # Sub-target $0.74 must NOT wake settler
        with patch.object(settler, "get_kalshi_15m_market", return_value=sub_target_mkt), \
             patch.object(settler, "get_all_active_users", return_value=[user]), \
             patch.object(settler, "settle_saas_trades") as mock_settle:
            assert settler.fast_exit_check() == 0
            mock_settle.assert_not_called()

        # Target hit $0.75 wakes settler
        trade["max_seen_bid"] = 0.75
        TradeStore.update_trade(trade["id"], {"max_seen_bid": 0.75})
        with patch.object(settler, "get_kalshi_15m_market", return_value=hit_target_mkt), \
             patch.object(settler, "get_all_active_users", return_value=[user]), \
             patch.object(settler, "settle_saas_trades") as mock_settle:
            assert settler.fast_exit_check() >= 1
            mock_settle.assert_called_once()

        # Premature fresh quote dip to $0.62 (< $0.75 - $0.02 = $0.73) must abort close
        stale_dip_mkt = _active_market(yes_bid=0.62, yes_ask=0.64)
        with patch.object(settler, "get_kalshi_15m_market", return_value=hit_target_mkt), \
             patch.object(settler, "get_all_active_users", return_value=[user]), \
             patch.object(settler, "_fresh_quote", return_value=stale_dip_mkt), \
             patch.object(settler, "trigger_saas_take_profit_reentry") as mock_blind_reentry:
            settler._settle_saas_trades_pass()
            still_open = [t for t in TradeStore.get_open_trades(uid) if t["id"] == trade["id"]]
            assert len(still_open) == 1
            mock_blind_reentry.assert_not_called()

        # Confirmed fresh quote $0.74 (>= $0.73) closes cleanly, clears lockout for broadcaster,
        # and does NOT call blind trigger_saas_take_profit_reentry inline!
        confirmed_mkt = _active_market(yes_bid=0.74, yes_ask=0.76)
        with patch.object(settler, "get_kalshi_15m_market", return_value=hit_target_mkt), \
             patch.object(settler, "get_all_active_users", return_value=[user]), \
             patch.object(settler, "_fresh_quote", return_value=confirmed_mkt), \
             patch.object(settler, "trigger_saas_take_profit_reentry") as mock_blind_reentry:
            settler._settle_saas_trades_pass()
            mock_blind_reentry.assert_not_called()

        closed = [t for t in TradeStore.get_recent_trades(uid, limit=5) if t["id"] == trade["id"]][0]
        assert closed["status"] == "CLOSED"
        assert closed["exit_reason"].startswith("AI_HARVEST_50PCT_TARGET")
        assert closed["pnl"] > 0.0
        with _user_last_traded_lock:
            assert (uid, "BTC") not in _user_last_traded_cache
    finally:
        TradeStore.close_if_open(uid, trade, {"exit_reason": "TEST_CLEANUP", "exit_price": 0.0, "pnl": 0.0})
        order_intents.release(acc_key, BTC_TICKER)
        with _user_last_traded_lock:
            _user_last_traded_cache.pop((uid, "BTC"), None)
        _deactivate_test_user(uid)


def test_settler_keeps_lockout_on_catastrophe_stop_when_sl_reentry_disabled():
    user = _create_test_user(second_entry_enabled=1, reentry_after_stop_loss=0, pure_ai_mode=1)
    uid = user["id"]
    trade = _insert_open_btc_trade(uid, entry_price=0.50, count=50, side="YES", max_seen_bid=0.50, strike=90000.0)

    with _user_last_traded_lock:
        _user_last_traded_cache[(uid, "BTC")] = BTC_TICKER

    # Spot dropped $100 below strike + bid crashed 40% ($0.50 -> $0.30) -> AI_CATASTROPHE_DISASTER_STOP
    stop_mkt = _active_market(yes_bid=0.30, yes_ask=0.32, spot=89900.0, strike=90000.0)
    try:
        with patch.object(settler, "get_kalshi_15m_market", return_value=stop_mkt), \
             patch.object(settler, "get_all_active_users", return_value=[user]), \
             patch.object(settler, "_fresh_quote", return_value=stop_mkt), \
             patch.object(settler, "_cached_spot_price", return_value=89900.0), \
             patch.object(settler, "trigger_saas_take_profit_reentry") as mock_blind_reentry:
            settler._settle_saas_trades_pass()
            mock_blind_reentry.assert_not_called()

        closed = [t for t in TradeStore.get_recent_trades(uid, limit=5) if t["id"] == trade["id"]][0]
        assert closed["status"] == "CLOSED"
        assert "STOP" in closed["exit_reason"]
        # Lockout must remain set after a stop loss when reentry_after_stop_loss=0
        with _user_last_traded_lock:
            assert _user_last_traded_cache.get((uid, "BTC")) == BTC_TICKER
    finally:
        TradeStore.close_if_open(uid, trade, {"exit_reason": "TEST_CLEANUP", "exit_price": 0.0, "pnl": 0.0})
        with _user_last_traded_lock:
            _user_last_traded_cache.pop((uid, "BTC"), None)
        _deactivate_test_user(uid)
