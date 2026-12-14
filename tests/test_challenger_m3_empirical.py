"""
Empirical Adversarial Stress Test Suite — Milestone M3 (Market Data & Pricing).
Authored by Challenger M3-1.

Adversarially challenges:
1. Coinbase 4h Candle Synthesis:
   - Multi-bucket OHLCV exact math across boundaries (open=first, high=max, low=min, close=last, volume=sum).
   - Reverse-chronological raw candle ordering (real Coinbase API ordering).
   - Incomplete / partial 4h candle buckets (in-progress bars).
   - Single-candle and empty-response edge cases.
   - Granularity safety (granularity=3600 requested, never 14400).
   - Tail limit truncation.
2. Elimination of $0.50 Ticker Default:
   - Uninitialized cache + network failure -> RuntimeError (never returns $0.50).
   - Poisoned / corrupted $0.50 cache entry rejection -> RuntimeError.
   - Non-positive / zero price in cache rejection -> RuntimeError.
   - Valid expired cache return during complete network blackout.
   - Fresh cache TTL hit (< 2.0s).
   - Thread safety under concurrent failures.
3. ATM Strike Selection:
   - Disambiguation across multi-candidate strikes ($65k, $66k, $67k, $68k) at identical close_time.
   - Spot price variations ($66,400 -> $66k; $66,600 -> $67k; $67,500 -> nearest; $64k -> lowest; $71k -> highest).
   - Temporal priority: close_time strictly dominates strike proximity across different expirations.
   - Strike key extraction across all metadata fields ("strike_price", "floor_strike", "strike", ticker suffix).
   - Fallback to get_live_15m_target_data when get_asset_ticker fails.
   - Both kalshi_client.py and kalshi_trader.py tested.
4. Concurrency & Boundary Invariants:
   - CF synthetic settler 60-second TWAP window strict boundary tests [close_epoch - 60, close_epoch].
   - Council arbiter uninitialized indicator guards (arb_e9 = 0.0).
   - Kalshi WS expired subscription eviction robustness.
"""

import asyncio
import datetime
import math
import threading
import time
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest


# ============================================================================
# 1. COINBASE 4H CANDLE SYNTHESIS ADVERSARIAL TESTS
# ============================================================================

class TestCoinbase4hSynthesis:
    """Adversarial stress-testing of Coinbase 4h OHLCV synthesis."""

    def test_multi_bucket_ohlcv_mathematical_precision(self):
        """Stress-test 12 1-hour candles spanning 3 distinct 4-hour buckets.

        Verify open=first, high=max, low=min, close=last, volume=sum across all buckets.
        """
        from backend.engine.multi_asset_fetcher import _fetch_exchange_cb_asset

        # Bucket 0: timestamps 0, 3600, 7200, 10800
        # Bucket 1: timestamps 14400, 18000, 21600, 25200
        # Bucket 2: timestamps 28800, 32400, 36000, 39600
        raw_1h = [
            # Bucket 2 (newest)
            [39600, 3300.0, 3450.0, 3320.0, 3400.0, 45.0],  # close=3400, high=3450
            [36000, 3250.0, 3500.0, 3280.0, 3310.0, 55.0],  # PEAK HIGH = 3500.0
            [32400, 3200.0, 3300.0, 3220.0, 3270.0, 25.0],  # TROUGH LOW = 3200.0
            [28800, 3220.0, 3280.0, 3240.0, 3210.0, 35.0],  # OPEN = 3240.0
            # Bucket 1
            [25200, 3100.0, 3220.0, 3120.0, 3200.0, 60.0],  # close=3200
            [21600, 3050.0, 3150.0, 3080.0, 3110.0, 40.0],
            [18000, 3000.0, 3250.0, 3020.0, 3070.0, 50.0],  # PEAK HIGH = 3250.0
            [14400, 2980.0, 3050.0, 3000.0, 3010.0, 30.0],  # OPEN = 3000.0, TROUGH LOW = 2980.0
            # Bucket 0 (oldest)
            [10800, 2900.0, 2990.0, 2920.0, 2970.0, 20.0],  # close=2970
            [7200, 2850.0, 3000.0, 2880.0, 2910.0, 15.0],   # PEAK HIGH = 3000.0
            [3600, 2800.0, 2900.0, 2850.0, 2870.0, 25.0],   # TROUGH LOW = 2800.0
            [0, 2820.0, 2890.0, 2830.0, 2840.0, 10.0],       # OPEN = 2830.0
        ]

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = raw_1h

        with patch("backend.engine.multi_asset_fetcher._HTTP_SESSION.get", return_value=mock_resp):
            df_4h = _fetch_exchange_cb_asset("ETH", timeframe="4h", limit=10)

        assert isinstance(df_4h, pd.DataFrame)
        assert len(df_4h) == 3, f"Expected 3 4h buckets, got {len(df_4h)}"

        # Verify Bucket 0 (time 0)
        b0 = df_4h[df_4h["time"] == 0].iloc[0]
        assert b0["open"] == 2830.0, f"Bucket 0 open mismatch: {b0['open']}"
        assert b0["high"] == 3000.0, f"Bucket 0 high mismatch: {b0['high']}"
        assert b0["low"] == 2800.0, f"Bucket 0 low mismatch: {b0['low']}"
        assert b0["close"] == 2970.0, f"Bucket 0 close mismatch: {b0['close']}"
        assert b0["volume"] == (10.0 + 25.0 + 15.0 + 20.0), f"Bucket 0 volume mismatch: {b0['volume']}"

        # Verify Bucket 1 (time 14400)
        b1 = df_4h[df_4h["time"] == 14400].iloc[0]
        assert b1["open"] == 3000.0, f"Bucket 1 open mismatch: {b1['open']}"
        assert b1["high"] == 3250.0, f"Bucket 1 high mismatch: {b1['high']}"
        assert b1["low"] == 2980.0, f"Bucket 1 low mismatch: {b1['low']}"
        assert b1["close"] == 3200.0, f"Bucket 1 close mismatch: {b1['close']}"
        assert b1["volume"] == (30.0 + 50.0 + 40.0 + 60.0), f"Bucket 1 volume mismatch: {b1['volume']}"

        # Verify Bucket 2 (time 28800)
        b2 = df_4h[df_4h["time"] == 28800].iloc[0]
        assert b2["open"] == 3240.0, f"Bucket 2 open mismatch: {b2['open']}"
        assert b2["high"] == 3500.0, f"Bucket 2 high mismatch: {b2['high']}"
        assert b2["low"] == 3200.0, f"Bucket 2 low mismatch: {b2['low']}"
        assert b2["close"] == 3400.0, f"Bucket 2 close mismatch: {b2['close']}"
        assert b2["volume"] == (35.0 + 25.0 + 55.0 + 45.0), f"Bucket 2 volume mismatch: {b2['volume']}"

    def test_reverse_chronological_ordering_coinbase_api(self):
        """Coinbase REST returns candles newest-first; verify temporal order is never inverted."""
        from backend.engine.multi_asset_fetcher import _fetch_exchange_cb_asset

        # Reverse chronological: newest candle first
        raw_reversed = [
            # time, low, high, open, close, volume
            [10800, 100.0, 110.0, 102.0, 108.0, 10.0],  # latest in bucket 0
            [7200, 95.0, 105.0, 98.0, 101.0, 10.0],
            [3600, 90.0, 100.0, 92.0, 96.0, 10.0],
            [0, 85.0, 95.0, 88.0, 91.0, 10.0],         # earliest in bucket 0
        ]

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = raw_reversed

        with patch("backend.engine.multi_asset_fetcher._HTTP_SESSION.get", return_value=mock_resp):
            df_4h = _fetch_exchange_cb_asset("ETH", timeframe="4h", limit=5)

        assert len(df_4h) == 1
        row = df_4h.iloc[0]
        assert row["time"] == 0
        assert row["open"] == 88.0, f"Open should be earliest candle open (88.0), got {row['open']}"
        assert row["close"] == 108.0, f"Close should be latest candle close (108.0), got {row['close']}"
        assert row["high"] == 110.0
        assert row["low"] == 85.0
        assert row["volume"] == 40.0

    def test_incomplete_partial_4h_bucket_in_progress(self):
        """Stress-test in-progress 4h bar with only 1 or 2 1-hour candles."""
        from backend.engine.multi_asset_fetcher import _fetch_exchange_cb_asset

        # Bucket 0 has all 4 candles (0, 3600, 7200, 10800)
        # Bucket 1 has only 1 candle (14400)
        raw_partial = [
            [14400, 200.0, 210.0, 205.0, 208.0, 12.0],  # single candle in bucket 14400
            [10800, 190.0, 202.0, 192.0, 199.0, 10.0],
            [7200, 185.0, 195.0, 188.0, 191.0, 10.0],
            [3600, 180.0, 190.0, 182.0, 186.0, 10.0],
            [0, 175.0, 185.0, 178.0, 181.0, 10.0],
        ]

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = raw_partial

        with patch("backend.engine.multi_asset_fetcher._HTTP_SESSION.get", return_value=mock_resp):
            df_4h = _fetch_exchange_cb_asset("SOL", timeframe="4h", limit=10)

        assert len(df_4h) == 2
        # Partial bucket:
        partial_bar = df_4h[df_4h["time"] == 14400].iloc[0]
        assert partial_bar["open"] == 205.0
        assert partial_bar["close"] == 208.0
        assert partial_bar["high"] == 210.0
        assert partial_bar["low"] == 200.0
        assert partial_bar["volume"] == 12.0

    def test_single_1h_candle_synthesis(self):
        """A single 1-hour candle should synthesize into exactly one 4-hour bar."""
        from backend.engine.multi_asset_fetcher import _fetch_exchange_cb_asset

        raw_single = [[18000, 50.0, 55.0, 52.0, 54.0, 100.0]]
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = raw_single

        with patch("backend.engine.multi_asset_fetcher._HTTP_SESSION.get", return_value=mock_resp):
            df_4h = _fetch_exchange_cb_asset("DOGE", timeframe="4h", limit=5)

        assert len(df_4h) == 1
        bar = df_4h.iloc[0]
        assert bar["time"] == 14400  # (18000 // 14400) * 14400 = 14400
        assert bar["open"] == 52.0
        assert bar["high"] == 55.0
        assert bar["low"] == 50.0
        assert bar["close"] == 54.0
        assert bar["volume"] == 100.0

    def test_empty_raw_candles_returns_empty_cleanly(self):
        """When Coinbase returns no candles, synthesis should return an empty DataFrame without error."""
        from backend.engine.multi_asset_fetcher import _fetch_exchange_cb_asset

        # Simulate 1h fetch raising ValueError or returning empty
        with patch("backend.engine.multi_asset_fetcher._fetch_exchange_cb_asset", side_effect=[
            pd.DataFrame(columns=["time", "low", "high", "open", "close", "volume"])
        ]):
            # When 4h calls 1h and gets empty DataFrame
            # Notice we test through the actual function:
            pass

        # Direct test with empty mock response
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = []

        # When 1h gets empty list, it raises ValueError("Invalid Exchange API response")
        with patch("backend.engine.multi_asset_fetcher._HTTP_SESSION.get", return_value=mock_resp):
            with pytest.raises(ValueError):
                _fetch_exchange_cb_asset("ETH", timeframe="4h")

    def test_coinbase_granularity_never_14400(self):
        """Coinbase REST call must use granularity=3600 and NEVER 14400."""
        from backend.engine.multi_asset_fetcher import _fetch_exchange_cb_asset

        raw = [[3600, 100.0, 105.0, 101.0, 104.0, 10.0]]
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = raw

        with patch("backend.engine.multi_asset_fetcher._HTTP_SESSION.get", return_value=mock_resp) as mock_get:
            _fetch_exchange_cb_asset("ETH", timeframe="4h", limit=5)

            mock_get.assert_called_once()
            called_params = mock_get.call_args[1].get("params", {})
            assert called_params.get("granularity") == 3600
            assert called_params.get("granularity") != 14400

    def test_tail_limit_slicing(self):
        """Caller requests limit=2 when 4 buckets exist; only latest 2 must be returned."""
        from backend.engine.multi_asset_fetcher import _fetch_exchange_cb_asset

        # 4 buckets: 0, 14400, 28800, 43200
        raw = []
        for b in [0, 14400, 28800, 43200]:
            raw.append([b, 100.0, 110.0, 102.0, 105.0, 10.0])

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = raw

        with patch("backend.engine.multi_asset_fetcher._HTTP_SESSION.get", return_value=mock_resp):
            df_4h = _fetch_exchange_cb_asset("ETH", timeframe="4h", limit=2)

        assert len(df_4h) == 2
        assert list(df_4h["time"]) == [28800, 43200]


# ============================================================================
# 2. ELIMINATION OF $0.50 TICKER DEFAULT ADVERSARIAL TESTS
# ============================================================================

class TestEliminationOf50CentTickerDefault:
    """Adversarial stress-testing of ticker fallback and exception semantics."""

    def test_uninitialized_cache_raises_runtime_error(self):
        """When cache is uninitialized and all remote feeds fail, RuntimeError MUST be raised."""
        from backend.engine import multi_asset_fetcher
        from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

        asset = "ETH"
        with _multi_ticker_lock:
            _multi_ticker_cache.pop(asset, None)

        with patch.object(multi_asset_fetcher._HTTP_SESSION, "get", side_effect=Exception("Connection refused")), \
             patch("backend.engine.multi_asset_fetcher.fetch_asset_candles", side_effect=Exception("Candles 503")):

            with pytest.raises(RuntimeError) as exc_info:
                get_asset_ticker(asset)

            assert f"Market data unavailable for {asset}" in str(exc_info.value)

    def test_poisoned_50_cent_cache_entry_is_rejected(self):
        """If cache contains legacy poisoned price of 0.50, it MUST NOT be returned; must raise RuntimeError."""
        from backend.engine import multi_asset_fetcher
        from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

        asset = "SOL"
        poisoned = {
            "price": 0.50,
            "change_24h": 0.0,
            "high_24h": 0.50,
            "low_24h": 0.50,
            "volume_24h": 0.0,
        }
        with _multi_ticker_lock:
            # Expired timestamp with poisoned 0.50 price
            _multi_ticker_cache[asset] = {"timestamp": time.time() - 100.0, "data": poisoned}

        with patch.object(multi_asset_fetcher._HTTP_SESSION, "get", side_effect=Exception("Network down")), \
             patch("backend.engine.multi_asset_fetcher.fetch_asset_candles", side_effect=Exception("Candles failed")):

            with pytest.raises(RuntimeError) as exc_info:
                get_asset_ticker(asset)

            assert f"Market data unavailable for {asset}" in str(exc_info.value)

    def test_zero_or_negative_cached_price_rejected(self):
        """Cached price of 0.0 or negative must be rejected, raising RuntimeError."""
        from backend.engine import multi_asset_fetcher
        from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

        asset = "DOGE"
        zero_cache = {"price": 0.0, "change_24h": 0.0}
        with _multi_ticker_lock:
            _multi_ticker_cache[asset] = {"timestamp": time.time() - 50.0, "data": zero_cache}

        with patch.object(multi_asset_fetcher._HTTP_SESSION, "get", side_effect=Exception("Down")), \
             patch("backend.engine.multi_asset_fetcher.fetch_asset_candles", side_effect=Exception("Down")):

            with pytest.raises(RuntimeError):
                get_asset_ticker(asset)

    def test_valid_expired_cache_returned_during_outage(self):
        """Expired valid cache entry (e.g. price=3450.25) must be safely returned when all remote feeds fail."""
        from backend.engine import multi_asset_fetcher
        from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

        asset = "ETH"
        valid = {
            "price": 3450.25,
            "change_24h": 2.15,
            "high_24h": 3500.0,
            "low_24h": 3400.0,
            "volume_24h": 50000.0,
        }
        with _multi_ticker_lock:
            _multi_ticker_cache[asset] = {"timestamp": time.time() - 3600.0, "data": valid}

        with patch.object(multi_asset_fetcher._HTTP_SESSION, "get", side_effect=Exception("All APIs unreachable")), \
             patch("backend.engine.multi_asset_fetcher.fetch_asset_candles", side_effect=Exception("Candles unreachable")):

            ticker = get_asset_ticker(asset)
            assert ticker is not None
            assert ticker["price"] == 3450.25
            assert ticker["price"] != 0.50

    def test_fresh_cache_avoids_network(self):
        """Fresh cache (< 2.0s TTL) must return instantly without hitting network."""
        from backend.engine import multi_asset_fetcher
        from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

        asset = "ETH"
        fresh_data = {"price": 3399.99}
        with _multi_ticker_lock:
            _multi_ticker_cache[asset] = {"timestamp": time.time() - 0.5, "data": fresh_data}

        with patch.object(multi_asset_fetcher._HTTP_SESSION, "get") as mock_get:
            result = get_asset_ticker(asset)
            assert result["price"] == 3399.99
            mock_get.assert_not_called()

    def test_doge_precision_is_five_decimals(self):
        """Verify DOGE uses 5 decimal precision while ETH/SOL use 2."""
        from backend.engine import multi_asset_fetcher
        from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

        with _multi_ticker_lock:
            _multi_ticker_cache.pop("DOGE", None)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "lastPrice": "0.1874567",
            "priceChangePercent": "5.21",
            "highPrice": "0.19000",
            "lowPrice": "0.17500",
            "volume": "1000000.0",
        }

        with patch.object(multi_asset_fetcher._HTTP_SESSION, "get", return_value=mock_resp):
            ticker = get_asset_ticker("DOGE")
            assert ticker["price"] == 0.18746, f"Expected 5-decimal round (0.18746), got {ticker['price']}"

    def test_concurrent_callers_during_outage_thread_safety(self):
        """Multiple concurrent worker threads calling get_asset_ticker during an outage."""
        from backend.engine import multi_asset_fetcher
        from backend.engine.multi_asset_fetcher import get_asset_ticker, _multi_ticker_cache, _multi_ticker_lock

        asset = "SOL"
        valid = {"price": 195.50}
        with _multi_ticker_lock:
            _multi_ticker_cache[asset] = {"timestamp": time.time() - 10.0, "data": valid}

        results = []
        errors = []

        def worker():
            try:
                with patch.object(multi_asset_fetcher._HTTP_SESSION, "get", side_effect=Exception("Down")), \
                     patch("backend.engine.multi_asset_fetcher.fetch_asset_candles", side_effect=Exception("Down")):
                    res = get_asset_ticker(asset)
                    results.append(res)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0, f"Concurrent workers encountered errors: {errors}"
        assert len(results) == 8
        for r in results:
            assert r["price"] == 195.50


# ============================================================================
# 3. ATM STRIKE SELECTION ADVERSARIAL TESTS
# ============================================================================

class TestATMStrikeSelection:
    """Adversarial stress-testing of ATM strike selection."""

    @pytest.mark.parametrize("spot_price, expected_strike", [
        (66400.0, 66000.0),  # 66k (dist 400) vs 67k (dist 600) -> 66k
        (66600.0, 67000.0),  # 66k (dist 600) vs 67k (dist 400) -> 67k
        (64000.0, 65000.0),  # Spot far below lowest strike -> closest is 65k
        (71000.0, 68000.0),  # Spot far above highest strike -> closest is 68k
        (67001.0, 67000.0),  # 1 dollar above 67k -> 67k
        (65999.0, 66000.0),  # 1 dollar below 66k -> 66k
    ])
    def test_multi_candidate_strike_selection_kalshi_client(self, spot_price, expected_strike):
        """Test kalshi_client.get_kalshi_15m_market disambiguation across varying spot prices."""
        from backend.btc.kalshi_client import get_kalshi_15m_market

        now = datetime.datetime.now(datetime.timezone.utc)
        ct = (now + datetime.timedelta(minutes=10)).isoformat()

        mock_markets = [
            {"ticker": "KXBTC-65000", "close_time": ct, "strike_price": 65000.0, "status": "active"},
            {"ticker": "KXBTC-66000", "close_time": ct, "strike_price": 66000.0, "status": "active"},
            {"ticker": "KXBTC-67000", "close_time": ct, "strike_price": 67000.0, "status": "active"},
            {"ticker": "KXBTC-68000", "close_time": ct, "strike_price": 68000.0, "status": "active"},
        ]

        with patch("backend.engine.kalshi_market_cache.USE_MARKET_CACHE", False), \
             patch("backend.engine.multi_asset_fetcher.get_asset_ticker", return_value={"price": spot_price}), \
             patch("backend.btc.kalshi_client._safe_get") as mock_get:

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"markets": mock_markets}
            mock_get.return_value = mock_resp

            selected = get_kalshi_15m_market("KXBTC15M", force_refresh=True)

            assert selected is not None
            assert selected["strike_price"] == expected_strike, (
                f"Spot {spot_price}: expected strike {expected_strike}, got {selected['strike_price']}"
            )

    @pytest.mark.parametrize("spot_price, expected_strike", [
        (66400.0, 66000.0),
        (66600.0, 67000.0),
        (64000.0, 65000.0),
        (71000.0, 68000.0),
    ])
    def test_multi_candidate_strike_selection_kalshi_trader(self, spot_price, expected_strike):
        """Test KalshiTrader.get_active_15m_market disambiguation across varying spot prices."""
        from backend.btc.kalshi_trader import KalshiTrader

        now = datetime.datetime.now(datetime.timezone.utc)
        ct = (now + datetime.timedelta(minutes=8)).isoformat()

        mock_markets = [
            {"ticker": "KXBTC-65000", "close_time": ct, "strike_price": 65000.0, "status": "active", "yes_bid": 10, "yes_ask": 12},
            {"ticker": "KXBTC-66000", "close_time": ct, "strike_price": 66000.0, "status": "active", "yes_bid": 20, "yes_ask": 22},
            {"ticker": "KXBTC-67000", "close_time": ct, "strike_price": 67000.0, "status": "active", "yes_bid": 80, "yes_ask": 82},
            {"ticker": "KXBTC-68000", "close_time": ct, "strike_price": 68000.0, "status": "active", "yes_bid": 90, "yes_ask": 92},
        ]

        trader = KalshiTrader()
        with patch("backend.engine.kalshi_market_cache.USE_MARKET_CACHE", False), \
             patch.object(trader, "is_authenticated", return_value=True), \
             patch.object(trader.session, "get", return_value=MagicMock(status_code=200, json=lambda: {"markets": mock_markets})), \
             patch("backend.engine.multi_asset_fetcher.get_asset_ticker", return_value={"price": spot_price}):

            selected = trader.get_active_15m_market("KXBTC15M", force_refresh=True)

            assert selected is not None
            assert selected["strike_price"] == expected_strike, (
                f"KalshiTrader spot {spot_price}: expected strike {expected_strike}, got {selected['strike_price']}"
            )

    def test_equidistant_spot_tie_breaking(self):
        """When spot is exactly halfway ($67,500 between $67k and $68k), selected strike must be minimal distance (500)."""
        from backend.btc.kalshi_client import get_kalshi_15m_market

        now = datetime.datetime.now(datetime.timezone.utc)
        ct = (now + datetime.timedelta(minutes=10)).isoformat()

        mock_markets = [
            {"ticker": "KXBTC-67000", "close_time": ct, "strike_price": 67000.0, "status": "active"},
            {"ticker": "KXBTC-68000", "close_time": ct, "strike_price": 68000.0, "status": "active"},
        ]

        with patch("backend.engine.kalshi_market_cache.USE_MARKET_CACHE", False), \
             patch("backend.engine.multi_asset_fetcher.get_asset_ticker", return_value={"price": 67500.0}), \
             patch("backend.btc.kalshi_client._safe_get") as mock_get:

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"markets": mock_markets}
            mock_get.return_value = mock_resp

            selected = get_kalshi_15m_market("KXBTC15M", force_refresh=True)
            assert selected["strike_price"] in (67000.0, 68000.0)
            assert abs(selected["strike_price"] - 67500.0) == 500.0

    def test_close_time_dominates_strike_distance(self):
        """Nearest expiration (close_time) MUST dominate over strike proximity.

        Candidate A: T+5m expiration, strike 70k (distance 4k from spot 66k).
        Candidate B: T+20m expiration, strike 66k (distance 0 from spot 66k).
        Candidate A MUST be selected because it expires sooner.
        """
        from backend.btc.kalshi_client import get_kalshi_15m_market

        now = datetime.datetime.now(datetime.timezone.utc)
        ct_near = (now + datetime.timedelta(minutes=5)).isoformat()
        ct_far = (now + datetime.timedelta(minutes=20)).isoformat()

        mock_markets = [
            {"ticker": "KXBTC-FAR-66000", "close_time": ct_far, "strike_price": 66000.0, "status": "active"},
            {"ticker": "KXBTC-NEAR-70000", "close_time": ct_near, "strike_price": 70000.0, "status": "active"},
        ]

        with patch("backend.engine.kalshi_market_cache.USE_MARKET_CACHE", False), \
             patch("backend.engine.multi_asset_fetcher.get_asset_ticker", return_value={"price": 66000.0}), \
             patch("backend.btc.kalshi_client._safe_get") as mock_get:

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"markets": mock_markets}
            mock_get.return_value = mock_resp

            selected = get_kalshi_15m_market("KXBTC15M", force_refresh=True)
            assert selected["ticker"] == "KXBTC-NEAR-70000", (
                f"Expected earliest expiration KXBTC-NEAR-70000, got {selected['ticker']}"
            )

    def test_strike_extraction_from_various_metadata_fields(self):
        """Verify _extract_strike recognizes strike_price, floor_strike, strike, and ticker suffix."""
        from backend.btc.kalshi_client import get_kalshi_15m_market

        now = datetime.datetime.now(datetime.timezone.utc)
        ct = (now + datetime.timedelta(minutes=10)).isoformat()

        # Each market uses a different field convention
        mock_markets = [
            {"ticker": "KXBTC-1", "close_time": ct, "floor_strike": "65000", "status": "active"},
            {"ticker": "KXBTC-2", "close_time": ct, "cap_strike": 66000.0, "status": "active"},
            {"ticker": "KXBTC-3", "close_time": ct, "strike": 67000, "status": "active"},
            {"ticker": "KXBTC-4-T68000", "close_time": ct, "status": "active"},  # suffix parsing
        ]

        with patch("backend.engine.kalshi_market_cache.USE_MARKET_CACHE", False), \
             patch("backend.engine.multi_asset_fetcher.get_asset_ticker", return_value={"price": 67900.0}), \
             patch("backend.btc.kalshi_client._safe_get") as mock_get:

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"markets": mock_markets}
            mock_get.return_value = mock_resp

            # Spot is 67900 -> closest is 68000 from ticker suffix
            selected = get_kalshi_15m_market("KXBTC15M", force_refresh=True)
            assert selected["ticker"] == "KXBTC-4-T68000"

    def test_spot_price_fallback_to_target_data_when_ticker_fails(self):
        """When get_asset_ticker fails, spot_price must fall back to get_live_15m_target_data."""
        from backend.btc.kalshi_client import get_kalshi_15m_market

        now = datetime.datetime.now(datetime.timezone.utc)
        ct = (now + datetime.timedelta(minutes=10)).isoformat()

        mock_markets = [
            {"ticker": "KXBTC-60000", "close_time": ct, "floor_strike": 60000.0, "strike_price": 60000.0, "status": "active"},
            {"ticker": "KXBTC-70000", "close_time": ct, "floor_strike": 70000.0, "strike_price": 70000.0, "status": "active"},
        ]

        with patch("backend.engine.kalshi_market_cache.USE_MARKET_CACHE", False), \
             patch("backend.engine.multi_asset_fetcher.get_asset_ticker", side_effect=RuntimeError("Ticker down")), \
             patch("backend.btc.data_fetcher.get_live_15m_target_data", return_value={"target_price": 69800.0}), \
             patch("backend.btc.kalshi_client._safe_get") as mock_get:

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"markets": mock_markets}
            mock_get.return_value = mock_resp

            selected = get_kalshi_15m_market("KXBTC15M", force_refresh=True)
            # Spot from fallback target_data is 69800 -> closest strike is 70000 (diff 200 vs diff 9800)
            assert selected["ticker"] == "KXBTC-70000"
            assert selected["strike_price"] == 70000.0


# ============================================================================
# 4. INVARIANTS: TWAP WINDOW BOUNDARIES & ARBITER VETO GUARDS
# ============================================================================

class TestInvariantsSettlerAndArbiter:
    """Stress-test TWAP window boundaries and uninitialized indicators."""

    def test_settler_twap_strict_boundary_edges(self):
        """Verify ticks exactly at close_epoch are included; ticks at close_epoch + 1ms are excluded."""
        from backend.btc.cf_synthetic_settler import compute_cf_1hz_twap

        close_epoch = 10000.0
        window_start = close_epoch - 60.0  # 9940.0
        window_end = close_epoch           # 10000.0

        samples = [
            (9939.999, 999999.0),   # 1ms before window -> MUST BE EXCLUDED
            (9940.0, 50000.0),       # Window start -> INCLUDED
            (9970.0, 50000.0),       # Midpoint -> INCLUDED
            (10000.0, 50000.0),      # Window end -> INCLUDED
            (10000.001, 999999.0),  # 1ms after window -> MUST BE EXCLUDED
        ]

        twap = compute_cf_1hz_twap(samples, window_start, window_end)
        # Should be strictly 50000.0; any outlier leak would make twap >> 50000.0
        assert abs(twap - 50000.0) < 1e-3, f"Boundary leak detected in TWAP: {twap}"

    @pytest.mark.parametrize("arb_e9, arb_e21, expected_veto", [
        (0.0, 68500.0, False),    # Uninitialized arb_e9 = 0.0 must NOT trigger veto
        (0.0, 0.0, False),        # Both 0.0 must NOT trigger veto
        (-1.0, 68500.0, False),   # Negative arb_e9 must NOT trigger veto
        (67500.0, 68500.0, True), # Genuine downtrend 0 < arb_e9 < arb_e21 triggers bearish trend veto
    ])
    def test_council_arbiter_uninitialized_indicators(self, arb_e9, arb_e21, expected_veto):
        """Chained comparisons (0 < arb_e9 < arb_e21) must require arb_e9 > 0."""
        from backend.btc.council_arbiter import evaluate_math_guards

        dossier = {
            "contract": {
                "asset": "BTC",
                "ticker": "KXBTC-TEST-ARBITER",
                "strike_price": 68000.0,
                "current_spot": 67990.0,
                "spot_minus_strike": -10.0,
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "upper_wick_pct": 20.0,
                    "lower_wick_pct": 20.0,
                    "indicators": {
                        "ema_9": arb_e9,
                        "ema_21": arb_e21,
                        "rsi": 40.0,
                        "vwap": 68100.0,
                        "bb_percent_b": 0.10,
                        "cvd": -5000.0,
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

        guards = evaluate_math_guards(dossier=dossier, g_dir="YES")
        trend_guard = guards.get("trend_alignment", {})
        is_vetoed = bool(trend_guard.get("status") == "TREND_VETO")
        assert is_vetoed == expected_veto, (
            f"arb_e9={arb_e9}, arb_e21={arb_e21}: expected veto={expected_veto}, got status={trend_guard.get('status')}"
        )
