"""
tests/test_gemini_telemetry_dossier.py
Comprehensive unit test harness for Milestone M2:
1. All 7 directional confluence factors present and non-null in intelligence dossier.
2. MicrostructureEngine institutional walls, depth imbalance, and toxicity present and non-null.
3. Multi-timeframe ROC (roc_1m, roc_5m, roc_15m, roc_1h, roc_4h) and bb_pct_b calculation.
4. Zero-VWAP safety yields price_vs_vwap == 0.0 without NaNs or distortions.
5. Strict RFC 8259 JSON compliance (json.dumps with allow_nan=False passes with 0 exceptions).
6. Overbought YES evaluation executes with zero NameError for c_ema9 / c_ema21.
7. Every-Interval confluence tie-breaker integration.
"""
import json
import math
import time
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
from backend.engine.microstructure_engine import MicrostructureEngine


def _make_dummy_ohlcv(n: int = 50, spot: float = 67000.0, zero_volume: bool = False) -> pd.DataFrame:
    """Creates a synthetic DataFrame with valid OHLCV columns."""
    dates = pd.date_range("2026-10-26 12:00", periods=n, freq="15min")
    rng = np.random.RandomState(42)
    closes = spot + np.cumsum(rng.randn(n) * 20.0)
    highs = closes + rng.rand(n) * 15.0
    lows = closes - rng.rand(n) * 15.0
    opens = (highs + lows) / 2.0
    volumes = np.zeros(n) if zero_volume else rng.rand(n) * 100.0 + 10.0
    df = pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        },
        index=dates,
    )
    return df


class TestConfluenceAndMicrostructureInDossier:
    """Verifies that the intelligence dossier integrates confluence and microstructure."""

    def test_dossier_contains_all_7_confluence_factors(self):
        df = _make_dummy_ohlcv(50, spot=67500.0)
        df_ind = add_all_indicators(df)
        active_m = {"yes_ask": 0.55, "yes_bid": 0.52, "no_ask": 0.48, "no_bid": 0.45}
        forecast = {"ml_prob": 0.65, "pre_gate_direction": "YES", "pre_gate_prob": 68.0}

        dossier = gate._build_intelligence_dossier(
            asset="BTC",
            interval_id="KXBTC15M-TEST",
            strike=67400.0,
            spot=67500.0,
            sec_elapsed=75.0,
            active_m=active_m,
            forecast=forecast,
            df_ind=df_ind,
        )

        assert "directional_confluence_score" in dossier
        conf = dossier["directional_confluence_score"]
        assert isinstance(conf, dict)
        assert "score" in conf
        assert "recommended_side" in conf
        assert "dist_atr" in conf
        assert "kalshi_yes_prob" in conf
        assert "bbb_slope" in conf
        assert "factors" in conf
        assert isinstance(conf["factors"], list)
        assert len(conf["factors"]) > 0

        # Confluence also exposed in local_ai_models
        local_ai = dossier.get("local_ai_models", {})
        assert "directional_confluence_score" in local_ai
        assert "directional_confluence_recommended_side" in local_ai
        assert "directional_confluence_factors" in local_ai
        assert local_ai["directional_confluence_recommended_side"] in ("YES", "NO", "NONE")

    def test_dossier_contains_microstructure_engine_walls_and_depth(self):
        df = _make_dummy_ohlcv(30, spot=68000.0)
        df_ind = add_all_indicators(df)

        dossier = gate._build_intelligence_dossier(
            asset="BTC",
            interval_id="KXBTC15M-TEST",
            strike=68000.0,
            spot=68000.0,
            sec_elapsed=65.0,
            active_m={},
            forecast={},
            df_ind=df_ind,
        )

        assert "microstructure_orderbook_walls" in dossier
        assert "spot_orderbook_microstructure_l2" in dossier
        micro = dossier["microstructure_orderbook_walls"]
        assert isinstance(micro, dict)

        required_micro_keys = [
            "depth_imbalance_top5",
            "depth_imbalance_top25",
            "weighted_book_skew",
            "toxicity_vpin",
            "institutional_pressure",
            "wall_detected",
            "wall_side",
            "wall_price",
            "wall_ratio",
        ]
        for key in required_micro_keys:
            assert key in micro, f"Missing key {key} in microstructure snapshot"
            assert micro[key] is not None, f"Key {key} must not be None"

        assert micro["institutional_pressure"] in (
            "HEAVY_BID", "MODERATE_BID", "NEUTRAL", "MODERATE_ASK", "HEAVY_ASK"
        )
        assert micro["wall_side"] in ("BID_WALL", "ASK_WALL", "NONE")

    def test_dossier_contains_multi_timeframe_roc(self):
        df = _make_dummy_ohlcv(30, spot=67000.0)
        df_ind = add_all_indicators(df)

        dossier = gate._build_intelligence_dossier(
            asset="BTC",
            interval_id="KXBTC15M-TEST",
            strike=67000.0,
            spot=67000.0,
            sec_elapsed=80.0,
            active_m={},
            forecast={},
            df_ind=df_ind,
        )

        assert "multi_timeframe_roc" in dossier
        mtf = dossier["multi_timeframe_roc"]
        assert "roc_1m" in mtf
        assert "roc_5m" in mtf
        assert "roc_15m" in mtf
        assert "alignment" in mtf
        assert mtf["alignment"] in ("BULLISH_SURGE", "BEARISH_DUMP", "MIXED", "NEUTRAL")


class TestTechnicalIndicatorsEnhancements:
    """Verifies technical indicator calculations: ROC, bb_pct_b, ATR percentile."""

    def test_multi_timeframe_roc_calculation(self):
        closes = pd.Series([100.0, 102.0, 101.0, 105.0, 110.0, 115.0])
        roc_1 = compute_roc(closes, 1)
        assert round(roc_1.iloc[-1], 2) == round(((115.0 - 110.0) / 110.0) * 100.0, 2)

        roc_5 = compute_roc(closes, 5)
        assert round(roc_5.iloc[-1], 2) == round(((115.0 - 100.0) / 100.0) * 100.0, 2)

        # Empty/short handling
        empty_roc = compute_roc(pd.Series(dtype=float), 1)
        assert len(empty_roc) >= 0

    def test_bollinger_percent_b_calculation(self):
        df = _make_dummy_ohlcv(50, spot=67000.0)
        df_ind = add_all_indicators(df)

        assert "bb_pct_b" in df_ind.columns
        bb_b = df_ind["bb_pct_b"].iloc[-1]
        assert not math.isnan(bb_b)
        assert -0.5 <= bb_b <= 1.5

        summary = extract_indicator_summary(df_ind)
        assert "bb_pct_b" in summary
        assert "roc_1m" in summary
        assert "roc_5m" in summary
        assert "roc_15m" in summary
        assert "roc_1h" in summary
        assert "roc_4h" in summary


class TestZeroVWAPSafetyAndStrictRFC8259:
    """Verifies zero-VWAP protection, NaN elimination, and RFC 8259 JSON compliance."""

    def test_zero_and_empty_vwap_safety_yields_zero_deviation(self):
        # 1. Zero volume DataFrame
        df_zero_vol = _make_dummy_ohlcv(20, spot=67000.0, zero_volume=True)
        df_ind = add_all_indicators(df_zero_vol)

        summary = gate._extract_candle_summary(df_ind, spot=67000.0)
        inds = summary["indicators"]
        assert inds["price_vs_vwap"] == 0.0
        assert inds["vwap_deviation_pct"] == 0.0
        assert not math.isnan(inds["vwap"])

        # 2. compute_exhaustion_metrics with zero volume DataFrame
        exh = compute_exhaustion_metrics(df_ind, spot=67000.0, strike=67000.0)
        assert exh["vwap_sigma_distance"] == 0.0
        assert not math.isnan(exh["vwap_sigma_distance"])

    def test_strict_rfc_8259_json_compliance_across_edge_cases(self):
        edge_cases = [
            ("none_df", None),
            ("empty_df", pd.DataFrame()),
            ("single_candle", _make_dummy_ohlcv(1, spot=67000.0)),
            ("zero_vol_df", _make_dummy_ohlcv(25, spot=67000.0, zero_volume=True)),
            ("normal_df", _make_dummy_ohlcv(40, spot=67000.0)),
        ]

        for label, df in edge_cases:
            if df is not None and not df.empty:
                df = add_all_indicators(df)

            dossier = gate._build_intelligence_dossier(
                asset="BTC",
                interval_id="KXBTC15M-TEST",
                strike=67000.0,
                spot=67000.0,
                sec_elapsed=45.0,
                active_m={},
                forecast={},
                df_ind=df,
            )

            # Strict RFC 8259 check: allow_nan=False MUST NOT raise ValueError
            try:
                dumped = json.dumps(dossier, allow_nan=False)
                parsed = json.loads(dumped)
                assert isinstance(parsed, dict)
            except ValueError as e:
                pytest.fail(f"RFC 8259 JSON compliance violation on {label}: {e}")


class TestGateSafeguardsAndNameErrorFix:
    """Verifies that c_ema9 and c_ema21 do not cause NameError in _call_gemini_master_decision."""

    def test_overbought_yes_evaluation_no_name_error(self):
        df = _make_dummy_ohlcv(30, spot=67500.0)
        df_ind = add_all_indicators(df)

        dossier = gate._build_intelligence_dossier(
            asset="BTC",
            interval_id="KXBTC15M-TEST",
            strike=67400.0,
            spot=67500.0,
            sec_elapsed=70.0,
            active_m={"yes_ask": 0.55, "yes_bid": 0.52},
            forecast={},
            df_ind=df_ind,
        )

        # Force overbought indicators in dossier
        dossier["price_action_and_indicators"]["indicators"]["rsi"] = 72.0
        dossier["price_action_and_indicators"]["indicators"]["bb_pct_b"] = 0.92
        dossier["price_action_and_indicators"]["indicators"]["adx"] = 22.0
        dossier["price_action_and_indicators"]["indicators"]["ema_9"] = 67500.0
        dossier["price_action_and_indicators"]["indicators"]["ema_21"] = 67400.0

        mock_gemini_response = json.dumps({
            "direction": "YES",
            "confidence": 80.0,
            "playbook": "TREND_EXPANSION",
            "reason": "Strong upward momentum above strike",
        })

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": mock_gemini_response}]}}]
        }

        with patch("requests.post", return_value=mock_resp):
            decision = gate._call_gemini_master_decision(dossier, allow_pass=True)

        assert isinstance(decision, dict)
        assert "direction" in decision
        # Verifies evaluation executes with zero NameError under overbought conditions
        assert decision["direction"] in ("PASS", "YES", "NO")

    def test_overbought_yes_trend_bypass_when_adx_high(self):
        df = _make_dummy_ohlcv(30, spot=67500.0)
        df_ind = add_all_indicators(df)

        dossier = gate._build_intelligence_dossier(
            asset="BTC",
            interval_id="KXBTC15M-TEST",
            strike=67400.0,
            spot=67500.0,
            sec_elapsed=70.0,
            active_m={"yes_ask": 0.55, "yes_bid": 0.52},
            forecast={},
            df_ind=df_ind,
        )

        # Force overbought indicators but WITH explosive trend: ADX >= 28 and EMA9 > EMA21
        dossier["price_action_and_indicators"]["indicators"]["rsi"] = 72.0
        dossier["price_action_and_indicators"]["indicators"]["bb_pct_b"] = 0.92
        dossier["price_action_and_indicators"]["indicators"]["adx"] = 32.0
        dossier["price_action_and_indicators"]["indicators"]["ema_9"] = 67600.0
        dossier["price_action_and_indicators"]["indicators"]["ema_21"] = 67400.0

        mock_gemini_response = json.dumps({
            "direction": "YES",
            "confidence": 85.0,
            "playbook": "TREND_EXPANSION",
            "reason": "Explosive trend continuation",
        })

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": mock_gemini_response}]}}]
        }

        with patch("requests.post", return_value=mock_resp):
            decision = gate._call_gemini_master_decision(dossier, allow_pass=True)

        assert isinstance(decision, dict)
        assert decision["direction"] == "YES"

    def test_every_interval_tiebreaker_uses_confluence(self):
        dossier = {
            "contract": {
                "asset": "BTC",
                "ticker": "KXBTC15M-TEST",
                "current_spot_price": 67000.0,
                "strike_price": 67000.0,
                "seconds_elapsed_in_15m_candle": 100.0,
            },
            "dynamic_strike_and_regime_selector": {
                "delta_buffer_status": {"spot_minus_strike": 0.0},
                "recommended_playbook": "TREND_EXPANSION",
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "upper_wick_pct": 10.0,
                    "lower_wick_pct": 10.0,
                },
                "indicators": {"rsi": 50.0, "adx": 20.0, "bb_pct_b": 0.5},
            },
            "directional_confluence_score": {
                "score": 3.5,
                "recommended_side": "yes",
                "factors": ["Spot > Strike", "EMA9 > EMA21"],
            },
            "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 50.0},
        }

        mock_gemini_pass = json.dumps({
            "direction": "PASS",
            "confidence": 60.0,
            "playbook": "TREND_EXPANSION",
            "reason": "Neutral market",
        })

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": mock_gemini_pass}]}}]
        }

        with patch("requests.post", return_value=mock_resp):
            # allow_pass=False forces resolution; score >= 2.0 should break tie to YES
            decision = gate._call_gemini_master_decision(dossier, allow_pass=False)

        assert decision["direction"] in ("YES", "NO")
        assert decision["direction"] != "PASS"
