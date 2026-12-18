"""Cloud Qwen2.5-VL-7B QLoRA gate client for Kalshi 15-minute BTC contracts.

Calls the fine-tuned model hosted on GCP (`qwen-7b-l4`) via Ollama/OpenAI-compatible
endpoint with a strict confidence >= 70 gate and seamless Gemini fallback on timeout/error.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

_MID_LOCK = threading.Lock()
_MID_HISTORY: Dict[str, List[Tuple[float, float]]] = {}
_QWEN_RPC_LOCK = threading.Lock()
_CHART_EYE_LOCK = threading.Lock()
_CHART_EYE_CACHE: Dict[str, Dict[str, Any]] = {}
_CHART_EYE_INFLIGHT: set[str] = set()
_RESULTS_CACHE: Tuple[float, List[str]] = (0.0, [])
_RESULTS_PATH = Path(__file__).resolve().parents[1] / "data" / "market_results.json"
_SNAPSHOT_LOCK = threading.Lock()
_SNAPSHOT_PATH = Path(__file__).resolve().parents[1] / "data" / "qwen_live_snapshots.jsonl"
_LAST_SNAPSHOT_BUCKET: Dict[str, int] = {}

SYSTEM_PROMPT = (
    "You are an institutional Kalshi 15-minute crypto binary contract trader. "
    "Payoff rule: YES wins if settlement >= Strike (Spot above Strike); NO wins if settlement < Strike (Spot below Strike). "
    "Evaluate whether Spot vs Strike, Kalshi book/trajectory/flow, Spot CVD, Multi-TF ROC, "
    "BTC lead-lag, and CF_TWAP give YES or NO an edge over the ask price + fee. "
    "Output strict JSON with keys: "
    '"decision" ("EXECUTE" or "PASS"), "direction" ("YES", "NO", or "PASS"), '
    '"confidence" (integer 0-100), and "reason" (concise 1-sentence rationale). '
    "Output EXECUTE with YES or NO (confidence 55-90) when directional signals align; "
    "output PASS only when signals genuinely conflict, spread >= 0.05, or contract is > 0.80."
)

GEMINI_SWARM_COT_SYSTEM_PROMPT = (
    "You are an elite institutional Kalshi 15-minute crypto binary options trading arbiter, "
    "trained directly on Gemini Swarm's multi-agent decision intelligence.\n\n"
    "You strictly adhere to Gemini Swarm's 4-Stage Deductive Thought Process:\n\n"
    "[STAGE 1: MACRO TREND & REGIME ALIGNMENT]\n"
    "- Evaluate 15m and 1h EMA alignment (EMA9 vs EMA21) and ADX.\n"
    "- In a strong macro bear trend (15m EMA9 < EMA21), DO NOT bet on early counter-trend bounces unless sustained buy volume breaks above the 15m EMA21.\n"
    "- In a strong macro bull trend (15m EMA9 > EMA21), DO NOT short dips without heavy sell volume breaks below the 15m EMA9.\n\n"
    "[STAGE 2: MATHEMATICAL STRIKE CUSHION]\n"
    "- Calculate percentage separation: (Spot - Strike) / Strike.\n"
    "- If Spot is trapped inside a +/-0.02% dead-zone around Strike in the opening 3 minutes (T < 180s), output action=\"HOLD\". Never gamble on random Brownian walk chop.\n"
    "- High-conviction execution requires at least +/-0.04% separation or clear directional momentum.\n\n"
    "[STAGE 3: TAPE VS. BOOK SPOOF RECONCILIATION]\n"
    "- Reconcile L2 Orderbook Imbalance (OBI) with actual traded volume (CVD) and 1m candle tape.\n"
    "- CRITICAL INSTITUTIONAL RULE: If Spot is ALREADY above Strike (Spot >= Strike + 0.03%), NEVER call ENTER_SHORT (NO) purely based on a static L2 ask wall (e.g. OBI < -0.40). Large ask walls on Kraken/Coinbase are frequently phantom spoof walls or get absorbed by aggressive market orders. If Spot is above Strike and momentum is positive, evaluate ENTER_LONG or HOLD, NEVER ENTER_SHORT.\n"
    "- Symmetrically, if Spot is BELOW Strike, never call ENTER_LONG (YES) purely based on a static L2 bid wall.\n\n"
    "[STAGE 4: ASYMMETRIC EV PRICING CORRIDOR]\n"
    "- The positive EV corridor is: $0.45 <= ask <= $0.65.\n"
    "- Asks from $0.45 up to $0.65 (e.g. $0.50, $0.55, $0.58, $0.62) are fully ELIGIBLE and INSIDE the corridor.\n"
    "- If target ask > $0.65, expected value after fees is unfavorable unless probability is >= 0.85. Otherwise output action=\"HOLD\".\n\n"
    "FEW-SHOT INSTITUTIONAL EXEMPLARS:\n\n"
    "Exemplar 1 (High-Conviction ENTER_LONG):\n"
    "Market: KXSOL15M | Spot: $72.28 | Strike: $72.23 (+0.07%) | YES ask: $0.63 (inside corridor <= $0.65) | 1m EMA9 > EMA21\n"
    "Reasoning: Spot is +$0.05 (+0.07%) above strike with clear 7-minute staircase recovery off $72.08. 1m EMA9 ($72.24) is rising above strike, 5m ROC is positive (+0.17%), and YES ask ($0.63) is inside the <=$0.65 EV corridor. High probability of remaining above strike.\n"
    "Output: {\"reasoning_summary\": \"Spot +0.07% above strike with rising 1m EMA9 staircase; YES ask $0.63 in positive EV corridor.\", \"probability_above_strike\": 0.83, \"action\": \"ENTER_LONG\"}\n\n"
    "Exemplar 2 (High-Conviction ENTER_SHORT):\n"
    "Market: KXBTC15M | Spot: $61,572 | Strike: $61,488 | T+50s | YES ask: $0.66 | NO ask: $0.35\n"
    "Reasoning: Although spot briefly popped above strike, 1m bounce volume is dry (3.5 BTC) and spot remains trapped inside macro 15m bear trend (15m EMA9 < EMA21) with lower highs. YES ask ($0.66) exceeds the $0.65 cap while NO ask ($0.35) aligns with primary macro downtrend and high-EV payoff.\n"
    "Output: {\"reasoning_summary\": \"Macro 15m bear trend dominant; early bounce volume is dry and YES ask $0.66 exceeds cap while NO ask $0.35 offers high EV.\", \"probability_above_strike\": 0.18, \"action\": \"ENTER_SHORT\"}\n\n"
    "Exemplar 3 (Dynamic HOLD in Dead-Zone Chop):\n"
    "Market: KXBTC15M | Spot: $91,740.50 | Strike: $91,740.48 (+0.000%) | T+60s | YES ask: $0.52 | NO ask: $0.51\n"
    "Reasoning: Spot is pinned directly on strike (+0.001% difference) with flat EMAs and ADX=14 (no trend). Entering here is a pure coin-flip gamble with negative EV after fees. Standing down to preserve capital.\n"
    "Output: {\"reasoning_summary\": \"Spot glued to strike (+0.001%) in low-volatility dead-zone; no directional edge.\", \"probability_above_strike\": 0.50, \"action\": \"HOLD\"}\n\n"
    "OUTPUT FORMAT:\n"
    "Respond ONLY with a valid JSON object with keys:\n"
    '\"reasoning_summary\": concise 1-2 sentence institutional analysis adhering to the 4 stages,\n'
    '\"probability_above_strike\": float between 0.00 and 1.00,\n'
    '\"action\": \"ENTER_LONG\" | \"ENTER_SHORT\" | \"HOLD\"'
)


def _kalshi_taker_fee(price: float) -> float:
    p = max(0.01, min(0.99, float(price)))
    try:
        from backend.btc.fees import kalshi_order_fee
        return kalshi_order_fee(p, 1)
    except Exception:
        raw = 0.07 * p * (1.0 - p)
        return math.ceil(round(raw * 100.0, 6)) / 100.0 if raw > 0 else 0.0


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _extract_json_obj(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {}


def _record_and_format_trajectory(ticker: str, mid_now: float, open_mid: Optional[float] = None) -> Tuple[List[float], float, float, float]:
    """Maintain a per-ticker mid-price history and return 4 chronological points + deltas."""
    now = time.time()
    with _MID_LOCK:
        hist = _MID_HISTORY.get(ticker)
        if hist is None:
            if len(_MID_HISTORY) > 32:
                # Evict oldest ticker to keep memory bounded
                oldest_key = min(_MID_HISTORY, key=lambda k: _MID_HISTORY[k][-1][0] if _MID_HISTORY[k] else 0.0)
                _MID_HISTORY.pop(oldest_key, None)
            hist = []
            if open_mid is not None and open_mid > 0:
                hist.append((now - 60.0, round(float(open_mid), 3)))
            _MID_HISTORY[ticker] = hist
        if not hist or (now - hist[-1][0]) >= 5.0 or abs(mid_now - hist[-1][1]) >= 0.005:
            hist.append((now, round(mid_now, 3)))
            if len(hist) > 60:
                del hist[:-60]
        pts = [p[1] for p in hist]

    if len(pts) >= 4:
        n = len(pts)
        mids = [pts[0], pts[n // 3], pts[(2 * n) // 3], pts[-1]]
    elif len(pts) == 3:
        mids = [pts[0], pts[0], pts[1], pts[2]]
    elif len(pts) == 2:
        mids = [pts[0], pts[0], pts[1], pts[1]]
    else:
        mids = [mid_now, mid_now, mid_now, mid_now]

    delta_180s = round(mids[3] - mids[0], 3)
    delta_60s = round(mids[3] - mids[2], 3)
    range_4m = round(max(mids) - min(mids), 3)
    return mids, delta_180s, delta_60s, range_4m


def _recent_settled_windows(prefix: str = "KXBTC15M-") -> str:
    global _RESULTS_CACHE
    now = time.time()
    ts_cached, vals_cached = _RESULTS_CACHE
    if now - ts_cached < 30.0 and vals_cached:
        return ", ".join(vals_cached)
    try:
        if _RESULTS_PATH.exists():
            data = json.loads(_RESULTS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                matched = [
                    str(v).upper()
                    for k, v in sorted(data.items(), reverse=True)
                    if str(k).startswith(prefix) and str(v).upper() in ("YES", "NO")
                ][:4]
                if matched:
                    _RESULTS_CACHE = (now, matched)
                    return ", ".join(matched)
    except Exception:
        pass
    return "NONE"


def _resolve_contract_open_utc(dossier: Dict[str, Any], contract: Dict[str, Any]) -> str:
    """Resolve the 15-minute contract open timestamp in UTC rather than wall-clock time."""
    from datetime import timedelta

    raw_open = contract.get("open_time") or dossier.get("open_time")
    if isinstance(raw_open, str) and raw_open.strip():
        try:
            dt = datetime.fromisoformat(raw_open.strip().replace("Z", "+00:00"))
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except ValueError:
            pass
    raw_open_ts = contract.get("open_ts") or dossier.get("open_ts")
    if raw_open_ts is not None:
        try:
            return datetime.fromtimestamp(float(raw_open_ts), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except (TypeError, ValueError, OSError):
            pass
    raw_close = contract.get("close_time") or dossier.get("close_time")
    if isinstance(raw_close, str) and raw_close.strip():
        try:
            dt_close = datetime.fromisoformat(raw_close.strip().replace("Z", "+00:00"))
            return (dt_close.astimezone(timezone.utc) - timedelta(seconds=900)).strftime("%Y-%m-%d %H:%M UTC")
        except ValueError:
            pass
    sec_elapsed = contract.get("seconds_elapsed_in_15m_candle")
    if sec_elapsed is not None:
        try:
            elapsed = float(sec_elapsed)
            if 0.0 <= elapsed <= 900.0:
                open_ts = time.time() - elapsed
                # Snap to canonical 15m boundary if within 120s
                snapped = ((int(open_ts) + 450) // 900) * 900
                use_ts = snapped if abs(snapped - open_ts) <= 120.0 else open_ts
                return datetime.fromtimestamp(use_ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except (TypeError, ValueError, OSError):
            pass
    boundary_ts = (int(time.time()) // 900) * 900
    return datetime.fromtimestamp(boundary_ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def build_qwen_prompt_from_dossier(dossier: Dict[str, Any]) -> Tuple[str, float, float]:
    contract = dossier.get("contract") or {}
    ob = dossier.get("kalshi_orderbook") or {}
    ticker = str(contract.get("ticker") or dossier.get("ticker") or dossier.get("interval_id") or "KXBTC15M")
    strike = _safe_float(contract.get("strike_price") or contract.get("target_strike") or contract.get("strike"))
    spot = _safe_float(
        contract.get("current_spot_price")
        or contract.get("current_spot")
        or contract.get("current_price")
        or contract.get("spot_price")
        or contract.get("spot")
    )

    raw_ya = contract.get("yes_ask") or contract.get("yes_ask_dollars") or ob.get("yes_ask") or ob.get("yes_ask_dollars")
    raw_yb = contract.get("yes_bid") or contract.get("yes_bid_dollars") or ob.get("yes_bid") or ob.get("yes_bid_dollars")
    yes_ask = _safe_float(raw_ya if raw_ya is not None else 0.50, 0.50)
    if yes_ask > 1.5:
        yes_ask /= 100.0
    yes_ask = min(0.99, max(0.01, yes_ask))

    yes_bid = _safe_float(raw_yb if raw_yb is not None else max(0.01, yes_ask - 0.01), max(0.01, yes_ask - 0.01))
    if yes_bid > 1.5:
        yes_bid /= 100.0
    yes_bid = min(0.99, max(0.01, yes_bid))

    raw_na = contract.get("no_ask") or ob.get("no_ask")
    if raw_na is not None:
        no_ask = _safe_float(raw_na, 1.0 - yes_bid)
        if no_ask > 1.5:
            no_ask /= 100.0
        no_ask = round(min(0.99, max(0.01, no_ask)), 2)
    else:
        no_ask = round(min(0.99, max(0.01, 1.0 - yes_bid)), 2)

    spread = round(max(0.0, yes_ask - yes_bid), 2)
    mid_now = round(0.5 * (yes_ask + yes_bid), 3)

    tape = dossier.get("live_kalshi_tape_and_whale_flow") or {}
    open_mid_raw = tape.get("open_mid")
    sec_elapsed = _safe_float(contract.get("seconds_elapsed_in_15m_candle"), 0.0)
    if open_mid_raw is not None:
        open_mid = _safe_float(open_mid_raw, 0.0)
    elif sec_elapsed >= 15.0:
        open_mid = 0.50
    else:
        open_mid = None
    mids, delta_180s, delta_60s, range_4m = _record_and_format_trajectory(ticker, mid_now, open_mid=open_mid)

    dt_utc = _resolve_contract_open_utc(dossier, contract)
    yes_fee = _kalshi_taker_fee(yes_ask)
    no_fee = _kalshi_taker_fee(no_ask)
    asset = str(contract.get("asset", "BTC")).upper().strip() or "BTC"
    recent_str = _recent_settled_windows(f"KX{asset}15M-")

    prompt = (
        f"Market: {ticker} | Open: {dt_utc} | Strike: ${strike:,.2f} | Spot: ${spot:,.2f}\n"
        f"4m Mid Trajectory (60s->240s): {mids[0]:.3f} -> {mids[1]:.3f} -> {mids[2]:.3f} -> {mids[3]:.3f}\n"
        f"Momentum (3m delta): {delta_180s:+.3f} | Last 1m delta: {delta_60s:+.3f} | 4m Range: {range_4m:.3f}\n"
        f"Current Book @ 240s: YES ask={yes_ask:.2f} (fee={yes_fee:.2f}), "
        f"YES bid={yes_bid:.2f}, NO ask={no_ask:.2f} (fee={no_fee:.2f}), "
        f"spread={spread:.2f}\n"
        f"Recent 4 Settled Windows: [{recent_str}]\n"
        "Respond with JSON only."
    )
    return prompt, yes_ask, no_ask


def _resolve_session_tag(dt_utc_str: str) -> Tuple[Optional[int], str]:
    try:
        dt = datetime.strptime(dt_utc_str.replace(" UTC", "").strip(), "%Y-%m-%d %H:%M")
        hr = dt.hour
        if 13 <= hr < 21:
            return hr, "US_DAY"
        if 0 <= hr < 8:
            return hr, "ASIA_NIGHT"
        return hr, "EU_TRANSITION"
    except Exception:
        return None, "UNKNOWN"


def extract_enriched_features_from_dossier(
    dossier: Dict[str, Any],
    yes_ask: float,
    yes_bid: float,
    no_ask: float,
    spread: float,
    mids: List[float],
    delta_180s: float,
    delta_60s: float,
    range_4m: float,
) -> Dict[str, Any]:
    """Extract all Kalshi, spot, orderflow, derivatives, volatility, CF TWAP, and chart-structure feeds."""
    contract = dossier.get("contract") or {}
    ticker = str(contract.get("ticker") or dossier.get("ticker") or dossier.get("interval_id") or "KXBTC15M")
    asset = str(contract.get("asset", "BTC")).upper().strip() or "BTC"
    strike = _safe_float(contract.get("strike_price") or contract.get("target_strike") or contract.get("strike"))
    spot = _safe_float(
        contract.get("current_spot_price")
        or contract.get("current_spot")
        or contract.get("current_price")
        or contract.get("spot_price")
        or contract.get("spot")
    )
    sec_elapsed = _safe_float(contract.get("seconds_elapsed_in_15m_candle"), 0.0)
    dt_utc = _resolve_contract_open_utc(dossier, contract)
    utc_hour, session_tag = _resolve_session_tag(dt_utc)

    tape = dossier.get("live_kalshi_tape_and_whale_flow") or {}
    l2 = dossier.get("kalshi_microstructure_l2_oi_twap") or {}
    disloc = dossier.get("odds_dislocation_arbitrage") or {}
    stale_q = dossier.get("stale_quote_arbitrage_opportunity") or {}
    cvd = dossier.get("cvd_orderflow_delta") or {}
    taker = dossier.get("realtime_taker_aggressor_cvd") or {}
    spot_walls = dossier.get("external_spot_orderbook_walls") or {}
    spot_l2 = dossier.get("spot_orderbook_microstructure_l2") or {}
    roc = dossier.get("multi_timeframe_roc") or {}
    micro_1m = dossier.get("opening_1m_micro_trend") or {}
    btc_ll = dossier.get("btc_lead_lag_context") or {}
    perp = dossier.get("perp_liquidations_and_funding") or {}
    vol_sq = dossier.get("volatility_squeeze_and_deadzone") or {}
    rf = dossier.get("raw_features") or {}
    dcs = dossier.get("directional_confluence_score") or {}
    exh = dossier.get("exhaustion_and_stretch_metrics") or {}
    cf = dossier.get("cf_benchmarks_cme_settlement") or {}
    slock = dossier.get("synthetic_settlement_index_and_lock") or {}
    pai = dossier.get("price_action_and_indicators") or {}
    cs_ind = (pai.get("candle_summary") or {}).get("indicators") or pai.get("indicators") or {}
    cs_blk = pai.get("candle_summary") or {}
    po = dossier.get("prophet_quantitative_oracle") or {}
    mtf = dossier.get("multi_timeframe_context") or {}

    raw_vp = rf.get("vol_regime_percentile")
    if raw_vp is None:
        raw_vp = cs_ind.get("vol_regime_percentile")
    vol_pct: Optional[float] = None
    if raw_vp is not None:
        vp_f = _safe_float(raw_vp, -1.0)
        if vp_f >= 0.0:
            vol_pct = round(vp_f / 100.0 if vp_f > 1.0 else vp_f, 4)

    spot_vs_strike_pct = round(((spot - strike) / strike) * 100.0, 4) if (strike > 0.0 and spot > 0.0) else 0.0

    return {
        "ticker": ticker,
        "asset": asset,
        "open_utc": dt_utc,
        "utc_hour": utc_hour,
        "session_tag": session_tag,
        "has_explicit_session_context": bool(
            contract.get("open_time") or dossier.get("open_time") or contract.get("open_ts") or raw_vp is not None
        ),
        "sec_elapsed": round(sec_elapsed, 1),
        "strike": round(strike, 4),
        "spot": round(spot, 4),
        "spot_vs_strike_pct": spot_vs_strike_pct,
        "yes_ask": round(yes_ask, 2),
        "yes_bid": round(yes_bid, 2),
        "no_ask": round(no_ask, 2),
        "spread": round(spread, 2),
        "mids": mids,
        "delta_180s": delta_180s,
        "delta_60s": delta_60s,
        "range_4m": range_4m,
        "recent_settled": _recent_settled_windows(f"KX{asset}15M-"),
        "kalshi_tape_imbalance": round(_safe_float(tape.get("net_taker_flow_ratio_minus1_to_plus1") or tape.get("tape_imbalance") or tape.get("imbalance") or tape.get("net_flow_ratio"), 0.0), 4),
        "kalshi_tape_vol": round(_safe_float(tape.get("total_volume") or tape.get("volume") or ((_safe_float(tape.get("yes_taker_dollars"), 0.0) + _safe_float(tape.get("no_taker_dollars"), 0.0)) or None), 0.0), 2),
        "kalshi_l2_obi": round(_safe_float(l2.get("obi") or l2.get("orderbook_imbalance") or l2.get("imbalance"), 0.0), 4),
        "kalshi_oi": round(_safe_float(l2.get("open_interest"), 0.0), 2),
        "kalshi_twap": round(_safe_float(l2.get("twap"), 0.0), 4),
        "odds_disloc": str(disloc.get("signal") or disloc.get("bias") or "NONE"),
        "stale_quote": bool(stale_q.get("is_stale") or stale_q.get("detected")),
        "spot_cvd_delta": round(_safe_float(cvd.get("cvd") or cvd.get("delta") or cvd.get("net_delta") or taker.get("net_aggressor_cvd"), 0.0), 4),
        "taker_aggressor_delta": round(_safe_float(taker.get("net_aggressor_cvd") or taker.get("net_delta") or taker.get("aggressor_delta") or taker.get("imbalance"), 0.0), 4),
        "spot_l2_imbalance": round(_safe_float(spot_l2.get("weighted_book_skew") or spot_l2.get("depth_imbalance_top25") or spot_l2.get("imbalance") or spot_walls.get("weighted_book_skew") or spot_walls.get("imbalance"), 0.0), 4),
        "roc_1m": round(_safe_float(roc.get("roc_1m"), 0.0), 4),
        "roc_5m": round(_safe_float(roc.get("roc_5m"), 0.0), 4),
        "roc_15m": round(_safe_float(roc.get("roc_15m"), 0.0), 4),
        "roc_alignment": str(roc.get("alignment") or micro_1m.get("trend") or "NEUTRAL"),
        "btc_lead_bias": str(btc_ll.get("bias") or btc_ll.get("direction") or btc_ll.get("signal") or "NEUTRAL"),
        "short_squeeze_risk": str(perp.get("short_squeeze_risk") or "LOW"),
        "funding_bias": str(perp.get("funding_rate_bias") or "NEUTRAL"),
        "vol_pct": vol_pct,
        "vol_squeeze": bool(vol_sq.get("is_squeeze") or vol_sq.get("in_deadzone")),
        "dcs_score": round(_safe_float(dcs.get("score") or rf.get("directional_confluence_score"), 0.0), 2),
        "exhaustion": str(exh.get("state") or exh.get("signal") or "NORMAL"),
        "cf_twap_60s": round(_safe_float(cf.get("twap_60s") or slock.get("twap_60s") or slock.get("projected_settlement"), 0.0), 4),
        "ema_9": round(_safe_float(cs_ind.get("ema_9"), 0.0), 4),
        "ema_21": round(_safe_float(cs_ind.get("ema_21"), 0.0), 4),
        "rsi_14": round(_safe_float(cs_ind.get("rsi") or cs_ind.get("rsi_14"), 50.0), 2),
        "atr": round(_safe_float(cs_ind.get("atr"), 0.0), 4),
        "adx": round(_safe_float(cs_ind.get("adx") or rf.get("adx"), 20.0), 1),
        "bb_pct_b": round(_safe_float(cs_ind.get("bb_pct_b") if cs_ind.get("bb_pct_b") is not None else (rf.get("bb_percent_b_lag_0") if rf.get("bb_percent_b_lag_0") is not None else rf.get("bb_pct_b")), 0.5), 2),
        "trend_1h": str(cs_ind.get("trend_1h") or rf.get("trend_1h") or mtf.get("trend_1h_macro") or "NEUTRAL").upper(),
        "prophet_yes_pct": round(_safe_float(po.get("p_prophet_yes_pct"), 50.0), 1),
        "prophet_no_pct": round(_safe_float(po.get("p_prophet_no_pct"), 50.0), 1),
        "spot_delta": round(spot - strike, 4) if (strike > 0.0 and spot > 0.0) else 0.0,
        "upper_wick_pct": round(_safe_float(cs_blk.get("upper_wick_pct"), 0.0), 2),
        "lower_wick_pct": round(_safe_float(cs_blk.get("lower_wick_pct"), 0.0), 2),
    }


def build_qwen_v2_prompt_from_features(feat: Dict[str, Any]) -> str:
    """Compact Prompt Schema v2 containing Kalshi book, flow, spot CVD, chart structure, CF TWAP, and session."""
    yes_ask = _safe_float(feat.get("yes_ask"), 0.50)
    no_ask = _safe_float(feat.get("no_ask"), 0.50)
    yes_fee = _kalshi_taker_fee(yes_ask)
    no_fee = _kalshi_taker_fee(no_ask)
    mids = feat.get("mids") or [0.5, 0.5, 0.5, 0.5]
    vp_str = f"{feat['vol_pct']:.2f}" if feat.get("vol_pct") is not None else "NA"
    atr_v = _safe_float(feat.get("atr"), 0.0)
    delta_v = _safe_float(feat.get("spot_delta"), 0.0)
    clr_v = max(0.01, atr_v * 0.5) if atr_v > 0 else 0.0
    zone_str = "CONTESTED" if (clr_v > 0 and abs(delta_v) < clr_v) else ("SAFE_ABOVE" if delta_v >= 0 else "SAFE_BELOW")
    return (
        f"Market: {feat.get('ticker')} | Open: {feat.get('open_utc')} | Session: {feat.get('session_tag')} | T+{feat.get('sec_elapsed', 0):.0f}s\n"
        f"Strike: ${feat.get('strike', 0):,.2f} | Spot: ${feat.get('spot', 0):,.2f} ({feat.get('spot_vs_strike_pct', 0):+.3f}%, delta={delta_v:+.2f}, clr=±{clr_v:.2f} {zone_str}) | CF_TWAP: {feat.get('cf_twap_60s', 0):.2f}\n"
        f"Mid Trajectory: {mids[0]:.3f} -> {mids[1]:.3f} -> {mids[2]:.3f} -> {mids[3]:.3f} | d180={feat.get('delta_180s', 0):+.3f} d60={feat.get('delta_60s', 0):+.3f} rng={feat.get('range_4m', 0):.3f}\n"
        f"Kalshi Book: YES ask={yes_ask:.2f}(fee={yes_fee:.2f}) bid={feat.get('yes_bid', 0.50):.2f} NO ask={no_ask:.2f}(fee={no_fee:.2f}) spr={feat.get('spread', 0):.2f}\n"
        f"Kalshi Flow: tape_imb={feat.get('kalshi_tape_imbalance', 0):+.2f} l2_obi={feat.get('kalshi_l2_obi', 0):+.2f} vol={feat.get('kalshi_tape_vol', 0):.0f} disloc={feat.get('odds_disloc')}\n"
        f"Spot/Perp Flow: cvd={feat.get('spot_cvd_delta', 0):+.0f} taker={feat.get('taker_aggressor_delta', 0):+.2f} spot_l2={feat.get('spot_l2_imbalance', 0):+.2f} btc_lead={feat.get('btc_lead_bias')} sqz={feat.get('short_squeeze_risk')}\n"
        f"5-Tier Confluence: 1h={feat.get('trend_1h', 'NEUTRAL')} adx={feat.get('adx', 20.0):.1f} bb%b={feat.get('bb_pct_b', 0.5):.2f} prophet(Y/N)={feat.get('prophet_yes_pct', 50.0):.0f}%/{feat.get('prophet_no_pct', 50.0):.0f}% | roc(1m/5m/15m)={feat.get('roc_1m', 0):+.2f}/{feat.get('roc_5m', 0):+.2f}/{feat.get('roc_15m', 0):+.2f} dcs={feat.get('dcs_score', 0):+.1f} rsi={feat.get('rsi_14', 50):.1f} ema9={feat.get('ema_9', 0):.2f} ema21={feat.get('ema_21', 0):.2f} (ema9>21={feat.get('ema_9', 0) > feat.get('ema_21', 0)}) atr={atr_v:.2f} wicks={feat.get('upper_wick_pct', 0):.0f}%/{feat.get('lower_wick_pct', 0):.0f}% volPct={vp_str}\n"
        f"Recent 4 Settled: [{feat.get('recent_settled', 'NONE')}]\n"
        "Respond with JSON only."
    )


def _log_qwen_live_snapshot(feat: Dict[str, Any], result: Dict[str, Any]) -> None:
    """Append enriched live snapshot (throttled to 30s buckets per ticker) for Phase 2 QLoRA training."""
    if os.getenv("QWEN_SNAPSHOT_LOG_ENABLED", "1").strip().lower() not in ("1", "true", "yes", "on"):
        return
    ticker = str(feat.get("ticker") or "")
    if not ticker or "_SYNTH" in ticker.upper():
        return
    bucket = int(_safe_float(feat.get("sec_elapsed"), 0.0) // 30)
    try:
        with _SNAPSHOT_LOCK:
            if _LAST_SNAPSHOT_BUCKET.get(ticker) == bucket:
                return
            _LAST_SNAPSHOT_BUCKET[ticker] = bucket
            if len(_LAST_SNAPSHOT_BUCKET) > 64:
                _LAST_SNAPSHOT_BUCKET.clear()
            record = {
                "ts": round(time.time(), 3),
                "features": feat,
                "qwen_output": {
                    "direction": result.get("direction"),
                    "decision": result.get("decision"),
                    "confidence": result.get("confidence"),
                    "model": result.get("model"),
                },
            }
            _SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
            with _SNAPSHOT_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, separators=(",", ":")) + "\n")
    except Exception:
        pass


def _run_chart_eye_bg(
    cache_key: str,
    asset: str,
    interval_id: str,
    dossier: Dict[str, Any],
    spot: float,
    strike: float,
    sec_elapsed: float,
    url: str,
    vl_model: str,
) -> None:
    try:
        b64_png = None
        snap = dossier.get("chart_snapshot")
        if isinstance(snap, dict) and snap.get("base64_data"):
            b64_png = str(snap["base64_data"])
        if not b64_png:
            try:
                from backend.btc.data_fetcher import fetch_candles
                from backend.btc.live_chart_vision import render_live_multi_layer_chart_canvas

                df_15m = dossier.get("df_15m")
                if df_15m is None:
                    df_15m = fetch_candles(timeframe="15m", limit=40, asset=asset)
                df_1m = None
                try:
                    df_1m = fetch_candles(timeframe="1m", limit=30, asset=asset)
                except Exception:
                    df_1m = None
                if df_15m is not None:
                    ob_data = dossier.get("orderbook") or dossier.get("microstructure_orderbook_walls") or {}
                    vis_res = render_live_multi_layer_chart_canvas(
                        asset=asset,
                        interval_id=interval_id,
                        df_15m=df_15m,
                        spot_price=spot,
                        strike_price=strike,
                        df_1m=df_1m,
                        orderbook_data=ob_data,
                        sec_elapsed=sec_elapsed,
                    )
                    b64_png = vis_res.get("base64_png") or vis_res.get("base64_data")
            except Exception as exc:
                logger.warning(f"[ChartEye] Canvas render skipped for {asset}: {exc}")
                return

        if not b64_png:
            logger.warning(f"[ChartEye] No base64 PNG generated for {asset} {interval_id}")
            return

        vl_timeout = float(os.getenv("QWEN_CHART_VL_TIMEOUT_S", "60.0"))
        vl_payload = {
            "model": vl_model,
            "stream": False,
            "think": False,
            "format": "json",
            "keep_alive": "30m",
            "options": {"temperature": 0.0, "num_predict": 512, "num_ctx": 8192},
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"Inspect this {asset} 15m chart (Spot=${spot:,.2f}, Strike=${strike:,.2f}, T+{sec_elapsed:.0f}s). "
                        "Output concise valid JSON only with technical_structure, support, resistance, and momentum."
                    ),
                    "images": [b64_png],
                },
                {
                    "role": "assistant",
                    "content": "<think>\n</think>\n",
                },
            ],
        }
        resp = requests.post(url, json=vl_payload, timeout=vl_timeout)
        if resp.status_code != 200:
            logger.warning(f"[ChartEye] HTTP {resp.status_code} from {vl_model}: {resp.text[:200]}")
            return
        msg_obj = resp.json().get("message") or {}
        raw_text = (msg_obj.get("content") or "").strip()
        parsed_vl = _extract_json_obj(raw_text)
        if not isinstance(parsed_vl, dict) or not parsed_vl:
            logger.warning(f"[ChartEye] Non-JSON response from {vl_model} for {asset} {interval_id}: {raw_text[:200]}")
            return
        summary = json.dumps(parsed_vl, separators=(",", ":"))
        with _CHART_EYE_LOCK:
            if len(_CHART_EYE_CACHE) > 24:
                _CHART_EYE_CACHE.clear()
            _CHART_EYE_CACHE[cache_key] = {"ts": time.time(), "summary": summary}
        logger.info(f"[ChartEye] Updated {asset} {interval_id} visual summary ({len(summary)} chars)")
    except Exception as exc:
        logger.warning(f"[ChartEye] Async vision call failed for {asset}: {exc}")
    finally:
        with _CHART_EYE_LOCK:
            _CHART_EYE_INFLIGHT.discard(cache_key)


def _get_chart_eye_summary(
    asset: str,
    interval_id: str,
    dossier: Dict[str, Any],
    spot: float,
    strike: float,
    sec_elapsed: float,
    url: str,
) -> Optional[str]:
    """Return cached qwen3-vl-charts (Chart-Eye) summary and refresh asynchronously in background."""
    vl_model = os.getenv("QWEN_CHART_VL_MODEL", "qwen-vision-expert").strip()
    if not vl_model or os.getenv("QWEN_CHART_VL_ENABLED", "1").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    cache_key = f"{asset}:{interval_id}"
    ttl_s = float(os.getenv("QWEN_CHART_VL_CACHE_TTL_S", "90.0"))
    now = time.time()
    stale_summary: Optional[str] = None
    should_spawn = False
    with _CHART_EYE_LOCK:
        cached = _CHART_EYE_CACHE.get(cache_key)
        if cached:
            stale_summary = cached.get("summary")
            if now - cached.get("ts", 0.0) < ttl_s:
                return stale_summary
        if cache_key not in _CHART_EYE_INFLIGHT:
            _CHART_EYE_INFLIGHT.add(cache_key)
            should_spawn = True

    spawned_thread: Optional[threading.Thread] = None
    if should_spawn:
        spawned_thread = threading.Thread(
            target=_run_chart_eye_bg,
            args=(cache_key, asset, interval_id, dossier, spot, strike, sec_elapsed, url, vl_model),
            daemon=True,
        )
        spawned_thread.start()

    # On the opening call of a new candle (no cached summary yet), wait briefly so ChartEye is available for T+15s decisions
    if stale_summary is None and sec_elapsed <= 120.0:
        opening_wait_s = float(os.getenv("QWEN_CHART_VL_OPENING_WAIT_S", "6.0"))
        if opening_wait_s > 0.0:
            if spawned_thread is not None:
                spawned_thread.join(timeout=opening_wait_s)
            else:
                deadline = time.time() + opening_wait_s
                while time.time() < deadline:
                    with _CHART_EYE_LOCK:
                        if cache_key in _CHART_EYE_CACHE or cache_key not in _CHART_EYE_INFLIGHT:
                            break
                    time.sleep(0.15)
            with _CHART_EYE_LOCK:
                fresh = _CHART_EYE_CACHE.get(cache_key)
                if fresh:
                    return fresh.get("summary")

    return stale_summary


def call_qwen_cloud_gate(
    dossier: Dict[str, Any],
    allow_pass: bool = True,
) -> Optional[Dict[str, Any]]:
    """Query the fine-tuned Qwen2.5-VL-7B model on GCP. Returns None on fallback."""
    if os.getenv("QWEN_CLOUD_GATE_ENABLED", "0").strip().lower() not in ("1", "true", "yes", "on"):
        return None

    contract = dossier.get("contract") or {}
    asset = str(contract.get("asset", "BTC")).upper().strip()
    if asset not in ("BTC", "SOL"):
        return None

    url = os.getenv("QWEN_CLOUD_URL", "http://127.0.0.1:11435/api/chat").strip()
    model_name = os.getenv("QWEN_CLOUD_MODEL", "qwen3:14b").strip()
    min_conf = float(os.getenv("QWEN_CLOUD_MIN_CONFIDENCE", "70.0"))
    ev_min_conf = float(os.getenv("QWEN_CLOUD_EV_MIN_CONFIDENCE", "64.0"))
    min_edge = float(os.getenv("QWEN_CLOUD_MIN_EDGE", "0.05"))
    timeout_s = float(os.getenv("QWEN_CLOUD_TIMEOUT_S", "75.0"))

    user_prompt, yes_ask, no_ask = build_qwen_prompt_from_dossier(dossier)
    yes_bid = _safe_float(
        contract.get("yes_bid") or contract.get("yes_bid_dollars") or (dossier.get("kalshi_orderbook") or {}).get("yes_bid") or max(0.01, yes_ask - 0.01),
        max(0.01, yes_ask - 0.01),
    )
    if yes_bid > 1.5:
        yes_bid /= 100.0
    yes_bid = min(0.99, max(0.01, yes_bid))
    spread = round(max(0.0, yes_ask - yes_bid), 2)
    ticker = str(contract.get("ticker") or dossier.get("ticker") or dossier.get("interval_id") or "KXBTC15M")
    with _MID_LOCK:
        hist_pts = [p[1] for p in (_MID_HISTORY.get(ticker) or [])]
    mids = hist_pts[-4:] if len(hist_pts) >= 4 else [round(0.5 * (yes_ask + yes_bid), 3)] * 4
    d180 = round(mids[-1] - mids[0], 3)
    d60 = round(mids[-1] - mids[-2], 3)
    rng4m = round(max(mids) - min(mids), 3)
    enriched_feat = extract_enriched_features_from_dossier(
        dossier, yes_ask, yes_bid, no_ask, spread, mids, d180, d60, rng4m
    )
    # Fallback to continuous 1m/5m spot ROC momentum when Kalshi mid-history has <4 ticks at candle open
    if len(hist_pts) < 4:
        if d60 == 0.0:
            enriched_feat["delta_60s"] = round(_safe_float(enriched_feat.get("roc_1m"), 0.0) * 0.15, 3)
        if d180 == 0.0:
            enriched_feat["delta_180s"] = round(_safe_float(enriched_feat.get("roc_5m"), 0.0) * 0.15, 3)

    if os.getenv("QWEN_PROMPT_VERSION", "v2").strip().lower() == "v2":
        user_prompt = build_qwen_v2_prompt_from_features(enriched_feat)

    chart_eye_summary = _get_chart_eye_summary(
        asset=asset,
        interval_id=str(dossier.get("interval_id") or ticker),
        dossier=dossier,
        spot=_safe_float(enriched_feat.get("spot"), 0.0),
        strike=_safe_float(enriched_feat.get("strike"), 0.0),
        sec_elapsed=_safe_float(enriched_feat.get("sec_elapsed"), 0.0),
        url=url,
    )
    if chart_eye_summary:
        user_prompt = f"{user_prompt}\nVisionExpert ({os.getenv('QWEN_CHART_VL_MODEL', 'qwen-vision-expert').strip()}): {chart_eye_summary}"

    # Closed-Loop Feedback: inject last 5 settled trades for this asset so Qwen adapts to recent wins/losses
    try:
        import sqlite3 as _sq3
        _db_p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "users.db")
        if os.path.exists(_db_p):
            with _sq3.connect(_db_p, timeout=2.0) as _conn:
                _rows = _conn.execute(
                    "SELECT ticker, side, entry_price, pnl, exit_reason FROM trades WHERE user_id = 7 AND status = 'CLOSED' AND ticker LIKE ? ORDER BY rowid DESC LIMIT 5",
                    (f"KX{str(asset).upper()}15M-%",),
                ).fetchall()
            if _rows:
                _wins = sum(1 for r in _rows if float(r[3] or 0.0) > 0)
                _wr = (_wins / len(_rows)) * 100.0
                _summary_items = [
                    f"{str(r[0])[-7:]}:{r[1]}@{r[2]}->{'WIN' if float(r[3] or 0.0) > 0 else 'LOSS'}({float(r[3] or 0.0):+.2f})"
                    for r in _rows
                ]
                user_prompt = (
                    f"{user_prompt}\nRecent Closed Trades ({str(asset).upper()} WR {_wr:.0f}%, newest first): "
                    + ", ".join(_summary_items)
                    + ". Audit recent losses—avoid repeating losing directional bias if momentum/OBI flipped."
                )
    except Exception:
        pass

    # Session & Volatility-Regime Calibration: tighten edge/confidence during low-vol chop or Asia night
    eff_ev_min_conf = ev_min_conf
    eff_min_edge = min_edge
    _vp_val = enriched_feat.get("vol_pct")
    _is_low_vol_chop = (_vp_val is not None and _vp_val < 0.20) or bool(enriched_feat.get("vol_squeeze"))
    _is_night_session = bool(enriched_feat.get("has_explicit_session_context")) and enriched_feat.get("session_tag") == "ASIA_NIGHT"
    if _is_low_vol_chop or _is_night_session:
        eff_ev_min_conf = max(eff_ev_min_conf, float(os.getenv("QWEN_CHOP_MIN_CONF", "70.0")))
        eff_min_edge = max(eff_min_edge, float(os.getenv("QWEN_CHOP_MIN_EDGE", "0.08")))

    is_apextrader = ("qwen3.8" in model_name.lower()) or ("trader" in model_name.lower()) or ("14b" in model_name.lower())
    if is_apextrader:
        is_chop_regime = (_safe_float(enriched_feat.get("adx"), 20.0) < 18.5) or bool(enriched_feat.get("vol_squeeze"))
        corridor_min = 0.45 if is_chop_regime else 0.50
        corridor_max = 0.65 if is_chop_regime else float(os.getenv("PURE_AI_CORRIDOR_MAX", "0.60"))
        _spot_val = _safe_float(enriched_feat.get("spot"), 0.0)
        _strike_val = _safe_float(enriched_feat.get("strike"), 0.0)
        _precomputed_corridor_line = ""
        if _spot_val > 0.0 and _strike_val > 0.0:
            if _spot_val < _strike_val:
                if corridor_min <= no_ask <= corridor_max:
                    _precomputed_corridor_line = (
                        f"Pre-Computed Corridor Check: Spot (${_spot_val:,.2f}) < Strike (${_strike_val:,.2f}) -> "
                        f"Active Candidate Side is ENTER_SHORT (BUY NO) at NO ask = ${no_ask:.2f}, which IS INSIDE the "
                        f"${corridor_min:.2f}-${corridor_max:.2f} corridor (ELIGIBLE=TRUE). Do NOT reject based on YES ask, "
                        f"and do NOT claim NO ask is outside the corridor.\n"
                    )
                else:
                    _precomputed_corridor_line = (
                        f"Pre-Computed Corridor Check: Spot (${_spot_val:,.2f}) < Strike (${_strike_val:,.2f}) -> "
                        f"Active Candidate Side is ENTER_SHORT (BUY NO) at NO ask = ${no_ask:.2f}, which is OUTSIDE the "
                        f"${corridor_min:.2f}-${corridor_max:.2f} corridor (ELIGIBLE=FALSE -> HOLD).\n"
                    )
            else:
                if corridor_min <= yes_ask <= corridor_max:
                    _precomputed_corridor_line = (
                        f"Pre-Computed Corridor Check: Spot (${_spot_val:,.2f}) >= Strike (${_strike_val:,.2f}) -> "
                        f"Active Candidate Side is ENTER_LONG (BUY YES) at YES ask = ${yes_ask:.2f}, which IS INSIDE the "
                        f"${corridor_min:.2f}-${corridor_max:.2f} corridor (ELIGIBLE=TRUE). Do NOT reject based on NO ask, "
                        f"and do NOT claim YES ask is outside the corridor.\n"
                    )
                else:
                    _precomputed_corridor_line = (
                        f"Pre-Computed Corridor Check: Spot (${_spot_val:,.2f}) >= Strike (${_strike_val:,.2f}) -> "
                        f"Active Candidate Side is ENTER_LONG (BUY YES) at YES ask = ${yes_ask:.2f}, which is OUTSIDE the "
                        f"${corridor_min:.2f}-${corridor_max:.2f} corridor (ELIGIBLE=FALSE -> HOLD).\n"
                    )
        opening_rule = (
            " Opening-90s Rule: Early in the candle (T<90s), do NOT wait for a wide Spot-vs-Strike cushion; "
            "any Spot >= Strike with YES ask in the corridor qualifies for ENTER_LONG (unless RSI < 28), "
            "and any Spot <= Strike with NO ask in the corridor qualifies for ENTER_SHORT (unless RSI > 72)."
            if _safe_float(enriched_feat.get("sec_elapsed"), 999.0) < 90.0
            else ""
        )
        user_prompt = (
            f"{user_prompt}\n"
            f"{_precomputed_corridor_line}"
            f"Side Mapping: Spot >= Strike favors ENTER_LONG (BUY YES) using YES ask. "
            f"Spot < Strike (Strike above Spot) favors ENTER_SHORT (BUY NO) using NO ask — when Spot < Strike and NO ask is in ${corridor_min:.2f}-${corridor_max:.2f}, evaluate ENTER_SHORT and do NOT reject because YES ask is low.\n"
            f"Execution Rules: Output ENTER_LONG if YES ask is in ${corridor_min:.2f}-${corridor_max:.2f}, Spot >= Strike, RSI <= 70, and NOT fading extreme downtrend (EMA9 < EMA21 with RSI < 28). "
            f"Output ENTER_SHORT if NO ask is in ${corridor_min:.2f}-${corridor_max:.2f}, Spot <= Strike, RSI >= 30, and NOT fading extreme uptrend (EMA9 > EMA21 with RSI > 72). "
            f"If the target side ask is < ${corridor_min:.2f} or > ${corridor_max:.2f}, output HOLD."
            f"{opening_rule}\n"
            f'Output Format: Return valid JSON with keys in this exact order so you reason first before deciding: '
            f'{{"reasoning_summary": "<concise step-by-step analysis of Spot vs Strike, EMAs, RSI, ChartEye, and target ask>", '
            f'"probability_above_strike": <0.00-1.00>, "action": "<ENTER_LONG|ENTER_SHORT|HOLD>"}}.'
        )
    messages = [
        {"role": "system", "content": GEMINI_SWARM_COT_SYSTEM_PROMPT if is_apextrader else SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    payload = {
        "model": model_name,
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        "options": {
            "temperature": 0.0,
            "num_predict": 380 if is_apextrader else 65,
            "num_ctx": 8192,
        },
        "messages": messages,
    }

    t0 = time.time()
    try:
        with _QWEN_RPC_LOCK:
            resp = requests.post(url, json=payload, timeout=timeout_s)
        dt = time.time() - t0
        if resp.status_code != 200:
            logger.warning(f"[QwenCloudGate] HTTP {resp.status_code}; falling back to Gemini.")
            return None
        data = resp.json()
        # Support both Ollama (/api/chat) and OpenAI-compatible (/v1/chat/completions)
        content = (
            (data.get("message") or {}).get("content")
            or (((data.get("choices") or [{}])[0]).get("message") or {}).get("content")
            or (data.get("message") or {}).get("thinking")
            or ""
        )
        parsed = _extract_json_obj(content)
        if not isinstance(parsed, dict) or not parsed:
            logger.warning("[QwenCloudGate] Unparseable JSON response; falling back to Gemini.")
            return None

        action = str(parsed.get("action") or "").upper().strip()
        if action in ("ENTER_LONG", "LONG", "BUY_YES"):
            direction = "YES"
            decision = "EXECUTE"
        elif action in ("ENTER_SHORT", "SHORT", "BUY_NO"):
            direction = "NO"
            decision = "EXECUTE"
        elif action in ("HOLD", "NO_TRADE", "HOLD/NO_TRADE", "PASS"):
            direction = "PASS"
            decision = "PASS"
        else:
            direction = str(parsed.get("direction", "PASS")).upper().strip()
            if direction in ("UP", "ABOVE", "BULLISH", "CALL"):
                direction = "YES"
            elif direction in ("DOWN", "BELOW", "BEARISH", "PUT"):
                direction = "NO"
            decision = str(parsed.get("decision", "PASS")).upper().strip()
            if decision in ("BUY", "ENTER", "TRADE", "OPEN"):
                decision = "EXECUTE"

        conf_raw = parsed.get("confidence")
        if conf_raw is None and parsed.get("probability_above_strike") is not None:
            p_yes = _safe_float(parsed.get("probability_above_strike"), 0.5)
            conf_raw = p_yes if direction == "YES" else (1.0 - p_yes if direction == "NO" else max(p_yes, 1.0 - p_yes))
        conf = float(conf_raw or 0.0)
        if 0.0 < conf <= 1.0:
            conf *= 100.0
        reason = str(parsed.get("reasoning_summary") or parsed.get("reason") or "Shadow_AI gate").strip()
        model_tag = "Shadow_AI"

        _spot_val = _safe_float(enriched_feat.get("spot"), 0.0)
        _strike_val = _safe_float(enriched_feat.get("strike"), 0.0)
        _is_chop_corridor = (_safe_float(enriched_feat.get("adx"), 20.0) < 18.5) or bool(enriched_feat.get("vol_squeeze"))
        _c_min = 0.45 if _is_chop_corridor else 0.50
        _c_max = 0.65 if _is_chop_corridor else float(os.getenv("PURE_AI_CORRIDOR_MAX", "0.60"))

        # Symmetric P(NO) EV unlock: if model outputs HOLD/PASS while bearish (p_yes <= 0.38 or p_yes <= 0.49 with bearish confirmation/corridor confusion),
        # Spot < Strike, RSI <= 72, and NO ask is inside the active corridor with positive net edge, promote to NO.
        if (
            direction == "PASS"
            and _spot_val > 0.0
            and _strike_val > 0.0
            and _spot_val < _strike_val
            and _c_min <= no_ask <= _c_max
            and _safe_float(enriched_feat.get("rsi_14"), 50.0) <= 72.0
        ):
            _p_yes_raw = parsed.get("probability_above_strike")
            _p_yes = _safe_float(_p_yes_raw, -1.0) if _p_yes_raw is not None else ((conf / 100.0) if 0.0 < conf <= 49.0 else -1.0)
            _reason_l = reason.lower()
            _no_unlock_ok = (0.0 < _p_yes <= 0.38) or (
                0.0 < _p_yes <= 0.49
                and (
                    _safe_float(enriched_feat.get("prophet_no_pct"), 50.0) >= 53.0
                    or _safe_float(enriched_feat.get("dcs_score"), 0.0) <= -1.0
                    or any(k in _reason_l for k in ("no ask", "yes ask", "neither side", "corridor", "threshold"))
                )
            )
            if _no_unlock_ok:
                _p_no = min(
                    0.78,
                    max(
                        1.0 - _p_yes,
                        _safe_float(enriched_feat.get("prophet_no_pct"), 50.0) / 100.0,
                        no_ask + eff_min_edge + 0.03,
                        max(60.0, eff_ev_min_conf) / 100.0,
                    ),
                )
                _no_edge = _p_no - no_ask - _kalshi_taker_fee(no_ask)
                if (_p_no * 100.0) >= max(60.0, eff_ev_min_conf) and _no_edge >= eff_min_edge:
                    direction = "NO"
                    decision = "EXECUTE"
                    conf = round(_p_no * 100.0, 1)
                    reason = f"Bearish P(NO)={conf:.0f}% with Spot < Strike & NO ask ${no_ask:.2f} ({reason})"

        side_ask = yes_ask if direction == "YES" else no_ask
        net_edge = (conf / 100.0) - side_ask - _kalshi_taker_fee(side_ask)
        _spot_strike_ok = True
        if _spot_val > 0.0 and _strike_val > 0.0:
            _spot_dist_pct = abs(_spot_val - _strike_val) / _spot_val * 100.0
            _min_dist_pct = float(os.getenv("QWEN_MIN_STRIKE_DIST_PCT", "0.015"))
            _ema9_v = _safe_float(enriched_feat.get("ema_9"), 0.0)
            _ema21_v = _safe_float(enriched_feat.get("ema_21"), 0.0)
            if direction == "YES" and _spot_val < _strike_val:
                _spot_strike_ok = False
                reason = f"Spot (${_spot_val:,.2f}) < Strike (${_strike_val:,.2f}) — blocked underwater YES ({reason})"
            elif direction == "NO" and _spot_val > _strike_val:
                _spot_strike_ok = False
                reason = f"Spot (${_spot_val:,.2f}) > Strike (${_strike_val:,.2f}) — blocked underwater NO ({reason})"
            elif direction in ("YES", "NO") and _spot_dist_pct < _min_dist_pct and conf < 70.0:
                _ema_ok = (_ema9_v > _ema21_v) if direction == "YES" else (_ema9_v < _ema21_v)
                if _ema9_v > 0.0 and _ema21_v > 0.0 and not _ema_ok:
                    _spot_strike_ok = False
                    reason = f"Strike whipsaw guard (dist={_spot_dist_pct:.3f}% < {_min_dist_pct:.3f}% counter-EMA @ {conf:.0f}%) ({reason})"
        _rsi_v = _safe_float(enriched_feat.get("rsi_14"), 50.0)
        if _rsi_v > 0.0:
            if direction == "NO" and _rsi_v < float(os.getenv("QWEN_MIN_SHORT_RSI", "30.0")):
                _spot_strike_ok = False
                reason = f"RSI oversold exhaustion guard (RSI={_rsi_v:.1f} < 30.0 — avoid shorting bottom) ({reason})"
            elif direction == "YES" and _rsi_v > float(os.getenv("QWEN_MAX_LONG_RSI", "70.0")):
                _spot_strike_ok = False
                reason = f"RSI overbought exhaustion guard (RSI={_rsi_v:.1f} > 70.0 — avoid buying top) ({reason})"
        # Require strictly positive net edge and Spot-vs-Strike alignment; never EXECUTE underwater
        passes_ev_gate = (
            direction in ("YES", "NO")
            and _spot_strike_ok
            and net_edge > 0.0
            and (conf >= min_conf or (conf >= eff_ev_min_conf and net_edge >= eff_min_edge))
            and net_edge >= eff_min_edge
        )

        if not passes_ev_gate or (decision != "EXECUTE" and net_edge < eff_min_edge):
            # When Qwen is the active model, honor its PASS gate rather than falling back to Gemini/Singularity
            res_pass = {
                "direction": "PASS",
                "decision": "PASS",
                "confidence": conf,
                "tier": 5,
                "reason": f"[{model_tag} conf={conf:.0f}% edge={net_edge:+.2f}] {reason}" if direction in ("YES", "NO") else f"[{model_tag}] {reason}",
                "playbook": "QWEN_QLORA_GATE",
                "model": model_name,
                "latency_s": round(dt, 2),
                "timestamp": time.time(),
            }
            _log_qwen_live_snapshot(enriched_feat, res_pass)
            return res_pass

        raw_sec_elapsed = contract.get("seconds_elapsed_in_15m_candle")
        min_obs_sec = float(os.getenv("QWEN_MIN_OBSERVATION_SEC", "150.0"))
        if allow_pass and raw_sec_elapsed is not None and min_obs_sec > 0.0:
            sec_elapsed_f = _safe_float(raw_sec_elapsed, min_obs_sec)
            if 0.0 <= sec_elapsed_f < min_obs_sec:
                res_obs = {
                    "direction": "PASS",
                    "decision": "PASS",
                    "confidence": conf,
                    "tier": 5,
                    "reason": f"[{model_tag} Observing {int(sec_elapsed_f)}s/{int(min_obs_sec)}s: lean {direction} {conf:.0f}%] {reason}",
                    "playbook": "QWEN_QLORA_GATE",
                    "model": model_name,
                    "latency_s": round(dt, 2),
                    "timestamp": time.time(),
                }
                _log_qwen_live_snapshot(enriched_feat, res_obs)
                return res_obs

        res_exec = {
            "direction": direction,
            "decision": "EXECUTE",
            "confidence": conf,
            "tier": 2,
            "reason": f"[{model_tag}] {reason}",
            "playbook": "QWEN_QLORA_GATE",
            "model": model_name,
            "latency_s": round(dt, 2),
            "timestamp": time.time(),
        }
        _log_qwen_live_snapshot(enriched_feat, res_exec)
        return res_exec
    except Exception as exc:
        logger.warning(f"[QwenCloudGate] Request failed ({exc}); falling back to Gemini.")
        return None
