"""
Cross-LLM Strategic Council Arbiter for Kalshi 15M Binary Options.

Architecture:
- Google Gemini 3.8 Flash operates as the PRIMARY LEAD TACTICAL HEAD TRADER:
  Sub-2s execution, native multimodal PNG chart vision, wick geometry, and orderflow.
- Anthropic Claude 3.5 Sonnet operates as the ASYNCHRONOUS STRATEGIC CO-PILOT:
  Pre-loaded macro directives, dynamic loss regime guards, and volatility corridor limits.
"""

import logging
import math
import os
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def _safe_float(val: Any, default: float) -> float:
    if val is None:
        return default
    try:
        f = float(val)
        return default if math.isnan(f) else f
    except (ValueError, TypeError):
        return default


def is_claude_enabled() -> bool:
    # Explicitly disabled per user preference: 100% pure Gemini sovereign execution
    return False


def _query_gemini_challenger(
    dossier: Dict[str, Any],
    allow_pass: bool = True,
    chart_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    # Challenger sub-call disabled per user directive to eliminate redundant tokens.
    # Single-pass Lead Gemini 3.8 Flash drives 100% of decisions.
    return {
        "available": False,
        "direction": "PASS",
        "confidence": 50.0,
        "reason": "Challenger sub-call disabled for single-pass Lead Master Trader",
        "model": "challenger_disabled",
        "latency_s": 0.0,
    }


def evaluate_math_guards(
    dossier: Optional[Dict[str, Any]] = None,
    g_dir: str = "PASS",
    g_conf: float = 50.0,
    allow_pass: bool = True,
    asset: str = "BTC",
    spot: Optional[float] = None,
    strike: Optional[float] = None,
    indicators: Optional[Dict[str, Any]] = None,
    cushion_min: Optional[float] = None,
    c_dir: str = "PASS",
    c_available: bool = False,
    **kwargs: Any,
) -> Dict[str, Any]:
    """
    Evaluates 4 physical and volatility safety invariants:
    1. Spot-Above-Strike Guard (Rule 1)
    2. Cushion Boundaries Guard (Pin-risk deadzone)
    3. Oversold Shorting Ban (Rule 2)
    4. Overbought Buying Ban & Negative CVD Absorption Guard (Rule 2b)
    5. Physical Trend Alignment Guard (EMA9/EMA21 + VWAP)
    """
    if dossier is None or not isinstance(dossier, dict):
        dossier = {}

    contract = ((dossier.get("contract") if isinstance(dossier, dict) else None) or {})
    orderflow = ((dossier.get("orderflow") if isinstance(dossier, dict) else None) or {})
    asset = contract.get("asset", asset or "BTC")
    ds = ((dossier.get("dynamic_strike_and_regime_selector") if isinstance(dossier, dict) else None) or {})
    delta_buf = ds.get("delta_buffer_status", {}) if isinstance(ds, dict) else {}
    spot_minus_strike = _safe_float(delta_buf.get("spot_minus_strike"), 0.0)

    if spot is not None and strike is not None:
        spot_minus_strike = float(spot) - float(strike)
    elif spot_minus_strike == 0.0 and isinstance(contract, dict):
        if "spot_minus_strike" in contract and contract.get("spot_minus_strike") is not None:
            spot_minus_strike = _safe_float(contract.get("spot_minus_strike"), 0.0)
        elif ("current_spot" in contract or "current_spot_price" in contract) and "strike_price" in contract:
            spot_val = _safe_float(contract.get("current_spot") if contract.get("current_spot") is not None else contract.get("current_spot_price"), 0.0)
            strike_val = _safe_float(contract.get("strike_price"), 0.0)
            if spot_val > 0 and strike_val > 0:
                spot_minus_strike = spot_val - strike_val

    pa = (dossier.get("price_action_and_indicators") or {}) if isinstance(dossier, dict) else {}
    c_sum = (pa.get("candle_summary") or {}) if isinstance(pa, dict) else {}
    c_inds = dict(c_sum.get("indicators") or pa.get("indicators") or {}) if isinstance(c_sum, dict) else {}
    if indicators and isinstance(indicators, dict):
        c_inds.update(indicators)

    arb_e9 = _safe_float(c_inds.get("ema_9"), 0.0)
    arb_e21 = _safe_float(c_inds.get("ema_21"), 0.0)
    arb_rsi = _safe_float(c_inds.get("rsi"), 50.0)
    arb_vwap = _safe_float(c_inds.get("vwap"), 0.0)
    arb_spot = float(spot if spot is not None else (_safe_float(contract.get("current_spot"), 0.0) or _safe_float(contract.get("current_spot_price"), 0.0)))
    arb_u_wick = _safe_float(c_sum.get("upper_wick_pct"), 0.0)
    arb_l_wick = _safe_float(c_sum.get("lower_wick_pct"), 0.0)
    arb_atr = _safe_float(c_inds.get("atr"), 0.0)
    arb_bb_b_slope = _safe_float(c_inds.get("bb_b_slope") if c_inds.get("bb_b_slope") is not None else c_inds.get("bb_slope"), 0.0)
    arb_bb_pct_b = _safe_float(c_inds.get("bb_percent_b") if c_inds.get("bb_percent_b") is not None else c_inds.get("bb_pct_b"), 0.5)
    arb_cvd = _safe_float(c_inds.get("cvd") if c_inds.get("cvd") is not None else orderflow.get("cvd"), 0.0)

    claude_directive = (dossier or {}).get("claude_strategic_directives") or {}
    default_cushion = 35.0 if asset == "BTC" else (0.35)
    min_cushion = float(cushion_min if cushion_min is not None else (claude_directive.get("min_cushion_dollars", default_cushion) or default_cushion))
    min_cushion_guard = max(15.0 if asset == "BTC" else 1.5, 0.15 * arb_atr if arb_atr > 0 else 0.0)

    # 1. Spot-Above-Strike Guard
    spot_above_strike_cond = bool(g_dir == "NO" and spot_minus_strike > min_cushion_guard and arb_bb_b_slope >= 0.0)
    if spot_above_strike_cond:
        spot_above_strike_status = "ACTIVE_VETO" if allow_pass else "FLIP_YES"
    else:
        spot_above_strike_status = "CLEARED"

    guard_spot_above_strike = {
        "name": "Spot-Above-Strike Guard",
        "triggered": spot_above_strike_cond,
        "status": spot_above_strike_status,
        "verdict": spot_above_strike_status,
        "spot_minus_strike": round(spot_minus_strike, 2),
        "min_cushion_guard": round(min_cushion_guard, 2),
        "bb_slope": round(arb_bb_b_slope, 4),
    }

    # 2. Cushion Boundaries Guard
    in_deadzone = bool(abs(spot_minus_strike) < min_cushion)
    cushion_status = "DEADZONE" if in_deadzone else "SAFE"
    guard_cushion_boundaries = {
        "name": "Cushion Boundaries Guard",
        "triggered": in_deadzone,
        "status": cushion_status,
        "verdict": cushion_status,
        "current_buffer": round(abs(spot_minus_strike), 2),
        "min_cushion": round(min_cushion, 2),
        "in_deadzone": in_deadzone,
    }

    # 3. Oversold Shorting Ban
    oversold_cond = bool(g_dir == "NO" and arb_rsi < 42.0 and arb_bb_pct_b < 0.15 and arb_cvd > -15000.0 and not (0 < arb_e9 < arb_e21))
    oversold_status = "SHORT_BAN" if oversold_cond else "CLEARED"
    guard_oversold_shorting_ban = {
        "name": "Oversold Shorting Ban",
        "triggered": oversold_cond,
        "status": oversold_status,
        "verdict": oversold_status,
        "rsi": round(arb_rsi, 2),
        "bb_percent_b": round(arb_bb_pct_b, 4),
        "cvd_flow": round(arb_cvd, 2),
    }

    # 3b. Overbought Buying Ban & Bearish CVD Absorption Guard
    overbought_cond = bool(g_dir == "YES" and ((arb_rsi > 66.0 and arb_bb_pct_b > 0.85) or (arb_rsi > 64.0 and arb_cvd < -5000.0)))
    overbought_status = "BUY_BAN" if overbought_cond else "CLEARED"
    guard_overbought_buying_ban = {
        "name": "Overbought Buying Ban",
        "triggered": overbought_cond,
        "status": overbought_status,
        "verdict": overbought_status,
        "rsi": round(arb_rsi, 2),
        "bb_percent_b": round(arb_bb_pct_b, 4),
        "cvd_flow": round(arb_cvd, 2),
    }

    # 4. Physical Trend Alignment Guard (exempts unanimous RSI >= 70 / RSI <= 30 exhaustion reversals)
    taker_cvd_g = (dossier.get("realtime_taker_aggressor_cvd") or {}) if isinstance(dossier, dict) else {}
    cvd_of_g = (dossier.get("cvd_orderflow_delta") or {}) if isinstance(dossier, dict) else {}
    live_cvd_g = _safe_float(
        taker_cvd_g.get("cvd_5m")
        if taker_cvd_g.get("cvd_5m") is not None
        else (cvd_of_g.get("cvd_3bar_delta") if cvd_of_g.get("cvd_3bar_delta") is not None else arb_cvd),
        arb_cvd,
    )
    unanimous_ob_rev = bool(g_dir == "NO" and c_available and str(c_dir).upper().strip() == "NO" and arb_rsi >= 70.0)
    unanimous_os_rev = bool(g_dir == "YES" and c_available and str(c_dir).upper().strip() == "YES" and arb_rsi <= 30.0)
    bullish_trend_veto = bool(
        g_dir == "NO"
        and not unanimous_ob_rev
        and (arb_e9 > arb_e21 > 0)
        and spot_minus_strike > 0.0
        and (arb_vwap > 0 and arb_spot > arb_vwap)
        and live_cvd_g >= 0.0
        and arb_u_wick < 45.0
    )
    bearish_trend_veto = bool(
        g_dir == "YES"
        and not unanimous_os_rev
        and (0 < arb_e9 < arb_e21)
        and spot_minus_strike < 0.0
        and (arb_vwap > 0 and arb_spot < arb_vwap)
        and live_cvd_g <= 0.0
        and arb_l_wick < 45.0
    )
    trend_veto = bool(bullish_trend_veto or bearish_trend_veto)
    trend_status = "TREND_VETO" if trend_veto else "ALIGNED"
    guard_trend_alignment = {
        "name": "Physical Trend Alignment",
        "triggered": trend_veto,
        "status": trend_status,
        "verdict": trend_status,
        "ema_9": round(arb_e9, 2),
        "ema_21": round(arb_e21, 2),
        "spot": round(arb_spot, 2),
        "vwap": round(arb_vwap, 2),
        "unanimous_exhaustion_exempt": bool(unanimous_ob_rev or unanimous_os_rev),
    }

    return {
        "spot_above_strike": guard_spot_above_strike,
        "cushion_boundaries": guard_cushion_boundaries,
        "oversold_shorting_ban": guard_oversold_shorting_ban,
        "overbought_buying_ban": guard_overbought_buying_ban,
        "trend_alignment": guard_trend_alignment,
    }


def _build_council_payload(
    direction: str,
    confidence: float,
    playbook: str,
    strike_strategy: str,
    model: str,
    reason: str,
    latency_s: float,
    mode: str,
    gemini_res: Dict[str, Any],
    claude_res: Dict[str, Any],
    math_guards: Dict[str, Any],
    active: bool = True,
    consensus_status: Optional[str] = None,
    unanimity_multiplier: float = 1.0,
) -> Dict[str, Any]:
    g_dir = str(gemini_res.get("direction", "PASS")).upper().strip()
    g_conf = float(gemini_res.get("confidence", 50.0) or 50.0)
    g_model = str(gemini_res.get("model", os.getenv("GEMINI_MODEL", "gemini-3.8-flash")))
    g_pb = str(gemini_res.get("playbook", "TREND_EXPANSION"))
    g_reason = str(gemini_res.get("reason", ""))
    g_avail = bool(gemini_res.get("available", True))

    c_dir = str(claude_res.get("direction", "PASS")).upper().strip()
    c_conf = float(claude_res.get("confidence", 50.0) or 50.0)
    c_model = str(claude_res.get("model", "gemini-3.5-flash-lite (Risk Challenger)" if not is_claude_enabled() else "claude-sonnet-5-5"))
    c_pb = str(claude_res.get("playbook", "DELTA_DEFENSE"))
    c_reason = str(claude_res.get("reason", ""))
    c_avail = bool(claude_res.get("available", False))

    if consensus_status is None:
        if mode == "UNANIMOUS_CONFLUENCE":
            consensus_status = "AGREEMENT"
        elif "PASS" in mode and mode != "GEMINI_PASS_CONSENSUS":
            consensus_status = "VETO"
        elif "FLIP" in mode or ("YES" in mode and g_dir == "NO"):
            consensus_status = "VETO"
        elif mode == "GEMINI_PASS_CONSENSUS":
            consensus_status = "AGREEMENT" if c_dir == "PASS" else "DIVERGENCE"
        elif mode in ("GEMINI_LEAD_DECISION", "EVERY_INTERVAL_GEMINI_LEAD"):
            consensus_status = "DIVERGENCE"
        elif g_dir == c_dir:
            consensus_status = "AGREEMENT"
        else:
            consensus_status = "DIVERGENCE"

    is_unanimous = (consensus_status == "AGREEMENT" and g_dir == c_dir and g_dir in ("YES", "NO", "PASS"))

    in_deadzone = bool(math_guards.get("cushion_boundaries", {}).get("in_deadzone"))
    trend_vetoed = bool(math_guards.get("trend_alignment", {}).get("triggered"))
    risk_level = "HIGH" if (in_deadzone or trend_vetoed) else ("MEDIUM" if c_dir == "PASS" else "LOW")

    lead_trader = {
        "role": f"Lead Tactical Trader ({g_model})",
        "model": g_model,
        "direction": g_dir,
        "confidence": g_conf,
        "playbook": g_pb,
        "reason": g_reason,
        "available": g_avail,
    }

    risk_challenger = {
        "role": "Risk Challenger (Claude Sonnet 3.7)" if is_claude_enabled() else "Risk Challenger (Gemini 3.5 Flash Lite)",
        "model": c_model,
        "direction": c_dir,
        "confidence": c_conf,
        "risk_level": risk_level,
        "playbook": c_pb,
        "reason": c_reason,
        "available": c_avail,
    }

    consensus = {
        "status": consensus_status,
        "mode": mode,
        "is_unanimous": is_unanimous,
        "final_direction": direction,
        "final_confidence": float(confidence),
        "unanimity_multiplier": float(unanimity_multiplier),
    }

    gemini_legacy = {
        "direction": g_dir,
        "confidence": g_conf,
        "model": g_model,
        "playbook": g_pb,
        "available": g_avail,
        "reason": g_reason,
    }
    claude_legacy = {
        "direction": c_dir,
        "confidence": c_conf,
        "model": c_model,
        "playbook": c_pb,
        "available": c_avail,
        "reason": c_reason,
    }

    council = {
        "active": active,
        "mode": mode,
        "consensus_direction": direction,
        "gemini": gemini_legacy,
        "claude": claude_legacy,
        "lead_trader": lead_trader,
        "risk_challenger": risk_challenger,
        "consensus": consensus,
        "math_guards": math_guards,
    }

    return {
        "direction": direction,
        "confidence": float(confidence),
        "playbook": playbook,
        "strike_strategy": strike_strategy,
        "model": model,
        "reason": reason,
        "latency_s": latency_s,
        "timestamp": time.time(),
        "is_unanimous": is_unanimous,
        "council": council,
        "lead_trader": lead_trader,
        "risk_challenger": risk_challenger,
        "consensus": consensus,
        "math_guards": math_guards,
    }


def reconcile_council_verdicts(
    gemini_res: Dict[str, Any],
    claude_res: Dict[str, Any],
    dossier: Dict[str, Any],
    allow_pass: bool = True,
) -> Dict[str, Any]:
    """
    Reconciles tactical execution from Lead Head Trader Gemini 3.8 Flash
    with strategic co-pilot intelligence from Claude 3.5 Sonnet.
    """
    g_available = bool(gemini_res.get("available", True))
    g_dir = str(gemini_res.get("direction", "PASS")).upper().strip()
    g_conf = float(gemini_res.get("confidence", 50.0) or 50.0)
    g_reason = str(gemini_res.get("reason", ""))
    g_model = str(gemini_res.get("model", os.getenv("GEMINI_MODEL", "gemini-3.8-flash")))
    g_pb = str(gemini_res.get("playbook", "TREND_EXPANSION"))
    g_lat = float(gemini_res.get("latency_s", 0.0) or 0.0)

    c_available = bool(claude_res.get("available", False))
    c_dir = str(claude_res.get("direction", "PASS")).upper().strip()
    c_conf = float(claude_res.get("confidence", 50.0) or 50.0)
    c_reason = str(claude_res.get("reason", ""))
    c_model = str(claude_res.get("model", "gemini-3.5-flash (Challenger)" if not is_claude_enabled() else "claude-sonnet-5-5"))
    c_pb = str(claude_res.get("playbook", "TREND_EXPANSION"))

    contract = ((dossier.get("contract") if isinstance(dossier, dict) else None) or {})
    orderflow = ((dossier.get("orderflow") if isinstance(dossier, dict) else None) or {})
    asset = contract.get("asset", "BTC")
    ds = ((dossier.get("dynamic_strike_and_regime_selector") if isinstance(dossier, dict) else None) or {})
    delta_buf = ds.get("delta_buffer_status", {}) if isinstance(ds, dict) else {}
    spot_minus_strike = _safe_float(delta_buf.get("spot_minus_strike"), 0.0)

    if spot_minus_strike == 0.0 and isinstance(contract, dict):
        if "spot_minus_strike" in contract and contract.get("spot_minus_strike") is not None:
            spot_minus_strike = _safe_float(contract.get("spot_minus_strike"), 0.0)
        elif ("current_spot" in contract or "current_spot_price" in contract) and "strike_price" in contract:
            spot_val = _safe_float(contract.get("current_spot") if contract.get("current_spot") is not None else contract.get("current_spot_price"), 0.0)
            strike_val = _safe_float(contract.get("strike_price"), 0.0)
            if spot_val > 0 and strike_val > 0:
                spot_minus_strike = spot_val - strike_val

    # Ingest pre-loaded strategic directives from Claude
    from backend.btc.claude_strategic_director import get_asset_directive
    claude_directive = (dossier or {}).get("claude_strategic_directives") or get_asset_directive(asset) or {}
    macro_regime = claude_directive.get("macro_regime", "EQUILIBRIUM_TRANSITION")
    side_bias = claude_directive.get("side_bias", "NEUTRAL_BALANCED")
    min_cushion = float(claude_directive.get("min_cushion_dollars", 14.0 if asset == "BTC" else 1.5))

    # Evaluate structured math guards across all 4 invariants
    math_guards = evaluate_math_guards(
        dossier,
        g_dir=g_dir,
        g_conf=g_conf,
        allow_pass=allow_pass,
        asset=asset,
        c_dir=c_dir,
        c_available=c_available,
    )

    # 1. Fallback to Claude only if Gemini completely crashed/errored
    if not g_available and c_available and c_dir in ("YES", "NO", "PASS"):
        chosen_dir = c_dir
        chosen_mode = "STANDALONE_CLAUDE_BACKUP"
        chosen_reason = f"Standalone Claude backup fallback: {c_reason}"
        if not allow_pass and chosen_dir == "PASS":
            if abs(spot_minus_strike) >= (15.0 if asset == "BTC" else 1.5):
                chosen_dir = "YES" if spot_minus_strike > 0 else "NO"
                chosen_reason = f"Standalone Claude backup forced resolution: spot cushion ${spot_minus_strike:+.1f} mandates {chosen_dir}."
            else:
                ml_prob_val = _safe_float(((dossier.get("local_ai_models") or {}).get("ml_ensemble_prob_above_strike_pct") if isinstance(dossier, dict) else None), 50.0)
                chosen_dir = "YES" if ml_prob_val >= 50.0 else "NO"
                chosen_reason = f"Standalone Claude backup forced resolution: ML probability {ml_prob_val:.1f}% mandates {chosen_dir}."
            chosen_mode = "STANDALONE_CLAUDE_BACKUP_FORCED"

        return _build_council_payload(
            direction=chosen_dir,
            confidence=c_conf if chosen_dir == c_dir else 60.0,
            playbook=c_pb,
            strike_strategy="DEFENSIVE_ITM_BUFFER",
            model=c_model,
            reason=chosen_reason,
            latency_s=g_lat,
            mode=chosen_mode,
            gemini_res=gemini_res,
            claude_res=claude_res,
            math_guards=math_guards,
            active=False,
            consensus_status="DIVERGENCE",
        )

    # Hard Physical Trend Alignment Guard on Gemini Tactical Primacy
    pa = (dossier.get("price_action_and_indicators") or {}) if isinstance(dossier, dict) else {}
    c_sum = (pa.get("candle_summary") or {}) if isinstance(pa, dict) else {}
    c_inds = (c_sum.get("indicators") or pa.get("indicators") or {}) if isinstance(c_sum, dict) else {}
    arb_e9 = _safe_float(c_inds.get("ema_9"), 0.0)
    arb_e21 = _safe_float(c_inds.get("ema_21"), 0.0)
    arb_rsi = _safe_float(c_inds.get("rsi"), 50.0)
    arb_vwap = _safe_float(c_inds.get("vwap"), 0.0)
    arb_spot = float(_safe_float(contract.get("current_spot"), 0.0) or _safe_float(contract.get("current_spot_price"), 0.0))
    arb_u_wick = _safe_float(c_sum.get("upper_wick_pct"), 0.0)
    arb_l_wick = _safe_float(c_sum.get("lower_wick_pct"), 0.0)
    arb_atr = _safe_float(c_inds.get("atr"), 0.0)
    arb_bb_b_slope = _safe_float(c_inds.get("bb_b_slope") if c_inds.get("bb_b_slope") is not None else c_inds.get("bb_slope"), 0.0)
    arb_bb_pct_b = _safe_float(c_inds.get("bb_percent_b") if c_inds.get("bb_percent_b") is not None else c_inds.get("bb_pct_b"), 0.5)
    arb_cvd = _safe_float(c_inds.get("cvd") if c_inds.get("cvd") is not None else orderflow.get("cvd"), 0.0)

    # ── MANDATORY CONFLUENCE & DCS GUARDRAIL ──
    _is_qwen_lead = (
        str(gemini_res.get("playbook", "")) == "QWEN_QLORA_GATE"
        or ("qwen" in str(g_model).lower())
        or ("shadow_ai" in str(g_model).lower())
    )

    # Multi-Timeframe ROC Divergence Guard: Guard against buying tops when 1h macro trend is down
    roc_info = (dossier.get('multi_timeframe_roc') or {}) if isinstance(dossier, dict) else {}
    if not roc_info:
        roc_info = ((dossier.get('micro_and_lead') or {}).get('opening_1m_micro_trend', {}).get('multi_timeframe_roc') or {})
    roc_15m = _safe_float(roc_info.get('roc_15m'), 0.0)
    roc_1h = _safe_float(roc_info.get('roc_1h'), 0.0)
    if not _is_qwen_lead and g_dir == 'YES' and roc_1h < -0.20 and arb_rsi > 60.0:
        logger.warning(f'[CouncilArbiter] Macro ROC Guard: Gemini proposed YES, but 1h ROC is down ({roc_1h:.2f}%) and RSI is elevated ({arb_rsi:.1f}). Vetoing top.')
        if allow_pass:
            return _build_council_payload(direction='PASS', confidence=50.0, playbook='DELTA_DEFENSE', strike_strategy='DEFENSIVE_ITM_BUFFER', model=f'{g_model} + Macro ROC Guard', reason=f'Macro ROC Guard: Negative 1h trend ({roc_1h:.2f}%) and RSI={arb_rsi:.1f} vetoes YES.', latency_s=g_lat, mode='MACRO_ROC_VETO_PASS', gemini_res=gemini_res, claude_res=claude_res, math_guards=math_guards, consensus_status='VETO')
        else:
            return _build_council_payload(direction='NO', confidence=70.0, playbook='MEAN_REVERSION', strike_strategy='MACRO_FADE', model=f'{g_model} + Macro ROC Aligner', reason=f'Macro ROC Guard: Fading into negative 1h trend ({roc_1h:.2f}%). Mandating NO.', latency_s=g_lat, mode='MACRO_ROC_ALIGN_NO', gemini_res=gemini_res, claude_res=claude_res, math_guards=math_guards, consensus_status='AGREEMENT')

    # Retrieve directional confluence score (-9.5 to +9.5)
    dc_obj = (dossier.get("directional_confluence_score") or {}) if isinstance(dossier, dict) else {}
    arb_dc_score = _safe_float(
        dc_obj.get("score") if isinstance(dc_obj, dict) else (
            (dossier.get("local_ai_models") or {}).get("directional_confluence_score")
        ),
        0.0,
    )
    # If Gemini proposed YES but DCS is deeply negative (<= -2.0) or spot is collapsing below strike with negative DCS, block YES (bypassed for Pure Qwen Lead)
    if not _is_qwen_lead and g_dir == "YES" and (arb_dc_score <= -2.0 or (spot_minus_strike < -0.08 * (arb_atr if arb_atr > 0 else 150.0) and arb_dc_score < 0)):
        logger.warning(
            f"[CouncilArbiter] 🛑 DCS Bearish Confluence Guard: Gemini proposed YES, but Directional Confluence is deeply bearish "
            f"(DCS={arb_dc_score:+.1f}, Spot-Strike=${spot_minus_strike:+.2f}). Blocking contrarian YES."
        )
        if allow_pass:
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{g_model} + DCS Guard",
                reason=f"🛡️ DCS Confluence Guard: Deep bearish momentum (DCS={arb_dc_score:+.1f}, Spot Cushion=${spot_minus_strike:+.2f}) vetoes contrarian YES.",
                latency_s=g_lat,
                mode="DCS_BEAR_VETO_PASS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )
        else:
            return _build_council_payload(
                direction="NO",
                confidence=70.0,
                playbook="TREND_EXPANSION",
                strike_strategy="TREND_CONTINUATION",
                model=f"{g_model} + DCS Bearish Aligner",
                reason=f"🎯 DCS Confluence Guard: Reconciled with bearish momentum (DCS={arb_dc_score:+.1f}, Cushion=${spot_minus_strike:+.2f}). Mandating NO.",
                latency_s=g_lat,
                mode="DCS_BEAR_ALIGN_NO",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="AGREEMENT",
            )
    elif not _is_qwen_lead and g_dir == "NO" and (arb_dc_score >= 2.0 or (spot_minus_strike > 0.08 * (arb_atr if arb_atr > 0 else 150.0) and arb_dc_score > 0)):
        logger.warning(
            f"[CouncilArbiter] 🛑 DCS Bullish Confluence Guard: Gemini proposed NO, but Directional Confluence is deeply bullish "
            f"(DCS={arb_dc_score:+.1f}, Spot-Strike=${spot_minus_strike:+.2f}). Blocking contrarian NO."
        )
        if allow_pass:
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{g_model} + DCS Guard",
                reason=f"🛡️ DCS Confluence Guard: Strong bullish momentum (DCS={arb_dc_score:+.1f}, Spot Cushion=${spot_minus_strike:+.2f}) vetoes contrarian NO.",
                latency_s=g_lat,
                mode="DCS_BULL_VETO_PASS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )
        else:
            return _build_council_payload(
                direction="YES",
                confidence=70.0,
                playbook="TREND_EXPANSION",
                strike_strategy="TREND_CONTINUATION",
                model=f"{g_model} + DCS Bullish Aligner",
                reason=f"🎯 DCS Confluence Guard: Reconciled with bullish momentum (DCS={arb_dc_score:+.1f}, Cushion=${spot_minus_strike:+.2f}). Mandating YES.",
                latency_s=g_lat,
                mode="DCS_BULL_ALIGN_YES",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="AGREEMENT",
            )

    # ── REMEDIATION RULE 1: Spot-Above-Strike Guard ──
    # If Spot > Strike + 0.15 ATR and BB %b slope >= 0, never allow contrarian NO
    min_cushion_guard = max(15.0 if asset == "BTC" else 1.5, 0.15 * arb_atr if arb_atr > 0 else 0.0)
    if not _is_qwen_lead and g_dir == "NO" and spot_minus_strike > min_cushion_guard and arb_bb_b_slope >= 0.0:
        if allow_pass:
            logger.warning(
                f"[CouncilArbiter] 🛑 Spot-Above-Strike Guard: Gemini proposed NO, but Spot is +${spot_minus_strike:.2f} above strike (>0.15 ATR) with positive BB slope ({arb_bb_b_slope:+.2f}). Vetoing to PASS."
            )
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{g_model} + Spot Guard",
                reason=f"🛡️ Spot-Above-Strike Guard: Spot is +${spot_minus_strike:.2f} above strike (>0.15 ATR) with positive BB slope (+{arb_bb_b_slope:.2f}). Vetoing contrarian NO.",
                latency_s=g_lat,
                mode="SPOT_ABOVE_STRIKE_PASS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )
        else:
            logger.info(f"[CouncilArbiter] 🔄 Spot-Above-Strike Guard: Flipping NO to YES to ride positive cushion.")
            return _build_council_payload(
                direction="YES",
                confidence=68.0,
                playbook="TREND_EXPANSION",
                strike_strategy="TREND_CONTINUATION",
                model=f"{g_model} + Spot Aligner",
                reason=f"🎯 Spot-Above-Strike Guard: Spot is +${spot_minus_strike:.2f} above strike (>0.15 ATR) with positive BB slope. Mandating YES.",
                latency_s=g_lat,
                mode="SPOT_ABOVE_STRIKE_YES",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )

    # ── REMEDIATION RULE 2: Oversold Shorting Ban ──
    # Block NO entries when RSI < 42 and BB %b < 0.15 unless 1m CVD confirms active dumping
    if not _is_qwen_lead and g_dir == "NO" and arb_rsi < 42.0 and arb_bb_pct_b < 0.15 and arb_cvd > -15000.0 and not (0 < arb_e9 < arb_e21):
        if allow_pass:
            logger.warning(
                f"[CouncilArbiter] 🛑 Oversold Shorting Ban: Gemini proposed NO at oversold support (RSI={arb_rsi:.1f} < 42, BB %b={arb_bb_pct_b:.2f} < 0.15, CVD={arb_cvd:,.0f}). Vetoing to PASS."
            )
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{g_model} + Oversold Guard",
                reason=f"🛡️ Oversold Shorting Ban: Blocked NO entry into oversold support (RSI={arb_rsi:.1f} < 42, BB %b={arb_bb_pct_b:.2f} < 0.15). Passing to prevent mean-reversion bounce loss.",
                latency_s=g_lat,
                mode="OVERSOLD_SHORT_BAN_PASS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )
        else:
            logger.info(f"[CouncilArbiter] 🔄 Oversold Shorting Ban: Flipping NO to YES on oversold bounce.")
            return _build_council_payload(
                direction="YES",
                confidence=68.0,
                playbook="MEAN_REVERSION",
                strike_strategy="OVERSOLD_BOUNCE",
                model=f"{g_model} + Oversold Bounce",
                reason=f"🎯 Oversold Shorting Ban: Blocked NO into oversold support (RSI={arb_rsi:.1f}, BB %b={arb_bb_pct_b:.2f}). Mandating YES to capture bounce.",
                latency_s=g_lat,
                mode="OVERSOLD_BOUNCE_YES",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )

    # ── REMEDIATION RULE 2B: Overbought Buying Ban & Bearish CVD Absorption Guard ──
    # Block YES entries when RSI > 66 & BB %b > 0.85, OR when RSI > 64 with aggressive negative CVD
    if not _is_qwen_lead and g_dir == "YES" and ((arb_rsi > 66.0 and arb_bb_pct_b > 0.85) or (arb_rsi > 64.0 and arb_cvd < -5000.0)):
        if allow_pass:
            logger.warning(
                f"[CouncilArbiter] 🛑 Overbought Buying Ban: Gemini proposed YES at overbought resistance / bearish CVD absorption "
                f"(RSI={arb_rsi:.1f}, BB %b={arb_bb_pct_b:.2f}, CVD={arb_cvd:,.0f}). Vetoing to PASS."
            )
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{g_model} + Overbought Guard",
                reason=f"🛡️ Overbought Buying Ban: Blocked YES entry into overbought resistance (RSI={arb_rsi:.1f}, CVD={arb_cvd:,.0f}). Passing to prevent blow-off top loss.",
                latency_s=g_lat,
                mode="OVERBOUGHT_BUY_BAN_PASS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )
        else:
            logger.info(f"[CouncilArbiter] 🔄 Overbought Buying Ban: Flipping YES to NO on overbought fade.")
            return _build_council_payload(
                direction="NO",
                confidence=68.0,
                playbook="MEAN_REVERSION",
                strike_strategy="OVERBOUGHT_FADE",
                model=f"{g_model} + Overbought Fade",
                reason=f"🎯 Overbought Buying Ban: Blocked YES into overbought resistance (RSI={arb_rsi:.1f}, CVD={arb_cvd:,.0f}). Mandating NO to capture fade.",
                latency_s=g_lat,
                mode="OVERBOUGHT_FADE_NO",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )

    # Unanimous Exhaustion Reversal Pass-Through
    liq_session = (dossier.get('liquidity_session_regime') or {}) if isinstance(dossier, dict) else {}
    is_night_compression = bool(liq_session.get('is_nocturnal_compression', False))
    pin_deadzone_limit = float(liq_session.get('pin_deadzone_dollars', 25.0) or 25.0)
    # (e.g. Trade #39: Lead + Challenger both NO at RSI >= 70)
    is_unanimous_overbought_reversal = bool(g_dir == "NO" and c_available and c_dir == "NO" and arb_rsi >= 70.0)
    is_unanimous_oversold_reversal = bool(g_dir == "YES" and c_available and c_dir == "YES" and arb_rsi <= 30.0)
    if is_unanimous_overbought_reversal and (arb_e9 > arb_e21 > 0):
        logger.info(
            f"[CouncilArbiter] ⚡ Unanimous Exhaustion Reversal Pass-Through: Lead ({g_conf:.0f}%) + Challenger ({c_conf:.0f}%) "
            f"unanimously call NO at overbought RSI={arb_rsi:.1f} >= 70.0 — bypassing Bullish Trend Guard."
        )
    elif is_unanimous_oversold_reversal and (0 < arb_e9 < arb_e21):
        logger.info(
            f"[CouncilArbiter] ⚡ Unanimous Exhaustion Reversal Pass-Through: Lead ({g_conf:.0f}%) + Challenger ({c_conf:.0f}%) "
            f"unanimously call YES at oversold RSI={arb_rsi:.1f} <= 30.0 — bypassing Bearish Trend Guard."
        )

    taker_cvd_r = (dossier.get("realtime_taker_aggressor_cvd") or {}) if isinstance(dossier, dict) else {}
    cvd_of_r = (dossier.get("cvd_orderflow_delta") or {}) if isinstance(dossier, dict) else {}
    live_cvd_r = _safe_float(
        taker_cvd_r.get("cvd_5m")
        if taker_cvd_r.get("cvd_5m") is not None
        else (cvd_of_r.get("cvd_3bar_delta") if cvd_of_r.get("cvd_3bar_delta") is not None else arb_cvd),
        arb_cvd,
    )

    if (
        not _is_qwen_lead
        and g_dir == "NO"
        and not is_unanimous_overbought_reversal
        and not (is_night_compression and abs(spot_minus_strike) < pin_deadzone_limit)
        and (arb_e9 > arb_e21 > 0)
        and spot_minus_strike > 0.0
        and (arb_vwap > 0 and arb_spot > arb_vwap)
        and live_cvd_r >= 0.0
        and arb_u_wick < 45.0
    ):
        if allow_pass:
            logger.warning(
                f"[CouncilArbiter] 🛑 Gemini proposed NO against established bullish uptrend "
                f"(EMA9={arb_e9:.1f} > EMA21={arb_e21:.1f}, Spot=${arb_spot:,.2f} > VWAP=${arb_vwap:,.2f}, RSI={arb_rsi:.1f}). "
                f"Vetoing to PASS to prevent counter-trend loss."
            )
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{g_model} + Trend Guard",
                reason=f"🛡️ Trend Alignment Guard: Gemini proposed NO, but 15m trend is strongly bullish (EMA9 > EMA21, Spot > VWAP, RSI={arb_rsi:.1f}). Passing to protect capital against counter-trend loss.",
                latency_s=g_lat,
                mode="TREND_ALIGNMENT_PASS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )
        else:
            # Smart EIT Re-Alignment: Flip to macro trend instead of taking counter-trend loss
            logger.info("[CouncilArbiter] 🎯 Smart EIT Trend Re-Alignment: Overriding weak NO with Macro Bullish Uptrend (YES).")
            return _build_council_payload(
                direction="YES",
                confidence=74.0,
                playbook="TREND_EXPANSION",
                strike_strategy="TREND_MOMENTUM",
                model=f"{g_model} + Smart Trend Re-Alignment",
                reason="🎯 Smart EIT Re-Alignment: Gemini proposed NO, but 15m trend is strongly bullish (EMA9 > EMA21). Mandating YES.",
                latency_s=g_lat,
                mode="SMART_TREND_REALIGN_YES",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                active=True,
                consensus_status="AGREEMENT",
            )

    if (
        not _is_qwen_lead
        and g_dir == "YES"
        and not is_unanimous_oversold_reversal
        and not (is_night_compression and abs(spot_minus_strike) < pin_deadzone_limit)
        and (0 < arb_e9 < arb_e21)
        and spot_minus_strike < 0.0
        and (arb_vwap > 0 and arb_spot < arb_vwap)
        and live_cvd_r <= 0.0
        and arb_l_wick < 45.0
    ):
        if allow_pass:
            logger.warning(
                f"[CouncilArbiter] 🛑 Gemini proposed YES against established bearish downtrend "
                f"(EMA9={arb_e9:.1f} < EMA21={arb_e21:.1f}, Spot=${arb_spot:,.2f} < VWAP=${arb_vwap:,.2f}, RSI={arb_rsi:.1f}). "
                f"Vetoing to PASS to prevent counter-trend loss."
            )
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{g_model} + Trend Guard",
                reason=f"🛡️ Trend Alignment Guard: Gemini proposed YES, but 15m trend is strongly bearish (EMA9 < EMA21, Spot < VWAP, RSI={arb_rsi:.1f}). Passing to protect capital against counter-trend loss.",
                latency_s=g_lat,
                mode="TREND_ALIGNMENT_PASS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )
        else:
            # Smart EIT Re-Alignment: Flip to macro trend instead of taking counter-trend loss
            logger.info("[CouncilArbiter] 🎯 Smart EIT Trend Re-Alignment: Overriding weak YES with Macro Bearish Downtrend (NO).")
            return _build_council_payload(
                direction="NO",
                confidence=74.0,
                playbook="TREND_EXPANSION",
                strike_strategy="TREND_MOMENTUM",
                model=f"{g_model} + Smart Trend Re-Alignment",
                reason="🎯 Smart EIT Re-Alignment: Gemini proposed YES, but 15m trend is strongly bearish (EMA9 < EMA21). Mandating NO.",
                latency_s=g_lat,
                mode="SMART_TREND_REALIGN_NO",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                active=True,
                consensus_status="AGREEMENT",
            )

    # 2. Lead Head Trader Gemini calls active YES or NO (Tactical Primacy)
    if g_dir in ("YES", "NO"):
        if allow_pass and (gemini_res.get("fallback") or gemini_res.get("available") is False):
            _g_disp_fb = "Shadow_AI" if ("qwen" in str(g_model).lower() or "shadow_ai" in str(g_model).lower() or _is_qwen_lead) else g_model
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="QWEN_QLORA_GATE" if _is_qwen_lead else "DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{_g_disp_fb} (Degraded Fallback)",
                reason=f"🛡️ Lead Trader ({_g_disp_fb}) unavailable/fallback; passing under allow_pass=True ({g_reason[:90]}).",
                latency_s=g_lat,
                mode="DEGRADED_LEAD_FALLBACK_PASS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )

        # Check alignment with Claude
        claude_agrees = (c_dir == g_dir) or (
            (g_dir == "YES" and side_bias == "BULLISH_BIAS") or
            (g_dir == "NO" and side_bias == "BEARISH_BIAS")
        )

        if claude_agrees:
            # Unanimous / Confluent agreement boosts conviction
            boosted_conf = min(95.0, round(g_conf * 1.10, 1))
            _g_disp = "Shadow_AI" if ("qwen" in str(g_model).lower() or "shadow_ai" in str(g_model).lower() or _is_qwen_lead) else g_model
            final_reason = f"🎯 Lead Trader ({_g_disp}, {g_conf:.0f}% on {g_pb}): {g_reason}"
            if c_reason and c_dir == g_dir:
                final_reason += f"\n🛡️ Risk Challenger ({c_conf:.0f}%): Confirms {g_dir} macro confluence ({c_reason[:90]}).\n"
            elif claude_directive.get("directive_for_gemini"):
                final_reason += f"\n🛡️ Strategic Directive (Claude): Aligns with {macro_regime} ({claude_directive['directive_for_gemini'][:90]})."

            return _build_council_payload(
                direction=g_dir,
                confidence=boosted_conf,
                playbook=g_pb,
                strike_strategy="BALANCED_CONFLUENCE",
                model=f"{_g_disp} (Lead) + {c_model}",
                reason=final_reason,
                latency_s=g_lat,
                mode="UNANIMOUS_CONFLUENCE",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="AGREEMENT",
                unanimity_multiplier=1.10,
            )

        # Challenger advises caution / PASS (e.g. pin-risk or macro freeze)
        if c_dir == "PASS" or macro_regime == "VOLATILITY_FREEZE":
            challenger_name = "Claude" if is_claude_enabled() else "CRO Challenger"
            if not _is_qwen_lead and macro_regime == "VOLATILITY_FREEZE" and allow_pass:
                return _build_council_payload(
                    direction="PASS",
                    confidence=50.0,
                    playbook="VOLATILITY_FREEZE",
                    strike_strategy="DEFENSIVE_ITM_BUFFER",
                    model=f"{g_model} + {c_model} (Macro Freeze)",
                    reason=f"🛡️ {challenger_name} Strategic Freeze: High volatility macro event imminent. Vetoing {g_dir} entry.",
                    latency_s=g_lat,
                    mode="MACRO_FREEZE_PASS",
                    gemini_res=gemini_res,
                    claude_res=claude_res,
                    math_guards=math_guards,
                    consensus_status="VETO",
                )

            # High-Edge Selective Alignment: If Lead Trader Gemini has solid conviction (>=60%)
            # and spot has even modest breathing room (>= $8 BTC) or 15m trend aligns,
            # execute Lead Trader conviction rather than passively vetoing to PASS.
            min_deadzone_floor = 8.0 if asset == "BTC" else 0.8
            if not _is_qwen_lead and allow_pass and abs(spot_minus_strike) < min_deadzone_floor and g_conf < 65.0:
                return _build_council_payload(
                    direction="PASS",
                    confidence=50.0,
                    playbook="DELTA_DEFENSE",
                    strike_strategy="DEFENSIVE_ITM_BUFFER",
                    model=f"{g_model} + {c_model}",
                    reason=f"🛡️ {challenger_name} Strategic Caution: Spot is only ${spot_minus_strike:+.1f} from strike (< ${min_deadzone_floor:.1f} strict pin). Passing.",
                    latency_s=g_lat,
                    mode="CRO_BUFFER_PASS",
                    gemini_res=gemini_res,
                    claude_res=claude_res,
                    math_guards=math_guards,
                    consensus_status="VETO",
                )

        if allow_pass:
            import math as _math
            _rf_arb = (dossier.get("raw_features") or {}) if isinstance(dossier, dict) else {}
            _pai_arb = (dossier.get("price_action_and_indicators") or {}) if isinstance(dossier, dict) else {}
            _pa_arb = ((_pai_arb.get("candle_summary") or {}).get("indicators") or _pai_arb.get("indicators") or {})
            _vp_arb = _rf_arb.get("vol_regime_percentile") if _rf_arb.get("vol_regime_percentile") is not None else _pa_arb.get("vol_regime_percentile")
            if _vp_arb is not None:
                try:
                    _vp_val = float(_vp_arb)
                    if _math.isfinite(_vp_val):
                        if 1.0 < _vp_val <= 100.0:
                            _vp_val /= 100.0
                        if not _is_qwen_lead and 0.0 <= _vp_val < 0.15 and g_conf < 80.0:
                            return _build_council_payload(
                                direction="PASS",
                                confidence=50.0,
                                playbook="DELTA_DEFENSE",
                                strike_strategy="DEFENSIVE_ITM_BUFFER",
                                model=f"{g_model} + {c_model}",
                                reason=f"🛡️ Dead Low-Vol Chop Guard: volPct={_vp_val:.2f} < 0.15 without unanimous high conviction ({g_dir} {g_conf:.0f}% vs {c_dir}). Passing.",
                                latency_s=g_lat,
                                mode="LOW_VOL_CHOP_PASS",
                                gemini_res=gemini_res,
                                claude_res=claude_res,
                                math_guards=math_guards,
                                consensus_status="VETO",
                            )
                except (TypeError, ValueError):
                    pass

        # Post-Qwen Dual-Flow Confirmation Guard:
        # When both Spot Taker/CVD flow and Kalshi Tape/L2 OBI oppose Lead's call (conf < 82%), pass (bypassed for Pure Qwen / Shadow_AI Lead).
        if not _is_qwen_lead and allow_pass and g_dir in ("YES", "NO") and g_conf < 82.0 and isinstance(dossier, dict):
            _tape = dossier.get("live_kalshi_tape_and_whale_flow") or {}
            _l2 = dossier.get("kalshi_microstructure_l2_oi_twap") or {}
            _taker = dossier.get("realtime_taker_aggressor_cvd") or {}
            _cvd_obj = dossier.get("cvd_orderflow_delta") or {}
            try:
                _k_imb = float(
                    _tape.get("net_taker_flow_ratio_minus1_to_plus1")
                    or _tape.get("tape_imbalance")
                    or _tape.get("imbalance")
                    or _l2.get("obi")
                    or 0.0
                )
                _s_delta = float(
                    _taker.get("net_aggressor_cvd")
                    or _taker.get("net_delta")
                    or _taker.get("aggressor_delta")
                    or _cvd_obj.get("cvd")
                    or 0.0
                )
                _dual_oppose = (
                    (g_dir == "YES" and _k_imb <= -0.15 and _s_delta < 0.0)
                    or (g_dir == "NO" and _k_imb >= 0.15 and _s_delta > 0.0)
                )
                if _dual_oppose:
                    return _build_council_payload(
                        direction="PASS",
                        confidence=50.0,
                        playbook="DELTA_DEFENSE",
                        strike_strategy="DEFENSIVE_ITM_BUFFER",
                        model=f"{g_model} + DualFlow Guard",
                        reason=f"🛡️ Dual-Flow Divergence Guard: Qwen {g_dir} {g_conf:.0f}% opposed by Kalshi flow ({_k_imb:+.2f}) and Spot CVD ({_s_delta:+.3f}). Passing.",
                        latency_s=g_lat,
                        mode="QWEN_DUAL_FLOW_DIVERGENCE_PASS",
                        gemini_res=gemini_res,
                        claude_res=claude_res,
                        math_guards=math_guards,
                        consensus_status="VETO",
                    )
            except (TypeError, ValueError):
                pass

        # Post-Qwen Counter-Trend Confluence Guard:
        # When Lead (< 80%) calls against all 3 of DCS (|dcs| >= 2.5), 5m ROC, and Spot-vs-Strike, pass (bypassed for Pure Qwen / Shadow_AI Lead).
        if not _is_qwen_lead and allow_pass and g_dir in ("YES", "NO") and g_conf < 80.0 and isinstance(dossier, dict):
            _roc = dossier.get("multi_timeframe_roc") or {}
            try:
                _roc_5m = float(_roc.get("roc_5m") or 0.0)
                _ct_oppose = (
                    (g_dir == "YES" and arb_dc_score <= -2.5 and _roc_5m < 0.0 and spot_minus_strike < 0.0)
                    or (g_dir == "NO" and arb_dc_score >= 2.5 and _roc_5m > 0.0 and spot_minus_strike > 0.0)
                )
                if _ct_oppose:
                    return _build_council_payload(
                        direction="PASS",
                        confidence=50.0,
                        playbook="DELTA_DEFENSE",
                        strike_strategy="DEFENSIVE_ITM_BUFFER",
                        model=f"{g_model} + Trend Guard",
                        reason=f"🛡️ Counter-Trend Confluence Guard: Qwen {g_dir} {g_conf:.0f}% opposed by DCS ({arb_dc_score:+.1f}), 5m ROC ({_roc_5m:+.3f}%), and Spot-Strike ({spot_minus_strike:+.2f}). Passing.",
                        latency_s=g_lat,
                        mode="QWEN_COUNTER_TREND_CONFLUENCE_PASS",
                        gemini_res=gemini_res,
                        claude_res=claude_res,
                        math_guards=math_guards,
                        consensus_status="VETO",
                    )
            except (TypeError, ValueError):
                pass

        # Otherwise, visual conviction leads execution
        _g_disp = "Shadow_AI" if ("qwen" in str(g_model).lower() or "shadow_ai" in str(g_model).lower()) else g_model
        lead_reason = f"🎯 Lead Trader ({_g_disp}, {g_dir} {g_conf:.0f}%): {g_reason}"
        if c_dir and c_dir != g_dir and c_available:
            challenger_title = "Risk Challenger"
            lead_reason += f"\n👁️ Note: {challenger_title} noted divergence ({c_dir}); executing chart vision."

        return _build_council_payload(
            direction=g_dir,
            confidence=g_conf,
            playbook=g_pb,
            strike_strategy="BALANCED_CONFLUENCE",
            model=f"{_g_disp} (Lead) & {c_model}",
            reason=lead_reason,
            latency_s=g_lat,
            mode="EVERY_INTERVAL_GEMINI_LEAD" if not allow_pass else "GEMINI_LEAD_DECISION",
            gemini_res=gemini_res,
            claude_res=claude_res,
            math_guards=math_guards,
            consensus_status="DIVERGENCE",
        )

    # 3. Lead Head Trader Gemini calls PASS
    if g_dir == "PASS":
        _is_qwen_lead = (
            str(gemini_res.get("playbook", "")) == "QWEN_QLORA_GATE"
            or ("qwen" in str(g_model).lower())
            or ("shadow_ai" in str(g_model).lower())
        )
        if allow_pass or _is_qwen_lead:
            # Normal mode: Safe pass in chop / deadzone
            _g_disp = "Shadow_AI" if ("qwen" in str(g_model).lower() or "shadow_ai" in str(g_model).lower() or _is_qwen_lead) else g_model
            pass_reason = f"🛡️ Lead Trader ({_g_disp}): Market in 50/50 equilibrium or deadzone pin-risk ({g_reason[:100]})."
            return _build_council_payload(
                direction="PASS",
                confidence=50.0,
                playbook="QWEN_QLORA_GATE" if _is_qwen_lead else "DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{_g_disp} + {c_model}",
                reason=pass_reason,
                latency_s=g_lat,
                mode="GEMINI_PASS_CONSENSUS",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="AGREEMENT" if c_dir == "PASS" else "DIVERGENCE",
            )
        else:
            # Every-Interval Mode: PASS forbidden, break tie via visual wicks + cushion
            candle_pa = (dossier.get("price_action_and_indicators") or {}) if isinstance(dossier, dict) else {}
            candle_sum = (candle_pa.get("candle_summary") or {}) if isinstance(candle_pa, dict) else {}
            upper_wick = float(candle_sum.get("upper_wick_pct", 0.0) or 0.0)
            lower_wick = float(candle_sum.get("lower_wick_pct", 0.0) or 0.0)

            # Check 15m Trend Alignment first for Every-Interval Accuracy
            inds = (candle_sum.get("indicators") or {}) if isinstance(candle_sum, dict) else {}
            arb_e9 = _safe_float(inds.get("ema_9"), 0.0)
            arb_e21 = _safe_float(inds.get("ema_21"), 0.0)
            arb_rsi = _safe_float(inds.get("rsi"), 50.0)
            arb_vwap = _safe_float(inds.get("vwap"), 0.0)
            arb_spot = float(_safe_float(contract.get("current_spot"), 0.0) or _safe_float(contract.get("current_spot_price"), 0.0))
            is_macro_bull = (arb_e9 > arb_e21 > 0) and (arb_vwap == 0.0 or arb_spot >= arb_vwap)
            is_macro_bear = (0 < arb_e9 < arb_e21) and (arb_vwap == 0.0 or arb_spot <= arb_vwap)

            if upper_wick >= 45.0 and lower_wick < 40.0:
                forced_dir = "NO"
                forced_thesis = f"Gemini Vision rejection upper wick ({upper_wick:.0f}%) capping price below strike"
            elif lower_wick >= 45.0 and upper_wick < 40.0:
                forced_dir = "YES"
                forced_thesis = f"Gemini Vision absorption lower wick ({lower_wick:.0f}%) defending price above strike"
            elif is_macro_bull and arb_rsi < 72.0:
                forced_dir = "YES"
                forced_thesis = f"Bullish Trend Continuation (EMA9 > EMA21, Spot > VWAP)"
            elif is_macro_bear and arb_rsi > 28.0:
                forced_dir = "NO"
                forced_thesis = f"Bearish Trend Continuation (EMA9 < EMA21, Spot < VWAP)"
            elif abs(spot_minus_strike) >= 15.0:
                forced_dir = "YES" if spot_minus_strike > 0 else "NO"
                forced_thesis = f"structural spot cushion of ${spot_minus_strike:+.1f} favoring theta capture"
            else:
                ml_prob_val = float((dossier.get("local_ai_models") or {}).get("ml_ensemble_prob_above_strike_pct", 50.0) or 50.0)
                forced_dir = "YES" if ml_prob_val >= 50.0 else "NO"
                forced_thesis = f"local micro-probability momentum of {ml_prob_val:.1f}%"

            return _build_council_payload(
                direction=forced_dir,
                confidence=60.0,
                playbook="DELTA_DEFENSE",
                strike_strategy="DEFENSIVE_ITM_BUFFER",
                model=f"{g_model} (Vision Lead) + {c_model}",
                reason=f"🎯 Head Trader Forced Resolution (Gemini Vision Lead): Direction mandated to {forced_dir} via {forced_thesis}.",
                latency_s=g_lat,
                mode="EVERY_INTERVAL_FORCED_COUNCIL",
                gemini_res=gemini_res,
                claude_res=claude_res,
                math_guards=math_guards,
                consensus_status="VETO",
            )

    # 4. Fallback
    fallback_dir = g_dir if g_dir in ("YES", "NO") else ("PASS" if allow_pass else ("YES" if spot_minus_strike >= 0 else "NO"))
    return _build_council_payload(
        direction=fallback_dir,
        confidence=g_conf if g_dir in ("YES", "NO") else 50.0,
        playbook=g_pb,
        strike_strategy="BALANCED_CONFLUENCE",
        model=f"{g_model} (Lead)",
        reason=f"Gemini {g_model}: {g_reason[:140]}",
        latency_s=g_lat,
        mode="STANDALONE_GEMINI",
        gemini_res=gemini_res,
        claude_res=claude_res,
        math_guards=math_guards,
        active=False,
        consensus_status="DIVERGENCE",
    )


def run_cross_llm_council(
    gemini_caller_fn,
    dossier: Dict[str, Any],
    chart_snapshot: Optional[Dict[str, Any]] = None,
    allow_pass: bool = True,
) -> Dict[str, Any]:
    """
    Executes Cross-LLM Council:
    - Gemini 3.8 Flash operates as Lead Head Trader (Tactical vision & execution).
    - Claude Sonnet 5.5 operates as Strategic Co-Pilot (Direct live execution via evaluate_with_claude).
    Both run concurrently in parallel for sub-5s decision cycles.
    """
    contract = (dossier or {}).get("contract", {})
    asset = contract.get("asset", "BTC")

    from concurrent.futures import ThreadPoolExecutor

    t0 = time.time()
    gemini_res: Dict[str, Any] = {}
    claude_res: Dict[str, Any] = {}

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="CouncilExec") as executor:
        future_gemini = executor.submit(gemini_caller_fn, dossier, allow_pass=allow_pass, chart_snapshot=chart_snapshot)
        future_claude = executor.submit(_query_gemini_challenger, dossier, allow_pass=allow_pass, chart_snapshot=chart_snapshot)

        # Retrieve Gemini response
        try:
            gemini_res = future_gemini.result(timeout=float(os.getenv("QWEN_CLOUD_TIMEOUT_S", "75.0")))
        except Exception as e:
            logger.error(f"[CouncilArbiter] Gemini query failed: {type(e).__name__}: {e}")
            try:
                from backend.btc.gemini_15m_gate import resolve_5_tier_authority
                auth_fb = resolve_5_tier_authority(dossier)
                fb_dir = "PASS" if allow_pass else auth_fb.get("direction", "YES")
                fb_conf = 50.0 if allow_pass else float(auth_fb.get("confidence", 68.0) or 68.0)
                fb_reason = f"Sovereign 5-Tier Fallback Mandate: {auth_fb.get('reason', str(e))}"
                fb_model = auth_fb.get("model", "singularity-5-tier-tree")
                fb_pb = auth_fb.get("playbook", "TREND_EXPANSION")
            except Exception:
                fb_dir = "PASS" if allow_pass else "YES"
                fb_conf = 50.0
                fb_reason = f"Gemini error: {e}"
                fb_model = "singularity-degraded-fallback" if allow_pass else os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
                fb_pb = "TREND_EXPANSION"
            gemini_res = {
                "available": False,
                "direction": fb_dir,
                "confidence": fb_conf,
                "playbook": fb_pb,
                "reason": fb_reason,
                "model": fb_model,
                "latency_s": round(time.time() - t0, 2),
            }

        # Retrieve Gemini Challenger response
        try:
            c_live = future_claude.result(timeout=25.0)
            if c_live and c_live.get("available"):
                claude_res = c_live
            else:
                claude_res = {
                    "available": False,
                    "direction": "PASS",
                    "confidence": 50.0,
                    "reason": "Challenger standing down",
                    "model": "gemini-3.5-flash-lite",
                    "latency_s": 0.0,
                }
        except Exception as e:
            logger.debug(f"[CouncilArbiter] Challenger query skipped: {e}")
            claude_res = {
                "available": False,
                "direction": "PASS",
                "confidence": 50.0,
                "reason": "Challenger off",
                "model": "gemini-3.5-flash-lite",
                "latency_s": 0.0,
            }

    return reconcile_council_verdicts(gemini_res, claude_res, dossier, allow_pass)
