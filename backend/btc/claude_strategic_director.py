"""
Claude Strategic Director & Background Quant Co-Pilot.

Decouples the fast tactical execution loop (Gemini 3.8 Flash, sub-2s) from the
deep strategic reasoning loop (Claude 3.5 Sonnet, asynchronous background).

Key Responsibilities:
1. Hourly Macro Strategy & Regime Directives:
   - Evaluates 1H/4H trend, ATR volatility, open interest, and macro horizon.
   - Sets the active playbook, allowed direction bias, and required strike cushions for Gemini.
2. Post-Mortem Loss Forensics:
   - Asynchronously analyzes settled losing trades.
   - Synthesizes exact failure mechanisms and injects 1-sentence dynamic rules into Gemini's prompt.
3. Volatility & Corridor Calibration:
   - Dynamically tunes the entry price corridor (e.g. $0.60-$0.80) to maximize win rates.
"""

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional
import requests

logger = logging.getLogger(__name__)

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"

_DIRECTIVES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "claude_strategic_directives.json"
)

_lock = threading.Lock()
_bg_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ClaudeStrategic")


def get_anthropic_api_key() -> str:
    """Retrieve Anthropic API key from environment or .env."""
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


def is_claude_enabled() -> bool:
    flag = os.environ.get("ENABLE_CLAUDE", "false").lower()
    return flag in ("true", "1", "yes") and bool(get_anthropic_api_key())

def get_claude_model() -> str:
    return os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5").strip()


def load_strategic_directives() -> Dict[str, Any]:
    """Loads cached strategic directives from disk."""
    with _lock:
        if os.path.exists(_DIRECTIVES_FILE):
            try:
                with open(_DIRECTIVES_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.debug(f"[ClaudeStrategic] Failed reading directives cache: {e}")
        return {}


def save_strategic_directives(data: Dict[str, Any]) -> None:
    """Saves updated strategic directives atomically."""
    with _lock:
        try:
            os.makedirs(os.path.dirname(_DIRECTIVES_FILE), exist_ok=True)
            tmp_path = _DIRECTIVES_FILE + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp_path, _DIRECTIVES_FILE)
        except Exception as e:
            logger.error(f"[ClaudeStrategic] Failed saving directives cache: {e}")


def get_asset_directive(asset: str, market_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Returns active strategic directive for the given asset.
    If older than 60 minutes or missing, returns a sensible default
    and queues an async background update when non-empty market_context is provided.
    """
    asset_norm = str(asset or "BTC").upper().strip()
    directives = load_strategic_directives()
    asset_data = directives.get(asset_norm)

    now = time.time()
    if not asset_data or (now - asset_data.get("timestamp", 0) > 3600.0):
        # Trigger background refresh only when API key AND non-empty market_context are present
        api_key = get_anthropic_api_key()
        if api_key and market_context:
            trigger_background_macro_update(asset_norm, market_context)
        
        # Return fallback/existing data
        if asset_data:
            return asset_data
        return {
            "asset": asset_norm,
            "macro_regime": "NEUTRAL",
            "side_bias": "NEUTRAL_BALANCED",
            "min_cushion_dollars": 25.0 if asset_norm == "BTC" else 2.0,
            "min_entry_price": 0.45,
            "max_entry_price": 0.70,
            "directive_for_gemini": (
                "Enforce balanced wick confluence and strict $25 cushion before entering."
                if asset_norm == "BTC"
                else "Enforce balanced wick confluence and strict $2.00 cushion before entering."
            ),
            "loss_guards": [],
            "timestamp": now,
            "model": "default_rules",
        }

    return asset_data


def trigger_background_macro_update(asset: str, market_context: Optional[Dict[str, Any]] = None) -> None:
    """Dispatches asynchronous Claude macro evaluation without blocking caller."""
    api_key = get_anthropic_api_key()
    if not api_key or not market_context:
        return
    _bg_pool.submit(_execute_claude_macro_analysis, asset, market_context)


def _execute_claude_macro_analysis(asset: str, market_context: Optional[Dict[str, Any]] = None) -> None:
    """Queries Claude 3.5 Sonnet in background to formulate macro guidance for Gemini."""
    api_key = get_anthropic_api_key()
    if not api_key or not market_context:
        return

    asset_norm = str(asset).upper().strip()
    model_name = get_claude_model()
    cushion_range_str = "20.0-45.0" if asset_norm == "BTC" else ("0.10-1.00")

    prompt = (
        f"You are the Chief Quantitative Strategist for an institutional 15-minute Kalshi crypto desk ({asset_norm}).\n"
        "Your role is to formulate high-level strategic directives for Google Gemini 3.5 Flash, which executes tactical entries.\n"
        "Analyze the current market regime, volatility, and orderflow dynamics.\n\n"
        f"Context Telemetry:\n{json.dumps(market_context, indent=2)[:1500]}\n\n"
        "Return ONLY a valid JSON object matching this schema with no markdown:\n"
        "{\n"
        '  "macro_regime": "TREND_EXPANSION" | "LIQUIDITY_FADE" | "DELTA_DEFENSE" | "NEUTRAL" | "VOLATILITY_FREEZE",\n'
        '  "side_bias": "BULLISH_BIAS" | "BEARISH_BIAS" | "NEUTRAL_BALANCED",\n'
        f'  "min_cushion_dollars": {cushion_range_str},\n'
        '  "min_entry_price": 0.45-0.55,\n'
        '  "max_entry_price": 0.65-0.70,\n'
        '  "directive_for_gemini": "1-2 sentence authoritative rule directing Gemini what setups to prioritize or avoid"\n'
        "}"
    )

    headers = {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    payload = {
        "model": model_name,
        "max_tokens": 600,
        "messages": [{"role": "user", "content": prompt}],
    }

    try:
        t0 = time.time()
        resp = requests.post(ANTHROPIC_API_URL, headers=headers, json=payload, timeout=20.0)
        latency = round(time.time() - t0, 2)

        if resp.status_code == 200:
            data = resp.json()
            raw_text = ""
            for block in data.get("content", []):
                if block.get("type") == "text":
                    raw_text = block.get("text", "").strip()
                    break
            if "{" in raw_text and "}" in raw_text:
                raw_text = raw_text[raw_text.find("{"):raw_text.rfind("}") + 1]

            parsed = json.loads(raw_text)
            raw_cush = float(parsed.get("min_cushion_dollars", 25.0 if asset_norm == "BTC" else 2.0) or (25.0 if asset_norm == "BTC" else 2.0))
            if asset_norm == "BTC":
                parsed["min_cushion_dollars"] = max(20.0, min(45.0, raw_cush))
            parsed["asset"] = asset_norm
            parsed["timestamp"] = time.time()
            parsed["latency_s"] = latency
            parsed["model"] = model_name

            # Preserve existing loss guards
            existing = load_strategic_directives()
            prior_guards = (existing.get(asset_norm) or {}).get("loss_guards", [])
            parsed["loss_guards"] = prior_guards

            existing[asset_norm] = parsed
            save_strategic_directives(existing)
            logger.info(f"[ClaudeStrategic] Updated macro directive for {asset_norm}: {parsed.get('macro_regime')} ({parsed.get('side_bias')}) in {latency}s")
        else:
            logger.warning(f"[ClaudeStrategic] Claude API HTTP {resp.status_code}: {resp.text[:120]}")

    except Exception as e:
        logger.error(f"[ClaudeStrategic] Macro analysis failed: {e}")


def trigger_background_loss_forensics(trade: Dict[str, Any], market_snapshot: Optional[Dict[str, Any]] = None) -> None:
    """Asynchronously sends a settled loss to Claude to extract a preventative rule for Gemini."""
    api_key = get_anthropic_api_key()
    if not api_key:
        return
    _bg_pool.submit(_execute_loss_forensics, trade, market_snapshot)


def _execute_loss_forensics(trade: Dict[str, Any], market_snapshot: Optional[Dict[str, Any]] = None) -> None:
    """Background post-mortem audit of a losing trade."""
    if not is_claude_enabled():
        return
    api_key = get_anthropic_api_key()
    if not api_key:
        return

    ticker = str(trade.get("ticker", "")).upper()
    asset = "BTC" if "BTC" in ticker else "SOL"
    side = str(trade.get("side", trade.get("direction", "YES"))).upper()
    pnl = float(trade.get("pnl", 0.0) or 0.0)
    reason = str(trade.get("reason", ""))
    exit_reason = str(trade.get("exit_reason", "STOP_LOSS"))

    prompt = (
        f"You are the Chief Risk Officer auditing a SETTLED LOSS on Kalshi 15M options ({asset}).\n"
        f"Trade: {ticker} | Side: {side} | PnL: ${pnl:.2f} | Exit: {exit_reason} | Entry Reason: {reason}\n"
        f"Snapshot Telemetry: {json.dumps(market_snapshot or {}, indent=2)[:1000]}\n\n"
        "Diagnose why this trade failed (e.g., entered against higher-timeframe momentum, faded an overbought move too early, or entered in chop without cushion).\n"
        "Formulate ONE concise, highly actionable defensive rule that will prevent Google Gemini from repeating this error on future intervals.\n"
        "Return ONLY a valid JSON object with no markdown:\n"
        "{\n"
        '  "failure_category": "COUNTER_TREND_FADE" | "CHOP_DEADZONE" | "STOP_LOSS_WHIPSAW" | "FALSE_BREAKOUT",\n'
        '  "actionable_guard_rule": "Surgical 1-sentence guard rule starting with: Loss Guard Veto: ..."\n'
        "}"
    )

    headers = {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    payload = {
        "model": get_claude_model(),
        "max_tokens": 400,
        "messages": [{"role": "user", "content": prompt}],
    }

    try:
        resp = requests.post(ANTHROPIC_API_URL, headers=headers, json=payload, timeout=20.0)
        if resp.status_code == 200:
            data = resp.json()
            raw_text = ""
            for block in data.get("content", []):
                if block.get("type") == "text":
                    raw_text = block.get("text", "").strip()
                    break
            if "{" in raw_text and "}" in raw_text:
                raw_text = raw_text[raw_text.find("{"):raw_text.rfind("}") + 1]
            parsed = json.loads(raw_text)

            rule = parsed.get("actionable_guard_rule", "")
            if rule:
                existing = load_strategic_directives()
                asset_data = existing.get(asset, {})
                guards = asset_data.get("loss_guards", [])
                
                # Append new rule and keep last 3 most recent rules
                guards.append({
                    "rule": rule,
                    "category": parsed.get("failure_category", "UNKNOWN"),
                    "ticker": ticker,
                    "timestamp": time.time(),
                })
                asset_data["loss_guards"] = guards[-3:]
                existing[asset] = asset_data
                save_strategic_directives(existing)
                logger.info(f"[ClaudeStrategic] Added loss guard for {asset}: {rule}")

    except Exception as e:
        logger.debug(f"[ClaudeStrategic] Loss forensics failed: {e}")
