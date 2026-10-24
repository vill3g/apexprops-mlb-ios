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

import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional

import requests.exceptions
from fastapi.responses import JSONResponse
from backend.sports_bridge.prediction_client import SportsPredictionClient

logger = logging.getLogger(__name__)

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
from backend.auth.dependencies import (STATIC_DIR, _get_guest_id, caller_has_owner_access, require_auth,
                                       require_bot_control, require_owner)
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
                                     update_user_config)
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

    ticker = panel.get("ticker")
    quotes = dict(panel.get("quotes_at_call") or {})
    live = False
    try:
        from backend.engine.kalshi_market_cache import get_market_cache_instance
        m = get_market_cache_instance().get_market(str(ticker or "").upper()) if ticker else None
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
    }


@_engine_root_router.get("/api/engine/{asset}/gemini/live-dossier")
def api_gemini_live_dossier(asset: str):
    """Returns the latest real-time Gemini Head Trader decision, conviction, and reasoning dossier."""
    a_norm = str(asset or "BTC").upper().strip()
    try:
        from backend.btc.gemini_15m_gate import _MASTER_CACHE, _CACHE_LOCK
        with _CACHE_LOCK:
            # Find the newest entry for this asset
            matches = [v for k, v in _MASTER_CACHE.items() if k[0] == a_norm]
        if not matches:
            # This process may not have made the decision (several servers can run side by side).
            from backend.btc.gemini_15m_gate import LATEST_DECISION_PATH
            if os.path.exists(LATEST_DECISION_PATH):
                with open(LATEST_DECISION_PATH, "r", encoding="utf-8") as f:
                    stored = (json.load(f) or {}).get(a_norm)
                if stored:
                    matches = [stored]
        if matches:
            latest = max(matches, key=lambda v: v.get("timestamp") or v.get("ts") or 0)
            panel = dict(latest.get("panel") or {})
            return JSONResponse(sanitize_btc_json({
                "status": "ok",
                "asset": a_norm,
                "has_decision": True,
                "direction": latest.get("direction"),
                "confidence": latest.get("confidence"),
                "reason": latest.get("reason"),
                "model": latest.get("model"),
                "latency_s": latest.get("latency_s"),
                "timestamp": latest.get("timestamp") or latest.get("ts"),
                "cached": True,
                **panel,
                **_dossier_trade_numbers(a_norm, latest, panel),
            }))
        return JSONResponse({
            "status": "ok",
            "asset": a_norm,
            "has_decision": False,
            "message": "No active Gemini decision yet evaluated for current interval"
        })
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

from pydantic import BaseModel
from backend.database.trade_store import TradeStore
from backend.btc.backtester import run_simulation

def _authenticated_user_id(request: Optional[Request]) -> Optional[int]:
    """The user id proven by the caller's login (JWT), or None."""
    if request is None:
        return None
    req_uid = getattr(request.state, "user_id", None)
    if req_uid:
        try:
            return int(req_uid)
        except (ValueError, TypeError):
            pass
    try:
        from backend.auth.dependencies import _extract_jwt
        from backend.auth.security import decode_jwt_token
        token = _extract_jwt(request)
        if token:
            payload = decode_jwt_token(token)
            if payload and payload.get("user_id"):
                return int(payload["user_id"])
    except Exception:
        pass
    return None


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

@_engine_root_router.get("/api/engine/analytics/equity")
def get_analytics_equity(request: Request):
    user_id = _resolve_user_id(None, request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return JSONResponse(TradeStore.get_equity_curve(user_id))

@_engine_root_router.post("/api/engine/backtest/simulate")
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
    try:
        return JSONResponse(sanitize_btc_json(get_candle_countdown(timeframe=timeframe, asset=asset.upper())))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        logger.error(f"Error in countdown: {e}")
        return JSONResponse({"error": str(e)}, status_code=500)

@router.get("/api/engine/{asset}/kalshi")
def api_btc_kalshi(asset: str):
    """Returns active Kalshi 15M target strike and market odds."""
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

_chart_cache = {}
_chart_cache_lock = threading.Lock()
_CHART_TTL_SEC = 2.0
_CHART_TIMEFRAMES = {"1m", "5m", "15m", "1h", "1d"}


@router.get("/api/engine/{asset}/chart")
def api_chart_candles(asset: str, timeframe: str = "1m", limit: int = 300):
    """Plain OHLCV candles + volume for the users' Lightweight Charts price chart.
    Cached for 2 s so many open dashboards cost one exchange call."""

    tf = str(timeframe).lower()
    if tf not in _CHART_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="timeframe must be 1m, 5m, 15m or 1h")
    limit = max(2, min(int(limit), 500))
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
                        user_mode = str(u.get("trading_mode") or "PAPER").upper()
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
            user_id = getattr(request.state, "user_id", None)
            if user_id:
                from backend.database.models import get_user_by_id
                u = get_user_by_id(user_id)
                if u:
                    u_mode = str(u.get("trading_mode", "")).upper()
                    if u_mode in ["PAPER", "LIVE"]:
                        status["mode"] = u_mode
        return JSONResponse(sanitize_btc_json(status))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError, sqlite3.OperationalError) as e:
        return JSONResponse({"error": str(e), "enabled": False, "mode": "PAPER"}, status_code=500)


@router.post("/api/engine/{asset}/trade/toggle", dependencies=[Depends(require_auth)])
def api_btc_trade_toggle(asset: str, enabled: bool = Query(...), request: Request = None):
    """Toggle auto-trading execution ON or OFF."""
    try:
        user_id = _resolve_user_id(None, request)

        if _is_sports_asset(asset):
            if user_id:
                update_user_ai_enabled(user_id, enabled)
            return JSONResponse({"status": "ok", "success": True, "enabled": enabled, "asset": asset.upper(), "universe": "SPORTS"})

        if _is_investments_asset(asset):
            if user_id:
                update_user_ai_enabled(user_id, enabled)
            return JSONResponse({"status": "ok", "success": True, "enabled": enabled, "asset": asset.upper(), "universe": "INVESTMENTS"})

        if asset.upper() in ACTIVE_PAIRS:

            if enabled:
                start_forex_executor()
            else:
                stop_forex_executor()
            return JSONResponse({"status": "ok", "enabled": enabled})

        is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
        guest_id = None if is_owner else (_get_guest_id(request) if request else None)
        
        target_id = guest_id if guest_id else None
        res = get_auto_executor(asset, guest_id=target_id).set_enabled(enabled)
        
        if user_id:
            update_user_ai_enabled(user_id, enabled)
            
        return JSONResponse(res)
    except Exception as e:
        logger.error(f"[API] Error toggling auto-trade for {asset}: {e}")
        return JSONResponse({"success": False, "error": f"Toggle error: {str(e)}"}, status_code=500)

@router.post("/api/engine/{asset}/trade/mode", dependencies=[Depends(require_auth), Depends(require_bot_control)])
def api_btc_trade_mode(asset: str, mode: str = Query(...), request: Request = None):
    """Switch trading mode between PAPER (simulation) and LIVE (real money)."""
    is_owner = getattr(request.state, "is_owner", False) or (request and caller_has_owner_access(request))
    guest_id = None if is_owner else (_get_guest_id(request) if request else None)
    user_id = _resolve_user_id(None, request)

    if guest_id:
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

    if _is_sports_asset(asset) or _is_investments_asset(asset):
        if user_id:
            from backend.database.models import update_user_trading_mode
            update_user_trading_mode(user_id, mode_clean)
            invalidate_saas_users_cache(user_id)
        return JSONResponse({"status": "ok", "success": True, "mode": mode_clean, "asset": asset.upper()})

    res = get_auto_executor(asset).set_mode(mode_clean)
    if user_id:
        from backend.database.models import update_user_trading_mode
        update_user_trading_mode(user_id, mode_clean)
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
                    user_mode = u.get("trading_mode", "PAPER")
                    user_enabled = bool(u.get("ai_enabled", 1))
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
                user_mode = u.get("trading_mode", ex.mode)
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
                if "ai_enabled" in data:
                    update_user_ai_enabled(user_id, bool(data["ai_enabled"]))
                if update_fields:
                    from backend.database.models import get_db_connection
                    with get_db_connection() as conn:
                        set_clause = ", ".join(f"{k} = ?" for k in update_fields.keys())
                        conn.execute(f"UPDATE users SET {set_clause} WHERE id = ?", list(update_fields.values()) + [user_id])
                        conn.commit()
                invalidate_saas_users_cache(user_id)
            return JSONResponse({"status": "ok", "success": True, "saved": "sports_config"})
        
        if user_id:
            cur_u = get_user_by_id(user_id) or {}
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
            return JSONResponse({"status": "ok", "success": True, "saved": "user_db"})
        
        target_id = guest_id
        ex = get_auto_executor(asset, guest_id=target_id)
        if "ai_settings" in data:
            ex.set_ai_settings(data["ai_settings"])
        else:
            ex.set_ai_settings(data)
        return JSONResponse({"status": "ok", "success": True, "saved": "executor"})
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
        guest_id = _get_guest_id(request) if request else None
        target_id = str(user_id) if user_id else guest_id
        data = await request.json()
        get_auto_executor(asset, guest_id=target_id).set_ai_settings(data)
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
def api_btc_trade_history(asset: str, mode: Optional[str] = None, request: Request = None):
    """Returns list of all historical trades and P&L results."""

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
            all_history = TradeStore.get_all_users_recent_trades(limit=500, mode=mode, user_id=None)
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
            user_history = TradeStore.get_recent_trades(target_user_id, limit=500)
            if mode:
                user_history = [t for t in user_history if str(t.get("mode", "PAPER")).upper() == mode.upper()]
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
    enriched_hist = [enrich_trade_metadata(dict(t)) for t in history]
    return JSONResponse(sanitize_btc_json(enriched_hist[::-1]))

@router.get("/api/engine/{asset}/calibration/drift")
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


@router.get("/api/engine/{asset}/candles")
def api_btc_candles(asset: str, timeframe: str = "15m"):
    """
    Returns formatted candlestick data + indicators + pattern markers + volume series
    for TradingView Lightweight Charts for the selected timeframe.
    """

    
    try:
        asset = str(asset or "BTC").upper().strip()
        is_fx = asset in ACTIVE_PAIRS
        prec = 5 if (is_fx or asset == "DOGE") else 2

        if is_fx:



            df = fetch_forex_candles(asset, timeframe)
            df_ind = add_all_indicators(df)
            fx_analysis = _cached_analyze_forex_pair(asset, timeframe)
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
            df, analysis = get_cached_btc_analysis(asset=asset, timeframe=timeframe)
            df_ind = add_all_indicators(df)

        candles = []
        ema9_data = []
        ema21_data = []
        ema50_data = []
        ema200_data = []
        markers = []

        for i, row in df_ind.iterrows():
            t = int(row["time"])
            candles.append({
                "time": t,
                "open": round(float(row["open"]), prec),
                "high": round(float(row["high"]), prec),
                "low": round(float(row["low"]), prec),
                "close": round(float(row["close"]), prec),
            })

            if not pd.isna(row.get("ema_9", None)):
                ema9_data.append({"time": t, "value": round(float(row["ema_9"]), prec)})
            if not pd.isna(row.get("ema_21", None)):
                ema21_data.append({"time": t, "value": round(float(row["ema_21"]), prec)})
            if not pd.isna(row.get("ema_50", None)):
                ema50_data.append({"time": t, "value": round(float(row["ema_50"]), prec)})
            if not pd.isna(row.get("ema_200", None)):
                ema200_data.append({"time": t, "value": round(float(row["ema_200"]), prec)})

        for j in range(max(0, len(df_ind) - 20), len(df_ind)):
            sub = df_ind.iloc[: j + 1]
            pats = detect_candlestick_patterns(sub)
            if pats:
                p = pats[-1]
                t_pat = int(df_ind.iloc[j]["time"])
                markers.append({
                    "time": t_pat,
                    "position": "belowBar" if p["type"] == "BULLISH" else "aboveBar",
                    "color": "#00e676" if p["type"] == "BULLISH" else "#ff3d57",
                    "shape": "arrowUp" if p["type"] == "BULLISH" else "arrowDown",
                    "text": p["name"],
                })

        if asset in ACTIVE_PAIRS:

            ticker = get_forex_ticker(asset)
        else:
            ticker = get_asset_ticker(asset)
            
        volume_series = format_volume_series(df_ind)
        target_benchmark = analysis.get("target_benchmark", {})

        return JSONResponse(sanitize_btc_json({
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
            "target_benchmark": target_benchmark
        }))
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
    "NFL": ["KXNFLSPREAD", "KXNFLTOTAL", "KXNFLWINS", "KXNFLGAME", "KXNFLTD", "KXNFLPASS", "KXNFLRUSH", "KXNFLREC"],
    "MLB": ["KXMLBGAME", "KXMLBSPREAD", "KXMLBTOTAL", "KXMLBF5", "KXMLBHRR"],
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


@_engine_root_router.get("/api/engine/markets/scan")
@_engine_root_router.get("/markets/scan")
def api_markets_scan(
    min_price: float = Query(0.90, description="Minimum price of ask (0.01 to 0.99)"),
    max_price: float = Query(0.99, description="Maximum price of ask (0.01 to 0.99)"),
    side: str = Query("any", description="Side to filter: any, yes, no"),
    require_bid: int = Query(1, description="Require bid > 0 on qualified side"),
    min_volume: float = Query(1.0, description="Minimum total volume"),
    min_volume_24h: float = Query(0.0, description="Minimum 24h volume"),
    max_close_hours: Optional[float] = Query(None, description="Maximum hours until close"),
    series: Optional[str] = Query(None, description="Comma-separated series tickers"),
    limit: int = Query(200, description="Max results to return"),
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


@_engine_root_router.post("/api/engine/markets/force-disconnect-ws")
def api_force_disconnect_ws():
    from backend.engine.kalshi_market_cache import get_market_cache_instance
    cache = get_market_cache_instance()
    success = cache.force_disconnect_ws()
    return JSONResponse({"status": "ok" if success else "failed", "ws_killed": success})

