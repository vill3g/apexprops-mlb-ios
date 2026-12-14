"""Gemini is paid per call: one market must cost one decision, not one call per evaluation.

Regression: in Every-Interval force mode the decision cache treated an answer as stale after 195s,
so every evaluation late in the 15-minute window called Gemini again (about 100 calls an hour)."""
import time
from unittest.mock import patch

import pytest

from backend.btc import gemini_15m_gate as gate

TICKER = "KXBTC15M-26OCT231945-45"


@pytest.fixture
def cached_yes():
    key = ("BTC", TICKER, False)
    decision = {"direction": "YES", "confidence": 70.0, "reason": "cached", "model": "gemini-test",
                "timestamp": time.time() - 60, "decision": "EXECUTE"}
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE[key] = decision
    yield key
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE.pop(key, None)


def test_force_mode_reuses_same_market_decision_late_in_window(cached_yes):
    with patch("backend.btc.dual_model_debate.run_dual_model_debate") as debate:
        for _ in range(5):
            res = gate.get_or_create_master_decision(
                "BTC", TICKER, strike=67000.0, spot=67100.0, sec_elapsed=400.0,
                active_m={}, forecast={}, df_ind=None, allow_pass=False)
            assert res["direction"] == "YES"
        debate.assert_not_called()


def test_pass_mode_still_treats_old_decision_as_stale_after_195s():
    decision = {"direction": "YES", "timestamp": time.time() - 60}
    assert gate._is_cached_decision_valid(decision, 100.0, True) is True
    assert gate._is_cached_decision_valid(decision, 400.0, True) is False


def test_force_mode_expires_decisions_after_max_age():
    decision = {"direction": "NO", "timestamp": time.time() - gate.MAX_DECISION_AGE_SEC - 1}
    assert gate._is_cached_decision_valid(decision, 400.0, False) is False


def test_fallback_model_valid_across_prefetch_to_execution_window():
    """Prefetch at T+35s evaluates at T+65s (age 30s). Fallback model must not expire in 25s."""
    decision_lite = {
        "direction": "YES",
        "confidence": 72.0,
        "model": "gemini-3.5-flash-lite",
        "timestamp": time.time() - 30.0,
    }
    assert gate._is_cached_decision_valid(decision_lite, 65.0, True) is True


def test_fallback_claude_model_retained_in_force_mode_late_window():
    """Claude fallback decision must be reusable at T+400s in force mode without extra API calls."""
    decision_claude = {
        "direction": "NO",
        "confidence": 68.0,
        "model": "claude-sonnet-5-5 (Lead)",
        "timestamp": time.time() - 350.0,
    }
    assert gate._is_cached_decision_valid(decision_claude, 400.0, False) is True


def test_fallback_model_expires_after_195s_in_pass_mode():
    """In pass mode, fallback model expires after 195.0s."""
    decision_lite_old = {
        "direction": "YES",
        "confidence": 72.0,
        "model": "gemini-flash-lite",
        "timestamp": time.time() - 200.0,
    }
    assert gate._is_cached_decision_valid(decision_lite_old, 100.0, True) is False
