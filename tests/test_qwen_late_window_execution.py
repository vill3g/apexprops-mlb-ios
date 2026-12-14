import time
from unittest.mock import patch

from backend.btc import gemini_15m_gate as gate
from backend.btc.council_arbiter import reconcile_council_verdicts
from test_pure_ai_audit_remediations import isolated_env, _create_user, _setup_broadcaster_env  # noqa: F401


def test_qwen_directional_cache_valid_late_in_opening_window():
    """Qwen YES/NO decisions at sec_elapsed > 195s stay valid within QWEN_LIVE_REFRESH_SEC (5s) and refresh after."""
    qwen_yes = {
        "direction": "YES",
        "decision": "EXECUTE",
        "confidence": 88.0,
        "model": "kalshi-qwen25vl:7b",
        "playbook": "QWEN_QLORA_GATE",
        "timestamp": time.time() - 2.0,
    }
    assert gate._is_cached_decision_valid(qwen_yes, sec_elapsed=580.0, allow_pass=True) is True

    qwen_no_fresh = {
        "direction": "NO",
        "decision": "EXECUTE",
        "confidence": 70.0,
        "model": "kalshi-qwen25vl:7b (Lead) & gemini-3.5-flash-lite",
        "playbook": "TREND_EXPANSION",
        "timestamp": time.time() - 3.0,
    }
    assert gate._is_cached_decision_valid(qwen_no_fresh, sec_elapsed=580.0, allow_pass=True) is True

    qwen_no_stale = {
        "direction": "NO",
        "decision": "EXECUTE",
        "confidence": 70.0,
        "model": "kalshi-qwen25vl:7b (Lead) & gemini-3.5-flash-lite",
        "playbook": "TREND_EXPANSION",
        "timestamp": time.time() - 130.0,
    }
    assert gate._is_cached_decision_valid(qwen_no_stale, sec_elapsed=580.0, allow_pass=True) is False


def test_qwen_pass_cache_still_expires_after_30s():
    qwen_pass_fresh = {
        "direction": "PASS",
        "confidence": 48.0,
        "model": "kalshi-qwen25vl:7b",
        "playbook": "QWEN_QLORA_GATE",
        "timestamp": time.time() - 2.0,
    }
    qwen_pass_stale = {
        "direction": "PASS",
        "confidence": 48.0,
        "model": "kalshi-qwen25vl:7b",
        "playbook": "QWEN_QLORA_GATE",
        "timestamp": time.time() - 50.0,
    }
    assert gate._is_cached_decision_valid(qwen_pass_fresh, sec_elapsed=400.0, allow_pass=True) is True
    assert gate._is_cached_decision_valid(qwen_pass_stale, sec_elapsed=400.0, allow_pass=True) is False


def test_council_arbiter_honors_qwen_lead_over_trend_and_low_vol_guards():
    """Qwen YES/NO calls that already passed Qwen EV gate must not be vetoed to PASS by council guards."""
    dossier = {
        "contract": {"asset": "BTC", "current_spot": 64707.0, "strike_price": 64800.0},
        "dynamic_strike_and_regime_selector": {"delta_buffer_status": {"spot_minus_strike": -93.0}},
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 10.0,
                "lower_wick_pct": 10.0,
                "indicators": {
                    "ema_9": 64803.0,
                    "ema_21": 64893.0,
                    "vwap": 64848.0,
                    "rsi": 43.7,
                    "atr": 150.0,
                    "bb_percent_b": 0.3,
                    "bb_b_slope": -0.05,
                    "cvd": -1000.0,
                    "vol_regime_percentile": 0.08,
                },
            }
        },
        "claude_strategic_directives": {"macro_regime": "VOLATILITY_FREEZE"},
        "raw_features": {"vol_regime_percentile": 0.08},
    }
    qwen_res = {
        "direction": "YES",
        "decision": "EXECUTE",
        "confidence": 92.0,
        "playbook": "QWEN_QLORA_GATE",
        "model": "kalshi-qwen25vl:7b",
        "reason": "[Qwen7B-QLoRA] Positive-EV YES setup",
        "latency_s": 4.2,
    }
    claude_res = {"available": False, "direction": "PASS", "confidence": 50.0, "model": "challenger_disabled"}

    verdict = reconcile_council_verdicts(qwen_res, claude_res, dossier, allow_pass=True)
    assert verdict["direction"] == "YES"
    assert verdict["confidence"] == 92.0


def test_broadcaster_pure_ai_qwen_late_window_bypasses_edge_model_and_executes(isolated_env, monkeypatch):
    """
    End-to-end AutoExecutor.evaluate_and_execute_saas_users() for user 7 profile:
    pure_ai_mode=1, gemini_every_interval_enabled=0, min_edge_cents=5.0, target_asset='BTC,ETH,SOL'.
    Verifies:
      1) Cached Qwen NO @ 88% at sec_elapsed=580s stays valid in get_or_create_master_decision.
      2) Stale historical edge_model.json (would_allow=0) does NOT block Pure AI execution.
      3) SOL is allowed when explicitly present in user.target_asset despite entry_rules=['BTC','ETH'].
    """
    import json
    import os
    import uuid
    from backend.btc.auto_executor.executor import AutoExecutor
    from backend.btc.auto_executor import saas_broadcaster as sb
    from backend.btc import edge_model

    # Write a blocking edge_model.json (matches live backend/data/edge_model.json) and BTC/ETH-only entry_rules.json
    data_dir = str(isolated_env)
    with open(os.path.join(data_dir, "edge_model.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "fitted_at": "2026-11-15T21:30:00-04:00",
                "asset_effect": {"BTC": -0.00888, "ETH": -0.00453, "SOL": 0.00539},
                "band_effect": {"50-70": 0.02785},
            },
            f,
        )
    with open(os.path.join(data_dir, "entry_rules.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "enabled": True,
                "allowed_assets": ["BTC", "ETH"],
                "min_entry_price": 0.35,
                "max_entry_price": 0.70,
            },
            f,
        )
    edge_model._model_cache.update(mtime=None, model=None)
    edge_model._rules_cache.update(mtime=None, rules=dict(edge_model.DEFAULT_RULES))

    uid, user = _create_user(pure_ai_mode=1, gemini_every_interval_enabled=0)
    user["target_asset"] = "BTC,ETH,SOL"
    user["min_edge_cents"] = 5.0
    user["edge_gate_enabled"] = 1

    ticker, _ = _setup_broadcaster_env(
        monkeypatch,
        isolated_env,
        user,
        spot=94950.0,
        strike=95000.0,
        yes_ask=0.45,
        no_ask=0.57,
        vol_pct=0.55,
        forecast_side="NO",
        sec_left=320,  # sec_elapsed = 580s (> 195s, <= 600s)
    )

    # Populate _MASTER_CACHE directly (exercising real get_or_create_master_decision + _is_cached_decision_valid)
    with gate._CACHE_LOCK:
        gate._MASTER_CACHE[("BTC", ticker, True)] = {
            "direction": "NO",
            "decision": "EXECUTE",
            "confidence": 88.0,
            "reason": "[Qwen7B-QLoRA] Positive-EV NO setup at 57c",
            "playbook": "QWEN_QLORA_GATE",
            "model": "kalshi-qwen25vl:7b (Lead) & gemini-3.5-flash-lite",
            "is_unanimous": True,
            "tier": 1,
            "timestamp": time.time() - 5.0,
        }

    monkeypatch.setattr(
        "backend.btc.prophet_engine.compute_prophet_fair_value",
        lambda **kw: {"ev_yes_cents": -10.0, "ev_no_cents": 4.2, "p_prophet_yes_pct": 38.0, "p_prophet_no_pct": 62.0},
    )
    placed = []
    monkeypatch.setattr(
        sb.kalshi_trader,
        "place_order",
        lambda **kw: placed.append(kw) or {
            "success": True,
            "filled_price": 0.57,
            "count": 10,
            "client_order_id": f"ord-{uuid.uuid4().hex[:6]}",
            "total_cost": 5.70,
        },
    )

    executor = AutoExecutor()
    executor.asset = "BTC"
    executor.broadcast_trades = True
    executor._last_saas_eval_time = 0.0
    executor.evaluate_and_execute_saas_users()

    assert len(placed) == 1
    assert placed[0]["side"] == "no"
    assert placed[0]["ticker"] == ticker

    # Also verify SOL is allowed when explicitly in user.target_asset despite entry_rules=['BTC', 'ETH']
    sol_ok, sol_why = edge_model.check_entry_rules(
        "KXSOL15M-26NOV152100-00",
        0.58,
        allowed_assets_override=["SOL"],
    )
    assert sol_ok is True, sol_why
