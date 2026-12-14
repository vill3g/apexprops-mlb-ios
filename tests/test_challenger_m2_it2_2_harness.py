"""
tests/test_challenger_m2_it2_2_harness.py
Dedicated Empirical Stress Harness by Challenger M2.It2.2

Empirically challenges:
1. Call budget caching under high concurrency (100 concurrent threads, 1,000 sequential queries -> exactly 1 debate call).
2. Fallback decision TTL boundaries (195.0s pass / 900.0s force).
3. Prefetch at T+35s vs execution at T+65s race conditions under random network jitter.
4. Every-Interval forced tiebreaker behavior and audit reason propagation.
"""
import concurrent.futures
import json
import random
import time
from unittest.mock import MagicMock, patch
import pytest

from backend.btc import gemini_15m_gate as gate

TICKER = "KXBTC15M-26OCT261800-00"


@pytest.fixture(autouse=True)
def clean_state():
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
# 1. Concurrency and Sequential Call Budget Verification
# =========================================================================

def test_100_concurrent_threads_plus_1000_sequential_calls_single_debate():
    """100 concurrent threads followed by 1,000 sequential queries must trigger exactly ONE LLM call."""
    call_counter = 0

    def mock_debate(*args, **kwargs):
        nonlocal call_counter
        call_counter += 1
        time.sleep(0.04)
        return {
            "consensus_direction": "YES",
            "direction": "YES",
            "confidence": 78.0,
            "reason": "Empirical consensus bullish",
            "playbook": "TREND_EXPANSION",
            "model_pair": "gemini-3.6-flash",
            "latency_s": 0.04,
        }

    with patch("backend.btc.dual_model_debate.run_dual_model_debate", side_effect=mock_debate):
        # Phase 1: 100 concurrent threads
        with concurrent.futures.ThreadPoolExecutor(max_workers=25) as executor:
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
                    allow_pass=(i % 2 == 0),
                )
                for i in range(100)
            ]
            concurrent_results = [f.result() for f in concurrent.futures.as_completed(futures)]

        assert call_counter == 1, f"Expected 1 call during concurrent phase, got {call_counter}"
        assert len(concurrent_results) == 100
        for r in concurrent_results:
            assert r["direction"] == "YES"

        # Phase 2: 1,000 sequential calls with varying elapsed seconds and allow_pass toggles
        for i in range(1000):
            res = gate.get_or_create_master_decision(
                asset="BTC",
                interval_id=TICKER,
                strike=68000.0,
                spot=68050.0,
                sec_elapsed=50.0 + (i % 100) * 0.1,
                active_m={},
                forecast={},
                df_ind=None,
                allow_pass=(i % 3 != 0),
            )
            assert res["direction"] == "YES"

        assert call_counter == 1, f"Expected exactly 1 call across all 1100 requests, got {call_counter}"


# =========================================================================
# 2. TTL Boundary Verification Matrix
# =========================================================================

@pytest.mark.parametrize("model_name", [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "claude-sonnet-5-5 (Lead)",
    "claude-3-5-sonnet",
])
def test_ttl_boundary_matrix(model_name):
    """Verifies TTL boundaries with frozen clock:
    - Pass mode: <= 195.0s valid, > 195.0s invalid
    - Force mode: <= 900.0s valid, > 900.0s invalid
    """
    fixed_now = 5000000.0

    with patch("time.time", return_value=fixed_now):
        # Pass mode checks
        d_valid_pass = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 195.0}
        d_expired_pass = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 195.001}
        assert gate._is_cached_decision_valid(d_valid_pass, sec_elapsed=100.0, allow_pass=True) is True
        assert gate._is_cached_decision_valid(d_expired_pass, sec_elapsed=100.0, allow_pass=True) is False

        # Force mode checks
        d_valid_force = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 900.0}
        d_expired_force = {"direction": "YES", "confidence": 70.0, "model": model_name, "timestamp": fixed_now - 900.001}
        assert gate._is_cached_decision_valid(d_valid_force, sec_elapsed=400.0, allow_pass=False) is True
        assert gate._is_cached_decision_valid(d_expired_force, sec_elapsed=400.0, allow_pass=False) is False


# =========================================================================
# 3. Prefetch at T+35s vs Execution at T+65s Race Under Jitter
# =========================================================================

def test_prefetch_vs_execution_race_under_jitter():
    """Simulates real-world race where prefetch (T+35s) and execution (T+65s) happen
    concurrently with randomized thread sleep delays. Cache hit must be 100% seamless."""
    call_counter = 0

    def mock_debate(*args, **kwargs):
        nonlocal call_counter
        call_counter += 1
        time.sleep(random.uniform(0.01, 0.03))
        return {
            "consensus_direction": "NO",
            "direction": "NO",
            "confidence": 72.0,
            "reason": "Bearish delta defense",
            "playbook": "DELTA_DEFENSE",
            "model_pair": "claude-sonnet-5-5",
            "latency_s": 0.02,
        }

    with patch("backend.btc.dual_model_debate.run_dual_model_debate", side_effect=mock_debate):
        def worker_prefetch():
            time.sleep(random.uniform(0.0, 0.01))
            return gate.get_or_create_master_decision(
                "BTC", TICKER, 68000.0, 67900.0, 35.0, {}, {}, None, allow_pass=True
            )

        def worker_execute():
            time.sleep(random.uniform(0.01, 0.02))
            return gate.get_or_create_master_decision(
                "BTC", TICKER, 68000.0, 67900.0, 65.0, {}, {}, None, allow_pass=False
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            f_pref = executor.submit(worker_prefetch)
            f_exec = executor.submit(worker_execute)
            res_pref = f_pref.result()
            res_exec = f_exec.result()

        assert call_counter == 1
        assert res_pref["direction"] == "NO"
        assert res_exec["direction"] == "NO"


# =========================================================================
# 4. Tiebreaker Audit Reason Propagation & Edge Cases
# =========================================================================

def test_tiebreaker_reason_propagation_and_formatting():
    """Validates that tiebreaker annotates reason with the exact score and direction,
    and preserves original reasoning text."""
    dossier = {
        "contract": {
            "asset": "BTC",
            "ticker": TICKER,
            "current_spot_price": 68000.0,
            "strike_price": 68000.0,
            "seconds_elapsed_in_15m_candle": 120.0,
            "is_outside_deadzone": True,
        },
        "price_action_and_indicators": {
            "candle_summary": {"upper_wick_pct": 10.0, "lower_wick_pct": 10.0},
            "indicators": {"rsi": 50.0, "adx": 20.0, "bb_pct_b": 0.50},
        },
        "directional_confluence_score": {
            "score": 3.75,
            "recommended_side": "yes",
            "factors": ["Bullish Orderbook Skew", "Positive CVD Inflow"],
        },
        "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 50.0},
    }

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "candidates": [{
            "content": {"parts": [{"text": json.dumps({
                "direction": "PASS",
                "confidence": 55.0,
                "reason": "Indecisive compression around pin strike",
            })}]}
        }]
    }

    with patch("requests.post", return_value=mock_resp):
        dec = gate._call_gemini_master_decision(dossier, allow_pass=False)

    assert dec["direction"] == "YES"
    assert "[Every-Interval Confluence Tiebreaker: score=+3.75 forces YES]" in dec["reason"]
    assert "Indecisive compression around pin strike" in dec["reason"]
