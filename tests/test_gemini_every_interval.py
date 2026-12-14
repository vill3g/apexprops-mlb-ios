import pytest
import unittest.mock as mock
from backend.btc.gemini_15m_gate import _call_gemini_master_decision, _MODEL_COOLDOWN_UNTIL

@pytest.fixture(autouse=True)
def reset_cooldown():
    _MODEL_COOLDOWN_UNTIL.clear()
    with mock.patch("backend.btc.gemini_quota.order_keys", side_effect=lambda keys, model: list(keys) if keys else ["mock-gemini-key"]):
        yield
    _MODEL_COOLDOWN_UNTIL.clear()

def test_gemini_every_interval_forced_decision_no_pass():
    # Build a balanced synthetic dossier
    synthetic_dossier = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-26OCT211100-00",
            "strike_price": 68000.0,
            "current_spot_price": 68005.0,
            "seconds_elapsed_in_15m_candle": 65,
            "is_outside_deadzone": True
        },
        "kalshi_orderbook": {
            "yes_bid": 0.56,
            "yes_ask": 0.58,
            "no_bid": 0.56,
            "no_ask": 0.58
        },
        "price_action_and_indicators": {
            "indicators": {
                "rsi": 52.0,
                "adx": 22.0,
                "bb_pct_b": 0.51
            }
        },
        "local_ai_models": {
            "ml_ensemble_prob_above_strike_pct": 53.5
        }
    }

    mock_resp = mock.MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": '{"direction": "PASS", "confidence": 55, "reason": "50/50 test"}'}]}}]
    }

    with mock.patch("requests.post", return_value=mock_resp):
        # When allow_pass is False, decision MUST be YES or NO, never PASS
        dec = _call_gemini_master_decision(synthetic_dossier, allow_pass=False)
        assert dec is not None
        assert dec["direction"] in ("YES", "NO")
        assert dec["direction"] != "PASS"
        assert dec["confidence"] >= 50.0


def test_gemini_every_interval_prompt_contains_no_pass():
    from backend.btc.gemini_15m_gate import _call_gemini_master_decision

    synthetic_dossier = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-26OCT211100-00",
            "strike_price": 68000.0,
            "current_spot_price": 68005.0,
            "seconds_elapsed_in_15m_candle": 65,
            "is_outside_deadzone": True,
        },
        "kalshi_orderbook": {"yes_bid": 0.56, "yes_ask": 0.58, "no_bid": 0.56, "no_ask": 0.58},
        "price_action_and_indicators": {"indicators": {"rsi": 52.0, "adx": 22.0, "bb_pct_b": 0.51}},
        "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 53.5},
    }

    captured_prompt = None
    def mock_post(url, json=None, timeout=None):
        nonlocal captured_prompt
        captured_prompt = json["contents"][0]["parts"][0]["text"]
        mock_resp = mock.MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": '{"direction": "PASS", "confidence": 70, "reason": "test"}'}]}}]
        }
        return mock_resp

    with mock.patch("requests.post", side_effect=mock_post):
        # 1. When allow_pass=False, prompt must not have "PASS" in schema or options
        res = _call_gemini_master_decision(synthetic_dossier, allow_pass=False)
        assert captured_prompt is not None
        assert '"YES" or "NO" or "PASS"' not in captured_prompt
        assert '"direction": "YES" or "NO"' in captured_prompt
        assert 'In tight 50/50 deadzones, PASS.' not in captured_prompt
        assert res["direction"] in ("YES", "NO")
        assert res["direction"] != "PASS"

    with mock.patch("requests.post", side_effect=mock_post):
        # 2. When allow_pass=True, prompt must contain "PASS" in schema and guidance
        res_pass = _call_gemini_master_decision(synthetic_dossier, allow_pass=True)
        assert captured_prompt is not None
        assert '"YES" or "NO" or "PASS"' in captured_prompt
        assert 'Choose "PASS"' in captured_prompt


def test_dual_model_debate_every_interval_no_pass():
    from backend.btc.dual_model_debate import run_dual_model_debate

    synthetic_dossier = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-26OCT211100-00",
            "strike_price": 68000.0,
            "current_spot_price": 68005.0,
            "seconds_elapsed_in_15m_candle": 65,
        },
        "market_snapshot": {"raw_features": {}},
        "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 60.0},
    }

    captured_prompt = None
    def mock_post(url, json=None, timeout=None):
        nonlocal captured_prompt
        captured_prompt = json["contents"][0]["parts"][0]["text"]
        mock_resp = mock.MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": '{"direction": "PASS", "confidence": 75, "reason": "chop"}'}]}}]
        }
        return mock_resp

    with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}):
        with mock.patch("requests.post", side_effect=mock_post):
            # When allow_pass=False
            res = run_dual_model_debate(synthetic_dossier, api_key="dummy_key", allow_pass=False)
            assert captured_prompt is not None
            assert '"YES" or "NO" or "PASS"' not in captured_prompt
            assert '"direction": "YES" or "NO"' in captured_prompt
            assert 'In tight 50/50 deadzones, PASS.' not in captured_prompt
            # Parser must convert PASS into YES/NO
            assert res["consensus_direction"] in ("YES", "NO")
            assert res["consensus_direction"] != "PASS"

        with mock.patch("requests.post", side_effect=mock_post):
            # When allow_pass=True
            res_pass = run_dual_model_debate(synthetic_dossier, api_key="dummy_key", allow_pass=True)
            assert res_pass["consensus_direction"] == "PASS"
            # Shown to users: brain, call, confidence and reason only, never the model name
            assert "🧠 PASS" in res_pass["combined_reasoning"]
            assert "chop" in res_pass["combined_reasoning"]


def test_claude_head_trader_every_interval_forced_decision():
    from backend.btc.claude_head_trader import evaluate_with_claude

    synthetic_dossier = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-26OCT211100-00",
            "strike_price": 68000.0,
            "current_spot_price": 68005.0,
            "seconds_elapsed_in_15m_candle": 65,
        },
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 52.0,
                "lower_wick_pct": 10.0
            }
        },
        "dynamic_strike_and_regime_selector": {
            "delta_buffer_status": {
                "spot_minus_strike": 5.0
            }
        }
    }

    mock_resp = mock.MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "content": [{"type": "text", "text": '{"direction": "PASS", "confidence": 55, "reason": "compression chop"}'}]
    }

    with mock.patch("backend.btc.claude_head_trader.get_anthropic_api_key", return_value="dummy_anthropic_key"):
        with mock.patch("requests.post", return_value=mock_resp):
            res = evaluate_with_claude(synthetic_dossier, allow_pass=False)
            assert res["direction"] in ("YES", "NO")
            assert res["direction"] != "PASS"
            # Since upper wick is 52% >= 45%, Gemini Vision wick fade selects NO
            assert res["direction"] == "NO"
            assert "Head Trader Forced Resolution" in res["reason"]


def test_council_arbiter_every_interval_forced_decision():
    from backend.btc.council_arbiter import reconcile_council_verdicts

    synthetic_dossier = {
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 12.0,
                "lower_wick_pct": 55.0
            }
        },
        "dynamic_strike_and_regime_selector": {
            "delta_buffer_status": {
                "spot_minus_strike": 10.0
            }
        }
    }

    # Case 1: Claude calls PASS, Gemini calls YES. When allow_pass=False, Gemini active call leads
    gemini_res = {"direction": "YES", "confidence": 72.0, "reason": "Cup curl breakout", "model": "gemini-3.6-flash"}
    claude_res = {"available": True, "direction": "PASS", "confidence": 50.0, "reason": "Chop", "model": "claude-sonnet-5-5"}
    verdict1 = reconcile_council_verdicts(gemini_res, claude_res, synthetic_dossier, allow_pass=False)
    assert verdict1["direction"] == "YES"
    assert verdict1["council"]["mode"] == "EVERY_INTERVAL_GEMINI_LEAD"

    # Case 2: Both Claude and Gemini call PASS. When allow_pass=False, institutional tie-breaker evaluates wicks
    gemini_res2 = {"direction": "PASS", "confidence": 50.0, "reason": "Deadzone", "model": "gemini-3.6-flash"}
    claude_res2 = {"available": True, "direction": "PASS", "confidence": 50.0, "reason": "Chop", "model": "claude-sonnet-5-5"}
    verdict2 = reconcile_council_verdicts(gemini_res2, claude_res2, synthetic_dossier, allow_pass=False)
    assert verdict2["direction"] == "YES"
    assert verdict2["council"]["mode"] == "EVERY_INTERVAL_FORCED_COUNCIL"
    assert "Gemini Vision absorption lower wick" in verdict2["reason"]


def test_derive_forced_from_normal_decision_institutional_priority():
    from backend.btc.gemini_15m_gate import _derive_forced_from_normal_decision

    synthetic_dossier = {
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 50.0,
                "lower_wick_pct": 10.0
            }
        },
        "dynamic_strike_and_regime_selector": {
            "delta_buffer_status": {
                "spot_minus_strike": -5.0
            }
        }
    }

    normal_dec = {
        "direction": "PASS",
        "confidence": 50.0,
        "reason": "Chop",
        "council": {
            "claude": {"direction": "PASS", "confidence": 50.0},
            "gemini": {"direction": "PASS", "confidence": 50.0}
        }
    }

    forced_dec = _derive_forced_from_normal_decision(normal_dec, dossier=synthetic_dossier)
    assert forced_dec["direction"] == "NO"
    assert forced_dec["decision"] == "EXECUTE"
    assert "Mandates NO" in forced_dec["reason"] or "rejection upper wick" in forced_dec["reason"]


def test_price_corridor_widened_atm_and_theta_allowed():
    from backend.btc.gemini_15m_gate import _call_gemini_master_decision

    base_dossier = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-26OCT211100-00",
            "strike_price": 68000.0,
            "current_spot_price": 68025.0,
            "seconds_elapsed_in_15m_candle": 85,
            "is_outside_deadzone": True,
        },
        "price_action_and_indicators": {"indicators": {"rsi": 54.0, "adx": 24.0, "bb_pct_b": 0.55}},
        "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 65.0},
    }

    mock_resp_yes = mock.MagicMock()
    mock_resp_yes.status_code = 200
    mock_resp_yes.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": '{"direction": "YES", "confidence": 78, "reason": "Bullish expansion"}'}]}}]
    }

    # Case 1: Opening ATM trade at 52c ask MUST NOT be blocked by price floor (floor is now 50c)
    dossier_atm = dict(base_dossier)
    dossier_atm["kalshi_orderbook"] = {"yes_bid": 0.50, "yes_ask": 0.52, "no_bid": 0.46, "no_ask": 0.48}
    with mock.patch("requests.post", return_value=mock_resp_yes):
        dec_atm = _call_gemini_master_decision(dossier_atm, allow_pass=True)
        assert dec_atm["direction"] == "YES"
        assert "Price Floor Veto" not in dec_atm["reason"]

    # Case 2: High-cushion theta scalp at 85c ask MUST NOT be blocked
    dossier_theta = dict(base_dossier)
    dossier_theta["kalshi_orderbook"] = {"yes_bid": 0.83, "yes_ask": 0.85, "no_bid": 0.13, "no_ask": 0.15}
    with mock.patch("requests.post", return_value=mock_resp_yes):
        dec_theta = _call_gemini_master_decision(dossier_theta, allow_pass=True)
        assert dec_theta["direction"] == "YES"
        assert "Price Floor Veto" not in dec_theta["reason"]

    # Case 3: Out-of-the-money underdog lottery at 42c ask MUST BE BLOCKED
    dossier_lottery = dict(base_dossier)
    dossier_lottery["kalshi_orderbook"] = {"yes_bid": 0.40, "yes_ask": 0.42, "no_bid": 0.56, "no_ask": 0.58}
    with mock.patch("requests.post", return_value=mock_resp_yes):
        dec_lottery = _call_gemini_master_decision(dossier_lottery, allow_pass=True)
        assert dec_lottery["direction"] == "PASS"
        assert "Price Floor Veto" in dec_lottery["reason"]


