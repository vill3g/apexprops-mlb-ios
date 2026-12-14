"""Regression tests for saas_settler pin-risk hijack & breakeven shield fresh-quote fixes."""

from datetime import datetime, timedelta, timezone
import uuid
from unittest.mock import patch

import pytest

import backend.database.models as models
from backend.database.trade_store import TradeStore
import backend.saas_settler as settler


@pytest.fixture
def isolated_settler_db(tmp_path, monkeypatch):
    """Run settler tests against an isolated SQLite DB so live users.db is untouched."""
    db_file = str(tmp_path / "test_users.db")
    data_dir = str(tmp_path)
    monkeypatch.setattr(models, "DB_PATH", db_file)
    monkeypatch.setattr(models, "DATA_DIR", data_dir)
    monkeypatch.setattr(settler, "DATA_DIR", data_dir)
    models.init_db()
    settler.clear_unresolved_settlement_cache()
    settler.reset_incubator_settle_throttle()
    yield tmp_path


def _create_pure_ai_user(take_profit_enabled: int = 0, ai_dynamic_exits_enabled: int = 1):
    uid = models.create_user(f"test_pin_{uuid.uuid4().hex[:8]}", "pw-hash")
    user = {
        "id": uid,
        "username": f"user_{uid}",
        "trading_mode": "PAPER",
        "crypto_trading_mode": "PAPER",
        "ai_enabled": 1,
        "pure_ai_mode": 1,
        "ai_dynamic_exits_enabled": ai_dynamic_exits_enabled,
        "take_profit_enabled": take_profit_enabled,
        "take_profit_pct": 50.0,
        "stop_loss_enabled": 0,
        "stop_loss_pct": 50.0,
        "trailing_stop_enabled": 0,
        "second_entry_enabled": 0,
    }
    return uid, user


def _insert_open_trade(uid: int, ticker: str, side: str, entry: float, max_seen_bid: float, age_sec: float = 300.0):
    now = datetime.now(timezone.utc)
    opened_dt = now - timedelta(seconds=age_sec)
    trade = {
        "id": f"t_{uuid.uuid4().hex[:10]}",
        "ticker": ticker,
        "side": side,
        "direction": side,
        "entry_price": entry,
        "count": 10,
        "status": "OPEN",
        "mode": "PAPER",
        "trade_mode": "PAPER",
        "pure_ai_mode": 1,
        "max_seen_bid": max_seen_bid,
        "min_seen_bid": entry,
        "timestamp": opened_dt.isoformat(),
    }
    TradeStore.insert_trade(uid, trade)
    return trade


def _near_expiry_market(ticker: str, yes_bid: float, no_bid: float, secs_left: int = 60, floor_strike: float = 70000.0):
    now_dt = datetime.now(timezone.utc)
    exp_dt = now_dt + timedelta(seconds=secs_left)
    exp_iso = exp_dt.isoformat()
    return {
        "ticker": ticker,
        "status": "active",
        "yes_bid": yes_bid,
        "yes_ask": round(min(0.99, yes_bid + 0.02), 2),
        "no_bid": no_bid,
        "no_ask": round(min(0.99, no_bid + 0.02), 2),
        "target_price": floor_strike,
        "strike_price": floor_strike,
        "floor_strike": floor_strike,
        "close_time": exp_iso,
        "expiration_time": exp_iso,
        "close_epoch_ms": int(exp_dt.timestamp() * 1000),
        "server_now_ms": int(now_dt.timestamp() * 1000),
    }


def _run_settler_pass(user, market, fresh, close_price: float, secs_left: int = 60, spot_price: float = 70005.0):
    close_epoch = datetime.now(timezone.utc).timestamp() + secs_left
    with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
         patch("backend.saas_settler.get_kalshi_15m_market", return_value=market), \
         patch("backend.saas_settler._fresh_quote", return_value=fresh), \
         patch("backend.saas_settler.credit_user_paper_balance"), \
         patch("backend.saas_settler.settle_incubator_trades_async"), \
         patch("backend.btc.market_results.market_close_epoch", return_value=close_epoch), \
         patch("backend.btc.data_fetcher.get_btc_ticker", return_value={"price": spot_price}), \
         patch("backend.btc.kalshi_trader.kalshi_trader.close_position",
               return_value={"success": True, "filled_count": 10, "exit_price": close_price, "source": "paper"}):
        settler._settle_saas_trades_pass()


def test_pin_risk_does_not_hijack_pure_ai_high_water_harvest(isolated_settler_db):
    """
    When ai_dynamic_exits_enabled=1 and take_profit_enabled=0, near-expiry pin risk
    must NOT hijack trigger_exit with TAKE_PROFIT_PIN_RISK (which previously blocked
    evaluate_ai_dynamic_exits and then aborted at fresh-quote confirmation).
    """
    uid, user = _create_pure_ai_user(take_profit_enabled=0, ai_dynamic_exits_enabled=1)
    ticker = "KXBTC15M-PINRISK-HWL"
    _insert_open_trade(uid, ticker, side="YES", entry=0.50, max_seen_bid=0.94, age_sec=780.0)

    market = _near_expiry_market(ticker, yes_bid=0.80, no_bid=0.18, secs_left=60, floor_strike=70000.0)
    fresh = {
        "success": True,
        "ticker": ticker,
        "yes_bid": 0.80,
        "yes_ask": 0.82,
        "no_bid": 0.18,
        "no_ask": 0.20,
    }
    _run_settler_pass(user, market, fresh, close_price=0.80, secs_left=60, spot_price=70005.0)

    trades = TradeStore.get_recent_trades(uid)
    assert len(trades) == 1
    ct = trades[0]
    assert ct["status"] == "CLOSED"
    assert "TAKE_PROFIT" not in (ct.get("exit_reason") or "")
    assert "AI_HARVEST_HIGH_WATER_LOCK" in (ct.get("exit_reason") or "")
    assert 0.77 <= ct["exit_price"] <= 0.80


def test_pin_risk_does_not_hijack_max_parity_exit(isolated_settler_db):
    """At bid >= $0.96 near expiry with tp_enabled=0, AI_HARVEST_MAX_PARITY closes cleanly."""
    uid, user = _create_pure_ai_user(take_profit_enabled=0, ai_dynamic_exits_enabled=1)
    ticker = "KXBTC15M-PINRISK-PARITY"
    _insert_open_trade(uid, ticker, side="YES", entry=0.56, max_seen_bid=0.97, age_sec=750.0)

    market = _near_expiry_market(ticker, yes_bid=0.96, no_bid=0.02, secs_left=90, floor_strike=70000.0)
    fresh = {
        "success": True,
        "ticker": ticker,
        "yes_bid": 0.96,
        "yes_ask": 0.98,
        "no_bid": 0.02,
        "no_ask": 0.04,
    }
    _run_settler_pass(user, market, fresh, close_price=0.96, secs_left=90, spot_price=70005.0)

    trades = TradeStore.get_recent_trades(uid)
    assert len(trades) == 1
    ct = trades[0]
    assert ct["status"] == "CLOSED"
    assert "TAKE_PROFIT" not in (ct.get("exit_reason") or "")
    assert "AI_HARVEST_MAX_PARITY" in (ct.get("exit_reason") or "")


def test_breakeven_shield_blocks_negative_net_and_confirms_profitable_pullback(isolated_settler_db):
    """
    Updated policy (#12 / 19:00:13 fee-leak fix): AI_HARVEST_BREAKEVEN_SHIELD must NEVER
    realize a net loss after Kalshi taker fees and PAPER latency tax.
    A gapped-down bid below breakeven ($0.47 on $0.50 entry) must hold, while a pullback
    into the profitable shield band ($0.56 on $0.50 entry, x10) exits with net_pnl > $0.
    """
    uid, user = _create_pure_ai_user(take_profit_enabled=0, ai_dynamic_exits_enabled=1)
    ticker = "KXBTC15M-BREAKEVEN-SHIELD"
    _insert_open_trade(uid, ticker, side="NO", entry=0.50, max_seen_bid=0.78, age_sec=500.0)

    # Phase 1: Gapped-down bid ($0.47 < $0.50 entry) must NOT trigger BREAKEVEN_SHIELD loss
    market_gap = _near_expiry_market(ticker, yes_bid=0.51, no_bid=0.47, secs_left=200, floor_strike=70000.0)
    fresh_gap = {
        "success": True,
        "ticker": ticker,
        "yes_bid": 0.52,
        "yes_ask": 0.54,
        "no_bid": 0.46,
        "no_ask": 0.48,
    }
    _run_settler_pass(user, market_gap, fresh_gap, close_price=0.46, secs_left=200, spot_price=70005.0)
    assert len(TradeStore.get_open_trades(uid)) == 1

    # Phase 2: Pullback inside strictly profitable shield band ($0.56 bid <= $0.58 floor, > min fee+tax bid)
    market_ok = _near_expiry_market(ticker, yes_bid=0.42, no_bid=0.56, secs_left=200, floor_strike=70000.0)
    fresh_ok = {
        "success": True,
        "ticker": ticker,
        "yes_bid": 0.42,
        "yes_ask": 0.44,
        "no_bid": 0.56,
        "no_ask": 0.58,
    }
    _run_settler_pass(user, market_ok, fresh_ok, close_price=0.55, secs_left=200, spot_price=70005.0)

    trades = TradeStore.get_recent_trades(uid)
    assert len(trades) == 1
    ct = trades[0]
    assert ct["status"] == "CLOSED"
    assert "BREAKEVEN_SHIELD" in (ct.get("exit_reason") or "")
    assert ct["exit_price"] == 0.55
    assert float(ct["pnl"]) > 0.0


def test_mid_high_75c_peak_triggers_breakeven_shield_and_82c_tightens_ratchet():
    from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits

    # #14136 + fee+latency fix: $0.61 entry peaks at $0.75 (+0.14 gain) -> protects at $0.67 (count=1)
    # or $0.66 (count=10, where post-fee net_pnl > $0); zero-net $0.66 at count=1 is blocked.
    res_zero_net = evaluate_ai_dynamic_exits(
        trade={"entry_price": 0.61, "count": 1, "direction": "NO", "side": "NO", "ticker": "KXBTC15M-TEST", "asset": "BTC"},
        current_bid=0.66,
        current_ask=0.68,
        spot_price=70000.0,
        strike_price=70000.0,
        seconds_left=400,
        asset="BTC",
        max_seen_bid=0.75,
        trade_age_seconds=300.0,
    )
    assert res_zero_net["should_close"] is False

    res_shield = evaluate_ai_dynamic_exits(
        trade={"entry_price": 0.61, "count": 10, "direction": "NO", "side": "NO", "ticker": "KXBTC15M-TEST", "asset": "BTC"},
        current_bid=0.66,
        current_ask=0.68,
        spot_price=70000.0,
        strike_price=70000.0,
        seconds_left=400,
        asset="BTC",
        max_seen_bid=0.75,
        trade_age_seconds=300.0,
    )
    assert res_shield["should_close"] is True
    assert "AI_HARVEST_BREAKEVEN_SHIELD" in res_shield["reason"]

    # #14142 regression: $0.59 entry peaks at $0.82 (+0.23 gain) -> tightens to $0.06 trail ($0.76 floor)
    res_ratchet = evaluate_ai_dynamic_exits(
        trade={"entry_price": 0.59, "direction": "NO", "side": "NO", "ticker": "KXBTC15M-TEST", "asset": "BTC"},
        current_bid=0.76,
        current_ask=0.78,
        spot_price=69980.0,
        strike_price=70000.0,
        seconds_left=400,
        asset="BTC",
        max_seen_bid=0.82,
        trade_age_seconds=300.0,
    )
    assert res_ratchet["should_close"] is True
    assert "AI_HARVEST_SOLID_WIN_RATCHET" in res_ratchet["reason"]


def test_fast_exit_check_wakes_settler_on_75c_peak_pullback(isolated_settler_db):
    import backend.saas_settler as settler
    from unittest.mock import patch

    uid, user = _create_pure_ai_user(take_profit_enabled=0, ai_dynamic_exits_enabled=1)
    ticker = "KXBTC15M-FAST-75C-SHIELD"
    _insert_open_trade(uid, ticker, side="NO", entry=0.61, max_seen_bid=0.75, age_sec=120.0)
    market = _near_expiry_market(ticker, yes_bid=0.33, no_bid=0.66, secs_left=780, floor_strike=70000.0)
    with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
         patch("backend.saas_settler.get_kalshi_15m_market", return_value=market), \
         patch("backend.saas_settler.settle_saas_trades") as mock_settle:
        hits = settler.fast_exit_check()
        assert hits == 1
        mock_settle.assert_called_once_with(blocking=False)


def test_mid_high_75c_shield_covers_12c_peak_gain_and_float_boundary():
    from backend.btc.auto_executor.remediations import evaluate_mid_peak_harvester

    # #14156 + fee-leak fix: +3c ($0.63 -> $0.66) is net-negative after Kalshi fees + tax and MUST NOT close;
    # profitable +6c pullback ($0.69) arms BREAKEVEN_SHIELD cleanly.
    assert evaluate_mid_peak_harvester(entry_price=0.63, current_bid=0.66, max_peak=0.76, count=10) is None
    res_14156 = evaluate_mid_peak_harvester(entry_price=0.63, current_bid=0.69, max_peak=0.76, count=10)
    assert res_14156 is not None and res_14156["should_close"] is True
    assert "AI_HARVEST_BREAKEVEN_SHIELD" in res_14156["reason"]

    # Exact 12c float boundary ($0.76 - $0.64 in IEEE-754) arms shield at $0.69 for count=10 (+$0.07 net)
    # and $0.70 for count=1 (+$0.01 net), while refusing zero-net $0.69 at count=1.
    assert evaluate_mid_peak_harvester(entry_price=0.64, current_bid=0.69, max_peak=0.76, count=1) is None
    res_12c_c10 = evaluate_mid_peak_harvester(entry_price=0.64, current_bid=0.69, max_peak=0.76, count=10)
    assert res_12c_c10 is not None and res_12c_c10["should_close"] is True
    assert "AI_HARVEST_BREAKEVEN_SHIELD" in res_12c_c10["reason"]
    res_12c_c1 = evaluate_mid_peak_harvester(entry_price=0.64, current_bid=0.70, max_peak=0.76, count=1)
    assert res_12c_c1 is not None and "AI_HARVEST_BREAKEVEN_SHIELD" in res_12c_c1["reason"]

    # Guardrail: small +$0.07 pop ($0.68 -> $0.75) should NOT prematurely fire Breakeven Shield
    assert evaluate_mid_peak_harvester(entry_price=0.68, current_bid=0.72, max_peak=0.75) is None


def test_solid_win_ratchet_enforces_fee_floor_and_widens_when_solid_itm(isolated_settler_db):
    from backend.btc.auto_executor.remediations import evaluate_mid_peak_harvester

    # Tier 2 ratchet rejects thin < +8c exit (+7c between shield $0.69 and min_exit $0.72)
    assert evaluate_mid_peak_harvester(entry_price=0.64, current_bid=0.71, max_peak=0.80, is_solid_itm=False) is None
    # On deep $0.85 reversal back to $0.59 (+7c), Tier 2 skips SOLID_WIN_RATCHET and Tier 2.5 BREAKEVEN_SHIELD catches it
    res_shield = evaluate_mid_peak_harvester(entry_price=0.52, current_bid=0.59, max_peak=0.85, is_solid_itm=False)
    assert res_shield is not None and "BREAKEVEN_SHIELD" in res_shield["reason"]
    # Same entry at +9c ($0.61) still exits on thin cushion, whereas is_solid_itm gives wider $0.08 trail
    assert evaluate_mid_peak_harvester(entry_price=0.59, current_bid=0.76, max_peak=0.82, is_solid_itm=False) is not None
    assert evaluate_mid_peak_harvester(entry_price=0.59, current_bid=0.76, max_peak=0.82, is_solid_itm=True) is None

    # Settler must skip closing AI_HARVEST_SOLID_WIN_RATCHET in PAPER mode when paper_exit_price would net <= $0
    uid, user = _create_pure_ai_user(take_profit_enabled=0, ai_dynamic_exits_enabled=1)
    ticker = "KXBTC15M-FEE-LEAK"
    _insert_open_trade(uid, ticker, side="YES", entry=0.52, max_seen_bid=0.85, age_sec=300.0)
    market = _near_expiry_market(ticker, yes_bid=0.79, no_bid=0.19, secs_left=400, floor_strike=70000.0)
    fresh = {"success": True, "ticker": ticker, "yes_bid": 0.79, "yes_ask": 0.81, "no_bid": 0.19, "no_ask": 0.21}
    with patch("backend.btc.kalshi_trader.paper_exit_price", return_value=0.53):
        _run_settler_pass(user, market, fresh, close_price=0.53, secs_left=400, spot_price=70010.0)
    assert len(TradeStore.get_open_trades(uid)) == 1


def test_severe_structural_breakdown_fires_wick1_and_fast_wake(isolated_settler_db):
    from backend.btc.auto_executor.remediations import evaluate_ai_dynamic_exits, should_fast_wake_ai_stop

    # #14159-style breakdown ($41.61 deficit >= 1.5x $25 cushion and -39% drawdown): exits immediately on wick #1
    trade = {"entry_price": 0.64, "direction": "YES", "side": "YES", "ticker": "KXBTC15M-TEST", "asset": "BTC"}
    res = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.39,
        current_ask=0.41,
        spot_price=69958.0,
        strike_price=70000.0,
        seconds_left=400,
        asset="BTC",
        max_seen_bid=0.65,
        trade_age_seconds=120.0,
    )
    assert res["should_close"] is True
    assert "AI_STRUCTURAL_STOP" in res["reason"]
    assert trade["ai_sl_wick_count"] == 1

    # fast_exit_check helper wakes on spot deficit >= $25 and -39% drop, stays silent if ITM in spot
    assert should_fast_wake_ai_stop(trade, "YES", 0.64, 0.39, 0.41, 0.65, 69958.0, 70000.0, 120.0) is True
    assert should_fast_wake_ai_stop(trade, "YES", 0.64, 0.39, 0.41, 0.65, 70005.0, 70000.0, 120.0) is False


def test_catastrophe_disaster_stop_runs_even_when_static_sl_disabled(isolated_settler_db):
    uid, user = _create_pure_ai_user(take_profit_enabled=0, ai_dynamic_exits_enabled=1)
    user["stop_loss_enabled"] = 0
    ticker = "KXBTC15M-DISASTER-DECOUPLED"
    _insert_open_trade(uid, ticker, side="NO", entry=0.54, max_seen_bid=0.58, age_sec=180.0)
    # BTC jumped $70 above strike (>= $55 disaster threshold for NO) and bid fell -44% to $0.30
    market = _near_expiry_market(ticker, yes_bid=0.68, no_bid=0.30, secs_left=350, floor_strike=70000.0)
    fresh = {"success": True, "ticker": ticker, "yes_bid": 0.68, "yes_ask": 0.70, "no_bid": 0.30, "no_ask": 0.32}
    with patch("backend.btc.kalshi_trader.paper_exit_price", return_value=0.30):
        _run_settler_pass(user, market, fresh, close_price=0.30, secs_left=350, spot_price=70070.0)

    closed = TradeStore.get_recent_trades(uid)
    assert len(closed) == 1
    assert closed[0]["status"] == "CLOSED"
    assert "AI_CATASTROPHE_DISASTER_STOP" in (closed[0].get("exit_reason") or "")
