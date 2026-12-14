"""
Empirical Adversarial Test Suite for Milestone M4:
Multi-Asset Exit Thresholds, Parameter Shadowing, and Spot Streamer Latency Sniper Wiring.

Authored by challenger_m4_2 (Empirical Challenger)
Target components:
- backend/btc/auto_executor/remediations.py
- backend/btc/spot_streamer.py
- backend/engine/latency_arbitrage.py
"""
import concurrent.futures
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import pytest


# ===========================================================================
# Section 1: Multi-Asset Threshold Calibration & Parameter Shadowing
# ===========================================================================

class TestAdversarialMultiAssetThresholdCalibration(unittest.TestCase):
    """
    Adversarially tests multi-asset exit thresholds, resolution precedence,
    and guarantees zero parameter shadowing across BTC, ETH, SOL, and custom callers.
    """

    def test_eth_legacy_btc_asset_tag_resolves_to_eth_thresholds(self):
        """
        Adversarial scenario: Legacy database trade has asset='BTC' by default,
        but the market ticker is an ETH 15m contract ('KXETHD-26MAR14-T3200').
        Must strictly resolve to ETH thresholds ($3.50 cushion, $7.50 disaster),
        NOT BTC thresholds ($35.00 cushion, $75.00 disaster).
        """
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline, evaluate_ai_dynamic_exits

        legacy_eth_trade = {
            "id": "trade_eth_legacy_001",
            "side": "YES",
            "direction": "ABOVE",
            "entry_price": 0.50,
            "asset": "BTC",  # Legacy default
            "ticker": "KXETHD-26MAR14-T3200",
            "count": 1,
        }

        # Sub-test 1A: Spot cushion = $10.00 at T-60s with bid $0.75
        # Under BTC ($35 cushion), $10 < $35 -> FALSE ALARM SALVAGE
        # Under ETH ($3.50 cushion), $10 > $3.50 -> SAFE (no salvage)
        res_cushion = evaluate_exit_discipline(
            trade=legacy_eth_trade,
            current_bid=0.75,
            spot_price=3210.0,
            strike_price=3200.0,
            seconds_left=60,
            asset=None,  # No explicit asset passed
        )
        self.assertFalse(
            res_cushion["should_close"],
            "Legacy trade with ticker KXETHD must resolve to ETH ($3.50 cushion), preventing false salvage"
        )

        # Sub-test 1B: Spot cushion = $2.00 at T-60s with bid $0.40
        # For ETH ($3.50 cushion), $2.00 < $3.50 -> MUST trigger salvage
        res_danger = evaluate_exit_discipline(
            trade=legacy_eth_trade,
            current_bid=0.40,
            spot_price=3202.0,
            strike_price=3200.0,
            seconds_left=60,
            asset=None,
        )
        self.assertTrue(res_danger["should_close"])
        self.assertIn("PRE_SETTLEMENT_SALVAGE_GUARD", res_danger["reason"])
        self.assertIn("ETH", res_danger["reason"])

        # Sub-test 1C: Structural disaster invalidation
        # Spot deficit = $8.00 at T-300s.
        # Under BTC ($75 disaster), $8.00 is safe.
        # Under ETH ($7.50 disaster), $8.00 > $7.50 -> MUST trigger invalidation
        res_disaster = evaluate_exit_discipline(
            trade=legacy_eth_trade,
            current_bid=0.30,
            spot_price=3192.0,
            strike_price=3200.0,
            seconds_left=300,
            asset=None,
        )
        self.assertTrue(res_disaster["should_close"])
        self.assertIn("STRUCTURAL_SPOT_INVALIDATION", res_disaster["reason"])
        self.assertIn("ETH", res_disaster["reason"])

        # Sub-test 1D: evaluate_ai_dynamic_exits with legacy BTC tag
        # Spot deficit = $7.00 at T-200s.
        # AI ETH disaster is $6.50, AI BTC disaster is $65.0.
        # Deficit $7.00 > $6.50 -> MUST trigger AI_STRUCTURAL_SPOT_STOP
        res_ai = evaluate_ai_dynamic_exits(
            trade=legacy_eth_trade,
            current_bid=0.30,
            current_ask=0.35,
            spot_price=3193.0,
            strike_price=3200.0,
            seconds_left=200,
            asset=None,
        )
        self.assertTrue(res_ai["should_close"])
        self.assertIn("AI_STRUCTURAL_SPOT_STOP", res_ai["reason"])
        self.assertIn("ETH", res_ai["reason"])

    def test_sol_threshold_calibration_and_invalidation(self):
        """
        Adversarial scenario: SOL trades ('KXSOL-...') must resolve to
        $0.35 cushion and $0.75 disaster thresholds in evaluate_exit_discipline,
        and $0.25 cushion and $0.65 disaster in evaluate_ai_dynamic_exits.
        """
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline, evaluate_ai_dynamic_exits

        sol_trade = {
            "id": "trade_sol_001",
            "side": "YES",
            "direction": "ABOVE",
            "entry_price": 0.50,
            "ticker": "KXSOL-26MAR14-T180",
            "count": 1,
        }

        # Sub-test 2A: Cushion boundary test at T-60s
        # Cushion $0.50 (> $0.35 SOL cushion threshold) with bid 0.75 -> safe
        res_sol_safe = evaluate_exit_discipline(
            trade=sol_trade,
            current_bid=0.75,
            spot_price=180.50,
            strike_price=180.00,
            seconds_left=60,
        )
        self.assertFalse(res_sol_safe["should_close"])

        # Cushion $0.20 (< $0.35 SOL cushion threshold) with bid 0.40 -> salvage
        res_sol_danger = evaluate_exit_discipline(
            trade=sol_trade,
            current_bid=0.40,
            spot_price=180.20,
            strike_price=180.00,
            seconds_left=60,
        )
        self.assertTrue(res_sol_danger["should_close"])
        self.assertIn("PRE_SETTLEMENT_SALVAGE_GUARD", res_sol_danger["reason"])
        self.assertIn("SOL", res_sol_danger["reason"])

        # Sub-test 2B: Structural disaster invalidation at T-300s
        # Deficit $0.50 (< $0.75 disaster) -> safe
        res_sol_mid_safe = evaluate_exit_discipline(
            trade=sol_trade,
            current_bid=0.30,
            spot_price=179.50,
            strike_price=180.00,
            seconds_left=300,
        )
        self.assertFalse(res_sol_mid_safe["should_close"])

        # Deficit $0.85 (> $0.75 disaster) -> invalidation
        res_sol_mid_inv = evaluate_exit_discipline(
            trade=sol_trade,
            current_bid=0.30,
            spot_price=179.15,
            strike_price=180.00,
            seconds_left=300,
        )
        self.assertTrue(res_sol_mid_inv["should_close"])
        self.assertIn("STRUCTURAL_SPOT_INVALIDATION", res_sol_mid_inv["reason"])
        self.assertIn("SOL", res_sol_mid_inv["reason"])

        # Sub-test 2C: evaluate_ai_dynamic_exits for SOL
        # Deficit $0.70 at T-200s (> $0.65 AI disaster stop) -> invalidation
        res_ai_sol = evaluate_ai_dynamic_exits(
            trade=sol_trade,
            current_bid=0.30,
            current_ask=0.35,
            spot_price=179.30,
            strike_price=180.00,
            seconds_left=200,
        )
        self.assertTrue(res_ai_sol["should_close"])
        self.assertIn("AI_STRUCTURAL_SPOT_STOP", res_ai_sol["reason"])
        self.assertIn("SOL", res_ai_sol["reason"])

    def test_custom_caller_thresholds_never_shadowed(self):
        """
        Adversarial scenario: Callers specify explicit custom cushion_threshold
        or disaster_threshold (or pass 0.0). These must NEVER be shadowed by defaults.
        """
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline, evaluate_ai_dynamic_exits

        btc_trade = {
            "id": "trade_btc_custom",
            "side": "YES",
            "direction": "ABOVE",
            "entry_price": 0.50,
            "ticker": "KXBTCD-26MAR14-T68000",
            "count": 1,
        }

        # Sub-test 3A: Explicit custom tight cushion = $10.00 on BTC (default is $35.00)
        # Spot cushion is $15.00 at T-60s with bid 0.75.
        # Default BTC ($35.00) would trigger salvage ($15 < $35).
        # Caller specified cushion_threshold=10.00 -> $15 > $10 -> must NOT close!
        res_custom_cushion = evaluate_exit_discipline(
            trade=btc_trade,
            current_bid=0.75,
            spot_price=68015.0,
            strike_price=68000.0,
            seconds_left=60,
            asset="BTC",
            cushion_threshold=10.00,
        )
        self.assertFalse(
            res_custom_cushion["should_close"],
            "Caller's cushion_threshold=10.00 was shadowed by default $35.00!"
        )

        # Sub-test 3B: Explicit custom wide disaster = $200.00 on BTC (default is $75.00)
        # Spot deficit is $90.00 at T-300s.
        # Default BTC ($75.00) would trigger invalidation ($90 > $75).
        # Caller specified disaster_threshold=200.00 -> $90 < $200 -> must NOT close!
        res_custom_disaster = evaluate_exit_discipline(
            trade=btc_trade,
            current_bid=0.30,
            spot_price=67910.0,
            strike_price=68000.0,
            seconds_left=300,
            asset="BTC",
            disaster_threshold=200.00,
        )
        self.assertFalse(
            res_custom_disaster["should_close"],
            "Caller's disaster_threshold=200.00 was shadowed by default $75.00!"
        )

        # Sub-test 3C: Zero cushion threshold (0.0) must NOT fall back to default
        # Cushion is $0.50. Under 0.0 threshold, $0.50 >= 0.0 -> safe.
        res_zero = evaluate_exit_discipline(
            trade=btc_trade,
            current_bid=0.75,
            spot_price=68000.50,
            strike_price=68000.0,
            seconds_left=60,
            cushion_threshold=0.0,
        )
        self.assertFalse(
            res_zero["should_close"],
            "Explicit cushion_threshold=0.0 must not be treated as falsy and fall back to default"
        )

        # Sub-test 3D: evaluate_ai_dynamic_exits with custom thresholds
        res_ai_custom = evaluate_ai_dynamic_exits(
            trade=btc_trade,
            current_bid=0.30,
            current_ask=0.35,
            spot_price=67920.0,
            strike_price=68000.0,
            seconds_left=200,
            cushion_threshold=15.0,
            disaster_threshold=120.0,  # Deficit is $80.0, which is < $120.0 custom stop
        )
        self.assertFalse(res_ai_custom["should_close"])

    def test_scalp_lock_free_roll_invariants(self):
        """
        Adversarial scenario: SCALP_LOCK_FREE_ROLL invariants:
        - When bid >= 0.80 and contract count > 1 (and not already scalp_locked):
          MUST close half position to lock risk-free roll (should_close=True, is_scalp_lock=True).
        - When contract count == 1: MUST NOT close (should_close=False, HIGH_CONVICTION_HOLD_TO_SETTLEMENT).
        - When already scalp_locked: MUST NOT re-trigger (should_close=False, HIGH_CONVICTION_HOLD_TO_SETTLEMENT).
        - When bid < 0.80: MUST NOT trigger scalp lock.
        - Handle string count, float count, and missing count safely.
        """
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline

        # Case 1: Multi-contract runner (count=4), bid=0.85 -> SCALP_LOCK_FREE_ROLL
        trade_multi = {
            "id": "trade_multi_1",
            "side": "YES",
            "direction": "ABOVE",
            "entry_price": 0.45,
            "count": 4,
            "ticker": "KXBTCD-TEST",
        }
        res_lock = evaluate_exit_discipline(
            trade=trade_multi,
            current_bid=0.85,
            spot_price=68200.0,
            strike_price=68000.0,
            seconds_left=300,
        )
        self.assertTrue(res_lock["should_close"])
        self.assertTrue(res_lock.get("is_scalp_lock"))
        self.assertEqual(res_lock["reason"], "SCALP_LOCK_FREE_ROLL")
        self.assertEqual(res_lock["exit_price"], 0.85)

        # Case 2: Single contract (count=1), bid=0.85 -> HIGH_CONVICTION_HOLD_TO_SETTLEMENT
        trade_single = {
            "id": "trade_single_1",
            "side": "YES",
            "direction": "ABOVE",
            "entry_price": 0.45,
            "count": 1,
            "ticker": "KXBTCD-TEST",
        }
        res_single = evaluate_exit_discipline(
            trade=trade_single,
            current_bid=0.85,
            spot_price=68200.0,
            strike_price=68000.0,
            seconds_left=300,
        )
        self.assertFalse(res_single["should_close"])
        self.assertEqual(res_single["reason"], "HIGH_CONVICTION_HOLD_TO_SETTLEMENT")

        # Case 3: Missing count (defaults to 1) -> HIGH_CONVICTION_HOLD_TO_SETTLEMENT
        trade_no_count = {
            "id": "trade_no_count",
            "side": "YES",
            "entry_price": 0.45,
            "ticker": "KXBTCD-TEST",
        }
        res_no_count = evaluate_exit_discipline(
            trade=trade_no_count,
            current_bid=0.85,
            spot_price=68200.0,
            strike_price=68000.0,
            seconds_left=300,
        )
        self.assertFalse(res_no_count["should_close"])
        self.assertEqual(res_no_count["reason"], "HIGH_CONVICTION_HOLD_TO_SETTLEMENT")

        # Case 4: Multi-contract already locked (scalp_locked=True) -> HIGH_CONVICTION_HOLD_TO_SETTLEMENT
        trade_already_locked = {
            "id": "trade_locked",
            "side": "YES",
            "count": 3,
            "scalp_locked": True,
            "ticker": "KXBTCD-TEST",
        }
        res_already_locked = evaluate_exit_discipline(
            trade=trade_already_locked,
            current_bid=0.88,
            spot_price=68200.0,
            strike_price=68000.0,
            seconds_left=300,
        )
        self.assertFalse(res_already_locked["should_close"])
        self.assertEqual(res_already_locked["reason"], "HIGH_CONVICTION_HOLD_TO_SETTLEMENT")

        # Case 5: Bid at 0.79 (below 0.80 floor) -> Does not enter scalp lock
        res_sub_80 = evaluate_exit_discipline(
            trade=trade_multi,
            current_bid=0.79,
            spot_price=68200.0,
            strike_price=68000.0,
            seconds_left=300,
        )
        self.assertNotEqual(res_sub_80.get("reason"), "SCALP_LOCK_FREE_ROLL")

        # Case 6: String count representation ("5") and float ("2.5")
        trade_str_count = dict(trade_multi, count="5")
        res_str = evaluate_exit_discipline(trade_str_count, 0.82, 68200, 68000, 300)
        self.assertTrue(res_str["should_close"])
        self.assertEqual(res_str["reason"], "SCALP_LOCK_FREE_ROLL")

    def test_multi_asset_ticker_parsing_hierarchy(self):
        """
        Adversarial scenario: Verify resolution precedence:
        1. Explicit asset parameter
        2. 'ETH' in raw_ticker
        3. 'SOL' in raw_ticker
        4. 'DOGE' / 'XDG' in raw_ticker
        5. 'BTC' / 'XBT' in raw_ticker
        6. trade['asset'] field
        7. Default 'BTC'
        """
        from backend.btc.auto_executor.remediations import evaluate_exit_discipline

        # 1. Explicit asset overrides ticker
        trade_eth_ticker = {"ticker": "KXETHD-TEST", "entry_price": 0.50}
        # If asset='BTC', cushion is $35. Spot cushion $10 -> triggers salvage (< $35)
        res1 = evaluate_exit_discipline(trade_eth_ticker, 0.75, 68010, 68000, 60, asset="BTC")
        self.assertTrue(res1["should_close"])
        self.assertIn("BTC", res1["reason"])

        # 2. market_ticker and symbol fallbacks work
        trade_market_ticker = {"market_ticker": "KXSOL-15M", "entry_price": 0.50}
        res2 = evaluate_exit_discipline(trade_market_ticker, 0.40, 150.20, 150.00, 60)
        self.assertTrue(res2["should_close"])
        self.assertIn("SOL", res2["reason"])

        trade_symbol = {"symbol": "ETHUSD", "entry_price": 0.50}
        res3 = evaluate_exit_discipline(trade_symbol, 0.40, 3002.0, 3000.0, 60)
        self.assertTrue(res3["should_close"])
        self.assertIn("ETH", res3["reason"])


# ===========================================================================
# Section 2: Spot Streamer to Latency Sniper Wiring & High-Throughput Burst
# ===========================================================================

class TestAdversarialSpotStreamerLatencySniper(unittest.TestCase):
    """
    Adversarially tests spot streamer to latency sniper wiring under:
    - High-throughput tick bursts (10,000+ ticks/sec)
    - Sniper exceptions (RuntimeError, ValueError, custom errors)
    - Uninitialized / missing sniper modules
    - Concurrent multi-threaded WebSocket & REST tick streams
    """

    def setUp(self):
        from backend.engine.latency_arbitrage import _spot_ticks, _tick_lock
        with _tick_lock:
            _spot_ticks.clear()

    def test_high_throughput_tick_burst(self):
        """
        Empirically stress-tests spot streamer forwarding 10,000 ticks in a tight burst.
        Must satisfy:
        1. Throughput >= 10,000 ticks/sec (takes < 1.0s).
        2. Latency sniper bounded deque maxlen=120 prevents memory explosion.
        3. Latest tick price is strictly preserved.
        """
        from backend.btc.spot_streamer import record_incoming_spot_tick, get_live_spot_price
        from backend.engine.latency_arbitrage import _spot_ticks, _tick_lock, MAX_TICKS

        total_ticks = 10_000
        start_price = 90_000.0

        # 1. Direct LatencyArbitrageSniper throughput (simulating 10,000 ticks burst)
        from backend.engine.latency_arbitrage import LatencyArbitrageSniper
        t_direct_start = time.perf_counter()
        for i in range(total_ticks):
            LatencyArbitrageSniper.record_spot_tick("BTC", start_price + i * 0.1, 1.0)
        direct_elapsed = time.perf_counter() - t_direct_start
        direct_rate = total_ticks / max(direct_elapsed, 0.0001)
        self.assertGreaterEqual(
            direct_rate,
            10_000.0,
            f"LatencyArbitrageSniper direct throughput was {direct_rate:.1f} ticks/sec, expected >= 10,000/sec"
        )

        # 2. Full end-to-end ingestion pipeline throughput (record_incoming_spot_tick)
        t_start = time.perf_counter()
        for i in range(total_ticks):
            record_incoming_spot_tick(
                asset="BTC",
                price=start_price + i * 0.1,
                source="burst_test",
                volume=1.0 + (i % 5)
            )
        elapsed = time.perf_counter() - t_start

        # Full pipeline involves 3 module dispatches and lock acquisitions
        rate = total_ticks / max(elapsed, 0.0001)
        self.assertGreaterEqual(rate, 2_000.0, f"Full pipeline burst rate was {rate:.1f} ticks/sec, expected >= 2,000/sec")

        # 2. Deque bounded memory assertion
        with _tick_lock:
            btc_ticks = _spot_ticks.get("BTC")
            self.assertIsNotNone(btc_ticks)
            self.assertEqual(len(btc_ticks), MAX_TICKS, f"Deque must be bounded to MAX_TICKS ({MAX_TICKS})")
            last_recorded = btc_ticks[-1]

        # 3. Cache integrity assertion
        final_expected_price = start_price + (total_ticks - 1) * 0.1
        self.assertAlmostEqual(last_recorded[1], final_expected_price, places=2)
        self.assertAlmostEqual(get_live_spot_price("BTC"), final_expected_price, places=2)

    def test_sniper_exception_isolation_and_resilience(self):
        """
        Adversarial scenario: LatencyArbitrageSniper raises unexpected fatal exceptions.
        Spot streamer MUST:
        1. NOT crash the ingestion pipeline.
        2. NOT corrupt or fail to update the spot cache.
        3. Continue processing subsequent ticks normally after sniper recovers or fails.
        """
        from backend.btc.spot_streamer import record_incoming_spot_tick, get_live_spot_price, get_live_spot_tick

        class FatalSniperException(Exception):
            pass

        # Case A: Sniper throws FatalSniperException
        with patch(
            "backend.engine.latency_arbitrage.LatencyArbitrageSniper.record_spot_tick",
            side_effect=FatalSniperException("Catastrophic latency sniper memory fault")
        ):
            # Should not raise exception
            try:
                record_incoming_spot_tick("ETH", 3500.0, source="ws_fault_test")
            except Exception as e:
                self.fail(f"Spot streamer crashed on sniper exception: {e}")

        # Verify spot cache WAS updated despite sniper failure
        eth_tick = get_live_spot_tick("ETH")
        self.assertIsNotNone(eth_tick)
        self.assertEqual(eth_tick["price"], 3500.0)
        self.assertEqual(get_live_spot_price("ETH"), 3500.0)

        # Case B: Sniper throws ValueError and ZeroDivisionError
        for exc in [ValueError("Corrupt tick payload"), ZeroDivisionError("Velocity division by zero")]:
            with patch("backend.engine.latency_arbitrage.LatencyArbitrageSniper.record_spot_tick", side_effect=exc):
                record_incoming_spot_tick("SOL", 195.50, source="resilience_test")
                self.assertEqual(get_live_spot_price("SOL"), 195.50)

        # Case C: Subsequent ticks after exception resolve cleanly without dropped ticks
        record_incoming_spot_tick("ETH", 3515.0, source="ws_recovered")
        self.assertEqual(get_live_spot_price("ETH"), 3515.0)

    def test_sniper_uninitialized_or_import_failure(self):
        """
        Adversarial scenario: LatencyArbitrageSniper module fails to import or is uninitialized.
        Must degrade gracefully without throwing.
        """
        from backend.btc.spot_streamer import record_incoming_spot_tick, get_live_spot_price

        with patch.dict("sys.modules", {"backend.engine.latency_arbitrage": None}):
            try:
                record_incoming_spot_tick("BTC", 93000.0, source="import_fail_test")
            except Exception as exc:
                self.fail(f"record_incoming_spot_tick must gracefully handle missing sniper module: {exc}")

        self.assertEqual(get_live_spot_price("BTC"), 93000.0)

    def test_concurrent_multi_threaded_tick_streams(self):
        """
        Adversarial scenario: High-concurrency multi-threaded ingestion.
        Simulates 8 concurrent threads hammering record_incoming_spot_tick:
        - 2 Kraken WS worker threads (BTC, ETH)
        - 2 Coinbase WS worker threads (BTC, ETH)
        - 2 REST fallback polling threads (SOL, DOGE)
        - 2 Arbitrage evaluation threads querying concurrently
        Total: 8,000 concurrent ticks across threads.
        Must verify thread safety, zero deadlocks, and valid final states.
        """
        from backend.btc.spot_streamer import record_incoming_spot_tick, get_live_spot_tick, get_live_spot_price
        from backend.engine.latency_arbitrage import LatencyArbitrageSniper, _spot_ticks, _tick_lock

        errors = []
        ticks_per_thread = 1_000

        def ws_worker(asset, base_price, source_name):
            try:
                for j in range(ticks_per_thread):
                    price = base_price + (j * 0.05)
                    record_incoming_spot_tick(asset, price, source=source_name, volume=2.0)
            except Exception as ex:
                errors.append(ex)

        def eval_worker(asset):
            try:
                for _ in range(ticks_per_thread):
                    _ = get_live_spot_tick(asset)
                    _ = get_live_spot_price(asset)
                    _ = LatencyArbitrageSniper.evaluate_arbitrage_opportunity(
                        asset,
                        {"target_price": 50000.0, "yes_ask": 0.55, "no_ask": 0.55}
                    )
            except Exception as ex:
                errors.append(ex)

        threads = [
            threading.Thread(target=ws_worker, args=("BTC", 90000.0, "kraken_ws_btc")),
            threading.Thread(target=ws_worker, args=("ETH", 3000.0, "kraken_ws_eth")),
            threading.Thread(target=ws_worker, args=("BTC", 90005.0, "coinbase_ws_btc")),
            threading.Thread(target=ws_worker, args=("ETH", 3005.0, "coinbase_ws_eth")),
            threading.Thread(target=ws_worker, args=("SOL", 180.0, "rest_fallback_sol")),
            threading.Thread(target=ws_worker, args=("DOGE", 0.15, "rest_fallback_doge")),
            threading.Thread(target=eval_worker, args=("BTC",)),
            threading.Thread(target=eval_worker, args=("ETH",)),
        ]

        t0 = time.perf_counter()
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)
            self.assertFalse(t.is_alive(), "Worker thread deadlocked or timed out!")
        elapsed = time.perf_counter() - t0

        self.assertEqual(len(errors), 0, f"Thread errors encountered: {errors}")

        # Check all assets have fresh live ticks
        for asset in ["BTC", "ETH", "SOL", "DOGE"]:
            tick = get_live_spot_tick(asset)
            self.assertIsNotNone(tick, f"Missing live spot tick for {asset}")
            self.assertGreater(tick["price"], 0)
            self.assertLess(time.time() - tick["timestamp"], 2.0)

        # Check LatencyArbitrageSniper deque states
        with _tick_lock:
            for asset in ["BTC", "ETH", "SOL", "DOGE"]:
                self.assertIn(asset, _spot_ticks)
                self.assertGreater(len(_spot_ticks[asset]), 0)

    def test_latency_sniper_velocity_and_opportunity_detection(self):
        """
        Adversarial scenario: Feed rapid directional ticks and verify that
        LatencyArbitrageSniper detects lead-lag arbitrage opportunities correctly.
        """
        from backend.btc.spot_streamer import record_incoming_spot_tick
        from backend.engine.latency_arbitrage import LatencyArbitrageSniper

        # 1. BTC Bullish Surge through strike $90,000 at > $8/sec
        strike = 90_000.0
        now = time.time()
        for idx in range(5):
            # Price starts at 89,980 and surges to 90,050 over 1 second
            p = 89980.0 + idx * 17.5  # 89980 -> 90050
            record_incoming_spot_tick("BTC", p, source="surge_ws", volume=5.0)
            time.sleep(0.02)

        # Underpriced Kalshi market: spot surged to 90,050 (> 90,000 strike) but Kalshi YES ask is still 0.52!
        kalshi_market_lag = {
            "target_price": strike,
            "yes_ask": 0.52,
            "no_ask": 0.55,
            "yes_bid": 0.48,
            "no_bid": 0.50,
        }

        arb_res = LatencyArbitrageSniper.evaluate_arbitrage_opportunity("BTC", kalshi_market_lag)
        self.assertTrue(arb_res["is_arbitrage_active"], f"Should detect active arbitrage: {arb_res}")
        self.assertEqual(arb_res["side"], "YES")
        self.assertEqual(arb_res["action"], "BID YES (LATENCY ARBITRAGE)")
        self.assertGreater(arb_res["projected_edge_cents"], 20.0)

        # 2. Bearish Plunge through strike $90,000
        for idx in range(5):
            p = 90020.0 - idx * 25.0  # 90020 -> 89920
            record_incoming_spot_tick("BTC", p, source="plunge_ws", volume=5.0)
            time.sleep(0.02)

        kalshi_market_bearish_lag = {
            "target_price": strike,
            "yes_ask": 0.55,
            "no_ask": 0.50,  # Lagging NO ask at 50c
            "yes_bid": 0.45,
            "no_bid": 0.45,
        }
        arb_bear = LatencyArbitrageSniper.evaluate_arbitrage_opportunity("BTC", kalshi_market_bearish_lag)
        self.assertTrue(arb_bear["is_arbitrage_active"])
        self.assertEqual(arb_bear["side"], "NO")
        self.assertEqual(arb_bear["action"], "BID NO (LATENCY ARBITRAGE)")


if __name__ == "__main__":
    unittest.main()
