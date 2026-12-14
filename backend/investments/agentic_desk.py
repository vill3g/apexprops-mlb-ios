"""
Agentic Intraday AI Desk for US Stocks, ETFs & Options
Powered by Google Gemini (gemini-3.5-flash & gemma-4-26b-a4b-it).
Comprises 3 Specialized Reasoning Agents:
1. Technical & Microstructure Agent: Analyzes ORB, VWAP, EMA9/21, Squeeze, and RVOL.
2. Options Greeks & Structure Agent: Selects between equity shares vs leveraged defined-risk options.
3. Risk & Buying-Power Governor Agent: Enforces buying power, position caps, and Kelly sizing (Unrestricted PDT).
"""

import json
import logging
import os
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Dict, List, Optional, Any
import requests

from backend.investments.intraday_scanner import IntradayStockScanner
from backend.investments.options_selector import OptionsContractSelector
from backend.investments.robinhood_client import RobinhoodMarketSession
from backend.investments.microstructure_engine import MicrostructureEngine
from backend.investments.macro_catalyst_engine import MacroCatalystEngine
from backend.investments.regime_bandit import RegimeBanditEngine
from backend.investments.options_quant_engine import OptionsQuantEngine

logger = logging.getLogger(__name__)

GEMINI_API_KEY = os.environ.get("INVESTMENTS_GEMINI_API_KEY", "").strip()  # Strictly isolated from BTC paid key
# Model for the desk's synthesis call. The lite model is the cheapest and fits this short JSON task.
GEMINI_MODEL = os.environ.get("INVESTMENTS_GEMINI_MODEL", os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")).strip()
# The desk runs every cycle for every candidate, so each symbol's answer is reused for a while.
LLM_CACHE_TTL_SEC = 900.0     # 15 minutes after a successful answer
LLM_FAILURE_TTL_SEC = 300.0   # 5 minutes before retrying a symbol whose call failed
_LLM_CACHE: Dict[str, tuple] = {}   # symbol -> (expires_at, result or None)
_LLM_CACHE_LOCK = threading.Lock()
_GUARDRAIL_LOCK = threading.Lock()
_GUARDRAIL_STATS = {
    "opening_bell_blocked": 0,
    "min_rvol_blocked": 0,
    "macro_bearish_blocked": 0,
    "vwap_extended_blocked": 0,
    "overhead_res_blocked": 0,
    "weak_rs_blocked": 0,
    "binary_trap_blocked": 0,
    "sweep_trend_day_blocked": 0,
    "regime_chop_blocked": 0,
    "executed": 0,
    "since_ts": time.time(),
}


def _bump_guardrail(key: str) -> None:
    with _GUARDRAIL_LOCK:
        _GUARDRAIL_STATS[key] = int(_GUARDRAIL_STATS.get(key, 0)) + 1


def get_guardrail_stats() -> Dict[str, Any]:
    with _GUARDRAIL_LOCK:
        return dict(_GUARDRAIL_STATS)


def _gemini_url() -> str:
    return f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"


def _llm_cache_lookup(symbol: str):
    """(hit, result). A hit with result None means the last call for this symbol failed."""
    with _LLM_CACHE_LOCK:
        entry = _LLM_CACHE.get(symbol)
    if entry and entry[0] > time.time():
        return True, entry[1]
    return False, None


def _llm_cache_store(symbol: str, result: Optional[Dict[str, Any]]) -> None:
    ttl = LLM_CACHE_TTL_SEC if result is not None else LLM_FAILURE_TTL_SEC
    with _LLM_CACHE_LOCK:
        _LLM_CACHE[symbol] = (time.time() + ttl, result)


def _call_desk_llm(prompt: str) -> Optional[Dict[str, Any]]:
    """One Gemini call. Returns the parsed JSON, or None on any failure (the caller uses the fallback)."""
    try:
        resp = requests.post(
            _gemini_url(),
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 300}
            },
            timeout=4.0
        )
        if resp.status_code != 200:
            logger.debug(f"[AgenticInvestmentsDesk] Gemini returned HTTP {resp.status_code}")
            return None
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        clean_text = text.replace("```json", "").replace("```", "").strip()
        return json.loads(clean_text)
    except Exception as e:
        logger.debug(f"[AgenticInvestmentsDesk] Gemini synthesis fallback: {e}")
        return None


class AgenticInvestmentsDesk:
    """Intraday AI Trading Desk for Robinhood Equities and Options."""

    def __init__(self):
        self.scanner = IntradayStockScanner()
        self.options_selector = OptionsContractSelector()

    def evaluate_opportunity(
        self,
        symbol: str,
        user_config: Dict[str, Any],
        buying_power: float
    ) -> Dict[str, Any]:
        """
        Runs the full 3-Stage Agentic Reasoning Pipeline on a candidate symbol.
        Returns trade recommendation dossier or PASS.
        """
        session = RobinhoodMarketSession.get_current_session()
        breadth = self.scanner.get_market_breadth()
        tech = self.scanner.analyze_symbol(symbol)

        # Pre-filter: Check minimum scanner confidence and market session
        min_conf = float(user_config.get("investments_min_confidence", 72.0))

        # Frontier 4: Cross-Asset Macro & Catalyst Evaluation
        macro_lead_lag = MacroCatalystEngine.get_kalshi_macro_lead_lag()
        sec_catalyst = MacroCatalystEngine.evaluate_sec_catalyst(symbol)
        
        # Apply macro and catalyst multipliers to confidence
        adjusted_conf = tech.get("confidence", 0.0) * sec_catalyst.get("conviction_boost", 1.0)
        if macro_lead_lag.get("event_freeze_active"):
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": adjusted_conf,
                "reason": f"Macro Event Freeze Active ({macro_lead_lag.get('active_event_name')}). All execution paused.",
                "macro_snapshot": macro_lead_lag
            }

        # Frontier 3: Market Regime Detection
        regime_info = RegimeBanditEngine.detect_market_regime(
            bars=tech.get("bars") or [],
            adx=float(tech.get("adx", 25.0)),
            atr=float(tech.get("atr", 1.5)),
            rvol=float(tech.get("rvol", 1.2))
        )
        setup_type = tech.get("setup_type", "ORB_BREAKOUT")
        if regime_info["regime"] == "HIGH_VOLATILITY_CHOP":
            _bump_guardrail("regime_chop_blocked")
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": adjusted_conf,
                "reason": "Market in HIGH_VOLATILITY_CHOP regime. Breakout strategies muted.",
                "regime_info": regime_info
            }

        if adjusted_conf < min_conf or tech.get("bias") == "NEUTRAL":
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": tech.get("confidence", 0.0),
                "reason": f"Scanner confidence ({tech.get('confidence', 0.0):.1f}%) below minimum hurdle ({min_conf:.1f}%) or bias is Neutral.",
                "technical_snapshot": tech,
                "market_session": session
            }

        if not session["can_daytrade"]:
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": tech.get("confidence", 0.0),
                "reason": f"Market session ({session['state']}) does not permit intraday day-trading.",
                "market_session": session
            }

        # Guardrail 1: Opening-bell stabilization buffer (09:30-09:45 ET)
        now_et = datetime.now(ZoneInfo("America/New_York"))
        et_hhmm = now_et.hour * 100 + now_et.minute
        if 930 <= et_hhmm < 945:
            _bump_guardrail("opening_bell_blocked")
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": tech.get("confidence", 0.0),
                "reason": "Opening-bell stabilization window (09:30-09:45 ET); waiting for opening range to settle.",
                "market_session": session
            }

        # Guardrail 2: Enforce minimum relative volume (RVOL) across all setups
        min_rvol = float(user_config.get("investments_min_rvol", 1.3))
        curr_rvol = float(tech.get("rvol") or 0.0)
        if min_rvol > 0 and curr_rvol < min_rvol:
            _bump_guardrail("min_rvol_blocked")
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": adjusted_conf,
                "reason": f"RVOL ({curr_rvol:.2f}x) below minimum liquidity threshold ({min_rvol:.2f}x).",
                "technical_snapshot": tech
            }

        # Guardrail 3: Macro alignment - block counter-trend BULLISH longs during RISK_OFF_BEARISH selloffs
        macro_bias = str(breadth.get("macro_bias") or "").upper()
        spy_chg = float(breadth.get("spy_change_pct") or 0.0)
        qqq_chg = float(breadth.get("qqq_change_pct") or 0.0)
        if tech.get("bias") == "BULLISH" and (macro_bias == "RISK_OFF_BEARISH" or (spy_chg <= -0.35 and qqq_chg <= -0.50)):
            _bump_guardrail("macro_bearish_blocked")
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": adjusted_conf,
                "reason": f"Macro regime {macro_bias or 'BEARISH'} (SPY {spy_chg:+.2f}%, QQQ {qqq_chg:+.2f}%); blocking counter-trend BULLISH long.",
                "breadth": breadth
            }

        # Guardrail 4: Anti-VWAP-chasing filter (avoid buying >2.5% extended above VWAP with tight 1% SL)
        curr_px = float(tech.get("price") or 0.0)
        curr_vwap = float(tech.get("vwap") or 0.0)
        if curr_px > 0 and curr_vwap > 0:
            vwap_dist_pct = ((curr_px - curr_vwap) / curr_vwap) * 100.0
            if tech.get("bias") == "BULLISH" and vwap_dist_pct > 2.5:
                _bump_guardrail("vwap_extended_blocked")
                return {
                    "decision": "PASS",
                    "symbol": symbol,
                    "confidence": adjusted_conf,
                    "reason": f"Overextended +{vwap_dist_pct:.2f}% above VWAP (${curr_vwap:.2f}); avoiding pullback trap.",
                    "technical_snapshot": tech
                }
            if tech.get("bias") == "BEARISH" and vwap_dist_pct < -2.5:
                _bump_guardrail("vwap_extended_blocked")
                return {
                    "decision": "PASS",
                    "symbol": symbol,
                    "confidence": adjusted_conf,
                    "reason": f"Overextended {vwap_dist_pct:.2f}% below VWAP (${curr_vwap:.2f}); avoiding bounce trap.",
                    "technical_snapshot": tech
                }

        # Guardrail 5: Overhead Multi-Timeframe Resistance Trap (< 0.5% below PDH or Daily SMA200)
        overhead_res_pct = tech.get("overhead_res_pct")
        if tech.get("bias") == "BULLISH" and overhead_res_pct is not None and 0.0 < float(overhead_res_pct) < 0.5:
            _bump_guardrail("overhead_res_blocked")
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": adjusted_conf,
                "reason": f"Overhead resistance trap: price within +{float(overhead_res_pct):.2f}% below PDH/SMA200.",
                "technical_snapshot": tech
            }

        # Guardrail 6: Relative Strength vs SPY filter (focus on institutional leaders)
        rs_vs_spy = round(float(tech.get("change_pct") or 0.0) - spy_chg, 2)
        if tech.get("bias") == "BULLISH" and rs_vs_spy < -0.25:
            _bump_guardrail("weak_rs_blocked")
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": adjusted_conf,
                "reason": f"Weak Relative Strength vs SPY ({rs_vs_spy:+.2f}%); focusing on market leaders.",
                "technical_snapshot": tech
            }

        # Guardrail 7: Binary / Dilution Trap Filter
        if tech.get("bias") == "BULLISH" and sec_catalyst.get("binary_trap"):
            _bump_guardrail("binary_trap_blocked")
            return {
                "decision": "PASS",
                "symbol": symbol,
                "confidence": adjusted_conf,
                "reason": f"Catalyst binary/dilution trap detected: {sec_catalyst.get('headline')}",
                "catalyst": sec_catalyst
            }

        # Guardrail 8: Trend Day Breakout Fade Trap (protects against shorting strong session breakouts)
        if tech.get("setup_type") == "SESSION_SWEEP_FVG" and tech.get("bias") == "BEARISH":
            if macro_bias == "RISK_ON_BULLISH" and rs_vs_spy > 0.5 and curr_rvol >= 2.0:
                _bump_guardrail("sweep_trend_day_blocked")
                return {
                    "decision": "PASS",
                    "symbol": symbol,
                    "confidence": adjusted_conf,
                    "reason": f"Trend Day Breakout trap: stock has massive RVOL ({curr_rvol:.2f}x) and relative strength (+{rs_vs_spy:.2f}%) during RISK_ON_BULLISH macro; blocking counter-trend fade.",
                    "technical_snapshot": tech
                }

        # Stage 2: Options vs Shares Structuring
        asset_classes = str(user_config.get("investments_asset_classes") or "STOCKS,ETFS,OPTIONS").upper()
        allow_options = ("OPTIONS" in asset_classes or "ALL" in asset_classes or "ANY" in asset_classes)
        allow_stocks = any(tok in asset_classes for tok in ("STOCKS", "ETFS", "EQUITIES", "ALL", "ANY"))

        option_contract = None
        if allow_options:
            option_contract = self.options_selector.select_best_contract(
                symbol=symbol,
                bias=tech["bias"],
                target_delta=float(user_config.get("investments_options_delta_target", 0.45)),
                dte_window=str(user_config.get("investments_options_dte_window", "0DTE_WEEKLY")),
                max_spread_pct=float(user_config.get("investments_options_max_spread_pct", 8.0)),
                min_oi=int(user_config.get("investments_options_min_oi", 250))
            )

        # Account-Growth Sizing & Risk Governor (compounds capital toward A+ market leaders)
        configured_size = user_config.get("investments_daytrade_trade_size_dollars") or user_config.get("investments_trade_size_dollars") or 250.0
        wager_cap = float(configured_size)
        max_exposure_pct = float(user_config.get("investments_max_exposure_pct") or 50.0)
        growth_target = max(wager_cap, buying_power * min(0.35, max_exposure_pct / 100.0))
        conviction_mult = 1.2 if adjusted_conf >= 82.0 else 1.0
        max_daily_risk = float(user_config.get("investments_max_daily_risk", 500.0))
        trade_capital = min(growth_target * conviction_mult, buying_power, max_daily_risk)

        if trade_capital < 5.0:
            return {
                "decision": "PASS",
                "symbol": symbol,
                "reason": f"Insufficient allocated capital (${trade_capital:.2f}) for trade entry.",
                "buying_power": buying_power
            }

        # Prefer Options if available within capital; spot long equity BUY is strictly for BULLISH setups
        # (bearish breakdowns trade PUT options only so we never buy shares into a drop)
        recommended_vehicle = "STOCK"
        sizing_details = {}

        if allow_options and option_contract and option_contract.get("cost_per_contract", 9999) <= trade_capital:
            recommended_vehicle = "OPTION"
            cost_per = option_contract["cost_per_contract"]
            contracts = max(1, int(trade_capital / max(cost_per, 1.0)))
            total_cost = round(contracts * cost_per, 2)
            sizing_details = {
                "vehicle": "OPTION",
                "contract_ticker": option_contract["contract_ticker"],
                "option_type": option_contract["option_type"],
                "strike": option_contract["strike"],
                "expiration": option_contract["expiration"],
                "contracts": contracts,
                "price_per_contract": option_contract["ask"],
                "cost_total": total_cost,
                "tp_pct": float(user_config.get("investments_option_tp_pct", 35.0)),
                "sl_pct": float(user_config.get("investments_option_sl_pct", 20.0))
            }
        elif allow_stocks and tech.get("bias") == "BULLISH":
            price = tech["price"]
            # Dynamic ATR-normalized SL/TP & inverse-volatility sizing (min 2.5:1 R:R)
            atr_val = float(tech.get("atr") or 0.0)
            atr_pct = (atr_val / max(price, 0.01)) * 100.0 if atr_val > 0 else float(tech.get("daily_atr_pct") or 1.0)
            base_sl = float(user_config.get("investments_stock_sl_pct", 1.0))
            dyn_sl = round(max(0.8, min(2.2, max(base_sl, atr_pct * 2.2))), 2)
            base_tp = float(user_config.get("investments_stock_tp_pct", 2.5))
            dyn_tp = round(max(base_tp, dyn_sl * 2.5), 2)

            # Institutional Session Liquidity Sweep & FVG custom stop and draw-on-liquidity targeting
            sweep_meta = tech.get("session_sweep_fvg")
            if sweep_meta:
                inval = float(sweep_meta.get("invalidation_level") or price * 0.99)
                stop_px = max(0.01, inval - (atr_val * 0.25))
                sweep_sl_pct = round(max(0.8, min(2.5, ((price - stop_px) / max(price, 0.01)) * 100.0)), 2)
                dyn_sl = max(dyn_sl, sweep_sl_pct)
                draw_px = float(sweep_meta.get("draw_on_liquidity") or price * 1.03)
                draw_gain_pct = round(max(0.0, ((draw_px - price) / max(price, 0.01)) * 100.0), 2)
                dyn_tp = round(max(dyn_tp, draw_gain_pct, dyn_sl * 2.5), 2)

            vol_scale = min(1.25, max(0.5, 1.2 / max(dyn_sl, 0.5)))
            sized_capital = min(buying_power, max_daily_risk, trade_capital * vol_scale)

            allow_fractional = bool(user_config.get("investments_allow_fractional", 1))
            if allow_fractional:
                shares = round(sized_capital / max(price, 0.01), 3)
            else:
                shares = int(sized_capital / max(price, 0.01))

            if shares <= 0:
                return {
                    "decision": "PASS",
                    "symbol": symbol,
                    "reason": f"Stock share price (${price:.2f}) exceeds trade capital (${sized_capital:.2f}) and fractional shares disabled."
                }

            total_cost = round(shares * price, 2)
            sizing_details = {
                "vehicle": "STOCK",
                "shares": shares,
                "price": price,
                "cost_total": total_cost,
                "tp_pct": dyn_tp,
                "sl_pct": dyn_sl,
                "atr_pct": round(atr_pct, 2),
                "vol_scale": round(vol_scale, 2),
                "session_sweep_fvg": sweep_meta,
            }
        elif tech.get("bias") == "BEARISH":
            return {
                "decision": "PASS",
                "symbol": symbol,
                "reason": "Bearish setup requires an affordable PUT contract (long spot shares skipped)."
            }
        else:
            return {
                "decision": "PASS",
                "symbol": symbol,
                "reason": "No supported asset class enabled or within capital bounds."
            }

        # Prompt Gemini for final Desk synthesis
        dossier = self._synthesize_ai_dossier(
            symbol=symbol,
            tech=tech,
            breadth=breadth,
            sizing=sizing_details,
            user_config=user_config,
            catalyst=sec_catalyst
        )

        _bump_guardrail("executed")
        return {
            "decision": "EXECUTE",
            "symbol": symbol,
            "bias": tech["bias"],
            "setup_type": tech["setup_type"],
            "confidence": round(adjusted_conf, 2),
            "opportunity_score": float(tech.get("opportunity_score") or adjusted_conf),
            "recommended_vehicle": recommended_vehicle,
            "sizing": sizing_details,
            "technical_snapshot": tech,
            "breadth": breadth,
            "dossier": dossier,
            "market_session": session,
            "generated_at": time.time()
        }

    def _synthesize_ai_dossier(
        self,
        symbol: str,
        tech: Dict[str, Any],
        breadth: Dict[str, Any],
        sizing: Dict[str, Any],
        user_config: Dict[str, Any],
        catalyst: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Synthesizes high-conviction narrative using Gemini."""
        prompt = f"""You are an algorithmic sentiment and equities data summarizer providing educational technical observations.
Evaluate the following intraday setup and provide a concise quantitative trade breakdown.

SYMBOL: {symbol}
BIAS: {tech.get('bias')}
SETUP: {tech.get('setup_type')}
PRICE: ${tech.get('price'):.2f} (RVOL: {tech.get('rvol')}x, VWAP: ${tech.get('vwap'):.2f}, EMA9: ${tech.get('ema9'):.2f}, EMA21: ${tech.get('ema21'):.2f}, RSI: {tech.get('rsi')})
MARKET BREADTH: {breadth.get('macro_bias')} (SPY: {breadth.get('spy_change_pct')}%, QQQ: {breadth.get('qqq_change_pct')}%)
RECOMMENDED VEHICLE: {sizing.get('vehicle')} (Details: {json.dumps(sizing)})

Output strict JSON:
{{
  "thesis": "<2 sentence institutional rationale>",
  "key_catalysts": ["<point 1>", "<point 2>"],
  "conviction_score": <number 72 to 92>,
  "risk_warning": "<key risk or invalidation level>"
}}
JSON ONLY:"""

        # Gemini synthesis is a paid call per candidate per investments cycle (no cache). It is off unless
        # INVESTMENTS_LLM_DESK=1 is set; the deterministic fallback below is used otherwise.
        if GEMINI_API_KEY and os.environ.get("INVESTMENTS_LLM_DESK", "0").strip() == "1":
            hit, cached = _llm_cache_lookup(symbol)
            if not hit:
                cached = _call_desk_llm(prompt)
                _llm_cache_store(symbol, cached)
            if cached is not None:
                return cached

        # Deterministic Institutional Fallback
        sweep_fvg = tech.get("session_sweep_fvg") or {}
        thesis_text = (
            f"Institutional {sweep_fvg.get('sweep_type', 'LIQUIDITY_SWEEP').replace('_', ' ').title()} at {sweep_fvg.get('swept_level_name', 'Session Extreme')} "
            f"(${sweep_fvg.get('swept_level_price', 0.0):.2f}) with FVG [{sweep_fvg.get('fvg_low', 0.0):.2f}-{sweep_fvg.get('fvg_high', 0.0):.2f}] on {symbol}, "
            f"targeting Draw on Liquidity (${sweep_fvg.get('draw_on_liquidity', tech.get('vwap', 0.0)):.2f})."
            if sweep_fvg else
            f"{tech.get('setup_type')} confirmation on {symbol} with {tech.get('rvol')}x RVOL above VWAP ${tech.get('vwap'):.2f}, aligning with institutional {breadth.get('macro_bias')} momentum."
        )

        return {
            "thesis": thesis_text,
            "key_catalysts": [
                f"{tech.get('bias')} {'volume expansion' if float(tech.get('rvol') or 0) >= 1.2 else 'volume flow'} ({tech.get('rvol')}x RVOL)",
                f"Trend alignment with SPY ({breadth.get('spy_change_pct')}%) and QQQ ({breadth.get('qqq_change_pct')}%)"
            ],
            "conviction_score": tech.get("confidence", 75.0),
            "rs_vs_spy": round(float(tech.get("change_pct") or 0.0) - float(breadth.get("spy_change_pct") or 0.0), 2),
            "key_levels": {
                "pdh": tech.get("pdh"),
                "pdl": tech.get("pdl"),
                "vwap": tech.get("vwap"),
                "sma200": tech.get("daily_sma200"),
                "swept_level": sweep_fvg.get("swept_level_name"),
                "draw_on_liquidity": sweep_fvg.get("draw_on_liquidity"),
                "fvg_range": f"[{sweep_fvg.get('fvg_low', 0.0):.2f}-{sweep_fvg.get('fvg_high', 0.0):.2f}]" if sweep_fvg else None,
            },
            "risk_reward": f"{round(float(sizing.get('tp_pct') or 2.5) / max(float(sizing.get('sl_pct') or 1.0), 0.1), 1)}:1",
            "catalyst_sentiment": (catalyst or {}).get("catalyst_sentiment", "NEUTRAL"),
            "catalyst_headline": (catalyst or {}).get("headline", ""),
            "risk_warning": f"Invalidate setup if price breaches swing extreme (${sweep_fvg.get('invalidation_level', tech.get('vwap', 0.0)):.2f})"
        }
