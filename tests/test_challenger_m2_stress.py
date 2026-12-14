"""Empirical Stress-Test Suite for Milestone M2 Verification.

Conducted by Challenger M2.2 (EMPIRICAL CHALLENGER).
Covers:
1. High-frequency polling and concurrency stress on call budget caching.
2. Fallback model decision TTL boundaries (195s pass / 900s force).
3. Prefetch (T+35s) vs execution (T+65s) race conditions and cache hit seamlessness.
4. Every-Interval forced tiebreakers with directional_confluence_score.
"""
import concurrent.futures
import json
import time
from unittest.mock import MagicMock, patch

import pytest
from backend.btc import gemini_15m_gate as gate

TICKER = "KXBTC15M-26OCT261200-00"


@pytest.fixture(autouse=True)
def clean_cache():
    """Ensure clean cache before and after each stress test."""
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE.clear()
        gate._MASTER_INFLIGHT.clear()
    gate._MODEL_COOLDOWN_UNTIL.clear()
    yield
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE.clear()
        gate._MASTER_INFLIGHT.clear()
    gate._MODEL_COOLDOWN_UNTIL.clear()


# =========================================================================
# 1. High-Frequency Polling & Concurrent Call Budget Caching Stress Tests
# =========================================================================

class TestHighFrequencyCallBudgetCaching:
    """Stress tests high-frequency polling and multi-threaded cache contention."""

    def test_high_frequency_concurrent_requests_trigger_single_call(self):
        """100 concurrent threads polling get_or_create_master_decision must cost exactly ONE debate call."""
        call_counter = 0

        def mock_debate(*args, **kwargs):
            nonlocal call_counter
            call_counter += 1
            # Simulate network latency of 50ms
            time.sleep(0.05)
            return {
                "consensus_direction": "YES",
                "direction": "YES",
                "confidence": 75.0,
                "reason": "Stress test unanimous",
                "playbook": "TREND_EXPANSION",
                "model_pair": "gemini-3.6-flash (Visual Lead)",
                "latency_s": 0.05,
            }

        num_threads = 100
        results = []

        with patch("backend.btc.dual_model_debate.run_dual_model_debate", side_effect=mock_debate):
            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
                futures = [
                    executor.submit(
                        gate.get_or_create_master_decision,
                        asset="BTC",
                        interval_id=TICKER,
                        strike=68000.0,
                        spot=68050.0,
                        sec_elapsed=45.0,
                        active_m={"yes_ask": 0.55, "yes_bid": 0.52},
                        forecast={},
                        df_ind=None,
                        allow_pass=(i % 2 == 0),  # 50 pass mode, 50 force mode
                    )
                    for i in range(num_threads)
                ]
                for f in concurrent.futures.as_completed(futures):
                    results.append(f.result())

        # Verify exactly ONE debate call was made
        assert call_counter == 1, f"Expected exactly 1 call under high contention, but got {call_counter}!"
        assert len(results) == num_threads
        for res in results:
            assert res is not None
            assert res["direction"] == "YES"
            assert res["confidence"] >= 50.0

    def test_rapid_sequential_polling_zero_additional_calls(self):
        """1,000 rapid sequential calls in tight loop must result in 1 initial call and 999 cache hits."""
        call_counter = 0

        def mock_debate(*args, **kwargs):
            nonlocal call_counter
            call_counter += 1
            return {
                "consensus_direction": "NO",
                "direction": "NO",
                "confidence": 70.0,
                "reason": "Sequential rapid test",
                "playbook": "DELTA_DEFENSE",
                "model_pair": "gemini-3.6-flash",
                "latency_s": 0.01,
            }

        with patch("backend.btc.dual_model_debate.run_dual_model_debate", side_effect=mock_debate):
            # First call populates cache
            res_first = gate.get_or_create_master_decision(
                "BTC", TICKER, 68000.0, 67950.0, 50.0, {}, {}, None, allow_pass=True
            )
            assert res_first["direction"] == "NO"
            assert call_counter == 1

            # Next 999 calls in loop
            for i in range(999):
                res = gate.get_or_create_master_decision(
                    "BTC", TICKER, 68000.0, 67950.0, 50.0 + (i * 0.1), {}, {}, None, allow_pass=(i % 2 == 0)
                )
                assert res["direction"] == "NO"

        assert call_counter == 1, f"Sequential polling triggered extra calls: {call_counter}"


# =========================================================================
# 2. Fallback Model Decision TTL Boundary Stress Tests
# =========================================================================

class TestFallbackTTLBoundaries:
    """Stress tests precise expiration thresholds for fallback models and failsafes."""

    @pytest.mark.parametrize("model_name", [
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "claude-sonnet-5-5 (Lead)",
        "claude-3-5-sonnet",
        "claude-opus-test",
    ])
    def test_fallback_models_pass_mode_exact_195s_boundary(self, model_name):
        """In pass mode, fallback models must be valid at <= 195.0s, and invalid at > 195.0s."""
        fixed_now = 1000000.0

        with patch("time.time", return_value=fixed_now):
            # Age 0s: valid
            d_0 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now}
            assert gate._is_cached_decision_valid(d_0, sec_elapsed=50.0, allow_pass=True) is True

            # Age 194.0s: valid
            d_194 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 194.0}
            assert gate._is_cached_decision_valid(d_194, sec_elapsed=194.0, allow_pass=True) is True

            # Age 195.0s: valid (<= 195.0)
            d_195 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 195.0}
            assert gate._is_cached_decision_valid(d_195, sec_elapsed=195.0, allow_pass=True) is True

            # Age 195.5s: invalid (> 195.0s)
            d_195_5 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 195.5}
            assert gate._is_cached_decision_valid(d_195_5, sec_elapsed=100.0, allow_pass=True) is False

            # Age 300.0s: invalid
            d_300 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 300.0}
            assert gate._is_cached_decision_valid(d_300, sec_elapsed=100.0, allow_pass=True) is False

    @pytest.mark.parametrize("model_name", [
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "claude-sonnet-5-5 (Lead)",
        "claude-3-5-sonnet",
    ])
    def test_fallback_models_force_mode_exact_900s_boundary(self, model_name):
        """In force mode (allow_pass=False), fallback models must survive up to 900.0s."""
        fixed_now = 1000000.0

        with patch("time.time", return_value=fixed_now):
            # Age 195s in force mode: STILL VALID
            d_195 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 195.0}
            assert gate._is_cached_decision_valid(d_195, sec_elapsed=400.0, allow_pass=False) is True

            # Age 899.0s: valid
            d_899 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 899.0}
            assert gate._is_cached_decision_valid(d_899, sec_elapsed=899.0, allow_pass=False) is True

            # Age 900.0s: valid (<= 900.0)
            d_900 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 900.0}
            assert gate._is_cached_decision_valid(d_900, sec_elapsed=900.0, allow_pass=False) is True

            # Age 900.5s: invalid (> 900.0s)
            d_900_5 = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 900.5}
            assert gate._is_cached_decision_valid(d_900_5, sec_elapsed=900.0, allow_pass=False) is False

    def test_local_emergency_failsafe_60s_boundary(self):
        """Emergency failsafe (llm_unavailable_failsafe / local_fallback) expires strictly after 60s."""
        fixed_now = 1000000.0

        with patch("time.time", return_value=fixed_now):
            d_59 = {"direction": "PASS", "confidence": 50.0, "model": "llm_unavailable_failsafe", "timestamp": fixed_now - 59.0}
            assert gate._is_cached_decision_valid(d_59, sec_elapsed=100.0, allow_pass=True) is True
            assert gate._is_cached_decision_valid(d_59, sec_elapsed=100.0, allow_pass=False) is True

            d_60 = {"direction": "PASS", "confidence": 50.0, "model": "llm_unavailable_failsafe", "timestamp": fixed_now - 60.0}
            assert gate._is_cached_decision_valid(d_60, sec_elapsed=100.0, allow_pass=True) is True

            d_61 = {"direction": "PASS", "confidence": 50.0, "model": "llm_unavailable_failsafe", "timestamp": fixed_now - 61.0}
            assert gate._is_cached_decision_valid(d_61, sec_elapsed=100.0, allow_pass=True) is False
            assert gate._is_cached_decision_valid(d_61, sec_elapsed=100.0, allow_pass=False) is False


# =========================================================================
# 3. Prefetch (T+35s) vs Execution (T+65s) Race & Seamless Reuse
# =========================================================================

class TestPrefetchVsExecutionRaceAndReuse:
    """Stress tests the interaction between T+35s async prefetch and T+65s live execution."""

    def test_prefetch_at_35s_serves_execution_at_65s_zero_extra_api_calls(self):
        """Prefetch completes at T+35s. Live execution runs at T+65s (30s later).
        Must return cached decision without triggering API call for both pass and force modes."""
        call_count = 0

        def mock_debate(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            return {
                "consensus_direction": "YES",
                "direction": "YES",
                "confidence": 74.0,
                "reason": "Prefetched breakout",
                "playbook": "TREND_EXPANSION",
                "model_pair": "claude-sonnet-5-5 (Lead)",
                "latency_s": 0.02,
            }

        with patch("backend.btc.dual_model_debate.run_dual_model_debate", side_effect=mock_debate):
            # 1. Prefetch executes at T+35s
            res_prefetch = gate.get_or_create_master_decision(
                "BTC", TICKER, 68000.0, 68050.0, sec_elapsed=35.0, active_m={}, forecast={}, df_ind=None, allow_pass=True
            )
            assert res_prefetch["direction"] == "YES"
            assert call_count == 1

            # 2. Live execution at T+65s in pass mode (allow_pass=True)
            res_exec_pass = gate.get_or_create_master_decision(
                "BTC", TICKER, 68000.0, 68060.0, sec_elapsed=65.0, active_m={}, forecast={}, df_ind=None, allow_pass=True
            )
            assert res_exec_pass["direction"] == "YES"
            assert call_count == 1  # ZERO extra calls!

            # 3. Live execution at T+65s in Every-Interval force mode (allow_pass=False)
            res_exec_force = gate.get_or_create_master_decision(
                "BTC", TICKER, 68000.0, 68060.0, sec_elapsed=65.0, active_m={}, forecast={}, df_ind=None, allow_pass=False
            )
            assert res_exec_force["direction"] == "YES"
            assert call_count == 1  # ZERO extra calls!

    def test_simultaneous_prefetch_and_execution_race(self):
        """If prefetch thread and execution thread hit get_or_create_master_decision simultaneously,
        exactly ONE API call is issued, and both get identical answers."""
        call_count = 0

        def mock_debate(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            time.sleep(0.04)  # Simulate debate duration
            return {
                "consensus_direction": "NO",
                "direction": "NO",
                "confidence": 69.0,
                "reason": "Simultaneous race test",
                "playbook": "DELTA_DEFENSE",
                "model_pair": "gemini-3.6-flash",
                "latency_s": 0.04,
            }

        with patch("backend.btc.dual_model_debate.run_dual_model_debate", side_effect=mock_debate):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
                f_prefetch = ex.submit(
                    gate.get_or_create_master_decision,
                    "BTC", TICKER, 68000.0, 67920.0, 35.0, {}, {}, None, allow_pass=True
                )
                f_exec = ex.submit(
                    gate.get_or_create_master_decision,
                    "BTC", TICKER, 68000.0, 67920.0, 35.0, {}, {}, None, allow_pass=False
                )
                res_p = f_prefetch.result()
                res_e = f_exec.result()

        assert call_count == 1
        assert res_p["direction"] == "NO"
        assert res_e["direction"] == "NO"


# =========================================================================
# 4. Every-Interval Forced Tiebreaker Stress Tests
# =========================================================================

class TestEveryIntervalTiebreakerLogic:
    """Stress tests tiebreaker logic when Gemini calls PASS or is neutral."""

    def _make_neutral_dossier(self, confluence_score: float, spot=68000.0, strike=68000.0):
        return {
            "contract": {
                "asset": "BTC",
                "ticker": TICKER,
                "current_spot_price": spot,
                "strike_price": strike,
                "seconds_elapsed_in_15m_candle": 100.0,
                "is_outside_deadzone": True,
            },
            "dynamic_strike_and_regime_selector": {
                "delta_buffer_status": {"spot_minus_strike": spot - strike},
                "recommended_playbook": "TREND_EXPANSION",
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "upper_wick_pct": 10.0,
                    "lower_wick_pct": 10.0,
                },
                "indicators": {"rsi": 50.0, "adx": 20.0, "bb_pct_b": 0.50},
            },
            "directional_confluence_score": {
                "score": confluence_score,
                "recommended_side": "yes" if confluence_score > 0 else "no",
                "factors": [f"Score factor {confluence_score}"],
            },
            "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 50.0},
        }

    @pytest.mark.parametrize("score,expected_direction", [
        (2.0, "YES"),
        (2.1, "YES"),
        (3.5, "YES"),
        (9.5, "YES"),
        (-2.0, "NO"),
        (-2.1, "NO"),
        (-3.5, "NO"),
        (-9.5, "NO"),
    ])
    def test_confluence_score_threshold_breaks_ties(self, score, expected_direction):
        """When Gemini returns PASS, |confluence_score| >= 2.0 must break ties to YES (positive) or NO (negative)."""
        dossier = self._make_neutral_dossier(confluence_score=score)

        mock_gemini_pass = json.dumps({
            "direction": "PASS",
            "confidence": 60.0,
            "playbook": "TREND_EXPANSION",
            "reason": "Market in chop deadlock",
        })

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": mock_gemini_pass}]}}]
        }

        with patch("requests.post", return_value=mock_resp):
            decision = gate._call_gemini_master_decision(dossier, allow_pass=False)

        assert decision["direction"] == expected_direction
        assert decision["direction"] != "PASS"

    def test_sub_threshold_confluence_falls_back_to_ml_probability(self):
        """When |confluence_score| < 2.0 (e.g. 1.8 or -1.8), it falls back to ml_ensemble_prob."""
        # Case A: score = 1.8 (below 2.0 threshold), ml_prob = 54.0% -> YES
        dossier_a = self._make_neutral_dossier(confluence_score=1.8)
        dossier_a["local_ai_models"]["ml_ensemble_prob_above_strike_pct"] = 54.0

        # Case B: score = 1.8, ml_prob = 46.0% -> NO
        dossier_b = self._make_neutral_dossier(confluence_score=1.8)
        dossier_b["local_ai_models"]["ml_ensemble_prob_above_strike_pct"] = 46.0

        mock_gemini_pass = json.dumps({
            "direction": "PASS",
            "confidence": 60.0,
            "playbook": "TREND_EXPANSION",
            "reason": "Chop",
        })

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": mock_gemini_pass}]}}]
        }

        with patch("requests.post", return_value=mock_resp):
            dec_a = gate._call_gemini_master_decision(dossier_a, allow_pass=False)
            dec_b = gate._call_gemini_master_decision(dossier_b, allow_pass=False)

        assert dec_a["direction"] == "YES"
        assert dec_b["direction"] == "NO"

    def test_structural_wick_rejection_overrides_confluence(self):
        """When upper wick >= 45% (strong rejection), it resolves to NO even if confluence_score is slightly positive."""
        dossier = self._make_neutral_dossier(confluence_score=2.5)
        # Add strong upper rejection wick
        dossier["price_action_and_indicators"]["candle_summary"]["upper_wick_pct"] = 52.0
        dossier["price_action_and_indicators"]["candle_summary"]["lower_wick_pct"] = 10.0

        mock_gemini_pass = json.dumps({
            "direction": "PASS",
            "confidence": 60.0,
            "playbook": "TREND_EXPANSION",
            "reason": "Chop",
        })

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": mock_gemini_pass}]}}]
        }

        with patch("requests.post", return_value=mock_resp):
            decision = gate._call_gemini_master_decision(dossier, allow_pass=False)

        # Upper wick >= 45% takes precedence -> NO
        assert decision["direction"] == "NO"
