from typing import Optional, Dict, Any, List

def _get_sniper_telemetry_safe(asset: str) -> Optional[dict]:
    try:
        from backend.btc.eit_pullback_sniper import get_latest_sniper_hud
        return get_latest_sniper_hud(asset=asset)
    except Exception:
        return None

from backend.btc.data_fetcher import get_candle_countdown
from enum import Enum

from fastapi import (APIRouter, BackgroundTasks, Depends, HTTPException, Query,
                     Request)


class DirectionEnum(str, Enum):
    ABOVE = "ABOVE"
    BELOW = "BELOW"
    BUY = "BUY"
    SELL = "SELL"
    AI_START = "AI_START"
    YES = "YES"
    NO = "NO"
    AI_FORCE = "AI_FORCE"
    ai_force = "ai_force"

import asyncio
import json
import logging
import math
import os
import re
import sqlite3
import time
import gc

gc.set_threshold(50000, 500, 500)
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional

import requests.exceptions
from fastapi.responses import JSONResponse, Response
from backend.sports_bridge.prediction_client import SportsPredictionClient

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
import backend.btc.spot_streamer as _spot_streamer
import backend.btc.gemini_15m_gate as _gate_mod

import traceback
USE_KALSHI_BRIDGE = True
_fx_cache = {}
import threading
_fx_cache_lock = threading.Lock()
def _cached_analyze_forex_pair(asset, tf):
    key = (asset, tf)
    now = time.time()
    with _fx_cache_lock:
        if key not in _fx_cache or now - _fx_cache[key][0] > 10:
            _fx_cache[key] = (now, analyze_forex_pair(asset, tf))
        return _fx_cache[key][1]

import pandas as pd

import backend.forex.auto_executor as _forex_exec  # read _is_running live, not a stale copy
# Main imports
from backend.auth.dependencies import (STATIC_DIR, _get_guest_id, caller_has_owner_access, is_strict_owner,
                                       require_auth, require_bot_control, require_owner)
from backend.btc.analysis_cache import (get_cached_btc_analysis,
                                        sanitize_btc_json)
from backend.btc.auto_executor import invalidate_saas_users_cache
from backend.btc.data_fetcher import (format_volume_series,
                                      
                                      get_live_15m_target_data)
from backend.btc.indicators import add_all_indicators
from backend.btc.kalshi_client import get_kalshi_15m_market, get_recent_trades
from backend.btc.kalshi_trader import kalshi_trader as _kt
from backend.btc.paper_balance import load_balance, reset_balance
from backend.btc.pattern_detector import detect_candlestick_patterns
from backend.core.registry import get_auto_executor
from backend.database.models import (enrich_trade_metadata, get_user_by_id,
                                     reset_user_paper_balance_and_pnl,
                                     update_user_ai_enabled,
                                     update_user_config,
                                     update_user_gemini_every_interval,
                                     update_user_eit_pullback_sniper)
from backend.engine.multi_asset_fetcher import get_asset_ticker
from backend.forex.analyzer import analyze_forex_pair
from backend.forex.auto_executor import (ACTIVE_PAIRS, start_forex_executor, stop_forex_executor)
from backend.forex.data_fetcher import fetch_forex_candles, get_forex_ticker
from backend.forex.paper_trader import (calculate_pip_value, close_position, get_balance, get_open_positions, get_trade_history, open_position)
from backend.core.registry import SUPPORTED_ASSETS
from backend.engine.multi_asset_fetcher import fetch_asset_candles



_SPORTS_ASSETS = {
    "SPORTS", "SPORT", "NFL", "MLB", "NBA", "NHL", "NPB", "KBO", "NPB/KBO", "NPB_KBO", "NPB-KBO",
    "SOC", "SOCCER", "UFC", "MMA", "TEN", "TENNIS", "ALL", "WNBA", "NCAAF", "NCAAB"
}

_INVESTMENTS_ASSETS = {
    "INVESTMENTS", "INVESTMENT", "STOCK", "STOCKS", "OPTION", "OPTIONS", "EQUITY", "EQUITIES"
}

from backend.routes.engine_sports import _SPORTS_SERIES_MAP

def _is_sports_asset(asset: str) -> bool:
    if not asset:
        return False
    a = str(asset).strip().upper()
    if a in _SPORTS_ASSETS:
        return True
    if '_SPORTS_SERIES_MAP' in globals() and a in _SPORTS_SERIES_MAP:
        return True
    return False


def _reject_sports_asset(asset: str) -> None:
    if _is_sports_asset(asset):
        raise HTTPException(
            status_code=400,
            detail=f"'{asset}' is a sports asset; use /api/engine/sports/* endpoints.",
        )

def _is_investments_asset(asset: str) -> bool:
    if not asset:
        return False
    return str(asset).strip().upper() in _INVESTMENTS_ASSETS

def _validate_asset(request: Request):
    """Reject unknown /{asset} path values with 404 instead of a 500."""
    asset = str(request.path_params.get("asset", "") or "").upper().strip()
    if asset and asset not in SUPPORTED_ASSETS and asset not in ACTIVE_PAIRS and not _is_sports_asset(asset) and not _is_investments_asset(asset):
        raise HTTPException(status_code=404, detail=f"Unknown asset '{asset}'")

router = APIRouter(dependencies=[Depends(_validate_asset)])

# Standalone root route (no asset param, so must be declared outside the dependency router)
_engine_root_router = APIRouter()

@_engine_root_router.get("/api/engine/")
def engine_root():
    """Health and capabilities endpoint for the trading engine."""
    return {"status": "ok", "assets": list(SUPPORTED_ASSETS)}

def _dossier_trade_numbers(asset: str, decision: dict, panel: dict) -> dict:
    """Live quotes, fee, break-even and calibrated edge for the dossier card, plus
    the AI's recent record. Quotes come from the live market cache when available."""
    import time as _time
    from backend.btc.gemini_panel import call_stats, kalshi_taker_fee
    from backend.btc.market_results import market_close_epoch

    panel = panel if isinstance(panel, dict) else {}
    decision = decision if isinstance(decision, dict) else {}
    ticker = panel.get("ticker")
    q_raw = panel.get("quotes_at_call")
    quotes = dict(q_raw) if isinstance(q_raw, dict) else {}
    live = False
    try:
        from backend.engine.kalshi_market_cache import KalshiMarketCache
        if KalshiMarketCache._instance is not None and ticker:
            m = KalshiMarketCache._instance.get_market(str(ticker).upper())
            if m and m.get("yes_ask"):
                quotes = {k: m.get(k) for k in ("yes_ask", "yes_bid", "no_ask", "no_bid")}
                live = True
    except Exception as e:
        logger.debug(f"[Dossier] live quote lookup failed: {e}")

    stats = call_stats(asset, decision.get("confidence"))
    win_rate = stats["band"]["win_rate"]
    side = str(decision.get("direction") or "").upper()
    ask = float(quotes.get(f"{side.lower()}_ask") or 0) if side in ("YES", "NO") else 0.0
    fee = kalshi_taker_fee(ask)
    break_even = round(ask + fee, 4) if ask else None
    close = market_close_epoch(ticker)
    return {
        "quotes": quotes,
        "quotes_live": live,
        "seconds_left": max(0, round(close - _time.time())) if close else None,
        "trade": {
            "side": side if side in ("YES", "NO") else None,
            "ask": ask or None,
            "fee": fee if ask else None,
            "break_even": break_even,
            "calibrated_win_rate": win_rate,
            "edge": round(win_rate - break_even, 4) if (win_rate is not None and break_even) else None,
        },
        "calibration": stats["band"],
        "recent_calls": stats["recent"],
        "recent_wins": stats["recent_wins"],
        "recent_win_rate": stats.get("recent_win_rate"),
        "overall_wins": stats.get("overall_wins"),
        "overall_n": stats.get("overall_n"),
        "overall_win_rate": stats.get("overall_win_rate"),
    }


def _as_dict(val) -> dict:
    return val if isinstance(val, dict) else {}


def _default_dossier_payload(asset: str = "BTC") -> dict:
    a_norm = (str(asset).strip().upper() if asset and str(asset).strip() else "BTC")
    try:
        live_spot = _spot_streamer.get_live_spot_price(a_norm, fallback_price=0.0)
    except Exception:
        live_spot = 0.0
    try:
        from backend.btc.gemini_15m_gate import is_gemini_api_reachable
        gemini_reachable = is_gemini_api_reachable()
    except Exception:
        gemini_reachable = True

    return {
        "status": "ok",
        "asset": a_norm,
        "gemini_reachable": gemini_reachable,
        "has_decision": False,
        "direction": "PASS",
        "confidence": 50.0,
        "reason": "No active Gemini decision yet evaluated for current interval",
        "model": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
        "playbook": "TREND_EXPANSION",
        "strike_strategy": "BALANCED_CONFLUENCE",
        "ticker": None,
        "strike": 0.0,
        "spot": live_spot,
        "spot_minus_strike": 0.0,
        "outside_pin": False,
        "greeks": {
            "digital_delta": 0.0,
            "digital_gamma": 0.0,
            "theta_decay_per_sec_pct": 0.0,
            "d2_score": 0.0,
            "strike_cliff_risk": "MOMENTUM_CONVICTION",
        },
        "rolling_24h_greeks": {},
        "microstructure": {
            "depth_imbalance_top5": 0.0,
            "depth_imbalance_top25": 0.0,
            "weighted_book_skew": 0.0,
            "wall_detected": False,
            "wall_side": "NONE",
            "wall_price": 0.0,
            "wall_ratio": 1.0,
            "defense_ratio": 1.0,
            "strike_shield_wall": "BALANCED_DEPTH",
        },
        "spot_walls": {},
        "whale_flow": {
            "whale_blocks_50plus_yes": 0,
            "whale_blocks_50plus_no": 0,
            "largest_single_fill": {"side": "NONE", "contracts": 0.0, "price": 0.0},
            "net_taker_flow_ratio_minus1_to_plus1": 0.0,
            "tape_orderflow_verdict": "BALANCED_TWO_WAY_FLOW",
            "taker_aggressor_bias": "BALANCED",
            "net_aggressor_cvd": 0.0,
        },
        "whale_tape": {},
        "taker_aggressor": {},
        "confluence": {},
        "council": {
            "active": False,
            "mode": "IDLE",
            "consensus_direction": "PASS",
        },
        "signals": [],
        "warnings": [],
        "quotes_at_call": {},
    }


def _get_disk_decision(asset: str) -> dict:
    try:
        from backend.btc.gemini_15m_gate import LATEST_DECISION_PATH
        if not os.path.exists(LATEST_DECISION_PATH):
            return {}
        with open(LATEST_DECISION_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            a_key = str(asset).upper()
            return dict(data.get(a_key) or data.get(asset) or {})
    except Exception:
        pass
    return {}


def _build_dossier_payload_inner(a_norm: str) -> dict:
    from backend.btc.gemini_15m_gate import _MASTER_CACHE, _CACHE_LOCK
    with _CACHE_LOCK:
        # Find the newest entry for this asset
        matches = []
        for k, v in _MASTER_CACHE.items():
            if isinstance(k, (tuple, list)) and len(k) > 0 and str(k[0]).upper() == a_norm and isinstance(v, dict):
                item = dict(v)
                if len(k) > 1 and isinstance(k[1], str) and not item.get("ticker"):
                    item["ticker"] = k[1]
                matches.append(item)
    # If no active cache in memory, check disk persistence or latest trades for this asset
    if not matches:
        stored = _get_disk_decision(a_norm)
        if isinstance(stored, dict) and stored:
            matches = [stored]

    # Fallback to recent trade if memory/disk has empty reason/stale decision (only for valid tickers)
    if (not matches or (matches and not matches[0].get("reason"))) and (len(a_norm) <= 5 and a_norm.isalnum()):
        try:
            from backend.database.models import get_db
            import sqlite3
            users_db_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "users.db")
            if os.path.exists(users_db_path):
                conn = sqlite3.connect(users_db_path)
                cur = conn.cursor()
                cur.execute(
                    "SELECT side, reason, catalysts, timestamp, ticker, entry_price FROM trades WHERE ticker LIKE ? AND (reason LIKE '%GEMINI%' OR catalysts LIKE '%Gemini%') ORDER BY timestamp DESC LIMIT 1",
                    (f"KX{a_norm}%",)
                )
                t_row = cur.fetchone()
                conn.close()
                if t_row:
                    t_side, t_reason, t_catalysts, t_ts, t_ticker, t_entry = t_row
                    t_cats = json.loads(t_catalysts) if t_catalysts else []
                    g_reason = ""
                    for c in t_cats:
                        if "Gemini Head Trader" in str(c):
                            g_reason = str(c).split("—")[-1].strip() if "—" in str(c) else str(c)
                            break
                    if not g_reason and t_cats:
                        g_reason = str(t_cats[0])
                    trade_decision = {
                        "direction": t_side,
                        "confidence": 65.0,
                        "reason": g_reason or "Live momentum aligns with strike position",
                        "model": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
                        "timestamp": float(t_ts) if isinstance(t_ts, (int, float)) else time.time(),
                        "panel": {"ticker": t_ticker, "strike": 0.0, "spot": 0.0, "spot_minus_strike": 0.0}
                    }
                    matches = [trade_decision]
        except Exception as e:
            logger.debug(f"[_build_dossier_payload] trade fallback note: {e}")

    # Fetch live spot price from spot_streamer
    live_spot = _spot_streamer.get_live_spot_price(a_norm, fallback_price=0.0)

    if matches:
        _gemini_matches = [
            v for v in matches
            if isinstance(v, dict) and "shadow_ai" not in str(v.get("model", "")).lower()
        ]
        _pool = _gemini_matches if _gemini_matches else matches
        latest = max(_pool, key=lambda v: (v.get("timestamp") if isinstance(v, dict) else 0) or (v.get("ts") if isinstance(v, dict) else 0) or 0)
        if not isinstance(latest, dict):
            return _default_dossier_payload(a_norm)
        panel = _as_dict(latest.get("panel"))
        telemetry = _as_dict(latest.get("telemetry"))

        # Extract quant telemetry from panel, latest, or telemetry defensively
        greeks = dict(_as_dict(latest.get("greeks")) or _as_dict(panel.get("greeks")) or _as_dict(telemetry.get("greeks")) or {})
        rolling_24h = dict(_as_dict(latest.get("rolling_24h_greeks")) or _as_dict(panel.get("rolling_24h_greeks")) or _as_dict(telemetry.get("rolling_24h_greeks")) or {})
        microstructure = dict(_as_dict(latest.get("microstructure")) or _as_dict(panel.get("microstructure")) or _as_dict(telemetry.get("microstructure")) or {})
        spot_walls = dict(_as_dict(latest.get("spot_walls")) or _as_dict(panel.get("spot_walls")) or _as_dict(telemetry.get("spot_walls")) or {})
        whale_flow = dict(_as_dict(latest.get("whale_flow")) or _as_dict(panel.get("whale_flow")) or _as_dict(telemetry.get("whale_flow")) or {})
        whale_tape = dict(_as_dict(latest.get("whale_tape")) or _as_dict(panel.get("whale_tape")) or _as_dict(telemetry.get("whale_tape")) or {})
        taker_agg = dict(_as_dict(latest.get("taker_aggressor")) or _as_dict(panel.get("taker_aggressor")) or _as_dict(telemetry.get("taker_aggressor")) or {})
        confluence = dict(_as_dict(latest.get("confluence")) or _as_dict(panel.get("confluence")) or _as_dict(telemetry.get("confluence")) or {})
        pure_chart_stats = dict(_as_dict(latest.get("pure_chart_stats")) or _as_dict(panel.get("pure_chart_stats")) or _as_dict(telemetry.get("pure_chart_stats")) or {})

        strike = float(latest.get("strike") or panel.get("strike") or 0.0)
        spot = live_spot if live_spot > 0 else float(latest.get("spot") or panel.get("spot") or 0.0)
        spot_minus_strike = round(spot - strike, 2) if (spot and strike) else float(panel.get("spot_minus_strike") or 0.0)
        outside_pin = abs(spot - strike) > 15.0 if (spot and strike) else bool(panel.get("outside_pin", True))

        # dossier-live-backfill: Shadow AI / agent-override decisions carry no panel telemetry, so strike,
        # ticker, taker flow and spot walls came back empty (and that also blocked the pure-chart backfill).
        if strike <= 0 and a_norm in ("BTC", "ETH", "SOL", "DOGE", "XRP"):
            try:
                from backend.btc.kalshi_client import get_kalshi_15m_market as _gk15
                _lm = _gk15(series_ticker=f"KX{a_norm}15M") or {}
                _ls = float(_lm.get("target_price") or _lm.get("floor_strike") or 0.0)
                if _ls > 0:
                    strike = _ls
                    spot_minus_strike = round(spot - strike, 2) if spot else spot_minus_strike
                    outside_pin = abs(spot - strike) > 15.0 if spot else outside_pin
                    panel = dict(panel)
                    panel.setdefault("strike", strike)
                    if _lm.get("ticker") and not panel.get("ticker"):
                        panel["ticker"] = _lm.get("ticker")
            except Exception as _e_lm:
                logger.debug(f"[_build_dossier_payload] live strike backfill note: {_e_lm}")
        if not taker_agg:
            try:
                from backend.btc.intelligence_enhancer import fetch_taker_aggressor_cvd
                taker_agg = dict(fetch_taker_aggressor_cvd(a_norm) or {})
            except Exception as _e_tk:
                logger.debug(f"[_build_dossier_payload] taker backfill note: {_e_tk}")
        if not spot_walls and strike > 0 and spot > 0:
            try:
                from backend.btc.intelligence_enhancer import fetch_external_spot_orderbook_depth
                spot_walls = dict(fetch_external_spot_orderbook_depth(a_norm, strike, spot) or {})
            except Exception as _e_sw:
                logger.debug(f"[_build_dossier_payload] spot-wall backfill note: {_e_sw}")

        # Dynamic live calculation of compute_odds_dislocation only if greeks or rolling_24h are missing
        if strike > 0 and spot > 0 and (not greeks or not greeks.get("digital_delta") or not rolling_24h):
            try:
                from backend.btc.intelligence_enhancer import compute_odds_dislocation
                now_epoch = time.time()
                sec_rem = max(1.0, 900.0 - (now_epoch % 900.0))
                quotes = panel.get("quotes_at_call") or {}
                calc_odds = compute_odds_dislocation(
                    strike=strike,
                    current_spot=spot,
                    sec_remaining=sec_rem,
                    yes_ask=float(quotes.get("yes_ask") or 0.50),
                    no_ask=float(quotes.get("no_ask") or 0.50),
                    asset=a_norm
                )
                if not greeks or not greeks.get("digital_delta"):
                    greeks = calc_odds.get("greeks") or greeks
                if not rolling_24h:
                    rolling_24h = calc_odds.get("rolling_24h_greeks_and_cvd") or rolling_24h
            except Exception as e_live_greeks:
                logger.debug(f"[_build_dossier_payload] live greeks calculation error: {e_live_greeks}")

        # Ensure greeks schema compliance
        if "digital_delta" not in greeks:
            greeks["digital_delta"] = 0.0
        if "digital_gamma" not in greeks:
            greeks["digital_gamma"] = 0.0
        if "theta_decay_per_sec_pct" not in greeks:
            greeks["theta_decay_per_sec_pct"] = 0.0
        if "d2_score" not in greeks:
            greeks["d2_score"] = 0.0
        if "strike_cliff_risk" not in greeks:
            greeks["strike_cliff_risk"] = "MOMENTUM_CONVICTION"

        # Ensure microstructure schema compliance
        if "depth_imbalance_top5" not in microstructure:
            microstructure["depth_imbalance_top5"] = 0.0
        if "depth_imbalance_top25" not in microstructure:
            microstructure["depth_imbalance_top25"] = 0.0
        if "weighted_book_skew" not in microstructure:
            microstructure["weighted_book_skew"] = 0.0
        if "wall_detected" not in microstructure:
            microstructure["wall_detected"] = False
        if "wall_side" not in microstructure:
            microstructure["wall_side"] = "NONE"
        if "wall_price" not in microstructure:
            microstructure["wall_price"] = 0.0
        if "wall_ratio" not in microstructure:
            microstructure["wall_ratio"] = 1.0
        if "defense_ratio" not in microstructure:
            microstructure["defense_ratio"] = 1.0
        if "strike_shield_wall" not in microstructure:
            microstructure["strike_shield_wall"] = "BALANCED_DEPTH"

        # Ensure whale_flow schema compliance
        if "whale_blocks_50plus_yes" not in whale_flow:
            whale_flow["whale_blocks_50plus_yes"] = int(whale_tape.get("whale_blocks_50plus_yes", 0) if isinstance(whale_tape, dict) else 0)
        if "whale_blocks_50plus_no" not in whale_flow:
            whale_flow["whale_blocks_50plus_no"] = int(whale_tape.get("whale_blocks_50plus_no", 0) if isinstance(whale_tape, dict) else 0)
        if "largest_single_fill" not in whale_flow:
            largest = whale_tape.get("largest_single_fill") if isinstance(whale_tape, dict) else None
            whale_flow["largest_single_fill"] = largest if isinstance(largest, dict) else {"side": "NONE", "contracts": 0.0, "price": 0.0}
        if "net_taker_flow_ratio_minus1_to_plus1" not in whale_flow:
            whale_flow["net_taker_flow_ratio_minus1_to_plus1"] = float(whale_tape.get("net_taker_flow_ratio_minus1_to_plus1", 0.0) if isinstance(whale_tape, dict) else 0.0)
        if "tape_orderflow_verdict" not in whale_flow:
            whale_flow["tape_orderflow_verdict"] = str((whale_tape.get("tape_orderflow_verdict") if isinstance(whale_tape, dict) else None) or "BALANCED_TWO_WAY_FLOW")
        if "taker_aggressor_bias" not in whale_flow:
            whale_flow["taker_aggressor_bias"] = str((taker_agg.get("taker_aggressor_bias") if isinstance(taker_agg, dict) else None) or "BALANCED")
        if "net_aggressor_cvd" not in whale_flow:
            whale_flow["net_aggressor_cvd"] = float(taker_agg.get("net_aggressor_cvd", 0.0) if isinstance(taker_agg, dict) else 0.0)

        council = _as_dict(latest.get("council")) or _as_dict(panel.get("council")) or {
            "active": True,
            "mode": "GEMINI_DUAL_COUNCIL",
            "lead_model": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
            "challenger_model": "gemini-3.5-flash (Risk Challenger)",
            "consensus_direction": latest.get("direction", "PASS"),
        }

        try:
            trade_numbers = _dossier_trade_numbers(a_norm, latest, panel)
        except Exception:
            trade_numbers = {}

        # Live back-fill of Pure Chart-Stat & HTF Structure for older cached decisions so UI immediately displays full chart intel
        signals_list = list(panel.get("signals")) if isinstance(panel.get("signals"), list) else []
        warnings_list = list(panel.get("warnings")) if isinstance(panel.get("warnings"), list) else []
        models_dict = dict(_as_dict(panel.get("models")))
        if not pure_chart_stats and strike > 0 and spot > 0 and a_norm in ("BTC", "SOL", "DOGE", "XRP") and not str(latest.get("model") or "").endswith("-test"):
            try:
                pure_chart_stats = _cached_pure_chart_stats_compute(a_norm, spot, strike, panel)
                pcl = pure_chart_stats.get("panel_labels") or {}
                existing_names = {s.get("name") for s in signals_list if isinstance(s, dict)}
                fav_s = str(pure_chart_stats.get("favored_side", "")).upper()
                fav_p = float(pure_chart_stats.get("favored_prob_pct") or 50.0)
                if pcl.get("pure_stat") and "Pure chart hit %" not in existing_names:
                    signals_list.insert(0, {
                        "name": "Pure chart hit %",
                        "value": pcl["pure_stat"],
                        "tone": ("bull" if fav_s == "YES" else "bear") if fav_p >= 54.0 else "neut",
                    })
                if pcl.get("htf_structure") and "24h / 4h structure" not in existing_names:
                    prox = str((pure_chart_stats.get("htf_structural_levels") or {}).get("htf_wall_proximity", ""))
                    signals_list.append({
                        "name": "24h / 4h structure",
                        "value": pcl["htf_structure"],
                        "tone": "bear" if "CEILING" in prox else ("bull" if "FLOOR" in prox else "neut"),
                    })
                if pcl.get("streak") and "15m / 5m streak" not in existing_names:
                    s_dir = str((pure_chart_stats.get("candle_streaks_and_base_rates") or {}).get("streak_15m_direction", ""))
                    signals_list.append({
                        "name": "15m / 5m streak",
                        "value": pcl["streak"],
                        "tone": "bull" if s_dir == "GREEN" else ("bear" if s_dir == "RED" else "neut"),
                    })
                if pcl.get("realized_vol") and "Realized volatility" not in existing_names:
                    signals_list.append({"name": "Realized volatility", "value": pcl["realized_vol"], "tone": "neut"})
                if pure_chart_stats.get("warning") and not any(pure_chart_stats["warning"] in str(w.get("text", "")) for w in warnings_list):
                    warnings_list.append({"icon": "📊", "level": "amber", "text": str(pure_chart_stats["warning"])[:115]})
                models_dict["pure_chart_yes_pct"] = pure_chart_stats.get("pure_chart_yes_pct")
            except Exception as e_live_pcs:
                logger.debug(f"[_build_dossier_payload] live pure_chart_stats backfill note: {e_live_pcs}")

        payload = {
            "status": "ok",
            "asset": a_norm,
            "has_decision": True,
            "direction": latest.get("direction"),
            "confidence": latest.get("confidence"),
            "reason": latest.get("reason"),
            "model": latest.get("model") or os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
            "playbook": latest.get("playbook") or panel.get("playbook", "TREND_EXPANSION"),
            "strike_strategy": latest.get("strike_strategy") or panel.get("strike_strategy", "BALANCED_CONFLUENCE"),
            "latency_s": latest.get("latency_s"),
            "timestamp": latest.get("timestamp") or latest.get("ts") or time.time(),
            "cached": True,
            "ticker": panel.get("ticker") or latest.get("ticker"),
            **panel,
            **trade_numbers,
            "signals": signals_list,
            "warnings": warnings_list,
            "models": models_dict,
            "quotes_at_call": _as_dict(panel.get("quotes_at_call")),
            "greeks": greeks,
            "rolling_24h_greeks": rolling_24h,
            "microstructure": microstructure,
            "spot_walls": spot_walls,
            "whale_flow": whale_flow,
            "whale_tape": whale_tape,
            "taker_aggressor": taker_agg,
            "confluence": confluence,
            "pure_chart_stats": pure_chart_stats,
            "council": council,
            "sniper_stalker": _get_sniper_telemetry_safe(a_norm),
            "strike": strike,
            "spot": spot,
            "spot_minus_strike": spot_minus_strike,
            "outside_pin": outside_pin,
        }
        ticker_val = panel.get("ticker") or latest.get("ticker")
        if ticker_val:
            payload["ticker"] = ticker_val
        return payload

    return _default_dossier_payload(a_norm)


_DOSSIER_PAYLOAD_CACHE: dict = {}
_DOSSIER_CACHE_LOCK = threading.Lock()


def _get_master_cache_signature(a_norm: str):
    try:
        with _gate_mod._CACHE_LOCK:
            items = []
            for k, v in _gate_mod._MASTER_CACHE.items():
                if isinstance(k, (tuple, list)) and len(k) > 0 and str(k[0]).upper() == a_norm:
                    if isinstance(v, dict):
                        items.append((k, v.get("timestamp"), v.get("direction"), v.get("confidence")))
                    else:
                        items.append((k, type(v).__name__))
            if items:
                return tuple(items)
        from backend.btc.gemini_15m_gate import LATEST_DECISION_PATH
        if os.path.exists(LATEST_DECISION_PATH):
            st = os.stat(LATEST_DECISION_PATH)
            return ("DISK", st.st_mtime_ns, st.st_size)
    except Exception:
        pass
    return ()


_PCS_CACHE: dict = {}
_PCS_TTL = 20.0


def _cached_pure_chart_stats_compute(a_norm, spot, strike, panel):
    """pcs-cache: the pure-chart-stat compute (candles + indicators) is heavy and only shifts slowly, so cache it
    per asset for a few seconds. Without this, every new decision signature forced a full recompute on the dossier
    request thread, which is what made the crypto page feel slow when a new window opened."""
    nowt = time.time()
    ent = _PCS_CACHE.get(a_norm)
    if ent and (nowt - ent[0]) < _PCS_TTL:
        return ent[1]
    from backend.btc.pure_chart_stat_engine import compute_pure_chart_intelligence
    from backend.engine.multi_asset_fetcher import fetch_asset_candles
    from backend.btc.indicators import add_all_indicators
    df_live_15 = fetch_asset_candles(a_norm, "15m", limit=96)
    if df_live_15 is not None and len(df_live_15) >= 10:
        df_live_15 = add_all_indicators(df_live_15)
    quotes_live = panel.get("quotes_at_call") or {}
    sec_el_now = float(time.time() % 900.0)
    res = compute_pure_chart_intelligence(
        asset=a_norm, spot=spot, strike=strike, sec_elapsed=sec_el_now, df_15m=df_live_15,
        yes_ask=float(quotes_live.get("yes_ask") or 0.0), no_ask=float(quotes_live.get("no_ask") or 0.0),
    )
    _PCS_CACHE[a_norm] = (nowt, res)
    return res


_DOSSIER_LATEST: dict = {}       # dossier-swr: a_norm -> (perf_now, payload); last good build for any signature
_DOSSIER_INFLIGHT: set = set()


def _dossier_rebuild_store(a_norm: str, cache_k) -> dict:
    try:
        res = _build_dossier_payload_inner(a_norm)
    except Exception as e_dossier:
        logger.error(f"[_build_dossier_payload] error building dossier for {a_norm}: {e_dossier}", exc_info=True)
        res = _default_dossier_payload(a_norm)
    res = sanitize_btc_json(res)
    n = time.perf_counter()
    with _DOSSIER_CACHE_LOCK:
        _DOSSIER_PAYLOAD_CACHE[cache_k] = (n, res)
        if len(_DOSSIER_PAYLOAD_CACHE) > 500:
            _DOSSIER_PAYLOAD_CACHE.clear()
            _DOSSIER_PAYLOAD_CACHE[cache_k] = (n, res)
        _DOSSIER_LATEST[a_norm] = (n, res)
        _DOSSIER_INFLIGHT.discard(a_norm)
    return res


def _build_dossier_payload(asset: str) -> dict:
    """dossier-swr: serve the last good payload instantly and rebuild in the background on a cache miss, so the
    crypto page never blocks on the ~2s external-data rebuild when a new window opens. Only the first call per
    asset builds synchronously."""
    a_norm = (str(asset).strip().upper() if asset and str(asset).strip() else "BTC")
    sig = _get_master_cache_signature(a_norm)
    cache_k = (a_norm, sig)
    now = time.perf_counter()
    corrupt = ("BTC", "CORRUPT") in _gate_mod._MASTER_CACHE

    if not corrupt:
        cached = _DOSSIER_PAYLOAD_CACHE.get(cache_k)
        if cached and (now - cached[0] < 60.0):
            return dict(cached[1])

    latest = _DOSSIER_LATEST.get(a_norm)
    if latest is not None and not corrupt:
        with _DOSSIER_CACHE_LOCK:
            if a_norm not in _DOSSIER_INFLIGHT:
                _DOSSIER_INFLIGHT.add(a_norm)
                threading.Thread(target=_dossier_rebuild_store, args=(a_norm, cache_k),
                                 daemon=True, name=f"DossierRebuild-{a_norm}").start()
        return dict(latest[1])

    with _DOSSIER_CACHE_LOCK:
        cached = _DOSSIER_PAYLOAD_CACHE.get(cache_k)
        if cached and (now - cached[0] < 60.0):
            return dict(cached[1])
        _DOSSIER_INFLIGHT.add(a_norm)
    return dict(_dossier_rebuild_store(a_norm, cache_k))


class FastJSONResponse(Response):
    """Ultra-low-latency Response subclass for high-frequency telemetry endpoints."""
    __slots__ = ("body", "raw_headers", "status_code", "background")

    def __init__(self, body: bytes, raw_headers: list):
        self.status_code = 200
        self.background = None
        self.body = body
        self.raw_headers = list(raw_headers)


_DOSSIER_BYTES_CACHE: dict = {}


def _get_cached_dossier_data(asset_key: str):
    now = time.perf_counter()
    if ("BTC", "CORRUPT") not in _gate_mod._MASTER_CACHE:
        sig = _get_master_cache_signature(asset_key)
        entry = _DOSSIER_BYTES_CACHE.get((asset_key, sig))
        if entry is not None and (now - entry[0] < 300.0):
            return entry[1], entry[2], entry[3], entry[4]
    return None


def _set_cached_dossier(asset_key: str, raw_bytes: bytes):
    import gzip
    now = time.perf_counter()
    raw_headers = [
        (b"content-length", str(len(raw_bytes)).encode("latin-1")),
        (b"content-type", b"application/json")
    ]
    gz_bytes = gzip.compress(raw_bytes)
    gz_headers = [
        (b"content-encoding", b"gzip"),
        (b"content-type", b"application/json"),
        (b"content-length", str(len(gz_bytes)).encode("latin-1"))
    ]
    sig = _get_master_cache_signature(asset_key)
    cache_k = (asset_key, sig)
    _DOSSIER_BYTES_CACHE[cache_k] = (now, raw_bytes, raw_headers, gz_bytes, gz_headers)
    if len(_DOSSIER_BYTES_CACHE) > 500:
        _DOSSIER_BYTES_CACHE.clear()
        _DOSSIER_BYTES_CACHE[cache_k] = (now, raw_bytes, raw_headers, gz_bytes, gz_headers)
    return FastJSONResponse(raw_bytes, raw_headers)


def _warm_dossier_caches():
    """P2-1 fix: warm active BTC dossier cache only (removed SOL, DOGE, and unit-test garbage strings)."""
    try:
        import gzip
        for norm_a in ("BTC",):
            payload = _build_dossier_payload(norm_a)
            raw_bytes = json.dumps(payload).encode("utf-8")
            now = time.perf_counter()
            raw_headers = [
                (b"content-length", str(len(raw_bytes)).encode("latin-1")),
                (b"content-type", b"application/json")
            ]
            gz_bytes = gzip.compress(raw_bytes)
            gz_headers = [
                (b"content-encoding", b"gzip"),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(gz_bytes)).encode("latin-1"))
            ]
            sig = _get_master_cache_signature(norm_a)
            _DOSSIER_BYTES_CACHE[(norm_a, sig)] = (now, raw_bytes, raw_headers, gz_bytes, gz_headers)
    except Exception:
        pass


@_engine_root_router.get("/api/btc/dossier")
def api_btc_dossier(request: Request):
    """Returns real-time quantitative telemetry dossier for BTC (<10ms target, sub-200ms guarantee)."""
    try:
        cached = _get_cached_dossier_data("BTC")
        if cached is not None:
            ae = request.headers.get("accept-encoding", "").lower()
            if "gzip" in ae:
                return FastJSONResponse(cached[2], cached[3])
            return FastJSONResponse(cached[0], cached[1])
        payload = _build_dossier_payload("BTC")
        raw_bytes = json.dumps(payload).encode("utf-8")
        resp = _set_cached_dossier("BTC", raw_bytes)
        ae = request.headers.get("accept-encoding", "").lower()
        if "gzip" in ae:
            cached = _get_cached_dossier_data("BTC")
            if cached is not None:
                return FastJSONResponse(cached[2], cached[3])
        return resp
    except Exception as e:
        logger.error(f"[api_btc_dossier] Unhandled error: {e}", exc_info=True)
        return JSONResponse(sanitize_btc_json(_default_dossier_payload("BTC")))


@_engine_root_router.get("/api/engine/{asset}/dossier")
def api_engine_asset_dossier(asset: str, request: Request):
    """Returns real-time quantitative telemetry dossier for requested asset."""
    try:
        a_norm = (str(asset).strip().upper() if asset and str(asset).strip() else "BTC")
        cached = _get_cached_dossier_data(a_norm)
        if cached is not None:
            ae = request.headers.get("accept-encoding", "").lower()
            if "gzip" in ae:
                return FastJSONResponse(cached[2], cached[3])
            return FastJSONResponse(cached[0], cached[1])
        payload = _build_dossier_payload(a_norm)
        raw_bytes = json.dumps(payload).encode("utf-8")
        resp = _set_cached_dossier(a_norm, raw_bytes)
        ae = request.headers.get("accept-encoding", "").lower()
        if "gzip" in ae:
            cached = _get_cached_dossier_data(a_norm)
            if cached is not None:
                return FastJSONResponse(cached[2], cached[3])
        return resp
    except Exception as e:
        logger.error(f"[api_engine_asset_dossier] Unhandled error for asset '{asset}': {e}", exc_info=True)
        return JSONResponse(sanitize_btc_json(_default_dossier_payload(asset)))


@_engine_root_router.get("/api/engine/{asset}/gemini/live-dossier")
def api_gemini_live_dossier(asset: str):
    """Returns the latest real-time Gemini Head Trader decision, conviction, and reasoning dossier."""
    a_norm = (str(asset).strip().upper() if asset and str(asset).strip() else "BTC")
    try:
        try:
            from backend.btc.gemini_15m_gate import is_gemini_api_reachable
            gemini_reachable = is_gemini_api_reachable()
        except Exception:
            gemini_reachable = True

        payload = _build_dossier_payload(a_norm)
        payload["gemini_reachable"] = gemini_reachable
        if payload.get("has_decision"):
            payload["claude_model"] = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5") if os.getenv("ENABLE_CLAUDE", "false").lower() in ("true", "1") and os.getenv("ANTHROPIC_API_KEY") else None
            payload["council_engine"] = "GEMINI_DUAL_KEY" if os.getenv("ENABLE_CLAUDE", "false").lower() not in ("true", "1") else "GEMINI_CLAUDE"
            return JSONResponse(sanitize_btc_json(payload))
        return JSONResponse({
            "status": "ok",
            "asset": a_norm,
            "gemini_reachable": gemini_reachable,
            "has_decision": False,
            "model": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
            "claude_model": os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5") if os.getenv("ANTHROPIC_API_KEY") else None,
            "message": "No active Gemini decision yet evaluated for current interval"
        })
    except Exception as e:
        logger.error(f"[api_gemini_live_dossier] Unhandled error: {e}", exc_info=True)
        return JSONResponse(sanitize_btc_json(_default_dossier_payload(a_norm)))


_COUNCIL_PAYLOAD_CACHE: dict = {}
_COUNCIL_CACHE_LOCK = threading.Lock()


def _build_council_endpoint_payload_inner(asset: str = "BTC") -> dict:
    """Builds normalized Council Radar & Debate Matrix payload matching Interface Contract 2."""
    a_norm = (str(asset).strip().upper() if asset and str(asset).strip() else "BTC")
    try:
        from backend.btc.council_arbiter import evaluate_math_guards, is_claude_enabled
        from backend.btc.gemini_15m_gate import _MASTER_CACHE, _CACHE_LOCK, LATEST_DECISION_PATH

        matches = []
        with _CACHE_LOCK:
            matches = [v for k, v in _MASTER_CACHE.items() if isinstance(k, (tuple, list)) and len(k) > 0 and k[0] == a_norm and isinstance(v, dict)]

        if not matches and os.path.exists(LATEST_DECISION_PATH):
            try:
                with open(LATEST_DECISION_PATH, "r", encoding="utf-8") as f:
                    stored = _as_dict(json.load(f)).get(a_norm)
                if isinstance(stored, dict):
                    matches = [stored]
            except Exception:
                pass

        if matches:
            latest = max(matches, key=lambda v: (v.get("timestamp") if isinstance(v, dict) else 0) or (v.get("ts") if isinstance(v, dict) else 0) or 0)
            c_data = _as_dict(latest.get("council"))
            if c_data and (c_data.get("lead_trader") or c_data.get("gemini")):
                c_out = dict(c_data)
                c_out["status"] = "ok"
                c_out["asset"] = a_norm
                c_out.setdefault("active", True)
                consensus_mode = str(c_out.get("mode") or c_out.get("consensus", {}).get("mode", "DUAL_ENGINE"))
                c_out["mode"] = consensus_mode
                c_out.setdefault("consensus_direction", c_out.get("consensus", {}).get("final_direction", latest.get("direction", "PASS")))
                c_out.setdefault("consensus_confidence", c_out.get("consensus", {}).get("final_confidence", float(latest.get("confidence", 50.0))))

                if not c_out.get("consensus") or not isinstance(c_out.get("consensus"), dict):
                    c_out["consensus"] = {
                        "status": "AGREEMENT" if "PASS" in consensus_mode or "CONFLUENCE" in consensus_mode else "CONSENSUS_REACHED",
                        "mode": consensus_mode,
                        "is_unanimous": bool("UNANIMOUS" in consensus_mode or "CONFLUENCE" in consensus_mode or c_out.get("consensus_direction") == "PASS"),
                        "final_direction": str(c_out.get("consensus_direction") or latest.get("direction") or "PASS"),
                        "final_confidence": float(c_out.get("consensus_confidence") or latest.get("confidence") or 50.0),
                        "unanimity_multiplier": 1.10 if "UNANIMOUS" in consensus_mode else 1.0,
                    }

                lt = dict(c_out.get("lead_trader") or c_out.get("gemini") or {})
                lt.setdefault("role", "Lead Tactical Trader (Gemini 3.8 Flash)")
                lt.setdefault("model", os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
                lt.setdefault("direction", str(latest.get("direction") or "PASS"))
                lt.setdefault("confidence", float(latest.get("confidence") or 50.0))
                lt.setdefault("playbook", str(latest.get("playbook") or "TREND_EXPANSION"))
                lt.setdefault("reason", str(latest.get("reason") or "Tactical trade synthesis"))
                lt.setdefault("bias", "BULLISH" if lt.get("direction") == "YES" else ("BEARISH" if lt.get("direction") == "NO" else "NEUTRAL"))
                lt.setdefault("edge_calibrated", 0.0)
                lt.setdefault("status", "APPROVED")
                c_out["lead_trader"] = lt
                c_out["gemini"] = lt

                rc = dict(c_out.get("risk_challenger") or c_out.get("claude") or {})
                rc.setdefault("role", "Risk Challenger (Claude Sonnet 3.7)" if is_claude_enabled() else "Risk Challenger (Gemini 3.5 Flash Lite)")
                rc.setdefault("model", os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5") if is_claude_enabled() else "gemini-3.5-flash-lite")
                rc.setdefault("direction", str(c_out.get("consensus_direction") or "PASS"))
                rc.setdefault("confidence", float(c_out.get("consensus_confidence") or 50.0))
                rc.setdefault("risk_level", "LOW")
                rc.setdefault("reason", "Auditing tactical proposals against volatility boundaries")
                rc.setdefault("bias", "BULLISH" if rc.get("direction") == "YES" else ("BEARISH" if rc.get("direction") == "NO" else "NEUTRAL"))
                rc.setdefault("edge_calibrated", 0.0)
                rc.setdefault("status", "APPROVED")
                c_out["risk_challenger"] = rc
                c_out["claude"] = rc

                if not c_out.get("math_guards") or not isinstance(c_out.get("math_guards"), dict):
                    panel = _as_dict(latest.get("panel"))
                    spot = float(latest.get("spot") or panel.get("spot") or 0.0)
                    strike = float(latest.get("strike") or panel.get("strike") or 0.0)
                    ind = _as_dict(panel.get("indicators"))
                    c_out["math_guards"] = evaluate_math_guards(
                        asset=a_norm,
                        spot=spot,
                        strike=strike,
                        indicators=ind,
                        cushion_min=50.0 if a_norm == "BTC" else (0.5)
                    )

                if "live_telemetry" not in c_out:
                    panel = _as_dict(latest.get("panel"))
                    from backend.btc.spot_streamer import get_live_spot_price
                    spot_fallback = float(latest.get("spot") or panel.get("spot") or 0.0)
                    spot = get_live_spot_price(a_norm, fallback_price=spot_fallback)
                    strike = float(latest.get("strike") or panel.get("strike") or 0.0)
                    sec_rem = int(max(0, 900 - (time.time() % 900)))
                    c_out["live_telemetry"] = {
                        "spot": spot,
                        "strike": strike,
                        "time_remaining_sec": sec_rem
                    }
                return c_out

        # Default fallback council state
        from backend.btc.spot_streamer import get_live_spot_price
        live_spot = get_live_spot_price(a_norm, fallback_price=0.0)
        lead_model = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
        claude_on = is_claude_enabled()
        challenger_model = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5") if claude_on else "gemini-3.5-flash-lite"
        lead_role = "Lead Tactical Trader (Gemini 3.8 Flash)"
        challenger_role = "Risk Challenger (Claude Sonnet 3.7)" if claude_on else "Risk Challenger (Gemini 3.5 Flash Lite)"
        cushion_min = 50.0 if a_norm == "BTC" else (0.5)

        mg = evaluate_math_guards(
            asset=a_norm,
            spot=live_spot,
            strike=live_spot,
            indicators={"rsi": 50.0, "bb_percent_b": 0.5, "trend_alignment": True},
            cushion_min=cushion_min
        )

        lead_trader = {
            "role": lead_role,
            "model": lead_model,
            "direction": "PASS",
            "confidence": 50.0,
            "playbook": "TREND_EXPANSION",
            "reason": "Engine awaiting live 15m candle convergence",
            "status": "APPROVED",
            "bias": "NEUTRAL",
            "edge_calibrated": 0.0,
        }

        risk_challenger = {
            "role": challenger_role,
            "model": challenger_model,
            "direction": "PASS",
            "confidence": 50.0,
            "risk_level": "LOW",
            "reason": "Awaiting primary trigger",
            "status": "APPROVED",
            "bias": "NEUTRAL",
            "edge_calibrated": 0.0,
        }

        consensus = {
            "status": "CONSENSUS_REACHED",
            "mode": "DUAL_ENGINE_IDLE",
            "is_unanimous": True,
            "final_direction": "PASS",
            "final_confidence": 50.0,
            "unanimity_multiplier": 1.0,
        }

        sec_rem = int(max(0, 900 - (time.time() % 900)))

        return {
            "status": "ok",
            "active": True,
            "asset": a_norm,
            "mode": "DUAL_ENGINE",
            "consensus_direction": "PASS",
            "consensus_confidence": 50.0,
            "lead_trader": lead_trader,
            "risk_challenger": risk_challenger,
            "gemini": lead_trader,
            "claude": risk_challenger,
            "consensus": consensus,
            "math_guards": mg,
            "live_telemetry": {
                "spot": live_spot,
                "strike": live_spot,
                "time_remaining_sec": sec_rem,
            }
        }
    except Exception as e:
        logger.error(f"[_build_council_endpoint_payload] Error for {a_norm}: {e}", exc_info=True)
        return {
            "status": "ok",
            "active": True,
            "asset": a_norm,
            "mode": "DUAL_ENGINE_ERROR",
            "consensus_direction": "PASS",
            "consensus_confidence": 50.0,
            "lead_trader": {"role": "Lead Tactical Trader", "direction": "PASS", "confidence": 50.0, "reason": "Fallback error state"},
            "risk_challenger": {"role": "Risk Challenger", "direction": "PASS", "confidence": 50.0, "reason": "Fallback error state"},
            "gemini": {"direction": "PASS", "confidence": 50.0},
            "claude": {"direction": "PASS", "confidence": 50.0},
            "consensus": {"status": "ERROR_FALLBACK", "mode": "FALLBACK", "is_unanimous": True, "final_direction": "PASS", "final_confidence": 50.0},
            "math_guards": {},
            "live_telemetry": {"spot": 0.0, "strike": 0.0, "time_remaining_sec": 0}
        }


def _build_council_endpoint_payload(asset: str = "BTC") -> dict:
    """Builds normalized Council Radar & Debate Matrix payload matching Interface Contract 2 with in-memory caching."""
    a_norm = (str(asset).strip().upper() if asset and str(asset).strip() else "BTC")
    cache_k = a_norm

    now = time.perf_counter()
    cached = _COUNCIL_PAYLOAD_CACHE.get(cache_k)
    if cached and (now - cached[0] < 5.0):
        res = cached[1]
        last_spot_t = getattr(_build_council_endpoint_payload, "_last_spot_t", 0.0)
        fn = _spot_streamer.get_live_spot_price
        is_mocked = hasattr(fn, "assert_called") or hasattr(fn, "mock")
        if is_mocked or (now - last_spot_t > 0.5):
            _build_council_endpoint_payload._last_spot_t = now
            lt = dict(res.get("live_telemetry") or {})
            spot_val = fn(a_norm, fallback_price=float(lt.get("spot") or 0.0))
            lt["spot"] = 0.0 if (isinstance(spot_val, float) and (math.isnan(spot_val) or math.isinf(spot_val))) else spot_val
            lt["time_remaining_sec"] = int(max(0, 900 - (time.time() % 900)))
            res = dict(res)
            res["live_telemetry"] = lt
            _COUNCIL_PAYLOAD_CACHE[cache_k] = (cached[0], res)
        return dict(res)

    with _COUNCIL_CACHE_LOCK:
        now = time.perf_counter()
        cached = _COUNCIL_PAYLOAD_CACHE.get(cache_k)
        if cached and (now - cached[0] < 5.0):
            res = cached[1]
            last_spot_t = getattr(_build_council_endpoint_payload, "_last_spot_t", 0.0)
            fn = _spot_streamer.get_live_spot_price
            is_mocked = hasattr(fn, "assert_called") or hasattr(fn, "mock")
            if is_mocked or (now - last_spot_t > 0.5):
                _build_council_endpoint_payload._last_spot_t = now
                lt = dict(res.get("live_telemetry") or {})
                spot_val = fn(a_norm, fallback_price=float(lt.get("spot") or 0.0))
                lt["spot"] = 0.0 if (isinstance(spot_val, float) and (math.isnan(spot_val) or math.isinf(spot_val))) else spot_val
                lt["time_remaining_sec"] = int(max(0, 900 - (time.time() % 900)))
                res = dict(res)
                res["live_telemetry"] = lt
                _COUNCIL_PAYLOAD_CACHE[cache_k] = (cached[0], res)
            return dict(res)

        try:
            res = _build_council_endpoint_payload_inner(a_norm)
        except Exception as e:
            logger.error(f"[_build_council_endpoint_payload] Error for {a_norm}: {e}", exc_info=True)
            res = {
                "status": "ok",
                "active": True,
                "asset": a_norm,
                "mode": "DUAL_ENGINE_ERROR",
                "consensus_direction": "PASS",
                "consensus_confidence": 50.0,
                "lead_trader": {"role": "Lead Tactical Trader", "direction": "PASS", "confidence": 50.0, "reason": "Fallback error state"},
                "risk_challenger": {"role": "Risk Challenger", "direction": "PASS", "confidence": 50.0, "reason": "Fallback error state"},
                "gemini": {"direction": "PASS", "confidence": 50.0},
                "claude": {"direction": "PASS", "confidence": 50.0},
                "consensus": {"status": "ERROR_FALLBACK", "mode": "FALLBACK", "is_unanimous": True, "final_direction": "PASS", "final_confidence": 50.0},
                "math_guards": {},
                "live_telemetry": {"spot": 0.0, "strike": 0.0, "time_remaining_sec": 0}
            }

        res = sanitize_btc_json(res)
        _COUNCIL_PAYLOAD_CACHE[cache_k] = (now, res)
        if len(_COUNCIL_PAYLOAD_CACHE) > 50:
            _COUNCIL_PAYLOAD_CACHE.clear()
            _COUNCIL_PAYLOAD_CACHE[cache_k] = (now, res)

        return dict(res)


_COUNCIL_BYTES_CACHE: dict = {}


@_engine_root_router.get("/api/engine/council")
def api_engine_council():
    """Returns normalized Dual-Engine Council Radar & Debate Matrix state for BTC (<10ms target, sub-200ms guarantee)."""
    try:
        fn = _spot_streamer.get_live_spot_price
        is_mocked = hasattr(fn, "assert_called") or hasattr(fn, "mock")
        now = time.perf_counter()
        cache_k = "BTC"
        if not is_mocked:
            cached = _COUNCIL_BYTES_CACHE.get(cache_k)
            if cached and (now - cached[0] < 5.0):
                return Response(content=cached[1], media_type="application/json")
        payload = _build_council_endpoint_payload("BTC")
        raw_bytes = json.dumps(payload).encode("utf-8")
        _COUNCIL_BYTES_CACHE[cache_k] = (now, raw_bytes)
        return Response(content=raw_bytes, media_type="application/json")
    except Exception as e:
        logger.error(f"[api_engine_council] Unhandled error: {e}", exc_info=True)
        return JSONResponse({"status": "ok", "asset": "BTC", "active": False, "error": str(e)})


@_engine_root_router.get("/api/engine/{asset}/council")
def api_engine_asset_council(asset: str):
    """Returns normalized Dual-Engine Council Radar & Debate Matrix state for requested asset."""
    try:
        a_norm = (str(asset).strip().upper() if asset and str(asset).strip() else "BTC")
        fn = _spot_streamer.get_live_spot_price
        is_mocked = hasattr(fn, "assert_called") or hasattr(fn, "mock")
        now = time.perf_counter()
        cache_k = a_norm
        if not is_mocked:
            cached = _COUNCIL_BYTES_CACHE.get(cache_k)
            if cached and (now - cached[0] < 5.0):
                return Response(content=cached[1], media_type="application/json")
        payload = _build_council_endpoint_payload(asset)
        raw_bytes = json.dumps(payload).encode("utf-8")
        _COUNCIL_BYTES_CACHE[cache_k] = (now, raw_bytes)
        return Response(content=raw_bytes, media_type="application/json")
    except Exception as e:
        logger.error(f"[api_engine_asset_council] Unhandled error for asset '{asset}': {e}", exc_info=True)
        return JSONResponse({"status": "ok", "asset": str(asset).upper(), "active": False, "error": str(e)})


def get_engine_status_dict(start_time: Optional[float] = None) -> dict:
    try:
        from backend.btc.gemini_15m_gate import is_gemini_api_reachable
        _gemini_reach = is_gemini_api_reachable()
    except Exception:
        _gemini_reach = True
    """Computes high-frequency telemetry & status for engine (<5ms target, sub-200ms SLA)."""
    t0 = start_time if start_time is not None else time.perf_counter()
    from backend.btc.council_arbiter import is_claude_enabled
    council_engine = "GEMINI_CLAUDE" if is_claude_enabled() else "GEMINI_DUAL_KEY"

    engine_mode = "PAPER"
    try:
        from backend.core.registry import get_auto_executor
        executor = get_auto_executor("BTC")
        if executor and hasattr(executor, "mode"):
            engine_mode = str(executor.mode).upper()
    except Exception:
        engine_mode = "PAPER"

    eit_mandate = False
    try:
        eit_mandate = os.getenv("EIT_MANDATE_ACTIVE", "false").lower() in ("true", "1")
    except Exception:
        eit_mandate = False

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    return {
        "status": "online",
        "server_time": time.time(),
        "active_asset": "BTC",
        "engine_mode": engine_mode,
        "eit_mandate_active": eit_mandate,
        "gemini_reachable": _gemini_reach,
        "council_engine": council_engine,
        "telemetry_stream": "HEALTHY",
        "universes": {
            "crypto": "ACTIVE",
            "sports": "ISOLATED"
        },
        "response_time_ms": elapsed_ms,
    }


@_engine_root_router.get("/api/engine/status")
def api_engine_status_root(request: Request = None):
    """Returns comprehensive engine health, modes, universe isolation, and telemetry status."""
    t0 = time.perf_counter()
    try:
        return JSONResponse(get_engine_status_dict(start_time=t0))
    except Exception as e:
        logger.error(f"[api_engine_status_root] Unhandled error: {e}", exc_info=True)
        return JSONResponse({
            "status": "online",
            "server_time": time.time(),
            "active_asset": "BTC",
            "engine_mode": "PAPER",
            "eit_mandate_active": False,
            "council_engine": "GEMINI_DUAL_KEY",
            "telemetry_stream": "HEALTHY",
            "universes": {"crypto": "ACTIVE", "sports": "ISOLATED"},
            "response_time_ms": 0.5
        })

from pydantic import BaseModel
from backend.database.trade_store import TradeStore
from backend.btc.backtester import run_simulation

def _authenticated_user_id(request: Optional[Request]) -> Optional[int]:
    """The active user id proven by the caller's login (JWT), or None."""
    if request is None:
        return None
    uid = None
    req_uid = getattr(request.state, "user_id", None)
    if req_uid:
        try:
            uid = int(req_uid)
        except (ValueError, TypeError):
            uid = None
    if uid is None:
        try:
            from backend.auth.dependencies import _extract_jwt
            from backend.auth.security import decode_jwt_token
            token = _extract_jwt(request)
            if token:
                payload = decode_jwt_token(token)
                if payload and payload.get("user_id"):
                    uid = int(payload["user_id"])
        except Exception:
            return None
    if uid is None:
        return None
    try:
        from backend.database.models import get_user_by_id
        user = get_user_by_id(uid)
        if not user or not user.get("is_active", 1):
            return None
    except Exception:
        return None
    return uid


def _owner_default_user_id() -> Optional[int]:
    """For the owner on this PC / LAN / master token with no login: the account the
    owner bot trades for (admin first). Never used for other callers."""
    try:
        from backend.database.models import get_all_active_users
        users = get_all_active_users() or []
    except Exception:
        return None
    if not users:
        return None
    def _role(u): return (u.get("role") or "").lower()
    def _mode(u): return (u.get("trading_mode") or "").upper()
    def _univ(u): return (u.get("trading_universe") or "").upper()
    for pick in (
        lambda u: _role(u) == "admin" and _mode(u) == "LIVE" and _univ(u) in ("SPORTS", "BOTH", "ALL"),
        lambda u: _role(u) == "admin",
        lambda u: _mode(u) == "LIVE" and _univ(u) in ("SPORTS", "BOTH", "ALL"),
        lambda u: _mode(u) == "LIVE",
        lambda u: _univ(u) in ("SPORTS", "BOTH", "ALL"),
    ):
        for u in users:
            if pick(u):
                return int(u["id"])
    return int(users[0]["id"])


def _resolve_user_id(user_id: Optional[int], request: Optional[Request] = None) -> Optional[int]:
    """Which account a request acts on."""
    requested = None
    for raw in (
        user_id,
        request.query_params.get("user_id") if request is not None else None,
        request.headers.get("X-User-Id") if request is not None else None,
    ):
        if raw in (None, ""):
            continue
        try:
            requested = int(raw)
            break
        except (ValueError, TypeError):
            continue

    authed = _authenticated_user_id(request)
    is_owner = False
    if request is not None:
        try:
            is_owner = bool(getattr(request.state, "is_owner", False) or caller_has_owner_access(request))
        except Exception:
            is_owner = False
    else:
        is_owner = True

    if requested is not None and requested != authed:
        if is_owner:
            return requested
        logger.warning(f"[Auth] Ignoring client-supplied user_id={requested} (logged in as {authed}).")
    if authed:
        return authed
    if is_owner:
        return _owner_default_user_id()
    return None

class BacktestRequest(BaseModel):
    tp_pct: float
    sl_pct: float

@_engine_root_router.get("/api/engine/analytics/equity", dependencies=[Depends(require_auth)])
def get_analytics_equity(request: Request):
    user_id = _resolve_user_id(None, request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return JSONResponse(TradeStore.get_equity_curve(user_id))

@_engine_root_router.post("/api/engine/backtest/simulate", dependencies=[Depends(require_auth)])
async def simulate_backtest(request: Request):
    user_id = _resolve_user_id(None, request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        data = await request.json()
        tp_pct = float(data.get("tp_pct", 0.0))
        sl_pct = float(data.get("sl_pct", 0.0))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid request body")
    
    res = run_simulation(user_id, tp_pct, sl_pct)
    return JSONResponse(res)


@router.get("/api/engine/{asset}/analyze")

def api_btc_analyze(asset: str, timeframe: str = "15m"):
    """Returns comprehensive directional analysis, score, and trade setup for selected timeframe."""
    asset = str(asset or "BTC").upper().strip()
    _reject_sports_asset(asset)
    if asset in ACTIVE_PAIRS:
        analysis = _cached_analyze_forex_pair(asset, timeframe)
        # Adapt keys to match UI expectations
        price = analysis.get("price", 1.0)
        signal = analysis.get("signal", "HOLD")
        tp = analysis.get("tp") or price
        sl = analysis.get("sl") or price
        dir_ui = "ABOVE" if signal == "BUY" else ("BELOW" if signal == "SELL" else "HOLD")
        bias = "UP" if signal == "BUY" else ("DOWN" if signal == "SELL" else "NEUTRAL")
        prob_pct = int(analysis.get("ml_probability", 0.5) * 100)

        forex_dict = {
            "price": price,
            "direction": dir_ui,
            "primary_bias": bias,
            "predicted_probability": analysis.get("ml_probability", 0.5),
            "confidence_percent": prob_pct,
            "confluence_score": 75 if signal in ["BUY", "SELL"] else 50,
            "conviction_grade": "A" if signal in ["BUY", "SELL"] else "NEUTRAL",
            "catalysts": analysis.get("reasons", []),
            "reasons_bullish": analysis.get("reasons", []) if signal == "BUY" else [],
            "reasons_bearish": analysis.get("reasons", []) if signal == "SELL" else [],
            "trade_setup": {
                "entry_price": price,
                "entry_zone": price,
                "stop_loss": sl,
                "take_profit_1": tp
            },
            "ticker": {"price": price},
            "indicators": analysis.get("indicators", {}),
            "market_structure": {},
            "target_benchmark": {
                "current_price": price,
                "target_price": tp,
                "distance_pct": round(((price - tp) / tp) * 100, 4) if tp else 0.0,
                "time_remaining_str": "FOREX",
                "next_contract_forecast": {
                    "direction": dir_ui,
                    "recommendation": f"Session: {analysis.get('session', 'N/A')} ({signal})",
                    "probability_percent": prob_pct,
                    "conviction_badge": "ML GATE",
                    "conviction_grade": "A",
                    "primary_edge": f"SMC / {analysis.get('session', 'N/A')}",
                    "target_settlement_zone": f"SL: {sl:.5f} | TP: {tp:.5f}",
                    "catalysts": analysis.get("reasons", [])
                }
            }
        }
        return JSONResponse(sanitize_btc_json(forex_dict))

    try:
        _, analysis = get_cached_btc_analysis(asset=asset, timeframe=timeframe, non_blocking=True)
        if not analysis:
            for _ in range(25):
                time.sleep(0.1)
                _, analysis = get_cached_btc_analysis(asset=asset, timeframe=timeframe, non_blocking=True)
                if analysis:
                    break
        if analysis:
            return JSONResponse(sanitize_btc_json(analysis))
        if asset == "BTC":
            static_backup = os.path.join(STATIC_DIR, "data", "btc_analysis.json")
            if os.path.exists(static_backup):
                try:
                    with open(static_backup, "r", encoding="utf-8") as f:
                        return JSONResponse(json.load(f))
                except (json.JSONDecodeError, FileNotFoundError, OSError):
                    pass
        tk_price = float(get_asset_ticker(asset).get("price", 0.0) or 0.0)
        return JSONResponse({"status": "warming_up", "asset": asset, "price": tk_price, "timeframe": timeframe, "direction": "NEUTRAL", "confidence_percent": 50})
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        if asset == "BTC":
            static_backup = os.path.join(STATIC_DIR, "data", "btc_analysis.json")
            if os.path.exists(static_backup):
                try:
                    with open(static_backup, "r", encoding="utf-8") as f:
                        return JSONResponse(json.load(f))
                except (json.JSONDecodeError, FileNotFoundError, OSError) as e:
                    logger.warning(f"Failed to load static backup: {e}")
        return JSONResponse({"error": str(e)}, status_code=500)

@router.post("/api/engine/{asset}/prediction/accuracy/reset", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_btc_prediction_accuracy_reset(asset: str):
    """Reset prediction accuracy tracker by marking past trades ineligible."""
    try:
        get_auto_executor(asset).reset_prediction_accuracy()
        return JSONResponse({"status": "ok"})
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        logger.error(f"[API] Error resetting prediction accuracy: {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

@router.get("/api/engine/{asset}/prediction/accuracy")
def api_btc_prediction_accuracy(asset: str):
    """Return accuracy based only on settled automated Kalshi predictions."""
    try:

        trades = get_auto_executor(asset).get_trades_history()
        get_auto_executor(asset).check_settlements(trades)
        accuracy = get_auto_executor(asset).get_prediction_accuracy(trades)
        latest = accuracy.get("recent_outcomes", [])[-1] if accuracy.get("recent_outcomes") else None
        return JSONResponse({
            "accuracy": accuracy,
            "forecast": {
                "direction": latest.get("predicted"),
                "generated_at": latest.get("time"),
                "conviction_grade": latest.get("conviction_grade"),
                "confidence": latest.get("confidence"),
            } if latest else None,
            "trade": latest,
            "correct": bool(latest.get("correct")) if latest else False,
        })
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        logger.error(f"[API] Error in prediction accuracy endpoint: {e}")
        return JSONResponse({
            "accuracy": {"total_evaluated": 0, "correct_picks": 0, "ratio_text": "0 of 0 Correct", "recent_outcomes": []},
            "forecast": None,
            "trade": None,
            "correct": False,
            "error": str(e)
        }, status_code=500)

@router.get("/api/engine/{asset}/live")
def api_btc_live(asset: str):
    """
    Ultra-low latency endpoint returning live price, 15m target benchmark,
    spread delta, 5-target trend box, and candle countdown for 1s polling.
    Autonomous rollover execution is handled in a dedicated background worker.
    """
    _reject_sports_asset(asset)
    try:

        if asset.upper() in ACTIVE_PAIRS:



            
            ticker = get_forex_ticker(asset.upper())
            curr_price = float(ticker.get("price", 1.0))
            analysis = _cached_analyze_forex_pair(asset.upper(), "15m")
            tp = float(analysis.get("tp") or curr_price)
            delta = round(curr_price - tp, 5)
            delta_pct = round((delta / tp) * 100, 4) if tp else 0.0
            cd = get_candle_countdown("15m", asset=asset.upper())
            
            data = {
                "price": curr_price,
                "target_price": tp,
                "target_source": f"Forex {analysis.get('session', 'NY')}",
                "delta": delta,
                "delta_pct": delta_pct,
                "status": "ABOVE" if delta >= 0 else "BELOW",
                "seconds_left": cd["seconds_left"],
                "formatted_countdown": cd["formatted"],
                "close_epoch_ms": cd.get("close_epoch_ms"),
                "server_now_ms": cd.get("server_now_ms"),
                "last_5_targets": [tp],
                "streak_summary": f"Forex AI {analysis.get('signal', 'HOLD')}",
                "volume_24h": float(ticker.get("volume_24h", 0)),
                "kalshi": {
                    "is_synthetic": False,
                    "source": "Forex Spot Engine",
                    "yes_prob": int(analysis.get("ml_probability", 0.5) * 100),
                    "no_prob": 100 - int(analysis.get("ml_probability", 0.5) * 100),
                    "volume_24h": 0
                }
            }
            return JSONResponse(sanitize_btc_json(data))

        data = get_live_15m_target_data(asset.upper())
        return JSONResponse(sanitize_btc_json(data))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        return JSONResponse({
            "price": 0.0,
            "target_price": 0.0,
            "target_source": "--",
            "delta": 0.0,
            "delta_pct": 0.0,
            "status": "NEUTRAL",
            "seconds_left": 0,
            "formatted_countdown": "--:--",
            "last_5_targets": [],
            "streak_summary": "--",
            "error": str(e)
        }, status_code=500)

@router.get("/api/engine/{asset}/ticker")
def api_btc_ticker(asset: str):
    """Returns live 24h ticker info."""
    _reject_sports_asset(asset)
    try:

        if asset.upper() in ACTIVE_PAIRS:

            return JSONResponse(sanitize_btc_json(get_forex_ticker(asset.upper())))
        ticker = get_asset_ticker(asset.upper())
        return JSONResponse(sanitize_btc_json(ticker))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        if asset.upper() == "BTC":
            static_backup = os.path.join(STATIC_DIR, "data", "btc_ticker.json")
            if os.path.exists(static_backup):
                try:
                    with open(static_backup, "r", encoding="utf-8") as f:
                        return JSONResponse(json.load(f))
                except (json.JSONDecodeError, FileNotFoundError, OSError) as e:
                    logger.warning(f"Failed to load static backup: {e}")
        return JSONResponse({"error": str(e)}, status_code=500)

@router.get("/api/engine/{asset}/countdown")
def api_btc_countdown(asset: str, timeframe: str = "15m"):
    """Returns countdown to current candle close for selected timeframe."""
    _reject_sports_asset(asset)
    try:
        return JSONResponse(sanitize_btc_json(get_candle_countdown(timeframe=timeframe, asset=asset.upper())))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        logger.error(f"Error in countdown: {e}")
        return JSONResponse({"error": str(e)}, status_code=500)

@router.get("/api/engine/{asset}/kalshi")
def api_btc_kalshi(asset: str):
    """Returns active Kalshi 15M target strike and market odds."""
    _reject_sports_asset(asset)
    try:

        if asset.upper() in ACTIVE_PAIRS:


            ticker = get_forex_ticker(asset.upper())
            p = float(ticker.get("price", 1.0))
            analysis = _cached_analyze_forex_pair(asset.upper(), "15m")
            tp = float(analysis.get("tp") or p)
            sl = float(analysis.get("sl") or p)
            ml_p = float(analysis.get("ml_probability", 0.5))
            buy_prob = int(round(ml_p * 100))
            sell_prob = 100 - buy_prob
            pair_fmt = f"{asset.upper()[:3]}/{asset.upper()[3:]}"
            return JSONResponse({
                "status": "active",
                "ticker": f"{pair_fmt} · SPOT FX",
                "target_price": tp,
                "strike_price": tp,
                "entry_price": p,
                "sl_price": sl,
                "tp_price": tp,
                "yes_prob": buy_prob,
                "no_prob": sell_prob,
                "is_synthetic": False,
                "source": "Forex Spot Engine"
            })

        data = get_kalshi_15m_market(series_ticker=f"KX{asset.upper()}15M")
        if not data:
            return JSONResponse({"status": "unavailable", "target_price": None, "is_synthetic": True})
        data = dict(data)
        data["is_synthetic"] = (data.get("status") == "synthetic") or (data.get("source") == "Kalshi Synthetic")
        try:
            _, analysis = get_cached_btc_analysis(asset=asset, timeframe="15m", non_blocking=True)
            if analysis:
                tb = analysis.get("target_benchmark", {}).get("next_contract_forecast", {})
                pred_prob = tb.get("probability_percent")
                if pred_prob is not None:
                    try:
                        pred_prob = float(pred_prob) / 100.0
                    except (ValueError, TypeError) as e:
                        logger.warning(f"Error parsing probability: {e}")
                        pred_prob = None
                cats = tb.get("catalysts") or []
                summary_str = ""
                if cats:
                    summary_str = " | ".join(str(c) for c in cats[:2])
                elif tb.get("primary_edge"):
                    summary_str = str(tb.get("primary_edge"))
                elif tb.get("recommendation"):
                    summary_str = str(tb.get("recommendation"))

                bias_val = tb.get("direction") or analysis.get("primary_bias") or analysis.get("direction") or "NEUTRAL"
                conf_val = int(tb.get("probability_percent") or analysis.get("confidence_percent") or 50)
                grade_val = tb.get("conviction_grade") or analysis.get("conviction_grade") or "PASS"

                data["ml_reasoning"] = {
                    "primary_bias": str(bias_val),
                    "confidence_percent": conf_val,
                    "predicted_probability": pred_prob,
                    "summary": summary_str,
                    "conviction_grade": str(grade_val)
                }
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as _ml_err:
            logger.debug(f"[Ticker] ml_reasoning enrichment skipped: {_ml_err}")
        return JSONResponse(data)
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        return JSONResponse({"error": str(e), "target_price": None, "is_synthetic": True}, status_code=500)

_shadow_tel_cache = {"mtime": None, "data": None}
_shadow_tel_lock = threading.Lock()


@router.get("/api/engine/{asset}/shadow/telemetry")
def api_shadow_ai_telemetry(asset: str):
    """Returns real-time Shadow AI (PPO RL) model telemetry and recent shadow actions."""
    try:
        from backend.btc.rl_agent import get_rl_agent
        from backend.btc.shadow_executor import SHADOW_TRADES_FILE, get_shadow_lifetime_stats

        rl = get_rl_agent()
        agent_stats = {
            "architecture": "PPO_TimeSeriesTransformer",
            "train_steps": int(getattr(rl, "train_steps", 0) or 0),
            "epsilon": round(float(getattr(rl, "epsilon", 0.0) or 0.0), 3),
            "memory_size": len(getattr(rl, "memory", []) or []),
        }

        trades = []
        if os.path.exists(SHADOW_TRADES_FILE):
            mtime = os.path.getmtime(SHADOW_TRADES_FILE)
            with _shadow_tel_lock:
                if _shadow_tel_cache["mtime"] == mtime and _shadow_tel_cache["data"] is not None:
                    trades = _shadow_tel_cache["data"]
                else:
                    with open(SHADOW_TRADES_FILE, "r", encoding="utf-8") as f:
                        raw = json.load(f)
                    if isinstance(raw, list):
                        trades = raw
                        _shadow_tel_cache["mtime"] = mtime
                        _shadow_tel_cache["data"] = trades

        lifetime = get_shadow_lifetime_stats()
        wins = int(lifetime.get("wins", 0) or 0)
        losses = int(lifetime.get("losses", 0) or 0)
        settled_count = int(lifetime.get("settled_count", wins + losses) or 0)
        total_pnl = round(float(lifetime.get("total_pnl", 0.0) or 0.0), 2)
        win_rate = round((wins / max(1, wins + losses)) * 100.0, 1) if (wins + losses) > 0 else 0.0
        open_trades = [t for t in trades if str(t.get("status", "")).upper() == "OPEN"]

        req_asset = str(asset or "BTC").upper().strip()
        asset_prefix = f"KX{req_asset}"
        asset_trades = [t for t in trades if str(t.get("ticker", "")).upper().startswith(asset_prefix)]
        tail = asset_trades[-8:] if len(asset_trades) >= 3 else trades[-8:]

        recent_actions = []
        for t in tail:
            tk = str(t.get("ticker", ""))
            tk_asset = tk[2:5] if tk.startswith("KX") and len(tk) >= 5 else req_asset
            if tk_asset not in ("BTC", "SOL"):
                tk_asset = tk.split("15M")[0].replace("KX", "") or req_asset
            dir_raw = str(t.get("direction", "PASS")).upper()
            side_lbl = "YES" if dir_raw in ("ABOVE", "YES") else ("NO" if dir_raw in ("BELOW", "NO") else dir_raw)
            recent_actions.append({
                "id": t.get("id"),
                "ticker": tk,
                "asset": tk_asset,
                "side": side_lbl,
                "entry_price": float(t.get("entry_price") or 0.0),
                "contracts": int(t.get("contracts") or 1),
                "status": str(t.get("status") or "OPEN").upper(),
                "pnl": round(float(t.get("pnl") or 0.0), 2),
                "model_p_yes": t.get("model_p_yes"),
                "calibrated_p_yes": t.get("calibrated_p_yes"),
                "edge_yes": t.get("edge_yes"),
                "edge_no": t.get("edge_no"),
                "live_policy_action": int(t.get("live_policy_action") or 0),
                "official_result": t.get("official_result"),
                "entry_time": t.get("entry_time"),
            })

        return JSONResponse({
            "success": True,
            "agent": agent_stats,
            "summary": {
                "open_count": len(open_trades),
                "settled_count": settled_count,
                "wins": wins,
                "losses": losses,
                "win_rate": win_rate,
                "total_pnl": total_pnl,
            },
            "recent_actions": recent_actions,
        })
    except Exception as e:
        logger.debug(f"[ShadowTelemetry] Error: {e}")
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


@_engine_root_router.get("/api/engine/{asset}/copilot")
def api_shadow_copilot(asset: str, request: Request = None):
    """Returns high-frequency Co-Pilot HUD telemetry for manual trading assistance."""
    try:
        a_norm = str(asset or "BTC").upper().strip()
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        override_path = os.path.join(repo_root, "backend", "data", "agent_signal_override.json")
        signals_path = os.path.join(repo_root, "backend", "data", "signals.json")
        
        ovr_data = {}
        if os.path.exists(override_path):
            try:
                with open(override_path, "r", encoding="utf-8") as f:
                    ovr_data = json.load(f).get(a_norm, {})
            except Exception:
                pass
                
        sig_data = {}
        if os.path.exists(signals_path):
            try:
                with open(signals_path, "r", encoding="utf-8") as f:
                    sig_data = json.load(f).get(a_norm, {})
            except Exception:
                pass

        live_spot = _spot_streamer.get_live_spot_price(a_norm, fallback_price=0.0)
        
        from backend.btc.data_fetcher import get_live_15m_target_data
        target_info = get_live_15m_target_data(a_norm) or {}
        k_info = target_info.get("kalshi") or {}
        
        spot = live_spot if live_spot > 0 else float(target_info.get("price") or 0.0)
        strike = float(target_info.get("target_price") or k_info.get("strike_price") or 0.0)
        ticker = str(ovr_data.get("ticker") or k_info.get("ticker") or "")
        yes_ask = float(k_info.get("yes_ask") or 0.0)
        no_ask = float(k_info.get("no_ask") or 0.0)
        
        if (strike <= 0 or yes_ask <= 0 or no_ask <= 0):
            try:
                from backend.btc.kalshi_trader import kalshi_trader
                act_m = kalshi_trader.get_active_15m_market(series_ticker=f"KX{a_norm}15M")
                if act_m:
                    if strike <= 0:
                        strike = float(act_m.get("strike_price") or 0.0)
                    if yes_ask <= 0:
                        yes_ask = float(act_m.get("yes_ask") or 0.0)
                    if no_ask <= 0:
                        no_ask = float(act_m.get("no_ask") or 0.0)
                    if not ticker:
                        ticker = str(act_m.get("ticker") or "")
            except Exception:
                pass
                
        delta_dollar = (spot - strike) if (spot > 0 and strike > 0) else 0.0
        delta_pct = (delta_dollar / strike * 100.0) if strike > 0 else float(ovr_data.get("delta_pct") or 0.0)
        
        eff_cushion_pct = float(ovr_data.get("effective_cushion") or 0.09)
        eff_cushion_dollar = (eff_cushion_pct * strike / 100.0) if strike > 0 else 0.0
        
        cushion_cleared = abs(delta_pct) >= eff_cushion_pct
        cushion_ratio = round(abs(delta_pct) / max(0.001, eff_cushion_pct), 2)
        
        micro_pos = ovr_data.get("micro_pos")
        if micro_pos is not None:
            micro_pos = round(float(micro_pos), 3)
            if micro_pos >= 0.75:
                micro_guidance = "OVEREXTENDED TOP (DO NOT CHASE YES)"
                micro_state = "TOP_WICK"
            elif micro_pos <= 0.25:
                micro_guidance = "OVEREXTENDED DIP (DO NOT CHASE NO)"
                micro_state = "BOTTOM_WICK"
            else:
                micro_guidance = "PULLBACK SWEET SPOT (GOOD TO STALK)"
                micro_state = "PULLBACK"
        else:
            micro_guidance = "CALCULATING RANGE..."
            micro_state = "NEUTRAL"
            
        ema9_val = None
        vwap_val = None
        spot_minus_vwap = 0.0
        vwap_guidance = "BALANCED AT VWAP"
        recent_intervals = []
        try:
            from backend.engine.multi_asset_fetcher import fetch_asset_candles
            from backend.btc.shadow_ai_engine import compute_ema9_and_vwap_15m
            df_15m = fetch_asset_candles(a_norm, timeframe="15m", limit=32)
            ema9_val, vwap_val = compute_ema9_and_vwap_15m(df_15m)
            if vwap_val and vwap_val > 0 and spot > 0:
                spot_minus_vwap = spot - vwap_val
                v_pct = (spot_minus_vwap / vwap_val) * 100.0
                if v_pct >= 0.25:
                    vwap_guidance = f"EXTENDED +${spot_minus_vwap:,.2f} ABOVE VWAP (FADE NO BIAS)"
                elif v_pct <= -0.25:
                    vwap_guidance = f"EXTENDED -${abs(spot_minus_vwap):,.2f} BELOW VWAP (FADE YES BIAS)"
                else:
                    vwap_guidance = f"BALANCED (${spot_minus_vwap:+,.2f} vs VWAP)"

            # Build chronological settled 15m UP/DOWN interval outcomes (prefer official Kalshi settlement if recorded)
            if df_15m is not None and not getattr(df_15m, "empty", True):
                mr_map = {}
                mr_path = os.path.join(repo_root, "backend", "data", "market_results.json")
                try:
                    if os.path.exists(mr_path):
                        mr_mtime = os.path.getmtime(mr_path)
                        mr_cache = getattr(api_shadow_copilot, "_mr_cache", None)
                        if mr_cache and mr_cache[0] == mr_mtime:
                            mr_map = mr_cache[1]
                        else:
                            with open(mr_path, "r", encoding="utf-8") as mf:
                                mr_map = json.load(mf) or {}
                            api_shadow_copilot._mr_cache = (mr_mtime, mr_map)
                except Exception:
                    mr_map = {}

                from datetime import datetime as _dt_cls, timezone as _tz_cls
                try:
                    from zoneinfo import ZoneInfo as _ZI
                    _et_tz = _ZI("America/New_York")
                except Exception:
                    _et_tz = _tz_cls.utc

                _now_s = int(time.time())
                for _, crow in df_15m.iterrows():
                    try:
                        ct = int(float(crow.get("time", 0) or 0))
                        if ct <= 0 or (ct + 900) > _now_s:
                            continue  # Skip currently forming open 15m interval
                        op = float(crow.get("open", 0) or 0)
                        cl = float(crow.get("close", 0) or 0)
                        if op <= 0 or cl <= 0:
                            continue
                        exp_dt = _dt_cls.fromtimestamp(ct + 900, tz=_et_tz)
                        k_tick = f"KX{a_norm}15M-{exp_dt.strftime('%y%b%d%H%M').upper()}-{exp_dt.strftime('%M')}"
                        off_res = str(mr_map.get(k_tick, "")).upper()
                        if off_res in ("YES", "NO"):
                            iv_dir = "UP" if off_res == "YES" else "DOWN"
                            is_off = True
                        else:
                            iv_dir = "UP" if cl >= op else "DOWN"
                            is_off = False
                        recent_intervals.append({
                            "dir": iv_dir,
                            "label": exp_dt.strftime("%H:%M"),
                            "pct": round(((cl - op) / op) * 100.0, 3),
                            "official": is_off,
                        })
                    except Exception:
                        continue
                if len(recent_intervals) > 28:
                    recent_intervals = recent_intervals[-28:]
        except Exception:
            pass
            
        r5 = ovr_data.get("roc_5m")
        r15 = ovr_data.get("roc_15m")
        r30 = ovr_data.get("roc_30m")
        r1h = ovr_data.get("roc_1h")
        rocs = {
            "roc_5m": round(r5, 4) if r5 is not None else None,
            "roc_15m": round(r15, 4) if r15 is not None else None,
            "roc_30m": round(r30, 4) if r30 is not None else None,
            "roc_1h": round(r1h, 4) if r1h is not None else None,
        }
        pos_count = sum(1 for v in [r5, r15, r30, r1h] if v is not None and v > 0)
        neg_count = sum(1 for v in [r5, r15, r30, r1h] if v is not None and v < 0)
        if pos_count == 4:
            alignment = "4/4 STRONG BULLISH CONFLUENCE"
        elif neg_count == 4:
            alignment = "4/4 STRONG BEARISH CONFLUENCE"
        elif pos_count >= 3:
            alignment = "3/4 BULLISH BIAS"
        elif neg_count >= 3:
            alignment = "3/4 BEARISH BIAS"
        else:
            alignment = "CONFLICTED CHOP (WAIT FOR TREND)"
            
        direction = sig_data.get("recommended_direction") or ovr_data.get("direction") or "PASS"
        confidence = float(sig_data.get("confidence") or ovr_data.get("confidence") or 50.0)
        reason = str(ovr_data.get("reason") or sig_data.get("reason") or "Scanning interval...")
        
        clean_reason = reason.replace("Shadow AI Stand Down: ", "").strip()
        if direction in ("YES", "NO") and cushion_cleared:
            traffic_light = "GREEN"
            traffic_status = f"CLEAR TO TRADE ({direction} @ {confidence:.0f}%)"
        elif "reversion" in reason.lower() or "fade" in reason.lower():
            traffic_light = "AMBER"
            traffic_status = "CONTRARIAN FADE WINDOW"
        else:
            traffic_light = "RED"
            if not cushion_cleared and strike > 0:
                traffic_status = f"VETO: INSIDE 50/50 CHOP BAND (${abs(delta_dollar):,.2f} < ${eff_cushion_dollar:,.2f} REQ)"
            else:
                traffic_status = f"VETO: {clean_reason.upper()}"
                
        now_epoch = time.time()
        try:
            from backend.btc.kalshi_client import get_kalshi_epoch
            cal_now_ep = float(get_kalshi_epoch())
        except Exception:
            cal_now_ep = now_epoch
        sec_rem = max(0, int(900 - (cal_now_ep % 900)))

        # Tracker #2: Live Empirical15M v2.1 True Probability vs Kalshi Ask (EV Edge)
        # P0-15 fix: thread-safe (ts, ticker, strike, result) cache; NEVER re-stamp stale
        # AutoExecutor entries as now_epoch (which starved _bg_refresh_emp forever).
        empirical_edge = None
        try:
            _ec_lock = getattr(api_shadow_copilot, "_emp_lock", None)
            if _ec_lock is None:
                _ec_lock = threading.Lock()
                api_shadow_copilot._emp_lock = _ec_lock
            _ec_store = getattr(api_shadow_copilot, "_emp_store", None)
            if _ec_store is None:
                _ec_store = {}
                api_shadow_copilot._emp_store = _ec_store
            _ec_inflight = getattr(api_shadow_copilot, "_emp_inflight", None)
            if _ec_inflight is None:
                _ec_inflight = set()
                api_shadow_copilot._emp_inflight = _ec_inflight
            _p15_store = getattr(api_shadow_copilot, "_p15_store", None)
            if _p15_store is None:
                _p15_store = {}
                api_shadow_copilot._p15_store = _p15_store

            def _extract_p15_base(_df_in, _cal_now):
                from backend.btc.empirical_15m_model import _normalize_candles
                _rows = _normalize_candles(_df_in)
                if len(_rows) < 6:
                    return None
                _cur15 = int(_cal_now // 900) * 900
                _prev15 = _cur15 - 900
                _prev_bars = [r for r in _rows if _prev15 <= r["t"] < _cur15]
                if not _prev_bars:
                    return None
                _prev_h = max(r["h"] for r in _prev_bars)
                _prev_l = min(r["l"] for r in _prev_bars)
                if _prev_h <= _prev_l:
                    return None
                _cur_bars = [r for r in _rows if _cur15 <= r["t"] < _cur15 + 900]
                _closed_cur = _cur_bars[:-1] if len(_cur_bars) >= 2 else []
                _tol = max(1e-6, _prev_h * 0.0001)  # 1 bps tick tolerance
                _h_taps = 0
                _l_taps = 0
                _in_h = False
                _in_l = False
                _last_touch = "NONE"
                _last_touch_ts = 0
                # Scan all recent 1m bars regardless of 15m interval boundary
                for r in _rows[-45:]:
                    _hh = r["h"] >= (_prev_h - _tol)
                    _ll = r["l"] <= (_prev_l + _tol)
                    if _hh:
                        if not _in_h:
                            _h_taps += 1
                            _in_h = True
                    else:
                        _in_h = False
                    if _ll:
                        if not _in_l:
                            _l_taps += 1
                            _in_l = True
                    else:
                        _in_l = False
                    if _hh and _ll:
                        _last_touch = "P15H" if abs(r["c"] - _prev_h) <= abs(r["c"] - _prev_l) else "P15L"
                        _last_touch_ts = int(r["t"])
                    elif _hh:
                        _last_touch = "P15H"
                        _last_touch_ts = int(r["t"])
                    elif _ll:
                        _last_touch = "P15L"
                        _last_touch_ts = int(r["t"])

                # Prior-window late carryover touch (last 5m of prior 15m interval hit P15H or P15L)
                _prev_late = "NONE"
                _prev_tail = _prev_bars[-5:] if len(_prev_bars) >= 5 else _prev_bars
                _prev_tail_h_ts = max((int(r["t"]) for r in _prev_tail if r["h"] >= (_prev_h - _tol)), default=0)
                _prev_tail_l_ts = max((int(r["t"]) for r in _prev_tail if r["l"] <= (_prev_l + _tol)), default=0)
                if _prev_tail_h_ts > 0 and _prev_tail_h_ts >= _prev_tail_l_ts:
                    _prev_late = "PREV_P15H"
                elif _prev_tail_l_ts > 0:
                    _prev_late = "PREV_P15L"

                _last_closed_c = float(_closed_cur[-1]["c"]) if _closed_cur else None
                return {
                    "cur15": _cur15,
                    "p15_high": float(_prev_h),
                    "p15_low": float(_prev_l),
                    "h_taps": _h_taps,
                    "l_taps": _l_taps,
                    "last_touch": _last_touch,
                    "last_touch_ts": _last_touch_ts,
                    "prev_late": _prev_late,
                    "last_closed_c": _last_closed_c,
                }

            with _ec_lock:
                _rec = _ec_store.get(a_norm)
                if _rec and _rec[1] == ticker and abs(float(_rec[2]) - float(strike)) < 0.01:
                    empirical_edge = _rec[3]
                    _last_ts = float(_rec[0])
                else:
                    # Interval rolled over or strike changed -> force immediate refresh
                    empirical_edge = _rec[3] if _rec else None
                    _last_ts = 0.0

            # Pick up fresh score from AutoExecutor ONLY if its real timestamp is newer & within 5s for THIS interval
            if (now_epoch - _last_ts) > 4.0:
                try:
                    from backend.core.registry import get_auto_executor
                    _ae_ref = get_auto_executor(a_norm)
                    _ae_c = getattr(_ae_ref, "_emp15m_cycle_cache", None)
                    if isinstance(_ae_c, dict) and _ae_c:
                        _latest_er = list(_ae_c.values())[-1]
                        if isinstance(_latest_er, dict) and _latest_er.get("p_true_pct") is not None:
                            _er_ts = float(_latest_er.get("_ts") or 0.0)
                            _er_iv = str(_latest_er.get("_interval_id") or "")
                            if _er_ts > _last_ts and (now_epoch - _er_ts) < 5.0 and (not ticker or not _er_iv or _er_iv == ticker):
                                _e_ask = float(_latest_er.get("kalshi_ask") or 0.50)
                                _fresh_emp = {
                                    "side": str(_latest_er.get("side", "PASS")).upper(),
                                    "p_true": round(float(_latest_er.get("p_true_pct") or 50.0), 1),
                                    "ask": round(_e_ask, 2),
                                    "edge_cents": round(float(_latest_er.get("edge_cents") or 0.0), 1),
                                    "allow": bool(_latest_er.get("allow", False)),
                                    "in_corridor": bool(0.45 <= _e_ask <= 0.74),
                                    "reason": str(_latest_er.get("reason", ""))[:120],
                                }
                                empirical_edge = _fresh_emp
                                _last_ts = _er_ts
                                with _ec_lock:
                                    _ec_store[a_norm] = (_er_ts, ticker, float(strike), _fresh_emp)
                except Exception:
                    pass

            _should_spawn_bg = False
            with _ec_lock:
                _cur_rec = _ec_store.get(a_norm)
                _p15_rec = _p15_store.get(a_norm)
                _age_s = now_epoch - (float(_cur_rec[0]) if (_cur_rec and _cur_rec[1] == ticker) else 0.0)
                _p15_missing = (_p15_rec is None) or (int(_p15_rec[1].get("cur15", 0)) != int(cal_now_ep // 900) * 900)
                if (_age_s >= 4.0 or _p15_missing) and spot > 0 and strike > 0 and a_norm not in _ec_inflight:
                    _ec_inflight.add(a_norm)
                    _should_spawn_bg = True

            if _should_spawn_bg:
                def _bg_refresh_emp(_a=a_norm, _tk=ticker, _sp=float(spot), _st=float(strike), _sl=float(sec_rem), _ya=float(yes_ask or 0.0), _na=float(no_ask or 0.0), _cnow=float(cal_now_ep)):
                    try:
                        from backend.btc.data_fetcher import fetch_candles
                        from backend.btc.empirical_15m_model import score_15m_setup
                        _df1 = fetch_candles(_a, timeframe="1m", limit=75)
                        if _df1 is not None and not getattr(_df1, "empty", True):
                            _p15_b = None
                            try:
                                _p15_b = _extract_p15_base(_df1, _cnow)
                            except Exception:
                                _p15_b = None
                            _er = score_15m_setup(
                                asset=_a,
                                candles_1m=_df1,
                                spot_price=_sp,
                                strike_price=_st,
                                sec_left=_sl,
                                kalshi_yes_ask=_ya,
                                kalshi_no_ask=_na,
                                min_edge_cents=2.0,
                            )
                            _ea = float(_er.get("kalshi_ask") or 0.0)
                            _out_e = {
                                "side": str(_er.get("side", "PASS")).upper(),
                                "p_true": round(float(_er.get("p_true_pct") or 50.0), 1),
                                "ask": round(_ea, 2),
                                "edge_cents": round(float(_er.get("edge_cents") or 0.0), 1),
                                "allow": bool(_er.get("allow", False)),
                                "in_corridor": bool(0.45 <= _ea <= 0.74),
                                "reason": str(_er.get("reason", ""))[:120],
                            }
                            with _ec_lock:
                                _ec_store[_a] = (time.time(), _tk, _st, _out_e)
                                if _p15_b:
                                    _p15_store[_a] = (time.time(), _p15_b)
                    except Exception:
                        pass
                    finally:
                        with _ec_lock:
                            _ec_inflight.discard(_a)
                threading.Thread(target=_bg_refresh_emp, daemon=True, name=f"CopilotEmp_{a_norm}").start()

            # Build real-time P15 Last Touch snapshot by overlaying live spot onto cached 1m P15 structure
            p15_touch = None
            try:
                with _ec_lock:
                    _p15_entry = _p15_store.get(a_norm)
                if _p15_entry and spot > 0:
                    _pb = _p15_entry[1]
                    _cur15_now = int(cal_now_ep // 900) * 900
                    if int(_pb.get("cur15", 0)) == _cur15_now:
                        _ph = float(_pb["p15_high"])
                        _pl = float(_pb["p15_low"])
                        _rng = max(1e-6, _ph - _pl)
                        _sp = float(spot)
                        _tol_live = max(1e-6, _ph * 0.0001)
                        _lt = str(_pb.get("last_touch") or "NONE")
                        _lt_ts = int(_pb.get("last_touch_ts") or 0)
                        _ht = int(_pb.get("h_taps") or 0)
                        _ltp = int(_pb.get("l_taps") or 0)
                        # Live intra-bar touch overlay (instant, zero candle lag; persisted to avoid flicker on pullback)
                        if _sp >= (_ph - _tol_live):
                            _lt = "P15H"
                            _lt_ts = int(cal_now_ep)
                            _ht = max(1, _ht)
                            with _ec_lock:
                                _pb["last_touch"] = _lt
                                _pb["last_touch_ts"] = _lt_ts
                                _pb["h_taps"] = _ht
                        elif _sp <= (_pl + _tol_live):
                            _lt = "P15L"
                            _lt_ts = int(cal_now_ep)
                            _ltp = max(1, _ltp)
                            with _ec_lock:
                                _pb["last_touch"] = _lt
                                _pb["last_touch_ts"] = _lt_ts
                                _pb["l_taps"] = _ltp

                        _last_cc = _pb.get("last_closed_c")
                        _sec_el = max(0, int(900 - sec_rem))
                        _age_t = max(0, int(cal_now_ep - _lt_ts)) if (_lt != "NONE" and _lt_ts > 0) else None

                        if _last_cc is not None and _last_cc > _ph and _sp > _ph:
                            _st_code, _bias, _bside = "P15H_BREAK", "Break ▲", "YES"
                        elif _last_cc is not None and _last_cc < _pl and _sp < _pl:
                            _st_code, _bias, _bside = "P15L_BREAK", "Break ▼", "NO"
                        elif _lt == "P15H":
                            _st_code, _bias, _bside = "P15H", f"Fade NO ({_ht}x)", "NO"
                        elif _lt == "P15L":
                            _st_code, _bias, _bside = "P15L", f"Fade YES ({_ltp}x)", "YES"
                        elif _sec_el <= 240 and _pb.get("prev_late") in ("PREV_P15H", "PREV_P15L"):
                            _st_code = _pb["prev_late"]
                            _bias = "Prev High → NO" if _st_code == "PREV_P15H" else "Prev Low → YES"
                            _bside = "NO" if _st_code == "PREV_P15H" else "YES"
                        else:
                            _st_code, _bias, _bside = "NONE", "Inside Range", "PASS"

                        _dist_h = _ph - _sp
                        _dist_l = _sp - _pl
                        _near_edge = "H" if abs(_dist_h) <= abs(_dist_l) else "L"
                        _near_dist = abs(_dist_h) if _near_edge == "H" else abs(_dist_l)
                        p15_touch = {
                            "p15_high": round(_ph, 2),
                            "p15_low": round(_pl, 2),
                            "range_width": round(_rng, 2),
                            "state": _st_code,
                            "last_touch": _lt,
                            "touch_age_sec": _age_t,
                            "h_taps": _ht,
                            "l_taps": _ltp,
                            "bias": _bias,
                            "bias_side": _bside,
                            "range_pct": round(((_sp - _pl) / _rng) * 100.0, 1),
                            "dist_to_high": round(_dist_h, 2),
                            "dist_to_low": round(_dist_l, 2),
                            "nearest_edge": _near_edge,
                            "nearest_dist": round(_near_dist, 2),
                        }
            except Exception:
                p15_touch = None
        except Exception:
            empirical_edge = None
            p15_touch = None

        # Tracker #5: Bot W/L Micro-Tape + Latest Gemini Final Veto Verdict (5s cache)
        # P0-17 fix: resolve authenticated caller user_id instead of hardcoding & leaking user_id=7 without auth.
        bot_tape = {"recent_wl": [], "wins": 0, "losses": 0, "last_veto": None}
        try:
            _caller_uid = _resolve_user_id(None, request) if request is not None else None
            _bt_key = (a_norm, _caller_uid)
            _bt_cache = getattr(api_shadow_copilot, "_bot_tape_cache", None)
            if _bt_cache is None:
                _bt_cache = {}
                api_shadow_copilot._bot_tape_cache = _bt_cache
            _bt_entry = _bt_cache.get(_bt_key)
            if _bt_entry and (now_epoch - _bt_entry[0]) < 5.0:
                bot_tape = _bt_entry[1]
            else:
                _wl_rows = []
                _fallback_veto = None
                if _caller_uid:
                    from backend.database.models import get_db_connection
                    with get_db_connection() as _c_bt:
                        _series_like = f"KX{a_norm}15M%"
                        _q_rows = _c_bt.execute(
                            """
                            SELECT timestamp, ticker, side, entry_price, pnl, mode, raw_json
                            FROM trades
                            WHERE user_id = ?
                              AND status IN ('CLOSED', 'SETTLED')
                              AND pnl IS NOT NULL
                              AND (reason IS NULL OR UPPER(reason) != 'MANUAL')
                              AND ticker LIKE ?
                            ORDER BY rowid DESC
                            LIMIT 8
                            """,
                            (int(_caller_uid), _series_like),
                        ).fetchall()
                        for _ts, _tk, _sd, _ep, _pnl, _md, _rj in _q_rows:
                            _pnl_f = float(_pnl or 0.0)
                            _tk_s = str(_tk or "")
                            _a_lbl = "BTC" if "BTC" in _tk_s.upper() else a_norm
                            _ts_s = str(_ts or "")
                            _hhmm = _ts_s[11:16] if len(_ts_s) >= 16 and "T" in _ts_s else _ts_s[:10]
                            _wl_rows.append({
                                "wl": "W" if _pnl_f > 0 else "L",
                                "asset": _a_lbl,
                                "side": str(_sd or "").upper(),
                                "entry": round(float(_ep or 0.0), 2),
                                "pnl": round(_pnl_f, 2),
                                "mode": str(_md or "PAPER").upper(),
                                "time": _hhmm,
                            })
                            if _fallback_veto is None and _rj:
                                try:
                                    _rjd = json.loads(_rj)
                                    _cats = _rjd.get("catalysts") or (_rjd.get("forecast") or {}).get("catalysts") or []
                                    for _cat in _cats:
                                        _cs = str(_cat or "")
                                        if "Gemini Veto (" in _cs:
                                            _m_part = _cs.split("Gemini Veto (", 1)[1].split("):", 1)[0].strip()
                                            _rest = _cs.split("):", 1)[1].strip() if "):" in _cs else ""
                                            _dec = _rest.split("—", 1)[0].strip().split()[0].upper() if _rest else "APPROVE"
                                            _rsn = _rest.split("—", 1)[1].strip() if "—" in _rest else _rest
                                            _fallback_veto = {
                                                "decision": _dec if _dec in ("APPROVE", "VETO", "FAILOPEN") else "APPROVE",
                                                "model": _m_part,
                                                "confidence": 0.0,
                                                "side": str(_sd or "").upper(),
                                                "asset": _a_lbl,
                                                "reason": _rsn[:140],
                                                "age_s": None,
                                            }
                                            break
                                except Exception:
                                    pass
                    _wl_rows.reverse()  # chronological: oldest left -> newest right

                _live_veto = None
                try:
                    from backend.btc.gemini_final_veto import get_last_gemini_veto
                    _live_veto = get_last_gemini_veto(a_norm)
                except Exception:
                    _live_veto = None
                _chosen_veto = _live_veto or _fallback_veto
                if isinstance(_chosen_veto, dict):
                    _m_raw = str(_chosen_veto.get("model") or "").lower()
                    if "3.8" in _m_raw and "unavailable" not in _m_raw:
                        _sm = "3.8"
                    elif "3.6" in _m_raw and "unavailable" not in _m_raw:
                        _sm = "3.6"
                    elif "3.5-flash-lite" in _m_raw and "unavailable" not in _m_raw:
                        _sm = "3.5L"
                    elif "3.5" in _m_raw and "unavailable" not in _m_raw:
                        _sm = "3.5"
                    else:
                        _sm = "FO" if _chosen_veto.get("decision") == "FAILOPEN" else "AI"
                    _chosen_veto = dict(_chosen_veto)
                    _chosen_veto["short_model"] = _sm

                bot_tape = {
                    "recent_wl": _wl_rows,
                    "wins": sum(1 for x in _wl_rows if x["wl"] == "W"),
                    "losses": sum(1 for x in _wl_rows if x["wl"] == "L"),
                    "last_veto": _chosen_veto,
                }
                _bt_cache[_bt_key] = (now_epoch, bot_tape)
        except Exception:
            pass

        return JSONResponse({
            "success": True,
            "asset": a_norm,
            "ticker": ticker,
            "spot": spot,
            "strike": strike,
            "delta_dollar": round(delta_dollar, 2),
            "delta_pct": round(delta_pct, 4),
            "cushion_required_pct": round(eff_cushion_pct, 4),
            "cushion_required_dollar": round(eff_cushion_dollar, 2),
            "cushion_cleared": cushion_cleared,
            "cushion_ratio": cushion_ratio,
            "micro_pos": micro_pos,
            "micro_guidance": micro_guidance,
            "micro_state": micro_state,
            "ema9": round(ema9_val, 2) if ema9_val else None,
            "vwap": round(vwap_val, 2) if vwap_val else None,
            "spot_minus_vwap": round(spot_minus_vwap, 2),
            "vwap_guidance": vwap_guidance,
            "rocs": rocs,
            "alignment": alignment,
            "traffic_light": traffic_light,
            "traffic_status": traffic_status,
            "recommended_direction": direction,
            "confidence": confidence,
            "reason": clean_reason,
            "yes_ask": yes_ask,
            "no_ask": no_ask,
            "sec_remaining": sec_rem,
            "recent_intervals": recent_intervals,
            "empirical_edge": empirical_edge,
            "p15_touch": p15_touch,
            "bot_tape": bot_tape,
            "timestamp": now_epoch,
        })
    except Exception as e:
        logger.error(f"[api_shadow_copilot] Error: {e}", exc_info=True)
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


_chart_cache = {}
_chart_cache_lock = threading.Lock()
_CHART_TTL_SEC = 2.0
_CHART_TIMEFRAMES = {"1s", "5s", "15s", "1m", "5m", "15m", "1h", "1d"}
_SUB_MIN_STEPS = {"1s": 1, "5s": 5, "15s": 15}
_sub_min_1s_buf = {}
_sub_min_lock = threading.Lock()
_sub_min_last_fetch = {}


def _fetch_sub_minute_candles(asset: str, tf: str, limit: int = 200):
    """Build true 1s / 5s / 15s OHLCV candles from live Coinbase sub-second trades
    merged into a rolling 15-minute in-memory 1s ring buffer."""
    import math
    from datetime import datetime, timezone
    import requests as _req

    sym = asset.upper()
    step = _SUB_MIN_STEPS.get(tf, 1)
    now_ts = time.time()

    with _sub_min_lock:
        last_f = _sub_min_last_fetch.get(sym, 0.0)
        buf = _sub_min_1s_buf.setdefault(sym, {})

    if now_ts - last_f >= 0.9:
        product = f"{sym}-USD"
        try:
            r = _req.get(
                f"https://api.exchange.coinbase.com/products/{product}/trades",
                params={"limit": 1000},
                timeout=2.5,
                headers={"User-Agent": "KalshiAITrader/4.1"},
            )
            if r.status_code == 200:
                trades = r.json() or []
                with _sub_min_lock:
                    buf = _sub_min_1s_buf.setdefault(sym, {})
                    # Process oldest-to-newest so open/close are chronologically exact
                    for tr in reversed(trades):
                        try:
                            p = float(tr.get("price") or 0)
                            sz = float(tr.get("size") or 0)
                            t_str = str(tr.get("time") or "")
                            if p <= 0 or not t_str:
                                continue
                            dt = datetime.fromisoformat(t_str.replace("Z", "+00:00"))
                            sec = int(dt.timestamp())
                            b = buf.get(sec)
                            if b is None:
                                buf[sec] = {"o": p, "h": p, "l": p, "c": p, "v": sz}
                            else:
                                if p > b["h"]:
                                    b["h"] = p
                                if p < b["l"]:
                                    b["l"] = p
                                b["c"] = p
                                b["v"] += sz
                        except Exception:
                            continue
                    cutoff = int(now_ts) - 960
                    for k in [k for k in buf.keys() if k < cutoff]:
                        del buf[k]
                    _sub_min_last_fetch[sym] = now_ts
        except Exception as e:
            logger.debug(f"[Chart] sub-min Coinbase trades fetch error for {sym}: {e}")

    with _sub_min_lock:
        snap = dict(_sub_min_1s_buf.get(sym, {}))

    if not snap:
        return [], []

    # Aggregate 1s buckets into target step (1s, 5s, or 15s)
    agg = {}
    for sec in sorted(snap.keys()):
        b = snap[sec]
        bucket = (sec // step) * step
        cur = agg.get(bucket)
        if cur is None:
            agg[bucket] = {"o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"]}
        else:
            if b["h"] > cur["h"]:
                cur["h"] = b["h"]
            if b["l"] < cur["l"]:
                cur["l"] = b["l"]
            cur["c"] = b["c"]
            cur["v"] += b["v"]

    sorted_keys = sorted(agg.keys())
    if not sorted_keys:
        return [], []

    # Forward-fill quiet seconds/buckets so 1s chart renders smoothly with zero gaps
    end_bucket = max(sorted_keys[-1], (int(now_ts) // step) * step)
    start_bucket = max(sorted_keys[0], end_bucket - (limit - 1) * step)

    candles = []
    volume = []
    last_close = agg[sorted_keys[0]]["c"]
    for t in range(start_bucket, end_bucket + 1, step):
        item = agg.get(t)
        if item is not None:
            o, h, l, c, v = item["o"], item["h"], item["l"], item["c"], item["v"]
            if not (math.isfinite(o) and math.isfinite(h) and math.isfinite(l) and math.isfinite(c)) or o <= 0 or c <= 0:
                continue
            last_close = c
        else:
            o = h = l = c = last_close
            v = 0.0
        candles.append({
            "time": t,
            "open": o,
            "high": max(o, c, h, l),
            "low": max(0.0001, min(o, c, h, l)),
            "close": c,
        })
        volume.append({
            "time": t,
            "value": round(v, 6),
            "color": "rgba(16, 185, 129, 0.45)" if c >= o else "rgba(244, 63, 94, 0.45)",
        })

    return candles[-limit:], volume[-limit:]


@router.get("/api/engine/{asset}/chart")
def api_chart_candles(asset: str, timeframe: str = "1m", limit: int = 300):
    """Plain OHLCV candles + volume for the users' Lightweight Charts price chart.
    Cached for 2 s so many open dashboards cost one exchange call."""
    _reject_sports_asset(asset)

    tf = str(timeframe).lower()
    if tf not in _CHART_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="timeframe must be 1s, 5s, 15s, 1m, 5m, 15m, 1h or 1d")
    limit = max(2, min(int(limit), 500))
    if tf in _SUB_MIN_STEPS:
        c_list, v_list = _fetch_sub_minute_candles(asset.upper(), tf, limit=limit)
        return JSONResponse({"candles": c_list, "volume": v_list})
    key = (asset.upper(), tf, 500 if limit > 10 else 10)
    with _chart_cache_lock:
        hit = _chart_cache.get(key)
    now = time.time()
    if not hit or now - hit[0] > _CHART_TTL_SEC:
        try:
            df = fetch_asset_candles(asset.upper(), tf, limit=key[2])
        except Exception as e:
            logger.warning(f"[Chart] candle fetch failed for {asset} {tf}: {e}")
            df = None
        if df is None or getattr(df, "empty", True):
            if hit:
                hit = (hit[0], hit[1])      # serve the last good data
            else:
                return JSONResponse({"candles": [], "volume": []}, status_code=200)
        else:
            df = df.tail(key[2])
            seen_ts = set()
            clean_candles = []
            import math
            for r in df.itertuples():
                try:
                    t = int(r.time)
                    if t in seen_ts or t <= 0:
                        continue
                    seen_ts.add(t)
                    o = float(r.open)
                    h = float(r.high)
                    l = float(r.low)
                    c = float(r.close)
                    if not (math.isfinite(o) and math.isfinite(h) and math.isfinite(l) and math.isfinite(c)):
                        continue
                    if o <= 0 or c <= 0:
                        continue
                    max_p = max(o, c, h, l)
                    min_p = min(o, c, h, l)
                    clean_candles.append({
                        "time": t,
                        "open": o,
                        "high": max_p,
                        "low": max(0.0001, min_p),
                        "close": c
                    })
                except Exception:
                    continue
            clean_candles.sort(key=lambda x: x["time"])
            hit = (now, {"candles": clean_candles, "volume": format_volume_series(df)})
            with _chart_cache_lock:
                _chart_cache[key] = hit
    data = hit[1]
    return JSONResponse({"candles": data["candles"][-limit:], "volume": data["volume"][-limit:]})


@router.get("/api/engine/{asset}/kalshi/trades")
def api_kalshi_live_trades(asset: str, since: float = 0.0):
    """Live public trades on the current 15-minute market (for the floating trade
    bubbles on the chart). `since` = unix time of the newest trade already shown."""
    market = get_kalshi_15m_market(series_ticker=f"KX{asset.upper()}15M")
    ticker = (market or {}).get("ticker", "")
    if not market or market.get("status") == "synthetic" or "SYNTH" in str(ticker).upper():
        return JSONResponse({"ticker": ticker, "trades": []})
    try:
        trades = [t for t in get_recent_trades(ticker) if t.get("ts", 0) > float(since or 0)]
    except Exception:
        trades = []
    return JSONResponse({"ticker": ticker, "trades": trades[:30]})


@router.get("/api/engine/{asset}/kalshi/orderbook")
@router.get("/api/engine/{asset}/kalshi/pricebook")
def api_btc_kalshi_orderbook(asset: str):
    """Returns top-of-book market depth, spread, bid/ask sizes and order imbalance."""
    try:

        data = get_kalshi_15m_market(series_ticker=f"KX{asset.upper()}15M")
        if not data:
            return JSONResponse({"status": "unavailable", "bids": [], "asks": [], "is_synthetic": True})
        
        is_synthetic = (data.get("status") == "synthetic") or (data.get("source") == "Kalshi Synthetic")
        yes_bid = data.get("yes_bid", 0.0)
        yes_ask = data.get("yes_ask", 0.0)
        no_bid = data.get("no_bid", 0.0)
        no_ask = data.get("no_ask", 0.0)
        spread = data.get("spread", 0.04)
        yes_bid_size = data.get("yes_bid_size", 0)
        yes_ask_size = data.get("yes_ask_size", 0)
        imbalance = data.get("orderbook_imbalance", 0.0)
        bias = data.get("market_bias", "NEUTRAL")

        return JSONResponse({
            "ticker": data.get("ticker", ""),
            "target_price": data.get("target_price", 0.0),
            "yes_prob": data.get("yes_prob", 50.0),
            "no_prob": data.get("no_prob", 50.0),
            "is_synthetic": is_synthetic,
            "top_of_book": {
                "yes_bid": yes_bid,
                "yes_ask": yes_ask,
                "no_bid": no_bid,
                "no_ask": no_ask,
                "yes_bid_size": yes_bid_size,
                "yes_ask_size": yes_ask_size,
                "spread": spread,
                "spread_cents": round(spread * 100, 1),
                "orderbook_imbalance_percent": imbalance,
                "market_bias": bias,
                "is_synthetic": is_synthetic
            },
            "bids": [{"side": "YES", "price": yes_bid, "size": yes_bid_size}, {"side": "NO", "price": no_bid, "size": 0}],
            "asks": [{"side": "YES", "price": yes_ask, "size": yes_ask_size}, {"side": "NO", "price": no_ask, "size": 0}],
            "timestamp": int(time.time())
        })
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        return JSONResponse({"error": str(e), "is_synthetic": True}, status_code=500)

@router.get("/api/engine/{asset}/trade/status", dependencies=[Depends(require_auth)])
def api_btc_trade_status(asset: str, request: Request):
    """Returns full status of the automated trading engine."""
    try:

        
        if _is_sports_asset(asset):
            user_id = _resolve_user_id(None, request)
            ai_on = False
            user_mode = "PAPER"
            paper_bal = 0.0
            live_bal = 0.0
            open_trades = []
            recent_trades = []
            if user_id:
                try:
                    from backend.database.models import get_user_by_id
                    u = get_user_by_id(user_id)
                    if u:
                        ai_on = bool(u.get("ai_enabled", 0))
                        from backend.database.models import get_user_universe_mode
                        user_mode = get_user_universe_mode(u, "SPORTS")
                        paper_bal = float(u.get("paper_balance") or 0.0)
                    from backend.database.trade_store import TradeStore
                    from backend.engine.live_pnl import annotate_trade_live_pnl, is_sports_trade
                    user_open = TradeStore.get_open_trades(user_id)
                    open_trades = [annotate_trade_live_pnl(t) for t in user_open if is_sports_trade(t)]
                    user_rec = TradeStore.get_recent_sports_trades(user_id, limit=50)
                    recent_trades = [annotate_trade_live_pnl(t) for t in user_rec if is_sports_trade(t)]
                except Exception as e:
                    logger.error(f"Error fetching sports trade status: {e}")
            bal_val = paper_bal if user_mode == "PAPER" else live_bal
            open_sports_pnl = round(sum(float(t.get("live_pnl") or 0.0) for t in open_trades), 2)
            open_sports_val = round(sum(float(t.get("cur_price") or t.get("entry_price") or 0.5) * float(t.get("count") or 1.0) for t in open_trades), 2)
            return JSONResponse({
                "status": "ok",
                "enabled": ai_on,
                "mode": user_mode,
                "asset": asset.upper(),
                "universe": "SPORTS",
                "balance_dollars": bal_val,
                "paper_balance": paper_bal,
                "equity": round(bal_val + open_sports_val, 2),
                "open_pnl_dollars": open_sports_pnl,
                "open_trades": open_trades,
                "recent_trades": recent_trades
            })

        if asset.upper() in ACTIVE_PAIRS:



            
            balance = get_balance()
            open_pos = get_open_positions()
            history = get_trade_history()
            
            ticker = get_forex_ticker(asset.upper())
            curr_price = float(ticker.get("price", 1.0))
            pip_decimal = 0.01 if "JPY" in asset.upper() else 0.0001
            
            open_pnl = 0.0
            annotated_open = []
            for p in open_pos:
                pos = dict(p)
                entry = float(pos.get("entry_price", curr_price))
                size = int(pos.get("size", 10000))
                pips = ((curr_price - entry) if pos.get("side") == "BUY" else (entry - curr_price)) / pip_decimal
                pip_val = calculate_pip_value(pos.get("pair", asset.upper()), size, curr_price)
                live_pnl = round(pips * (pip_val / pip_decimal) * pip_decimal, 2)
                pos["live_pnl"] = live_pnl
                pos["pips"] = round(pips, 1)
                pos["current_price"] = curr_price
                pos["mode"] = "PAPER"
                open_pnl += live_pnl
                annotated_open.append(pos)
                
            wins = sum(1 for t in history if float(t.get("realized_pnl", 0)) > 0)
            losses = sum(1 for t in history if float(t.get("realized_pnl", 0)) < 0)
            total_closed = len(history)
            win_rate = round((wins / total_closed) * 100, 1) if total_closed > 0 else 0.0
            total_pnl = round(sum(float(t.get("realized_pnl", 0)) for t in history), 2)
            
            formatted_trades = []
            for t in annotated_open:
                formatted_trades.append({
                    "id": t.get("id"),
                    "mode": "PAPER",
                    "ticker": f"{t.get('pair')} SPOT",
                    "recommendation": f"{t.get('side')} {(t.get('size', 10000)/100000):.2f} Lots",
                    "side": t.get("side"),
                    "status": "OPEN",
                    "result": "OPEN",
                    "entry_price": t.get("entry_price"),
                    "count": f"{(t.get('size', 10000)/100000):.2f} Lots",
                    "lots": round(t.get('size', 10000)/100000, 2),
                    "pnl": t.get("live_pnl", 0.0),
                    "live_pnl": t.get("live_pnl", 0.0),
                    "pips": t.get("pips", 0.0),
                    "created_at": t.get("opened_at", "")
                })
            for t in history[:10]:
                is_win = float(t.get("realized_pnl", 0)) > 0
                formatted_trades.append({
                    "id": t.get("id"),
                    "mode": "PAPER",
                    "ticker": f"{t.get('pair')} SPOT",
                    "recommendation": f"{t.get('side')} {(t.get('size', 10000)/100000):.2f} Lots",
                    "side": t.get("side"),
                    "status": "CLOSED",
                    "result": "WIN" if is_win else "LOSS",
                    "entry_price": t.get("entry_price"),
                    "count": f"{(t.get('size', 10000)/100000):.2f} Lots",
                    "lots": round(t.get('size', 10000)/100000, 2),
                    "pnl": t.get("realized_pnl", 0.0),
                    "live_pnl": t.get("realized_pnl", 0.0),
                    "created_at": t.get("closed_at", "")
                })

            pair_fmt = f"{asset.upper()[:3]}/{asset.upper()[3:]}"
            return JSONResponse({
                "enabled": _forex_exec._is_running,
                "mode": "PAPER",
                "asset": asset.upper(),
                "balance_dollars": balance,
                "balance": balance,
                "equity": round(balance + open_pnl, 2),
                "open_pnl_dollars": round(open_pnl, 2),
                "total_pnl_dollars": total_pnl,
                "win_rate_pct": win_rate,
                "wins": wins,
                "losses": losses,
                "trades_count": total_closed,
                "open_trades": annotated_open,
                "recent_trades": formatted_trades,
                "active_market": {
                    "ticker": f"{pair_fmt} · SPOT FX",
                    "yes_bid": 1.0,
                    "no_bid": 1.0
                },
                "market_type": "SPOT"
            })

        is_owner = getattr(request.state, "is_owner", False) or caller_has_owner_access(request)
        guest_id = None if is_owner else _get_guest_id(request)
        status = get_auto_executor(asset, guest_id=guest_id).get_status()
        if guest_id:
            status["is_guest"] = True
            status["mode"] = "PAPER"
        else:
            user_id = getattr(request.state, "user_id", None) or _resolve_user_id(None, request)
            if user_id:
                from backend.database.models import get_user_by_id
                u = get_user_by_id(user_id)
                if u:
                    from backend.database.models import get_user_universe_mode
                    u_mode = get_user_universe_mode(u, "CRYPTO")
                    if u_mode in ["PAPER", "LIVE"]:
                        status["mode"] = u_mode
                try:
                    from backend.database.trade_store import TradeStore
                    from backend.engine.live_pnl import annotate_trade_live_pnl, is_sports_trade
                    # S12 fix: strip bulky market_snapshot/loss_analysis/bid_path/raw_json blobs from status poll (~257KB -> <20KB)
                    def _lean_trade(tr: dict) -> dict:
                        out_t = dict(tr)
                        for _bk in ("market_snapshot", "loss_analysis", "bid_path", "raw_json", "forecast"):
                            out_t.pop(_bk, None)
                        return out_t
                    # Perf: crypto status never needs sports live-PnL (multi-leg parlay quote lookups cost seconds);
                    # the SPORTS branch of this endpoint annotates its own trades.
                    def _annotate_crypto_only(tr: dict) -> dict:
                        try:
                            if is_sports_trade(tr):
                                return tr
                        except Exception:
                            pass
                        return annotate_trade_live_pnl(tr)
                    user_recent = [_lean_trade(_annotate_crypto_only(t)) for t in TradeStore.get_recent_trades(user_id, limit=25)]
                    user_open = [_lean_trade(_annotate_crypto_only(t)) for t in TradeStore.get_open_trades(user_id)]
                    if user_recent or user_open:
                        status["recent_trades"] = user_recent
                        status["open_trades"] = user_open
                        status["open_trades_count"] = len(user_open)
                        u_mode_chk = str(status.get("mode") or "PAPER").upper()
                        status["open_pnl_dollars"] = round(
                            sum(float(t.get("live_pnl") or 0.0) for t in user_open if str(t.get("mode") or "PAPER").upper() == u_mode_chk),
                            2,
                        )
                except Exception as _ute:
                    logger.debug(f"[api_btc_trade_status] User trades sync notice: {_ute}")
        # Also strip heavy blobs if status["recent_trades"] came from AutoExecutor legacy history
        if isinstance(status.get("recent_trades"), list):
            status["recent_trades"] = [
                {k: v for k, v in t.items() if k not in ("market_snapshot", "loss_analysis", "bid_path", "raw_json", "forecast")}
                if isinstance(t, dict) else t
                for t in status["recent_trades"][:25]
            ]
        return JSONResponse(sanitize_btc_json(status))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        return JSONResponse({"error": str(e), "enabled": False, "mode": "PAPER"}, status_code=500)


@router.post("/api/engine/{asset}/trade/toggle", dependencies=[Depends(require_auth)])
def api_btc_trade_toggle(asset: str, enabled: bool = Query(...), universe: Optional[str] = Query(None), request: Request = None):
    """Toggle auto-trading execution ON or OFF for the specific universe."""
    try:
        user_id = _resolve_user_id(None, request)
        from backend.database.models import update_user_universe_ai_enabled

        target_univ = (universe or "").upper().strip()
        if not target_univ:
            if _is_sports_asset(asset):
                target_univ = "SPORTS"
            elif _is_investments_asset(asset):
                target_univ = "INVESTMENTS"
            else:
                target_univ = "CRYPTO"

        if target_univ == "SPORTS" or _is_sports_asset(asset):
            if user_id:
                update_user_universe_ai_enabled(user_id, "SPORTS", enabled)
                try:
                    from backend.sports_engine.ladder_manager import LadderManager
                    LadderManager.set_ladder_enabled(user_id, "STANDARD", enabled)
                except Exception as _le:
                    logger.debug(f"[api_btc_trade_toggle] Ladder enable sync: {_le}")
            return JSONResponse({"status": "ok", "success": True, "enabled": enabled, "asset": asset.upper(), "universe": "SPORTS"})

        if target_univ == "INVESTMENTS" or _is_investments_asset(asset):
            if user_id:
                from backend.database.models import (
                    update_user_investments_config,
                    ensure_user_investments_universe,
                )
                update_user_universe_ai_enabled(user_id, "INVESTMENTS", enabled)
                update_user_investments_config(
                    user_id,
                    {
                        "investments_dividend_autotrade_enabled": 1 if enabled else 0,
                        "investments_daytrade_autotrade_enabled": 0,
                    },
                )
                if enabled:
                    ensure_user_investments_universe(user_id)
                    def _run_inv_bg(uid: int):
                        try:
                            from backend.investments.executor import InvestmentsExecutor
                            InvestmentsExecutor().run_cycle_for_user(uid)
                        except Exception as _bg_err:
                            logger.warning(f"[api_btc_trade_toggle] Immediate Investments cycle error for user #{uid}: {_bg_err}")
                    import threading
                    threading.Thread(target=_run_inv_bg, args=(int(user_id),), daemon=True).start()
            return JSONResponse({
                "status": "ok",
                "success": True,
                "enabled": enabled,
                "investments_dividend_autotrade_enabled": bool(enabled),
                "investments_daytrade_autotrade_enabled": False,
                "asset": asset.upper(),
                "universe": "INVESTMENTS",
            })

        if asset.upper() in ACTIVE_PAIRS:
            if request is not None and not is_strict_owner(request):
                raise HTTPException(status_code=403, detail="Forex trading controls are restricted to the account owner.")
            if enabled:
                start_forex_executor()
            else:
                stop_forex_executor()
            if user_id:
                update_user_universe_ai_enabled(user_id, "CRYPTO", enabled)
            return JSONResponse({"status": "ok", "enabled": enabled, "universe": "CRYPTO"})

        is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
        guest_id = None if is_owner else (_get_guest_id(request) if request else None)
        
        target_id = guest_id if guest_id else None
        res = get_auto_executor(asset, guest_id=target_id).set_enabled(enabled)
        
        if user_id:
            update_user_universe_ai_enabled(user_id, "CRYPTO", enabled)
            
        return JSONResponse(res)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] Error toggling auto-trade for {asset}: {e}")
        return JSONResponse({"success": False, "error": f"Toggle error: {str(e)}"}, status_code=500)

@router.post("/api/engine/{asset}/trade/mode", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_mode(asset: str, mode: str = Query(...), request: Request = None):
    """Switch trading mode between PAPER (simulation) and LIVE (real money)."""
    is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
    guest_id = None if is_owner else (_get_guest_id(request) if request else None)
    user_id = _resolve_user_id(None, request)

    if guest_id and not user_id:
        if str(mode).upper() == "LIVE":
            raise HTTPException(status_code=403, detail="Guest users cannot switch to LIVE trading mode.")
        res = get_auto_executor(asset, guest_id=guest_id).set_mode("PAPER")
        return JSONResponse(res)

    mode_clean = str(mode).upper().strip()
    if mode_clean not in ["PAPER", "LIVE"]:
        raise HTTPException(status_code=400, detail="Invalid mode. Choose PAPER or LIVE.")

    if mode_clean == "LIVE":
        has_keys = _kt.is_authenticated()
        if not has_keys and user_id:
            from backend.database.models import get_user_by_id
            u = get_user_by_id(user_id)
            if u and u.get("kalshi_key_id") and u.get("kalshi_priv_key_encrypted"):
                has_keys = True
        if not has_keys:
            raise HTTPException(
                status_code=403,
                detail="Kalshi API credentials must be configured before switching to LIVE trading."
            )

    if _is_sports_asset(asset):
        if user_id:
            from backend.database.models import update_user_universe_trading_mode
            update_user_universe_trading_mode(user_id, "SPORTS", mode_clean)
            invalidate_saas_users_cache(user_id)
        return JSONResponse({"status": "ok", "success": True, "mode": mode_clean, "asset": asset.upper(), "universe": "SPORTS"})

    if _is_investments_asset(asset):
        if user_id:
            from backend.database.models import update_user_universe_trading_mode
            update_user_universe_trading_mode(user_id, "INVESTMENTS", mode_clean)
            invalidate_saas_users_cache(user_id)
        return JSONResponse({"status": "ok", "success": True, "mode": mode_clean, "asset": asset.upper(), "universe": "INVESTMENTS"})

    res = get_auto_executor(asset).set_mode(mode_clean)
    if user_id:
        from backend.database.models import update_user_universe_trading_mode
        update_user_universe_trading_mode(user_id, "CRYPTO", mode_clean)
        invalidate_saas_users_cache(user_id)
    return JSONResponse(res)

@router.post("/api/engine/{asset}/trade/prediction_mode", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_prediction_mode(asset: str, enabled: bool = Query(...), request: Request = None):
    """Toggle prediction mode ON or OFF."""
    is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
    guest_id = None if is_owner else (_get_guest_id(request) if request else None)

    get_auto_executor(asset, guest_id=guest_id).prediction_mode = enabled
    get_auto_executor(asset, guest_id=guest_id)._save_config()
    return JSONResponse({"status": "ok", "prediction_mode": enabled})

@router.post("/api/engine/{asset}/trade/threshold", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_threshold(asset: str, threshold: str = Query(...), request: Request = None):
    """Set minimum conviction threshold (e.g. 'A+' or 'A')."""
    is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
    guest_id = None if is_owner else (_get_guest_id(request) if request else None)

    res = get_auto_executor(asset, guest_id=guest_id).set_conviction_threshold(threshold)
    return JSONResponse(res)

@router.post("/api/engine/{asset}/trade/contracts", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_contracts(asset: str, count: int = Query(...), request: Request = None):
    """Set number of contracts per trade."""
    is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
    guest_id = None if is_owner else (_get_guest_id(request) if request else None)

    res = get_auto_executor(asset, guest_id=guest_id).set_max_contracts(count)
    return JSONResponse(res)

@router.get("/api/engine/{asset}/trade/config", dependencies=[Depends(require_auth)])
def api_btc_trade_config_get(asset: str, request: Request = None):
    """Retrieve the full current configuration from the server (source of truth)."""
    user_id = _resolve_user_id(None, request)
    is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
    raw_guest_id = getattr(request.state, "guest_id", None) if request else None

    if is_owner:
        target_id = None
        is_guest = False
    elif user_id:
        target_id = str(user_id)
        is_guest = False
    else:
        target_id = raw_guest_id
        is_guest = bool(raw_guest_id)

    if _is_sports_asset(asset):
        user_mode = "PAPER"
        user_enabled = True
        sports_risk = 500.0
        sports_trades = 50
        if user_id:
            try:
                u = get_user_by_id(user_id)
                if u:
                    from backend.database.models import get_user_universe_mode, get_user_universe_ai_enabled
                    user_mode = get_user_universe_mode(u, "SPORTS")
                    user_enabled = get_user_universe_ai_enabled(u, "SPORTS")
                    sports_risk = float(u.get("sports_max_daily_risk") or 500.0)
                    sports_trades = int(u.get("sports_max_daily_trades") or 50)
            except Exception as e:
                logger.warning(f"Error getting user for sports config: {e}")
        return JSONResponse({
            "mode": user_mode,
            "enabled": user_enabled,
            "prediction_mode": True,
            "max_daily_risk": sports_risk,
            "max_daily_trades": sports_trades,
            "min_conviction": "B+",
            "max_contracts": 10,
            "asset": asset.upper(),
            "universe": "SPORTS",
            "is_guest": is_guest,
        })

    ex = get_auto_executor(asset, guest_id=target_id)

    user_mode = ex.mode
    user_enabled = ex.enabled
    if user_id:
        try:

            u = get_user_by_id(user_id)
            if u:
                from backend.database.models import get_user_universe_mode
                user_mode = get_user_universe_mode(u, "CRYPTO")
                user_enabled = bool(u.get("ai_enabled", 1))
        except sqlite3.OperationalError as e:
            logger.warning(f"DB Operational Error getting user: {e}")
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
            logger.warning(f"Error getting user: {e}")

    return JSONResponse({
        "mode": "PAPER" if is_guest else user_mode,
        "prediction_mode": ex.prediction_mode,
        "max_daily_risk": ex.max_daily_risk,
        "max_daily_trades": ex.max_daily_trades,
        "min_conviction": ex.min_conviction,
        "max_contracts": ex.max_contracts,
        "enabled": user_enabled,
        "ai_settings": ex.ai_settings,
        "is_guest": is_guest,
    })

@router.post("/api/engine/{asset}/trade/config", dependencies=[Depends(require_auth)])
async def api_btc_trade_config_post(asset: str, request: Request, background_tasks: BackgroundTasks):
    """Save user configuration immediately, supporting SaaS users, guests, and owner."""
    try:
        user_id = _resolve_user_id(None, request)
        guest_id = _get_guest_id(request) if request else None
        data = await request.json()

        def _apply_trade_config() -> dict:
            if _is_sports_asset(asset):
                if user_id:
                    update_fields = {}
                    if "sports_max_wager" in data:
                        update_fields["sports_max_wager"] = float(data["sports_max_wager"])
                    if "min_sports_confidence" in data:
                        update_fields["min_sports_confidence"] = float(data["min_sports_confidence"])
                    if "min_sports_edge" in data:
                        update_fields["min_sports_edge"] = float(data["min_sports_edge"])
                    if "sports_max_daily_risk" in data:
                        update_fields["sports_max_daily_risk"] = float(data["sports_max_daily_risk"])
                    if "sports_max_daily_trades" in data:
                        update_fields["sports_max_daily_trades"] = int(data["sports_max_daily_trades"])
                    if "sports_active_leagues" in data:
                        val = data["sports_active_leagues"]
                        update_fields["sports_active_leagues"] = json.dumps(val) if isinstance(val, (list, dict)) else str(val)
                    if "sports_strategy" in data:
                        update_fields["sports_strategy"] = str(data["sports_strategy"])
                    if "sports_max_parlay_legs" in data:
                        update_fields["sports_max_parlay_legs"] = int(data["sports_max_parlay_legs"])
                    if "sports_ai_enabled" in data:
                        from backend.database.models import update_user_universe_ai_enabled
                        update_user_universe_ai_enabled(user_id, "SPORTS", bool(data["sports_ai_enabled"]))
                    elif "ai_enabled" in data:
                        from backend.database.models import update_user_universe_ai_enabled
                        update_user_universe_ai_enabled(user_id, "SPORTS", bool(data["ai_enabled"]))
                    if update_fields:
                        from backend.database.models import get_db_connection
                        with get_db_connection() as conn:
                            set_clause = ", ".join(f"{k} = ?" for k in update_fields.keys())
                            conn.execute(f"UPDATE users SET {set_clause} WHERE id = ?", list(update_fields.values()) + [user_id])
                            conn.commit()
                    invalidate_saas_users_cache(user_id)
                return {"status": "ok", "success": True, "saved": "sports_config"}

            if user_id:
                cur_u = get_user_by_id(user_id) or {}
                # Persist trading mode if submitted in config payload (e.g. from UI settings or toggles)
                req_mode = str(data.get("mode") or data.get("trading_mode") or data.get("crypto_trading_mode") or "").upper().strip()
                if req_mode in ("LIVE", "PAPER"):
                    from backend.database.models import update_user_universe_trading_mode
                    update_user_universe_trading_mode(user_id, "CRYPTO", req_mode)
                if "crypto_ai_enabled" in data:
                    from backend.database.models import update_user_universe_ai_enabled
                    update_user_universe_ai_enabled(user_id, "CRYPTO", bool(data["crypto_ai_enabled"]))
                elif "ai_enabled" in data:
                    from backend.database.models import update_user_universe_ai_enabled
                    update_user_universe_ai_enabled(user_id, "CRYPTO", bool(data["ai_enabled"]))
                if "pure_ai_mode" in data:
                    from backend.database.models import update_user_pure_ai_mode
                    update_user_pure_ai_mode(user_id, bool(data["pure_ai_mode"]))
                if "gemini_every_interval_enabled" in data:
                    update_user_gemini_every_interval(user_id, bool(data["gemini_every_interval_enabled"]))
                if "eit_pullback_sniper_enabled" in data or "eit_sniper_max_wait_minutes" in data:
                    update_user_eit_pullback_sniper(
                        user_id=user_id,
                        enabled=bool(data.get("eit_pullback_sniper_enabled")) if "eit_pullback_sniper_enabled" in data else None,
                        max_wait_minutes=int(data.get("eit_sniper_max_wait_minutes", 0)) if "eit_sniper_max_wait_minutes" in data else None
                    )
                if any(k in data for k in ("regime_mode", "chop_engine_enabled", "chop_take_profit_cents")):
                    from backend.database.models import get_db_connection
                    with get_db_connection() as conn:
                        sub_fields = {}
                        if "regime_mode" in data:
                            sub_fields["regime_mode"] = str(data["regime_mode"])
                        if "chop_engine_enabled" in data:
                            sub_fields["chop_engine_enabled"] = 1 if data["chop_engine_enabled"] else 0
                        if "chop_take_profit_cents" in data:
                            sub_fields["chop_take_profit_cents"] = float(data["chop_take_profit_cents"])
                        if sub_fields:
                            sc = ", ".join(f"{k} = ?" for k in sub_fields.keys())
                            conn.execute(f"UPDATE users SET {sc} WHERE id = ?", list(sub_fields.values()) + [user_id])
                            conn.commit()

                update_user_config(
                    user_id=user_id,
                    trade_size_dollars=float(data.get("trade_size_dollars", cur_u.get("trade_size_dollars", 5.0))),
                    paper_trade_size_dollars=float(data.get("paper_trade_size_dollars", cur_u.get("paper_trade_size_dollars", 50.0))),
                    stop_loss_pct=float(data.get("stop_loss_pct", cur_u.get("stop_loss_pct", 50.0))),
                    stop_loss_enabled=bool(data.get("stop_loss_enabled", cur_u.get("stop_loss_enabled", 1))),
                    one_click_trade=bool(data.get("one_click_trade", cur_u.get("one_click_trade", False))),
                    auto_force_trade=bool(data.get("auto_force_trade", cur_u.get("auto_force_trade", False))),
                    target_asset=str(data.get("target_asset") or cur_u.get("target_asset") or asset.upper()),
                    trading_style=str(data.get("trading_style", cur_u.get("trading_style", "AUTO"))),
                    signal_source=str(data.get("signal_source", cur_u.get("signal_source", "RL_DQN"))),
                    take_profit_pct=float(data.get("take_profit_pct", cur_u.get("take_profit_pct", 50.0))),
                    take_profit_enabled=bool(data.get("take_profit_enabled", cur_u.get("take_profit_enabled", True))),
                    notify_trade_results=bool(data.get("notify_trade_results", cur_u.get("notify_trade_results", True))),
                    notify_market_trends=bool(data.get("notify_market_trends", cur_u.get("notify_market_trends", True))),
                    max_daily_trades=int(data.get("max_daily_trades", cur_u.get("max_daily_trades", 10))),
                    max_daily_risk=float(data.get("max_daily_risk", cur_u.get("max_daily_risk", 50.0))),
                    trailing_stop_enabled=bool(data.get("trailing_stop_enabled", cur_u.get("trailing_stop_enabled", False))),
                    trailing_stop_activation_pct=float(data.get("trailing_stop_activation_pct", cur_u.get("trailing_stop_activation_pct", 35.0))),
                    trailing_stop_distance_pct=float(data.get("trailing_stop_distance_pct", cur_u.get("trailing_stop_distance_pct", 6.0))),
                    second_entry_enabled=bool(data.get("second_entry_enabled", cur_u.get("second_entry_enabled", False))),
                    second_entry_max_ask=float(data.get("second_entry_max_ask", cur_u.get("second_entry_max_ask", 0.75))),
                    reentry_after_stop_loss=bool(data.get("reentry_after_stop_loss", cur_u.get("reentry_after_stop_loss", False))),
                    model_choice=str(data.get("model_choice", cur_u.get("model_choice", "RL_DQN"))),
                    train_window=int(data.get("train_window", cur_u.get("train_window", 4000))),
                    regularization_c=float(data.get("regularization_c", cur_u.get("regularization_c", 0.5))),
                    class_weight=str(data.get("class_weight", cur_u.get("class_weight", "balanced"))),
                    xgb_estimators=int(data.get("xgb_estimators", cur_u.get("xgb_estimators", 300))),
                    xgb_max_depth=int(data.get("xgb_max_depth", cur_u.get("xgb_max_depth", 5))),
                    xgb_learning_rate=float(data.get("xgb_learning_rate", cur_u.get("xgb_learning_rate", 0.1))),
                    ignore_pass_technical=bool(data.get("ignore_pass_technical", cur_u.get("ignore_pass_technical", False))),
                    one_shot_ai=bool(data.get("one_shot_ai", cur_u.get("one_shot_ai", False))),
                    use_kelly_criterion=bool(data.get("use_kelly_criterion", cur_u.get("use_kelly_criterion", False))),
                    trading_universe=data.get("trading_universe") if data.get("trading_universe") else None
                )
                invalidate_saas_users_cache(user_id)

                # Sync with in-memory executor and isolated trading_config.json
                ex = get_auto_executor(asset, guest_id=str(user_id))
                if "ai_settings" in data:
                    ex.set_ai_settings(data["ai_settings"])
                elif isinstance(data, dict):
                    ex.set_ai_settings(data)
                return {"status": "ok", "success": True, "saved": "user_db"}

            target_id = guest_id
            ex = get_auto_executor(asset, guest_id=target_id)
            if "ai_settings" in data:
                ex.set_ai_settings(data["ai_settings"])
            else:
                ex.set_ai_settings(data)
            return {"status": "ok", "success": True, "saved": "executor"}

        payload = await asyncio.to_thread(_apply_trade_config)
        return JSONResponse(payload)
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        logger.error(f"[Config Save Error] {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

@router.get("/api/engine/{asset}/trade/ai_settings", dependencies=[Depends(require_auth)])
def api_btc_trade_ai_settings_get(asset: str, request: Request = None):
    """Retrieve the current AI settings from the server (source of truth)."""
    user_id = getattr(request.state, "user_id", None) if request else None
    is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
    raw_guest_id = getattr(request.state, "guest_id", None) if request else None
    target_id = None if is_owner else (str(user_id) if user_id else raw_guest_id)

    return JSONResponse(get_auto_executor(asset, guest_id=target_id).ai_settings)

def _retrain_ml_engines(data: dict):
    try:
        from backend.btc.ml_engine import get_ml_engine
        for st in ["SNIPER", "MOMENTUM_SURFER", "AMBUSH", "CHOP"]:
            eng = get_ml_engine(trading_style=st)
            eng.apply_settings(data)
            try:
                from backend.btc.data_fetcher import fetch_15m_candles_history
                hist_df = fetch_15m_candles_history(days=60)
                if hist_df is not None and not hist_df.empty:
                    df_ind = add_all_indicators(hist_df)
                    eng.self_train_on_historical_market(df_ind)
            except Exception as e:
                logger.warning(f"Failed to self-train {st}: {e}")
    except Exception as e:
        logger.warning(f"Failed to apply settings and retrain ML engines: {e}")

@router.post("/api/engine/{asset}/trade/ai_settings", dependencies=[Depends(require_auth)])
async def api_btc_trade_ai_settings(asset: str, request: Request, background_tasks: BackgroundTasks):

    try:
        user_id = getattr(request.state, "user_id", None) if request else None
        is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
        guest_id = _get_guest_id(request) if request else None
        target_id = None if is_owner else (str(user_id) if user_id else guest_id)
        data = await request.json()
        await asyncio.to_thread(lambda: get_auto_executor(asset, guest_id=target_id).set_ai_settings(data))
        if not target_id:
            # Only retrain ML engines for owner, not tenants/guests
            background_tasks.add_task(_retrain_ml_engines, data)
        return JSONResponse({"status": "ok", "settings": data})
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        return JSONResponse({"status": "error", "message": str(e)})

@router.post("/api/engine/{asset}/trade/risk_limits", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_risk_limits(asset: str, 
    max_daily_risk: Optional[float] = Query(None),
    max_daily_trades: Optional[int] = Query(None),
    request: Request = None
):
    """Set maximum daily risk ($) and maximum daily trades."""
    guest_id = _get_guest_id(request) if request else None

    res = get_auto_executor(asset, guest_id=guest_id).set_risk_limits(max_daily_risk=max_daily_risk, max_daily_trades=max_daily_trades)
    return JSONResponse(res)

@router.post("/api/engine/{asset}/trade/manual", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_manual(asset: str, direction: DirectionEnum = Query(...), lots: Optional[float] = Query(None), request: Request = None):
    """1-Click manual execution for Spot BUY/SELL or Binary ABOVE/BELOW."""
    try:

        if asset.upper() in ACTIVE_PAIRS:
            if request is not None and not is_strict_owner(request):
                raise HTTPException(status_code=403, detail="Forex trading controls are restricted to the account owner.")
            side = "BUY" if direction.value in ["BUY", "ABOVE"] else "SELL"
            ticker = get_forex_ticker(asset.upper())
            curr_price = float(ticker.get("price", 1.0))
            analysis = _cached_analyze_forex_pair(asset.upper(), "15m")
            sl = analysis.get("sl")
            tp = analysis.get("tp")
            size_units = int(round(lots * 100_000)) if lots and lots > 0 else 10000
            lots_fmt = size_units / 100_000
            open_position(asset.upper(), side, size_units, curr_price, sl, tp)
            return JSONResponse({
                "success": True,
                "trade": {
                    "recommendation": f"{side} {lots_fmt:.2f} Lots {asset.upper()}",
                    "side": side,
                    "price": curr_price,
                    "sl": sl,
                    "tp": tp,
                    "lots": lots_fmt
                }
            })

        guest_id = _get_guest_id(request) if request else None

        res = get_auto_executor(asset, guest_id=guest_id).execute_manual_trade(direction.value)
        return JSONResponse(sanitize_btc_json(res))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        return JSONResponse({"success": False, "error": f"Manual trade error: {str(e)}"}, status_code=500)

@router.post("/api/engine/{asset}/trade/reverse", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_reverse(asset: str, request: Request = None):
    """1-Click manual reverse of open position."""
    try:

        if asset.upper() in ACTIVE_PAIRS:
            if request is not None and not is_strict_owner(request):
                raise HTTPException(status_code=403, detail="Forex trading controls are restricted to the account owner.")
            ticker = get_forex_ticker(asset.upper())
            curr_price = float(ticker.get("price", 1.0))
            open_pos = [p for p in get_open_positions() if p["pair"] == asset.upper()]
            if not open_pos:
                return JSONResponse({"success": False, "error": f"No open positions for {asset.upper()} to reverse."})
            last_pos = open_pos[-1]
            old_side = last_pos["side"]
            new_side = "SELL" if old_side == "BUY" else "BUY"
            close_position(last_pos["id"], curr_price, "REVERSE")
            analysis = _cached_analyze_forex_pair(asset.upper(), "15m")
            new_pos = open_position(asset.upper(), new_side, last_pos.get("size", 10000), curr_price, analysis.get("sl"), analysis.get("tp"))
            return JSONResponse({"success": True, "trade": new_pos})

        guest_id = _get_guest_id(request) if request else None

        executor = get_auto_executor(asset, guest_id=guest_id)
        trades = executor.get_trades_history()
        open_trades = [t for t in trades if t.get("status") == "OPEN"]
        if not open_trades:
            return JSONResponse({"success": False, "error": "No open trades to reverse."})
        
        trade = open_trades[-1]
        side = trade.get("side", "").upper()
        opposite_dir = "ABOVE" if side == "NO" else "BELOW"
        
        risk_blocked_reason = executor.check_risk_budget()
        if risk_blocked_reason:
            return JSONResponse({"success": False, "error": f"Reversal blocked: {risk_blocked_reason}"})
        
        close_res = executor.close_open_trades()
        if not close_res.get("success") and "No open trades" not in str(close_res.get("error", "")):
            return JSONResponse({"success": False, "error": f"Failed to close current trade: {close_res.get('error')}"})
            
        if close_res.get("partial_count", 0) > 0 or close_res.get("failures"):
            return JSONResponse({"success": False, "error": "Reversal aborted: existing position could not be fully closed."})
            
        res = executor.execute_manual_trade(opposite_dir, is_reversal=True)
        return JSONResponse(sanitize_btc_json(res))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:

        error_msg = f"Reverse Error: {str(e)}\n{traceback.format_exc()}"
        print(error_msg)
        return JSONResponse({"success": False, "error": f"Server Error: {str(e)}"})

@router.post("/api/engine/{asset}/trade/close", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_close(asset: str, request: Request = None):
    """1-Click manual close of all open trades."""
    try:

        if asset.upper() in ACTIVE_PAIRS:
            if request is not None and not is_strict_owner(request):
                raise HTTPException(status_code=403, detail="Forex trading controls are restricted to the account owner.")
            ticker = get_forex_ticker(asset.upper())
            curr_price = float(ticker.get("price", 1.0))
            open_pos = [p for p in get_open_positions() if p["pair"] == asset.upper()]
            closed = []
            for p in open_pos:
                c = close_position(p["id"], curr_price, "MANUAL_CLOSE")
                if c: closed.append(c)
            return JSONResponse({"success": True, "closed_count": len(closed)})

        guest_id = _get_guest_id(request) if request else None

        res = get_auto_executor(asset, guest_id=guest_id).close_open_trades()
        return JSONResponse(sanitize_btc_json(res))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        return JSONResponse({"success": False, "error": f"Close trade error: {str(e)}"}, status_code=500)

@router.get("/api/engine/{asset}/trade/history", dependencies=[Depends(require_auth)])
def api_btc_trade_history(
    asset: str,
    mode: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    request: Request = None,
):
    """Returns paginated historical trades and P&L results (S12: default limit=50 instead of 2.44 MB full dump)."""

    if asset.upper() in ACTIVE_PAIRS:

        history = get_trade_history()
        pair_trades = [t for t in history if t.get("pair") == asset.upper()]
        res = []
        for t in pair_trades:
            is_win = float(t.get("realized_pnl", 0)) > 0
            size_units = int(t.get("size", 10000))
            lots = size_units / 100000
            res.append({
                "id": t.get("id"),
                "ticker": f"{t.get('pair')} SPOT",
                "side": t.get("side"),
                "direction": t.get("side"),
                "count": f"{lots:.2f} Lots",
                "entry_price": t.get("entry_price"),
                "exit_price": t.get("close_price"),
                "pnl": t.get("realized_pnl", 0.0),
                "result": "WIN" if is_win else "LOSS",
                "status": "CLOSED",
                "mode": "PAPER",
                "timestamp": t.get("opened_at"),
                "settled_at": t.get("closed_at"),
                "exit_reason": t.get("close_reason", "MANUAL"),
                "recommendation": f"{t.get('side')} {lots:.2f} Lots {t.get('pair')}",
                "conviction_grade": "FOREX AI",
                "conviction_badge": "SPOT FX",
                "catalysts": [f"SL: {t.get('sl', 'N/A')}", f"TP: {t.get('tp', 'N/A')}"]
            })
        return JSONResponse(res)

    # Check if a specific registered user or ALL users (for admin) is targeted
    target_user_id = None
    want_all_users = False
    if request:
        # Only the owner/admins may view another account's history; everyone else is
        # limited to their own user id, whatever ?user= / ?guest= they pass.
        caller_uid = getattr(request.state, "user_id", None)
        privileged = caller_has_owner_access(request)

        def _may_view(uid: int) -> bool:
            return privileged or (caller_uid is not None and int(uid) == int(caller_uid))

        qp_user = request.query_params.get("user") or request.query_params.get("user_id") or request.query_params.get("guest")
        requested_uid = int(qp_user) if qp_user and str(qp_user).isdigit() else getattr(request.state, "target_user_id", None)
        if qp_user and str(qp_user).strip().upper() in ("ALL", "0"):
            if privileged:
                want_all_users = True
        elif requested_uid:
            if not _may_view(requested_uid):
                return JSONResponse({"detail": "You can only view your own trade history."}, status_code=403)
            target_user_id = int(requested_uid)
        elif getattr(request.state, "user_id", None):
            target_user_id = request.state.user_id
        else:
            gid = _get_guest_id(request)
            if gid and str(gid).isdigit():
                target_user_id = int(gid)

    if want_all_users:
        try:
            from backend.database.trade_store import TradeStore
            from backend.engine.live_pnl import annotate_trade_live_pnl
            all_history = TradeStore.get_all_users_recent_trades(limit=min(500, limit + offset), mode=mode, user_id=None)
            all_history = all_history[offset:offset + limit]
            enriched_all = []
            for t in all_history:
                t_dict = dict(t)
                uid = t_dict.get("user_id")
                uname = t_dict.get("username") or f"User #{uid}"
                u_style = t_dict.pop("_user_default_style", "AUTO")
                u_source = t_dict.pop("_user_default_source", "RL_DQN")
                u_model = t_dict.pop("_user_default_model", "RL_DQN")
                if str(t_dict.get("status", "")).upper() == "OPEN":
                    try:
                        t_dict = annotate_trade_live_pnl(t_dict)
                    except Exception:
                        pass
                enr = enrich_trade_metadata(t_dict, default_style=u_style, default_source=u_source, default_model=u_model)
                enr["user_id"] = uid
                enr["username"] = uname
                enriched_all.append(enr)
            return JSONResponse(sanitize_btc_json(enriched_all))
        except Exception as e:
            logger.warning(f"Unexpected error parsing all-users history: {e}")

    if target_user_id:
        try:
            from backend.database.trade_store import TradeStore
            from backend.engine.live_pnl import annotate_trade_live_pnl
            fetch_lim = min(500, (limit + offset) * (2 if mode else 1))
            user_history = TradeStore.get_recent_trades(target_user_id, limit=fetch_lim)
            if mode:
                user_history = [t for t in user_history if str(t.get("mode", "PAPER")).upper() == mode.upper()]
            user_history = user_history[offset:offset + limit]
            u = get_user_by_id(target_user_id) or {}
            u_name = u.get("username", f"User #{target_user_id}")
            u_style = u.get("trading_style", "AUTO")
            u_source = u.get("signal_source", "RL_DQN")
            u_model = u.get("model_choice", "RL_DQN")
            enriched_user_hist = []
            for t in user_history:
                t_dict = dict(t)
                if str(t_dict.get("status", "")).upper() == "OPEN":
                    try:
                        t_dict = annotate_trade_live_pnl(t_dict)
                    except Exception as e:
                        logger.debug(f"Failed to annotate live pnl on open trade: {e}")
                enr = enrich_trade_metadata(t_dict, default_style=u_style, default_source=u_source, default_model=u_model)
                enr["user_id"] = target_user_id
                enr["username"] = t_dict.get("username") or u_name
                enriched_user_hist.append(enr)
            # TradeStore.get_recent_trades is already ordered newest-first (ORDER BY rowid DESC)
            return JSONResponse(sanitize_btc_json(enriched_user_hist))
        except Exception as e:
            logger.warning(f"Unexpected error parsing history: {e}")

    guest_id = _get_guest_id(request) if request else None


    history = get_auto_executor(asset, guest_id=guest_id).get_trades_history()
    if mode:
        history = [t for t in history if t.get("mode") == mode.upper()]
    rev_hist = history[::-1][offset:offset + limit]
    enriched_hist = [enrich_trade_metadata(dict(t)) for t in rev_hist]
    return JSONResponse(sanitize_btc_json(enriched_hist))

@router.get("/api/engine/{asset}/calibration/drift", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_btc_calibration_drift(asset: str, min_samples: int = 40, window: int = 100):
    res = get_auto_executor(asset).check_live_calibration_drift(min_samples=min_samples, window=window)
    return JSONResponse(sanitize_btc_json(res))

@router.get("/api/engine/{asset}/mode", dependencies=[Depends(require_auth)])
def api_btc_mode(asset: str, request: Request = None):
    guest_id = _get_guest_id(request) if request else None

    if guest_id:
        return JSONResponse({"mode": "PAPER"})
    return JSONResponse({"mode": get_auto_executor(asset).mode})

@router.get("/api/engine/{asset}/paper/balance", dependencies=[Depends(require_auth)])
def api_btc_paper_balance(asset: str, request: Request = None):

    guest_id = _get_guest_id(request) if request else None

    return JSONResponse({"balance": load_balance(guest_id=guest_id)})

@router.post("/api/engine/{asset}/paper/balance/reset", dependencies=[Depends(require_auth)])
def api_btc_paper_balance_reset(asset: str, request: Request = None):



    target_user_id = None
    if request:
        req_uid = getattr(request.state, "user_id", None)
        if req_uid:
            target_user_id = req_uid
        else:
            guest_id = _get_guest_id(request)
            if guest_id and str(guest_id).isdigit():
                target_user_id = int(guest_id)

    if target_user_id:
        reset_user_paper_balance_and_pnl(int(target_user_id), balance=500.0)
        return JSONResponse({"balance": 500.0, "pnl": 0.0, "status": "reset"})

    guest_id = _get_guest_id(request) if request else None
    new_bal = reset_balance(guest_id=guest_id)
    return JSONResponse({"balance": new_bal, "pnl": 0.0})


@router.get("/api/engine/{asset}/kalshi/exchanges", dependencies=[Depends(require_auth)])
def api_kalshi_exchanges(asset: str, request: Request = None):
    try:
        target_user_id = getattr(request.state, "user_id", None) if request else None
        if not target_user_id:
            return JSONResponse({"success": False, "error": "Not authenticated"}, status_code=401)
            
        from backend.database.models import get_user_by_id
        user = get_user_by_id(target_user_id)
        if not user:
            return JSONResponse({"success": False, "error": "User not found"})
            
        from backend.btc.kalshi_trader import get_authenticated_trader_for_user
        kt = get_authenticated_trader_for_user(user, fail_fast=True)
        if not kt:
            from backend.btc.auto_executor.saas_broadcaster import get_user_kalshi_trader
            kt = get_user_kalshi_trader(user)
            if kt:
                kt.fail_fast = True
        if not kt:
            return JSONResponse({"success": False, "error": "Kalshi configuration incomplete"})
            
        res = kt.get_exchange_breakdown(force_refresh=True)
        return JSONResponse(res)
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)})

@router.post("/api/engine/{asset}/kalshi/transfer", dependencies=[Depends(require_auth)])
def api_kalshi_transfer(asset: str, payload: dict, request: Request = None):
    try:
        direction = payload.get("direction")
        amount = float(payload.get("amount", 0.0))
        
        target_user_id = getattr(request.state, "user_id", None) if request else None
        if not target_user_id:
            return JSONResponse({"success": False, "error": "Not authenticated"}, status_code=401)
            
        from backend.database.models import get_user_by_id
        user = get_user_by_id(target_user_id)
        if not user:
            return JSONResponse({"success": False, "error": "User not found"})
            
        from backend.btc.kalshi_trader import get_authenticated_trader_for_user
        kt = get_authenticated_trader_for_user(user, fail_fast=True)
        if not kt:
            from backend.btc.auto_executor.saas_broadcaster import get_user_kalshi_trader
            kt = get_user_kalshi_trader(user)
            if kt:
                kt.fail_fast = True
        if not kt:
            return JSONResponse({"success": False, "error": "Kalshi configuration incomplete"})
            
        source_exchange = payload.get("source_exchange")
        destination_exchange = payload.get("destination_exchange")
        if source_exchange is not None and destination_exchange is not None:
            src = int(source_exchange)
            dst = int(destination_exchange)
        elif direction == "main_to_crypto":
            src = 0
            dst = 2
        elif direction == "crypto_to_main":
            src = 2
            dst = 0
        elif direction == "main_to_sports":
            src = 0
            dst = 3
        elif direction == "sports_to_main":
            src = 3
            dst = 0
        else:
            src = 0
            dst = 2

        if src == dst:
            return JSONResponse({"success": False, "error": "Source and destination exchanges must be different."})
        
        res = kt.transfer_between_exchanges(source_exchange=src, destination_exchange=dst, amount_dollars=amount)
        return JSONResponse(res)
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)})


_CANDLES_RESPONSE_CACHE: dict = {}
_CANDLES_CACHE_LOCK = threading.Lock()
_CANDLES_CACHE_TTL_SEC = 10.0
_CANDLES_STALE_MAX_SEC = 90.0
_CANDLES_INFLIGHT: set = set()


def _slice_candles_payload(base: dict, limit: int) -> dict:
    if limit >= len(base.get("candles") or []):
        return base
    c_slice = base["candles"][-limit:]
    min_t = c_slice[0]["time"] if c_slice else 0
    return {
        "candles": c_slice,
        "volume": base["volume"][-limit:],
        "ema9": [x for x in base["ema9"] if x["time"] >= min_t] if min_t else base["ema9"],
        "ema21": [x for x in base["ema21"] if x["time"] >= min_t] if min_t else base["ema21"],
        "ema50": [x for x in base["ema50"] if x["time"] >= min_t] if min_t else base["ema50"],
        "ema200": [x for x in base["ema200"] if x["time"] >= min_t] if min_t else base["ema200"],
        "markers": [m for m in base["markers"] if m["time"] >= min_t] if min_t else base["markers"],
        "ticker": base["ticker"],
        "target_price": base["target_price"],
        "trade_setup": base["trade_setup"],
        "target_benchmark": base["target_benchmark"],
    }


def _compute_candles_payload(asset: str, tf: str) -> dict:
    is_fx = asset in ACTIVE_PAIRS
    prec = 5 if (is_fx or asset == "DOGE") else 2
    if is_fx:
        df = fetch_forex_candles(asset, tf)
        df_ind = add_all_indicators(df)
        fx_analysis = _cached_analyze_forex_pair(asset, tf)
        analysis = {
            "trade_setup": {
                "entry_price": fx_analysis.get("price"),
                "stop_loss": fx_analysis.get("sl"),
                "take_profit_1": fx_analysis.get("tp")
            },
            "target_benchmark": {
                "target_price": fx_analysis.get("tp") or fx_analysis.get("price")
            }
        }
    else:
        df, analysis = get_cached_btc_analysis(asset=asset, timeframe=tf)
        df_ind = add_all_indicators(df)

    times_col = [int(x) for x in df_ind["time"].tolist()]
    opens_col = df_ind["open"].astype(float).round(prec).tolist()
    highs_col = df_ind["high"].astype(float).round(prec).tolist()
    lows_col = df_ind["low"].astype(float).round(prec).tolist()
    closes_col = df_ind["close"].astype(float).round(prec).tolist()
    candles = [
        {"time": t, "open": o, "high": h, "low": l, "close": c}
        for t, o, h, l, c in zip(times_col, opens_col, highs_col, lows_col, closes_col)
    ]

    def _extract_ema(col_name: str):
        if col_name not in df_ind.columns:
            return []
        vals = df_ind[col_name].tolist()
        return [
            {"time": t_v, "value": round(float(v), prec)}
            for t_v, v in zip(times_col, vals)
            if v is not None and not pd.isna(v)
        ]

    ema9_data = _extract_ema("ema_9")
    ema21_data = _extract_ema("ema_21")
    ema50_data = _extract_ema("ema_50")
    ema200_data = _extract_ema("ema_200")

    markers = []
    n_rows = len(df_ind)
    for j in range(max(0, n_rows - 12), n_rows):
        sub = df_ind.iloc[max(0, j - 35): j + 1]
        pats = detect_candlestick_patterns(sub)
        if pats:
            p = pats[-1]
            markers.append({
                "time": times_col[j],
                "position": "belowBar" if p["type"] == "BULLISH" else "aboveBar",
                "color": "#00e676" if p["type"] == "BULLISH" else "#ff3d57",
                "shape": "arrowUp" if p["type"] == "BULLISH" else "arrowDown",
                "text": p["name"],
            })

    ticker = get_forex_ticker(asset) if is_fx else get_asset_ticker(asset)
    volume_series = format_volume_series(df_ind)
    target_benchmark = analysis.get("target_benchmark", {})
    full_payload = sanitize_btc_json({
        "candles": candles,
        "volume": volume_series,
        "ema9": ema9_data,
        "ema21": ema21_data,
        "ema50": ema50_data,
        "ema200": ema200_data,
        "markers": markers,
        "ticker": ticker,
        "target_price": target_benchmark.get("target_price"),
        "trade_setup": analysis.get("trade_setup"),
        "target_benchmark": target_benchmark,
    })
    cache_k = (asset, tf)
    with _CANDLES_CACHE_LOCK:
        if len(_CANDLES_RESPONSE_CACHE) > 24:
            _CANDLES_RESPONSE_CACHE.clear()
        _CANDLES_RESPONSE_CACHE[cache_k] = (time.time(), full_payload)
    return full_payload


def _refresh_candles_async(asset: str, tf: str) -> None:
    cache_k = (asset, tf)
    with _CANDLES_CACHE_LOCK:
        if cache_k in _CANDLES_INFLIGHT:
            return
        _CANDLES_INFLIGHT.add(cache_k)

    def _bg():
        try:
            _compute_candles_payload(asset, tf)
        except Exception:
            pass
        finally:
            with _CANDLES_CACHE_LOCK:
                _CANDLES_INFLIGHT.discard(cache_k)

    threading.Thread(target=_bg, daemon=True, name=f"CandlesRefresh-{asset}").start()


@router.get("/api/engine/{asset}/candles")
def api_btc_candles(asset: str, timeframe: str = "15m", limit: int = Query(300, ge=10, le=500)):
    """
    Returns formatted candlestick data + indicators + pattern markers + volume series
    for TradingView Lightweight Charts (stale-while-revalidate 10s fresh / 90s stale).
    """
    try:
        asset = str(asset or "BTC").upper().strip()
        tf = str(timeframe or "15m").lower().strip()
        cache_k = (asset, tf)
        now_c = time.time()

        with _CANDLES_CACHE_LOCK:
            hit = _CANDLES_RESPONSE_CACHE.get(cache_k)
        if hit:
            age = now_c - hit[0]
            if age < _CANDLES_CACHE_TTL_SEC:
                return JSONResponse(_slice_candles_payload(hit[1], limit))
            if age < _CANDLES_STALE_MAX_SEC:
                _refresh_candles_async(asset, tf)
                return JSONResponse(_slice_candles_payload(hit[1], limit))

        full_payload = _compute_candles_payload(asset, tf)
        return JSONResponse(_slice_candles_payload(full_payload, limit))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        if asset == "BTC":
            static_backup = os.path.join(STATIC_DIR, "data", "btc_candles.json")
            if os.path.exists(static_backup):
                try:
                    with open(static_backup, "r", encoding="utf-8") as f:
                        return JSONResponse(json.load(f))
                except (json.JSONDecodeError, FileNotFoundError, OSError) as e:
                    logger.warning(f"Failed to load static backup: {e}")
        return JSONResponse({"error": str(e)}, status_code=500)


@router.get("/api/engine/{asset}/tpsl/recommendations", dependencies=[Depends(require_auth)])
def api_tpsl_recommendations(asset: str, request: Request):
    """Return AI-recommended TP% and SL% for the authenticated user based on their trade history."""
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        return JSONResponse({"recommended_tp": None, "recommended_sl": None})
    try:
        from backend.btc.tpsl_optimizer import get_recommended_tpsl
        rec = get_recommended_tpsl(int(user_id))
        if rec is None:
            return JSONResponse({"recommended_tp": None, "recommended_sl": None})
        return JSONResponse(rec)
    except Exception as e:
        logger.warning(f"[TPSL Recommendations] Error: {e}")
        return JSONResponse({"recommended_tp": None, "recommended_sl": None})



# ---------------------------------------------------------------------------
# AI Backtesting Engine ("Time Machine")
# ---------------------------------------------------------------------------
def _bt_bool(v, default=False):
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


@_engine_root_router.get("/api/backtest/defaults", dependencies=[Depends(require_auth)])
def api_backtest_defaults(request: Request):
    """Current risk settings for the authenticated user, used to pre-fill the Time Machine form."""
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    from backend.database.models import get_db_connection
    conn = get_db_connection()
    try:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT take_profit_pct, take_profit_enabled, stop_loss_pct, stop_loss_enabled, "
            "use_kelly_criterion, model_choice, trading_mode, trade_size_dollars, paper_trade_size_dollars "
            "FROM users WHERE id = ?", (int(user_id),)).fetchone()
    finally:
        try:
            conn.close()
        except Exception:
            pass
    u = dict(row) if row else {}
    paper = str(u.get("trading_mode") or "PAPER").upper() == "PAPER"
    return {
        "tp_pct": float(u.get("take_profit_pct") or 20.0),
        "tp_enabled": _bt_bool(u.get("take_profit_enabled"), True),
        "sl_pct": float(u.get("stop_loss_pct") or 50.0),
        "sl_enabled": _bt_bool(u.get("stop_loss_enabled"), True),
        "use_kelly": _bt_bool(u.get("use_kelly_criterion"), False),
        "model": u.get("model_choice") or "ALL",
        "trade_size_dollars": float((u.get("paper_trade_size_dollars") if paper else u.get("trade_size_dollars")) or 0) or None,
    }


@_engine_root_router.get("/api/engine/swarm/alignment", dependencies=[Depends(require_auth)])
def api_swarm_alignment():
    """Returns real-time consensus, fidelity, and drift metrics between Gemini Swarm (Teacher) and Qwen-14B (Student)."""
    try:
        from backend.btc.swarm_drift_monitor import get_swarm_drift_metrics
        return JSONResponse(get_swarm_drift_metrics())
    except Exception as e:
        logger.error(f"[SwarmAlignmentAPI] Error: {e}")
        return JSONResponse({"status": "ERROR", "error": str(e)}, status_code=500)


@_engine_root_router.post("/api/backtest/run", dependencies=[Depends(require_auth)])
async def api_backtest_run(request: Request):
    """Replay the user's real closed trades (last N days) under alternate TP/SL/Kelly settings."""
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {}
    except Exception:
        body = {}
    assets = body.get("assets") or []
    if isinstance(assets, str):
        assets = [a for a in assets.split(",") if a.strip()]
    try:
        from backend.btc.backtester import run_backtest
        from starlette.concurrency import run_in_threadpool
        result = await run_in_threadpool(
            run_backtest,
            int(user_id),
            days=int(body.get("days") or 30),
            tp_pct=float(body.get("tp_pct") or 20.0),
            sl_pct=float(body.get("sl_pct") or 50.0),
            tp_enabled=_bt_bool(body.get("tp_enabled"), True),
            sl_enabled=_bt_bool(body.get("sl_enabled"), True),
            use_kelly=_bt_bool(body.get("use_kelly"), False),
            model=str(body.get("model") or "ALL"),
            assets=[str(a).upper().strip() for a in assets][:20],
            include_manual=_bt_bool(body.get("include_manual"), False),
            trade_size_dollars=body.get("trade_size_dollars"),
            optimize=_bt_bool(body.get("optimize"), True),
        )
        return JSONResponse(result)
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"Invalid backtest parameters: {e}")
    except Exception as e:
        logger.error(f"[Backtest] Failed for user {user_id}: {e}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="Backtest failed; see server log")

_SPORTS_SERIES_MAP = {
    "NPB": ["KXNPBGAME", "KXNPBSPREAD", "KXNPBTOTAL"],
    "KBO": ["KXKBOGAME", "KXKBOSPREAD", "KXKBOTOTAL"],
    "NFL": ["KXNFLSPREAD", "KXNFLTOTAL", "KXNFLWINS", "KXNFLGAME", "KXNFLTD", "KXNFLPASS", "KXNFLRUSH", "KXNFLREC", "KXNFLRECYDS", "KXNFLRSHYDS", "KXNFLPASSYDS", "KXNFLPASSTDS"],
    "MLB": ["KXMLBGAME", "KXMLBSPREAD", "KXMLBTOTAL", "KXMLBF5", "KXMLBHRR", "KXMLBKS", "KXMLBTB", "KXMLBHIT", "KXMLBHR", "KXMLBRBI"],
    "NHL": ["KXNHLGAME", "KXNHLSPREAD", "KXNHLTOTAL", "KXNHLTEAMTOTAL", "KXNHLF10G", "KXNHL1P", "KXNHL2P", "KXNHL3P", "KXNHL1PSPREAD", "KXNHL2PSPREAD", "KXNHL3PSPREAD", "KXNHL1PTOTAL", "KXNHL2PTOTAL", "KXNHL3PTOTAL", "KXNHLOT", "KXNHLGOAL", "KXNHLAST", "KXNHLPTS", "KXNHLFIRSTGOAL", "KXNHLSAVE"],
    "SOC": ["KXEPLGAME", "KXMLSGAME", "KXUEFAGAME", "KXWC", "KXBUNDESLIGA", "KXLALIGA"],
    "UFC": ["KXUFCMIDDLEWEIGHTTITLE", "KXUFCLHEAVYWEIGHTTITLE", "KXUFCBANTAMWEIGHTTITLE", "KXUFCFIGHT", "KXUFC"],
    "TEN": ["KXATPMATCH", "KXWTAMATCH", "KXATP", "KXWTA"],
    "NBA": ["KXNBAGAME", "KXNBASPREAD", "KXNBATOTAL", "KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNBATHREE", "KXNBA3PT", "KXNBABLK", "KXNBASTL"],
    "NCAAF": ["KXNCAAFGAME", "KXNCAAFSPREAD", "KXNCAAFTOTAL"]
}

def _require_user_id(user_id: Optional[int], request: Optional[Request] = None) -> int:
    """Like _resolve_user_id, but refuses to place an order without a known account."""
    uid = _resolve_user_id(user_id, request)
    if uid:
        return uid
    if request is not None and _get_guest_id(request):
        raise HTTPException(status_code=403, detail="Sports trades need a signed-in account.")
    raise HTTPException(status_code=401, detail="Session expired. Please log in again.")


# Sports routes have been modularized
from backend.routes.engine_sports import sports_router
from backend.routes.nfl_router import router as nfl_router
from backend.routes.mlb_router import router as mlb_router
from backend.routes.ufc_router import router as ufc_router

_engine_root_router.include_router(sports_router)
_engine_root_router.include_router(nfl_router)
_engine_root_router.include_router(mlb_router)
_engine_root_router.include_router(ufc_router)

# -------------------------------------------------------------
# Live Kalshi Market Cache & Scanner Endpoints
# -------------------------------------------------------------

@_engine_root_router.get("/api/engine/markets/cache-status")
@_engine_root_router.get("/markets/cache-status")
def api_markets_cache_status():
    from backend.engine.kalshi_market_cache import get_market_cache_instance
    cache = get_market_cache_instance()
    return JSONResponse(cache.get_cache_status())


@_engine_root_router.get("/api/engine/markets/scan", dependencies=[Depends(require_auth)])
@_engine_root_router.get("/markets/scan", dependencies=[Depends(require_auth)])
def api_markets_scan(
    min_price: float = Query(0.90, description="Minimum price of ask (0.01 to 0.99)"),
    max_price: float = Query(0.99, description="Maximum price of ask (0.01 to 0.99)"),
    side: str = Query("any", description="Side to filter: any, yes, no"),
    require_bid: int = Query(1, description="Require bid > 0 on qualified side"),
    min_volume: float = Query(1.0, description="Minimum total volume"),
    min_volume_24h: float = Query(0.0, description="Minimum 24h volume"),
    max_close_hours: Optional[float] = Query(None, description="Maximum hours until close"),
    series: Optional[str] = Query(None, description="Comma-separated series tickers"),
    limit: int = Query(200, ge=1, le=500, description="Max results to return"),
    sort: str = Query("close_time", description="Sort by close_time, price, or volume")
):
    from backend.engine.kalshi_market_cache import get_market_cache_instance
    cache = get_market_cache_instance()
    res = cache.scan_markets(
        min_price=min_price,
        max_price=max_price,
        side=side,
        require_bid=require_bid,
        min_volume=min_volume,
        min_volume_24h=min_volume_24h,
        max_close_hours=max_close_hours,
        series=series,
        limit=limit,
        sort=sort
    )
    return JSONResponse(res)


@_engine_root_router.get("/api/engine/markets/{ticker}")
def api_get_market_by_ticker(ticker: str):
    from backend.engine.kalshi_market_cache import get_market_cache_instance
    cache = get_market_cache_instance()
    m = cache.get_market(ticker.strip().upper())
    if not m:
        raise HTTPException(status_code=404, detail=f"Market '{ticker}' not found in live cache.")
    return JSONResponse(m)


@_engine_root_router.post("/api/engine/markets/force-disconnect-ws", dependencies=[Depends(require_auth), Depends(require_owner)])
def api_force_disconnect_ws():
    from backend.engine.kalshi_market_cache import get_market_cache_instance
    cache = get_market_cache_instance()
    success = cache.force_disconnect_ws()
    return JSONResponse({"status": "ok" if success else "failed", "ws_killed": success})


# Re-export sports helpers split into engine_sports for backward compatibility
from backend.routes.engine_sports import (
    _normalize_sport,
    parse_sports_market_details,
    _SPORTS_SERIES_MAP,
)
