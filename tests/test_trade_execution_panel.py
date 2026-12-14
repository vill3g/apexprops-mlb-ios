"""Regression tests for Trade Execution Panel backend routes in backend/auth/routes.py."""

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

import backend.auth.routes as routes
import backend.database.models as models
from backend.database.trade_store import TradeStore


@pytest.fixture
def isolated_routes_db(tmp_path, monkeypatch):
    db_file = str(tmp_path / "exec_panel_test.db")
    monkeypatch.setattr(models, "DB_PATH", db_file)
    monkeypatch.setattr(models, "DATA_DIR", str(tmp_path))
    models.init_db()
    with routes._force_ml_lock:
        routes._force_ml_last.clear()
    with routes._user_kt_lock:
        routes._user_kt_cache.clear()
    yield tmp_path


def _make_user(crypto_mode: str = "PAPER", trading_mode: str = "LIVE") -> dict:
    uid = models.create_user("execpanel_user", "pw-hash")
    conn = models.get_db_connection()
    try:
        conn.execute(
            """
            UPDATE users
            SET trading_mode = ?,
                crypto_trading_mode = ?,
                paper_balance = 500.0,
                trade_size_dollars = 25.0,
                paper_trade_size_dollars = 25.0,
                target_asset = 'BTC',
                trading_style = 'AUTO',
                signal_source = 'GEMINI_REASONING'
            WHERE id = ?
            """,
            (trading_mode, crypto_mode, uid),
        )
        conn.commit()
    finally:
        conn.close()
    return models.get_user_by_id(uid)


def _active_market(ticker: str = "KXETH15M-26NOV140400-00", yes_ask: float = 0.55, no_ask: float = 0.47) -> dict:
    close_iso = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    return {
        "ticker": ticker,
        "status": "active",
        "yes_ask": yes_ask,
        "yes_bid": round(yes_ask - 0.02, 2),
        "no_ask": no_ask,
        "no_bid": round(no_ask - 0.02, 2),
        "close_time": close_iso,
        "target_price": 3200.0,
    }


def test_manual_trade_respects_crypto_mode_paper_even_when_trading_mode_live(isolated_routes_db, monkeypatch):
    user = _make_user(crypto_mode="PAPER", trading_mode="LIVE")
    mkt = _active_market("KXETH15M-26NOV140400-00", yes_ask=0.50, no_ask=0.52)
    monkeypatch.setattr(routes, "get_kalshi_15m_market", lambda **kw: mkt)

    sim_kt = MagicMock()
    sim_kt.place_order.return_value = {"success": True, "filled_price": 0.50, "count": 10}
    monkeypatch.setattr("backend.btc.kalshi_trader.kalshi_trader", sim_kt)

    res = routes.manual_trade(routes.ManualTradeRequest(direction="yes", amount_dollars=10.0, asset="eth"), current_user=user)
    assert res["success"] is True
    assert res["trade"]["mode"] == "PAPER"
    assert res["trade"]["asset"] == "ETH"
    assert res["trade"]["count"] == 10
    sim_kt.place_order.assert_called_once()
    assert sim_kt.place_order.call_args.kwargs["dry_run"] is True
    assert sim_kt.place_order.call_args.kwargs["is_manual"] is True


def test_force_ml_uses_requested_asset_parallel_fetch_and_returns_trade(isolated_routes_db, monkeypatch):
    user = _make_user(crypto_mode="PAPER", trading_mode="LIVE")
    seen = {}

    def fake_analysis(asset="BTC", timeframe="15m"):
        seen["analysis_asset"] = asset
        return None, {"target_benchmark": {"next_contract_forecast": {"direction": "YES"}}}

    def fake_mkt(**kw):
        seen["series_ticker"] = kw.get("series_ticker")
        return _active_market("KXETH15M-26NOV140400-00", yes_ask=0.50, no_ask=0.52)

    monkeypatch.setattr(routes, "get_cached_btc_analysis", fake_analysis)
    monkeypatch.setattr(routes, "get_kalshi_15m_market", fake_mkt)
    import pandas as pd
    df_up = pd.DataFrame({
        "high": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0, 110.0],
        "low": [98.0, 99.0, 100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 108.0],
        "close": [99.0, 100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 109.0]
    })
    monkeypatch.setattr("backend.engine.multi_asset_fetcher.fetch_asset_candles", lambda *a, **kw: df_up)

    res = routes.force_ml_trade(routes.ForceMLTradeRequest(asset="ETH"), current_user=user)
    assert res["success"] is True
    assert seen["analysis_asset"] == "ETH"
    assert seen["series_ticker"] == "KXETH15M"
    assert res["asset"] == "ETH"
    assert res["trade"]["asset"] == "ETH"
    assert res["trade"]["mode"] == "PAPER"
    assert res["trade"]["strike"] == 3200.0


def test_force_ml_clears_lock_on_validation_error(isolated_routes_db, monkeypatch):
    user = _make_user(crypto_mode="PAPER", trading_mode="LIVE")
    monkeypatch.setattr(routes, "get_cached_btc_analysis", lambda **kw: (None, {"target_benchmark": {"next_contract_forecast": {"direction": "YES"}}}))
    monkeypatch.setattr(routes, "get_kalshi_15m_market", lambda **kw: _active_market(yes_ask=0.99, no_ask=0.02))
    user["paper_trade_size_dollars"] = 0.50  # below 0.99 price -> raises 400 before order

    with pytest.raises(routes.HTTPException) as exc:
        routes.force_ml_trade(routes.ForceMLTradeRequest(asset="BTC"), current_user=user)
    assert exc.value.status_code == 400
    assert user["id"] not in routes._force_ml_last


def test_force_ml_places_trade_in_direction_indicators_lean_without_blocking(isolated_routes_db, monkeypatch):
    user = _make_user(crypto_mode="PAPER", trading_mode="LIVE")
    monkeypatch.setattr(routes, "get_cached_btc_analysis", lambda **kw: (None, {"target_benchmark": {"next_contract_forecast": {"direction": "YES"}}}))
    monkeypatch.setattr(routes, "get_kalshi_15m_market", lambda **kw: _active_market(yes_ask=0.50, no_ask=0.52))

    res = routes.force_ml_trade(routes.ForceMLTradeRequest(asset="BTC"), current_user=user)
    assert res["success"] is True
    assert res["side"] == "YES"
    assert res["success"] is True
    assert res["side"] == "YES"


def test_reverse_trade_respects_asset_and_mode_and_preserves_sports(isolated_routes_db, monkeypatch):
    user = _make_user(crypto_mode="PAPER", trading_mode="LIVE")
    uid = user["id"]

    # Insert an open ETH PAPER crypto trade and an open LIVE sports trade
    TradeStore.insert_trade(uid, {
        "id": "eth-paper-1",
        "ticker": "KXETH15M-26NOV140400-00",
        "asset": "ETH",
        "side": "YES",
        "direction": "YES",
        "entry_price": 0.50,
        "count": 10,
        "mode": "PAPER",
        "status": "OPEN",
        "timestamp": "2026-11-14T03:40:00-05:00",
    })
    TradeStore.insert_trade(uid, {
        "id": "mlb-live-1",
        "ticker": "KXMLB-26NOV14-NYYBOS",
        "side": "YES",
        "direction": "YES",
        "entry_price": 0.55,
        "count": 5,
        "mode": "LIVE",
        "status": "OPEN",
        "timestamp": "2026-11-14T03:41:00-05:00",
    })

    mkt = _active_market("KXETH15M-26NOV140400-00", yes_ask=0.52, no_ask=0.50)
    monkeypatch.setattr(routes, "get_kalshi_15m_market", lambda **kw: mkt)
    monkeypatch.setattr(routes, "KalshiTrader", lambda *a, **kw: MagicMock(get_market_quote=lambda t: {"success": False}, get_market_result=lambda t: {"success": False}))

    res = routes.reverse_trade(routes.ReverseTradeRequest(asset="ETH"), current_user=user)
    assert res["success"] is True
    assert res["side"] == "NO"
    assert res["asset"] == "ETH"
    assert res["trade"]["mode"] == "PAPER"
    assert res["trade"]["direction"] == "NO"

    open_after = TradeStore.get_open_trades(uid)
    open_ids = {t["id"] for t in open_after}
    assert "eth-paper-1" not in open_ids
    assert "mlb-live-1" in open_ids
    assert res["trade"]["id"] in open_ids


def test_close_all_live_does_not_double_count_closed_count(isolated_routes_db, monkeypatch):
    user = _make_user(crypto_mode="LIVE", trading_mode="LIVE")
    user["kalshi_key_id"] = "k-123"
    user["kalshi_priv_key_encrypted"] = "enc-abc"
    uid = user["id"]

    TradeStore.insert_trade(uid, {
        "id": "btc-live-1",
        "ticker": "KXBTC15M-26NOV140400-00",
        "side": "YES",
        "direction": "YES",
        "entry_price": 0.50,
        "count": 10,
        "mode": "LIVE",
        "status": "OPEN",
        "timestamp": "2026-11-14T03:40:00-05:00",
    })

    fake_kt = MagicMock()
    fake_kt.is_authenticated.return_value = True
    fake_kt.get_positions.return_value = {"success": True, "positions": [{"ticker": "KXBTC15M-26NOV140400-00", "position": 10}]}
    fake_kt._extract_side_position.side_effect = lambda p, s: 10 if s == "YES" else 0
    fake_kt.close_position.return_value = {"success": True, "exit_price": 0.62}

    monkeypatch.setattr(routes, "decrypt_kalshi_key", lambda *a: "FAKE_PEM")
    monkeypatch.setattr(routes, "KalshiTrader", lambda **kw: fake_kt)

    res = routes.close_all_trades(current_user=user)
    assert res["success"] is True
    assert res["closed_count"] == 1
    assert TradeStore.get_open_trades(uid) == []
