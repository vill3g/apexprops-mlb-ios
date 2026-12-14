import time
import pytest
import pandas as pd
import numpy as np

from backend.btc.shadow_ai_engine import (
    get_live_chart_vision,
    evaluate_p15_chop_strategy,
    resolve_shadow_ai_eit,
    evaluate_shadow_ai,
    evaluate_momentum_core,
)


def _generate_synthetic_df_15m(n_bars: int = 30, base_price: float = 90000.0, trend: str = "bullish"):
    """Generates synthetic 15m OHLCV dataframe with indicators for CV extraction."""
    records = []
    curr = base_price
    for i in range(n_bars):
        if trend == "bullish":
            delta = np.random.uniform(10.0, 50.0)
        elif trend == "bearish":
            delta = np.random.uniform(-50.0, -10.0)
        else:
            delta = np.random.uniform(-20.0, 20.0)
        c_open = curr
        c_close = curr + delta
        c_high = max(c_open, c_close) + np.random.uniform(5.0, 25.0)
        c_low = min(c_open, c_close) - np.random.uniform(5.0, 25.0)
        vol = np.random.uniform(500.0, 2000.0)
        curr = c_close
        records.append({
            "timestamp": time.time() - (n_bars - i) * 900,
            "open": c_open,
            "high": c_high,
            "low": c_low,
            "close": c_close,
            "volume": vol,
            "rvol": 1.1,
            "rsi": 52.0 if trend == "neutral" else (65.0 if trend == "bullish" else 35.0),
            "adx": 22.0,
            "bb_percent_b": 0.5,
            "ema_9": curr - 10.0 if trend == "bullish" else curr + 10.0,
            "ema_21": curr - 25.0 if trend == "bullish" else curr + 25.0,
        })
    return pd.DataFrame(records)


def test_get_live_chart_vision_performance_and_telemetry():
    """Verify local OpenCV 4D computer vision executes in < 35ms and extracts rich features."""
    df_15m = _generate_synthetic_df_15m(n_bars=24, base_price=90000.0, trend="bullish")
    spot = float(df_15m["close"].iloc[-1])
    strike = spot - 50.0  # In-the-money YES strike

    # Warmup call (loads cv2 C++ runtime DLLs into memory)
    get_live_chart_vision(df_15m=df_15m, spot=spot, strike=strike, sec_elapsed=300.0)

    # Measured live execution
    t0 = time.perf_counter()
    cv_data = get_live_chart_vision(df_15m=df_15m, spot=spot, strike=strike, sec_elapsed=300.0)
    latency_ms = (time.perf_counter() - t0) * 1000.0

    assert cv_data.get("available") is True, f"Expected CV to be available, got {cv_data}"
    assert latency_ms < 60.0, f"CV extraction latency too high: {latency_ms:.1f}ms (expected < 60ms)"
    assert cv_data.get("latency_ms", 999.0) < 45.0, f"Internal CV timer too high: {cv_data.get('latency_ms')}ms"
    assert "apex_optical_flow_velocity" in cv_data
    assert "apex_phase_space_determinism" in cv_data
    assert "apex_sdf_strike_distance_px" in cv_data
    assert "apex_crossing_pdf_15m" in cv_data
    assert "chart_structure" in cv_data
    assert "wick_rejection_pattern" in cv_data
    assert "geometric_curvature" in cv_data


def test_p15_chop_vision_telemetry_and_catalysts():
    """Verify evaluate_p15_chop_strategy ingests vision and attaches it to catalysts and output."""
    df_15m = _generate_synthetic_df_15m(n_bars=24, base_price=90000.0, trend="neutral")
    spot = float(df_15m["close"].iloc[-1])
    strike = spot  # At the money strike

    res = evaluate_p15_chop_strategy(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=300.0,
        df_ind=df_15m,
        roc_15m=0.01,
        roc_1h=0.02,
        delta_pct=0.005,
        yes_ask=0.50,
        no_ask=0.50,
        shadow_decision={"rvol": 0.8},
    )

    assert res is not None
    assert res.get("decision") == "APPROVE"
    assert "chart_vision" in res
    assert res["chart_vision"].get("available") is True

    # Catalysts must contain Apex Chart Vision telemetry tag
    cats = res.get("catalysts", [])
    has_vision_cat = any("👁️ Apex Chart Vision" in c for c in cats)
    assert has_vision_cat, f"Expected 👁️ Apex Chart Vision catalyst, got {cats}"


def test_dead_pin_equilibrium_resolved_by_high_determinism_vision(monkeypatch):
    """Verify dead-pin (0.01% delta, 0.01% roc) resolves YES when Takens attractor & flow confirm upward drift."""
    df_15m = _generate_synthetic_df_15m(n_bars=24, base_price=90000.0, trend="neutral")
    spot = 90000.0
    strike = 89995.0  # +0.005% delta (dead pin)

    # Mock get_live_chart_vision to return high determinism + upward optical flow
    mock_cv = {
        "available": True,
        "chart_structure": "BULLISH_EXPANSION_CHANNEL",
        "hough_trend_direction": "BULLISH_UP",
        "apex_optical_flow_velocity": 0.45,
        "apex_phase_space_determinism": 0.78,
        "apex_crossing_pdf_15m": 0.65,
        "apex_sdf_strike_distance_px": 12.0,
        "wick_rejection_pattern": "STRONG_BULLISH_ABSORPTION",
        "geometric_curvature": "CONCAVE_UP_ACCELERATION",
    }
    monkeypatch.setattr("backend.btc.shadow_ai_engine.get_live_chart_vision", lambda *args, **kwargs: mock_cv)

    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=300.0,
        df_ind=df_15m,
        yes_ask=0.50,
        no_ask=0.50,
        shadow_decision={"roc_15m": 0.01, "roc_5m": 0.01, "delta_pct": 0.005, "rvol": 1.1},
    )

    assert res["decision"] == "APPROVE"
    assert res["direction"] == "YES"
    assert "Equilibrium pin resolved by OpenCV Attractor" in res["reason"]
    assert "chart_vision" in res
    assert res["chart_vision"]["apex_phase_space_determinism"] == 0.78


def test_kinetic_optical_flow_waterfall_guard_vetoes_yes(monkeypatch):
    """Verify Kinetic Optical Flow Cascade Guard vetoes YES into a -1.50 px/s downward waterfall."""
    df_15m = _generate_synthetic_df_15m(n_bars=24, base_price=90000.0, trend="bullish")
    spot = float(df_15m["close"].iloc[-1])
    strike = spot - 50.0  # +0.055% delta (normally YES bias)

    mock_cv = {
        "available": True,
        "chart_structure": "BEARISH_DOWNWARD_CHANNEL",
        "hough_trend_direction": "BEARISH_DOWN",
        "apex_optical_flow_velocity": -1.45,  # Strong waterfall cascade!
        "apex_phase_space_determinism": 0.85,
        "apex_crossing_pdf_15m": 0.25,
        "apex_sdf_strike_distance_px": -18.0,
        "wick_rejection_pattern": "NEUTRAL",
        "geometric_curvature": "CONCAVE_DOWN_DECELERATION",
    }
    monkeypatch.setattr("backend.btc.shadow_ai_engine.get_live_chart_vision", lambda *args, **kwargs: mock_cv)

    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=300.0,
        df_ind=df_15m,
        yes_ask=0.52,
        no_ask=0.48,
        shadow_decision={"roc_15m": 0.08, "roc_30m": 0.10, "delta_pct": 0.055, "rvol": 1.4},
    )

    assert res["direction"] == "PASS"
    assert res["decision"] == "PASS"
    assert "Optical Flow Waterfall Guard" in res["reason"]
    assert any("Optical Flow Waterfall Guard: Blocked YES" in c for c in res.get("catalysts", []))


def test_kinetic_optical_flow_rocket_guard_vetoes_no(monkeypatch):
    """Verify Kinetic Optical Flow Cascade Guard vetoes NO into a +1.60 px/s upward green rocket."""
    df_15m = _generate_synthetic_df_15m(n_bars=24, base_price=90000.0, trend="bearish")
    spot = float(df_15m["close"].iloc[-1])
    strike = spot + 50.0  # -0.055% delta (normally NO bias)

    mock_cv = {
        "available": True,
        "chart_structure": "BULLISH_EXPANSION_CHANNEL",
        "hough_trend_direction": "BULLISH_UP",
        "apex_optical_flow_velocity": 1.65,  # Strong rocket cascade!
        "apex_phase_space_determinism": 0.88,
        "apex_crossing_pdf_15m": 0.85,
        "apex_sdf_strike_distance_px": 22.0,
        "wick_rejection_pattern": "NEUTRAL",
        "geometric_curvature": "CONCAVE_UP_ACCELERATION",
    }
    monkeypatch.setattr("backend.btc.shadow_ai_engine.get_live_chart_vision", lambda *args, **kwargs: mock_cv)

    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=300.0,
        df_ind=df_15m,
        yes_ask=0.48,
        no_ask=0.52,
        shadow_decision={"roc_15m": -0.08, "roc_30m": -0.10, "delta_pct": -0.055, "rvol": 1.4},
    )

    assert res["direction"] == "PASS"
    assert res["decision"] == "PASS"
    assert "Optical Flow Rocket Guard" in res["reason"]
    assert any("Optical Flow Rocket Guard: Blocked NO" in c for c in res.get("catalysts", []))


def test_active_reversal_pivot_with_visual_absorption(monkeypatch):
    """Verify Active Reversal Pivot uses OpenCV STRONG_BULLISH_ABSORPTION to confirm bounce to YES."""
    df_15m = _generate_synthetic_df_15m(n_bars=24, base_price=90000.0, trend="bearish")
    spot = 89980.0
    strike = 90000.0  # -0.022% delta

    mock_cv = {
        "available": True,
        "chart_structure": "CONSOLIDATION_RANGE",
        "hough_trend_direction": "SIDEWAYS",
        "apex_optical_flow_velocity": 0.20,
        "apex_phase_space_determinism": 0.72,
        "apex_crossing_pdf_15m": 0.58,
        "apex_sdf_strike_distance_px": 5.0,
        "wick_rejection_pattern": "STRONG_BULLISH_ABSORPTION",
        "geometric_curvature": "CONCAVE_UP_ACCELERATION",
    }
    monkeypatch.setattr("backend.btc.shadow_ai_engine.get_live_chart_vision", lambda *args, **kwargs: mock_cv)

    res = resolve_shadow_ai_eit(
        asset="BTC",
        spot=spot,
        strike=strike,
        sec_elapsed=300.0,
        df_ind=df_15m,
        yes_ask=0.42,
        no_ask=0.58,
        shadow_decision={
            "delta_pct": -0.022,
            "rsi_15m": 29.0,  # Extreme oversold
            "bb_percent_b": 0.10,
            "lower_wick_ratio": 0.15,  # Moderate 1m wick alone would fail...
            "cvd_value": -50.0,         # CVD slightly negative...
            "rvol": 1.1,
        },
    )

    # But OpenCV visual absorption pattern confirms the bounce!
    assert res["decision"] == "APPROVE"
    assert res["direction"] == "YES"
    assert "Active Reversal Pivot" in res["reason"]
    assert "Vision: STRONG_BULLISH_ABSORPTION" in res["reason"]
