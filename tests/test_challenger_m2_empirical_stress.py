"""
tests/test_challenger_m2_empirical_stress.py
Adversarial Empirical Challenge Suite for Milestone M2 Gate Verification.

Authored by EMPIRICAL CHALLENGER M2.1.
Stress-tests:
1. RFC 8259 JSON Compliance (allow_nan=False) under adversarial/hostile types:
   - np.float64(nan), np.float32(nan), np.float16(nan), np.inf, -np.inf, pd.NA, pd.NaT
   - Corrupted/hostile dataframes (all NaN, all Inf, empty, single-row, negative prices)
2. Zero-VWAP Edge Cases:
   - All-zero volume, intermittent zero volume, synthetic flat candles
   - Extreme corrupted VWAP dislocation (> 50% deviation) fallback to close
   - compute_vwap, _extract_candle_summary, compute_exhaustion_metrics
3. Overbought / Oversold Boundaries & NameError Defense:
   - Full combinatorial checks for c_ema9 / c_ema21 existence and fallback across missing keys
   - Overbought YES veto and explosive trend bypass boundary testing (RSI=66, BB=0.88, ADX=28)
   - Loss Guard Veto bypass branch logging & execution safety
   - Oversold NO veto boundaries
4. Every-Interval Mode and Confluence Tiebreaker:
   - Strict adherence under allow_pass=False
"""

import json
import math
from unittest.mock import MagicMock, patch
import numpy as np
import pandas as pd
import pytest

from backend.btc import gemini_15m_gate as gate
from backend.btc.analyzer.confluence import compute_directional_confluence_score
from backend.btc.exhaustion_detector import compute_exhaustion_metrics
from backend.btc.indicators import (
    add_all_indicators,
    compute_roc,
    compute_vwap,
    extract_indicator_summary,
)


# ═══════════════════════════════════════════════════════════════════════════
# 1. RFC 8259 JSON COMPLIANCE ADVERSARIAL STRESS TESTS
# ═══════════════════════════════════════════════════════════════════════════

class TestAdversarialRFC8259Compliance:
    """Stress tests sanitize_telemetry_payload and dossier generation for RFC 8259 compliance."""

    def test_sanitize_payload_handles_all_numpy_and_float_types(self):
        hostile_payload = {
            "py_nan": float("nan"),
            "py_inf": float("inf"),
            "py_ninf": float("-inf"),
            "np_float64_nan": np.float64(np.nan),
            "np_float32_nan": np.float32(np.nan),
            "np_float64_inf": np.float64(np.inf),
            "np_float32_inf": np.float32(np.inf),
            "np_float64_ninf": np.float64(-np.inf),
            "np_float32_ninf": np.float32(-np.inf),
            "nested_list": [
                float("nan"),
                [np.float64(np.nan), {"deep_nan": float("inf")}],
                (float("-inf"), np.float32(np.nan)),
                {float("nan"): "float_key_nan"},
            ],
            "regular_float": 123.456,
            "int_val": 42,
            "bool_val": True,
            "none_val": None,
            "str_val": "BTC_USD",
        }

        sanitized = gate.sanitize_telemetry_payload(hostile_payload)

        # Must strictly serialize with allow_nan=False without raising ValueError
        json_str = json.dumps(sanitized, allow_nan=False)
        reloaded = json.loads(json_str)

        assert reloaded["py_nan"] == 0.0
        assert reloaded["py_inf"] == 0.0
        assert reloaded["py_ninf"] == 0.0
        assert reloaded["np_float64_nan"] == 0.0
        assert reloaded["np_float64_inf"] == 0.0
        assert reloaded["np_float64_ninf"] == 0.0
        assert reloaded["nested_list"][0] == 0.0
        assert reloaded["nested_list"][1][0] == 0.0
        assert reloaded["nested_list"][1][1]["deep_nan"] == 0.0
        assert reloaded["regular_float"] == 123.456
        assert reloaded["int_val"] == 42
        assert reloaded["bool_val"] is True
        assert reloaded["none_val"] is None

    def test_dossier_rfc8259_with_all_nan_and_corrupt_dataframes(self):
        """Builds dossier with extreme degenerate DataFrames."""
        dates = pd.date_range("2026-10-26", periods=10, freq="15min")
        degenerate_dfs = [
            # 1. All NaNs
            pd.DataFrame(
                {"open": [np.nan]*10, "high": [np.nan]*10, "low": [np.nan]*10, "close": [np.nan]*10, "volume": [np.nan]*10},
                index=dates,
            ),
            # 2. All Infs
            pd.DataFrame(
                {"open": [np.inf]*10, "high": [np.inf]*10, "low": [-np.inf]*10, "close": [np.inf]*10, "volume": [np.inf]*10},
                index=dates,
            ),
            # 3. Zeros with 0 spot and 0 strike
            pd.DataFrame(
                {"open": [0.0]*10, "high": [0.0]*10, "low": [0.0]*10, "close": [0.0]*10, "volume": [0.0]*10},
                index=dates,
            ),
            # 4. Empty dataframe with 0 columns
            pd.DataFrame(),
            # 5. Single row dataframe
            pd.DataFrame({"open": [65000.0], "high": [65100.0], "low": [64900.0], "close": [65050.0], "volume": [10.0]}),
        ]

        for i, df in enumerate(degenerate_dfs):
            if not df.empty and "close" in df.columns and not df["close"].isna().all():
                try:
                    df = add_all_indicators(df)
                except Exception:
                    pass

            dossier = gate._build_intelligence_dossier(
                asset="BTC",
                interval_id=f"KXBTC15M-ADVERSARIAL-{i}",
                strike=0.0 if i == 2 else 65000.0,
                spot=0.0 if i == 2 else 65000.0,
                sec_elapsed=100.0,
                active_m={"yes_ask": float("nan"), "yes_bid": float("-inf"), "no_ask": None},
                forecast={"ml_prob": float("nan"), "pre_gate_prob": np.nan},
                df_ind=df,
            )

            # Verification: raw dossier is strictly RFC 8259 compliant directly out of _build_intelligence_dossier
            serialized = json.dumps(dossier, allow_nan=False)
            assert isinstance(serialized, str)
            deserialized = json.loads(serialized)
            assert isinstance(deserialized, dict)



# ═══════════════════════════════════════════════════════════════════════════
# 2. ZERO-VWAP AND CORRUPTED DISLOCATION STRESS TESTS
# ═══════════════════════════════════════════════════════════════════════════

class TestAdversarialZeroVWAPEdgeCases:
    """Stress tests compute_vwap, candle summary extraction, and exhaustion metrics on zero-VWAP."""

    def test_compute_vwap_all_zero_volume_matches_close_exact(self):
        dates = pd.date_range("2026-10-26", periods=30, freq="15min")
        closes = [65000.0 + i * 10.0 for i in range(30)]
        df = pd.DataFrame(
            {
                "open": closes,
                "high": [c + 5.0 for c in closes],
                "low": [c - 5.0 for c in closes],
                "close": closes,
                "volume": [0.0] * 30,
            },
            index=dates,
        )

        vwap_series = compute_vwap(df)
        assert len(vwap_series) == 30
        assert not vwap_series.isna().any()
        # On zero volume, VWAP must fall back cleanly to close prices
        for i in range(30):
            assert vwap_series.iloc[i] == closes[i]

    def test_compute_vwap_intermittent_zero_volume(self):
        """Volume is 0 for first 5 bars, positive for next 5, 0 for next 5."""
        dates = pd.date_range("2026-10-26", periods=15, freq="15min")
        closes = [65000.0 + i * 10.0 for i in range(15)]
        volumes = [0.0]*5 + [100.0]*5 + [0.0]*5
        df = pd.DataFrame(
            {
                "open": closes,
                "high": closes,
                "low": closes,
                "close": closes,
                "volume": volumes,
            },
            index=dates,
        )
        vwap_series = compute_vwap(df)
        assert not vwap_series.isna().any()
        # Bars 0-4 have 0 cumulative volume -> equal close
        for i in range(5):
            assert vwap_series.iloc[i] == closes[i]

    def test_extract_candle_summary_zero_vwap_yields_zero_deviation(self):
        df = pd.DataFrame(
            {
                "open": [65000.0]*5,
                "high": [65050.0]*5,
                "low": [64950.0]*5,
                "close": [65000.0]*5,
                "volume": [0.0]*5,
                "vwap": [0.0]*5,
            }
        )
        summary = gate._extract_candle_summary(df, spot=65000.0)
        inds = summary["indicators"]
        assert inds["vwap"] == 65000.0
        assert inds["price_vs_vwap"] == 0.0
        assert inds["vwap_deviation_pct"] == 0.0

    def test_extract_candle_summary_handles_extreme_corrupted_vwap_dislocation(self):
        """If raw vwap is dislocated by > 50% from close (e.g. data feed bug), it resets to close."""
        df = pd.DataFrame(
            {
                "open": [65000.0]*5,
                "high": [65050.0]*5,
                "low": [64950.0]*5,
                "close": [65000.0]*5,
                "volume": [100.0]*5,
                "vwap": [150000.0]*5,  # > 50% deviation corruption
            }
        )
        summary = gate._extract_candle_summary(df, spot=65000.0)
        inds = summary["indicators"]
        assert inds["vwap"] == 65000.0
        assert inds["price_vs_vwap"] == 0.0
        assert inds["vwap_deviation_pct"] == 0.0

    def test_exhaustion_detector_zero_vwap_safety(self):
        df = pd.DataFrame(
            {
                "close": [65000.0]*10,
                "open": [65000.0]*10,
                "high": [65010.0]*10,
                "low": [64990.0]*10,
                "volume": [0.0]*10,
                "vwap": [0.0]*10,
                "rsi": [50.0]*10,
                "bb_pct_b": [0.5]*10,
                "atr": [10.0]*10,
            }
        )
        exh = compute_exhaustion_metrics(df, spot=65000.0, strike=65000.0)
        assert exh["vwap_sigma_distance"] == 0.0
        assert exh["is_vwap_stretched"] is False
        assert exh["exhaustion_severity"] == "NEUTRAL"
        assert exh["actionable_guard"] == "CLEAR"


# ═══════════════════════════════════════════════════════════════════════════
# 3. OVERBOUGHT / OVERSOLD BOUNDARIES & NAMEERROR STRESS TESTS
# ═══════════════════════════════════════════════════════════════════════════

class TestAdversarialOverboughtOversoldBoundaries:
    """Stress tests boundary conditions for overbought/oversold vetoes and NameError avoidance."""

    def _build_test_dossier(self, rsi: float, bb_pct_b: float, adx: float, ema9: float, ema21: float, spot: float = 67500.0):
        return {
            "contract": {
                "asset": "BTC",
                "ticker": "KXBTC15M-TEST",
                "current_spot_price": spot,
                "strike_price": spot - 100.0,  # in-the-money for YES
                "seconds_elapsed_in_15m_candle": 100.0,
                "is_outside_deadzone": True,
            },
            "price_action_and_indicators": {
                "candle_summary": {"upper_wick_pct": 10.0, "lower_wick_pct": 10.0},
                "indicators": {
                    "rsi": rsi,
                    "bb_pct_b": bb_pct_b,
                    "adx": adx,
                    "ema_9": ema9,
                    "ema_21": ema21,
                },
            },
            "kalshi_orderbook": {
                "yes_ask": 0.55,
                "yes_bid": 0.52,
                "no_ask": 0.48,
                "no_bid": 0.45,
            },
            "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 55.0},
            "recent_loss_regime_warnings": [],
        }

    def _call_with_mock_decision(self, dossier, raw_direction="YES", confidence=85.0, allow_pass=True):
        mock_payload = json.dumps({
            "direction": raw_direction,
            "confidence": confidence,
            "playbook": "TREND_EXPANSION",
            "reason": "Test reasoning",
        })
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": mock_payload}]}}]
        }
        with patch("requests.post", return_value=mock_resp):
            return gate._call_gemini_master_decision(dossier, allow_pass=allow_pass)

    def test_overbought_yes_veto_exact_boundary_conditions(self):
        """Condition: rsi_val > 66.0 and bb_pct_b > 0.88 and not (c_ema9 > c_ema21 and adx_val >= 28.0)"""

        # 1. Just below RSI boundary (rsi=66.0, bb=0.90, adx=20) -> should NOT veto
        dossier = self._build_test_dossier(rsi=66.0, bb_pct_b=0.90, adx=20.0, ema9=67000.0, ema21=67000.0)
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "YES"

        # 2. Just above RSI boundary (rsi=66.1, bb=0.90, adx=20) -> MUST veto to PASS
        dossier = self._build_test_dossier(rsi=66.1, bb_pct_b=0.90, adx=20.0, ema9=67000.0, ema21=67000.0)
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "PASS"
        assert "Overbought Exhaustion Veto" in dec["reason"]

        # 3. Just below BB%b boundary (rsi=70.0, bb=0.88, adx=20) -> should NOT veto
        dossier = self._build_test_dossier(rsi=70.0, bb_pct_b=0.88, adx=20.0, ema9=67000.0, ema21=67000.0)
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "YES"

        # 4. Just above BB%b boundary (rsi=70.0, bb=0.881, adx=20) -> MUST veto to PASS
        dossier = self._build_test_dossier(rsi=70.0, bb_pct_b=0.881, adx=20.0, ema9=67000.0, ema21=67000.0)
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "PASS"
        assert "Overbought Exhaustion Veto" in dec["reason"]

    def test_overbought_yes_explosive_trend_bypass_boundary(self):
        """Bypass requires BOTH: c_ema9 > c_ema21 AND adx_val >= 28.0"""

        # Case A: ADX = 28.0 and ema9 > ema21 (67600 > 67400) -> BYPASSES veto, YES permitted
        dossier = self._build_test_dossier(rsi=72.0, bb_pct_b=0.92, adx=28.0, ema9=67600.0, ema21=67400.0)
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "YES"

        # Case B: ADX = 27.9 (just below) and ema9 > ema21 -> MUST VETO to PASS
        dossier = self._build_test_dossier(rsi=72.0, bb_pct_b=0.92, adx=27.9, ema9=67600.0, ema21=67400.0)
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "PASS"
        assert "Overbought Exhaustion Veto" in dec["reason"]

        # Case C: ADX = 35.0 (high) but ema9 == ema21 (not strictly greater) -> MUST VETO to PASS
        dossier = self._build_test_dossier(rsi=72.0, bb_pct_b=0.92, adx=35.0, ema9=67500.0, ema21=67500.0)
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "PASS"
        assert "Overbought Exhaustion Veto" in dec["reason"]

        # Case D: ADX = 35.0 (high) but ema9 < ema21 (downtrend) -> MUST VETO to PASS
        dossier = self._build_test_dossier(rsi=72.0, bb_pct_b=0.92, adx=35.0, ema9=67400.0, ema21=67600.0)
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "PASS"
        assert "Overbought Exhaustion Veto" in dec["reason"]

    def test_overbought_loss_guard_warning_bypass_branch_and_logging(self):
        """Tests the secondary branch where loss_warnings has a YES overbought warning."""
        dossier = self._build_test_dossier(rsi=72.0, bb_pct_b=0.70, adx=30.0, ema9=67600.0, ema21=67400.0)
        dossier["recent_loss_regime_warnings"] = [
            {"blocked_side": "YES", "rsi_threshold": 65.0, "reason": "Loss Guard Overbought Veto"}
        ]

        # Case A: explosive trend (adx=30 >= 28 and ema9 > ema21) -> bypasses loss warning, keeps YES
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "YES"

        # Case B: non-explosive trend (adx=22 < 28) -> blocked by loss warning, vetoes to PASS
        dossier["price_action_and_indicators"]["indicators"]["adx"] = 22.0
        dec = self._call_with_mock_decision(dossier, raw_direction="YES")
        assert dec["direction"] == "PASS"
        assert "Loss Guard Overbought Veto" in dec["reason"]

    def test_oversold_no_veto_boundaries(self):
        """Condition: direction == 'NO' and rsi_val < 34.0 and bb_pct_b < 0.12 and adx_val < 28.0"""
        spot = 67000.0
        dossier = {
            "contract": {
                "asset": "BTC",
                "ticker": "KXBTC15M-TEST",
                "current_spot_price": spot,
                "strike_price": spot + 100.0,  # in-the-money for NO
                "seconds_elapsed_in_15m_candle": 100.0,
                "is_outside_deadzone": True,
            },
            "price_action_and_indicators": {
                "indicators": {
                    "rsi": 33.9,
                    "bb_pct_b": 0.11,
                    "adx": 25.0,
                    "ema_9": spot,
                    "ema_21": spot,
                },
            },
            "kalshi_orderbook": {
                "yes_ask": 0.45,
                "yes_bid": 0.42,
                "no_ask": 0.55,
                "no_bid": 0.52,
            },
            "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 45.0},
            "recent_loss_regime_warnings": [],
        }

        # Case 1: Oversold extreme with low ADX -> VETO to PASS
        dec = self._call_with_mock_decision(dossier, raw_direction="NO")
        assert dec["direction"] == "PASS"
        assert "Oversold Exhaustion Veto" in dec["reason"]

        # Case 2: Oversold extreme with high ADX >= 28.0 (strong downtrend momentum) -> NO permitted
        dossier["price_action_and_indicators"]["indicators"]["adx"] = 29.0
        dec = self._call_with_mock_decision(dossier, raw_direction="NO")
        assert dec["direction"] == "NO"

    def test_missing_and_corrupt_indicators_keys_zero_name_error(self):
        """Completely strips indicators dict or sets values to None to verify no NameError occurs."""
        corrupt_dossiers = [
            # 1. Missing indicators key entirely
            {"contract": {"asset": "BTC", "current_spot_price": 67000.0, "strike_price": 66900.0}},
            # 2. None indicators
            {"contract": {"asset": "BTC", "current_spot_price": 67000.0, "strike_price": 66900.0}, "price_action_and_indicators": None},
            # 3. All indicators None
            {
                "contract": {"asset": "BTC", "current_spot_price": 67000.0, "strike_price": 66900.0},
                "price_action_and_indicators": {
                    "indicators": {"rsi": None, "bb_pct_b": None, "adx": None, "ema_9": None, "ema_21": None}
                },
            },
        ]

        for i, cd in enumerate(corrupt_dossiers):
            # Must evaluate without NameError or UnboundLocalError
            dec = self._call_with_mock_decision(cd, raw_direction="YES")
            assert isinstance(dec, dict)
            assert dec["direction"] in ("YES", "NO", "PASS")


# ═══════════════════════════════════════════════════════════════════════════
# 4. EVERY-INTERVAL MODE TIEBREAKER EMPIRICAL STRESS
# ═══════════════════════════════════════════════════════════════════════════

class TestAdversarialEveryIntervalTieBreaker:
    """Stress tests Every-Interval zero-pass guarantees under conflicting signals."""

    def test_tiebreaker_positive_confluence_forces_yes(self):
        dossier = {
            "contract": {
                "asset": "BTC",
                "ticker": "KXBTC15M-TEST",
                "current_spot_price": 67000.0,
                "strike_price": 67000.0,
                "seconds_elapsed_in_15m_candle": 100.0,
            },
            "price_action_and_indicators": {
                "candle_summary": {"upper_wick_pct": 10.0, "lower_wick_pct": 10.0},
                "indicators": {"rsi": 50.0, "adx": 20.0, "bb_pct_b": 0.5},
            },
            "directional_confluence_score": {
                "score": 2.2,  # >= +2.0 threshold
                "recommended_side": "yes",
                "factors": ["Bullish Orderbook", "Positive CVD"],
            },
            "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 50.0},
        }

        mock_payload = json.dumps({"direction": "PASS", "confidence": 50.0, "reason": "Neutral"})
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": mock_payload}]}}]}

        with patch("requests.post", return_value=mock_resp):
            dec = gate._call_gemini_master_decision(dossier, allow_pass=False)

        assert dec["direction"] == "YES"
        assert "Every-Interval Confluence Tiebreaker" in dec["reason"]
        assert "score=+2.20 forces YES" in dec["reason"]
        assert "Neutral" in dec["reason"]

    def test_tiebreaker_negative_confluence_forces_no(self):
        dossier = {
            "contract": {
                "asset": "BTC",
                "ticker": "KXBTC15M-TEST",
                "current_spot_price": 67000.0,
                "strike_price": 67000.0,
                "seconds_elapsed_in_15m_candle": 100.0,
            },
            "price_action_and_indicators": {
                "candle_summary": {"upper_wick_pct": 10.0, "lower_wick_pct": 10.0},
                "indicators": {"rsi": 50.0, "adx": 20.0, "bb_pct_b": 0.5},
            },
            "directional_confluence_score": {
                "score": -2.5,  # <= -2.0 threshold
                "recommended_side": "no",
                "factors": ["Bearish Orderbook", "Negative CVD"],
            },
            "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 50.0},
        }

        mock_payload = json.dumps({"direction": "PASS", "confidence": 50.0, "reason": "Neutral"})
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": mock_payload}]}}]}

        with patch("requests.post", return_value=mock_resp):
            dec = gate._call_gemini_master_decision(dossier, allow_pass=False)

        assert dec["direction"] == "NO"
        assert "Every-Interval Confluence Tiebreaker" in dec["reason"]
        assert "score=-2.50 forces NO" in dec["reason"]
        assert "Neutral" in dec["reason"]

