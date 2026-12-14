"""
Fast, deterministic market telemetry snapshot for the Antigravity Swarm Trading Desk.
Outputs JSON for BTC, ETH, and SOL with live Kalshi 15m strike/asks, 15m indicators,
24h range position, recent interval settlement streak, Real-Time Trend-Shift votes,
Core 5-Vote Confluence, and latest Qwen-14B shadow verdict.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.btc.data_fetcher import get_live_15m_target_data
from backend.btc.indicators import add_all_indicators
from backend.btc.kalshi_trader import kalshi_trader
from backend.engine.multi_asset_fetcher import fetch_asset_candles

ROLLOUTS_PATH = REPO_ROOT / "backend" / "data" / "paired_rollouts.jsonl"
USERS_DB_PATH = REPO_ROOT / "backend" / "data" / "users.db"


def _recent_trade_feedback(asset_u: str, limit: int = 6) -> Dict[str, Any]:
    if not USERS_DB_PATH.exists():
        return {}
    try:
        conn = sqlite3.connect(str(USERS_DB_PATH))
        rows = conn.execute(
            """
            SELECT ticker, side, entry_price, pnl, exit_reason, timestamp
            FROM trades
            WHERE user_id = 7 AND status = 'CLOSED' AND ticker LIKE ?
            ORDER BY rowid DESC
            LIMIT ?
            """,
            (f"KX{asset_u}15M-%", limit),
        ).fetchall()
        conn.close()
        history: List[Dict[str, Any]] = []
        wins = 0
        for t, s, ep, pnl, exit_r, ts in rows:
            is_win = float(pnl or 0.0) > 0
            if is_win:
                wins += 1
            history.append({
                "ticker": t,
                "side": s,
                "entry_price": ep,
                "pnl": round(float(pnl or 0.0), 2),
                "outcome": "WIN" if is_win else "LOSS",
                "exit_reason": str(exit_r or "")[:80],
            })
        return {
            "sample": len(history),
            "win_rate_pct": round((wins / len(history) * 100.0), 1) if history else None,
            "recent_trades": history,
        }
    except Exception:
        return {}


def _latest_qwen_for_interval(interval_id: str, live_ctx: Dict[str, Any] | None = None) -> Dict[str, Any]:
    if interval_id and ROLLOUTS_PATH.exists():
        try:
            with open(ROLLOUTS_PATH, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()[-40:]
            for line in reversed(lines):
                if not line.strip():
                    continue
                r = json.loads(line)
                if r.get("interval_id") == interval_id and isinstance(r.get("qwen_student"), dict):
                    qs = r["qwen_student"]
                    if qs.get("direction") in ("YES", "NO"):
                        return {
                            "direction": qs.get("direction"),
                            "confidence": qs.get("confidence"),
                            "reason": str(qs.get("reasoning") or "")[:180],
                            "source": "paired_rollout_shadow",
                        }
        except Exception:
            pass

    # Fallback: fast live inference against L4 Ollama qwen-trader-14b (127.0.0.1:11435)
    if isinstance(live_ctx, dict):
        try:
            import urllib.request
            prompt = (
                "You are qwen-trader-14b predicting a 15-minute Kalshi crypto binary settlement (YES = settle >= strike, NO = settle < strike). "
                "Output ONLY valid JSON: {\"direction\":\"YES\"|\"NO\",\"confidence\":65-95,\"reason\":\"short 1-sentence reason\"}.\n"
                f"Snapshot: {json.dumps(live_ctx)}"
            )
            payload = json.dumps({
                "model": "qwen-trader-14b",
                "stream": False,
                "think": False,
                "format": "json",
                "keep_alive": "30m",
                "options": {"temperature": 0.1, "num_predict": 140},
                "messages": [{"role": "user", "content": prompt}],
            }).encode("utf-8")
            import os
            urls = [os.getenv("QWEN_CLOUD_URL", "").strip(), "http://127.0.0.1:11436/api/chat", "http://127.0.0.1:11435/api/chat"]
            data = None
            for u in [x for x in dict.fromkeys(urls) if x]:
                try:
                    req = urllib.request.Request(
                        u,
                        data=payload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    break
                except Exception:
                    continue
            if not isinstance(data, dict):
                return {}
            content = str((data.get("message") or {}).get("content") or "").strip()
            parsed = json.loads(content)
            raw_d = str(parsed.get("direction") or parsed.get("action") or "").upper().strip()
            if raw_d in ("YES", "ENTER_LONG", "LONG", "BUY_YES"):
                d = "YES"
            elif raw_d in ("NO", "ENTER_SHORT", "SHORT", "BUY_NO"):
                d = "NO"
            elif parsed.get("probability_above_strike") is not None:
                d = "YES" if float(parsed["probability_above_strike"]) >= 0.50 else "NO"
            else:
                d = ""
            if d in ("YES", "NO"):
                prob_yes = parsed.get("probability_above_strike")
                conf_val = parsed.get("confidence")
                if conf_val is None and prob_yes is not None:
                    p_f = float(prob_yes)
                    conf_val = round(max(p_f, 1.0 - p_f) * 100.0, 1)
                elif conf_val is not None and float(conf_val) <= 1.0:
                    conf_val = round(float(conf_val) * 100.0, 1)
                return {
                    "direction": d,
                    "confidence": float(conf_val or 70.0),
                    "prob_above_strike": prob_yes,
                    "action": parsed.get("action"),
                    "regime": parsed.get("market_regime"),
                    "reason": str(parsed.get("reason") or parsed.get("reasoning") or "")[:180],
                    "source": "live_qwen_14b",
                }
        except Exception:
            pass
    return {}


def get_asset_snapshot(asset: str) -> Dict[str, Any]:
    asset_u = asset.upper().strip()
    active_m = kalshi_trader.get_active_15m_market(
        series_ticker=f"KX{asset_u}15M",
        allow_synthetic=True,
        min_seconds_left=15,
    ) or {}
    target_info = get_live_15m_target_data(asset_u) or {}
    k_info = target_info.get("kalshi") or {}

    ticker = str(active_m.get("ticker") or k_info.get("ticker") or "")
    strike = float(
        active_m.get("strike_price")
        or active_m.get("floor_strike")
        or target_info.get("target_price")
        or k_info.get("strike_price")
        or 0.0
    )
    yes_ask = float(active_m.get("yes_ask") or k_info.get("yes_ask") or 0.50)
    no_ask = float(active_m.get("no_ask") or k_info.get("no_ask") or 0.50)
    if yes_ask > 1.0:
        yes_ask /= 100.0
    if no_ask > 1.0:
        no_ask /= 100.0
    sec_left = int(target_info.get("seconds_left") or 0)
    sec_elapsed = max(0, 900 - sec_left) if sec_left > 0 else 0

    df_raw = fetch_asset_candles(asset_u, timeframe="15m", limit=180)
    df_ind = add_all_indicators(df_raw) if df_raw is not None and not df_raw.empty else None
    last = df_ind.iloc[-1].to_dict() if df_ind is not None and not df_ind.empty else {}

    spot = float(target_info.get("price") or last.get("close") or 0.0)
    delta = (spot - strike) if (spot > 0 and strike > 0) else 0.0
    delta_pct = (delta / strike * 100.0) if (strike > 0 and spot > 0) else 0.0

    ema9 = float(last.get("ema_9") or 0.0)
    ema21 = float(last.get("ema_21") or 0.0)
    ema50 = float(last.get("ema_50") or 0.0)
    rsi = float(last.get("rsi") or 50.0)
    bb_pct_b = float(last.get("bb_percent_b") or last.get("bb_percent_b_lag_0") or 0.5)
    roc_15m = float(last.get("roc_15m") or 0.0)
    roc_1h = float(last.get("roc_1h") or 0.0)
    roc_5m = None
    gemini_chop_filter: Dict[str, Any] = {}
    try:
        from backend.btc.shadow_ai_engine import (
            compute_adx_and_bbw,
            compute_atr_15m,
            compute_candle_chop_and_exhaustion,
            compute_micro_pullback_metrics,
            compute_true_rolling_rocs,
            evaluate_momentum_core,
        )
        df_1m = fetch_asset_candles(asset_u, timeframe="1m", limit=25)
        true_roc_15m, roc_5m = compute_true_rolling_rocs(df_1m, df_raw, spot=spot)
        if true_roc_15m != 0.0:
            roc_15m = true_roc_15m
        atr_15m = compute_atr_15m(df_raw, period=14)
        adx_15m, bbw_15m = compute_adx_and_bbw(df_raw, period=14)
        chop_m = compute_candle_chop_and_exhaustion(df_raw)
        micro_m = compute_micro_pullback_metrics(df_1m, spot=spot)
        core_eval = evaluate_momentum_core(
            asset=asset_u,
            spot=spot,
            strike=strike,
            roc_15m=roc_15m,
            roc_1h=roc_1h,
            yes_ask=yes_ask,
            no_ask=no_ask,
            atr_15m=atr_15m,
            adx_15m=adx_15m,
            bbw_15m=bbw_15m,
            micro_pos=micro_m.get("micro_pos"),
            micro_1m_data=micro_m,
            roc_5m=roc_5m,
            is_flip_flop_chop=bool(chop_m.get("is_flip_flop_chop", False)),
            same_dir_streak=int(chop_m.get("same_dir_streak", 0)),
            rsi_15m=chop_m.get("rsi_15m"),
        )
        gemini_chop_filter = {
            "should_pass": core_eval.get("direction") == "PASS",
            "recommended_action": core_eval.get("direction"),
            "confidence": core_eval.get("confidence"),
            "reason": core_eval.get("reason"),
            "effective_cushion_pct": core_eval.get("effective_cushion"),
            "atr_15m": core_eval.get("atr_15m"),
            "adx_15m": core_eval.get("adx_15m"),
            "bbw_15m": core_eval.get("bbw_15m"),
            "roc_5m": round(roc_5m, 4) if roc_5m is not None else None,
            "is_flip_flop_chop": chop_m.get("is_flip_flop_chop"),
            "same_dir_streak": chop_m.get("same_dir_streak"),
        }
    except Exception:
        pass
    trend_1h = str(last.get("trend_1h") or ("BULLISH" if roc_1h > 0.10 else ("BEARISH" if roc_1h < -0.10 else "NEUTRAL"))).upper()

    high_24h = float(target_info.get("high_24h") or 0.0)
    low_24h = float(target_info.get("low_24h") or 0.0)
    range_24h = ((spot - low_24h) / (high_24h - low_24h)) if (high_24h > low_24h and spot > 0) else 0.5
    range_24h = max(0.0, min(1.0, range_24h))

    cvd_val = float(last.get("cvd_value") or last.get("cvd") or 0.0)
    cvd_acc = float(last.get("cvd_acceleration") or 0.0)
    obi = float(last.get("orderbook_imbalance") or 0.0)
    try:
        from backend.btc.intelligence_enhancer import fetch_external_spot_orderbook_depth
        ob_ext = fetch_external_spot_orderbook_depth(asset_u, strike, spot)
        if isinstance(ob_ext, dict) and ob_ext.get("orderbook_imbalance_pct") is not None:
            obi = float(ob_ext["orderbook_imbalance_pct"])
    except Exception:
        pass

    kalshi_yes_prob = round(yes_ask * 100.0, 1)

    # Core 5-Vote Confluence
    yes_votes = (
        int(delta > 0)
        + int(ema9 > ema21 > 0)
        + int(roc_15m > 0)
        + int(obi < 0)
        + int(trend_1h in ("BULLISH", "UP"))
    )
    no_votes = (
        int(delta < 0)
        + int(0 < ema9 < ema21)
        + int(roc_15m < 0)
        + int(obi > 0)
        + int(trend_1h in ("BEARISH", "DOWN", "STRONG_DOWN"))
    )

    # 4-Vote Real-Time Bullish Trend-Shift Detector
    bull_shift_votes = (
        int(delta > 0 and ema9 > ema21 > 0)
        + int(roc_15m > 0.08 or cvd_acc > 0.0)
        + int(range_24h < 0.10 or rsi < 35.0)
        + int(kalshi_yes_prob > 52.0 or obi < -5.0)
    )

    recent_hist = [
        f"{t.get('time')}: {t.get('direction')} ({t.get('delta_pct'):+.2f}%)"
        for t in (target_info.get("last_5_targets") or [])[-5:]
    ]

    alt_bounce_guard = (
        asset_u in ("ETH", "SOL")
        and delta_pct >= 0.10
        and roc_15m > 0.0
    )

    qwen_live_ctx = {
        "asset": asset_u,
        "ticker": ticker,
        "sec_left": sec_left,
        "spot": round(spot, 4),
        "strike": round(strike, 4),
        "delta_pct": round(delta_pct, 3),
        "yes_ask": round(yes_ask, 2),
        "no_ask": round(no_ask, 2),
        "ema9": round(ema9, 4),
        "ema21": round(ema21, 4),
        "ema50": round(ema50, 4),
        "rsi": round(rsi, 2),
        "roc_15m": round(roc_15m, 4),
        "roc_1h": round(roc_1h, 4),
        "trend_1h": trend_1h,
        "cvd_acc": round(cvd_acc, 2),
        "obi": round(obi, 2),
        "range_24h": round(range_24h, 3),
    }

    qwen_vote = _latest_qwen_for_interval(ticker, live_ctx=qwen_live_ctx)
    qwen_dir = str(qwen_vote.get("direction") or "").upper()

    # High-Winrate (85-90% Target) Empirical Checklist:
    # 1. Downtrend Dead-Cat Bounce Guard: Never call YES into a 1H BEARISH downtrend (spot < EMA9 or EMA9 < EMA21)
    #    unless it's a genuine breakout (delta_pct >= +0.25%, ROC15m > +0.15%, CVD accel > 0).
    # 2. Spot-Side Alignment: Never fade spot vs strike when momentum/flow/Qwen agree.
    is_macro_downtrend = (
        trend_1h in ("BEARISH", "DOWN", "STRONG_DOWN")
        and (spot < ema9 or (0 < ema9 < ema21))
    )
    genuine_breakout = (delta_pct >= 0.25 and roc_15m > 0.15 and cvd_acc > 0.0)
    heavy_neg_cvd = (
        (asset_u == "BTC" and cvd_acc < -300.0)
        or (asset_u == "ETH" and cvd_acc < -2000.0)
        or (asset_u == "SOL" and cvd_acc < -15000.0)
    )
    knife_catch_trap = (
        (is_macro_downtrend and not genuine_breakout)
        or (trend_1h in ("BEARISH", "DOWN", "STRONG_DOWN") and spot < ema9 and heavy_neg_cvd and delta_pct < 0.35)
    )
    if knife_catch_trap and delta_pct < 0.25:
        rec_side = "NO"
        rec_reason = "Downtrend / Dead-Cat Bounce Guard active (1H BEARISH + below EMAs without breakout flow)"
    elif delta_pct >= 0.08 and not knife_catch_trap and (roc_15m >= 0.0 or cvd_acc > 0.0 or qwen_dir == "YES"):
        rec_side = "YES"
        rec_reason = "Spot holding >= +0.08% above strike with positive momentum/flow or Qwen YES confirmation"
    elif delta_pct <= -0.05 and (roc_15m <= 0.0 or cvd_acc < 0.0 or qwen_dir == "NO"):
        rec_side = "NO"
        rec_reason = "Spot holding <= -0.05% below strike with bearish momentum/flow or Qwen NO confirmation"
    else:
        # Tight pin-zone tiebreaker: weight Spot side (2) + Qwen (2) + Core votes (1) + CVD accel sign (1)
        y_pts = (2 if delta_pct > 0 else 0) + (2 if qwen_dir == "YES" else 0) + (1 if yes_votes > no_votes else 0) + (1 if cvd_acc > 0 else 0)
        n_pts = (2 if delta_pct < 0 else 0) + (2 if qwen_dir == "NO" else 0) + (1 if no_votes >= yes_votes else 0) + (1 if cvd_acc <= 0 else 0)
        rec_side = "YES" if y_pts > n_pts else "NO"
        rec_reason = f"Pin-zone composite tiebreaker (YES={y_pts} vs NO={n_pts})"

    return {
        "asset": asset_u,
        "ticker": ticker,
        "seconds_elapsed": sec_elapsed,
        "seconds_left": sec_left,
        "spot": round(spot, 4),
        "strike": round(strike, 4),
        "delta": round(delta, 4),
        "delta_pct": round(delta_pct, 3),
        "yes_ask": round(yes_ask, 2),
        "no_ask": round(no_ask, 2),
        "in_corridor_yes": (0.35 <= yes_ask <= 0.65),
        "in_corridor_no": (0.35 <= no_ask <= 0.65),
        "altcoin_bounce_fade_guard": {
            "active": alt_bounce_guard,
            "rule": "Do NOT fade with NO when ETH/SOL delta_pct >= +0.10% and ROC15m > 0 unless BTC delta_pct <= -0.10%.",
        },
        "high_winrate_checklist": {
            "recommended_side": rec_side,
            "reason": rec_reason,
            "spot_side": "YES" if delta_pct > 0 else ("NO" if delta_pct < 0 else "FLAT"),
            "knife_catch_trap_active": knife_catch_trap,
            "qwen_agrees": (qwen_dir == rec_side) if qwen_dir in ("YES", "NO") else None,
        },
        "gemini_chop_filter": gemini_chop_filter,
        "indicators": {
            "ema_9": round(ema9, 4),
            "ema_21": round(ema21, 4),
            "ema_50": round(ema50, 4),
            "rsi": round(rsi, 2),
            "bb_percent_b": round(bb_pct_b, 3),
            "roc_5m": round(roc_5m, 4) if roc_5m is not None else None,
            "roc_15m": round(roc_15m, 4),
            "roc_1h": round(roc_1h, 4),
            "trend_1h": trend_1h,
            "range_24h_pos": round(range_24h, 3),
            "cvd_value": round(cvd_val, 2),
            "cvd_acceleration": round(cvd_acc, 2),
            "orderbook_imbalance": round(obi, 2),
        },
        "scores": {
            "core_yes_votes": yes_votes,
            "core_no_votes": no_votes,
            "bull_trend_shift_votes": bull_shift_votes,
        },
        "streak_summary": target_info.get("streak_summary"),
        "recent_settlements": recent_hist,
        "swarm_recent_performance": _recent_trade_feedback(asset_u),
        "qwen_shadow": qwen_vote,
    }


def main():
    assets = [a.upper() for a in sys.argv[1:]] if len(sys.argv) > 1 else ["BTC", "ETH", "SOL"]
    out = {"generated_at": time.time(), "assets": {}}
    for a in assets:
        try:
            out["assets"][a] = get_asset_snapshot(a)
        except Exception as e:
            out["assets"][a] = {"asset": a, "error": str(e)}
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
