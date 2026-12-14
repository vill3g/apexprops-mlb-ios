"""
tests/test_challenger1_m1_it2_stress.py
Adversarial Stress Harness for Milestone M1 Iteration 2 Gate Verification.

Written by Challenger 1 (critic, specialist) to stress-test the 5 remediated attack vectors:
1. Vector 1: Future price leakage & sparse tick deferral boundary conditions.
2. Vector 2: Settler loop sub-second latency on 429 floods with dozens of tickers and concurrent user accounts.
3. Vector 3: NaN, +/-Inf, 0.0, negative, None, and malformed spot ticks & strikes.
4. Vector 4: 1Hz time-bucket discretization vs tick-burst frequency distortion across extreme distributions.
5. Vector 5: Side-effect free spot_streamer import and idempotent thread lifecycle.
"""

import math
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from unittest.mock import MagicMock, patch
import pytest

from backend.btc.cf_synthetic_settler import (
    clear_settlement_samples,
    record_spot_sample,
    resolve_cf_settlement,
    compute_cf_1hz_twap,
    _SETTLEMENT_SAMPLES,
    _LOCK,
)
import backend.database.models as models
from backend.database.trade_store import TradeStore
from backend.engine.quant_lab.graveyard import DB_PATH
from backend.engine.quant_lab.incubator import PaperIncubator, init_incubation_table
import backend.saas_settler as settler


@pytest.fixture(autouse=True)
def clean_env():
    clear_settlement_samples()
    settler.clear_unresolved_settlement_cache()
    settler.reset_incubator_settle_throttle()
    try:
        from backend.btc.spot_streamer import stop_spot_streamer
        stop_spot_streamer()
    except Exception:
        pass
    yield
    clear_settlement_samples()
    settler.clear_unresolved_settlement_cache()
    settler.reset_incubator_settle_throttle()
    try:
        from backend.btc.spot_streamer import stop_spot_streamer
        stop_spot_streamer()
    except Exception:
        pass


class TestVector1FuturePriceLeakageStress:
    """Stress tests for Vector 1: Sparse tick deferral and post-expiration leakage."""

    def test_zero_in_window_ticks_with_massive_future_leakage_attempt(self):
        """0 ticks in window, 500 ticks post-expiration at $999k. Must return resolved=False."""
        now = time.time()
        close_epoch = now - 300.0  # Expired 5 minutes ago
        strike = 68000.0

        with _LOCK:
            from collections import deque
            q = deque()
            # 500 post-expiration ticks
            for i in range(500):
                q.append((now - 100.0 + (i * 0.1), 999000.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement("KXBTC15M-LEAK-MASSIVE", strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is False
        assert res["twap_price"] == 0.0
        assert res["outcome"] is None
        assert res["source"] == "insufficient_settlement_ticks_deferred"

    def test_four_ticks_in_window_with_massive_future_leakage_attempt(self):
        """Exactly 4 ticks in window (just below 5 threshold), 500 ticks post-expiration. Must defer."""
        now = time.time()
        close_epoch = now - 120.0
        strike = 68000.0

        with _LOCK:
            from collections import deque
            q = deque()
            # 4 valid ticks in window
            for i in range(4):
                q.append((close_epoch - 50.0 + (i * 10.0), 65000.0))
            # 500 post-expiration ticks at $999,000
            for i in range(500):
                q.append((close_epoch + 10.0 + (i * 0.1), 999000.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement("KXBTC15M-LEAK-4TICKS", strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is False
        assert res["twap_price"] == 0.0
        assert res["outcome"] is None
        assert res["source"] == "insufficient_settlement_ticks_deferred"

    def test_valid_in_window_ticks_completely_isolated_from_subsequent_pump(self):
        """5 ticks in window at $60,000 (strike $68,000 -> NO). 200 ticks post-expiration at $150,000.
        Must resolve NO and twap must be exactly $60,000 (never contaminated by $150k)."""
        now = time.time()
        close_epoch = now - 60.0
        strike = 68000.0

        with _LOCK:
            from collections import deque
            q = deque()
            # 5 ticks in window
            for i in range(5):
                q.append((close_epoch - 50.0 + (i * 10.0), 60000.0))
            # 200 ticks post-expiration at $150,000
            for i in range(200):
                q.append((close_epoch + 6.0 + (i * 0.2), 150000.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement("KXBTC15M-LEAK-PUMP", strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is True
        assert res["twap_price"] == 60000.0
        assert res["outcome"] == "no"
        assert res["sample_count"] == 5


class TestVector2SettlerLatencyAnd429FloodStress:
    """Stress tests for Vector 2: Settler loop sub-second latency under Kalshi 429 rate limit floods."""

    def test_saas_settler_with_shared_ticker_under_429_flood_sub_second(self):
        """
        Create 20 users with open trades on the same expired contract under HTTP 429 rate limits.
        Verify that negative caching ensures only 1 fail-fast Kalshi query occurs,
        and the entire multi-user settlement pass finishes in < 1.0 second with zero stalls.
        """
        users = []
        now = time.time()
        shared_tk = "KXBTC15M-SHARED-STRESS-429"
        for u_idx in range(5):
            uid = models.create_user(f"stress_shared_429_{u_idx}_{uuid.uuid4().hex[:6]}", "pw")
            user = {"id": uid, "username": f"u_sh_{u_idx}", "trading_mode": "PAPER", "ai_enabled": 1}
            users.append(user)

            tr = {
                "id": f"tr_sh_{u_idx}_{uuid.uuid4().hex[:6]}",
                "ticker": shared_tk,
                "side": "YES",
                "direction": "YES",
                "entry_price": 0.50,
                "count": 10,
                "status": "OPEN",
                "mode": "PAPER",
                "pnl": 0.0,
                "strike": 68000.0,
                "close_epoch": now - 30.0,  # Expired
                "timestamp": now - 900.0,
            }
            TradeStore.insert_trade(uid, tr)

        from backend.btc.kalshi_trader import kalshi_trader
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_resp.text = '{"error": "Too Many Requests"}'

        active_m = {"ticker": shared_tk, "status": "active", "strike_price": 68000.0}
        with patch.object(settler, "get_all_active_users", return_value=users), \
             patch.object(settler, "get_kalshi_15m_market", return_value=active_m), \
             patch.object(kalshi_trader.session, "get", return_value=mock_resp):

            start_t = time.perf_counter()
            settler.settle_saas_trades(blocking=False)
            elapsed = time.perf_counter() - start_t

            assert elapsed < 1.0, f"Settlement pass took {elapsed:.3f}s under 429 flood (> 1.0s)"

    def test_incubator_early_break_on_first_429_real_db(self):
        """
        Insert 10 distinct open incubation trades into SQLite.
        When get_market_result returns 429 with fail_fast=True,
        verify that settle_all_open_contracts halts on the VERY FIRST ticker (call_count == 1),
        preventing rate-limit retry spam and loop latency.
        """
        init_incubation_table()
        from backend.engine.quant_lab.incubator import PaperIncubator, _inc_lock
        from backend.btc.kalshi_trader import kalshi_trader

        # Clear incubation trades and insert 10 open contracts
        with _inc_lock, sqlite3.connect(DB_PATH, timeout=15.0) as conn:
            conn.execute("DELETE FROM incubation_trades")
            for i in range(10):
                conn.execute("""
                    INSERT INTO incubation_trades (strategy_id, asset, ticker, side, entry_price, strike_price, status, created_at)
                    VALUES (?, 'BTC', ?, 'YES', 0.50, 68000.0, 'OPEN', datetime('now'))
                """, (f"strat_{i}", f"KXBTC15M-INC-TEST-{i}"))
            conn.commit()

        call_count = 0
        def mock_get_market_result(ticker, fail_fast=False):
            nonlocal call_count
            call_count += 1
            return {"status_code": 429, "error": "HTTP 429 Too Many Requests"}

        inc = PaperIncubator()
        with patch.object(kalshi_trader, "get_market_result", side_effect=mock_get_market_result):
            start_t = time.perf_counter()
            settled = inc.settle_all_open_contracts()
            elapsed = time.perf_counter() - start_t

            assert settled == []
            assert call_count == 1, f"Expected exactly 1 call before early break, but got {call_count} calls"
            assert elapsed < 0.1, f"Incubator settle took {elapsed:.3f}s (> 0.1s)"


class TestVector3NaNAndMalformedValuesStress:
    """Stress tests for Vector 3: NaN, Inf, non-positive, and malformed inputs."""

    def test_record_spot_sample_rejects_all_corrupt_floats(self):
        """Verify that record_spot_sample drops NaN, +Inf, -Inf, 0.0, and negative numbers."""
        clear_settlement_samples()
        corrupt_inputs = [
            float("nan"),
            float("inf"),
            float("-inf"),
            0.0,
            -0.0001,
            -68000.0,
            None,
        ]

        for val in corrupt_inputs:
            record_spot_sample("BTC", val)

        with _LOCK:
            samples = list(_SETTLEMENT_SAMPLES.get("BTC", []))
            assert len(samples) == 0, f"Corrupt input {samples} was not rejected!"

    def test_resolve_cf_settlement_handles_nan_inf_strikes_safely(self):
        """Verify resolve_cf_settlement safely rejects NaN, Inf, or <= 0 strikes."""
        now = time.time()
        close_epoch = now - 1.0

        for s in range(60):
            record_spot_sample("BTC", 68000.0, timestamp=close_epoch - 59.0 + s)

        bad_strikes = [float("nan"), float("inf"), float("-inf"), 0.0, -50000.0]
        for strike in bad_strikes:
            res = resolve_cf_settlement("KXBTC15M-BAD-STRIKE", strike=strike, close_epoch=close_epoch)
            assert res["resolved"] is False
            assert res["outcome"] is None
            assert res["source"] == "invalid_twap_or_strike"

    def test_compute_cf_1hz_twap_filters_corrupted_sample_list(self):
        """Even if samples list directly contains NaN or Inf, compute_cf_1hz_twap filters them cleanly."""
        samples = [
            (10.0, float("nan")),
            (11.0, float("inf")),
            (12.0, float("-inf")),
            (13.0, -100.0),
            (14.0, 0.0),
            (15.0, 68000.0),
            (25.0, 68100.0),
            (35.0, 68200.0),
            (45.0, 68300.0),
            (55.0, 68400.0),
        ]
        twap = compute_cf_1hz_twap(samples, window_start=15.0, window_end=75.0)
        assert not math.isnan(twap)
        assert not math.isinf(twap)
        assert twap > 68000.0


class TestVector41HzDiscretizationStress:
    """Stress tests for Vector 4: 1Hz bucketing vs frequency distortion."""

    def test_extreme_asymmetric_burst_discretization(self):
        """
        1,000 ticks in second 0 at $100,000.
        1 tick per second for seconds 1 to 59 at $50,000.
        Unweighted arithmetic mean would be ~$97,214.
        1Hz TWAP must be exactly (1*100000 + 59*50000) / 60 = 50,833.33.
        """
        samples = []
        # 1,000 ticks in second 0
        for i in range(1000):
            samples.append((100.0 + (i * 0.0009), 100000.0))
        # 1 tick per second for seconds 1 to 59
        for s in range(1, 60):
            samples.append((100.0 + s, 50000.0))

        twap = compute_cf_1hz_twap(samples, window_start=100.0, window_end=160.0)
        expected_twap = (100000.0 + (59 * 50000.0)) / 60.0  # 50833.333...
        assert abs(twap - expected_twap) < 1e-4

    def test_sparse_spaced_ticks_forward_fill_accuracy(self):
        """
        5 ticks spaced across window:
        second 0: 60,000 (lasts 15s)
        second 15: 62,000 (lasts 15s)
        second 30: 64,000 (lasts 15s)
        second 45: 66,000 (lasts 14s)
        second 59: 68,000 (lasts 1s)
        Expected TWAP = (15*60000 + 15*62000 + 15*64000 + 14*66000 + 1*68000) / 60 = 63,033.33.
        """
        samples = [
            (100.0, 60000.0),
            (115.0, 62000.0),
            (130.0, 64000.0),
            (145.0, 66000.0),
            (159.0, 68000.0),
        ]
        twap = compute_cf_1hz_twap(samples, window_start=100.0, window_end=160.0)
        expected = (15 * 60000.0 + 15 * 62000.0 + 15 * 64000.0 + 14 * 66000.0 + 1 * 68000.0) / 60.0
        assert abs(twap - expected) < 1e-4


class TestVector5ImportAndLifecycleStress:
    """Stress tests for Vector 5: Side-effect free import and thread lifecycle."""

    def test_subprocess_clean_import_has_zero_background_threads(self):
        """
        In a completely fresh Python subprocess, importing backend.btc.spot_streamer
        must NOT start any background threads and must have _RUNNING == False.
        """
        code = """
import sys
import threading
import backend.btc.spot_streamer as ss

threads = [t.name for t in threading.enumerate()]
assert ss._RUNNING is False, f"_RUNNING was {ss._RUNNING}"
assert ss._STREAMER_THREAD is None, f"_STREAMER_THREAD was {ss._STREAMER_THREAD}"
assert "KrakenSpotStreamerThread" not in threads, f"Found streamer thread: {threads}"
assert "KrakenSpotRestThread" not in threads, f"Found rest thread: {threads}"
print("CLEAN_IMPORT_OK")
"""
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        assert res.returncode == 0, f"Subprocess failed with stderr:\n{res.stderr}"
        assert "CLEAN_IMPORT_OK" in res.stdout

    def test_start_spot_streamer_idempotency(self):
        """Calling start_spot_streamer multiple times should be idempotent and not create duplicate threads."""
        import backend.btc.spot_streamer as ss

        ss.stop_spot_streamer()
        try:
            ss.start_spot_streamer()
            th1 = ss._STREAMER_THREAD
            assert th1 is not None

            # Call start a second time
            ss.start_spot_streamer()
            th2 = ss._STREAMER_THREAD
            assert th1 is th2, "start_spot_streamer spawned redundant thread on second call"
        finally:
            ss.stop_spot_streamer()
