"""
Milestone M3 Test Suite: Market Data Ingestion, WebSockets, TWAP & Strike Selection.
Verifies all 9 remediation items specified in DISPATCH.md.
"""
import asyncio
import datetime
import math
import threading
import time
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest


# ─────────────────────────────────────────────────────────────────────────────
# 1. AutoExecutor Asset Countdown Rollover
# ─────────────────────────────────────────────────────────────────────────────
def test_auto_executor_countdown_asset_passed():
    """Verify saas_broadcaster passes self.asset to get_candle_countdown."""
    from backend.core.registry import get_auto_executor

    ae = get_auto_executor("ETH")
    ae.broadcast_trades = True
    ae._last_saas_eval_time = 0.0

    with patch("backend.btc.auto_executor.saas_broadcaster.is_market_open", return_value=True), \
         patch("backend.btc.auto_executor.saas_broadcaster.get_candle_countdown") as mock_countdown, \
         patch("backend.btc.auto_executor.saas_broadcaster.get_all_active_users", return_value=[]), \
         patch("backend.btc.kalshi_trader.kalshi_trader.get_active_15m_market", return_value=None):

        mock_countdown.return_value = {"seconds_left": 500}

        ae.evaluate_and_execute_saas_users()

        mock_countdown.assert_called_with(timeframe="15m", asset="ETH")


# ─────────────────────────────────────────────────────────────────────────────
# 2. Coinbase 4h Granularity HTTP 400 Elimination & Synthesis
# ─────────────────────────────────────────────────────────────────────────────
def test_coinbase_4h_candle_synthesis():
    """Verify Coinbase 4h candles are synthesized from 1h candles without sending 14400 granularity."""
    from backend.engine.multi_asset_fetcher import _fetch_exchange_cb_asset

    # Simulate 8 1-hour candles: two 4-hour buckets
    # Bucket 1: time 14400 to 25200 (14400, 18000, 21600, 25200)
    # Bucket 2: time 28800 to 39600 (28800, 32400, 36000, 39600)
    raw_1h = [
        # time, low, high, open, close, volume
        [39600, 3100.0, 3250.0, 3120.0, 3240.0, 50.0],
        [36000, 3080.0, 3150.0, 3100.0, 3110.0, 40.0],
        [32400, 3050.0, 3110.0, 3060.0, 3090.0, 30.0],
        [28800, 3000.0, 3080.0, 3020.0, 3050.0, 20.0],
        [25200, 2980.0, 3030.0, 2990.0, 3010.0, 25.0],
        [21600, 2950.0, 3000.0, 2970.0, 2985.0, 35.0],
        [18000, 2920.0, 2990.0, 2940.0, 2960.0, 15.0],
        [14400, 2900.0, 2950.0, 2910.0, 2930.0, 10.0],
    ]

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = raw_1h

    with patch("backend.engine.multi_asset_fetcher._HTTP_SESSION.get", return_value=mock_resp) as mock_get:
        df_4h = _fetch_exchange_cb_asset("ETH", timeframe="4h", limit=10)

        # Check call arguments: must be granularity 3600, never 14400
        mock_get.assert_called()
        call_params = mock_get.call_args[1].get("params", {})
        assert call_params.get("granularity") == 3600, f"Expected 3600, got {call_params.get('granularity')}"

        assert isinstance(df_4h, pd.DataFrame)
        assert len(df_4h) == 2, f"Expected 2 4h bars, got {len(df_4h)}"

        # Check Bucket 1 (time 14400):
        # open = 2910.0 (first 1h open), high = 3030.0 (max), low = 2900.0 (min), close = 3010.0 (last close)
        # volume = 10 + 15 + 35 + 25 = 85.0
        b1 = df_4h[df_4h["time"] == 14400].iloc[0]
        assert b1["open"] == 2910.0
        assert b1["high"] == 3030.0
        assert b1["low"] == 2900.0
        assert b1["close"] == 3010.0
        assert b1["volume"] == 85.0

        # Check Bucket 2 (time 28800):
        # open = 3020.0 (first 1h open), high = 3250.0 (max), low = 3000.0 (min), close = 3240.0 (last close)
        # volume = 20 + 30 + 40 + 50 = 140.0
        b2 = df_4h[df_4h["time"] == 28800].iloc[0]
        assert b2["open"] == 3020.0
        assert b2["high"] == 3250.0
        assert b2["low"] == 3000.0
        assert b2["close"] == 3240.0
        assert b2["volume"] == 140.0


# ─────────────────────────────────────────────────────────────────────────────
# 3. Elimination of Catastrophic $0.50 Ticker Default
# ─────────────────────────────────────────────────────────────────────────────
def test_elimination_of_50_cent_ticker_default_returns_last_valid_cache():
    """Verify get_asset_ticker returns last valid cached ticker rather than $0.50."""
    from backend.engine import multi_asset_fetcher
    from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

    asset = "ETH"
    valid_cache = {
        "price": 3450.75,
        "change_24h": 1.25,
        "high_24h": 3500.0,
        "low_24h": 3400.0,
        "volume_24h": 12000.0
    }

    with _multi_ticker_lock:
        # Pre-seed cache with an expired timestamp but valid data
        _multi_ticker_cache[asset] = {"timestamp": time.time() - 100.0, "data": valid_cache}

    # Mock all remote feeds to fail
    with patch.object(multi_asset_fetcher._HTTP_SESSION, "get", side_effect=Exception("Network down")), \
         patch("backend.engine.multi_asset_fetcher.fetch_asset_candles", side_effect=Exception("Candles failed")):

        ticker = get_asset_ticker(asset)
        assert ticker is not None
        assert ticker["price"] == 3450.75, f"Expected 3450.75, got {ticker.get('price')}"
        assert ticker["price"] != 0.50, "Catastrophic 0.50 default detected!"


def test_elimination_of_50_cent_ticker_default_raises_when_no_cache():
    """Verify get_asset_ticker raises RuntimeError when all feeds fail and no prior cache exists."""
    from backend.engine import multi_asset_fetcher
    from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

    asset = "SOL"
    with _multi_ticker_lock:
        _multi_ticker_cache.pop(asset, None)

    with patch.object(multi_asset_fetcher._HTTP_SESSION, "get", side_effect=Exception("Network error")), \
         patch("backend.engine.multi_asset_fetcher.fetch_asset_candles", side_effect=Exception("Candles failed")):

        with pytest.raises(RuntimeError) as exc_info:
            get_asset_ticker(asset)

        assert "Market data unavailable for SOL" in str(exc_info.value)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Cross-Thread Asyncio Queue Thread Safety in Kalshi WS
# ─────────────────────────────────────────────────────────────────────────────
def test_kalshi_ws_cross_thread_queue_safety():
    """Verify subscribe_to_market safely pushes commands to _command_queue across thread boundaries."""
    from backend.btc import kalshi_ws
    from backend.btc.kalshi_ws import subscribe_to_market, _subscribed_tickers, _subscription_lock

    loop = asyncio.new_event_loop()
    loop_started = threading.Event()

    def run_loop():
        asyncio.set_event_loop(loop)
        kalshi_ws._loop = loop
        kalshi_ws._command_queue = asyncio.Queue()
        loop_started.set()
        loop.run_forever()

    t = threading.Thread(target=run_loop, daemon=True)
    t.start()
    loop_started.wait(timeout=2.0)

    try:
        with _subscription_lock:
            _subscribed_tickers.clear()

        test_ticker = "KXBTCD-24NOV091845-TEST"
        # Call from this (main) thread, which is different from the event loop thread
        subscribe_to_market(test_ticker)

        # Retrieve command from queue inside the loop thread
        async def get_cmd():
            return await asyncio.wait_for(kalshi_ws._command_queue.get(), timeout=2.0)

        future = asyncio.run_coroutine_threadsafe(get_cmd(), loop)
        cmd = future.result(timeout=2.0)

        assert cmd["cmd"] == "subscribe"
        assert test_ticker in cmd["params"]["market_tickers"]
        assert test_ticker in _subscribed_tickers

    finally:
        loop.call_soon_threadsafe(loop.stop)
        t.join(timeout=2.0)
        kalshi_ws._loop = None
        kalshi_ws._command_queue = None


# ─────────────────────────────────────────────────────────────────────────────
# 5. Prune Expired 15m Kalshi Subscriptions
# ─────────────────────────────────────────────────────────────────────────────
def test_kalshi_ws_prune_expired_subscriptions():
    """Verify prune_expired_subscriptions evicts expired contracts and preserves active ones."""
    from backend.btc import kalshi_ws
    from backend.btc.kalshi_ws import prune_expired_subscriptions, _subscribed_tickers, _market_cache, _trade_cache, _subscription_lock, _cache_lock

    now_ts = 1731175200.0  # reference epoch

    # Expired ticker (explicit status closed or close_time in the past)
    expired_ticker = "KXBTC15M-EXPIRED"
    # Active ticker (closing in future)
    active_ticker = "KXBTC15M-ACTIVE"

    with _subscription_lock:
        _subscribed_tickers.clear()
        _subscribed_tickers.add(expired_ticker)
        _subscribed_tickers.add(active_ticker)

    with _cache_lock:
        _market_cache.clear()
        _trade_cache.clear()

        _market_cache[expired_ticker] = {
            "status": "closed",
            "close_epoch": now_ts - 300.0,
            "market_ticker": expired_ticker
        }
        _trade_cache[expired_ticker] = [{"count": 10, "yes_price": 50}]

        _market_cache[active_ticker] = {
            "status": "open",
            "close_epoch": now_ts + 600.0,
            "market_ticker": active_ticker
        }
        _trade_cache[active_ticker] = [{"count": 5, "yes_price": 55}]

    pruned = prune_expired_subscriptions(now_epoch=now_ts)

    assert expired_ticker in pruned
    assert active_ticker not in pruned

    with _subscription_lock:
        assert expired_ticker not in _subscribed_tickers
        assert active_ticker in _subscribed_tickers

    with _cache_lock:
        assert expired_ticker not in _market_cache
        assert expired_ticker not in _trade_cache
        assert active_ticker in _market_cache
        assert active_ticker in _trade_cache


# ─────────────────────────────────────────────────────────────────────────────
# 6. KalshiMarketCache Integer Cents WebSocket Ticker Support
# ─────────────────────────────────────────────────────────────────────────────
def test_kalshi_market_cache_integer_cents_and_dollars_parsing():
    """Verify _on_ws_ticker_update parses integer cents, string numbers, and decimal dollars."""
    from backend.engine.kalshi_market_cache import KalshiMarketCache

    cache = KalshiMarketCache.__new__(KalshiMarketCache)
    cache._lock = threading.Lock()
    cache._markets = {}
    cache._updates_count = 0
    cache._updates_window = []

    ticker = "KXBTC15M-TEST-TICKER"
    cache._markets[ticker] = {
        "ticker": ticker,
        "last_price": 0.0,
        "yes_bid": 0.0,
        "yes_ask": 0.0,
        "no_bid": 0.0,
        "no_ask": 0.0,
        "volume": 0.0,
        "open_interest": 0.0,
    }

    # Case A: Integer cents message
    cents_msg = {
        "market_ticker": ticker,
        "price": 55,
        "yes_bid": 54,
        "yes_ask": 56,
        "volume": 120,
        "open_interest": 45,
    }
    cache._on_ws_ticker_update(ticker, cents_msg, time.time())
    m = cache._markets[ticker]

    assert m["last_price"] == 0.55
    assert m["yes_bid"] == 0.54
    assert m["yes_ask"] == 0.56
    assert m["no_ask"] == 0.46
    assert m["no_bid"] == 0.44
    assert m["volume"] == 120.0
    assert m["open_interest"] == 45.0

    # Case B: Decimal dollars override message
    dollars_msg = {
        "market_ticker": ticker,
        "price_dollars": "0.62",
        "yes_bid_dollars": 0.60,
        "yes_ask_dollars": 0.64,
        "volume_fp": "150.5",
        "open_interest_fp": "60.0",
    }
    cache._on_ws_ticker_update(ticker, dollars_msg, time.time())
    m = cache._markets[ticker]

    assert m["last_price"] == 0.62
    assert m["yes_bid"] == 0.60
    assert m["yes_ask"] == 0.64
    assert m["no_ask"] == 0.40
    assert m["no_bid"] == 0.36
    assert m["volume"] == 150.5
    assert m["open_interest"] == 60.0

    # Case C: String integer cents
    str_cents_msg = {
        "market_ticker": ticker,
        "price": "75",
        "yes_bid": "73",
        "yes_ask": "77",
    }
    cache._on_ws_ticker_update(ticker, str_cents_msg, time.time())
    m = cache._markets[ticker]

    assert m["last_price"] == 0.75
    assert m["yes_bid"] == 0.73
    assert m["yes_ask"] == 0.77


# ─────────────────────────────────────────────────────────────────────────────
# 7. Strict CF Benchmarks Settlement TWAP Window
# ─────────────────────────────────────────────────────────────────────────────
def test_cf_synthetic_settler_strict_twap_window():
    """Verify CF TWAP strictly excludes post-expiration ticks and clamps sec_idx strictly to [0, 59]."""
    from backend.btc.cf_synthetic_settler import compute_cf_1hz_twap, resolve_cf_settlement, _SETTLEMENT_SAMPLES, _LOCK

    close_epoch = 1731175000.0
    window_start = close_epoch - 60.0
    window_end = close_epoch

    # Construct ticks:
    # 1. 10 ticks inside [window_start, window_end] with price 90000.0
    # 2. 5 post-expiration ticks (t > close_epoch) with massive outlier price 999999.0
    samples = []
    for i in range(10):
        t = window_start + (i * 6.0)
        samples.append((t, 90000.0))

    # Add post-expiration ticks that should NEVER pollute the TWAP
    for i in range(1, 6):
        t = close_epoch + i  # post-expiration!
        samples.append((t, 999999.0))

    twap = compute_cf_1hz_twap(samples, window_start, window_end)
    assert abs(twap - 90000.0) < 1e-4, f"Post-expiration ticks leaked into TWAP! Result: {twap}"

    # Also test resolve_cf_settlement
    with _LOCK:
        _SETTLEMENT_SAMPLES["BTC"] = samples

    res = resolve_cf_settlement(ticker="KXBTC15M-TEST", strike=90000.0, asset="BTC", close_epoch=close_epoch)
    assert res["resolved"] is True
    assert abs(res["twap_price"] - 90000.0) < 1.0, f"Expected 90000.0, got {res['twap_price']}"
    assert res["outcome"] == "yes"


# ─────────────────────────────────────────────────────────────────────────────
# 8. True ATM Strike Selection
# ─────────────────────────────────────────────────────────────────────────────
def test_true_atm_strike_selection():
    """Verify ATM strike selection chooses the strike closest to spot_price among nearest close_time."""
    from backend.btc.kalshi_client import get_kalshi_15m_market

    now = datetime.datetime.now(datetime.timezone.utc)
    ct1 = (now + datetime.timedelta(minutes=10)).isoformat()
    ct2 = (now + datetime.timedelta(minutes=25)).isoformat()

    # Three strikes for ct1: 90000 (deep ITM), 95000 (ATM), 100000 (deep OTM)
    # One strike for ct2: 95050 (near ATM but further expiration)
    mock_markets = [
        {"ticker": "KXBTC-CT1-90000", "close_time": ct1, "strike_price": 90000.0, "status": "active", "yes_bid": 0.90, "yes_ask": 0.92},
        {"ticker": "KXBTC-CT1-100000", "close_time": ct1, "strike_price": 100000.0, "status": "active", "yes_bid": 0.10, "yes_ask": 0.12},
        {"ticker": "KXBTC-CT1-95000", "close_time": ct1, "strike_price": 95000.0, "status": "active", "yes_bid": 0.50, "yes_ask": 0.52},
        {"ticker": "KXBTC-CT2-95050", "close_time": ct2, "strike_price": 95050.0, "status": "active", "yes_bid": 0.51, "yes_ask": 0.53},
    ]

    # Spot price is 95100.0 -> closest strike in ct1 is 95000.0 (dist 100) vs 90000 (dist 5100) vs 100000 (dist 4900)
    spot_price = 95100.0

    with patch("backend.engine.kalshi_market_cache.USE_MARKET_CACHE", False), \
         patch("backend.engine.multi_asset_fetcher.get_asset_ticker", return_value={"price": spot_price}), \
         patch("backend.btc.kalshi_client._safe_get") as mock_get:

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"markets": mock_markets}
        mock_get.return_value = mock_resp

        selected = get_kalshi_15m_market("KXBTC15M", force_refresh=True)

        assert selected is not None
        assert selected["ticker"] == "KXBTC-CT1-95000", f"Expected true ATM market KXBTC-CT1-95000, got {selected.get('ticker')}"
        assert selected["strike_price"] == 95000.0


def test_true_atm_strike_selection_kalshi_trader():
    """Verify KalshiTrader.get_active_15m_market chooses true ATM strike."""
    from backend.btc.kalshi_trader import KalshiTrader

    now = datetime.datetime.now(datetime.timezone.utc)
    ct1 = (now + datetime.timedelta(minutes=8)).isoformat()

    mock_markets = [
        {"ticker": "KXETH-CT1-4000", "close_time": ct1, "strike_price": 4000.0, "status": "active", "yes_bid": 10, "yes_ask": 12},
        {"ticker": "KXETH-CT1-3200", "close_time": ct1, "strike_price": 3200.0, "status": "active", "yes_bid": 49, "yes_ask": 51},
        {"ticker": "KXETH-CT1-2500", "close_time": ct1, "strike_price": 2500.0, "status": "active", "yes_bid": 90, "yes_ask": 92},
    ]

    trader = KalshiTrader()
    # Mock authenticated request returning markets via trader.session.get
    with patch("backend.engine.kalshi_market_cache.USE_MARKET_CACHE", False), \
         patch.object(trader, "is_authenticated", return_value=True), \
         patch.object(trader.session, "get", return_value=MagicMock(status_code=200, json=lambda: {"markets": mock_markets})), \
         patch("backend.engine.multi_asset_fetcher.get_asset_ticker", return_value={"price": 3210.0}):

        active_m = trader.get_active_15m_market("KXETH15M", force_refresh=True)

        assert active_m is not None
        assert active_m["ticker"] == "KXETH-CT1-3200", f"Expected ATM KXETH-CT1-3200, got {active_m.get('ticker')}"
        assert active_m["strike_price"] == 3200.0


# ─────────────────────────────────────────────────────────────────────────────
# 9. Council Arbiter Chained Comparison Fixes
# ─────────────────────────────────────────────────────────────────────────────
def test_council_arbiter_chained_comparison_uninitialized():
    """Verify that uninitialized indicators (arb_e9 = 0.0) never falsely trigger bearish trend vetos."""
    from backend.btc.council_arbiter import evaluate_math_guards

    dossier = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-TEST-UNINIT",
            "strike_price": 68000.0,
            "current_spot": 67990.0,
            "spot_minus_strike": -10.0,
        },
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 20.0,
                "lower_wick_pct": 20.0,
                "indicators": {
                    "ema_9": 0.0,       # UNINITIALIZED / ZERO EMA9
                    "ema_21": 68500.0,  # EMA21 is initialized
                    "rsi": 40.0,        # < 42.0 (would trigger oversold / bearish veto under old bug)
                    "vwap": 68100.0,    # > spot (67990.0)
                    "bb_percent_b": 0.10,
                    "cvd": -5000.0,     # > -15000.0
                }
            }
        },
        "realtime_taker_aggressor_cvd": {
            "live_cvd_ratio": -0.5,
        },
        "dynamic_strike_and_regime_selector": {
            "delta_buffer_status": {"spot_minus_strike": -10.0}
        }
    }

    # Test 1: evaluate_math_guards for YES proposal with arb_e9 = 0.0
    guards = evaluate_math_guards(dossier=dossier, g_dir="YES")
    trend_guard = guards.get("trend_alignment", {})

    # Bearish trend veto must NOT trigger when arb_e9 = 0.0
    assert trend_guard.get("status") != "TREND_VETO", "arb_e9 = 0.0 falsely triggered TREND_VETO under chained comparison!"
    assert trend_guard.get("status") == "ALIGNED"
    assert trend_guard.get("triggered") is False

    # Test 2: evaluate_math_guards for NO proposal with arb_e9 = 0.0
    guards_no = evaluate_math_guards(dossier=dossier, g_dir="NO")
    oversold_guard = guards_no.get("oversold_shorting_ban", {})

    # Under fixed (0 < arb_e9 < arb_e21): (0 < 0.0 < 68500.0) is False, so not (...) is True
    assert oversold_guard.get("triggered") is True
    assert oversold_guard.get("status") == "SHORT_BAN"

    # Test 3: When arb_e9 IS initialized and genuinely in downtrend (0 < arb_e9 < arb_e21)
    dossier["price_action_and_indicators"]["candle_summary"]["indicators"]["ema_9"] = 67500.0
    guards_init = evaluate_math_guards(dossier=dossier, g_dir="YES")
    trend_guard_init = guards_init.get("trend_alignment", {})
    # Now it SHOULD trigger bearish trend veto because 0 < 67500 < 68500 is True
    assert trend_guard_init.get("status") == "TREND_VETO"
    assert trend_guard_init.get("triggered") is True
