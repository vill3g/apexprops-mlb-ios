"""Data for the dashboard's Head Trader Dossier card.

* panel_summary(dossier) trims the full intelligence dossier sent to Gemini down to
  what a person needs to judge the call and trade it manually.
* record_call() / call_stats() keep a small log of Gemini's calls per 15-minute
  market and score them against Kalshi's official result, so the card can show how
  often calls at a given confidence actually won (raw confidence overstates it).
"""
import json
import logging
import math
import os
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_CALLS = 3000              # calls kept on disk (~1 month of 15m intervals across assets)
BAND_WIDTH = 5.0              # confidence bands: 75-80%, 80-85%, ...
MIN_BAND_SAMPLES = 10         # below this, the band's win rate is too noisy to show
RECENT_CALLS = 12

_lock = threading.Lock()
_calls: Optional[List[Dict[str, Any]]] = None


def kalshi_taker_fee(price: float) -> float:
    """Per-contract taker fee in dollars: ceil(0.07 * P * (1 - P) * 100) / 100."""
    if not 0.0 < price < 1.0:
        return 0.0
    return math.ceil(round(0.07 * price * (1.0 - price) * 100.0, 9)) / 100.0


def _tone(value: Any) -> str:
    """'bull' when a signal favors YES / up, 'bear' for NO / down, else 'neut'."""
    s = str(value or "").upper()
    if any(k in s for k in ("BULL", "_YES", "YES_", "RISK_ON", "HIGHER_LOWS", "RECLAIM")):
        return "bull"
    if any(k in s for k in ("BEAR", "_NO", "NO_", "RISK_OFF", "LOWER_HIGHS", "BREAKDOWN")):
        return "bear"
    return "neut"


def _label(value: Any) -> str:
    """'FRESH_BULLISH_YES_OI_BUILDUP' -> 'Fresh bullish yes oi buildup'."""
    s = str(value or "").split("(")[0].strip().replace("_", " ").lower()
    return s[:1].upper() + s[1:] if s else "—"


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def panel_summary(dossier: Dict[str, Any]) -> Dict[str, Any]:
    """The parts of the Gemini dossier the dashboard card shows. Never raises."""
    try:
        d = dossier if isinstance(dossier, dict) else {}
        contract = (d.get("contract") or {}) if isinstance(d.get("contract"), dict) else {}
        book = (d.get("kalshi_orderbook") or {}) if isinstance(d.get("kalshi_orderbook"), dict) else {}
        micro = (d.get("kalshi_microstructure_l2_oi_twap") or {}) if isinstance(d.get("kalshi_microstructure_l2_oi_twap"), dict) else {}
        pai = (d.get("price_action_and_indicators") or {}) if isinstance(d.get("price_action_and_indicators"), dict) else {}
        ind = (pai.get("indicators") or {}) if isinstance(pai.get("indicators"), dict) else {}
        exh = (d.get("exhaustion_and_stretch_metrics") or {}) if isinstance(d.get("exhaustion_and_stretch_metrics"), dict) else {}
        perp = (d.get("perp_liquidations_and_funding") or {}) if isinstance(d.get("perp_liquidations_and_funding"), dict) else {}
        macro = (d.get("macro_economic_event_horizon") or {}) if isinstance(d.get("macro_economic_event_horizon"), dict) else {}
        models = (d.get("local_ai_models") or {}) if isinstance(d.get("local_ai_models"), dict) else {}
        consensus = (models.get("voting_ensemble_consensus") or {}) if isinstance(models.get("voting_ensemble_consensus"), dict) else {}
        l2_depth = (micro.get("level2_orderbook_depth") or {}) if isinstance(micro.get("level2_orderbook_depth"), dict) else {}
        l2 = _num(l2_depth.get("l2_book_imbalance_minus1_to_plus1"))
        rsi, bb = _num(ind.get("rsi"), 50.0), _num(ind.get("bb_pct_b"), 0.5)

        ds = (d.get("dynamic_strike_and_regime_selector") or {}) if isinstance(d.get("dynamic_strike_and_regime_selector"), dict) else {}
        council = (d.get("council") or {}) if isinstance(d.get("council"), dict) else {}
        vis_intel = d.get("gemini_visual_intelligence") or {}
        news_ctx = d.get("crypto_news_context") or {}
        beta_flow = d.get("cross_asset_macro_beta_flow") or {}
        pure_chart = d.get("pure_chart_stat_engine") if isinstance(d.get("pure_chart_stat_engine"), dict) else {}
        pc_labels = pure_chart.get("panel_labels") if isinstance(pure_chart.get("panel_labels"), dict) else {}

        # Extract Singularity 5-Tier Hierarchical Authority Telemetry
        s5 = d.get("singularity_5_tier_telemetry") if isinstance(d.get("singularity_5_tier_telemetry"), dict) else {}
        cb = d.get("cosmic_brownian_bridge") if isinstance(d.get("cosmic_brownian_bridge"), dict) else {}
        twap_t = d.get("running_60s_twap_trajectory") if isinstance(d.get("running_60s_twap_trajectory"), dict) else {}
        cvd_d = d.get("cvd_orderflow_delta") if isinstance(d.get("cvd_orderflow_delta"), dict) else {}
        t1 = s5.get("tier_1_brownian_cushion_and_twap") if isinstance(s5.get("tier_1_brownian_cushion_and_twap"), dict) else {}
        t2 = s5.get("tier_2_wick_absorption_geometry") if isinstance(s5.get("tier_2_wick_absorption_geometry"), dict) else {}
        t3 = s5.get("tier_3_institutional_cvd_orderflow") if isinstance(s5.get("tier_3_institutional_cvd_orderflow"), dict) else {}
        t4 = s5.get("tier_4_session_anchored_vwap") if isinstance(s5.get("tier_4_session_anchored_vwap"), dict) else {}

        s_delta = _num(t1.get("spot_minus_strike", contract.get("spot_minus_strike")))
        dyn_clr = _num(t1.get("dynamic_clearance_required", cb.get("dynamic_clearance")), 15.0)
        t1_clr = bool(t1.get("is_tier1_cushion_cleared", cb.get("is_tier1_cushion_cleared", abs(s_delta) >= dyn_clr)))
        t1_mand = str(t1.get("tier1_mandate") or cb.get("tier1_mandate") or ("YES" if (t1_clr and s_delta > 0) else ("NO" if (t1_clr and s_delta < 0) else "CONTESTED")))
        twap_p = _num(t1.get("running_60s_twap", twap_t.get("running_twap_price")), _num(contract.get("current_spot_price")))
        t1_str = f"{s_delta:+.2f} vs ${dyn_clr:.2f} ({'CLEARED ' + t1_mand if t1_clr else 'Inside Cushion'}) · TWAP ${twap_p:,.2f}"

        lw_p = _num(t2.get("lower_wick_pct", ind.get("latest_lower_wick_pct")))
        uw_p = _num(t2.get("upper_wick_pct", ind.get("latest_upper_wick_pct")))
        w_stat = str(t2.get("status") or ("BULLISH_BUYER_ABSORPTION" if lw_p >= 45.0 else ("BEARISH_SELLER_REJECTION" if uw_p >= 45.0 else "NEUTRAL_BODY")))
        t2_str = f"Lower {lw_p:.0f}% / Upper {uw_p:.0f}% ({_label(w_stat)})"

        cvd_5m = _num(t3.get("cvd_5m_delta", cvd_d.get("cvd_5m")))
        cvd_tr = str(t3.get("cvd_trend") or cvd_d.get("cvd_trend") or "NEUTRAL")
        t3_str = f"{cvd_5m:+.1f} ({_label(cvd_tr)})"

        vwap_v = _num(t4.get("vwap_price", ind.get("vwap")))
        spot_v = _num(contract.get("current_spot_price"))
        v_diff = _num(t4.get("spot_minus_vwap", (spot_v - vwap_v) if vwap_v > 0 else 0.0))
        v_side = "ABOVE (YES)" if v_diff >= 0 else "BELOW (NO)"
        t4_str = f"${vwap_v:,.2f} ({v_diff:+.2f} {v_side})" if vwap_v > 0 else "Neutral"

        ya = _num(book.get("yes_ask"), 0.50)
        na = _num(book.get("no_ask"), 0.50)
        t5_str = f"YES {ya*100:.0f}¢ · NO {na*100:.0f}¢ ($0.45-$0.70 Corridor)"

        # Singularity Tier signals
        singularity_tiers = [
            {
                "name": "Tier 1 Cushion",
                "value": t1_str,
                "tone": "bull" if t1_mand == "YES" else ("bear" if t1_mand == "NO" else "neut"),
            },
            {
                "name": "Tier 2 Wick Geometry",
                "value": t2_str,
                "tone": "bull" if lw_p >= 45.0 else ("bear" if uw_p >= 45.0 else "neut"),
            },
            {
                "name": "Tier 3 5m CVD Flow",
                "value": t3_str,
                "tone": "bull" if cvd_5m > 0 else ("bear" if cvd_5m < 0 else "neut"),
            },
            {
                "name": "Tier 4 Session VWAP",
                "value": t4_str,
                "tone": "bull" if v_diff > 0 else ("bear" if v_diff < 0 else "neut"),
            },
            {
                "name": "Tier 5 Payout Skew",
                "value": t5_str,
                "tone": "neut",
            },
        ]
        if pc_labels.get("pure_stat"):
            fav_s = str(pure_chart.get("favored_side", "")).upper()
            fav_p = _num(pure_chart.get("favored_prob_pct"), 50.0)
            pc_tone = ("bull" if fav_s == "YES" else "bear") if fav_p >= 54.0 else "neut"
            singularity_tiers.append({
                "name": "Pure chart hit %",
                "value": pc_labels.get("pure_stat"),
                "tone": pc_tone,
            })

        # 10 Core Legacy Signals for backward compatibility
        op_traj = (d.get("opening_1m_micro_trend") or {}).get("trajectory")
        twap_reg = (micro.get("twap_60s_strike_dislocation") or {}).get("opening_twap_regime")
        oi_reg = (micro.get("contract_1m_candlesticks_and_open_interest") or {}).get("oi_conviction_regime")
        tape_verd = (d.get("live_kalshi_tape_and_whale_flow") or {}).get("tape_orderflow_verdict")
        trend_1h = ind.get("trend_1h")
        fund_bias = perp.get("funding_rate_bias")
        macro_sent = (d.get("cross_asset_macro_beta_flow") or {}).get("macro_risk_sentiment")

        # Perp funding tone: crowded longs = downside risk
        fb_str = str(fund_bias or "").upper()
        if "LONG" in fb_str or "CROWDED" in fb_str:
            pf_tone = "bear"
        elif "SHORT" in fb_str:
            pf_tone = "bull"
        else:
            pf_tone = _tone(fund_bias)

        # RSI / BB %b tone
        if rsi >= 65 and bb >= 0.8:
            rsi_tone = "bull"
        elif rsi <= 35 and bb <= 0.2:
            rsi_tone = "bear"
        else:
            rsi_tone = "neut"

        rows = [
            {"name": "Opening 1m structure", "value": _label(op_traj), "tone": _tone(op_traj)},
            {"name": "TWAP head start", "value": _label(twap_reg), "tone": _tone(twap_reg)},
            {"name": "L2 book imbalance", "value": f"{l2:+.2f}", "tone": "bull" if l2 > 0.05 else ("bear" if l2 < -0.05 else "neut")},
            {"name": "Whale tape", "value": _label(tape_verd), "tone": _tone(tape_verd)},
            {"name": "Open interest", "value": _label(oi_reg), "tone": _tone(oi_reg)},
            {"name": "CVD order flow", "value": _label(cvd_tr), "tone": _tone(cvd_tr)},
            {"name": "RSI / BB %b", "value": f"RSI {rsi:.1f} · %b {bb:.2f}", "tone": rsi_tone},
            {"name": "1h trend", "value": _label(trend_1h), "tone": _tone(trend_1h)},
            {"name": "Perp funding", "value": _label(fund_bias), "tone": pf_tone},
            {"name": "Macro beta", "value": _label(macro_sent), "tone": _tone(macro_sent)},
        ]

        warnings = []
        wick_warn = (ds.get("wick_rejection") or {}).get("warning")
        if wick_warn and wick_warn != "None":
            warnings.append({"icon": "🕯️", "level": "amber", "text": wick_warn})
        curv_warn = (ds.get("micro_curvature") or {}).get("warning")
        if curv_warn and curv_warn != "None":
            warnings.append({"icon": "📉", "level": "amber", "text": curv_warn})
        mins = _num(macro.get("minutes_to_nearest_event"), 999.0)
        if macro.get("volatility_freeze_recommended") or (-15 <= mins <= 60):
            warnings.append({"icon": "⚠️", "level": "amber",
                             "text": f"{macro.get('nearest_event_name', 'Macro event')} in {mins:.0f} min"
                                     + (" — volatility freeze active" if macro.get("volatility_freeze_recommended") else "")})
        lock = (d.get("synthetic_60s_settlement_lock") or {}).get("math_locked_outcome")
        if lock in ("LOCKED_YES", "LOCKED_NO"):
            warnings.append({"icon": "🔒", "level": "green", "text": f"Settlement average already locked {lock[7:]}"})
        snipe = d.get("stale_quote_arbitrage_opportunity") or {}
        if snipe.get("is_snipe_opportunity"):
            warnings.append({"icon": "⚡", "level": "green",
                             "text": f"Stale quote: {snipe.get('recommended_side')} looks mispriced by {_num(snipe.get('edge_cents')):.0f}¢"})
        for v in (d.get("recent_loss_regime_warnings") or [])[:2]:
            warnings.append({"icon": "📉", "level": "red", "text": str(v.get("reason", "")).replace("Loss Guard Veto: ", "")[:110]})
        if str(perp.get("short_squeeze_risk", "")).upper() == "HIGH":
            warnings.append({"icon": "🔥", "level": "amber", "text": "High short-squeeze risk — careful betting NO"})
        if str(exh.get("actionable_guard", "CLEAR")).upper() not in ("CLEAR", ""):
            warnings.append({"icon": "📈", "level": "amber", "text": f"Exhaustion guard: {_label(exh.get('actionable_guard'))}"})
        if pure_chart.get("warning"):
            warnings.append({"icon": "📊", "level": "amber", "text": str(pure_chart["warning"])[:115]})

        # Structured quant telemetry preservation
        odds = d.get("odds_dislocation_arbitrage") if isinstance(d.get("odds_dislocation_arbitrage"), dict) else {}
        greeks = odds.get("greeks") or (d.get("greeks") if isinstance(d.get("greeks"), dict) else {}) or {}
        rolling_24h = odds.get("rolling_24h_greeks_and_cvd") or (d.get("rolling_24h_greeks") if isinstance(d.get("rolling_24h_greeks"), dict) else {}) or {}

        # If greeks are missing but spot and strike exist, calculate live greeks on the fly
        if not greeks and isinstance(contract, dict) and contract.get("strike_price") and contract.get("current_spot_price"):
            try:
                from backend.btc.intelligence_enhancer import compute_odds_dislocation
                strike_val = float(contract.get("strike_price") or 0.0)
                spot_val = float(contract.get("current_spot_price") or 0.0)
                sec_rem = float(contract.get("seconds_remaining") or 450.0)
                y_ask = float(book.get("yes_ask") or 0.50) if isinstance(book, dict) else 0.50
                n_ask = float(book.get("no_ask") or 0.50) if isinstance(book, dict) else 0.50
                asset_str = str(contract.get("asset") or "BTC")
                if strike_val > 0 and spot_val > 0:
                    calc_odds = compute_odds_dislocation(
                        strike=strike_val,
                        current_spot=spot_val,
                        sec_remaining=sec_rem,
                        yes_ask=y_ask,
                        no_ask=n_ask,
                        asset=asset_str
                    )
                    greeks = calc_odds.get("greeks") or {}
                    if not rolling_24h:
                        rolling_24h = calc_odds.get("rolling_24h_greeks_and_cvd") or {}
            except Exception:
                pass

        if not isinstance(greeks, dict) or not greeks:
            greeks = {
                "digital_delta": 0.0,
                "digital_gamma": 0.0,
                "theta_decay_per_sec_pct": 0.0,
                "d2_score": 0.0,
                "strike_cliff_risk": "MOMENTUM_CONVICTION",
            }
        else:
            greeks = {
                "digital_delta": _num(greeks.get("digital_delta")),
                "digital_gamma": _num(greeks.get("digital_gamma")),
                "theta_decay_per_sec_pct": _num(greeks.get("theta_decay_per_sec_pct")),
                "d2_score": _num(greeks.get("d2_score")),
                "strike_cliff_risk": str(greeks.get("strike_cliff_risk") or "MOMENTUM_CONVICTION"),
                **greeks,
            }

        micro_raw = (
            (d.get("spot_orderbook_microstructure_l2") if isinstance(d.get("spot_orderbook_microstructure_l2"), dict) else None)
            or (d.get("microstructure_orderbook_walls") if isinstance(d.get("microstructure_orderbook_walls"), dict) else None)
            or (d.get("microstructure") if isinstance(d.get("microstructure"), dict) else None)
            or {}
        )
        spot_walls = (
            (d.get("external_spot_orderbook_walls") if isinstance(d.get("external_spot_orderbook_walls"), dict) else None)
            or (d.get("spot_walls") if isinstance(d.get("spot_walls"), dict) else None)
            or {}
        )

        microstructure = dict(micro_raw)
        if isinstance(spot_walls, dict):
            if "defense_ratio" in spot_walls and "defense_ratio" not in microstructure:
                microstructure["defense_ratio"] = spot_walls["defense_ratio"]
            if "strike_shield_wall" in spot_walls and "strike_shield_wall" not in microstructure:
                microstructure["strike_shield_wall"] = spot_walls["strike_shield_wall"]

        # Default schema compliance for microstructure
        if "depth_imbalance_top5" not in microstructure:
            microstructure["depth_imbalance_top5"] = l2
        if "depth_imbalance_top25" not in microstructure:
            microstructure["depth_imbalance_top25"] = l2
        if "weighted_book_skew" not in microstructure:
            microstructure["weighted_book_skew"] = l2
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

        whale_tape = (
            (d.get("live_kalshi_tape_and_whale_flow") if isinstance(d.get("live_kalshi_tape_and_whale_flow"), dict) else None)
            or (d.get("whale_tape") if isinstance(d.get("whale_tape"), dict) else None)
            or {}
        )
        taker_agg = (
            (d.get("realtime_taker_aggressor_cvd") if isinstance(d.get("realtime_taker_aggressor_cvd"), dict) else None)
            or (d.get("taker_aggressor") if isinstance(d.get("taker_aggressor"), dict) else None)
            or {}
        )

        whale_flow = {
            "whale_blocks_50plus_yes": int(whale_tape.get("whale_blocks_50plus_yes") or 0),
            "whale_blocks_50plus_no": int(whale_tape.get("whale_blocks_50plus_no") or 0),
            "largest_single_fill": whale_tape.get("largest_single_fill") or {"side": "NONE", "contracts": 0.0, "price": 0.0},
            "net_taker_flow_ratio_minus1_to_plus1": _num(whale_tape.get("net_taker_flow_ratio_minus1_to_plus1")),
            "tape_orderflow_verdict": str(whale_tape.get("tape_orderflow_verdict") or "BALANCED_TWO_WAY_FLOW"),
            "taker_aggressor_bias": str(taker_agg.get("taker_aggressor_bias") or "BALANCED"),
            "net_aggressor_cvd": _num(taker_agg.get("net_aggressor_cvd")),
            **whale_tape,
            **taker_agg,
        }

        confluence = (
            (d.get("directional_confluence_score") if isinstance(d.get("directional_confluence_score"), dict) else None)
            or (d.get("confluence") if isinstance(d.get("confluence"), dict) else None)
            or {}
        )

        return {
            "ticker": contract.get("ticker"),
            "playbook": ds.get("recommended_playbook", "TREND_EXPANSION"),
            "strike_strategy": ds.get("recommended_strike_strategy", "BALANCED_CONFLUENCE"),
            "volatility_regime": ds.get("volatility_regime", "EQUILIBRIUM_TRANSITION"),
            "council": council,
            "claude_model": os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5") if os.environ.get("ANTHROPIC_API_KEY") else None,
            "strike": contract.get("strike_price"),
            "spot": contract.get("current_spot_price"),
            "spot_minus_strike": contract.get("spot_minus_strike"),
            "outside_pin": contract.get("is_outside_deadzone"),
            "quotes_at_call": {k: book.get(k) for k in ("yes_ask", "yes_bid", "no_ask", "no_bid")},
            "signals": rows,
            "singularity_tiers": singularity_tiers,
            "tier_signals": singularity_tiers,
            "warnings": warnings,
            "models": {
                "voting_direction": consensus.get("consensus_direction") or models.get("voting_direction") or "PASS",
                "pure_chart_yes_pct": pure_chart.get("pure_chart_yes_pct") if pure_chart else models.get("pure_chart_yes_prob_pct"),
                "tier1_mandate": t1_mand,
                "tier1_delta": round(s_delta, 2),
                "tier2_status": w_stat,
                "tier3_cvd_trend": cvd_tr,
                "tier4_vwap_side": "YES" if v_diff > 0 else ("NO" if v_diff < 0 else "NEUTRAL"),
            },
            "pure_chart_stats": pure_chart,
            "greeks": greeks,
            "rolling_24h_greeks": rolling_24h,
            "microstructure": microstructure,
            "spot_walls": spot_walls,
            "whale_tape": whale_tape,
            "whale_flow": whale_flow,
            "taker_aggressor": taker_agg,
            "confluence": confluence,
        }
    except Exception as e:
        logger.debug(f"[GeminiPanel] summary failed: {e}")
        return {}


# ── Call log (Indexed SQLite with WAL + Memory Cache) ───────────────────

def _path() -> str:
    from backend.database.models import DATA_DIR
    return os.path.join(os.path.abspath(DATA_DIR), "gemini_calls.json")


def _load_calls_from_db(asset: Optional[str] = None) -> List[Dict[str, Any]]:
    """Read calls from indexed SQLite gemini_calls table, fallback to JSON if needed."""
    from backend.database.models import DATA_DIR
    default_p = os.path.join(os.path.abspath(DATA_DIR), "gemini_calls.json")
    is_custom_path = False
    try:
        is_custom_path = os.path.abspath(_path()) != default_p
    except Exception:
        pass

    if not is_custom_path:
        calls = []
        try:
            from backend.database.models import get_db_connection
            conn = get_db_connection()
            cur = conn.cursor()
            if asset:
                cur.execute(
                    "SELECT asset, ticker, direction, confidence, ts FROM gemini_calls WHERE asset = ? ORDER BY ts ASC",
                    (str(asset).upper(),)
                )
            else:
                cur.execute("SELECT asset, ticker, direction, confidence, ts FROM gemini_calls ORDER BY ts ASC")
            for row in cur.fetchall():
                calls.append({
                    "asset": row[0],
                    "ticker": row[1],
                    "direction": row[2],
                    "confidence": row[3],
                    "ts": row[4]
                })
            if calls:
                return calls
        except Exception as e:
            logger.debug(f"[GeminiPanel] SQLite load failed: {e}")

    # Fallback to JSON file if table was empty, query failed, or custom path was configured (test isolation)
    try:
        with open(_path(), "r") as f:
            raw = json.load(f) or []
            calls = [c for c in raw if isinstance(c, dict)]
            if asset:
                return [c for c in calls if str(c.get("asset", "BTC")).upper() == str(asset).upper()]
            return calls
    except (OSError, ValueError):
        return []


_load = _load_calls_from_db


def record_call(asset: str, ticker: str, direction: str, confidence: Any) -> None:
    """Remember Gemini's latest call for one 15-minute market (one entry per market)."""
    direction = str(direction or "").upper()
    if not ticker or direction not in ("YES", "NO", "PASS") or str(ticker).upper().endswith("_SYNTH"):
        return
    a = str(asset).upper()
    tk = str(ticker)
    conf = round(_num(confidence, 50.0), 1)
    now_ts = time.time()

    # 1. Write to SQLite gemini_calls table
    try:
        from backend.database.models import get_db_connection
        conn = get_db_connection()
        conn.execute('''
            INSERT OR REPLACE INTO gemini_calls (asset, ticker, direction, confidence, ts)
            VALUES (?, ?, ?, ?, ?)
        ''', (a, tk, direction, conf, now_ts))
        conn.commit()
    except Exception as e:
        logger.error(f"[GeminiPanel] Failed to record call in SQLite: {e}")

    # 2. Write to memory cache & disk backup for safety
    with _lock:
        global _calls
        if _calls is None:
            _calls = _load_calls_from_db()
        _calls[:] = [c for c in _calls if not (c.get("ticker") == tk and c.get("asset") == a)]
        _calls.append({"asset": a, "ticker": tk, "direction": direction, "confidence": conf, "ts": now_ts})
        del _calls[:-MAX_CALLS]
        try:
            tmp = _path() + ".tmp"
            with open(tmp, "w") as f:
                json.dump(_calls, f)
            os.replace(tmp, _path())
        except OSError:
            pass


def call_stats(asset: str, confidence: Any) -> Dict[str, Any]:
    """Recent scored calls for an asset, and the win rate of past calls in the
    same confidence band as `confidence`. Unscored markets are skipped."""
    from backend.btc.market_results import get_result
    a = str(asset).upper()
    calls = [dict(c) for c in _load_calls_from_db(a) if c.get("direction") in ("YES", "NO")]
    scored = []
    for c in calls:
        result = get_result(c["ticker"])
        if result in ("YES", "NO"):
            c["won"] = result == c["direction"]
            scored.append(c)

    conf = _num(confidence, 50.0)
    lo = math.floor(conf / BAND_WIDTH) * BAND_WIDTH
    band = [c for c in scored if lo <= c["confidence"] < lo + BAND_WIDTH]
    wins = sum(1 for c in band if c["won"])
    recent = scored[-RECENT_CALLS:]
    recent_wins = sum(1 for c in recent if c["won"])
    recent_win_rate = round(recent_wins / len(recent), 3) if recent else None
    overall_wins = sum(1 for c in scored if c["won"])
    overall_win_rate = round(overall_wins / len(scored), 3) if scored else None
    return {
        "band": {"low": lo, "high": lo + BAND_WIDTH, "n": len(band), "wins": wins,
                 "win_rate": round(wins / len(band), 3) if len(band) >= MIN_BAND_SAMPLES else None},
        "recent": [{"ticker": c["ticker"], "direction": c["direction"], "confidence": c["confidence"], "won": c["won"]}
                   for c in recent],
        "recent_wins": recent_wins,
        "recent_win_rate": recent_win_rate,
        "overall_wins": overall_wins,
        "overall_n": len(scored),
        "overall_win_rate": overall_win_rate,
    }
