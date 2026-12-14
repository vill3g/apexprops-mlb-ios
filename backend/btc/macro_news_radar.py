"""
Gemini Role 3: Crypto Macro Catalyst & Breaking News Radar.
Uses Gemini 3.5 Flash-Lite to analyze live crypto news headlines, detect sudden macro catalysts,
score market risk sentiment (-100 to +100), and trigger volatility freezes on breaking market-moving events.
"""

import json
import logging
import threading
import time
from typing import Any, Dict, List
import requests

logger = logging.getLogger(__name__)

RADAR_MODEL = "gemini-3.5-flash-lite"
_RADAR_CACHE: Dict[str, Any] = {}
_RADAR_LOCK = threading.Lock()
_CACHE_TTL_SEC = 900.0  # 15-minute refresh = ~48 calls/day (well within 7,500/day pool)


def get_gemini_macro_radar(*args, **kwargs):
    # Optimization: bypassed redundant macro news LLM call
    import os, time
    if os.environ.get("ENABLE_GEMINI_MACRO_RADAR", "0").strip() != "1":
        return {
            "available": False,
            "event_active": False,
            "impact_direction": "NEUTRAL",
            "macro_summary": "Macro news LLM check bypassed (price-action primacy).",
            "timestamp": time.time()
        }
def _orig_get_gemini_macro_radar() -> Dict[str, Any]:
    """
    Returns live macro sentiment, breaking event pulse, and volatility freeze flag from Gemini 3.5 Lite.
    """
    now = time.time()
    with _RADAR_LOCK:
        if _RADAR_CACHE and (now - _RADAR_CACHE.get("timestamp", 0.0) < _CACHE_TTL_SEC):
            return _RADAR_CACHE

    from backend.btc.gemini_quota import order_keys, record_success, PRIMARY_GEMINI_KEYS
    from backend.btc.gemini_15m_gate import get_gemini_api_key

    # Fetch headlines
    headlines: List[str] = []
    try:
        from backend.btc.news_fetcher import fetch_crypto_news
        raw_news = fetch_crypto_news() or []
        headlines = [str(h.get("title", ""))[:140] for h in raw_news[:8] if h.get("title")]
    except Exception:
        pass

    if not headlines:
        default_res = {
            "available": True,
            "sentiment_score": 0.0,
            "macro_bias": "NEUTRAL",
            "volatility_freeze": False,
            "macro_headline_pulse": "Crypto macro flow balanced with no immediate breaking volatility catalysts.",
            "timestamp": now,
        }
        with _RADAR_LOCK:
            _RADAR_CACHE.clear()
            _RADAR_CACHE.update(default_res)
        return default_res

    keys = PRIMARY_GEMINI_KEYS if PRIMARY_GEMINI_KEYS else [get_gemini_api_key()]
    keys_to_attempt = order_keys(keys, RADAR_MODEL)
    if not keys_to_attempt:
        return {
            "available": False,
            "sentiment_score": 0.0,
            "macro_bias": "NEUTRAL",
            "volatility_freeze": False,
            "macro_headline_pulse": "Macro radar keys unavailable.",
            "timestamp": now,
        }

    prompt = f"""You are an algorithmic sentiment and news headline data summarizer providing educational market observations.
Analyze these recent crypto headlines:
{json.dumps(headlines, indent=2)}

RETURN ONLY VALID JSON:
{{
  "sentiment_score": -100 to +100 integer (e.g. +45 for bullish adoption/ETF flows, -65 for regulatory crackdown/hack),
  "macro_bias": "BULLISH_RISK_ON" | "BEARISH_RISK_OFF" | "NEUTRAL",
  "volatility_freeze": true if an extreme high-impact breaking event is unfolding (e.g. emergency Fed action, massive protocol exploit, sudden regulatory ban) requiring trading freeze, else false,
  "macro_headline_pulse": "concise 1-sentence synthesis of prevailing market sentiment"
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
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{RADAR_MODEL}:generateContent?key={k}"
        try:
            r = requests.post(url, json=payload, timeout=6.0)
            if r.status_code == 200:
                record_success(k, RADAR_MODEL)
                data = r.json()
                text = data.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                if "{" in text and "}" in text:
                    text = text[text.find("{"):text.rfind("}") + 1]
                parsed = json.loads(text)
                res = {
                    "available": True,
                    "sentiment_score": float(parsed.get("sentiment_score", 0.0)),
                    "macro_bias": str(parsed.get("macro_bias", "NEUTRAL")),
                    "volatility_freeze": bool(parsed.get("volatility_freeze", False)),
                    "macro_headline_pulse": str(parsed.get("macro_headline_pulse", "")),
                    "model": RADAR_MODEL,
                    "timestamp": now,
                }
                with _RADAR_LOCK:
                    _RADAR_CACHE.clear()
                    _RADAR_CACHE.update(res)
                return res
        except Exception:
            continue

    fallback = {
        "available": False,
        "sentiment_score": 0.0,
        "macro_bias": "NEUTRAL",
        "volatility_freeze": False,
        "macro_headline_pulse": "Macro radar scan unavailable.",
        "timestamp": now,
    }
    with _RADAR_LOCK:
        _RADAR_CACHE.clear()
        _RADAR_CACHE.update(fallback)
    return fallback
