"""
Claude Head Trader 2 - Heterogeneous Vision & Reasoning Engine for Kalshi 15M Binary Options.
Queries Anthropic's Claude API (Claude Haiku 5.5 / Sonnet 5.5) with multimodal chart vision.
Pairs alongside Google Gemini 3.8 Flash in a Cross-LLM Council.
"""

import json
import logging
import os
import time
from typing import Any, Dict, Optional
import requests

logger = logging.getLogger(__name__)

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"


def get_anthropic_api_key() -> str:
    """Retrieve Anthropic API key from environment."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        try:
            from dotenv import load_dotenv
            env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env")
            if os.path.exists(env_path):
                load_dotenv(env_path, override=True)
                key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        except Exception:
            pass
    return key


def get_claude_model() -> str:
    """Retrieve configured Claude model name."""
    return os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5").strip()


def _symmetrical_fallback(dossier: Optional[Dict[str, Any]], allow_pass: bool = False) -> str:
    if allow_pass:
        return "PASS"
    try:
        from backend.btc.gemini_15m_gate import resolve_5_tier_authority
        res = resolve_5_tier_authority(dossier or {})
        return res.get("direction", "YES")
    except Exception:
        pass
    ds = (dossier or {}).get("dynamic_strike_and_regime_selector", {})
    delta_buf = ds.get("delta_buffer_status", {})
    spot_minus_strike = float(delta_buf.get("spot_minus_strike", 0.0) or 0.0)
    candle_sum = (dossier or {}).get("price_action_and_indicators", {}).get("candle_summary", {})
    upper_wick = float(candle_sum.get("upper_wick_pct", 0.0) or 0.0)
    lower_wick = float(candle_sum.get("lower_wick_pct", 0.0) or 0.0)
    if upper_wick >= 45.0 and lower_wick < 40.0:
        return "NO"
    if lower_wick >= 45.0 and upper_wick < 40.0:
        return "YES"
    return "YES" if spot_minus_strike >= 0 else "NO"


def is_claude_enabled() -> bool:
    return bool(get_anthropic_api_key())


def evaluate_with_claude(
    dossier: Dict[str, Any],
    chart_snapshot: Optional[Dict[str, Any]] = None,
    allow_pass: bool = False,
    model_override: Optional[str] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """
    Submits the 15-minute market intelligence dossier and chart snapshot to Claude.
    Returns structured decision: direction, confidence, playbook, reason, latency_s.
    """
    fallback_dir = _symmetrical_fallback(dossier, allow_pass)
    if not is_claude_enabled():
        return {
            "available": False,
            "direction": fallback_dir,
            "confidence": 50.0,
            "reason": "Claude disabled (Option A: Gemini Dual-Key Council active)",
            "model": "none",
            "latency_s": 0.0,
        }
    api_key = get_anthropic_api_key()
    if not api_key:
        return {
            "available": False,
            "direction": fallback_dir,
            "confidence": 50.0,
            "reason": "Anthropic API key not configured",
            "model": "none",
            "latency_s": 0.0,
        }

    model_name = model_override or get_claude_model()
    contract = dossier.get("contract", {})
    asset = contract.get("asset", "BTC")
    ticker = contract.get("ticker", "")
    sec_elapsed = float(contract.get("seconds_elapsed_in_15m_candle", 0.0) or 0.0)

    pass_instruction = (
        'Choose "PASS" if the market is locked in a strike-pin deadzone with compressed volatility, or if signals are genuinely 50/50 contradictory chop.'
        if allow_pass
        else 'DO NOT CHOOSE PASS. The only permitted outputs are "YES" or "NO". PASS is strictly prohibited. A directional trade MUST be entered on this interval. Break any close setup by synthesizing: 1) Gemini Vision candle wicks (upper wick >= 45% fades YES, lower wick >= 45% fades NO), 2) 1m micro-curvature (cup curl vs dome rollover), 3) spot structural cushion, and 4) positive asymmetric payout.'
    )
    direction_schema = '"YES" or "NO" or "PASS"' if allow_pass else '"YES" or "NO"'
    mandate_header = (
        "" if allow_pass else
        "MANDATORY EVERY-INTERVAL DIRECTIVE: Every-Interval Trading is ACTIVE. You MUST decide either 'YES' or 'NO'. 'PASS' is strictly prohibited. You are the Chief Head Trader with executive authority to enter asymmetric risk on every 15-minute interval.\n\n"
    )

    system_prompt = (
        f"{mandate_header}You are the Chief Head Trader & Chief Risk Officer (Lead Decision Maker) for an institutional Kalshi 15-minute binary options desk.\n"
        "You lead the trading desk with absolute veto authority. Google Gemini operates as your Quad-Engine Intelligence Co-Pilot:\n"
        "1. Gemini 3.8 Flash serves as your Chief Visual Officer, providing live candlestick chart vision and geometric wick parsing.\n"
        "2. Gemini 3.5 Lite provides live Post-Mortem Loss Forensics & Dynamic Risk Guards (`recent_loss_regime_warnings`).\n"
        "3. Gemini 3.5 Lite monitors live Macro News Catalysts & Volatility Freezes (`crypto_news_context`).\n"
        "4. Gemini 3.5 Lite tracks Cross-Asset Capital Flow & Macro Regimes (`cross_asset_macro_beta_flow`).\n\n"
        "Your mandate is to synthesize this multi-source intelligence, enforce strict risk compliance, and make the authoritative YES/NO/PASS trade decision.\n\n"
        "CORE RULES & 4 QUANTITATIVE PLAYBOOKS:\n"
        "1. PLAYBOOK 1 (TREND_EXPANSION): Trade in the direction of the candle expansion and EMA 9/21 alignment. Target full $1.00 settlement.\n"
        "2. PLAYBOOK 2 (LIQUIDITY_FADE): If the current/recent candle shows a rejection wick >= 45% of candle range (upper wick on a rally, or lower wick on a flush), the breakout was absorbed! FADE the move and trade mean-reversion counter-swing.\n"
        "3. PLAYBOOK 3 (DELTA_DEFENSE): In dead chop/compression (ADX < 20), do NOT predict an explosive breakout. Prioritize the side that currently possesses the structural price cushion (|Spot - Strike| >= $35 on BTC) to capture theta decay safely.\n"
        "4. PLAYBOOK 4 (EXHAUSTION_COUNTER): If RSI >= 75 or <= 25 with trajectory rollover/curling, fade the blow-off into VWAP.\n\n"
        "WICK & CURVATURE GUARD:\n"
        "- NEVER predict YES if the current candle has an upper wick >= 45% or if the 1m micro-chart is curving downward (dome rollover).\n"
        "- NEVER predict NO if the current candle has a lower wick >= 45% or if the 1m micro-chart is curling upward (cup curl).\n\n"
        "PRICE DISCIPLINE & EXECUTION CORRIDOR:\n"
        "- Target high-probability positioning strictly within $0.45 to $0.70 (hard <= 70c max fill cap). Sub-45c lotteries and >70c tail-risk contracts are strictly prohibited.\n"
        "- At interval open (65s–150s), entering near at-the-money ($0.45–$0.55) is encouraged when directional momentum or chart geometry is clear.\n"
        "- When spot has established structural cushion, high-conviction in-the-money contracts up to $0.70 are permitted to capture asymmetric payoff without >70c tail risk.\n\n"
        f"OUTPUT REQUIREMENT:\n"
        f"Return ONLY valid JSON matching this exact schema with no surrounding text or markdown formatting:\n"
        f'{{"direction": {direction_schema}, "confidence": 50-95, "playbook": "TREND_EXPANSION" | "LIQUIDITY_FADE" | "DELTA_DEFENSE" | "EXHAUSTION_COUNTER", "reason": "institutional 2-3 sentence thesis detailing: 1) structural strike cushion, 2) candle wicks & micro-curvature, and 3) specific playbook/indicator confluence"}}'
    )

    user_text = (
        f"EVALUATE ACTIVE 15-MINUTE CONTRACT: {asset} ({ticker})\n"
        f"Seconds elapsed in 15m candle: {sec_elapsed:.1f}s | Seconds remaining: {max(0.0, 900.0 - sec_elapsed):.1f}s\n"
        f"Instructions: {pass_instruction}\n\n"
        f"MARKET INTELLIGENCE DOSSIER:\n{json.dumps(dossier, indent=2)}"
    )

    content_parts = []
    if chart_snapshot and chart_snapshot.get("base64_data"):
        content_parts.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": chart_snapshot.get("mime_type", "image/png"),
                "data": chart_snapshot["base64_data"]
            }
        })
    content_parts.append({"type": "text", "text": user_text})

    payload = {
        "model": model_name,
        "max_tokens": 1500,
        "system": system_prompt,
        "messages": [{"role": "user", "content": content_parts}],
    }

    headers = {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }

    t0 = time.time()
    try:
        resp = requests.post(ANTHROPIC_API_URL, headers=headers, json=payload, timeout=timeout)
        latency = round(time.time() - t0, 3)

        if resp.status_code != 200:
            logger.warning(f"[ClaudeHeadTrader] HTTP {resp.status_code} from Claude API: {resp.text[:180]}")
            return {
                "available": False,
                "direction": fallback_dir,
                "confidence": 50.0,
                "reason": f"Claude API HTTP {resp.status_code}",
                "model": model_name,
                "latency_s": latency,
            }

        data = resp.json()
        raw_text = ""
        for block in data.get("content", []):
            if block.get("type") == "text":
                raw_text = block.get("text", "").strip()
                break
        if not raw_text and data.get("content"):
            raw_text = data.get("content")[-1].get("text", "").strip()

        if "{" in raw_text and "}" in raw_text:
            raw_text = raw_text[raw_text.find("{"):raw_text.rfind("}") + 1]

        parsed = json.loads(raw_text)
        direction = str(parsed.get("direction", "PASS" if allow_pass else "YES")).upper().strip()
        forced_reason = None

        if direction in ("ABOVE", "UP", "BUY YES"):
            direction = "YES"
        elif direction in ("BELOW", "DOWN", "BUY NO"):
            direction = "NO"
        elif not allow_pass and direction not in ("YES", "NO"):
            ds = (dossier or {}).get("dynamic_strike_and_regime_selector", {})
            delta_buf = ds.get("delta_buffer_status", {})
            spot_minus_strike = float(delta_buf.get("spot_minus_strike", 0.0) or 0.0)
            candle_sum = (dossier or {}).get("price_action_and_indicators", {}).get("candle_summary", {})
            upper_wick = float(candle_sum.get("upper_wick_pct", 0.0) or 0.0)
            lower_wick = float(candle_sum.get("lower_wick_pct", 0.0) or 0.0)
            if upper_wick >= 45.0 and lower_wick < 40.0:
                direction = "NO"
                forced_thesis = f"rejection upper wick ({upper_wick:.0f}%) capping upside"
            elif lower_wick >= 45.0 and upper_wick < 40.0:
                direction = "YES"
                forced_thesis = f"absorption lower wick ({lower_wick:.0f}%) defending downside"
            elif abs(spot_minus_strike) >= 15.0:
                direction = "YES" if spot_minus_strike > 0 else "NO"
                forced_thesis = f"structural spot cushion of ${spot_minus_strike:+.1f}"
            else:
                ml_prob_val = float((dossier.get("local_ai_models") or {}).get("ml_ensemble_prob_above_strike_pct", 50.0) or 50.0)
                direction = "YES" if ml_prob_val >= 50.0 else "NO"
                forced_thesis = f"local micro-probability lean of {ml_prob_val:.1f}%"
            forced_reason = f"🎯 Head Trader Forced Resolution (Claude Sonnet 5.5 + Gemini Vision): Direction mandated to {direction} via {forced_thesis}."
        elif direction not in ("YES", "NO", "PASS"):
            direction = "PASS"

        conf = float(parsed.get("confidence", 68.0) or 68.0)
        conf = max(50.0, min(95.0, conf))
        if forced_reason:
            reason = forced_reason
        else:
            reason = str(parsed.get("reason", "Claude risk assessment")).strip()
        raw_pb = str(parsed.get("playbook", "TREND_EXPANSION")).upper().strip().replace(" ", "_")
        playbook = raw_pb if raw_pb in ("TREND_EXPANSION", "LIQUIDITY_FADE", "DELTA_DEFENSE", "EXHAUSTION_COUNTER") else "TREND_EXPANSION"

        logger.info(f"[ClaudeHeadTrader] Claude verdict on {ticker}: {direction} ({conf:.0f}%) | Playbook: {playbook} [{latency}s]")
        return {
            "available": True,
            "direction": direction,
            "confidence": conf,
            "playbook": playbook,
            "reason": reason,
            "model": model_name,
            "latency_s": latency,
            "timestamp": time.time(),
        }

    except Exception as e:
        latency = round(time.time() - t0, 3)
        logger.error(f"[ClaudeHeadTrader] Error calling Claude API: {e} [{latency}s]")
        return {
            "available": False,
            "direction": fallback_dir,
            "confidence": 50.0,
            "reason": f"Claude error: {str(e)[:80]}",
            "model": model_name,
            "latency_s": latency,
        }
