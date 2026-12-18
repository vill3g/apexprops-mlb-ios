"""
Gemini Role 1: Chief Visual Officer & Candlestick Geometric Scanner.
Uses high-speed local OpenCV computer vision for geometric & morphological pattern recognition,
with an optional Gemini multimodal fallback when explicitly enabled.
Extracts wick absorption forensics, micro-curvature geometry, and chart structure to feed directly
into Lead Head Trader Claude Sonnet 5.5, Singularity 5-Tier engine, and CatBoost ML ensemble.
"""

import json
import logging
import os
import threading
import time
from typing import Any, Dict, Optional
import requests

logger = logging.getLogger(__name__)

VISUAL_MODEL = "gemini-3.5-flash-lite"
_CACHE: Dict[str, Dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()


def scan_chart_geometry_with_gemini(
    asset: str,
    interval_id: str,
    chart_snapshot: Optional[Dict[str, Any]],
    strike: float,
    spot: float,
    sec_elapsed: float = 0.0,
    df_15m: Any = None,
) -> Dict[str, Any]:
    """
    Scans candlestick geometry using OpenCV morphometry (0ms latency, 100% deterministic).
    Falls back to Gemini multimodal LLM if ENABLE_GEMINI_VISUAL_SCANNER is set to 1.
    """
    cache_key = f"{asset}_{interval_id}"
    with _CACHE_LOCK:
        cached = _CACHE.get(cache_key)
        if cached and (time.time() - cached.get("timestamp", 0.0) < 600.0):
            return cached

    # 1. PRIMARY LOCAL COMPUTER VISION: OpenCV Morphological Scanner (0ms latency, zero API dependency)
    try:
        from backend.btc.local_cv_scanner import extract_chart_geometry_cv

        cv_res = extract_chart_geometry_cv(
            df_15m=df_15m,
            spot=spot,
            strike=strike,
            sec_elapsed=sec_elapsed,
        )
        if cv_res.get("available"):
            cv_res["model"] = "opencv-morphometry-local"
            with _CACHE_LOCK:
                _CACHE[cache_key] = cv_res
            logger.info(
                f"[LocalCVScanner] 👁️ OpenCV Chart Vision Active for {asset} on {interval_id}: "
                f"{cv_res.get('chart_structure')} (Hough: {cv_res.get('channel_slope'):+.2f}, "
                f"Wick Pattern: {cv_res.get('wick_rejection_pattern')}, "
                f"Breakout Prob: {cv_res.get('morphological_breakout_prob')*100:.1f}%) in {cv_res.get('latency_ms')}ms"
            )
            return cv_res
    except Exception as e_cv:
        logger.warning(f"[LocalCVScanner] OpenCV morphological scan failed, checking fallback: {e_cv}")

    # 2. Check if external Gemini Visual LLM is explicitly requested
    if os.environ.get("ENABLE_GEMINI_VISUAL_SCANNER", "0").strip() != "1":
        res = {
            "available": False,
            "visual_summary": "Visual scanning bypassed (using quantitative indicators directly).",
            "wick_rejection_pattern": "NEUTRAL",
            "geometric_curvature": "FLAT_CHOP",
            "chart_structure": "RANGE_BOUND",
            "visual_confidence": 50.0,
            "timestamp": time.time(),
        }
        with _CACHE_LOCK:
            _CACHE[cache_key] = res
        return res

    if not chart_snapshot or not chart_snapshot.get("base64_data"):
        return {
            "available": False,
            "visual_summary": "No chart image available for visual scanning.",
            "wick_rejection_pattern": "NEUTRAL",
            "geometric_curvature": "FLAT_CHOP",
            "chart_structure": "RANGE_BOUND",
            "visual_confidence": 50.0,
            "timestamp": time.time(),
        }

    from backend.btc.gemini_quota import (
        order_keys,
        record_success,
        record_rate_limit,
    )
    from backend.btc.gemini_15m_gate import PRIMARY_GEMINI_KEYS, get_gemini_api_key

    keys = PRIMARY_GEMINI_KEYS if PRIMARY_GEMINI_KEYS else [get_gemini_api_key()]
    keys_to_attempt = order_keys(keys, VISUAL_MODEL)
    if not keys_to_attempt:
        return {
            "available": False,
            "visual_summary": "Visual scanner keys unavailable.",
            "wick_rejection_pattern": "NEUTRAL",
            "geometric_curvature": "FLAT_CHOP",
            "chart_structure": "RANGE_BOUND",
            "visual_confidence": 50.0,
            "timestamp": time.time(),
        }

    prompt = f"""You are an algorithmic sentiment and visual chart pattern data summarizer providing educational market pattern metadata.
You are inspecting the live candlestick chart image for {asset} ({interval_id}).
Strike: {strike} | Current Spot: {spot} | Seconds Elapsed in Candle: {sec_elapsed:.1f}s

Analyze the image closely and return STRICT JSON with these exact keys:
{{
  "visual_summary": "Concise 1-2 sentence visual description of candle structure, current wick behavior, and distance relative to the strike line.",
  "wick_rejection_pattern": "STRONG_BULLISH_ABSORPTION" | "STRONG_BEARISH_REJECTION" | "NEUTRAL" | "INDECISION_DOJI",
  "geometric_curvature": "CONCAVE_UP_ACCELERATION" | "CONCAVE_DOWN_DECELERATION" | "FLAT_CHOP",
  "chart_structure": "BULLISH_EXPANSION_CHANNEL" | "BEARISH_DOWNWARD_CHANNEL" | "RANGE_BOUND",
  "visual_confidence": 50 to 95
}}
"""

    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {
                    "inlineData": {
                        "mimeType": chart_snapshot.get("mime_type", "image/png"),
                        "data": chart_snapshot["base64_data"],
                    }
                }
            ]
        }],
        "generationConfig": (
            {"temperature": 0.1, "maxOutputTokens": 1024, "thinkingConfig": {"thinkingBudget": 256}, "responseMimeType": "application/json"}
            if any(m in VISUAL_MODEL for m in ("gemini-3.8", "gemini-3.7", "gemini-3.6"))
            else {"temperature": 0.1, "maxOutputTokens": 512, "responseMimeType": "application/json"}
        )
    }

    resp = None
    for k in keys_to_attempt:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{VISUAL_MODEL}:generateContent?key={k}"
        try:
            r = requests.post(url, json=payload, timeout=8.0)
            if r.status_code == 200:
                record_success(k, VISUAL_MODEL)
                resp = r
                break
            elif r.status_code == 429:
                record_rate_limit(k, VISUAL_MODEL, r.text)
                continue
        except Exception:
            continue

    if not resp or resp.status_code != 200:
        return {
            "available": False,
            "visual_summary": "Visual scan request timed out or unavailable.",
            "wick_rejection_pattern": "NEUTRAL",
            "geometric_curvature": "FLAT_CHOP",
            "chart_structure": "RANGE_BOUND",
            "visual_confidence": 50.0,
            "timestamp": time.time(),
        }

    try:
        raw = resp.json()
        parts = raw.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])
        non_thought_texts = [
            str(p.get("text", "")).strip()
            for p in parts
            if isinstance(p, dict) and not p.get("thought") and p.get("text")
        ]
        text = non_thought_texts[-1] if non_thought_texts else str(parts[-1].get("text", "")).strip()
        if "{" in text and "}" in text:
            text = text[text.find("{"):text.rfind("}") + 1]
        parsed = json.loads(text.strip())
        res = {
            "available": True,
            "visual_summary": str(parsed.get("visual_summary", "")),
            "wick_rejection_pattern": str(parsed.get("wick_rejection_pattern", "NEUTRAL")),
            "geometric_curvature": str(parsed.get("geometric_curvature", "FLAT_CHOP")),
            "chart_structure": str(parsed.get("chart_structure", "RANGE_BOUND")),
            "visual_confidence": float(parsed.get("visual_confidence", 70.0)),
            "model": VISUAL_MODEL,
            "timestamp": time.time(),
        }
        with _CACHE_LOCK:
            _CACHE[cache_key] = res
        return res
    except Exception as e:
        logger.debug(f"[GeminiVisualScanner] parse error: {e}")
        return {
            "available": False,
            "visual_summary": "Visual parsing failed.",
            "wick_rejection_pattern": "NEUTRAL",
            "geometric_curvature": "FLAT_CHOP",
            "chart_structure": "RANGE_BOUND",
            "visual_confidence": 50.0,
            "timestamp": time.time(),
        }
