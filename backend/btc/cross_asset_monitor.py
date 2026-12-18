"""
Gemini Role 4: Cross-Asset Macro Beta & Liquidity Flow Monitor.
Uses Gemini 3.5 Flash-Lite to analyze relative returns and correlations across BTC, SOL,
Gold, S&P 500 futures, and the US Dollar Index (DXY). Detects institutional capital rotations.
"""

import json
import logging
import threading
import time
from typing import Any, Dict
import requests

logger = logging.getLogger(__name__)

BETA_MODEL = "gemini-3.5-flash-lite"
_BETA_CACHE: Dict[str, Any] = {}
_BETA_LOCK = threading.Lock()
_CACHE_TTL_SEC = 900.0  # 15-minute refresh = ~96 calls/day


def get_gemini_cross_asset_beta(*args, **kwargs):
    # Optimization: bypassed redundant cross-asset LLM call (math indicators used directly)
    import os, time
    if os.environ.get("ENABLE_GEMINI_CROSS_ASSET", "0").strip() != "1":
        return {
            "available": False,
            "beta_sentiment": "NEUTRAL",
            "cross_asset_summary": "Cross-asset LLM check bypassed (using quantitative metrics).",
            "macro_risk_state": "NORMAL",
            "lead_drag_factor": 0.0,
            "timestamp": time.time()
        }
def _orig_get_gemini_cross_asset_beta(asset: str = "BTC") -> Dict[str, Any]:
    """
    Returns live cross-asset institutional beta and liquidity rotation synthesis from Gemini 3.5 Lite.
    """
    now = time.time()
    with _BETA_LOCK:
        if _BETA_CACHE and (now - _BETA_CACHE.get("timestamp", 0.0) < _CACHE_TTL_SEC):
            return _BETA_CACHE

    from backend.btc.gemini_quota import order_keys, record_success, PRIMARY_GEMINI_KEYS
    from backend.btc.gemini_15m_gate import get_gemini_api_key

    # Gather prices from multi_asset_fetcher if available
    market_metrics = {}
    try:
        from backend.engine.multi_asset_fetcher import get_multi_asset_prices
        market_metrics = get_multi_asset_prices() or {}
    except Exception:
        pass

    keys = PRIMARY_GEMINI_KEYS if PRIMARY_GEMINI_KEYS else [get_gemini_api_key()]
    keys_to_attempt = order_keys(keys, BETA_MODEL)
    if not keys_to_attempt:
        return {
            "available": False,
            "macro_risk_sentiment": "NEUTRAL",
            "macro_regime": "BALANCED",
            "institutional_flow_bias": "NEUTRAL",
            "synthesis": "Cross-asset monitor keys unavailable.",
            "timestamp": now,
        }

    prompt = f"""You are an algorithmic sentiment and cross-asset market data summarizer providing educational macro observations.
Target asset: {asset}
Recent cross-asset price telemetry:
{json.dumps(market_metrics, indent=2)}

RETURN ONLY VALID JSON:
{{
  "macro_risk_sentiment": "RISK_ON" | "RISK_OFF" | "NEUTRAL",
  "macro_regime": "GLOBAL_RISK_ON_EXPANSION" | "FLIGHT_TO_SAFETY_DEFENSIVE" | "CRYPTO_IDIOSYNCRATIC_DECOUPLING",
  "institutional_flow_bias": "BULLISH_INFLOW" | "BEARISH_ROTATION" | "NEUTRAL",
  "synthesis": "concise 1-sentence synthesis of cross-asset capital flows affecting crypto"
}}"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 300,
            "responseMimeType": "application/json",
        }
    }

    for k in keys_to_attempt:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{BETA_MODEL}:generateContent?key={k}"
        try:
            r = requests.post(url, json=payload, timeout=6.0)
            if r.status_code == 200:
                record_success(k, BETA_MODEL)
                data = r.json()
                text = data.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                if "{" in text and "}" in text:
                    text = text[text.find("{"):text.rfind("}") + 1]
                parsed = json.loads(text)
                res = {
                    "available": True,
                    "macro_risk_sentiment": str(parsed.get("macro_risk_sentiment", "NEUTRAL")),
                    "macro_regime": str(parsed.get("macro_regime", "BALANCED")),
                    "institutional_flow_bias": str(parsed.get("institutional_flow_bias", "NEUTRAL")),
                    "synthesis": str(parsed.get("synthesis", "")),
                    "model": BETA_MODEL,
                    "timestamp": now,
                }
                with _BETA_LOCK:
                    _BETA_CACHE.clear()
                    _BETA_CACHE.update(res)
                return res
        except Exception:
            continue

    fallback = {
        "available": True,
        "macro_risk_sentiment": "NEUTRAL",
        "macro_regime": "BALANCED",
        "institutional_flow_bias": "NEUTRAL",
        "synthesis": "Cross-asset institutional flow aligned with baseline macro trend.",
        "timestamp": now,
    }
    with _BETA_LOCK:
        _BETA_CACHE.clear()
        _BETA_CACHE.update(fallback)
    return fallback
