import json
from backend.btc import qwen_cloud_gate as qgate
from backend.btc.council_arbiter import reconcile_council_verdicts


def _sample_rich_dossier():
    return {
        "contract": {
            "ticker": "KXETH15M-26NOV170200-00",
            "asset": "ETH",
            "strike_price": 1800.0,
            "current_spot_price": 1802.5,
            "yes_ask": 0.54,
            "yes_bid": 0.52,
            "no_ask": 0.48,
            "open_time": "2026-11-17T02:00:00Z",
            "seconds_elapsed_in_15m_candle": 180.0,
        },
        "kalshi_orderbook": {"yes_ask": 0.54, "yes_bid": 0.52, "no_ask": 0.48},
        "live_kalshi_tape_and_whale_flow": {"tape_imbalance": -0.35, "total_volume": 420, "open_mid": 0.50},
        "kalshi_microstructure_l2_oi_twap": {"obi": -0.25, "open_interest": 1200, "twap": 0.51},
        "odds_dislocation_arbitrage": {"signal": "FAIR"},
        "stale_quote_arbitrage_opportunity": {"is_stale": False},
        "cvd_orderflow_delta": {"cvd": -18500.0},
        "realtime_taker_aggressor_cvd": {"net_delta": -0.42},
        "external_spot_orderbook_walls": {"imbalance": -0.18},
        "spot_orderbook_microstructure_l2": {"imbalance": -0.22},
        "multi_timeframe_roc": {"roc_1m": 0.12, "roc_5m": 0.35, "roc_15m": 0.48, "alignment": "BULLISH"},
        "btc_lead_lag_context": {"bias": "BULLISH"},
        "perp_liquidations_and_funding": {"short_squeeze_risk": "HIGH", "funding_rate_bias": "POSITIVE"},
        "volatility_squeeze_and_deadzone": {"is_squeeze": False},
        "raw_features": {"vol_regime_percentile": 0.14},
        "directional_confluence_score": {"score": 2.4},
        "exhaustion_and_stretch_metrics": {"state": "NORMAL"},
        "cf_benchmarks_cme_settlement": {"twap_60s": 1801.9},
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 12.0,
                "lower_wick_pct": 28.0,
                "indicators": {"ema_9": 1802.0, "ema_21": 1799.5, "rsi": 58.5, "atr": 4.2},
            }
        },
    }


def test_enriched_features_and_v2_prompt_include_all_feeds():
    dossier = _sample_rich_dossier()
    feat = qgate.extract_enriched_features_from_dossier(
        dossier, 0.54, 0.52, 0.48, 0.02, [0.50, 0.51, 0.52, 0.53], 0.03, 0.01, 0.03
    )
    assert feat["session_tag"] == "ASIA_NIGHT"
    assert feat["kalshi_tape_imbalance"] == -0.35
    assert feat["kalshi_l2_obi"] == -0.25
    assert feat["spot_cvd_delta"] == -18500.0
    assert feat["taker_aggressor_delta"] == -0.42
    assert feat["btc_lead_bias"] == "BULLISH"
    assert feat["short_squeeze_risk"] == "HIGH"
    assert feat["vol_pct"] == 0.14
    assert feat["cf_twap_60s"] == 1801.9

    prompt = qgate.build_qwen_v2_prompt_from_features(feat)
    for key in ("Session: ASIA_NIGHT", "CF_TWAP: 1801.90", "tape_imb=-0.35", "l2_obi=-0.25", "cvd=-18500", "btc_lead=BULLISH", "volPct=0.14"):
        assert key in prompt


def test_chop_night_calibration_tightens_thresholds(monkeypatch):
    monkeypatch.setenv("QWEN_CLOUD_GATE_ENABLED", "1")
    monkeypatch.setenv("QWEN_SNAPSHOT_LOG_ENABLED", "0")
    monkeypatch.setenv("QWEN_MIN_OBSERVATION_SEC", "0")

    class FakeResp:
        status_code = 200

        def json(self):
            return {
                "message": {
                    "content": json.dumps({
                        "decision": "EXECUTE",
                        "direction": "YES",
                        "confidence": 66,
                        "reason": "Mild lean",
                    })
                }
            }

    monkeypatch.setattr(qgate.requests, "post", lambda *a, **k: FakeResp())
    dossier = _sample_rich_dossier()  # vol_pct=0.14 & ASIA_NIGHT -> requires >=70% & >=8c edge
    res = qgate.call_qwen_cloud_gate(dossier, allow_pass=True)
    assert res is not None
    assert res["decision"] == "PASS"
    assert res["direction"] == "PASS"


def test_council_arbiter_dual_flow_divergence_vetoes_low_conf_qwen():
    dossier = _sample_rich_dossier()  # tape_imb=-0.35 and taker=-0.42 oppose YES
    gemini_res = {
        "direction": "YES",
        "decision": "EXECUTE",
        "confidence": 74.0,
        "model": "kalshi-qwen25vl:7b",
        "playbook": "QWEN_QLORA_GATE",
        "reason": "Qwen lean YES",
    }
    res = reconcile_council_verdicts(gemini_res, claude_res={"available": False}, dossier=dossier, allow_pass=True)
    assert res["direction"] == "PASS"
    assert "Dual-Flow Divergence Guard" in res["reason"]


def test_council_arbiter_counter_trend_confluence_vetoes_low_conf_qwen():
    dossier = _sample_rich_dossier()
    dossier["live_kalshi_tape_and_whale_flow"] = {"net_taker_flow_ratio_minus1_to_plus1": 0.0}
    dossier["realtime_taker_aggressor_cvd"] = {"net_aggressor_cvd": 0.0}
    dossier["cvd_orderflow_delta"] = {}
    dossier["directional_confluence_score"] = {"score": 3.5}
    gemini_res = {
        "direction": "NO",
        "decision": "EXECUTE",
        "confidence": 74.0,
        "model": "kalshi-qwen25vl:7b",
        "playbook": "QWEN_QLORA_GATE",
        "reason": "Qwen lean NO",
    }
    res = reconcile_council_verdicts(gemini_res, claude_res={"available": False}, dossier=dossier, allow_pass=True)
    assert res["direction"] == "PASS"
    assert "Counter-Trend Confluence Guard" in res["reason"]
