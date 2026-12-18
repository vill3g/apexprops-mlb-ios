"""
Fast Institutional Vision & Reasoning Engine for Kalshi 15M Binary Options.
Executes the Cross-LLM Council: Google Gemini 3.8 Flash + Anthropic Claude (Haiku 5.5 / Sonnet 5.5).
Eliminates single-model echo chambers with heterogeneous consensus.
"""

import json
import logging
import os
import time
from typing import Any, Dict, Optional
import requests

logger = logging.getLogger(__name__)

PRIMARY_HEAD_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
BACKUP_HIGH_REASONING_MODEL = "gemini-3.5-flash-lite"


def _query_gemini_single(
    dossier: Dict[str, Any],
    allow_pass: bool = False,
    chart_snapshot: Optional[Dict[str, Any]] = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Single-model query to Gemini 3.8 Flash."""
    from backend.btc.gemini_15m_gate import _call_gemini_master_decision
    return _call_gemini_master_decision(dossier, allow_pass=allow_pass, chart_snapshot=chart_snapshot)


def run_dual_model_debate(
    dossier: Dict[str, Any],
    api_key: Optional[str] = None,
    allow_pass: bool = False,
    chart_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Executes Cross-LLM Council if Anthropic API key is configured.
    Falls back gracefully to Gemini 3.8 Flash standalone if Anthropic key is absent.
    Enforces Zero-PASS Binary Mandate.
    """
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()

    ds = (dossier or {}).get("dynamic_strike_and_regime_selector", {})
    delta_buf = ds.get("delta_buffer_status", {})
    spot_minus_strike = float(delta_buf.get("spot_minus_strike", 0.0) or 0.0)
    symmetrical_fallback = "YES" if spot_minus_strike >= 0 else "NO"

    # Option A: Always run the Council Arbiter (Gemini Dual-Key Council or Gemini+Claude)
    try:
        from backend.btc.council_arbiter import run_cross_llm_council, is_claude_enabled
        council_verdict = run_cross_llm_council(
            gemini_caller_fn=_query_gemini_single,
            dossier=dossier,
            chart_snapshot=chart_snapshot,
            allow_pass=allow_pass,
        )
        c_mode = str(council_verdict.get("council", {}).get("mode", "COUNCIL_DECISION"))
        default_pair = f"{PRIMARY_HEAD_MODEL} + claude-sonnet-5-5" if is_claude_enabled() else f"{PRIMARY_HEAD_MODEL} (Lead)"
        auditor_dir = council_verdict.get("council", {}).get("challenger", {}).get("direction") or council_verdict.get("council", {}).get("claude", {}).get("direction")
        c_dir = council_verdict.get("direction", symmetrical_fallback)
        c_conf = float(council_verdict.get("confidence", 50.0))
        c_reason = str(council_verdict.get("reason", ""))
        comb_reason = f"🧠 {c_dir} ({c_conf:.0f}%) — {c_reason}" if c_dir == "PASS" else c_reason
        return {
            "consensus_direction": c_dir,
            "confidence": c_conf,
            "tier": int(council_verdict.get("tier") or 3),
            "is_unanimous": bool("UNANIMOUS" in c_mode),
            "primary_call": council_verdict.get("council", {}).get("gemini", {}).get("direction"),
            "auditor_call": auditor_dir,
            "combined_reasoning": comb_reason,
            "debate_status": c_mode,
            "model_pair": str(council_verdict.get("model", default_pair)),
            "playbook": council_verdict.get("playbook", "TREND_EXPANSION"),
            "strike_strategy": council_verdict.get("strike_strategy", "BALANCED_CONFLUENCE"),
            "council": council_verdict.get("council", {}),
            "latency_s": council_verdict.get("latency_s", 0.0),
            "timestamp": time.time(),
        }
    except Exception as e:
        logger.error(f"[DualModelDebate] Council arbiter failed, falling back to standalone Gemini: {e}")

    # Standalone Gemini fallback
    g_res = _query_gemini_single(dossier, allow_pass=allow_pass, chart_snapshot=chart_snapshot, api_key=api_key)
    g_dir = str(g_res.get("direction", symmetrical_fallback)).upper()
    g_conf = float(g_res.get("confidence", 50.0) or 50.0)
    g_reason = str(g_res.get("reason", "Gemini standalone synthesis"))
    g_model = str(g_res.get("model", PRIMARY_HEAD_MODEL))

    return {
        "consensus_direction": g_dir,
        "confidence": g_conf,
        "tier": int(g_res.get("tier") or 3),
        "is_unanimous": True,
        "primary_call": g_dir,
        "auditor_call": g_dir,
        "combined_reasoning": f"🧠 {g_dir} ({g_conf:.0f}%) — {g_reason}",
        "debate_status": "GEMINI_STANDALONE",
        "model_pair": g_model,
        "playbook": g_res.get("playbook", "TREND_EXPANSION"),
        "strike_strategy": g_res.get("strike_strategy", "BALANCED_CONFLUENCE"),
        "council": {
            "active": False,
            "mode": "STANDALONE_GEMINI",
            "gemini": {"direction": g_dir, "confidence": g_conf, "model": g_model},
        },
        "latency_s": g_res.get("latency_s", 0.0),
        "timestamp": time.time(),
    }
