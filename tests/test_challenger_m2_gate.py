"""
Adversarial Empirical Challenge Test Suite for Milestone 2 Gate.
Authored by: Adversarial Challenger 1 (challenger_m2_1)

Mission Requirements:
1. Stress test reconcile_council_verdicts and evaluate_math_guards with extreme RSI, cushion deadzones, and EIT flips.
2. Verify /api/engine/council executes under 200ms SLA.
"""

import math
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("IN_PROCESS_WORKER", "0")

from backend.main import app
import backend.btc.gemini_15m_gate as gate
import backend.btc.council_arbiter as ca
from backend.btc.council_arbiter import evaluate_math_guards, reconcile_council_verdicts

client = TestClient(app)


# ============================================================================
# 1. EXTREME RSI & OVERSOLD SHORTING BAN STRESS TESTS
# ============================================================================

class TestExtremeRSIAndOversoldBan:
    """Stress tests Rule 2 (Oversold Shorting Ban) under boundary RSI and Bollinger Band values."""

    def test_rsi_zero_falsy_coercion_bug_in_evaluate_math_guards(self):
        """
        FAILING TEST / BUG DEMONSTRATION:
        When RSI == 0.0 (maximum possible oversold) and bb_percent_b == 0.0 (price at lower band),
        evaluate_math_guards must trigger 'SHORT_BAN'.
        Due to `c_inds.get('rsi', 50.0) or 50.0`, 0.0 is falsy in Python and coerces to 50.0.
        """
        mg = evaluate_math_guards(
            g_dir="NO",
            indicators={"rsi": 0.0, "bb_percent_b": 0.0, "cvd": 0.0}
        )
        guard = mg["oversold_shorting_ban"]
        # When RSI is 0.0 and BB %b is 0.0 with neutral CVD, shorting MUST be banned
        assert guard["rsi"] == 0.0, f"Expected rsi=0.0, but got {guard['rsi']} due to falsy 'or 50.0' coercion"
        assert guard["bb_percent_b"] == 0.0, f"Expected bb_percent_b=0.0, but got {guard['bb_percent_b']} due to falsy 'or 0.5' coercion"
        assert guard["triggered"] is True, f"Guard failed to trigger on RSI=0.0, BB %b=0.0: {guard}"
        assert guard["verdict"] == "SHORT_BAN"

    def test_rsi_zero_falsy_coercion_bug_in_reconcile_council_verdicts(self):
        """
        FAILING TEST / BUG DEMONSTRATION:
        reconcile_council_verdicts must veto contrarian NO proposal to PASS when RSI=0.0 and BB %b=0.0.
        Instead, falsy coercion causes mode to evaluate as UNANIMOUS_CONFLUENCE with Direction NO.
        """
        g_res = {"direction": "NO", "confidence": 80.0, "model": "gemini-3.6-flash", "available": True}
        c_res = {"direction": "NO", "confidence": 80.0, "model": "claude-sonnet-5-5", "available": True}
        dossier = {
            "contract": {"asset": "BTC", "current_spot": 67200.0, "strike_price": 67250.0},
            "claude_strategic_directives": {
                "macro_regime": "EQUILIBRIUM_TRANSITION",
                "side_bias": "NEUTRAL_BALANCED",
                "min_cushion_dollars": 35.0,
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "indicators": {"rsi": 0.0, "bb_percent_b": 0.0, "cvd": 0.0}
                }
            },
        }

        verdict = reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
        assert verdict["direction"] == "PASS", (
            f"Expected PASS due to Oversold Shorting Ban at RSI=0.0, but got {verdict['direction']} "
            f"(mode={verdict['council']['mode']})"
        )
        assert verdict["council"]["mode"] == "OVERSOLD_SHORT_BAN_PASS"

    @pytest.mark.parametrize("rsi_val", [0.01, 5.0, 20.0, 41.9, 41.999])
    def test_oversold_ban_triggers_on_valid_oversold_rsi(self, rsi_val):
        """Verify Oversold Ban triggers properly when RSI is truthy float below 42.0."""
        mg = evaluate_math_guards(
            g_dir="NO",
            indicators={"rsi": rsi_val, "bb_percent_b": 0.10, "cvd": 0.0}
        )
        guard = mg["oversold_shorting_ban"]
        assert guard["triggered"] is True
        assert guard["verdict"] == "SHORT_BAN"

    @pytest.mark.parametrize("rsi_val", [42.0, 42.1, 50.0, 70.0, 100.0])
    def test_oversold_ban_cleared_on_normal_or_overbought_rsi(self, rsi_val):
        """Verify Oversold Ban clears when RSI >= 42.0."""
        mg = evaluate_math_guards(
            g_dir="NO",
            indicators={"rsi": rsi_val, "bb_percent_b": 0.10, "cvd": 0.0}
        )
        guard = mg["oversold_shorting_ban"]
        assert guard["triggered"] is False
        assert guard["verdict"] == "CLEARED"


# ============================================================================
# 2. CUSHION DEADZONES & CONTRACT SPOT_MINUS_STRIKE DISCREPANCY
# ============================================================================

class TestCushionDeadzonesAndContractResolution:
    """Stress tests cushion boundary deadzones and spot_minus_strike extraction."""

    def test_spot_minus_strike_discrepancy_between_reconcile_and_guards(self):
        """
        FAILING TEST / BUG DEMONSTRATION:
        When dossier contains spot & strike in `contract` but lacks `dynamic_strike_and_regime_selector`,
        `evaluate_math_guards` computes spot_minus_strike = 50.0 and triggers Spot-Above-Strike Guard.
        However, `reconcile_council_verdicts` only inspects `dynamic_strike_and_regime_selector`,
        leaving spot_minus_strike = 0.0, causing the arbiter to bypass the veto while returning
        `math_guards.spot_above_strike.triggered == True`!
        """
        g_res = {"direction": "NO", "confidence": 80.0, "model": "gemini-3.6-flash", "available": True}
        c_res = {"direction": "NO", "confidence": 80.0, "model": "claude-sonnet-5-5", "available": True}
        dossier = {
            "contract": {
                "asset": "BTC",
                "current_spot": 67350.0,
                "strike_price": 67300.0,  # Spot is +$50 above strike
            },
            "claude_strategic_directives": {
                "macro_regime": "EQUILIBRIUM_TRANSITION",
                "side_bias": "NEUTRAL_BALANCED",
                "min_cushion_dollars": 35.0,
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "indicators": {"bb_b_slope": 0.10, "atr": 50.0}
                }
            },
        }

        verdict = reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=True)
        guard = verdict["council"]["math_guards"]["spot_above_strike"]

        # The math guard correctly detects that spot is +$50 above strike with positive BB slope
        assert guard["triggered"] is True, "Guard was expected to be triggered"
        assert guard["verdict"] == "ACTIVE_VETO"

        # The verdict MUST match the guard and VETO the contrarian NO!
        assert verdict["direction"] == "PASS", (
            f"DISCREPANCY DETECTED: math_guard triggered ACTIVE_VETO, but reconcile returned direction={verdict['direction']} "
            f"mode={verdict['council']['mode']}"
        )
        assert verdict["council"]["mode"] == "SPOT_ABOVE_STRIKE_PASS"

    @pytest.mark.parametrize("buffer_val,expected_deadzone", [
        (0.0, True),
        (10.0, True),
        (34.99, True),
        (35.0, False),
        (35.01, False),
        (100.0, False),
        (-10.0, True),
        (-34.99, True),
        (-35.0, False),
        (-35.01, False),
    ])
    def test_cushion_deadzone_boundary_exact_thresholds(self, buffer_val, expected_deadzone):
        """Verify cushion deadzone boundary at exactly +/- 35.0 min_cushion."""
        mg = evaluate_math_guards(
            asset="BTC",
            spot=67000.0 + buffer_val,
            strike=67000.0,
            cushion_min=35.0,
        )
        cushion = mg["cushion_boundaries"]
        assert cushion["in_deadzone"] == expected_deadzone
        assert cushion["verdict"] == ("DEADZONE" if expected_deadzone else "SAFE")
        assert cushion["current_buffer"] == pytest.approx(abs(buffer_val), 0.01)


# ============================================================================
# 3. EVERY-INTERVAL TRADING (EIT) FLIP & ZERO-PASS MANDATE
# ============================================================================

class TestEITZeroPassMandate:
    """Stress tests Every-Interval Trading (allow_pass=False) zero-pass guarantee."""

    def test_eit_standalone_claude_backup_zero_pass_violation(self):
        """
        FAILING TEST / BUG DEMONSTRATION:
        Under EIT mode (allow_pass=False), the engine is strictly forbidden from returning PASS.
        When Gemini is unavailable (g_available=False) and Claude proposes PASS,
        reconcile_council_verdicts lines 332-348 returns direction='PASS', violating EIT zero-pass mandate.
        """
        g_res = {"direction": "PASS", "confidence": 50.0, "available": False, "reason": "Gemini timeout"}
        c_res = {"direction": "PASS", "confidence": 50.0, "available": True, "reason": "Claude advises pass in chop"}
        dossier = {
            "contract": {"asset": "BTC", "current_spot": 67000.0, "strike_price": 67000.0},
        }

        verdict = reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=False)
        assert verdict["direction"] in ("YES", "NO"), (
            f"EIT VIOLATION: Zero-Pass mandate breached when allow_pass=False. Got direction={verdict['direction']} "
            f"under mode={verdict['council']['mode']}"
        )

    def test_eit_spot_above_strike_flip_to_yes(self):
        """Verify Spot-Above-Strike Guard flips NO to YES under allow_pass=False."""
        dossier = {
            "contract": {"asset": "BTC", "current_spot": 67350.0, "strike_price": 67300.0},
            "dynamic_strike_and_regime_selector": {
                "delta_buffer_status": {"spot_minus_strike": 50.0}
            },
            "price_action_and_indicators": {
                "candle_summary": {"indicators": {"bb_b_slope": 0.10, "atr": 20.0}}
            },
        }
        g_res = {"direction": "NO", "confidence": 75.0, "available": True}
        c_res = {"direction": "NO", "confidence": 70.0, "available": True}

        verdict = reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=False)
        assert verdict["direction"] == "YES"
        assert verdict["council"]["mode"] == "SPOT_ABOVE_STRIKE_YES"

    def test_eit_bearish_trend_alignment_flip_to_no(self):
        """Verify Trend Alignment Guard flips YES to NO under allow_pass=False against bearish trend."""
        dossier = {
            "contract": {"asset": "BTC", "current_spot": 66900.0, "strike_price": 67000.0},
            "price_action_and_indicators": {
                "candle_summary": {
                    "lower_wick_pct": 10.0,
                    "indicators": {
                        "ema_9": 66850.0,
                        "ema_21": 67100.0,  # Bearish EMA9 < EMA21
                        "vwap": 67050.0,
                        "rsi": 38.0,        # rsi > 30.0
                    }
                }
            },
        }
        g_res = {"direction": "YES", "confidence": 70.0, "available": True}
        c_res = {"direction": "PASS", "confidence": 50.0, "available": True}

        verdict = reconcile_council_verdicts(g_res, c_res, dossier, allow_pass=False)
        assert verdict["direction"] == "NO"
        assert verdict["council"]["mode"] == "TREND_ALIGNMENT_FLIP_NO"


# ============================================================================
# 4. LATENCY SLA & CONCURRENT STRESS VERIFICATION
# ============================================================================

class TestCouncilLatencySLA:
    """Verifies that /api/engine/council executes under 200ms SLA under heavy concurrent load."""

    def test_single_council_endpoint_sub200ms(self):
        """Verify single request to /api/engine/council returns 200 in <200ms."""
        t0 = time.perf_counter()
        resp = client.get("/api/engine/council")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        assert resp.status_code == 200
        assert elapsed_ms < 200.0, f"Council endpoint exceeded 200ms SLA: {elapsed_ms:.2f}ms"
        data = resp.json()
        assert data.get("status") == "ok"
        assert "consensus" in data
        assert "math_guards" in data

    def test_concurrent_council_endpoint_sub200ms_sla(self):
        """
        Stress test: 16 concurrent threads issuing 100 requests to /api/engine/council.
        Assert p95 latency is strictly under 200ms.
        """
        latencies = []

        def req():
            t0 = time.perf_counter()
            resp = client.get("/api/engine/council")
            lat = (time.perf_counter() - t0) * 1000.0
            return lat, resp.status_code

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(req) for _ in range(100)]
            for f in as_completed(futures):
                lat, status = f.result()
                assert status == 200
                latencies.append(lat)

        latencies.sort()
        p50 = latencies[int(len(latencies) * 0.50)]
        p95 = latencies[int(len(latencies) * 0.95)]
        max_lat = latencies[-1]

        assert p95 < 200.0, (
            f"SLA BREACH: p95 latency ({p95:.2f}ms) exceeded 200ms SLA under 16 concurrent workers! "
            f"p50={p50:.2f}ms, max={max_lat:.2f}ms"
        )
