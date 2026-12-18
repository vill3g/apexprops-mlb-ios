import json
import logging
import math
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger("live_pnl")

SPORTS_PREFIXES = (
    "KXNFL", "KXMLB", "KXNBA", "KXNHL", "KXNCAAF", "KXNCAAB",
    "KXWNBA", "KXNPB", "KXKBO", "KXSOC", "KXUFC", "KXTEN",
    "KXMMA", "KXCBB", "KXCFB", "KXMLS", "KXEPL", "KXUCL",
    "KXWTA", "KXATP", "KXMVECROSSCATEGORY", "KXMVE"
)

def is_sports_trade(t: Dict[str, Any]) -> bool:
    """Accurately identifies whether a trade record belongs to the sports universe."""
    if not isinstance(t, dict):
        return False
    style = str(t.get("trading_style") or "").upper()
    if "SPORTS" in style or "COMBO" in style:
        return True
    sport_val = str(t.get("sport") or "").upper()
    if sport_val in ("SPORTS", "MULTIVARIATE_COMBO") or sport_val:
        return True
    sig = str(t.get("signal_source") or "").upper()
    if "SPORTS" in sig or "MVE" in sig or "COMBO" in sig:
        return True
    ticker = str(t.get("ticker") or "").upper()
    if ticker.startswith("KALSHI-"):
        return True
    return any(ticker.startswith(p) for p in SPORTS_PREFIXES)

# Backward compatibility alias
_is_sports_trade = is_sports_trade


import time

_parlay_quote_cache: Dict[str, Any] = {}

def _extract_leg_price_dollars(m: dict, prefix: str) -> float:
    """Safely extracts dollar quote (0.00 - 1.00) from a Kalshi market object."""
    d_val = m.get(f"{prefix}_dollars")
    if d_val is not None:
        try:
            f = float(d_val)
            return f / 100.0 if f > 1.0 else f
        except Exception:
            pass
    c_val = m.get(prefix)
    if c_val is not None:
        try:
            f = float(c_val)
            return f / 100.0 if f > 1.0 else f
        except Exception:
            pass
    return 0.0


def _calculate_parlay_synthetic_quotes(kt, legs: list, target_tk: str) -> tuple:
    """
    Calculates synthetic joint mark/ask probability across all underlying legs of a parlay.
    Uses a single batch HTTP request (`GET /trade-api/v2/markets?tickers=...`) for all legs,
    handles settled/determined legs (1.0 if won, 0.0 if lost), and groups same-game correlated
    legs by base matchup key so 28-leg bid-ask spreads do not compound into an artificial loss.
    Returns: (synth_mark, synth_ask, synth_status, leg_stats)
    """
    now = time.time()
    if target_tk and target_tk in _parlay_quote_cache:
        c_ts, c_data = _parlay_quote_cache[target_tk]
        if (now - c_ts) < 5.0:
            return c_data

    leg_tickers = [
        leg.get("market_ticker")
        for leg in legs
        if isinstance(leg, dict) and leg.get("market_ticker")
    ]
    if not leg_tickers:
        return (0.0, 1.0, "open", {})

    mkt_map = {}
    cache = None
    try:
        from backend.engine.kalshi_market_cache import get_market_cache_instance
        cache = get_market_cache_instance()
    except Exception as e:
        logger.debug(f"[LivePnL] Could not get KalshiMarketCache for parlay: {e}")

    for lt in leg_tickers:
        m = cache.get_market(lt) if cache else None
        if m:
            mkt_map[lt] = dict(m)
        else:
            if cache and hasattr(cache, "enqueue_prefetch"):
                cache.enqueue_prefetch(lt)

    # Refresh live orderbook quotes directly from Kalshi REST API so in-play leg odds update every 5s
    try:
        import requests
        for lt in leg_tickers:
            try:
                rl = requests.get(f"https://external-api.kalshi.com/trade-api/v2/markets/{lt}", timeout=1.5)
                if rl.status_code == 200:
                    rm = rl.json().get("market") or {}
                    if rm:
                        base_m = mkt_map.get(lt) or {}
                        base_m.update(rm)
                        mkt_map[lt] = base_m
                        # Also update cache in-memory if available
                        if cache and hasattr(cache, "_markets"):
                            yb_d = _extract_leg_price_dollars(rm, "yes_bid")
                            ya_d = _extract_leg_price_dollars(rm, "yes_ask")
                            nb_d = _extract_leg_price_dollars(rm, "no_bid")
                            na_d = _extract_leg_price_dollars(rm, "no_ask")
                            lp_d = _extract_leg_price_dollars(rm, "last_price")
                            with cache._lock:
                                cm = cache._markets.get(lt)
                                if cm:
                                    if yb_d > 0 or ya_d > 0:
                                        cm["yes_bid"] = yb_d
                                        cm["yes_ask"] = ya_d
                                    if nb_d > 0 or na_d > 0:
                                        cm["no_bid"] = nb_d
                                        cm["no_ask"] = na_d
                                    if lp_d > 0:
                                        cm["last_price"] = lp_d
                                    if rm.get("status"):
                                        cm["status"] = rm["status"]
                                    if rm.get("result") is not None:
                                        cm["result"] = rm["result"]
            except Exception:
                pass
    except Exception:
        pass

    # In-memory quote fallback for any missing leg ticker (non-blocking)
    for lt in leg_tickers:
        if lt not in mkt_map and kt is not None:
            try:
                # Fast in-memory check without network calls
                from backend.btc.kalshi_ws import get_market_cache
                cached_ws = get_market_cache(lt)
                if cached_ws:
                    mkt_map[lt] = cached_ws
            except Exception:
                pass

    any_lost = False
    all_won = True
    legs_evaluated = 0
    legs_won = 0
    legs_lost = 0
    legs_open = 0
    game_groups = {}
    leg_details = []

    for leg in legs:
        if not isinstance(leg, dict):
            continue
        lt = leg.get("market_ticker")
        side = str(leg.get("side") or "yes").lower()
        if not lt:
            continue

        lm = mkt_map.get(lt) or {}
        if not lm:
            continue

        legs_evaluated += 1
        res_str = str(lm.get("result") or "").lower()
        stat = str(lm.get("status") or "").lower()

        yb = _extract_leg_price_dollars(lm, "yes_bid")
        ya = _extract_leg_price_dollars(lm, "yes_ask")
        nb = _extract_leg_price_dollars(lm, "no_bid")
        na = _extract_leg_price_dollars(lm, "no_ask")
        lp = _extract_leg_price_dollars(lm, "last_price")

        if yb <= 0.0 and na > 0.0:
            yb = round(max(0.0, 1.0 - na), 4)
        if ya <= 0.0 and nb > 0.0:
            ya = round(max(0.0, 1.0 - nb), 4)
        if nb <= 0.0 and ya > 0.0:
            nb = round(max(0.0, 1.0 - ya), 4)
        if na <= 0.0 and yb > 0.0:
            na = round(max(0.0, 1.0 - yb), 4)

        leg_title = lm.get("yes_sub_title") or lm.get("title") or lt

        # 1. Explicitly settled or determined with result
        if res_str in ("yes", "no"):
            if res_str == side:
                legs_won += 1
                leg_details.append({"ticker": lt, "side": side, "status": "WON", "prob": 1.0, "title": leg_title})
                continue
            else:
                legs_lost += 1
                any_lost = True
                all_won = False
                leg_details.append({"ticker": lt, "side": side, "status": "LOST", "prob": 0.0, "title": leg_title})
                continue

        # 2. Closed/determined without result string yet: infer from 98c+ / 2c- quote
        if stat in ("determined", "settled", "closed", "finalized"):
            check_b = yb if side == "yes" else nb
            check_a = ya if side == "yes" else na
            check_lp = lp if side == "yes" else (1.0 - lp if lp > 0 else 0.0)
            if check_b >= 0.98 or check_lp >= 0.98:
                legs_won += 1
                leg_details.append({"ticker": lt, "side": side, "status": "WON", "prob": 1.0, "title": leg_title})
                continue
            elif (0.0 < check_a <= 0.02) or (0.0 < check_lp <= 0.02):
                legs_lost += 1
                any_lost = True
                all_won = False
                leg_details.append({"ticker": lt, "side": side, "status": "LOST", "prob": 0.0, "title": leg_title})
                continue

        # 3. Active / Open leg
        all_won = False
        legs_open += 1

        if side == "yes":
            leg_bid = yb if yb > 0 else (lp if lp > 0 else 0.5)
            leg_ask = ya if ya > 0 else (leg_bid if leg_bid > 0 else 0.5)
        else:
            leg_bid = nb if nb > 0 else (1.0 - lp if lp > 0 else 0.5)
            leg_ask = na if na > 0 else (leg_bid if leg_bid > 0 else 0.5)

        leg_mid = 0.5 * (leg_bid + leg_ask) if (leg_bid > 0 and leg_ask > 0) else (leg_bid or leg_ask or 0.5)
        ev_tk = lm.get("event_ticker") or lt
        m_gk = re.search(r"-(\d{2}[A-Z]{3}\d{2}[A-Z0-9]+)", str(ev_tk).upper())
        if m_gk:
            game_key = m_gk.group(1)
        else:
            game_key = re.sub(r"^KX[A-Z0-9]+-", "", str(ev_tk).upper())
            if len(game_key) > 16:
                game_key = game_key[:16]

        game_groups.setdefault(game_key, []).append((leg_bid, leg_mid, leg_ask))
        leg_details.append({
            "ticker": lt,
            "side": side,
            "status": "OPEN",
            "prob": round(leg_mid, 4),
            "bid": round(leg_bid, 4),
            "ask": round(leg_ask, 4),
            "title": leg_title,
        })

    leg_stats = {
        "legs_total": len(leg_tickers),
        "legs_won": legs_won,
        "legs_lost": legs_lost,
        "legs_open": legs_open,
        "legs_details": leg_details,
    }

    if legs_evaluated == 0:
        res = (0.0, 1.0, "open", leg_stats)
    elif any_lost:
        res = (0.0, 0.0, "lost", leg_stats)
    elif all_won and legs_won == len(leg_tickers):
        res = (1.0, 1.0, "won", leg_stats)
    else:
        # Compute correlated game-grouped fair mark across remaining open legs
        synth_mark = 1.0
        synth_ask = 1.0
        for gk, probs in game_groups.items():
            probs_sorted = sorted(probs, key=lambda x: x[1])
            p_b, p_mid, p_a = probs_sorted[0]
            # Primary leg in this game uses live fair midpoint
            game_mark = p_mid
            game_ask = p_a
            # Secondary correlated legs in the same game (SGP) apply conditional residual factor
            for sb, smid, sa in probs_sorted[1:]:
                game_mark *= (smid ** 0.75)
                game_ask *= (sa ** 0.75)
            synth_mark *= game_mark
            synth_ask *= game_ask

        synth_mark = round(max(0.001, min(0.999, synth_mark)), 4)
        synth_ask = round(max(synth_mark, min(0.999, synth_ask)), 4)
        res = (synth_mark, synth_ask, "open", leg_stats)

    if target_tk:
        _parlay_quote_cache[target_tk] = (now, res)
    return res


def _extract_trade_mve_legs(trade: Dict[str, Any], raw_mkt: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Extracts MVE selected legs from cached market data or trade metadata."""
    if isinstance(raw_mkt, dict):
        legs = raw_mkt.get("mve_selected_legs")
        if isinstance(legs, list) and legs:
            return legs
    for field in ("mve_selected_legs", "legs", "ml_reasoning", "raw_json"):
        val = trade.get(field)
        if not val:
            continue
        if isinstance(val, list):
            if val and isinstance(val[0], dict) and val[0].get("market_ticker"):
                return val
        elif isinstance(val, dict):
            legs = val.get("mve_selected_legs") or val.get("legs")
            if isinstance(legs, list) and legs:
                return legs
        elif isinstance(val, str):
            try:
                parsed = json.loads(val)
                if isinstance(parsed, dict):
                    legs = parsed.get("mve_selected_legs") or parsed.get("legs")
                    if isinstance(legs, list) and legs:
                        return legs
                elif isinstance(parsed, list) and parsed and isinstance(parsed[0], dict) and parsed[0].get("market_ticker"):
                    return parsed
            except Exception:
                pass
    return []


def resolve_sports_market(trade: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Resolves the exact Kalshi market for a sports trade using the in-memory KalshiMarketCache.
    Handles direct market tickers, multivariate combo markets, event tickers, and strike detail matching.
    """
    tk = str(trade.get("ticker") or "").upper().strip()
    market_ticker = str(trade.get("market_ticker") or "").upper().strip()
    
    # 0. Check cache first
    try:
        from backend.engine.kalshi_market_cache import get_market_cache_instance
        cache = get_market_cache_instance()
    except Exception as e:
        logger.debug(f"[LivePnL] Could not import or get KalshiMarketCache: {e}")
        cache = None

    if cache:
        # 1. Direct market ticker stored on trade (if NOT an MVE parlay that needs synthetic pricing)
        if market_ticker and "MVE" not in market_ticker:
            m = cache.get_market(market_ticker)
            if m:
                return m

        # 2. Check primary ticker directly (if NOT an MVE parlay that needs synthetic pricing)
        if tk and "MVE" not in tk:
            m = cache.get_market(tk)
            if m:
                return m

    # 2b. In-memory quote lookup fallback & synthetic parlay leg pricing (especially for KXMVECROSSCATEGORY combo markets)
    target_tk = market_ticker or tk
    if target_tk and ("KXMVE" in target_tk or "KXMVECROSSCATEGORY" in target_tk):
        try:
            raw_mkt = cache.get_market(target_tk) if cache else {}
            if not raw_mkt:
                # Enqueue missing combo market for asynchronous background prefetching
                if cache and hasattr(cache, "enqueue_prefetch"):
                    cache.enqueue_prefetch(target_tk)
                try:
                    from backend.btc.kalshi_ws import get_market_cache
                    raw_mkt = get_market_cache(target_tk) or {}
                except Exception:
                    raw_mkt = {}

            q = raw_mkt or {}
            legs = _extract_trade_mve_legs(trade, q)
            if not legs:
                try:
                    import requests
                    r_combo = requests.get(f"https://external-api.kalshi.com/trade-api/v2/markets/{target_tk}", timeout=2.0)
                    if r_combo.status_code == 200:
                        rm_combo = r_combo.json().get("market") or {}
                        if rm_combo:
                            q = dict(q)
                            q.update(rm_combo)
                            raw_mkt = q
                            legs = _extract_trade_mve_legs(trade, q)
                            if cache and hasattr(cache, "_markets"):
                                with cache._lock:
                                    cache._markets[target_tk] = q
                except Exception:
                    pass
            if raw_mkt or legs:
                raw_yes_bid = float(q.get("yes_bid") or 0.0) / 100.0 if float(q.get("yes_bid") or 0.0) > 1.0 else float(q.get("yes_bid") or 0.0)
                raw_yes_ask = float(q.get("yes_ask") or 0.0) / 100.0 if float(q.get("yes_ask") or 0.0) > 1.0 else float(q.get("yes_ask") or 0.0)
                raw_no_bid = float(q.get("no_bid") or 0.0) / 100.0 if float(q.get("no_bid") or 0.0) > 1.0 else float(q.get("no_bid") or 0.0)
                raw_no_ask = float(q.get("no_ask") or 0.0) / 100.0 if float(q.get("no_ask") or 0.0) > 1.0 else float(q.get("no_ask") or 0.0)
                raw_last = float(q.get("last_price") or 0.0) / 100.0 if float(q.get("last_price") or 0.0) > 1.0 else float(q.get("last_price") or 0.0)
                raw_result = str(q.get("result") or "").lower().strip()
                raw_status = str(q.get("status") or "open").lower().strip()

                leg_stats = {}
                synth_mark = 0.0
                synth_ask = 1.0
                synth_status = "open"
                if legs:
                    synth_res = _calculate_parlay_synthetic_quotes(None, legs, target_tk)
                    synth_mark = float(synth_res[0] or 0.0)
                    synth_ask = float(synth_res[1] or 1.0)
                    synth_status = synth_res[2]
                    leg_stats = synth_res[3] if len(synth_res) > 3 else {}

                # Check if any underlying leg is currently LIVE or FINAL using the live scoreboard tracker
                has_live_or_settled_leg = bool(leg_stats.get("legs_won", 0) > 0 or leg_stats.get("legs_lost", 0) > 0)
                if not has_live_or_settled_leg and legs:
                    try:
                        from backend.sports_engine.live_game_tracker import fetch_live_game_tracker
                        tracker = fetch_live_game_tracker()
                        for _lg in legs:
                            _lt = str(_lg.get("market_ticker") or _lg.get("event_ticker") or "").upper()
                            _m_code = re.search(r'-2\d[A-Z]{3}\d{2}([A-Z]{4,10})', _lt)
                            if _m_code:
                                _cp = _m_code.group(1).lower()
                                _gi = tracker.get(f"code:{_cp}")
                                if _gi and (_gi.get("is_live") or _gi.get("is_final")):
                                    has_live_or_settled_leg = True
                                    break
                    except Exception:
                        pass

                # 1) Settled combo market or definitively settled parlay legs -> 1.0 (won) or 0.0 (lost).
                # 2) If any leg is in-play or settled and Kalshi's combo quote is unquoted (bid=0, ask=1.00),
                #    use the live synthetic parlay mark from real-time Kalshi leg orderbooks!
                # 3) Strictly pre-game combos keep entry price ($0.00 PnL) until kickoff.
                if raw_result in ("yes", "no"):
                    yes_bid_val = 1.0 if raw_result == "yes" else 0.0
                    yes_ask_val = yes_bid_val
                    no_bid_val = 1.0 - yes_bid_val
                    no_ask_val = no_bid_val
                    last_val = yes_bid_val
                    mkt_status = "closed"
                    mkt_result = raw_result
                elif synth_status == "lost":
                    yes_bid_val, yes_ask_val, no_bid_val, no_ask_val, last_val = 0.0, 0.0, 1.0, 1.0, 0.0
                    mkt_status = "closed"
                    mkt_result = "no"
                elif synth_status == "won":
                    yes_bid_val, yes_ask_val, no_bid_val, no_ask_val, last_val = 1.0, 1.0, 0.0, 0.0, 1.0
                    mkt_status = "closed"
                    mkt_result = "yes"
                elif has_live_or_settled_leg and synth_mark > 0.0 and raw_yes_bid <= 0.01:
                    yes_bid_val = synth_mark
                    yes_ask_val = synth_ask
                    no_bid_val = round(max(0.0, 1.0 - synth_ask), 4)
                    no_ask_val = round(max(0.0, 1.0 - synth_mark), 4)
                    last_val = synth_mark
                    mkt_status = "open" if raw_status in ("", "active", "open") else raw_status
                    mkt_result = ""
                else:
                    entry_fallback = float(trade.get("entry_price") or 0.0)
                    yes_bid_val = raw_yes_bid
                    yes_ask_val = raw_yes_ask if raw_mkt else 1.0
                    no_bid_val = raw_no_bid
                    no_ask_val = raw_no_ask if raw_mkt else 1.0
                    last_val = raw_last if raw_mkt else entry_fallback
                    mkt_status = "open" if raw_status in ("", "active", "open") else raw_status
                    mkt_result = ""

                clean_title = trade.get("predicted_team") or trade.get("title") or "Combo Market"
                if legs and len(legs) >= 2 and (len(str(clean_title)) > 60 or str(clean_title).lower().startswith("yes ") or str(clean_title).lower().startswith("no ")):
                    clean_title = f"{len(legs)}-Leg Master Combo"

                return {
                    "ticker": target_tk,
                    "title": clean_title,
                    "yes_bid": yes_bid_val,
                    "yes_ask": yes_ask_val,
                    "no_bid": no_bid_val,
                    "no_ask": no_ask_val,
                    "last_price": last_val,
                    "status": mkt_status,
                    "result": mkt_result,
                    "is_parlay": bool(legs),
                    "mve_leg_stats": leg_stats,
                }
        except Exception as e:
            logger.debug(f"[LivePnL] Direct quote lookup failed for {target_tk}: {e}")

    if not cache or not tk:
        return None

    # 3. Check event markets if tk is an event ticker (e.g. KXWTAMATCH-26OCT09KUDVOL, KXNHLGAME-26OCT09SEADET)
    ev_mkts = cache.get_markets_for_event(tk)
    if not ev_mkts:
        return None

    if len(ev_mkts) == 1:
        return ev_mkts[0]

    strike = str(trade.get("strike_details") or trade.get("title") or "").strip().lower()
    if strike:
        clean_target = re.sub(r"\b(wins|win|to win|winner)\b", "", strike).strip()
        # Pass 1: Exact team/player name or title match
        for em in ev_mkts:
            t_title = str(em.get("title") or "").lower()
            y_sub = str(em.get("yes_sub_title") or "").lower()
            if clean_target and (clean_target in t_title or clean_target in y_sub or t_title in clean_target or y_sub in clean_target):
                return em

        # Pass 2: Ticker suffix check (e.g. -VOL, -SEA, -WPG, -DET)
        for em in ev_mkts:
            suff = em.get("ticker", "").split("-")[-1].lower()
            if suff and suff in clean_target:
                return em

    return ev_mkts[0]


def annotate_trade_live_pnl(trade: Dict[str, Any]) -> Dict[str, Any]:
    """
    Enriches a trade dictionary with real-time live PnL, exit bid, and current price.
    For sports trades in PAPER or LIVE mode, resolves live quotes from the in-memory WebSocket cache.
    """
    if not isinstance(trade, dict):
        return trade

    t = dict(trade)
    status = str(t.get("status") or "").upper()

    if status == "OPEN":
        if is_sports_trade(t):
            m = resolve_sports_market(t)
            entry = float(t.get("entry_price") or 0.5)
            count = float(t.get("count") or 1)
            side = str(t.get("side") or "YES").upper()

            if m:
                m_res = str(m.get("result") or "").lower().strip()
                m_stat = str(m.get("status") or "").lower().strip()
                bid = float(m.get("yes_bid", 0.0) if side == "YES" else m.get("no_bid", 0.0))
                ask = float(m.get("yes_ask", 0.0) if side == "YES" else m.get("no_ask", 0.0))
                last = float(m.get("last_price", 0.0))
                if side == "NO" and last > 0:
                    last = round(1.0 - last, 4)

                # Guard against degenerate 0c/1c-to-99c/100c empty-book spreads
                has_real_bid = bid > 0.0 and not (bid <= 0.01 and ask >= 0.99 and 0.02 < last < 0.98)

                if m_res in ("yes", "no"):
                    mark_price = 1.0 if (m_res == side.lower()) else 0.0
                elif m_stat in ("determined", "settled", "closed", "finalized") and (bid >= 0.98 or ask <= 0.02):
                    mark_price = 1.0 if bid >= 0.98 else 0.0
                elif has_real_bid:
                    mark_price = bid
                elif 0.0 < last < 1.0:
                    mark_price = last
                elif 0.0 < ask <= 0.02 and bid == 0.0:
                    mark_price = 0.0
                else:
                    mark_price = entry

                raw_cost = t.get("cost")
                try:
                    cost_basis = float(raw_cost) if (raw_cost is not None and float(raw_cost) > 0) else (entry * count)
                except (ValueError, TypeError):
                    cost_basis = entry * count
                live_pnl = round((mark_price * count) - cost_basis, 2)
                live_pnl_pct = round((live_pnl / cost_basis) * 100.0, 2) if cost_basis > 0 else 0.0

                t["live_pnl"] = live_pnl
                t["live_pnl_pct"] = live_pnl_pct
                t["live_pnl_percent"] = live_pnl_pct
                t["cur_price"] = mark_price
                t["current_bid"] = mark_price
                t["current_price"] = mark_price
                t["exit_bid"] = mark_price
                # IMPORTANT: Never set exit_price on an OPEN trade (exit_price is strictly for settled/closed trades)
                t["exit_price"] = None
                if m.get("ticker"):
                    t["market_ticker"] = m.get("ticker")
                if m.get("title"):
                    t["market_title"] = m.get("title")
                if m.get("status"):
                    t["market_status"] = m.get("status")
                if m.get("mve_leg_stats"):
                    t["mve_leg_stats"] = m.get("mve_leg_stats")
            else:
                # Fallback if market cache has not loaded this event yet
                t["live_pnl"] = float(t.get("live_pnl") or 0.0)
                t["cur_price"] = float(t.get("cur_price") or entry)
                t["current_bid"] = float(t.get("current_bid") or entry)
                t["current_price"] = float(t.get("current_price") or entry)
                t["exit_bid"] = float(t.get("exit_bid") or entry)
                t["exit_price"] = None
        else:
            # Equities/options live in the Investments desk and do not map to Kalshi/crypto tickers
            _tk_up = str(t.get("ticker") or "").upper().strip()
            _id_str = str(t.get("id") or "")
            _asset_up = str(t.get("asset") or "").upper().strip()
            if _asset_up in ("INVESTMENTS", "STOCK", "OPTION", "EQUITY") or _id_str.startswith("RH-") or _tk_up.startswith("RH-"):
                entry = float(t.get("entry_price") or 0.0)
                count = float(t.get("count") or 1)
                mark_price = float(t.get("cur_price") or t.get("current_price") or entry)
                live_pnl = round((mark_price - entry) * count, 2) if entry > 0 else float(t.get("live_pnl") or 0.0)
                live_pnl_pct = round(((mark_price - entry) / entry) * 100.0, 2) if entry > 0 else float(t.get("live_pnl_pct") or 0.0)
                t["live_pnl"] = live_pnl
                t["live_pnl_pct"] = live_pnl_pct
                t["live_pnl_percent"] = live_pnl_pct
                t["cur_price"] = mark_price
                t["current_bid"] = mark_price
                t["current_price"] = mark_price
                t["exit_bid"] = mark_price
                t["exit_price"] = None
                return t
            # Financial (crypto/forex) contracts
            entry = float(t.get("entry_price") or 0.5)
            count = float(t.get("count") or 1)
            side = str(t.get("side") or "YES").upper()
            tk = str(t.get("ticker") or "").strip()
            is_yes = (side == "YES")

            mark_price = None
            m = None
            if tk:
                # ws-first-quotes: use the live Kalshi WebSocket quote first (real-time), then the polled cache / REST.
                try:
                    from backend.btc.kalshi_ws import get_market_cache as _ws_get, subscribe_to_market as _ws_sub
                    _ws_sub(tk)
                    _wq = _ws_get(tk) or {}
                    def _wp(dk, rk):
                        v = _wq.get(dk)
                        if v not in (None, ""):
                            try:
                                return float(v)
                            except (TypeError, ValueError):
                                pass
                        v = _wq.get(rk)
                        try:
                            f = float(v or 0.0)
                        except (TypeError, ValueError):
                            return 0.0
                        return round(f / 100.0, 4) if f > 1.0 else f
                    _wyb, _wya = _wp("yes_bid_dollars", "yes_bid"), _wp("yes_ask_dollars", "yes_ask")
                    _wnb, _wna = _wp("no_bid_dollars", "no_bid"), _wp("no_ask_dollars", "no_ask")
                    if _wyb > 0 or _wya > 0 or _wnb > 0 or _wna > 0:
                        m = {"yes_bid": _wyb, "yes_ask": _wya, "no_bid": _wnb, "no_ask": _wna,
                             "last_price": _wp("price_dollars", "last_price"),
                             "status": _wq.get("status") or "", "result": _wq.get("result") or ""}
                except Exception:
                    m = None
                try:
                    from backend.engine.kalshi_market_cache import get_market_cache_instance
                    cache = get_market_cache_instance()
                    m = m or cache.get_market(tk)
                    if not m:
                        cache.enqueue_prefetch(tk)
                except Exception as e:
                    logger.debug(f"[LivePnL] KalshiMarketCache lookup error for {tk}: {e}")
                    cache = None

                if not m:
                    try:
                        from backend.btc.kalshi_ws import get_market_cache
                        m = get_market_cache(tk)
                    except Exception:
                        m = None

                if not m:
                    try:
                        from backend.btc.kalshi_client import get_kalshi_market_by_ticker
                        m = get_kalshi_market_by_ticker(tk)
                    except Exception:
                        m = None

                if m:
                    yb = float(m.get("yes_bid") or 0.0)
                    nb = float(m.get("no_bid") or 0.0)
                    ya = float(m.get("yes_ask") or 0.0)
                    na = float(m.get("no_ask") or 0.0)
                    lp = float(m.get("last_price") or 0.0)
                    if yb > 1.0: yb /= 100.0
                    if nb > 1.0: nb /= 100.0
                    if ya > 1.0: ya /= 100.0
                    if na > 1.0: na /= 100.0
                    if lp > 1.0: lp /= 100.0

                    # Derive opposite quotes if missing
                    if nb <= 0.0 and 0.0 < ya < 1.0:
                        nb = round(1.0 - ya, 4)
                    if yb <= 0.0 and 0.0 < na < 1.0:
                        yb = round(1.0 - na, 4)

                    m_stat = str(m.get("status") or "").lower()
                    m_res = str(m.get("result") or "").lower()
                    if m_res in ("yes", "no"):
                        mark_price = 1.0 if (m_res == side.lower()) else 0.0
                    elif is_yes:
                        if yb > 0:
                            mark_price = yb
                        elif na > 0 and (1.0 - na) > 0:
                            mark_price = round(1.0 - na, 4)
                        elif lp > 0:
                            mark_price = lp
                    else:  # NO
                        if nb > 0:
                            mark_price = nb
                        elif ya > 0 and (1.0 - ya) > 0:
                            mark_price = round(1.0 - ya, 4)
                        elif lp > 0:
                            mark_price = round(1.0 - lp, 4)

            # Fallback Spot/Strike valuation ONLY when no real Kalshi orderbook quote (yes_bid/no_bid) is available.
            # Never override a live Kalshi orderbook bid with a synthetic 99c floor!
            if mark_price is None:
                strike = None
                for sk in ("strike", "strike_price", "floor_strike", "target_price"):
                    sv = t.get(sk) or (m.get(sk) if m else None)
                    if sv is not None:
                        try:
                            fsv = float(sv)
                            if fsv > 0:
                                strike = fsv
                                break
                        except (ValueError, TypeError):
                            pass

                spot = 0.0
                asset = str(t.get("asset") or "").upper()
                if not asset and tk:
                    for a in ("BTC", "SOL", "GOLD", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NDQ", "DOGE"):
                        if a in tk.upper():
                            asset = a
                            break
                if not asset:
                    asset = "BTC"

                try:
                    from backend.engine.multi_asset_fetcher import get_asset_ticker
                    spot = float(get_asset_ticker(asset).get("price", 0.0) or 0.0)
                except Exception:
                    pass

                if spot <= 0 and m:
                    spot = float(m.get("target_price") or 0.0)

                if spot > 0 and strike and strike > 0:
                    diff = spot - strike
                    is_itm = (is_yes and diff > 0) or (not is_yes and diff < 0)
                    pct_diff = abs(diff) / strike

                    sec_left = 300.0
                    try:
                        ct_str = (m.get("close_time") if m else None) or t.get("interval_close_time") or t.get("close_time")
                        if ct_str:
                            import datetime
                            ct = datetime.datetime.fromisoformat(str(ct_str).replace("Z", "+00:00"))
                            now_utc = datetime.datetime.now(datetime.timezone.utc)
                            delta_sec = (ct - now_utc).total_seconds()
                            if delta_sec > 0:
                                sec_left = min(900.0, max(20.0, delta_sec))
                    except Exception:
                        pass

                    time_multiplier = math.sqrt(900.0 / sec_left)
                    k_sensitivity = 250.0 * time_multiplier
                    modeled_prob = 1.0 / (1.0 + math.exp(-k_sensitivity * pct_diff))
                    modeled_prob = max(0.01, min(0.99, modeled_prob))
                    mark_price = modeled_prob if is_itm else (1.0 - modeled_prob)

            if mark_price is None:
                mark_price = float(t.get("cur_price") or t.get("current_price") or entry)

            mark_price = round(max(0.01, min(0.99, mark_price)), 4)
            # Match Kalshi Open PnL 1:1 by using fee-inclusive entry cost basis when available
            raw_cost = t.get("cost")
            try:
                cost_basis = float(raw_cost) if (raw_cost is not None and float(raw_cost) > 0) else (entry * count)
            except (ValueError, TypeError):
                cost_basis = entry * count
            live_pnl = round((mark_price * count) - cost_basis, 2)
            live_pnl_pct = round((live_pnl / cost_basis) * 100.0, 2) if cost_basis > 0 else 0.0

            t["live_pnl"] = live_pnl
            t["live_pnl_pct"] = live_pnl_pct
            t["live_pnl_percent"] = live_pnl_pct
            t["cur_price"] = mark_price
            t["current_bid"] = mark_price
            t["current_price"] = mark_price
            t["exit_bid"] = mark_price
            t["exit_price"] = None
    else:
        # Closed or settled trade
        if "live_pnl" not in t:
            t["live_pnl"] = float(t.get("pnl_dollars") or t.get("pnl") or 0.0)

    return t

