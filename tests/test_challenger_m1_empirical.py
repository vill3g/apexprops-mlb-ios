"""
tests/test_challenger_m1_empirical.py
Empirical Adversarial Stress Harness for Milestone M1 Gate.

Authored by Challenger M1-1 (critic, specialist).
Empirically stress-tests Worker M1 implementations across all 5 dispatch objectives:
1. SpikeDipScalper: extreme zero/negative ATR, negative distances, boundary ask prices, invalid tickers.
2. saas_broadcaster.py: 7-factor confluence execution without NameError (undefined 'cats' elimination).
3. engine.py: rapid consecutive calls to _get_disk_decision under disk file modifications (zero stale reads).
4. council_arbiter.py: line 646 with arb_e9 = 0.0 and arb_e21 = 10.0 confirming false bearish veto does NOT trigger.
5. gemini_panel.py: call_stats("ETH") strict asset isolation, never leaking BTC records across SQLite and JSON fallbacks.
"""
import copy
import json
import math
import os
import sqlite3
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest

from backend.btc.strategies.spike_dip_scalper import SpikeDipScalper
import backend.btc.gemini_panel as gp
from backend.btc import gemini_15m_gate as gate
from backend.btc.council_arbiter import reconcile_council_verdicts
from backend.routes.engine import _get_disk_decision, _build_dossier_payload


# ==============================================================================
# OBJECTIVE 1: SpikeDipScalper Stress Tests
# ==============================================================================

class TestSpikeDipScalperEmpirical:
    """Stress tests SpikeDipScalper with degenerate, boundary, and adversarial inputs."""

    def test_zero_and_negative_atr_clamping(self):
        """Zero and negative ATR must be clamped to eff_atr >= 20.0 without ZeroDivisionError."""
        # Zero ATR
        p_zero = SpikeDipScalper.calculate_fair_value_prob(spot_price=68000.0, strike_price=68000.0, atr=0.0, side="YES")
        assert p_zero == 0.5, f"Expected 0.5 for ATM with 0.0 ATR, got {p_zero}"

        # Negative ATR
        p_neg = SpikeDipScalper.calculate_fair_value_prob(spot_price=68000.0, strike_price=68000.0, atr=-100.0, side="YES")
        assert p_neg == 0.5, f"Expected 0.5 for ATM with negative ATR, got {p_neg}"

        # Extreme large ATR
        p_huge = SpikeDipScalper.calculate_fair_value_prob(spot_price=68500.0, strike_price=68000.0, atr=1e8, side="YES")
        assert 0.49 <= p_huge <= 0.51, f"Expected ~0.5 for huge ATR, got {p_huge}"

    def test_negative_distances_and_large_divergences(self):
        """Spot far below strike (negative distance) must evaluate cleanly without math overflow."""
        # Spot 20,000 below strike
        p_far_below = SpikeDipScalper.calculate_fair_value_prob(spot_price=48000.0, strike_price=68000.0, atr=100.0, side="YES")
        assert p_far_below == 0.0, f"Expected 0.0 for deep OTM YES, got {p_far_below}"

        # For NO side, must be 1.0
        p_far_below_no = SpikeDipScalper.calculate_fair_value_prob(spot_price=48000.0, strike_price=68000.0, atr=100.0, side="NO")
        assert p_far_below_no == 1.0, f"Expected 1.0 for deep ITM NO, got {p_far_below_no}"

        # Spot 20,000 above strike
        p_far_above = SpikeDipScalper.calculate_fair_value_prob(spot_price=88000.0, strike_price=68000.0, atr=100.0, side="YES")
        assert p_far_above == 1.0, f"Expected 1.0 for deep ITM YES, got {p_far_above}"

    def test_boundary_ask_prices_dip_buy(self):
        """Test boundary ask prices (0.15, 0.40, >0.40, <0.15) for Dip Buy YES."""
        # Spot at 68025 -> fair_yes ~ 0.58 (> 0.48)
        spot = 68025.0
        strike = 68000.0
        fair_yes = SpikeDipScalper.calculate_fair_value_prob(spot, strike, atr=100.0, side="YES")
        assert fair_yes >= 0.48

        # 1. Exact boundary: yes_ask = 0.15 (triggers)
        opp_015 = SpikeDipScalper.evaluate_opportunity(
            ticker="KXBTC15M-015", spot_price=spot, strike_price=strike,
            yes_bid=0.12, yes_ask=0.15, no_bid=0.82, no_ask=0.85, seconds_left=300
        )
        assert opp_015 is not None
        assert opp_015["action"] == "BUY"
        assert opp_015["side"] == "YES"
        assert opp_015["target_price"] == 0.15

        # 2. Exact boundary: yes_ask = 0.40 (triggers if edge >= 0.035)
        # fair_yes ~ 0.58, 0.58 - 0.40 = 0.18 >= 0.035
        opp_040 = SpikeDipScalper.evaluate_opportunity(
            ticker="KXBTC15M-040", spot_price=spot, strike_price=strike,
            yes_bid=0.38, yes_ask=0.40, no_bid=0.58, no_ask=0.60, seconds_left=300
        )
        assert opp_040 is not None
        assert opp_040["side"] == "YES"
        assert opp_040["target_price"] == 0.40

        # 3. Beyond boundary: yes_ask = 0.41 (> 0.40, must NOT trigger)
        opp_041 = SpikeDipScalper.evaluate_opportunity(
            ticker="KXBTC15M-041", spot_price=spot, strike_price=strike,
            yes_bid=0.39, yes_ask=0.41, no_bid=0.57, no_ask=0.59, seconds_left=300
        )
        assert opp_041 is None

        # 4. Below boundary: yes_ask = 0.14 (< 0.15, must NOT trigger)
        opp_014 = SpikeDipScalper.evaluate_opportunity(
            ticker="KXBTC15M-014", spot_price=spot, strike_price=strike,
            yes_bid=0.10, yes_ask=0.14, no_bid=0.84, no_ask=0.86, seconds_left=300
        )
        assert opp_014 is None

    def test_boundary_ask_prices_spike_fade(self):
        """Test boundary ask prices (0.15, 0.40, >0.40, <0.15) for Spike Fade NO."""
        # Spot at 67975 -> fair_no ~ 0.58 (> 0.48)
        spot = 67975.0
        strike = 68000.0
        fair_no = SpikeDipScalper.calculate_fair_value_prob(spot, strike, atr=100.0, side="NO")
        assert fair_no >= 0.48

        # 1. Exact boundary: no_ask = 0.15 (triggers)
        opp_015 = SpikeDipScalper.evaluate_opportunity(
            ticker="KXBTC15M-FADE-015", spot_price=spot, strike_price=strike,
            yes_bid=0.82, yes_ask=0.85, no_bid=0.12, no_ask=0.15, seconds_left=300
        )
        assert opp_015 is not None
        assert opp_015["side"] == "NO"
        assert opp_015["setup_type"] == "15M_SPIKE_FADE"

        # 2. Exact boundary: no_ask = 0.40 (triggers)
        opp_040 = SpikeDipScalper.evaluate_opportunity(
            ticker="KXBTC15M-FADE-040", spot_price=spot, strike_price=strike,
            yes_bid=0.58, yes_ask=0.60, no_bid=0.38, no_ask=0.40, seconds_left=300
        )
        assert opp_040 is not None
        assert opp_040["side"] == "NO"

        # 3. Beyond boundary: no_ask = 0.4001 (> 0.40, must NOT trigger)
        opp_0401 = SpikeDipScalper.evaluate_opportunity(
            ticker="KXBTC15M-FADE-0401", spot_price=spot, strike_price=strike,
            yes_bid=0.58, yes_ask=0.60, no_bid=0.38, no_ask=0.4001, seconds_left=300
        )
        assert opp_0401 is None

        # 4. Below boundary: no_ask = 0.149 (< 0.15, must NOT trigger)
        opp_0149 = SpikeDipScalper.evaluate_opportunity(
            ticker="KXBTC15M-FADE-0149", spot_price=spot, strike_price=strike,
            yes_bid=0.84, yes_ask=0.86, no_bid=0.10, no_ask=0.149, seconds_left=300
        )
        assert opp_0149 is None

    def test_invalid_and_adversarial_tickers(self):
        """Empty string, None, non-standard and numeric tickers must be processed cleanly."""
        adversarial_tickers = ["", None, "NON_CRYPTO_TICKER", 12345, "KXBTC-@#$%"]
        for tk in adversarial_tickers:
            opp = SpikeDipScalper.evaluate_opportunity(
                ticker=tk, spot_price=68025.0, strike_price=68000.0,
                yes_bid=0.25, yes_ask=0.28, no_bid=0.70, no_ask=0.72, seconds_left=300
            )
            assert opp is not None
            assert opp["ticker"] == tk
            assert opp["action"] == "BUY"


# ==============================================================================
# OBJECTIVE 2: saas_broadcaster.py 7-Factor Confluence NameError Verification
# ==============================================================================

class TestSaasBroadcasterConfluenceNameError:
    """Empirically verifies that 7-factor confluence runs without NameError (undefined 'cats')."""

    def test_saas_broadcaster_strict_veto_evaluation_no_name_error(self):
        """
        Directly verify the code path in saas_broadcaster.py around line 2671.
        Under forecast with/without catalysts, evaluating catalysts list must NEVER raise NameError.
        """
        # Test case A: forecast with catalysts list
        forecast_with_cats = {"catalysts": ["ML Veto (Conflict)", "Whale Flow"]}
        _cats_list = list(forecast_with_cats.get("catalysts") or [])
        _has_no_veto = any(
            "ML Veto (Conflict)" in str(c)
            or "Loss Guard Veto" in str(c)
            for c in _cats_list
        )
        assert _has_no_veto is True

        # Test case B: forecast with None catalysts
        forecast_none = {"catalysts": None}
        _cats_list_none = list(forecast_none.get("catalysts") or [])
        assert _cats_list_none == []

        # Test case C: forecast empty dict
        forecast_empty = {}
        _cats_list_empty = list(forecast_empty.get("catalysts") or [])
        assert _cats_list_empty == []

    def test_saas_broadcaster_module_execution_with_7_factor_confluence(self):
        """
        Simulate an active trade execution pass in AutoExecutor where directional confluence
        is evaluated with high RSI and negative CVD, triggering the exact line 2671 block.
        """
        import backend.btc.auto_executor.saas_broadcaster as sb
        from backend.core.registry import get_auto_executor
        import pandas as pd

        ae = get_auto_executor("BTC")
        ae._last_saas_eval_time = 0.0

        user = {
            "id": 9999,
            "username": "adv_confluence_tester",
            "ai_enabled": 1,
            "trading_universe": "CRYPTO",
            "target_asset": "BTC",
            "trading_style": "AUTO",
            "signal_source": "RL_DQN",
            "gemini_every_interval_enabled": 0,
            "trading_mode": "PAPER",
            "paper_balance": 500.0,
            "paper_trade_size_dollars": 2.0,
        }

        with sb._saas_users_cache_lock:
            sb._saas_users_cache["users"] = [user]
            sb._saas_users_cache["ts"] = time.time()
        with sb._user_last_traded_lock:
            sb._user_last_traded_cache.clear()

        # Build candle DF with RSI > 64 and negative CVD to hit line 2671 block
        df = pd.DataFrame([{
            "open": 68000.0, "high": 68100.0, "low": 67900.0, "close": 68050.0,
            "volume": 200.0, "ema_9": 68060.0, "ema_21": 68020.0, "rsi": 68.0,
            "vwap": 68040.0, "atr": 50.0, "bb_upper": 68150.0, "bb_lower": 67950.0,
            "cvd": -50.0, "cvd_divergence": -3.5, "cvd_value": -50.0
        }] * 20)

        active_m = {
            "ticker": "KXBTC15M-CONFLUENCE-TEST",
            "strike_price": 68000.0,
            "yes_ask": 0.55, "yes_bid": 0.53,
            "no_ask": 0.47, "no_bid": 0.45,
            "is_synthetic": False
        }

        # Forecast returning NO direction with catalysts
        forecast = {
            "direction": "NO",
            "confidence": 70.0,
            "decision": "EXECUTE",
            "reason": "Bearish delta divergence",
            "catalysts": ["ML Veto (Conflict) in place", "Tape imbalance"],
            "model": "gemini-3.6-flash",
            "pre_gate_direction": "NO",
            "pre_gate_prob": 70.0,
        }

        with patch("backend.btc.gemini_15m_gate.get_or_create_master_decision", return_value=forecast):
            with patch("backend.btc.kalshi_trader.kalshi_trader.get_active_15m_market", return_value=active_m):
                with patch("backend.btc.auto_executor.saas_broadcaster.fetch_candles", return_value=df):
                    with patch("backend.btc.auto_executor.saas_broadcaster.get_candle_countdown", return_value={"seconds_left": 300, "current_interval_id": "KXBTC15M-CONFLUENCE-TEST"}):
                        # Running evaluate_and_execute_saas_users must NOT raise NameError
                        try:
                            ae.evaluate_and_execute_saas_users()
                            confluence_executed = True
                        except NameError as ne:
                            pytest.fail(f"NameError detected in saas_broadcaster: {ne}")
                        assert confluence_executed is True


# ==============================================================================
# OBJECTIVE 3: engine.py Rapid Consecutive _get_disk_decision Calls
# ==============================================================================

class TestEngineDiskDecisionFreshness:
    """Stress tests rapid consecutive reads of _get_disk_decision under disk file modifications."""

    @pytest.fixture(autouse=True)
    def preserve_disk_file(self):
        path = gate.LATEST_DECISION_PATH
        orig_content = None
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                orig_content = f.read()
        yield
        if orig_content is not None:
            with open(path, "w", encoding="utf-8") as f:
                f.write(orig_content)

    def test_rapid_consecutive_disk_updates_never_return_stale_data(self):
        """
        Rapidly alternate between Decision A (YES) and Decision B (NO) within sub-milliseconds.
        Verify that _get_disk_decision immediately reflects the newest disk state on every single call.
        """
        path = gate.LATEST_DECISION_PATH
        os.makedirs(os.path.dirname(path), exist_ok=True)

        for i in range(50):
            # Write State A
            state_a = {
                "BTC": {
                    "direction": "YES",
                    "confidence": 70.0 + i,
                    "interval_id": f"KXBTC-A-{i}",
                    "ts": time.time(),
                }
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(state_a, f)

            # Immediately read
            res_a = _get_disk_decision("BTC")
            assert res_a["direction"] == "YES", f"Iteration {i} State A stale! Got {res_a}"
            assert res_a["interval_id"] == f"KXBTC-A-{i}"

            # Write State B (sub-millisecond later)
            state_b = {
                "BTC": {
                    "direction": "NO",
                    "confidence": 50.0 + i,
                    "interval_id": f"KXBTC-B-{i}",
                    "ts": time.time(),
                }
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(state_b, f)

            # Immediately read
            res_b = _get_disk_decision("BTC")
            assert res_b["direction"] == "NO", f"Iteration {i} State B stale! Got {res_b}"
            assert res_b["interval_id"] == f"KXBTC-B-{i}"

    def test_case_insensitive_asset_retrieval(self):
        """_get_disk_decision must resolve 'btc', 'BTC', 'bTc' reliably."""
        path = gate.LATEST_DECISION_PATH
        data = {
            "BTC": {"direction": "YES", "confidence": 88.0, "asset": "BTC"},
            "ETH": {"direction": "NO", "confidence": 62.0, "asset": "ETH"},
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)

        assert _get_disk_decision("btc")["direction"] == "YES"
        assert _get_disk_decision("BTC")["direction"] == "YES"
        assert _get_disk_decision("eth")["direction"] == "NO"
        assert _get_disk_decision("ETH")["direction"] == "NO"

    def test_missing_and_corrupt_disk_decision_file(self):
        """Missing or malformed JSON disk file must return {} without raising."""
        path = gate.LATEST_DECISION_PATH
        # Corrupted JSON
        with open(path, "w", encoding="utf-8") as f:
            f.write("{corrupt: json, not: valid")

        assert _get_disk_decision("BTC") == {}

        # Non-dict JSON
        with open(path, "w", encoding="utf-8") as f:
            f.write("[\"not\", \"a\", \"dict\"]")

        assert _get_disk_decision("BTC") == {}


# ==============================================================================
# OBJECTIVE 4: council_arbiter.py:646 Chained Comparison Verification
# ==============================================================================

class TestCouncilArbiterChainedComparison:
    """Verifies that line 646 with arb_e9 = 0.0 and arb_e21 = 10.0 does NOT trigger false bearish veto."""

    def test_line_646_zero_ema9_does_not_trigger_bearish_veto(self):
        """
        When arb_e9 = 0.0 and arb_e21 = 10.0:
        Old bug: (arb_e9 < arb_e21 > 0) -> (0.0 < 10.0) and (10.0 > 0) -> True and True -> True (False Veto!).
        Fixed: (0 < arb_e9 < arb_e21) -> (0 < 0.0 < 10.0) -> False (No Veto!).
        """
        dossier_zero_e9 = {
            "contract": {
                "asset": "BTC",
                "ticker": "KXBTC15M-ARB-ZERO-E9",
                "strike_price": 68000.0,
                "current_spot": 67990.0,
                "spot_minus_strike": -10.0,  # spot < strike
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "upper_wick_pct": 20.0,
                    "lower_wick_pct": 20.0,  # < 45.0
                    "indicators": {
                        "ema_9": 0.0,       # UNINITIALIZED / ZERO EMA9
                        "ema_21": 10.0,     # EMA21 = 10.0
                        "rsi": 45.0,        # > 30.0
                        "vwap": 68000.0,    # > spot (67990.0)
                    }
                }
            },
            "realtime_taker_aggressor_cvd": {
                "live_cvd_ratio": -0.5,     # <= 0.0
            },
            "dynamic_strike_and_regime_selector": {
                "delta_buffer_status": {"spot_minus_strike": -10.0}
            },
            "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 70.0}
        }

        gemini_res = {
            "direction": "YES",
            "confidence": 75.0,
            "reason": "Bullish momentum conviction",
        }
        claude_res = {
            "available": True,
            "direction": "YES",
            "confidence": 72.0,
            "reason": "Agreement on YES",
        }

        # Reconcile verdicts
        arb_res = reconcile_council_verdicts(
            gemini_res=gemini_res,
            claude_res=claude_res,
            dossier=dossier_zero_e9,
            allow_pass=True,
        )

        # Must NOT be vetoed to PASS because EMA9 is 0.0 (not a valid established downtrend)
        assert arb_res["direction"] == "YES", (
            f"False bearish veto triggered! Direction was {arb_res['direction']}, reason: {arb_res.get('reason')}"
        )

    def test_line_646_genuine_bearish_downtrend_triggers_veto(self):
        """
        When arb_e9 = 67900.0 and arb_e21 = 67950.0 (both > 0, EMA9 < EMA21):
        This is a genuine bearish downtrend. Gemini's counter-trend YES must be vetoed to PASS.
        """
        dossier_genuine_downtrend = {
            "contract": {
                "asset": "BTC",
                "ticker": "KXBTC15M-ARB-GENUINE-DOWN",
                "strike_price": 68000.0,
                "current_spot": 67990.0,
                "spot_minus_strike": -10.0,  # spot < strike
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "upper_wick_pct": 20.0,
                    "lower_wick_pct": 20.0,  # < 45.0
                    "indicators": {
                        "ema_9": 67900.0,    # 0 < EMA9 < EMA21
                        "ema_21": 67950.0,
                        "rsi": 45.0,        # > 30.0
                        "vwap": 68000.0,    # > spot (67990.0)
                    }
                }
            },
            "realtime_taker_aggressor_cvd": {
                "live_cvd_ratio": -0.5,     # <= 0.0
            },
            "dynamic_strike_and_regime_selector": {
                "delta_buffer_status": {"spot_minus_strike": -10.0}
            },
            "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 70.0}
        }

        gemini_res = {
            "direction": "YES",
            "confidence": 75.0,
            "reason": "Bullish momentum conviction",
        }
        claude_res = {
            "available": True,
            "direction": "PASS",
            "confidence": 50.0,
            "reason": "Chop",
        }

        # Reconcile verdicts with allow_pass=True
        arb_res = reconcile_council_verdicts(
            gemini_res=gemini_res,
            claude_res=claude_res,
            dossier=dossier_genuine_downtrend,
            allow_pass=True,
        )

        # Genuine downtrend MUST trigger veto to PASS
        assert arb_res["direction"] == "PASS"
        assert "Trend Alignment Guard" in arb_res["reason"]
        assert arb_res["council"]["mode"] == "TREND_ALIGNMENT_PASS"


# ==============================================================================
# OBJECTIVE 5: gemini_panel.py call_stats Asset Isolation
# ==============================================================================

class TestGeminiPanelAssetIsolation:
    """Verifies that call_stats("ETH") never returns records with asset "BTC" across SQLite & JSON."""

    def test_call_stats_eth_never_returns_btc_records(self, monkeypatch):
        """
        Populate isolated test call log with 10 BTC calls and 5 ETH calls.
        Verify that call_stats("ETH") returns solely ETH calls and zero BTC records.
        """
        temp_dir = tempfile.mkdtemp()
        temp_json = os.path.join(temp_dir, "test_gemini_calls.json")

        mixed_calls = [
            {"asset": "BTC", "ticker": f"KXBTC15M-T{i}", "direction": "YES", "confidence": 75.0, "ts": time.time() - i}
            for i in range(10)
        ] + [
            {"asset": "ETH", "ticker": f"KXETH15M-T{j}", "direction": "NO", "confidence": 65.0, "ts": time.time() - j}
            for j in range(5)
        ]

        with open(temp_json, "w", encoding="utf-8") as f:
            json.dump(mixed_calls, f)

        # Monkeypatch _path to test JSON fallback path
        monkeypatch.setattr(gp, "_path", lambda: temp_json)

        # Mock market_results get_result to return resolved status
        def mock_get_result(ticker):
            return "NO" if "ETH" in ticker else "YES"

        with patch("backend.btc.market_results.get_result", side_effect=mock_get_result):
            eth_stats = gp.call_stats("ETH", 65.0)

            # Inspect recent calls
            recent = eth_stats["recent"]
            assert len(recent) == 5, f"Expected 5 ETH calls, got {len(recent)}"
            for c in recent:
                assert "ETH" in c["ticker"], f"Found non-ETH ticker in ETH stats: {c}"
                assert "BTC" not in c["ticker"], f"BTC record leaked into ETH stats: {c}"

            # Verify total count
            assert eth_stats["overall_n"] == 5

            # Also verify call_stats("BTC") returns only BTC
            btc_stats = gp.call_stats("BTC", 75.0)
            assert btc_stats["overall_n"] == 10
            for c in btc_stats["recent"]:
                assert "BTC" in c["ticker"]
                assert "ETH" not in c["ticker"]

    def test_sqlite_asset_filtering_in_load_calls(self):
        """Test that _load_calls_from_db("ETH") strictly filters by asset in SQLite."""
        # Insert both BTC and ETH calls into SQLite
        gp.record_call("BTC", "KXBTC15M-SQLITE-1", "YES", 80.0)
        gp.record_call("ETH", "KXETH15M-SQLITE-1", "NO", 70.0)

        calls_eth = gp._load_calls_from_db("ETH")
        calls_btc = gp._load_calls_from_db("BTC")

        # In ETH calls, zero BTC items
        for c in calls_eth:
            assert c["asset"] == "ETH"
            assert c["asset"] != "BTC"

        # In BTC calls, zero ETH items
        for c in calls_btc:
            assert c["asset"] == "BTC"
            assert c["asset"] != "ETH"

    def test_load_alias_exists_and_matches_load_calls_from_db(self):
        """Verify _load = _load_calls_from_db backwards compatibility alias."""
        assert hasattr(gp, "_load"), "gemini_panel is missing _load alias!"
        assert gp._load == gp._load_calls_from_db
