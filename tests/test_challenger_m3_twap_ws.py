"""
tests/test_challenger_m3_twap_ws.py
Empirical Adversarial Test Suite for Milestone M3:
1. CF Benchmarks TWAP calculation window pollution (zero post-expiration tick leakage, mathematical identity).
2. Kalshi WebSocket multi-threaded queue scheduling (20 parallel threads calling subscribe_to_market).
3. Expired subscription pruning (eviction from _subscribed_tickers, _market_cache, and _trade_cache).
4. Kalshi Market Cache Integer Cents Parsing (decimal dollars, integer cents, string representations).
"""
import asyncio
import datetime
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import pytest

from backend.btc import cf_synthetic_settler, kalshi_ws
from backend.btc.cf_synthetic_settler import compute_cf_1hz_twap, resolve_cf_settlement
from backend.btc.kalshi_ws import (
    _cache_lock,
    _market_cache,
    _subscribed_tickers,
    _subscription_lock,
    _trade_cache,
    is_contract_expired,
    prune_expired_subscriptions,
    subscribe_to_market,
)
from backend.engine.kalshi_market_cache import KalshiMarketCache


# ============================================================================
# 1. CF Benchmarks Settlement TWAP Window Pollution Stress Tests
# ============================================================================

class TestCFTwapWindowPollution:
    """
    Adversarial verification of CF Benchmarks 60-second TWAP window calculation:
    - Verifies ticks t < close_epoch - 60 are excluded from the window.
    - Verifies close_epoch - 60 <= t <= close_epoch are mapped to buckets [0, 59].
    - Verifies t = close_epoch is placed into bucket 59.
    - Verifies t = close_epoch + 0.001, +1.0, +5.0 are STRICTLY EXCLUDED.
    - Verifies mathematical identity between clean and post-expiration polluted streams.
    """

    def test_twap_boundary_exact_bucketing(self):
        """Verify each timestamp maps to the exact expected second bucket [0, 59]."""
        close_epoch = 10000.0
        window_start = close_epoch - 60.0  # 9940.0
        window_end = close_epoch            # 10000.0

        # Construct specific single-tick streams to inspect bucket placement
        # 1. t = window_start (9940.0) -> must land in bucket 0
        samples_b0 = [(9940.0, 100.0)]
        twap_b0 = compute_cf_1hz_twap(samples_b0, window_start, window_end)
        # Bucket 0 is 100.0, all other 59 buckets forward-fill with 100.0 -> average = 100.0
        assert twap_b0 == 100.0

        # 2. t = window_start + 0.999 (9940.999) -> must land in bucket 0
        samples_b0_sub = [(9940.999, 100.0)]
        assert compute_cf_1hz_twap(samples_b0_sub, window_start, window_end) == 100.0

        # 3. t = window_start + 1.0 (9941.0) -> bucket 1
        # If bucket 0 is empty and seeded by bucket 1, forward-fill gives 200.0
        samples_b1 = [(9941.0, 200.0)]
        assert compute_cf_1hz_twap(samples_b1, window_start, window_end) == 200.0

        # 4. t = close_epoch (10000.0) -> bucket 59
        # If tick at t=9940 is 100.0 and tick at t=10000.0 is 160.0:
        # buckets 0..58 will have 100.0 (59 buckets of 100.0 = 5900.0)
        # bucket 59 has 160.0
        # total sum = 5900.0 + 160.0 = 6060.0 -> twap = 6060.0 / 60 = 101.0
        samples_b59 = [(9940.0, 100.0), (10000.0, 160.0)]
        twap_b59 = compute_cf_1hz_twap(samples_b59, window_start, window_end)
        assert abs(twap_b59 - 101.0) < 1e-9, f"Expected 101.0, got {twap_b59}"

    def test_twap_mathematical_identity_clean_vs_polluted(self):
        """
        Verify that post-expiration ticks (t = close_epoch + 0.001, +1.0, +5.0, etc.)
        have ZERO effect on TWAP calculation. The result must be mathematically IDENTICAL.
        """
        close_epoch = 1731175000.0
        window_start = close_epoch - 60.0
        window_end = close_epoch

        # Generate a clean stream of 120 ticks within [window_start, window_end]
        clean_samples = []
        for i in range(120):
            # timestamps spaced every 0.5s from window_start to close_epoch
            t = window_start + (i * 0.5)
            # Oscillating spot price around 88,500
            price = 88500.0 + math.sin(i * 0.1) * 25.0 + (i * 0.15)
            clean_samples.append((t, price))

        # Compute clean TWAP
        clean_twap = compute_cf_1hz_twap(clean_samples, window_start, window_end)
        assert clean_twap > 0.0

        # Create polluted samples by appending post-expiration ticks with astronomical outliers
        polluted_samples = list(clean_samples)
        outlier_post_expiration_ticks = [
            (close_epoch + 0.0001, 999999999.0),  # 0.1ms after expiration: $1 billion
            (close_epoch + 0.001, 100000000.0),   # 1ms after expiration: $100 million
            (close_epoch + 0.01, 0.00001),         # 10ms after expiration: 0.001 cents
            (close_epoch + 0.5, 500000000.0),     # 500ms after expiration
            (close_epoch + 1.0, 1.0),              # 1s after expiration
            (close_epoch + 5.0, 999999.0),         # 5s after expiration
            (close_epoch + 10.0, 50000.0),         # 10s after expiration
            (close_epoch + 60.0, 0.01),            # 60s after expiration
        ]
        polluted_samples.extend(outlier_post_expiration_ticks)

        polluted_twap = compute_cf_1hz_twap(polluted_samples, window_start, window_end)

        # Invariance check: clean_twap and polluted_twap must be bit-for-bit identical
        assert clean_twap == polluted_twap, (
            f"Leakage detected! Clean TWAP: {clean_twap}, Polluted TWAP: {polluted_twap}, "
            f"Difference: {polluted_twap - clean_twap}"
        )

    def test_cf_synthetic_settler_resolve_settlement_invariance(self):
        """
        Verify resolve_cf_settlement outputs identical outcome and twap_price
        when post-expiration ticks are present in _SETTLEMENT_SAMPLES.
        """
        close_epoch = 1731175000.0
        strike = 88500.0
        window_start = close_epoch - 60.0
        window_end = close_epoch

        clean_samples = [
            (window_start + 1.0, 88500.0),
            (window_start + 10.0, 88505.0),
            (window_start + 25.0, 88512.0),
            (window_start + 45.0, 88515.0),
            (window_start + 59.0, 88520.0),
            (close_epoch, 88522.0),
        ]

        # 1. Clean resolution
        with cf_synthetic_settler._LOCK:
            cf_synthetic_settler._SETTLEMENT_SAMPLES["BTC"] = list(clean_samples)

        res_clean = resolve_cf_settlement(
            ticker="KXBTC15M-26NOV091800-T88510",
            strike=strike,
            asset="BTC",
            close_epoch=close_epoch,
        )

        assert res_clean["resolved"] is True
        assert res_clean["outcome"] == "yes"
        clean_price = res_clean["twap_price"]
        clean_count = res_clean["sample_count"]

        # 2. Add catastrophic post-expiration ticks that would flip YES to NO if leaked
        polluted_samples = list(clean_samples) + [
            (close_epoch + 0.001, 10.0),    # would crash TWAP if leaked
            (close_epoch + 1.0, 5.0),
            (close_epoch + 5.0, 1.0),
        ]

        with cf_synthetic_settler._LOCK:
            cf_synthetic_settler._SETTLEMENT_SAMPLES["BTC"] = list(polluted_samples)

        res_polluted = resolve_cf_settlement(
            ticker="KXBTC15M-26NOV091800-T88510",
            strike=strike,
            asset="BTC",
            close_epoch=close_epoch,
        )

        assert res_polluted["resolved"] is True
        assert res_polluted["outcome"] == res_clean["outcome"]
        assert res_polluted["twap_price"] == clean_price
        assert res_polluted["sample_count"] == clean_count, (
            f"Polluted ticks counted in sample_count! Clean: {clean_count}, Polluted: {res_polluted['sample_count']}"
        )

    def test_twap_forward_filling_and_prior_tick_seed(self):
        """
        Verify that prior ticks (t < window_start) seed the initial bucket,
        and missing seconds forward-fill accurately.
        """
        close_epoch = 1000.0
        window_start = close_epoch - 60.0  # 940.0
        window_end = close_epoch            # 1000.0

        # Prior tick at 935.0 with price 100.0
        # In-window tick only at 970.0 (second 30) with price 200.0
        samples = [
            (935.0, 100.0),   # prior tick (seeds bucket 0..29 with 100.0)
            (970.0, 200.0),   # second 30 (bucket 30..59 with 200.0)
        ]

        # Buckets 0..29 (30 buckets) = 100.0 * 30 = 3000.0
        # Buckets 30..59 (30 buckets) = 200.0 * 30 = 6000.0
        # Sum = 9000.0 -> TWAP = 9000.0 / 60 = 150.0
        twap = compute_cf_1hz_twap(samples, window_start, window_end)
        assert abs(twap - 150.0) < 1e-9

    def test_twap_nan_inf_nonpositive_rejection(self):
        """Verify NaNs, infinities, and non-positive prices are filtered out without corrupting TWAP."""
        close_epoch = 1000.0
        window_start = close_epoch - 60.0
        window_end = close_epoch

        samples = [
            (940.0, 100.0),
            (945.0, float("nan")),
            (950.0, float("inf")),
            (955.0, float("-inf")),
            (960.0, 0.0),
            (965.0, -50.0),
            (970.0, None),
            (1000.0, 100.0),
        ]

        twap = compute_cf_1hz_twap(samples, window_start, window_end)
        assert twap == 100.0

    def test_microsecond_boundary_leakage_exclusion(self):
        """
        Verify ticks at window_start - 1e-6 are strictly excluded from window_ticks,
        and ticks at window_end + 1e-6 are strictly excluded.
        """
        close_epoch = 1000.0
        window_start = close_epoch - 60.0  # 940.0
        window_end = close_epoch            # 1000.0

        samples = [
            (939.999999, 999999.0),  # 1 microsecond before window_start: prior tick, not window tick
            (940.0, 50.0),           # exact window start: bucket 0
            (1000.0, 50.0),          # exact window end: bucket 59
            (1000.000001, 888888.0), # 1 microsecond after window_end: post-expiration tick!
        ]

        twap = compute_cf_1hz_twap(samples, window_start, window_end)
        # Only 50.0 at 940.0 and 50.0 at 1000.0 should be used in the window.
        # Average must be 50.0, zero leakage of 999999.0 or 888888.0
        assert twap == 50.0

    def test_twap_empty_and_all_prior_ticks(self):
        """Verify compute_cf_1hz_twap returns 0.0 when no in-window ticks exist."""
        close_epoch = 1000.0
        window_start = 940.0
        window_end = 1000.0

        # Case 1: Empty list
        assert compute_cf_1hz_twap([], window_start, window_end) == 0.0

        # Case 2: Only prior ticks
        assert compute_cf_1hz_twap([(900.0, 100.0), (939.0, 105.0)], window_start, window_end) == 0.0

        # Case 3: Only post-expiration ticks
        assert compute_cf_1hz_twap([(1000.001, 100.0), (1050.0, 105.0)], window_start, window_end) == 0.0


# ============================================================================
# 2. Kalshi WebSocket Multi-Threaded Queue Scheduling & Subscription Pruning
# ============================================================================

class TestKalshiWSConcurrencyAndPruning:
    """
    Adversarial verification of WebSocket thread safety and pruning:
    - Multi-threaded calls to subscribe_to_market from 20 parallel threads while WS event loop runs.
    - Injection of expired tickers (e.g. KXBTC15M-26NOV091800-T68000) and verification of eviction
      from _subscribed_tickers, _market_cache, and _trade_cache.
    """

    def test_multithreaded_subscribe_20_parallel_threads(self):
        """
        Concurrently call subscribe_to_market from 20 parallel threads while
        the WebSocket event loop is running. Verify zero cross-thread queue exceptions.
        """
        loop = asyncio.new_event_loop()
        loop_ready = threading.Event()
        shutdown_event = threading.Event()
        commands_received = []

        def run_event_loop():
            asyncio.set_event_loop(loop)
            kalshi_ws._loop = loop
            kalshi_ws._command_queue = asyncio.Queue()
            loop_ready.set()

            async def drain_queue():
                while not shutdown_event.is_set():
                    try:
                        cmd = await asyncio.wait_for(kalshi_ws._command_queue.get(), timeout=0.1)
                        commands_received.append(cmd)
                    except asyncio.TimeoutError:
                        continue

            loop.run_until_complete(drain_queue())

        loop_thread = threading.Thread(target=run_event_loop, daemon=True)
        loop_thread.start()
        assert loop_ready.wait(timeout=3.0), "Event loop failed to start"

        try:
            with _subscription_lock:
                _subscribed_tickers.clear()

            num_threads = 20
            tickers_per_thread = 25
            total_tickers = num_threads * tickers_per_thread

            exceptions = []

            def worker(thread_idx: int):
                try:
                    for i in range(tickers_per_thread):
                        ticker = f"KXBTC15M-THREAD-{thread_idx}-SUB-{i}"
                        subscribe_to_market(ticker)
                except Exception as ex:
                    exceptions.append((thread_idx, ex))

            with ThreadPoolExecutor(max_workers=num_threads) as executor:
                futures = [executor.submit(worker, t_idx) for t_idx in range(num_threads)]
                for f in futures:
                    f.result()

            assert len(exceptions) == 0, f"Cross-thread exceptions observed: {exceptions}"

            # Verify all subscribed tickers were safely recorded
            with _subscription_lock:
                subscribed_count = len(_subscribed_tickers)
            assert subscribed_count == total_tickers, (
                f"Expected {total_tickers} subscriptions, got {subscribed_count}"
            )

            # Wait briefly for asyncio queue draining
            time.sleep(1.0)
            assert len(commands_received) == total_tickers, (
                f"Expected {total_tickers} commands in queue, drained {len(commands_received)}"
            )

            # Validate command format
            for cmd in commands_received:
                assert cmd["cmd"] == "subscribe"
                assert "params" in cmd
                assert len(cmd["params"]["market_tickers"]) == 1

        finally:
            shutdown_event.set()
            loop.call_soon_threadsafe(lambda: None)
            loop_thread.join(timeout=3.0)
            kalshi_ws._loop = None
            kalshi_ws._command_queue = None

    def test_concurrent_pruning_and_subscribing_no_deadlock(self):
        """Verify concurrent calls to subscribe_to_market and prune_expired_subscriptions do not deadlock."""
        num_threads = 10
        ops_per_thread = 50
        errors = []

        def worker(thread_id: int):
            try:
                for i in range(ops_per_thread):
                    if i % 2 == 0:
                        subscribe_to_market(f"KXBTC15M-RACE-{thread_id}-{i}")
                    else:
                        prune_expired_subscriptions(now_epoch=1731175200.0)
            except Exception as e:
                errors.append(e)

        with ThreadPoolExecutor(max_workers=num_threads) as pool:
            futures = [pool.submit(worker, tid) for tid in range(num_threads)]
            for f in futures:
                f.result()

        assert len(errors) == 0, f"Race condition errors: {errors}"

    def test_prune_expired_subscriptions_multi_criteria(self):
        """
        Verify prune_expired_subscriptions evicts expired contracts across
        all identification criteria (market_close_epoch regex, status, close_time ISO, close_epoch float)
        from _subscribed_tickers, _market_cache, and _trade_cache.
        """
        # Current reference time
        ref_now = 1731175200.0  # e.g., 2024-11-09T18:00:00Z equivalent

        # 1. Expired via market_close_epoch format:
        # KXBTC15M-26NOV091800-T68000 closes at 2026-11-09 18:00 America/New_York
        from backend.btc.market_results import market_close_epoch
        ep_close = market_close_epoch("KXBTC15M-26NOV091800-T68000")
        assert ep_close is not None, "Failed to parse market_close_epoch for test ticker"

        expired_ticker_regex = "KXBTC15M-26NOV091800-T68000"
        # Test evaluation at ep_close + 10s (strictly expired)
        test_now = ep_close + 10.0

        # 2. Expired via status "closed" / "settled"
        expired_ticker_status = "KXETH15M-STATUS-CLOSED"

        # 3. Expired via close_time ISO string in past
        expired_ticker_iso = "KXSOL15M-PAST-ISO"

        # 4. Active ticker (closing in future relative to test_now)
        # Using 26NOV092300 (closing at 23:00 ET, which is after 18:00 ET)
        active_ticker_future = "KXBTC15M-26NOV092300-T70000"
        ep_active = market_close_epoch(active_ticker_future)
        assert ep_active is not None and ep_active > test_now

        # 5. Active ticker via metadata
        active_ticker_meta = "KXDOGE15M-ACTIVE-META"

        with _subscription_lock:
            _subscribed_tickers.clear()
            _subscribed_tickers.update([
                expired_ticker_regex,
                expired_ticker_status,
                expired_ticker_iso,
                active_ticker_future,
                active_ticker_meta,
            ])

        with _cache_lock:
            _market_cache.clear()
            _trade_cache.clear()

            # Cache expired entries
            _market_cache[expired_ticker_regex] = {"market_ticker": expired_ticker_regex, "status": "active"}
            _trade_cache[expired_ticker_regex] = [{"price": 50, "count": 10}]

            _market_cache[expired_ticker_status] = {"market_ticker": expired_ticker_status, "status": "closed"}
            _trade_cache[expired_ticker_status] = [{"price": 99, "count": 5}]

            _market_cache[expired_ticker_iso] = {
                "market_ticker": expired_ticker_iso,
                "close_time": datetime.datetime.fromtimestamp(test_now - 300, datetime.timezone.utc).isoformat(),
            }
            _trade_cache[expired_ticker_iso] = [{"price": 20, "count": 2}]

            # Cache active entries
            _market_cache[active_ticker_future] = {"market_ticker": active_ticker_future, "status": "active"}
            _trade_cache[active_ticker_future] = [{"price": 45, "count": 12}]

            _market_cache[active_ticker_meta] = {
                "market_ticker": active_ticker_meta,
                "status": "open",
                "close_epoch": test_now + 1200.0,
            }
            _trade_cache[active_ticker_meta] = [{"price": 60, "count": 8}]

        # Run pruning
        pruned = prune_expired_subscriptions(now_epoch=test_now)

        # Assert expired were pruned
        assert expired_ticker_regex in pruned
        assert expired_ticker_status in pruned
        assert expired_ticker_iso in pruned

        # Assert active were NOT pruned
        assert active_ticker_future not in pruned
        assert active_ticker_meta not in pruned

        # Verify state in _subscribed_tickers
        with _subscription_lock:
            assert expired_ticker_regex not in _subscribed_tickers
            assert expired_ticker_status not in _subscribed_tickers
            assert expired_ticker_iso not in _subscribed_tickers
            assert active_ticker_future in _subscribed_tickers
            assert active_ticker_meta in _subscribed_tickers

        # Verify state in _market_cache and _trade_cache
        with _cache_lock:
            for exp in [expired_ticker_regex, expired_ticker_status, expired_ticker_iso]:
                assert exp not in _market_cache
                assert exp not in _trade_cache

            for act in [active_ticker_future, active_ticker_meta]:
                assert act in _market_cache
                assert act in _trade_cache

    def test_subscribe_triggers_automatic_pruning(self):
        """Verify calling subscribe_to_market actively triggers prune_expired_subscriptions."""
        now_ts = 1731175200.0
        expired_ticker = "KXBTC15M-AUTO-EXPIRED"

        with _subscription_lock:
            _subscribed_tickers.clear()
            _subscribed_tickers.add(expired_ticker)

        with _cache_lock:
            _market_cache.clear()
            _market_cache[expired_ticker] = {"status": "finalized", "close_epoch": now_ts - 500}

        # Subscribe to a new active market
        new_active = "KXBTC15M-NEW-ACTIVE"
        subscribe_to_market(new_active)

        # Expired market must be automatically evicted
        with _subscription_lock:
            assert expired_ticker not in _subscribed_tickers
            assert new_active in _subscribed_tickers


# ============================================================================
# 3. Kalshi Market Cache Integer Cents Parsing Stress Tests
# ============================================================================

class TestKalshiMarketCacheIntegerCentsParsing:
    """
    Adversarial verification of KalshiMarketCache integer cents parsing:
    - Decimal dollars vs integer cents (`yes_bid=55`, `yes_ask=57`, `price=56`).
    - String representations of numbers.
    - Derived NO side bids and asks.
    - Boundary edge cases (0 cents, 100 cents, float cent inputs).
    - Degraded and corrupt messages.
    """

    def _create_cache(self, ticker: str):
        cache = KalshiMarketCache.__new__(KalshiMarketCache)
        cache._lock = threading.Lock()
        cache._markets = {
            ticker: {
                "ticker": ticker,
                "last_price": 0.0,
                "yes_bid": 0.0,
                "yes_ask": 0.0,
                "no_bid": 0.0,
                "no_ask": 0.0,
                "volume": 0.0,
                "open_interest": 0.0,
            }
        }
        cache._updates_count = 0
        cache._updates_window = []
        return cache

    def test_integer_cents_normalization_to_dollar_floats(self):
        """Verify integer cents 55, 57, 56 are parsed to 0.55, 0.57, 0.56."""
        ticker = "KXBTC15M-TEST-CENTS"
        cache = self._create_cache(ticker)

        msg = {
            "market_ticker": ticker,
            "price": 56,
            "yes_bid": 55,
            "yes_ask": 57,
            "volume": 250,
            "open_interest": 100,
        }

        cache._on_ws_ticker_update(ticker, msg, time.time())
        m = cache._markets[ticker]

        assert m["last_price"] == 0.56
        assert m["yes_bid"] == 0.55
        assert m["yes_ask"] == 0.57
        # Derived NO sides
        assert m["no_ask"] == 0.45  # 1.0 - 0.55
        assert m["no_bid"] == 0.43  # 1.0 - 0.57
        assert m["volume"] == 250.0
        assert m["open_interest"] == 100.0

    def test_string_representations_of_cents_and_dollars(self):
        """Verify string numbers '55', '57', '0.56' parse accurately without exception."""
        ticker = "KXBTC15M-TEST-STRINGS"
        cache = self._create_cache(ticker)

        # String integer cents
        msg_str_cents = {
            "market_ticker": ticker,
            "price": "56",
            "yes_bid": "55",
            "yes_ask": "57",
            "volume": "1500",
            "open_interest": "300",
        }
        cache._on_ws_ticker_update(ticker, msg_str_cents, time.time())
        m = cache._markets[ticker]

        assert m["last_price"] == 0.56
        assert m["yes_bid"] == 0.55
        assert m["yes_ask"] == 0.57
        assert m["volume"] == 1500.0
        assert m["open_interest"] == 300.0

        # String decimal dollars
        msg_str_dollars = {
            "market_ticker": ticker,
            "price_dollars": "0.72",
            "yes_bid_dollars": "0.71",
            "yes_ask_dollars": "0.73",
            "volume_fp": "1650.5",
            "open_interest_fp": "320.0",
        }
        cache._on_ws_ticker_update(ticker, msg_str_dollars, time.time())
        m = cache._markets[ticker]

        assert m["last_price"] == 0.72
        assert m["yes_bid"] == 0.71
        assert m["yes_ask"] == 0.73
        assert m["no_ask"] == 0.29
        assert m["no_bid"] == 0.27
        assert m["volume"] == 1650.5
        assert m["open_interest"] == 320.0

    def test_mixed_formats_and_explicit_no_overrides(self):
        """Verify mixed cents and dollars fields, and explicit NO side overrides."""
        ticker = "KXBTC15M-TEST-MIXED"
        cache = self._create_cache(ticker)

        msg = {
            "market_ticker": ticker,
            "price": 50,                    # integer cents -> 0.50
            "yes_bid_dollars": 0.49,        # dollar float -> 0.49
            "yes_ask": "52",                # string cents -> 0.52
            "no_bid": 47,                   # explicit NO bid cents -> 0.47
            "no_ask_dollars": 0.51,         # explicit NO ask dollars -> 0.51
        }
        cache._on_ws_ticker_update(ticker, msg, time.time())
        m = cache._markets[ticker]

        assert m["last_price"] == 0.50
        assert m["yes_bid"] == 0.49
        assert m["yes_ask"] == 0.52
        # Explicit NO sides override derived NO values
        assert m["no_bid"] == 0.47
        assert m["no_ask"] == 0.51

    def test_boundary_cents_values(self):
        """Verify 0 cents, 1 cent, 99 cents, 100 cents, and float cent values."""
        ticker = "KXBTC15M-TEST-BOUNDARIES"
        cache = self._create_cache(ticker)

        # 0 cents bid and 100 cents ask
        msg_extreme = {
            "market_ticker": ticker,
            "price": 1,      # 1 cent -> 0.01
            "yes_bid": 0,    # 0 cents -> 0.00
            "yes_ask": 100,  # 100 cents -> 1.00
        }
        cache._on_ws_ticker_update(ticker, msg_extreme, time.time())
        m = cache._markets[ticker]

        assert m["last_price"] == 0.01
        assert m["yes_bid"] == 0.0
        assert m["yes_ask"] == 1.0
        assert m["no_bid"] == 0.0  # 1.0 - 1.0

        # Sub-1.0 float in cents key (already in dollar scale)
        msg_sub1 = {
            "market_ticker": ticker,
            "price": 0.65,
            "yes_bid": 0.64,
            "yes_ask": 0.66,
        }
        cache._on_ws_ticker_update(ticker, msg_sub1, time.time())
        m = cache._markets[ticker]

        assert m["last_price"] == 0.65
        assert m["yes_bid"] == 0.64
        assert m["yes_ask"] == 0.66

    def test_corrupt_and_empty_payload_resilience(self):
        """Verify unparseable values, empty strings, and None values do not crash or corrupt cache."""
        ticker = "KXBTC15M-TEST-CORRUPT"
        cache = self._create_cache(ticker)

        # Set initial healthy state
        cache._markets[ticker]["last_price"] = 0.50
        cache._markets[ticker]["yes_bid"] = 0.48
        cache._markets[ticker]["yes_ask"] = 0.52

        # Send corrupt payload
        corrupt_msg = {
            "market_ticker": ticker,
            "price": "NaN_INVALID",
            "price_dollars": None,
            "yes_bid": "",
            "yes_ask": "   ",
            "volume": "corrupt",
            "open_interest": None,
        }
        cache._on_ws_ticker_update(ticker, corrupt_msg, time.time())
        m = cache._markets[ticker]

        # Prior healthy values must be preserved
        assert m["last_price"] == 0.50
        assert m["yes_bid"] == 0.48
        assert m["yes_ask"] == 0.52
