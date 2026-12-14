"""
Adversarial Stress Test Suite for Milestone M3 Trade Sizing & Risk Guardrails.
Written by Challenger 1 (teamwork_preview_challenger_m3_1).
"""
import math
import concurrent.futures
import pytest

from backend.btc.auto_executor.remediations import calculate_contract_count
from backend.btc.fees import kalshi_order_fee


class TestDispatchRequiredBoundaries:
    """Explicitly tests all boundary scenarios requested in challenger dispatch."""

    def test_zero_balance_returns_zero(self):
        assert calculate_contract_count(2.0, 0.0, 0.50) == 0

    def test_negative_balance_returns_zero(self):
        assert calculate_contract_count(2.0, -10.0, 0.50) == 0
        assert calculate_contract_count(2.0, -0.01, 0.50) == 0

    def test_fee_reserve_boundary_96_cents(self):
        # Balance $1.00 with 5% reserve -> spendable = $0.95
        # Contract price $0.96 > $0.95 -> must return 0
        assert calculate_contract_count(2.0, 1.00, 0.96) == 0

    def test_fee_reserve_boundary_50_cents_balance_and_price(self):
        # Balance $0.50 with 5% reserve -> spendable = $0.475 < $0.50 -> must return 0
        assert calculate_contract_count(2.0, 0.50, 0.50) == 0

    def test_rl_dynamic_contracts_cannot_expand_budget(self):
        # $2.00 budget, $100 balance, $0.50 price -> budget allows 4 contracts.
        # RL dynamic_contracts = 50 -> must return 4
        assert calculate_contract_count(2.0, 100.0, 0.50, dynamic_contracts=50) == 4

    def test_daily_risk_budget_exhausted_returns_zero(self):
        # current_daily_risk == max_daily_risk -> must return 0
        assert calculate_contract_count(
            2.0, 100.0, 0.50, max_daily_risk=10.0, current_daily_risk=10.0
        ) == 0
        # current_daily_risk > max_daily_risk -> must return 0
        assert calculate_contract_count(
            2.0, 100.0, 0.50, max_daily_risk=10.0, current_daily_risk=15.0
        ) == 0


class TestConcurrencyAndThreadSafety:
    """Verifies calculate_contract_count is re-entrant and deterministic under high concurrency."""

    def test_concurrent_execution_consistency(self):
        def worker(idx):
            # Test alternating configurations
            if idx % 2 == 0:
                res = calculate_contract_count(2.0, 100.0, 0.50, dynamic_contracts=50)
                expected = 4
            else:
                res = calculate_contract_count(2.0, 0.50, 0.50)
                expected = 0
            return res == expected

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(worker, i) for i in range(500)]
            results = [f.result() for f in concurrent.futures.as_completed(futures)]

        assert all(results)
        assert len(results) == 500


class TestLargeBalancesAndTinyPrices:
    """Stress tests extreme balance and tiny price dynamics."""

    def test_large_balance_preserves_user_budget(self):
        # $100M balance with $2.00 configured budget and $0.50 contract price -> exactly 4 contracts
        assert calculate_contract_count(2.0, 100_000_000.0, 0.50) == 4

    def test_large_budget_with_tiny_positive_price(self):
        # $1M budget with $0.01 contract price
        res = calculate_contract_count(1_000_000.0, 50_000_000.0, 0.01)
        assert res == 100_000_000


class TestAdversarialMicroBalanceOverdraftVulnerabilities:
    """Probes the mathematical flaw where 5% fee reserve fails against Kalshi minimum fee."""

    def test_micro_balance_10_cent_price_overdraft(self):
        # At price=$0.10, Kalshi taker fee is $0.01 (10% fee rate).
        # Total cost for 1 contract = $0.11.
        # User balance = $0.106.
        # Spendable budget = 0.106 * 0.95 = 0.1007 >= 0.10.
        # calculate_contract_count returns 1 contract, but $0.11 > $0.106 (OVERDRAFT)!
        cnt = calculate_contract_count(2.0, 0.106, 0.10)
        fee = kalshi_order_fee(0.10, cnt)
        total_cost = cnt * 0.10 + fee
        # If this assertion fails, the implementation allowed an overdraft:
        assert total_cost <= 0.106, f"Overdraft detected: total_cost ${total_cost:.3f} > balance $0.106"

    def test_micro_balance_35_cent_price_overdraft(self):
        # At price=$0.35, Kalshi taker fee is $0.02 (5.71% fee rate).
        # Total cost for 1 contract = $0.37.
        # User balance = $0.369.
        # Spendable budget = 0.369 * 0.95 = 0.35055 >= 0.35.
        # calculate_contract_count returns 1 contract, but $0.37 > $0.369 (OVERDRAFT)!
        cnt = calculate_contract_count(2.0, 0.369, 0.35)
        fee = kalshi_order_fee(0.35, cnt)
        total_cost = cnt * 0.35 + fee
        assert total_cost <= 0.369, f"Overdraft detected: total_cost ${total_cost:.3f} > balance $0.369"

    def test_micro_balance_1_cent_price_overdraft(self):
        # At price=$0.01, Kalshi taker fee is $0.01 (100% fee rate).
        # Total cost for 1 contract = $0.02.
        # User balance = $0.015.
        # Spendable budget = 0.015 * 0.95 = 0.01425 >= 0.01.
        # calculate_contract_count returns 1 contract, but $0.02 > $0.015 (OVERDRAFT)!
        cnt = calculate_contract_count(2.0, 0.015, 0.01)
        fee = kalshi_order_fee(0.01, cnt)
        total_cost = cnt * 0.01 + fee
        assert total_cost <= 0.015, f"Overdraft detected: total_cost ${total_cost:.3f} > balance $0.015"


class TestAdversarialNonFiniteInputs:
    """Probes NaN and Infinity handling in calculate_contract_count."""

    def test_nan_price_handling(self):
        # NaN price should be rejected gracefully and return 0, never raise ValueError
        assert calculate_contract_count(2.0, 100.0, float('nan')) == 0

    def test_nan_balance_handling(self):
        # NaN balance should be rejected gracefully and return 0
        assert calculate_contract_count(2.0, float('nan'), 0.50) == 0

    def test_infinity_inputs_handling(self):
        # Infinity inputs should not raise OverflowError
        assert calculate_contract_count(float('inf'), float('inf'), 0.50) == 0
