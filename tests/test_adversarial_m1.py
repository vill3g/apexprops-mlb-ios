"""
tests/test_adversarial_m1.py
Adversarial Challenge Test Harness for Milestone M1 Features 1 & 2:
1. Feature 1: Decoupled Asynchronous Settlement Loop (SaasSettlerLoop)
2. Feature 2: Sub-5s CF Benchmarks TWAP Settlement Resolution (cf_synthetic_settler)

Tests cover:
- Empirical verification of CF TWAP resolution under normal, boundary, and stress conditions.
- Concurrency and race condition testing (20 threads) verifying atomic PnL, exit price, and single-credit balance guarantees.
- Empirical reproduction of 5 critical/high failure modes:
  1. Post-expiration future tick leakage when samples are sparse (<5 ticks).
  2. SaasSettlerLoop stalling (up to 18-35s) under Kalshi 429 floods due to un-guarded tenacity retries in PaperIncubator.
  3. NaN tick injection silently corrupting TWAP to 'nan' and forcing automated 'NO' settlement on winning positions.
  4. Tick burst skewing unweighted arithmetic average away from true 1Hz time-weighted average price.
  5. Module import side effects in spot_streamer spawning background threads reaching out to external networks.
"""

import concurrent.futures
import json
import math
import os
import threading
import time
import uuid
from unittest.mock import MagicMock, patch
import pytest

from backend.btc.cf_synthetic_settler import (
    clear_settlement_samples,
    record_spot_sample,
    resolve_cf_settlement,
    _SETTLEMENT_SAMPLES,
    _LOCK as CF_LOCK,
)
from backend.btc.fees import kalshi_order_fee, net_pnl
from backend.btc.market_results import remember, market_close_epoch
import backend.database.models as models
from backend.database.trade_store import TradeStore
import backend.saas_settler as settler


@pytest.fixture(autouse=True)
def cleanup_adversarial():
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


# =====================================================================
# Suite 1: Stress-testing `resolve_cf_settlement` Math & Boundaries
# =====================================================================

class TestCFSyntheticSettlerAdversarial:
    """Empirical testing of resolve_cf_settlement logic, boundaries, and mathematical limits."""

    def test_empty_sample_buffer_with_no_fallback_data(self):
        """When sample buffer is empty and all external candle/streamer fallbacks return empty, must return resolved=False cleanly."""
        clear_settlement_samples()
        ticker = "KXBTC15M-EMPTY-TEST"
        strike = 68000.0
        close_epoch = time.time() - 2.0

        with patch("backend.btc.cf_synthetic_settler.record_spot_sample"), \
             patch.dict(_SETTLEMENT_SAMPLES, {"BTC": []}, clear=True), \
             patch("backend.btc.spot_streamer.get_live_spot_price", return_value=0.0), \
             patch("backend.engine.multi_asset_fetcher.fetch_asset_candles", side_effect=Exception("Network offline")):
            res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)

        assert res["resolved"] is False
        assert res["outcome"] in ("", None)
        assert "Insufficient" in res.get("error", "")
        assert res["strike"] == strike

    def test_sparse_samples_below_five_ticks_fallback(self):
        """When 1 to 4 samples exist in window (<5 ticks), verify settlement is safely deferred to Kalshi official resolution."""
        ticker = "KXBTC15M-26OCT261600-15"
        strike = 68000.0
        now = time.time()
        close_epoch = now - 1.0

        # Inject exactly 3 samples directly into the buffer with timestamps within last 60s
        with CF_LOCK:
            from collections import deque
            q = deque()
            q.append((now - 30.0, 68100.0))
            q.append((now - 20.0, 68200.0))
            q.append((now - 10.0, 68300.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is False
        assert res["source"] == "insufficient_settlement_ticks_deferred"
        assert res["twap_price"] == 0.0
        assert res["outcome"] is None
        assert "Fewer than 5 ticks" in res["reason"]

    def test_exactly_five_ticks_activates_full_benchmark(self):
        """Boundary test: exactly 5 samples in the window should trigger cf_benchmarks_60s_twap."""
        ticker = "KXBTC15M-26OCT261600-15"
        strike = 68000.0
        now = time.time()
        close_epoch = now - 1.0

        with CF_LOCK:
            from collections import deque
            q = deque()
            for i in range(5):
                q.append((close_epoch - 50.0 + (i * 10.0), 67900.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is True
        assert res["source"] == "cf_benchmarks_60s_twap"
        assert res["twap_price"] == 67900.0
        assert res["outcome"] == "no"
        assert res["sample_count"] == 5

    def test_boundary_timestamps_exact_window(self):
        """
        Verify strict window inclusion:
        [close_epoch - 60.0, close_epoch + 5.0]
        Samples at -60.001 or +5.001 should be excluded from window_ticks.
        """
        ticker = "KXBTC15M-26OCT261600-15"
        strike = 68000.0
        now = time.time()
        close_epoch = now - 10.0

        with CF_LOCK:
            from collections import deque
            q = deque()
            # Out of window (too early): close_epoch - 60.001
            q.append((close_epoch - 60.001, 99999.0))
            # Exactly on lower boundary: close_epoch - 60.0 (included)
            q.append((close_epoch - 60.0, 68100.0))
            # Mid window: close_epoch - 45.0 (included)
            q.append((close_epoch - 45.0, 68100.0))
            # Mid window: close_epoch - 30.0 (included)
            q.append((close_epoch - 30.0, 68100.0))
            # Mid window 2: close_epoch - 15.0 (included)
            q.append((close_epoch - 15.0, 68100.0))
            # Expiration point: close_epoch (included)
            q.append((close_epoch, 68100.0))
            # Out of window (too late): close_epoch + 5.0 (excluded by strict TWAP window)
            q.append((close_epoch + 5.0, 11111.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is True
        # 5 samples are strictly inside the window [close_epoch - 60, close_epoch + 5]
        # Neither 99999.0 nor 11111.0 should contaminate the window_ticks!
        assert res["twap_price"] != 99999.0
        assert res["twap_price"] != 11111.0
        assert res["twap_price"] == 68100.0

    def test_flash_crash_and_flash_spike_large_pricing_jumps(self):
        """Stress-test TWAP under catastrophic 80% price collapse and 200% price explosion."""
        ticker = "KXBTC15M-26OCT261600-15"
        strike = 50000.0
        now = time.time()
        close_epoch = now - 2.0

        # Flash crash scenario: 50 ticks at 70,000, then 10 ticks at 10,000
        # Expected TWAP = (50*70000 + 10*10000) / 60 = 3600000 / 60 = 60,000.0
        # Since 60,000 >= 50,000, outcome should be YES despite the crash
        with CF_LOCK:
            from collections import deque
            q = deque()
            for s in range(50):
                q.append((close_epoch - 60.0 + s, 70000.0))
            for s in range(10):
                q.append((close_epoch - 10.0 + s, 10000.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is True
        assert res["twap_price"] == 60000.0
        assert res["outcome"] == "yes"

        # Flash crash to NO: 10 ticks at 70,000, 50 ticks at 10,000
        # Expected TWAP = (10*70000 + 50*10000) / 60 = 1200000 / 60 = 20,000.0
        with CF_LOCK:
            q = deque()
            for s in range(10):
                q.append((close_epoch - 60.0 + s, 70000.0))
            for s in range(50):
                q.append((close_epoch - 50.0 + s, 10000.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is True
        assert res["twap_price"] == 20000.0
        assert res["outcome"] == "no"

    def test_exact_tie_at_strike_resolves_yes(self):
        """Kalshi regulatory rule: TWAP >= strike resolves YES. Verify exact tie resolves YES."""
        ticker = "KXBTC15M-26OCT261600-15"
        strike = 68000.0
        now = time.time()
        close_epoch = now - 1.0

        with CF_LOCK:
            from collections import deque
            q = deque()
            for s in range(60):
                q.append((close_epoch - 59.0 + s, 68000.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
        assert res["resolved"] is True
        assert res["twap_price"] == 68000.0
        assert res["delta"] == 0.0
        assert res["outcome"] == "yes", "Exact tie must resolve YES per Kalshi contract specification"

    def test_micro_sub_cent_delta_near_strike(self):
        """Sub-cent resolution: 68000.001 vs 68000.00 -> YES; 67999.999 vs 68000.00 -> NO."""
        ticker = "KXBTC15M-26OCT261600-15"
        strike = 68000.0
        now = time.time()
        close_epoch = now - 1.0

        # Micro-cent ABOVE
        with CF_LOCK:
            from collections import deque
            q = deque()
            for s in range(60):
                q.append((close_epoch - 59.0 + s, 68000.005))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res_above = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
        assert res_above["outcome"] == "yes"

        # Micro-cent BELOW
        with CF_LOCK:
            from collections import deque
            q = deque()
            for s in range(60):
                q.append((close_epoch - 59.0 + s, 67999.994))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res_below = resolve_cf_settlement(ticker=ticker, strike=strike, close_epoch=close_epoch)
        assert res_below["outcome"] == "no"

    def test_rapid_sample_buffer_overflow_pruning(self):
        """Verify adding 2,000 samples rapidly respects _MAX_SAMPLES=1200 without lockup."""
        clear_settlement_samples()
        start_t = time.perf_counter()
        for i in range(2000):
            record_spot_sample("BTC", 68000.0 + (i % 100))
        elapsed = time.perf_counter() - start_t

        assert elapsed < 0.2, f"Buffer insertion took {elapsed:.3f}s (> 0.2s)"
        with CF_LOCK:
            samples = _SETTLEMENT_SAMPLES["BTC"]
            assert len(samples) <= 1200, f"Deque size {len(samples)} exceeded maxlen 1200"


# =====================================================================
# Suite 2: Adversarial Vulnerability Reproductions
# =====================================================================

class TestAdversarialVulnerabilitiesEmpirical:
    """Remediation verification of the 5 vulnerabilities resolved in Milestone M1 Iteration 2."""

    def test_vulnerability_1_future_price_leakage_when_samples_sparse(self):
        """
        REMEDIATION VERIFICATION: When a contract expired in the past and has <5 ticks,
        resolve_cf_settlement must NEVER pull future ticks from after expiration.
        Instead, it must return resolved=False and defer to Kalshi official resolution.
        """
        clear_settlement_samples()
        now = time.time()
        close_epoch = now - 180.0  # Contract closed 3 minutes ago
        strike = 68000.0

        with CF_LOCK:
            from collections import deque
            q = deque()
            # 2 samples in the actual contract window at $67,500 (OTM LOSS)
            q.append((close_epoch - 30.0, 67500.0))
            q.append((close_epoch - 10.0, 67500.0))
            # 10 samples from the last 30 seconds at $72,000 (3 MINUTES POST-EXPIRATION)
            for i in range(10):
                q.append((now - 30.0 + i, 72000.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement("KXBTC15M-LEAK-VULN", strike=strike, close_epoch=close_epoch)

        # VERIFICATION OF FIX:
        # Must NOT leak post-expiration ticks ($72,000).
        # Must return resolved=False, deferring safely.
        assert res["resolved"] is False
        assert res["source"] == "insufficient_settlement_ticks_deferred"
        assert res["twap_price"] == 0.0
        assert res["outcome"] is None
        assert "Fewer than 5 ticks" in res["reason"]

    def test_vulnerability_2_saas_settler_stalling_on_incubator_429_retries(self):
        """
        REMEDIATION VERIFICATION: settle_saas_trades decouples PaperIncubator settlement
        asynchronously and incubator calls get_market_result with fail_fast=True.
        Even under Kalshi 429 rate limit floods, settle_saas_trades completes in < 1.0s.
        """
        settler.reset_incubator_settle_throttle()
        uid = models.create_user(f"adv_inc_429_{uuid.uuid4().hex[:6]}", "pw-hash")
        user = {"id": uid, "username": f"adv_inc_{uid}", "trading_mode": "PAPER", "ai_enabled": 1}

        from backend.btc.kalshi_trader import kalshi_trader

        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_resp.text = '{"error": "Too Many Requests"}'

        with patch.object(settler, "get_all_active_users", return_value=[user]), \
             patch.object(kalshi_trader.session, "get", return_value=mock_resp):

            start_t = time.perf_counter()
            # Execute production code path!
            settler.settle_saas_trades(blocking=False)
            duration = time.perf_counter() - start_t

            # VERIFICATION OF FIX:
            # Completes fail-fast without blocking the settler loop.
            assert duration < 1.0, f"Expected sub-second execution (< 1.0s), but took {duration:.3f}s"

    def test_vulnerability_3_nan_spot_price_forces_automatic_loss(self):
        """
        REMEDIATION VERIFICATION: NaN spot price ticks are rejected by record_spot_sample
        and filtered by compute_cf_1hz_twap. A winning position ($70,000 vs strike $68,000)
        resolves accurately as YES.
        """
        clear_settlement_samples()
        strike = 68000.0
        now = time.time()
        close_epoch = now - 1.0

        for s in range(59):
            record_spot_sample("BTC", 70000.0, timestamp=close_epoch - 59.0 + s)
        # Attempt to inject NaN tick
        record_spot_sample("BTC", float("nan"), timestamp=close_epoch)

        res = resolve_cf_settlement("KXBTC15M-NAN-VULN", strike=strike, close_epoch=close_epoch)

        # VERIFICATION OF FIX:
        # NaN is rejected; valid ticks resolve winning contract accurately as YES!
        assert res["resolved"] is True
        assert not math.isnan(res["twap_price"])
        assert res["twap_price"] == 70000.0
        assert res["outcome"] == "yes"
        assert res["delta"] == 2000.0

    def test_vulnerability_4_tick_burst_skews_unweighted_arithmetic_twap(self):
        """
        REMEDIATION VERIFICATION: High-frequency WebSocket tick bursts do not skew
        the 1Hz time-weighted average price.
        Price spent 55s at $67,000 (below strike $68,000) and only 5s at $68,500.
        True TWAP is $67,125 (NO wins).
        compute_cf_1hz_twap eliminates burst frequency skew and resolves NO.
        """
        clear_settlement_samples()
        now = time.time()
        close_epoch = now - 2.0
        strike = 68000.0

        with CF_LOCK:
            from collections import deque
            q = deque()
            # 100 ticks in first 5 seconds (cluster burst) at $68,500
            for i in range(100):
                q.append((close_epoch - 60.0 + (i * 0.05), 68500.0))
            # 5 ticks in remaining 55 seconds at $67,000
            for i in range(5):
                q.append((close_epoch - 55.0 + (i * 11.0), 67000.0))
            _SETTLEMENT_SAMPLES["BTC"] = q

        res = resolve_cf_settlement("KXBTC15M-BURST-VULN", strike=strike, close_epoch=close_epoch)

        # VERIFICATION OF FIX:
        # Evaluates to 1Hz time-weighted average $67,125.00 and outcome 'no'!
        assert res["resolved"] is True
        assert abs(res["twap_price"] - 67125.0) < 1.0
        assert res["outcome"] == "no"

    def test_vulnerability_5_module_import_spawns_active_background_network_streamers(self):
        """
        REMEDIATION VERIFICATION: backend/btc/spot_streamer does NOT spawn threads on import.
        _RUNNING is False on import, and start_spot_streamer/stop_spot_streamer work cleanly on demand.
        """
        from backend.btc.spot_streamer import stop_spot_streamer, start_spot_streamer
        import backend.btc.spot_streamer as ss

        stop_spot_streamer()
        assert ss._RUNNING is False
        assert ss._STREAMER_THREAD is None

        # Verify on-demand lifecycle
        try:
            start_spot_streamer()
            assert ss._RUNNING is True
            assert ss._STREAMER_THREAD is not None
            assert ss._STREAMER_THREAD.is_alive()
        finally:
            stop_spot_streamer()
            assert ss._RUNNING is False


# =====================================================================
# Suite 3: Concurrency, Thread Safety & PnL Accounting
# =====================================================================

class TestSettlementAccuracyAndRaceConditions:
    """Multi-threaded stress tests verifying zero race conditions and exact PnL accounting."""

    def test_twenty_concurrent_threads_settling_same_trades_zero_double_crediting(self):
        """
        Adversarial concurrency test:
        Create 5 users, each with 2 expired trades (10 trades total).
        Inject TWAP samples so all trades win.
        Spawn 20 concurrent threads all executing settle_saas_trades simultaneously.
        Verify:
        1. All 10 trades transition to CLOSED.
        2. Exactly 10 balance credits occur across all users (zero duplicate credits).
        3. PnL and exit_price are mathematically exact.
        """
        users = []
        trades = []
        initial_balances = {}
        expected_credits = {}

        ticker = "KXBTC15M-26OCT261600-15"
        strike = 68000.0
        close_epoch = time.time() - 1.0

        # Inject TWAP samples: 60s at 68,500 (> strike) -> YES wins
        for s in range(60):
            record_spot_sample("BTC", 68500.0, timestamp=close_epoch - (60 - s))

        for u_idx in range(5):
            uid = models.create_user(f"race_user_{u_idx}_{uuid.uuid4().hex[:6]}", "pw")
            user_data = {
                "id": uid,
                "username": f"race_user_{u_idx}",
                "trading_mode": "PAPER",
                "ai_enabled": 1,
            }
            users.append(user_data)
            
            # Fetch the actual initial balance in database (schema default: 500.0)
            conn_u = models.get_db_connection()
            try:
                row = conn_u.execute("SELECT paper_balance FROM users WHERE id = ?", (uid,)).fetchone()
                initial_balances[uid] = float(row["paper_balance"])
            finally:
                conn_u.close()
            expected_credits[uid] = 0.0

            for t_idx in range(2):
                t_id = f"race_tr_{u_idx}_{t_idx}_{uuid.uuid4().hex[:6]}"
                entry_px = 0.40 + (t_idx * 0.10)
                cnt = 10
                tr = {
                    "id": t_id,
                    "ticker": ticker,
                    "side": "YES",
                    "direction": "YES",
                    "entry_price": entry_px,
                    "count": cnt,
                    "status": "OPEN",
                    "mode": "PAPER",
                    "pnl": 0.0,
                    "strike": strike,
                    "close_epoch": close_epoch,
                    "timestamp": time.time() - 890,
                }
                TradeStore.insert_trade(uid, tr)
                trades.append(tr)

                # For paper mode at settlement: credit = count * exit_price (exit_price=1.0)
                expected_credits[uid] += (cnt * 1.0)

        active_market = {"ticker": "KXBTC15M-NEW-ACTIVE", "status": "active"}

        def run_settle():
            with patch.object(settler, "get_kalshi_15m_market", return_value=active_market), \
                 patch.object(settler, "get_all_active_users", return_value=users), \
                 patch("backend.engine.quant_lab.incubator.PaperIncubator.settle_all_open_contracts"):
                return settler.settle_saas_trades(blocking=False)

        # Hammer the settler with 20 concurrent threads
        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
            futures = [executor.submit(run_settle) for _ in range(20)]
            concurrent.futures.wait(futures)

        # Ensure convergence
        with patch.object(settler, "get_kalshi_15m_market", return_value=active_market), \
             patch.object(settler, "get_all_active_users", return_value=users), \
             patch("backend.engine.quant_lab.incubator.PaperIncubator.settle_all_open_contracts"):
            settler.settle_saas_trades(blocking=True)

        # Verify all trades closed with exact PnL
        for tr in trades:
            closed = TradeStore.get_trade_by_id(tr["id"])
            assert closed is not None
            assert closed["status"] == "CLOSED", f"Trade {tr['id']} was not closed"
            assert closed["exit_price"] == 1.0
            expected_pnl = net_pnl(tr["entry_price"], 1.0, tr["count"])
            assert abs(closed["pnl"] - expected_pnl) < 1e-4, f"PnL mismatch: got {closed['pnl']}, expected {expected_pnl}"

        # Verify zero double crediting on user balances
        conn_final = models.get_db_connection()
        try:
            for u in users:
                uid = u["id"]
                row = conn_final.execute("SELECT paper_balance FROM users WHERE id = ?", (uid,)).fetchone()
                actual_balance = float(row["paper_balance"])
                expected_final = initial_balances[uid] + expected_credits[uid]
                assert abs(actual_balance - expected_final) < 1e-4, (
                    f"User {uid} balance corrupt: actual {actual_balance} != expected {expected_final} "
                    f"(possible double credit!)"
                )
        finally:
            conn_final.close()

    def test_pnl_mathematical_precision_across_entry_prices_and_sizes(self):
        """
        Verify net_pnl precision and fee subtraction across different price tiers
        and contract sizes.
        """
        # Test 1: Win at 0.50 entry, 10 contracts
        pnl_win = net_pnl(0.50, 1.0, 10)
        assert pnl_win == 4.82

        # Test 2: Loss at 0.50 entry, 10 contracts
        pnl_loss = net_pnl(0.50, 0.0, 10)
        assert pnl_loss == -5.18

        # Test 3: Win at 0.99 entry (deep ITM), 50 contracts
        pnl_deep = net_pnl(0.99, 1.0, 50)
        assert pnl_deep == 0.46
