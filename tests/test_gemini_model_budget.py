import json
import unittest.mock as mock
import pytest
import requests

from backend.btc import gemini_15m_gate as gate


@pytest.fixture(autouse=True)
def reset_gate_cooldowns(monkeypatch):
    gate._MODEL_COOLDOWN_UNTIL.clear()
    gate._KEY_COOLDOWN_UNTIL.clear()
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.setattr(gate, "_load_env_gemini_keys", lambda: ["key-a-11111111", "key-b-22222222"])
    monkeypatch.setattr(gate, "_load_challenger_gemini_keys", lambda: ["key-a-11111111", "key-b-22222222"])
    with mock.patch("backend.btc.gemini_quota.order_keys", side_effect=lambda keys, model: list(keys)), \
         mock.patch("backend.btc.gemini_quota.should_use_premium", return_value=(True, "test")), \
         mock.patch("backend.btc.gemini_quota.record_success"), \
         mock.patch("backend.btc.gemini_quota.mark_premium_spent"), \
         mock.patch("backend.btc.gemini_quota.record_rate_limit", return_value="minute"), \
         mock.patch("backend.btc.gemini_quota.record_key_disabled"):
        yield
    gate._MODEL_COOLDOWN_UNTIL.clear()
    gate._KEY_COOLDOWN_UNTIL.clear()


def _synthetic_dossier():
    return {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-26NOV130800-00",
            "strike_price": 69000.0,
            "current_spot_price": 69002.0,
            "seconds_elapsed_in_15m_candle": 20,
            "is_outside_deadzone": False,
        },
        "kalshi_orderbook": {
            "yes_bid": 0.50,
            "yes_ask": 0.52,
            "no_bid": 0.48,
            "no_ask": 0.50,
        },
        "price_action_and_indicators": {
            "indicators": {
                "rsi": 50.0,
                "adx": 20.0,
                "bb_pct_b": 0.50,
            }
        },
        "local_ai_models": {
            "ml_ensemble_prob_above_strike_pct": 51.0,
        },
    }


def _ok_gemini_response(direction: str = "NO", confidence: float = 72.0, reason: str = "Unit test signal"):
    resp = mock.MagicMock()
    resp.status_code = 200
    payload = {"direction": direction, "confidence": confidence, "reason": reason, "playbook": "DELTA_DEFENSE"}
    resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}],
        "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 40},
    }
    return resp


def test_lead_falls_through_after_primary_timeouts_without_poisoning_keys():
    calls = []

    def fake_post(url, json=None, timeout=None):
        calls.append((url, timeout))
        if "gemini-3.8-flash" in url:
            raise requests.exceptions.ReadTimeout("simulated 3.8 hang")
        if "gemini-3.6-flash" in url:
            raise requests.exceptions.ReadTimeout("simulated 3.6 hang")
        if "gemini-3.5-flash" in url:
            return _ok_gemini_response(direction="NO", confidence=74, reason="Fast 3.5-flash fallback")
        raise AssertionError(f"Unexpected URL: {url}")

    with mock.patch("requests.post", side_effect=fake_post), \
         mock.patch("time.sleep"):
        decision = gate._call_gemini_master_decision(_synthetic_dossier(), allow_pass=False)

    assert decision["model"] == "gemini-3.5-flash"
    assert decision["direction"] == "NO"
    assert decision["confidence"] == 74.0

    # 3.8-flash and 3.6-flash timeouts must cap request timeout below 9.5s (7.5s while fallbacks exist)
    timeouts_38 = [t for u, t in calls if "gemini-3.8-flash" in u]
    assert len(timeouts_38) == 2
    assert all(t <= 7.5 for t in timeouts_38)

    # Keys timed out on 3.8-flash must be cooled for 3.8-flash ONLY, leaving 3.5-flash unpoisoned
    assert gate._is_key_in_cooldown("gemini-3.8-flash", "key-a-11111111") is True
    assert gate._is_key_in_cooldown("gemini-3.5-flash", "key-a-11111111") is False
    assert gate._MODEL_COOLDOWN_UNTIL.get("gemini-3.8-flash", 0.0) > 0.0


def test_lead_advances_tier_immediately_when_single_hang_consumes_model_budget():
    clock = {"t": 1000.0}
    calls = []

    def fake_time():
        return clock["t"]

    def fake_post(url, json=None, timeout=None):
        calls.append((url, timeout))
        if "gemini-3.8-flash" in url:
            clock["t"] += 7.6  # Consumes most of 9.5s tier budget -> 1.9s left (<3.0s min)
            raise requests.exceptions.ReadTimeout("slow 3.8 hang")
        if "gemini-3.6-flash" in url:
            clock["t"] += 0.9
            return _ok_gemini_response(direction="YES", confidence=69, reason="3.6-flash succeeded after single 3.8 hang")
        raise AssertionError(f"Unexpected URL: {url}")

    with mock.patch("backend.btc.gemini_15m_gate.time.time", side_effect=fake_time), \
         mock.patch("requests.post", side_effect=fake_post), \
         mock.patch("time.sleep"):
        decision = gate._call_gemini_master_decision(_synthetic_dossier(), allow_pass=False)

    assert decision["model"] == "gemini-3.6-flash"
    assert decision["direction"] == "YES"
    # Should stop trying 3.8-flash after just 1 key instead of risking second key over budget
    calls_38 = [u for u, _ in calls if "gemini-3.8-flash" in u]
    assert len(calls_38) == 1
    assert gate._MODEL_COOLDOWN_UNTIL.get("gemini-3.8-flash", 0.0) > clock["t"]


def test_lead_500_then_timeout_falls_through_cleanly():
    def fake_post(url, json=None, timeout=None):
        if "gemini-3.8-flash" in url and "key-a-11111111" in url:
            r = mock.MagicMock()
            r.status_code = 500
            return r
        if "gemini-3.8-flash" in url and "key-b-22222222" in url:
            raise requests.exceptions.ReadTimeout("timeout after 500")
        return _ok_gemini_response(direction="NO", confidence=71, reason="Recovered on next model")

    with mock.patch("requests.post", side_effect=fake_post), \
         mock.patch("time.sleep"):
        decision = gate._call_gemini_master_decision(_synthetic_dossier(), allow_pass=False)

    assert decision["model"] == "gemini-3.6-flash"
    assert gate._MODEL_COOLDOWN_UNTIL.get("gemini-3.8-flash", 0.0) > 0.0


def test_challenger_falls_through_after_primary_timeouts():
    calls = []

    def fake_post(url, json=None, timeout=None):
        calls.append((url, timeout))
        if "gemini-3.8-flash" in url:
            raise requests.exceptions.ReadTimeout("challenger 3.8 timeout")
        if "gemini-3.6-flash" in url:
            raise requests.exceptions.ReadTimeout("challenger 3.6 timeout")
        if "gemini-3.5-flash" in url:
            return _ok_gemini_response(direction="YES", confidence=67, reason="Challenger 3.5 fallback")
        raise AssertionError(f"Unexpected URL: {url}")

    with mock.patch("requests.post", side_effect=fake_post), \
         mock.patch("time.sleep"):
        res = gate._call_gemini_challenger_decision(
            _synthetic_dossier(),
            allow_pass=True,
        )

    assert res["available"] is True
    assert "gemini-3.5-flash" in res["model"]
    assert res["direction"] == "YES"
    assert all(t <= 6.5 for u, t in calls if "gemini-3.8-flash" in u)
    assert gate._is_key_in_cooldown("gemini-3.8-flash", "key-a-11111111") is True
    assert gate._is_key_in_cooldown("gemini-3.5-flash", "key-a-11111111") is False
    assert gate._MODEL_COOLDOWN_UNTIL.get("gemini-3.8-flash", 0.0) > 0.0


def test_thinking_budget_and_lite_key_failover_within_same_tier(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    captured = []
    clock = {"t": 2000000000.0}

    def fake_time():
        return clock["t"]

    def fake_post(url, json=None, timeout=None):
        captured.append((url, timeout, json["generationConfig"].get("thinkingConfig")))
        if "key-a-11111111" in url:
            clock["t"] += 6.0  # Capped at 6.0s on 3.5-flash-lite so key-b still runs!
            raise requests.exceptions.ReadTimeout("key-a hung on 3.5-flash-lite")
        clock["t"] += 1.2
        return _ok_gemini_response(direction="NO", confidence=76, reason="Recovered on key-b 3.5-flash-lite")

    with mock.patch("backend.btc.gemini_15m_gate.time.time", side_effect=fake_time), \
         mock.patch("requests.post", side_effect=fake_post), \
         mock.patch("time.sleep"):
        decision = gate._call_gemini_master_decision(_synthetic_dossier(), allow_pass=False)

    assert decision["model"] == "gemini-3.5-flash-lite"
    assert decision["direction"] == "NO"
    assert len(captured) == 2
    assert all(t <= 6.0 for _, t, _ in captured)
    assert all(tc == {"thinkingBudget": 512} for _, _, tc in captured)
    assert gate._is_key_in_cooldown("gemini-3.5-flash-lite", "key-a-11111111", now_ts=clock["t"] + 1200.0) is True


def test_model_request_profiles_match_measured_latencies():
    p36 = gate._model_request_profile("gemini-3.6-flash", is_challenger=False)
    p35 = gate._model_request_profile("gemini-3.5-flash", is_challenger=False)
    p35l = gate._model_request_profile("gemini-3.5-flash-lite", is_challenger=False)
    p31l = gate._model_request_profile("gemini-3.1-flash-lite", is_challenger=False)

    assert p36["thinking_budget"] == 256
    assert p35["thinking_budget"] == 0
    assert p35["max_timeout_s"] == 5.0
    assert p35l["thinking_budget"] == 512
    assert p35l["max_timeout_s"] == 6.0
    assert p31l["thinking_budget"] is None
    assert p31l["max_timeout_s"] == 5.0


def test_large_lite_pool_survives_two_timeouts_and_avoids_long_cooldown(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    pool = [f"key-{i}-1111111{i}" for i in range(6)]
    monkeypatch.setattr(gate, "_load_env_gemini_keys", lambda: pool)
    clock = {"t": 2000000000.0}
    calls = []

    def fake_time():
        return clock["t"]

    def fake_post(url, json=None, timeout=None):
        calls.append(url)
        if "key-0-" in url or "key-1-" in url:
            clock["t"] += 4.2
            raise requests.exceptions.ReadTimeout("simulated transient hang")
        clock["t"] += 1.5
        return _ok_gemini_response(direction="YES", confidence=74, reason="Key #3 succeeded in same call")

    with mock.patch("backend.btc.gemini_15m_gate.time.time", side_effect=fake_time), \
         mock.patch("requests.post", side_effect=fake_post), \
         mock.patch("time.sleep"):
        decision = gate._call_gemini_master_decision(_synthetic_dossier(), allow_pass=False)

    assert decision["model"] == "gemini-3.5-flash-lite"
    assert decision["direction"] == "YES"
    assert len([u for u in calls if "gemini-3.5-flash-lite" in u]) == 3

    # Verify partial budget exit with untried keys leaves a brief <=25s model cooldown (not 180s)
    gate._finalize_failed_model_tier(
        "gemini-3.5-flash-lite",
        pool,
        {"key-0-11111110", "key-1-11111111"},
        None,
        all_keys_rate_limited=False,
        timeouts_for_model=2,
        overload_503_attempts=0,
        now_ts=clock["t"],
    )
    assert gate._MODEL_COOLDOWN_UNTIL["gemini-3.5-flash-lite"] - clock["t"] <= 25.0


def test_solo_key_timeout_recovers_before_next_15m_rollover(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.6-flash")
    solo_pool = ["solo-key-23"]
    monkeypatch.setattr(gate, "_load_env_gemini_keys", lambda: solo_pool)
    clock = {"t": 2000000000.0}

    def fake_time():
        return clock["t"]

    def fake_post(url, json=None, timeout=None):
        if "gemini-3.6-flash" in url:
            clock["t"] += 6.0
            raise requests.exceptions.ReadTimeout("solo key transient jitter")
        clock["t"] += 1.5
        return _ok_gemini_response(direction="NO", confidence=70, reason="Fallback model")

    with mock.patch("backend.btc.gemini_15m_gate.time.time", side_effect=fake_time), \
         mock.patch("requests.post", side_effect=fake_post), \
         mock.patch("time.sleep"):
        gate._call_gemini_master_decision(_synthetic_dossier(), allow_pass=False)

    assert gate._is_key_in_cooldown("gemini-3.6-flash", "solo-key-23", now_ts=clock["t"] + 30.0) is True
    assert gate._is_key_in_cooldown("gemini-3.6-flash", "solo-key-23", now_ts=clock["t"] + 300.0) is False


def test_tier4_defers_to_tier5_when_ema_contradicted_by_roc():
    dossier = {
        "contract": {"asset": "BTC", "strike_price": 69300.0, "current_spot_price": 69260.0, "seconds_elapsed_in_15m_candle": 20.0},
        "price_action_and_indicators": {
            "indicators": {
                "ema_9": 69350.0,
                "ema_21": 69240.0,
                "roc_15m": -0.37,
                "rsi": 48.0,
                "bb_pct_b": 0.40,
                "atr": 120.0,
                "cvd": -50.0,
            }
        },
        "kalshi_orderbook": {"yes_ask": 0.49, "no_ask": 0.52},
        "prophet_quantitative_oracle": {
            "recommended_side": "NO",
            "best_ev_cents": 4.2,
            "p_prophet_yes_pct": 42.0,
            "p_prophet_no_pct": 58.0,
            "ev_yes_cents": -7.0,
            "ev_no_cents": 4.2,
        },
    }
    res = gate.resolve_5_tier_authority(dossier, spot=69260.0, strike=69300.0, sec_elapsed=20.0, asset="BTC")
    assert res["tier"] == 5
    assert res["direction"] == "NO"


def test_safe_dossier_deduplicates_pure_chart_blocks_and_uses_compact_json(monkeypatch):
    from unittest import mock
    import json
    import requests

    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    captured = {}

    def fake_post(url, json=None, timeout=None):
        captured["payload"] = json
        return _ok_gemini_response(direction="NO", confidence=76, reason="ok")

    dossier = _synthetic_dossier()
    dossier["pure_chart_stat_engine"] = {
        "candles_15m_3h": [{"o": 1, "c": 2}],
        "candles_5m_1h": [{"o": 1, "c": 2}],
        "htf_structural_levels": {"high_24h": 70000},
        "candle_streaks_and_base_rates": {"streak_15m": 2},
    }
    dossier["price_action_and_indicators"] = {
        "indicators": {"rsi": 45.0},
        "candles_15m_3h": [{"o": 1, "c": 2}],
        "candles_5m_1h": [{"o": 1, "c": 2}],
        "htf_structural_levels": {"high_24h": 70000},
        "candle_streaks_and_base_rates": {"streak_15m": 2},
    }

    with mock.patch("requests.post", side_effect=fake_post), \
         mock.patch("time.sleep"):
        res = gate._call_gemini_master_decision(dossier, allow_pass=False)

    assert "payload" in captured
    prompt_text = captured["payload"]["contents"][0]["parts"][0]["text"]
    marker = "COMPLETE STATISTICAL DOSSIER:\n"
    raw_json = prompt_text.split(marker, 1)[1].split("\n\n", 1)[0].strip()
    assert "\n  \"" not in raw_json  # compact JSON, not indent=2
    parsed = json.loads(raw_json)
    assert "candles_15m_3h" in parsed["pure_chart_stat_engine"]
    assert "candles_15m_3h" not in parsed["price_action_and_indicators"]
    assert "candles_5m_1h" not in parsed["price_action_and_indicators"]
    assert "htf_structural_levels" not in parsed["price_action_and_indicators"]
    assert "candle_streaks_and_base_rates" not in parsed["price_action_and_indicators"]
    assert parsed["price_action_and_indicators"]["indicators"]["rsi"] == 45.0


def test_compute_model_deadline_gives_primary_tier_65pct_with_single_fallback():
    now_ts = 1000.0
    overall_deadline = 1024.0  # 24s Lead budget
    dl_single = gate._compute_model_deadline(
        now_ts, overall_deadline, 1, tier_cap_s=15.5, min_tier_s=8.0
    )
    # 65% of 24s = 15.6s capped at 15.5s, leaving 8.5s for final fallback tier
    assert abs((dl_single - now_ts) - 15.5) < 1e-6

    dl_multi = gate._compute_model_deadline(
        now_ts, overall_deadline, 2, tier_cap_s=15.5, min_tier_s=8.0
    )
    assert abs((dl_multi - now_ts) - (24.0 * 0.45)) < 1e-6


def test_council_arbiter_timeout_exceeds_lead_deadline():
    import inspect
    from backend.btc import council_arbiter

    arb_src = inspect.getsource(council_arbiter.run_cross_llm_council)
    gate_src = inspect.getsource(gate._call_gemini_master_decision)
    assert "future_gemini.result(timeout=30.0)" in arb_src
    assert "llm_deadline = now_ts + 24.0" in gate_src


def test_tier4_defers_to_tier5_when_ema_contradicted_by_roc_1h():
    dossier = {
        "contract": {"asset": "BTC", "strike_price": 69300.0, "current_spot_price": 69290.0, "seconds_elapsed_in_15m_candle": 20.0},
        "price_action_and_indicators": {
            "indicators": {
                "ema_9": 69240.0,
                "ema_21": 69350.0,
                "roc_15m": -0.07,
                "roc_1h": 0.241,
                "rsi": 48.0,
                "bb_pct_b": 0.48,
                "atr": 120.0,
                "cvd": 10.0,
            }
        },
        "kalshi_orderbook": {"yes_ask": 0.51, "no_ask": 0.51},
        "prophet_quantitative_oracle": {
            "recommended_side": "YES",
            "best_ev_cents": 3.5,
            "p_prophet_yes_pct": 55.0,
            "p_prophet_no_pct": 45.0,
            "ev_yes_cents": 3.5,
            "ev_no_cents": -5.0,
        },
    }
    res = gate.resolve_5_tier_authority(dossier, spot=69290.0, strike=69300.0, sec_elapsed=20.0, asset="BTC")
    assert res["tier"] == 5
    assert res["direction"] == "YES"


def test_htf_override_skips_inversion_on_turning_roc_and_wick_absorption(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    # 1. #14140-style: BEARISH HTF label, but turning roc_1h (+0.0066) + 91% lower-wick absorption -> keep YES
    d_yes = _synthetic_dossier()
    d_yes["contract"]["strike_price"] = 69000.0
    d_yes["contract"]["current_spot_price"] = 68995.0
    d_yes["directional_confluence_score"] = {"score": -0.5}
    d_yes["price_action_and_indicators"]["indicators"].update({"roc_1h": 0.0066, "atr": 150.0})
    d_yes["price_action_and_indicators"]["candle_summary"] = {"lower_wick_pct": 91.0, "upper_wick_pct": 2.0}
    d_yes["multitimeframe_trend_confluence"] = {"htf_alignment": "BEARISH_TREND", "trend_1h_macro": "BEARISH", "roc_1h": 0.0066}
    d_yes["cvd_telemetry"] = {"cvd_trend": "BULLISH_CVD", "whale_absorption": "BULLISH_ABSORPTION"}

    with mock.patch.object(requests, "post", return_value=_ok_gemini_response(direction="YES", confidence=55, reason="91% buyer wick")):
        res_yes = gate._call_gemini_master_decision(d_yes, allow_pass=False)
    assert res_yes["direction"] == "YES"
    assert "HTF Bear Confluence Override" not in (res_yes.get("reason") or "")

    # 2. Symmetric NO -> YES blocked when upper-wick rejection + negative roc_1h oppose lagging BULLISH HTF
    d_no = _synthetic_dossier()
    d_no["contract"]["strike_price"] = 69000.0
    d_no["contract"]["current_spot_price"] = 69004.0
    d_no["directional_confluence_score"] = {"score": 0.5}
    d_no["price_action_and_indicators"]["indicators"].update({"roc_1h": -0.18, "atr": 150.0})
    d_no["price_action_and_indicators"]["candle_summary"] = {"lower_wick_pct": 5.0, "upper_wick_pct": 62.0}
    d_no["multitimeframe_trend_confluence"] = {"htf_alignment": "BULLISH_TREND", "trend_1h_macro": "BULLISH", "roc_1h": -0.18}
    d_no["cvd_telemetry"] = {"cvd_trend": "BEARISH_CVD", "whale_absorption": "BEARISH_ABSORPTION"}

    with mock.patch.object(requests, "post", return_value=_ok_gemini_response(direction="NO", confidence=60, reason="upper wick rejection")):
        res_no = gate._call_gemini_master_decision(d_no, allow_pass=False)
    assert res_no["direction"] == "NO"
    assert "HTF Bull Confluence Override" not in (res_no.get("reason") or "")
