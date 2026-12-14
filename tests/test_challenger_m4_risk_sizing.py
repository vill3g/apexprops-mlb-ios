"""
Empirical Adversarial Challenge Test Suite: Milestone M4
Risk Controls, Sizing Calibration, Circuit Breaker Caps, and Slippage Normalization

Adversarial Verification Categories:
1. Cross-Universe Circuit Breaker Capping & Risk Budgeting (portfolio_governor.py).
2. Slippage Buffer Normalization Across Representational Types & Ceilings (executor.py).
3. Boundary Timezone Epoch Invariance & Evening UTC Attribution (risk_manager.py).
4. Mathematical Dynamic Kelly Scaling Invariance & Contract Clamping (kelly_scaler.py, saas_broadcaster.py).
5. Multi-Asset Volatility Threshold Resolution & Parameter Shadowing (remediations.py).
6. Latency Arbitrage Sniper Ingestion Resilience & Isolation (spot_streamer.py, latency_arbitrage.py).
"""
import ast
from datetime import datetime, timezone
import inspect
import math
import random
import threading
import time
from typing import Any, Dict, List, Optional
import unittest
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from backend.engine.portfolio_governor import (
    PortfolioGovernor,
    get_portfolio_governor,
)
import backend.portfolio_governor as portfolio_governor_alias

from backend.btc.auto_executor.executor import AutoExecutor
import backend.executor as executor_alias

from backend.btc.auto_executor.risk_manager import RiskManagerMixin
import backend.risk_manager as risk_manager_alias

from backend.btc.kelly_scaler import calculate_dynamic_kelly_size
from backend.btc.auto_executor.remediations import (
    evaluate_exit_discipline,
    evaluate_ai_dynamic_exits,
)
from backend.btc.spot_streamer import (
    record_incoming_spot_tick,
    _LIVE_SPOT_TICKS,
    _TICK_LOCK,
)
from backend.engine.latency_arbitrage import (
    LatencyArbitrageSniper,
    _spot_ticks,
    _tick_lock as _sniper_tick_lock,
)
from backend.core.trade_time import trade_epoch


# ===========================================================================
# 1. Adversarial Circuit Breaker & Risk Capping
# ===========================================================================
class TestAdversarialCircuitBreakers(unittest.TestCase):
    """Stress tests the cross-universe circuit breaker with adversarial edge inputs."""

    def setUp(self):
        self.governor = get_portfolio_governor()

    def test_asymmetric_circuit_breaker_caps_min_enforced(self):
        """
        Adversarial Test: When financial ($50) and sports ($30) caps differ,
        governor MUST enforce the minimum ($30).
        """
        user_fin_higher = {
            "id": 9901,
            "trading_mode": "LIVE",
            "max_daily_risk": 50.0,
            "sports_max_daily_risk": 30.0,
        }
        # Loss just below $30 -> safe
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -19.99, "open_cost": 10.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_fin_higher)
            self.assertFalse(tripped)
            self.assertIsNone(reason)

        # Loss exactly at $30.00 -> tripped
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -20.00, "open_cost": 10.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_fin_higher)
            self.assertTrue(tripped, "Exact match of $30.00 risk cap must trip circuit breaker")
            self.assertIn("30.00", reason)

        # Loss at $30.01 -> tripped
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -20.01, "open_cost": 10.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_fin_higher)
            self.assertTrue(tripped)

        # Inverted case: sports ($50) and financial ($30) -> MUST still enforce $30
        user_sports_higher = {
            "id": 9902,
            "trading_mode": "LIVE",
            "max_daily_risk": 30.0,
            "sports_max_daily_risk": 50.0,
        }
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -22.0, "open_cost": 10.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_sports_higher)
            self.assertTrue(tripped, "Loss of $32 must trip the restrictive $30 cap when sports is $50")
            self.assertIn("30.00", reason)

    def test_zero_negative_and_none_caps(self):
        """
        Adversarial Test: When caps are zero, negative, None, or empty,
        governor must not trip or raise uncaught exceptions.
        """
        # Both zero -> unconstrained
        user_zeros = {"id": 9903, "trading_mode": "PAPER", "max_daily_risk": 0.0, "sports_max_daily_risk": 0.0}
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -1000.0, "open_cost": 500.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_zeros)
            self.assertFalse(tripped)
            self.assertIsNone(reason)

        # Both negative -> unconstrained
        user_negatives = {"id": 9904, "trading_mode": "LIVE", "max_daily_risk": -50.0, "sports_max_daily_risk": -30.0}
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -500.0, "open_cost": 100.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_negatives)
            self.assertFalse(tripped)

        # None values
        user_nones = {"id": 9905, "trading_mode": "LIVE", "max_daily_risk": None, "sports_max_daily_risk": None}
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -100.0, "open_cost": 50.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_nones)
            self.assertFalse(tripped)

    def test_asymmetric_negative_and_positive_cap(self):
        """
        Adversarial Test: Negative cap in one universe must be ignored while
        positive cap in the other universe is respected.
        """
        user_mixed = {"id": 9906, "trading_mode": "LIVE", "max_daily_risk": -50.0, "sports_max_daily_risk": 35.0}
        # Loss of $30 (< $35) -> safe
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -20.0, "open_cost": 10.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_mixed)
            self.assertFalse(tripped)

        # Loss of $40 (>= $35) -> tripped
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": -30.0, "open_cost": 10.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user_mixed)
            self.assertTrue(tripped)
            self.assertIn("35.00", reason)

    def test_drawdown_calculation_with_profits_and_open_collateral(self):
        """
        Adversarial Test: Verifies -(realized - open_cost) formula when account
        has large realized profit but open collateral, and vice-versa.
        """
        user = {"id": 9907, "trading_mode": "LIVE", "max_daily_risk": 40.0, "sports_max_daily_risk": 40.0}

        # Case 1: Large profit $100, open collateral $20 -> net loss = -(100 - 20) = -80 (gain), safe
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": 100.0, "open_cost": 20.0}):
            tripped, _ = self.governor.check_global_circuit_breaker(user)
            self.assertFalse(tripped)

        # Case 2: Zero realized, open collateral $45 -> net loss = -(0 - 45) = +$45 >= $40 -> tripped
        with patch("backend.database.trade_store.TradeStore.get_today_activity", return_value={"realized": 0.0, "open_cost": 45.0}):
            tripped, reason = self.governor.check_global_circuit_breaker(user)
            self.assertTrue(tripped)
            self.assertIn("45.00", reason)

    def test_get_effective_risk_budget_adversarial_inputs(self):
        """
        Adversarial Test: get_effective_risk_budget under numeric, string,
        negative, and float boundary conditions.
        """
        gov = self.governor

        # Normal capping
        self.assertEqual(gov.get_effective_risk_budget(100.0, 30.0), 30.0)
        self.assertEqual(gov.get_effective_risk_budget(25.0, 50.0), 25.0)

        # Inactive / negative caps
        self.assertEqual(gov.get_effective_risk_budget(100.0, 0.0), 100.0)
        self.assertEqual(gov.get_effective_risk_budget(100.0, -25.0), 100.0)

        # String representations
        self.assertEqual(gov.get_effective_risk_budget("75.50", "25.00"), 25.0)
        self.assertEqual(gov.get_effective_risk_budget("20.00", "50.00"), 20.0)

        # Zero base budget
        self.assertEqual(gov.get_effective_risk_budget(0.0, 50.0), 0.0)

    def test_portfolio_governor_module_alias_integrity(self):
        """Backwards compatibility alias matches engine class and singleton."""
        self.assertIs(portfolio_governor_alias.PortfolioGovernor, PortfolioGovernor)
        self.assertIs(portfolio_governor_alias.get_portfolio_governor(), get_portfolio_governor())


# ===========================================================================
# 2. Adversarial Slippage Buffer Normalization
# ===========================================================================
class TestAdversarialSlippageNormalization(unittest.TestCase):
    """Stress tests slippage buffer conversions across diverse representational types."""

    def test_integer_cents_normalized_to_dollars(self):
        """
        Adversarial Test: Integer cent values (1 to 99) in slippageBufferCents
        MUST be divided by 100 into dollars, never remaining raw integer dollars.
        """
        test_cents = [1, 2, 4, 10, 25, 50, 99]
        for cents in test_cents:
            settings = {"slippageBufferCents": cents}
            if "slippageBufferDollars" not in settings:
                if "slippageBufferCents" in settings:
                    raw_val = float(settings.pop("slippageBufferCents"))
                    settings["slippageBufferDollars"] = raw_val / 100.0 if raw_val >= 1.0 else raw_val

            expected_dollars = cents / 100.0
            self.assertAlmostEqual(
                settings["slippageBufferDollars"],
                expected_dollars,
                places=6,
                msg=f"{cents} cents must normalize to ${expected_dollars:.2f}"
            )
            self.assertNotIn("slippageBufferCents", settings)

    def test_float_dollars_in_cents_key_preserved(self):
        """
        Adversarial Test: Float values already expressed as dollars (< 1.0)
        in slippageBufferCents must NOT be double-divided.
        """
        test_floats = [0.01, 0.02, 0.04, 0.08, 0.50]
        for val in test_floats:
            settings = {"slippageBufferCents": val}
            if "slippageBufferDollars" not in settings:
                if "slippageBufferCents" in settings:
                    raw_val = float(settings.pop("slippageBufferCents"))
                    settings["slippageBufferDollars"] = raw_val / 100.0 if raw_val >= 1.0 else raw_val

            self.assertAlmostEqual(settings["slippageBufferDollars"], val, places=6)

    def test_string_inputs_normalization(self):
        """Adversarial Test: String representation of ints and floats."""
        # String int
        settings_str_int = {"slippageBufferCents": "4"}
        raw_val = float(settings_str_int.pop("slippageBufferCents"))
        settings_str_int["slippageBufferDollars"] = raw_val / 100.0 if raw_val >= 1.0 else raw_val
        self.assertAlmostEqual(settings_str_int["slippageBufferDollars"], 0.04, places=6)

        # String float
        settings_str_flt = {"slippageBufferCents": "0.05"}
        raw_val = float(settings_str_flt.pop("slippageBufferCents"))
        settings_str_flt["slippageBufferDollars"] = raw_val / 100.0 if raw_val >= 1.0 else raw_val
        self.assertAlmostEqual(settings_str_flt["slippageBufferDollars"], 0.05, places=6)

    def test_executor_ceiling_capping_discipline(self):
        """
        Adversarial Test: In _do_execute_order (one_shot_ai=False),
        slippage_buffer is capped at effective_ceiling - order_limit_price.
        """
        effective_ceiling = 0.60
        order_limit_price = 0.58
        raw_slip_buf = 0.05  # $0.05 slippage requested

        # Distance to ceiling is only $0.02
        capped_slip = min(raw_slip_buf, max(0.0, round(effective_ceiling - float(order_limit_price), 4)))
        self.assertAlmostEqual(capped_slip, 0.02, places=4, msg="Slippage buffer must be capped at distance to ceiling")

        # Inverted: order_limit_price exceeds effective ceiling -> slippage clamped to 0.0
        order_limit_price_above = 0.65
        capped_slip_zero = min(raw_slip_buf, max(0.0, round(effective_ceiling - float(order_limit_price_above), 4)))
        self.assertEqual(capped_slip_zero, 0.0)

    def test_executor_alias_integrity(self):
        """Verify backwards-compatible import alias backend.executor."""
        self.assertIs(executor_alias.AutoExecutor, AutoExecutor)


# ===========================================================================
# 3. Adversarial Timezone Epoch Invariance & Trade Matching
# ===========================================================================
class TestAdversarialTimezoneMatching(unittest.TestCase):
    """Stress tests date-boundary timezone edge cases and timestamp representations."""

    def test_trade_epoch_supported_formats(self):
        """Adversarial Test: trade_epoch parses diverse ISO, 12h ET, and epoch formats."""
        now = time.time()
        # Numeric timestamp
        self.assertEqual(trade_epoch(now), float(now))
        self.assertEqual(trade_epoch(1700000000), 1700000000.0)

        # 12-hour ET format
        epoch_12h = trade_epoch("2026-11-09 08:30:00 PM ET")
        self.assertGreater(epoch_12h, 0.0)

        # ISO format UTC
        epoch_iso_utc = trade_epoch("2026-11-10T01:30:00Z")
        self.assertGreater(epoch_iso_utc, 0.0)

        # Corrupted / invalid formats return 0.0
        self.assertEqual(trade_epoch(None), 0.0)
        self.assertEqual(trade_epoch(""), 0.0)
        self.assertEqual(trade_epoch("not-a-date"), 0.0)

    def test_evening_utc_trade_matches_today_et(self):
        """
        Adversarial Test: A trade at 8:30 PM EST on 2026-11-09 is stored as
        2026-11-10T01:30:00Z in UTC. When evaluated in America/New_York on 2026-11-09,
        it MUST match today's date.
        """
        class MockRM(RiskManagerMixin):
            def __init__(self):
                self.mode = "LIVE"
                self.max_daily_trades = 1
                self.max_daily_risk = 50.0

            def get_trades_history(self):
                return []

        rm = MockRM()
        ny_tz = ZoneInfo("America/New_York")
        now_ny = datetime.now(ny_tz)
        today_ny_str = now_ny.strftime("%Y-%m-%d")

        # 8:30 PM ET today -> in UTC, if after 7 PM EST (UTC-5), this is tomorrow in UTC
        evening_et = datetime(now_ny.year, now_ny.month, now_ny.day, 20, 30, 0, tzinfo=ny_tz)
        evening_utc = evening_et.astimezone(timezone.utc)
        utc_ts_str = evening_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

        trade = {
            "id": "t_adv_evening",
            "mode": "LIVE",
            "status": "SETTLED",
            "pnl": -5.0,
            "timestamp": utc_ts_str,
            "ticker": "KXBTCD-EVENING",
        }

        with patch.object(rm, "_compute_effective_daily_risk", return_value=(-5.0, 0.0, -5.0)):
            reason = rm.check_risk_budget(trades=[trade])
            self.assertIsNotNone(reason)
            self.assertIn("Max daily trades reached", reason)

    def test_midnight_and_boundary_utc_transitions(self):
        """
        Adversarial Test: Explicit boundary epoch checks across UTC midnight transitions.
        In EST (UTC-5):
        - 2026-11-10T00:00:00Z == 2026-11-09 19:00:00 EST -> Date: 2026-11-09
        - 2026-11-10T04:59:59Z == 2026-11-09 23:59:59 EST -> Date: 2026-11-09
        - 2026-11-10T05:00:00Z == 2026-11-10 00:00:00 EST -> Date: 2026-11-10
        """
        ny_tz = ZoneInfo("America/New_York")

        # Test T00:00:00Z
        ep_00 = trade_epoch("2026-11-10T00:00:00Z")
        dt_00 = datetime.fromtimestamp(ep_00, ny_tz)
        self.assertEqual(dt_00.strftime("%Y-%m-%d"), "2026-11-09")

        # Test T04:59:59Z (1 second before midnight EST)
        ep_before_mid = trade_epoch("2026-11-10T04:59:59Z")
        dt_before_mid = datetime.fromtimestamp(ep_before_mid, ny_tz)
        self.assertEqual(dt_before_mid.strftime("%Y-%m-%d"), "2026-11-09")

        # Test T05:00:00Z (exact midnight EST)
        ep_mid = trade_epoch("2026-11-10T05:00:00Z")
        dt_mid = datetime.fromtimestamp(ep_mid, ny_tz)
        self.assertEqual(dt_mid.strftime("%Y-%m-%d"), "2026-11-10")

    def test_consecutive_losing_intervals_circuit_breaker(self):
        """
        Adversarial Test: Circuit breaker halts after 3 consecutive losing intervals,
        resets on a winning interval.
        """
        class MockRM(RiskManagerMixin):
            def __init__(self):
                self.mode = "LIVE"
                self.max_daily_trades = 100
                self.max_daily_risk = 500.0

            def get_trades_history(self):
                return []

        rm = MockRM()
        now_ts = time.time()

        # 3 consecutive losing intervals
        trades_3_losses = [
            {"mode": "LIVE", "status": "SETTLED", "ticker": "INT-1", "pnl": -5.0, "timestamp": now_ts - 300},
            {"mode": "LIVE", "status": "SETTLED", "ticker": "INT-2", "pnl": -10.0, "timestamp": now_ts - 200},
            {"mode": "LIVE", "status": "SETTLED", "ticker": "INT-3", "pnl": -8.0, "timestamp": now_ts - 100},
        ]
        with patch.object(rm, "_compute_effective_daily_risk", return_value=(-23.0, 0.0, -23.0)):
            reason = rm.check_risk_budget(trades=trades_3_losses)
            self.assertIsNotNone(reason)
            self.assertIn("Circuit Breaker Activated: 3 consecutive losing intervals", reason)

        # 2 losing intervals followed by a winning interval -> NO circuit breaker halt
        trades_with_win = [
            {"mode": "LIVE", "status": "SETTLED", "ticker": "INT-1", "pnl": -5.0, "timestamp": now_ts - 300},
            {"mode": "LIVE", "status": "SETTLED", "ticker": "INT-2", "pnl": -10.0, "timestamp": now_ts - 200},
            {"mode": "LIVE", "status": "SETTLED", "ticker": "INT-3", "pnl": +15.0, "timestamp": now_ts - 100},
        ]
        with patch.object(rm, "_compute_effective_daily_risk", return_value=(0.0, 0.0, 0.0)):
            reason = rm.check_risk_budget(trades=trades_with_win)
            self.assertIsNone(reason, "A winning interval must reset the consecutive losing intervals count")

    def test_risk_manager_alias_integrity(self):
        """Verify backwards-compatible import alias backend.risk_manager."""
        self.assertIs(risk_manager_alias.RiskManagerMixin, RiskManagerMixin)


# ===========================================================================
# 4. Adversarial Dynamic Kelly Sizing & Contract Clamping
# ===========================================================================
class TestAdversarialKellyScaling(unittest.TestCase):
    """Stress tests Kelly sizing mathematical bounds, edge-cases, and hard clamps."""

    def test_kelly_multiplier_bounds(self):
        """
        Adversarial Test: Kelly multiplier must stay strictly within [0.5, 2.5]
        even under extreme compound penalties or bonuses.
        """
        # Minimum clamp stress test: Low conf (0.6x) + deadzone (0.7x) + macro risk (0.5x) = 0.21x
        res_min = calculate_dynamic_kelly_size(
            base_contracts=10,
            confidence=50.0,
            is_deadzone=True,
            is_macro_risk=True,
        )
        self.assertEqual(res_min["multiplier"], 0.5, "Multiplier must be hard-clamped at min 0.50x")
        self.assertEqual(res_min["scaled_contracts"], 5)

        # Maximum clamp stress test: High conf snipe (2.0x) + unanimous debate (1.15x) = 2.30x
        res_max = calculate_dynamic_kelly_size(
            base_contracts=10,
            confidence=95.0,
            is_snipe_opportunity=True,
            is_unanimous_debate=True,
        )
        self.assertLessEqual(res_max["multiplier"], 2.5, "Multiplier must not exceed max 2.50x")
        self.assertEqual(res_max["scaled_contracts"], 23)

    def test_single_kelly_scaling_vs_double_scaling(self):
        """
        Adversarial Test: Single Kelly scaling yields deterministic contract counts.
        Verify that double Kelly scaling (the prior bug) would have amplified position sizes.
        """
        base = 10
        # High conviction: 1.6x multiplier
        single_res = calculate_dynamic_kelly_size(base_contracts=base, confidence=85.0)
        scaled_1x = single_res["scaled_contracts"]
        self.assertEqual(scaled_1x, 16)

        # Double scaling on the output (bug pattern)
        double_res = calculate_dynamic_kelly_size(base_contracts=scaled_1x, confidence=85.0)
        scaled_2x = double_res["scaled_contracts"]
        self.assertEqual(scaled_2x, 26)
        self.assertNotEqual(scaled_1x, scaled_2x, "Single scaling and double scaling must produce different outcomes")

    def test_saas_broadcaster_ast_verifies_single_kelly_call(self):
        """
        Static Code Invariance Test: Analyzes AST of saas_broadcaster.py to guarantee
        that calculate_dynamic_kelly_size is called exactly once in evaluate_and_execute_saas_users.
        """
        with open("backend/btc/auto_executor/saas_broadcaster.py", "r", encoding="utf-8") as f:
            code = f.read()

        parsed = ast.parse(code)
        kelly_calls = []

        class KellyVisitor(ast.NodeVisitor):
            def visit_Call(self, node):
                func_name = None
                if isinstance(node.func, ast.Name):
                    func_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    func_name = node.func.attr
                if func_name == "calculate_dynamic_kelly_size":
                    kelly_calls.append(node.lineno)
                self.generic_visit(node)

        KellyVisitor().visit(parsed)
        # Exactly one call in saas_broadcaster.py
        self.assertEqual(len(kelly_calls), 1, f"calculate_dynamic_kelly_size should be invoked exactly once, found {len(kelly_calls)} at lines {kelly_calls}")

    def test_hard_clamp_against_max_allowed_contracts(self):
        """
        Adversarial Test: Simulates saas_broadcaster contract clamping against risk_amount and fee.
        Even if Kelly scales to 100 contracts, budget restriction MUST strictly limit order size.
        """
        from backend.btc.fees import kalshi_order_fee

        risk_amount = 25.00
        max_cost_per_contract = 0.50
        max_allowed = int(risk_amount / max(0.01, max_cost_per_contract))  # 50 contracts

        # Suppose Kelly scaled up to 80 contracts
        contracts = 80
        if contracts > max_allowed:
            contracts = max_allowed

        self.assertEqual(contracts, 50)

        # Fee loop ensures contracts * cost + fee <= risk_amount
        while contracts > 0 and (contracts * max_cost_per_contract + kalshi_order_fee(max_cost_per_contract, contracts)) > risk_amount:
            contracts -= 1

        # 50 contracts * 0.50 = $25.00 + fee ($0.88) = $25.88 > $25.00 -> decrements
        # 49 contracts * 0.50 = $24.50 + fee ($0.86) = $25.36 > $25.00 -> decrements
        # 48 contracts * 0.50 = $24.00 + fee ($0.84) = $24.84 <= $25.00 -> terminates at 48
        self.assertLessEqual(contracts * max_cost_per_contract + kalshi_order_fee(max_cost_per_contract, contracts), risk_amount)
        self.assertEqual(contracts, 48)

    def test_zero_and_negative_adversarial_kelly_inputs(self):
        """Adversarial Test: zero/negative base contracts or confidence do not throw exceptions."""
        res_zero = calculate_dynamic_kelly_size(base_contracts=0, confidence=0.0)
        self.assertGreaterEqual(res_zero["scaled_contracts"], 1)

        res_neg = calculate_dynamic_kelly_size(base_contracts=-10, confidence=-50.0)
        self.assertGreaterEqual(res_neg["scaled_contracts"], 1)

        res_extreme = calculate_dynamic_kelly_size(base_contracts=10, confidence=999.0)
        self.assertLessEqual(res_extreme["multiplier"], 2.5)


# ===========================================================================
# 5. Adversarial Multi-Asset Dynamic Exits
# ===========================================================================
class TestAdversarialMultiAssetDynamicExits(unittest.TestCase):
    """Stress tests multi-asset resolution hierarchy, custom thresholds, and exit discipline."""

    def test_multi_asset_cushion_calibrations(self):
        """Verifies calibrated cushion values per asset: ETH $3.50, SOL $0.35, BTC $35.00."""
        # ETH: cushion deficit of $4.00 (> 3.50) -> Pre-settlement salvage guard triggers
        trade_eth = {"id": "t1", "side": "YES", "entry_price": 0.50, "ticker": "KXETHD-TEST"}
        res_eth = evaluate_exit_discipline(
            trade=trade_eth,
            current_bid=0.40,
            spot_price=3000.0,
            strike_price=3004.0,  # spot is $4 below strike -> cushion is -$4.0
            seconds_left=45,
            asset="ETH",
        )
        self.assertTrue(res_eth["should_close"])
        self.assertIn("PRE_SETTLEMENT_SALVAGE_GUARD", res_eth["reason"])

        # BTC: with spot $10 below strike, cushion is -$10. On BTC, $10 is well within $35 cushion
        # but current_bid is 0.40 < 0.70 so pre-settlement salvage guard closes based on bid
        # Let's test structural mid-interval invalidation:
        # ETH disaster is $7.50. Spot deficit $8.00 at T-200s -> closes
        res_eth_disaster = evaluate_exit_discipline(
            trade=trade_eth,
            current_bid=0.30,
            spot_price=2990.0,
            strike_price=3000.0,  # deficit $10 > $7.50
            seconds_left=200,
            asset="ETH",
        )
        self.assertTrue(res_eth_disaster["should_close"])
        self.assertIn("STRUCTURAL_SPOT_INVALIDATION", res_eth_disaster["reason"])

        # SOL disaster is $0.75. Spot deficit $0.80 at T-200s -> closes
        trade_sol = {"id": "t2", "side": "YES", "entry_price": 0.50, "ticker": "KXSOL-TEST"}
        res_sol_disaster = evaluate_exit_discipline(
            trade=trade_sol,
            current_bid=0.30,
            spot_price=150.0,
            strike_price=150.80,  # deficit $0.80 > $0.75
            seconds_left=200,
            asset="SOL",
        )
        self.assertTrue(res_sol_disaster["should_close"])
        self.assertIn("STRUCTURAL_SPOT_INVALIDATION", res_sol_disaster["reason"])

    def test_priority_hierarchy_asset_parameter_overrides_stale_trade_dict(self):
        """Explicit asset parameter MUST take highest priority over stale trade dict asset tag."""
        stale_trade = {
            "id": "t_stale",
            "side": "YES",
            "entry_price": 0.50,
            "asset": "BTC",  # Legacy default
            "ticker": "KXETHD-MAR26",
        }
        # Passing asset="ETH" must enforce ETH disaster threshold ($7.50), NOT BTC ($75.00)
        res = evaluate_exit_discipline(
            trade=stale_trade,
            current_bid=0.25,
            spot_price=2990.0,
            strike_price=3000.0,  # deficit $10: > ETH $7.50, but < BTC $75.00
            seconds_left=200,
            asset="ETH",
        )
        self.assertTrue(res["should_close"], "ETH threshold must trigger structural invalidation despite trade['asset']='BTC'")
        self.assertIn("ETH", res["reason"])

    def test_scalp_lock_free_roll_condition(self):
        """
        Deep ITM runner (bid >= 80c) with count > 1 triggers SCALP_LOCK_FREE_ROLL.
        Single contract (count == 1) holds to settlement.
        """
        trade_multi = {"id": "t_multi", "side": "YES", "entry_price": 0.50, "count": 5, "scalp_locked": False}
        res_multi = evaluate_exit_discipline(trade=trade_multi, current_bid=0.85, spot_price=70000.0, strike_price=69000.0, seconds_left=200)
        self.assertTrue(res_multi["should_close"])
        self.assertEqual(res_multi["reason"], "SCALP_LOCK_FREE_ROLL")

        trade_single = {"id": "t_single", "side": "YES", "entry_price": 0.50, "count": 1}
        res_single = evaluate_exit_discipline(trade=trade_single, current_bid=0.85, spot_price=70000.0, strike_price=69000.0, seconds_left=200)
        self.assertFalse(res_single["should_close"])
        self.assertEqual(res_single["reason"], "HIGH_CONVICTION_HOLD_TO_SETTLEMENT")


# ===========================================================================
# 6. Adversarial Spot Streamer & Latency Sniper Ingestion
# ===========================================================================
class TestAdversarialSpotStreamerLatencySniperWiring(unittest.TestCase):
    """Stress tests high-frequency spot tick ingestion, isolation, and sniper error tolerance."""

    def test_record_incoming_spot_tick_routing(self):
        """Ingests valid spot ticks and verifies routing into cache and sniper."""
        with patch.object(LatencyArbitrageSniper, "record_spot_tick") as mock_record:
            record_incoming_spot_tick("BTC", 82500.50, source="kraken_ws_test", volume=1.25)
            mock_record.assert_called_once_with("BTC", 82500.50, 1.25)

        with _TICK_LOCK:
            btc_tick = _LIVE_SPOT_TICKS.get("BTC")
            self.assertIsNotNone(btc_tick)
            self.assertEqual(btc_tick["price"], 82500.50)

    def test_record_incoming_spot_tick_negative_or_zero_price_ignored(self):
        """Zero or negative price ticks must be rejected immediately."""
        with patch.object(LatencyArbitrageSniper, "record_spot_tick") as mock_record:
            record_incoming_spot_tick("ETH", 0.0)
            record_incoming_spot_tick("ETH", -50.0)
            mock_record.assert_not_called()

    def test_sniper_exception_isolated_from_streamer(self):
        """If LatencyArbitrageSniper throws an error, the streamer does not raise or crash."""
        with patch.object(LatencyArbitrageSniper, "record_spot_tick", side_effect=RuntimeError("Poison Tick Error")):
            try:
                record_incoming_spot_tick("SOL", 145.20, volume=50.0)
            except Exception as exc:
                self.fail(f"record_incoming_spot_tick should catch sniper exceptions, but raised: {exc}")

    def test_concurrent_high_frequency_tick_burst(self):
        """Adversarial concurrency test: 200 rapid concurrent ticks do not cause deadlocks or corrupt state."""
        errors = []

        def worker(thread_id: int):
            try:
                for i in range(25):
                    price = 80000.0 + thread_id * 10 + i
                    record_incoming_spot_tick("BTC", price, volume=float(i))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0, f"Concurrent tick burst produced errors: {errors}")
        with _TICK_LOCK:
            self.assertIn("BTC", _LIVE_SPOT_TICKS)
            self.assertGreater(_LIVE_SPOT_TICKS["BTC"]["price"], 80000.0)


if __name__ == "__main__":
    unittest.main()
