"""
Shadow Income Ranker: Curates High-Certainty Single-Leg Harvest Plays
for Stage 2 Daily Wage generation and Stage 1 Sprint components.
"""

import logging
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import List, Dict, Any, Optional

from backend.sports_engine.ladder_picker import LadderPicker, extract_canonical_game_key, is_series_banned, is_trivial_or_low_quality_prop
from backend.sports_engine.master_capper import MasterSportsCapper
from backend.sports_engine.math.devig import devig_kalshi_two_way

logger = logging.getLogger(__name__)


def classify_shadow_prop_category(cand: Dict[str, Any]) -> tuple:
    """
    Classifies a candidate prop into strict Shadow Income single-leg safety tiers:
      - FLOOR_TOTAL: Discounted Totals (NBA Over 198.5-214.5, Under 230.5-236.5, Soccer Over 0.5/1.5, NHL Over 2.5/3.5, NFL Over 31.5)
      - THREE_PT_MADE: 1+ Threes Made on regular volume starters (Caruso, Murray, Lopez, Brunson 2+)
      - REBOUND_FLOOR: Floor Milestone Rebounds (Josh Hart 6+, Paul George 4+, KAT 8+)
      - SCORING_CEILING: Scoring Ceilings (Under/NO on High Ladders: SGA Under 35, KAT Under 25, Anunoby Under 20)
      - HEAVY_MONEYLINE: Moneyline Favorites with heavy market consensus (Tennis, NCAAF/NFL, NBA)
      - NHL_PUCK_LINE: NHL +1.5 Puck Line & Under 7.5/8.5 Game Totals (~76-82% hit rate)
      - NFL_TEASER_TOTAL: NFL/NCAAF Discounted Alternate Totals Over 31.5-35.5 or Under 54.5-58.5 (~78-83% hit rate)
      - UFC_FIGHT_FINISH: UFC Fight Goes Distance / Over 1.5 Rounds (~74-79% hit rate)
      - SOCCER_DOUBLE_CHANCE: Soccer Double Chance (1X/X2) & Over 1.5 Match Goals (~82-88% hit rate)
      - MILESTONE_PROP: Extended volume props (Phase 2 legacy)
      - PROTECTED_SPREAD: Double-digit alternate spreads (Phase 3 legacy)
    Returns: (prop_category_key, priority_phase, display_label)
    """
    sport = str(cand.get("sport") or cand.get("league") or "SPORTS").upper()
    matchup = str(cand.get("matchup") or cand.get("title") or "").upper()
    team = str(cand.get("team") or cand.get("line") or "").upper()
    line = str(cand.get("line") or "").upper()
    ticker = str(cand.get("ticker") or "").upper()
    mkt_type = str(cand.get("prop_type") or "").upper()
    side = str(cand.get("side") or "YES").upper()
    comb = f"{sport} {matchup} {team} {line} {ticker} {mkt_type} {side}".upper()

    # 1. 1+/2+ Threes Made on regular volume starters
    if any(k in comb for k in ("KXNBA3PT", "3-POINTERS", "THREES", "THREE", "3PT")):
        if any(w in comb for w in ("1+", "2+", "3+", "4+", "OVER 0.5", "OVER 1.5", "OVER 2.5")) and side == "YES":
            return "THREE_PT_MADE", 1, "Threes Made (Volume Starter)"

    # 2. Floor Milestone Rebounds (6+ rebounds; aligned with is_trivial_or_low_quality_prop)
    if any(k in comb for k in ("KXNBAREB", "REBOUNDS", "REBOUND", "REB")):
        if any(w in comb for w in ("6+", "7+", "8+", "9+", "10+")) and side == "YES":
            return "REBOUND_FLOOR", 1, "Floor Milestone Rebounds"

    # 3. Scoring Ceilings (Under / NO on High Ladders: SGA Under 35, KAT Under 25, Anunoby Under 20)
    if any(k in comb for k in ("KXNBAPTS", "POINTS", "PTS")):
        if side in ("NO", "UNDER") or any(u in comb for u in ("UNDER", "NOT")):
            return "SCORING_CEILING", 1, "Scoring Ceiling (Under/NO)"

    # 4. NHL +1.5 Puck Line & Under 7.5/8.5 Game Totals
    if "NHL" in sport or "KXNHL" in ticker:
        if ("+1.5" in comb or "PLUS 1.5" in comb) and ("SPREAD" in ticker or "PUCK" in comb):
            return "NHL_PUCK_LINE", 1, "NHL +1.5 Puck Line"
        if ("7.5" in comb or "8.5" in comb) and (side in ("NO", "UNDER") or "UNDER" in comb):
            return "NHL_PUCK_LINE", 1, "NHL Cushion Under (7.5/8.5)"

    # 5. NFL / NCAAF Discounted Alternate Totals (Over 31.5-35.5 or Under 54.5-58.5)
    if any(f_kw in sport for f_kw in ("NFL", "NCAAF", "FOOTBALL")) or any(t_kw in ticker for t_kw in ("KXNFL", "KXNCAAF")):
        if any(k in comb for k in ("31.5", "32.5", "33.5", "34.5", "35.5")) and (side == "YES" or "OVER" in comb):
            return "NFL_TEASER_TOTAL", 1, "Football Discounted Floor Total (31-35)"
        if any(k in comb for k in ("54.5", "55.5", "56.5", "57.5", "58.5")) and (side in ("NO", "UNDER") or "UNDER" in comb):
            return "NFL_TEASER_TOTAL", 1, "Football Cushion Ceiling Under (54-58)"
        if any(w in comb for w in ("RUSH YDS", "REC YDS", "PASS YDS", "RUSHING", "RECEIVING", "PASSING")):
            if any(n in comb for n in ("10+", "15+", "20+", "25+", "30+", "40+", "50+", "150+", "175+", "200+")) and side == "YES":
                return "NFL_FLOOR_PROP", 1, "NFL Floor Milestone Prop"

    # 6. Soccer Double Chance (1X/X2) & Match Goals Over 1.5
    if any(s_kw in sport for s_kw in ("SOC", "SOCCER", "EPL", "UCL", "LA LIGA")) or "KXSOC" in ticker:
        if any(dc_kw in comb for dc_kw in ("DOUBLE CHANCE", "1X", "X2", "OR DRAW", "DRAW OR")):
            return "SOCCER_DOUBLE_CHANCE", 1, "Soccer Double Chance (1X/X2)"
        if any(g_kw in comb for g_kw in ("OVER 1.5", "1.5 GOALS", "OVER 1.5 GOALS")) and side == "YES":
            return "SOCCER_DOUBLE_CHANCE", 1, "Soccer Match Goals Over 1.5"

    # 7. UFC Fight Goes Distance / Over 1.5 Rounds
    if "UFC" in sport or "MMA" in sport or "KXUFC" in ticker:
        if any(u_kw in comb for u_kw in ("DISTANCE", "GOES THE DISTANCE", "OVER 1.5 ROUNDS", "OVER 2.5 ROUNDS")):
            return "UFC_FIGHT_FINISH", 1, "UFC Fight Distance / Round Floor"

    # 8. Discounted Totals (NBA Over 198.5 - 214.5 or Cushion Unders 230.5-236.5, Soccer 0.5/1.5, NHL 2.5/3.5, NFL 31.5)
    floor_keywords = (
        "0.5", "1.5", "2.5", "3.5", "27.5", "28.5", "31.5", "34.5",
        "195.5", "198.5", "200.5", "202.5", "204.5", "207.5", "208.5", "209.5", "210.5", "211.5", "212.5", "214.5",
        "226.5", "227.5", "228.5", "229.5", "230.5", "234.5", "236.5"
    )
    if any(k in comb for k in floor_keywords) and any(w in comb for w in ("OVER", "UNDER", "TOTAL", "KXSOCTOTAL", "KXNHLTOTAL", "KXNBATOTAL", "KXNFLTOTAL")):
        return "FLOOR_TOTAL", 1, "Discounted Game Total"

    # 9. Heavy Moneyline Favorites
    is_ml_market = any(x in ticker for x in ("GAME", "MATCH")) or "MONEYLINE" in comb or "ML" in comb
    is_not_submarket = not any(x in ticker for x in ("TOTAL", "SPREAD", "REB", "PTS", "AST", "3PT", "TEAMTOTAL"))
    if is_ml_market and is_not_submarket:
        return "HEAVY_MONEYLINE", 1, "Heavy Moneyline Favorite"

    # 10. Milestone Volume Props (Phase 2 legacy)
    if any(x in ticker for x in ("KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNHLSAVE")) or any(x in comb for x in ("15+ PTS", "14.5", "15.5", "8+ REB", "20+ SAVES", "SAVE")):
        return "MILESTONE_PROP", 2, "Milestone Volume Prop"

    # 11. Protected Alternate Spreads (Phase 3 legacy)
    if ("+1.5" in comb or "PLUS 1.5" in comb or "+10.5" in comb or "+11.5" in comb or "+12.5" in comb or "+13.5" in comb or "+14.5" in comb) and ("SPREAD" in ticker or "SPREAD" in comb):
        return "PROTECTED_SPREAD", 3, "Protected Alternate Spread"

    return "UNCLASSIFIED", 4, "Other Prop"


def classify_schedule_wave(dt: Optional[datetime]) -> tuple:
    """
    Classifies an event start time into the official Shadow Income Velocity Waves:
      Weekday (Mon-Fri):
        - Wave 1: Midday (12:00 PM – 3:30 PM ET) -> European Soccer / Tennis
        - Wave 2: Late Afternoon (3:30 PM – 6:45 PM ET) -> Late Soccer / Early NHL
        - Wave 3: Prime Time (6:45 PM – 9:45 PM ET) -> NBA / NHL / MNF-TNF
        - Wave 4: Nightcap (9:45 PM – 2:00 AM ET) -> West Coast NBA / NHL
      Weekend (Sat-Sun):
        - Wave 1: Breakfast (7:00 AM – 11:30 AM ET) -> Premier League / Serie A
        - Wave 2: Early Afternoon (11:30 AM – 3:30 PM ET) -> NFL 1PM / CFB Noon
        - Wave 3: Late Afternoon (3:30 PM – 7:15 PM ET) -> NFL 4PM / CFB 3:30PM
        - Wave 4: Prime Time (7:15 PM – 10:15 PM ET) -> SNF / CFB Prime / UFC Main
        - Wave 5: Nightcap (10:15 PM – 2:00 AM ET) -> West Coast CFB / NBA / UFC
    Returns: (wave_num, wave_title, wave_window, day_type)
    """
    if not dt:
        return 0, "Flexible Wave", "Anytime", "ALL"
    try:
        event_et = dt.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        return 0, "Flexible Wave", "Anytime", "ALL"
    is_weekend = event_et.weekday() in (5, 6)
    hour = event_et.hour + event_et.minute / 60.0

    if not is_weekend:
        day_type = "WEEKDAY"
        if hour < 15.5:
            return 1, "Wave 1: Midday", "12:00 PM – 3:30 PM ET", day_type
        elif hour < 18.75:
            return 2, "Wave 2: Late Afternoon", "3:30 PM – 6:45 PM ET", day_type
        elif hour < 21.75:
            return 3, "Wave 3: Prime Time", "7:00 PM – 9:45 PM ET", day_type
        else:
            return 4, "Wave 4: Nightcap", "10:00 PM – 12:30 AM ET", day_type
    else:
        day_type = "WEEKEND"
        if hour < 11.5:
            return 1, "Wave 1: Breakfast", "7:30 AM – 11:30 AM ET", day_type
        elif hour < 15.5:
            return 2, "Wave 2: Early Afternoon", "12:00 PM – 3:30 PM ET", day_type
        elif hour < 19.25:
            return 3, "Wave 3: Late Afternoon", "4:00 PM – 7:15 PM ET", day_type
        elif hour < 22.25:
            return 4, "Wave 4: Prime Time", "7:30 PM – 10:15 PM ET", day_type
        else:
            return 5, "Wave 5: Nightcap", "10:30 PM – 1:30 AM ET", day_type


class ShadowIncomeRanker:
    """Ranks and curates optimal single-leg harvest plays with positive net EV."""

    MIN_CONFIDENCE_PCT: float = 72.0
    MIN_PRICE: float = 0.62
    MAX_PRICE: float = 0.82
    TOP_N_HARVEST: int = 15
    ALLOWED_PROP_CATEGORIES = {"FLOOR_TOTAL", "THREE_PT_MADE", "REBOUND_FLOOR", "SCORING_CEILING", "HEAVY_MONEYLINE", "NHL_PUCK_LINE", "NFL_TEASER_TOTAL", "SOCCER_DOUBLE_CHANCE", "UFC_FIGHT_FINISH", "NFL_FLOOR_PROP", "MILESTONE_PROP"}  # Phase 1 default

    _cached_picks: Optional[List[Dict[str, Any]]] = None
    _cached_time: float = 0.0
    _cached_key: Optional[tuple] = None
    _cache_lock = threading.Lock()

    @classmethod
    def get_top_harvest_picks(
        cls,
        target_date: Optional[str] = None,
        bankroll: float = 500.0,
        stage: str = "HARVEST",
        harvest_stake: float = 250.0,
        force_refresh: bool = False,
        candidates: Optional[List[Dict[str, Any]]] = None,
        allowed_categories: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        """
        Scans all available sports candidates for high-certainty single legs,
        evaluates Net EV, and sizes trade based on Sprint vs Harvest stage.
        """
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today_str = target_date or now_et.strftime("%Y-%m-%d")

        active_categories = allowed_categories if allowed_categories is not None else cls.ALLOWED_PROP_CATEGORIES
        cat_key = tuple(sorted(list(active_categories)))
        cache_key = (today_str, round(bankroll, 2), stage, round(harvest_stake, 2), cat_key)
        now_ts = time.time()
        if not force_refresh and candidates is None:
            with cls._cache_lock:
                if cls._cached_picks is not None:
                    if (now_ts - cls._cached_time >= 300.0) and not getattr(cls, "_is_bg_refreshing", False):
                        cls._is_bg_refreshing = True
                        def _do_bg():
                            try:
                                cls.get_top_harvest_picks(
                                    target_date=target_date,
                                    bankroll=bankroll,
                                    stage=stage,
                                    harvest_stake=harvest_stake,
                                    force_refresh=True,
                                    allowed_categories=allowed_categories,
                                )
                            finally:
                                cls._is_bg_refreshing = False
                        threading.Thread(target=_do_bg, daemon=True, name="ShadowIncomeHarvestRefresh").start()
                    return [dict(p) for p in cls._cached_picks]

                # Check disk cache before falling back to empty list on cold boot
                if cls._cached_picks is None:
                    try:
                        import os, json
                        cache_path = os.path.join(os.path.dirname(__file__), "..", "data", "shadow_income_cache.json")
                        if os.path.exists(cache_path):
                            with open(cache_path, "r", encoding="utf-8") as f:
                                disk_data = json.load(f)
                                cls._cached_picks = disk_data.get("picks", [])
                                cls._cached_time = disk_data.get("time", 0.0)
                    except Exception:
                        pass

                # If cache is completely cold (first boot) and not already refreshing, start background warm
                if getattr(cls, "_is_bg_refreshing", False):
                    return [dict(p) for p in cls._cached_picks] if cls._cached_picks else []
                cls._is_bg_refreshing = True
                def _do_cold_bg():
                    try:
                        cls.get_top_harvest_picks(
                            target_date=target_date,
                            bankroll=bankroll,
                            stage=stage,
                            harvest_stake=harvest_stake,
                            force_refresh=True,
                            allowed_categories=allowed_categories,
                        )
                    finally:
                        cls._is_bg_refreshing = False
                threading.Thread(target=_do_cold_bg, daemon=True, name="ShadowIncomeColdWarm").start()
                return [dict(p) for p in cls._cached_picks] if cls._cached_picks else []

        if not force_refresh and candidates is not None:
            with cls._cache_lock:
                if (
                    cls._cached_picks is not None
                    and getattr(cls, "_cached_key", None) == cache_key
                    and (now_ts - cls._cached_time < 300.0)
                ):
                    return [dict(p) for p in cls._cached_picks]

        if candidates is not None:
            all_candidates = list(candidates)
        else:
            all_candidates = LadderPicker.extract_candidates_for_shadow_income()
            if not all_candidates:
                all_candidates = LadderPicker.extract_speedrun_candidates()
            if not all_candidates:
                all_candidates = LadderPicker.extract_high_probability_candidates()

        floor_time = now_et - timedelta(minutes=45)
        daily_horizon = now_et + timedelta(hours=30.0)

        valid_pool = [
            c for c in all_candidates
            if c.get("start_dt") and floor_time <= c["start_dt"] <= daily_horizon
        ]
        if not valid_pool:
            valid_pool = all_candidates[:12]

        # Pre-filter by price band & ban list BEFORE running ESPN verification so in-band legs are never sliced out
        valid_pool = [
            c for c in valid_pool
            if cls.MIN_PRICE <= float(c.get("price") or 0.0) <= cls.MAX_PRICE
            and not is_series_banned(c.get("ticker", ""), c.get("event_ticker", ""), str(c.get("matchup") or c.get("title") or ""))
        ]

        # Deep-research ESPN gate (full-season EV, L5 form, home/away splits, small-sample traps)
        try:
            import concurrent.futures as _cf_si
            from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history as _verify_si_hist
            _to_chk = valid_pool[:48]
            _hv_map = {}
            if _to_chk:
                with _cf_si.ThreadPoolExecutor(max_workers=min(8, len(_to_chk))) as _ex_si:
                    _futs = [_ex_si.submit(_verify_si_hist, c, "SHADOW_INCOME") for c in _to_chk]
                    for c_it, fut in zip(_to_chk, _futs):
                        try:
                            _hv_map[str(c_it.get("ticker") or "")] = fut.result(timeout=6.0)
                        except Exception:
                            pass
            _vetted_pool = []
            for c_it in valid_pool:
                _hv = _hv_map.get(str(c_it.get("ticker") or ""))
                _c_px = float(c_it.get("price") or 0.0)
                if _hv and _hv.get("verified"):
                    if not _hv.get("passed", True):
                        continue
                    # High-price tier (>=75c): require >= 86% ESPN hit rate to protect against 4:1 loss asymmetry
                    if _c_px >= 0.75:
                        _eff_hr = float(_hv.get("season_hit_rate") or _hv.get("l10_hit_rate") or 0.0)
                        if _eff_hr < 86.0:
                            continue
                    c_it["season_hit_rate"] = _hv.get("season_hit_rate")
                    c_it["season_edge_pct"] = _hv.get("season_edge_pct")
                    if _hv.get("note"):
                        c_it["history_note"] = _hv.get("note")
                elif _c_px >= 0.75:
                    # Fail-closed on unverified 75c-82c legs
                    continue
                _vetted_pool.append(c_it)
            valid_pool = _vetted_pool
        except Exception as _si_hv_err:
            logger.debug(f"[ShadowIncomeRanker] Deep-research ESPN gate skipped: {_si_hv_err}")

        scored: List[Dict[str, Any]] = []
        seen_events: List[str] = []
        seen_sports: List[str] = []

        for cand in valid_pool:
            sport = str(cand.get("sport") or cand.get("league") or "SPORTS").upper()
            matchup = str(cand.get("matchup") or cand.get("title") or "Matchup")
            team = str(cand.get("team") or cand.get("line") or "Pick")
            market_type = str(cand.get("prop_type") or "Moneyline")
            price = float(cand.get("price") or 0.75)

            if not (cls.MIN_PRICE <= price <= cls.MAX_PRICE):
                continue

            if is_series_banned(cand.get("ticker", ""), cand.get("event_ticker", ""), matchup):
                continue

            prop_cat, prop_phase, prop_label = classify_shadow_prop_category(cand)
            if active_categories and prop_cat != "MILESTONE_PROP" and prop_cat not in active_categories:
                continue

            raw_conf = cand.get("confidence")
            if raw_conf is not None:
                base_conf = float(raw_conf)
            else:
                devig_p, _ = devig_kalshi_two_way(
                    cand.get("yes_ask"),
                    cand.get("no_ask"),
                    cand.get("yes_bid"),
                    cand.get("no_bid"),
                    side=str(cand.get("side", "YES")),
                )
                base_conf = round(devig_p * 100.0, 2) if devig_p is not None else (price * 100.0)

            # Evaluate net EV & edge using MasterSportsCapper models
            capper_eval = MasterSportsCapper.evaluate_capper_edge(
                sport=sport,
                matchup=matchup,
                pick_name=team,
                market_type=market_type,
                model_win_prob=base_conf,
                kalshi_price_dollars=price,
                situational_factors=cand.get("situational_factors"),
                bankroll=bankroll,
                max_bankroll_pct=4.0
            )

            conf = float(capper_eval.get("model_win_pct") or base_conf)
            edge = float(capper_eval.get("raw_edge_pct", capper_eval.get("edge_pct", 0.0)))
            ev = float(capper_eval.get("net_ev_pct", capper_eval.get("ev_pct", 0.0)))

            if conf < cls.MIN_CONFIDENCE_PCT:
                continue

            game_key = cand.get("game_key") or extract_canonical_game_key(cand)
            # Anti-Clustering: Allow up to 3 top picks per game so Daily Singles surfaces full slate depth
            if seen_events.count(game_key) >= 3:
                continue

            # Cross-Sport Diversification: Maximum 5 picks per sport/league (still strictly 1 pick per game)
            sport_count = sum(1 for s in seen_sports if s == sport)
            if sport_count >= 5:
                continue

            if not capper_eval.get("is_plus_ev", True) or float(capper_eval.get("net_ev_dollars", 0.01)) <= 0.0:
                logger.info(f"[ShadowIncome Guard] Rejecting {cand.get('ticker')}: Negative post-fee Net EV ({ev:.2f}%).")
                continue

            # Determine wager sizing from configured harvest_stake (capped to active bankroll)
            stage_norm = str(stage or "HARVEST").upper()
            if float(harvest_stake or 0.0) > 0.0 and (stage_norm == "HARVEST" or float(harvest_stake) <= bankroll):
                wager = round(max(0.50, min(bankroll, float(harvest_stake))), 2)
            else:
                # Safe micro-stake in Sprint stage: flat $1.00 if bankroll < $50, else max 5% (kills the 50% drawdown trap)
                if bankroll < 50.0:
                    wager = 1.00
                else:
                    wager = round(max(1.0, bankroll * 0.05), 2)

            potential_payout = round(wager / price, 2) if price > 0 else 0.0
            net_profit_on_win = round(potential_payout - wager, 2)

            raw_hist = cand.get("historical_hit_rate") or capper_eval.get("historical_hit_rate")
            if raw_hist is not None and float(raw_hist) > 0:
                hit_rate = float(raw_hist)
            else:
                hit_rate = conf

            # Empirical Audit Guard 1: Positive Edge Over Price Gatekeeper (Filter out coin-flip traps)
            price_pct = price * 100.0
            if conf < (price_pct + 5.0) or hit_rate < 70.0:
                logger.info(f"[ShadowIncome Guard] Rejecting {cand.get('ticker')}: Insufficient edge or hit rate (Hit={hit_rate:.1f}%, Conf={conf:.1f}% vs Price={price_pct:.1f}%).")
                continue

            # Empirical Audit Guard 2: Tennis Overconfidence Deflator (Prevents WTA/ATP upsets like Cirstea vs Shubladze)
            if any(t_kw in sport for t_kw in ("TEN", "TENNIS", "ATP", "WTA")):
                if (conf - hit_rate) > 4.0:
                    conf = hit_rate + 1.5
                if hit_rate < (price_pct + 2.5):
                    logger.info(f"[ShadowIncome Guard] Rejecting Tennis pick {cand.get('ticker')}: Insufficient base-rate cushion over price ({hit_rate:.1f}% vs {price_pct:.1f}%).")
                    continue

            # Empirical Audit Guard 3: NHL Team Total Under Trap Guard
            # Under 3.5 team totals (e.g. Anaheim Ducks Over 3.5 NO @ $0.70) requires >= 6.0% historical edge
            if "NHL" in sport and ("UNDER" in team.upper() or "NO" in str(cand.get("side", "")).upper()) and hit_rate < (price_pct + 6.0):
                logger.info(f"[ShadowIncome Guard] Rejecting NHL Under/NO {cand.get('ticker')}: Insufficient edge ({hit_rate:.1f}% vs {price_pct:.1f}%).")
                continue

            seen_events.append(game_key)
            seen_sports.append(sport)

            w_num, w_title, w_window, w_day = classify_schedule_wave(cand.get("start_dt"))

            scored.append({
                "ticker": cand.get("ticker"),
                "event_ticker": cand.get("event_ticker"),
                "sport": sport,
                "league": cand.get("league") or sport,
                "matchup": matchup,
                "pick_name": team,
                "line": cand.get("line") or "Pick",
                "side": cand.get("side", "YES"),
                "price": price,
                "odds_pct": int(price * 100),
                "model_prob": conf,
                "edge_pct": edge,
                "ev_pct": ev,
                "historical_hit_rate": hit_rate,
                "wager": wager,
                "potential_payout": potential_payout,
                "net_profit_on_win": net_profit_on_win,
                "start_time": (cand["start_dt"].isoformat() if cand.get("start_dt") else cand.get("start_time")),
                "kickoff_display": cand.get("start_time") or (cand["start_dt"].isoformat() if cand.get("start_dt") else None),
                "start_dt": cand.get("start_dt"),
                "prop_category": prop_cat,
                "prop_phase": prop_phase,
                "prop_label": prop_label,
                "wave_num": w_num,
                "wave_title": w_title,
                "wave_window": w_window,
                "wave_day_type": w_day,
                "thesis": cand.get("thesis") or f"{hit_rate:.1f}% historical hit rate with +{edge:.1f}% market edge."
            })

        # Wave Velocity Priority Pipeline:
        # Sort chronologically by Schedule Wave and start_dt so early daytime action
        # fires first, finishes, and recycles capital before evening/nightcap slates.
        def _sort_key(x):
            s_dt = x.get("start_dt")
            if s_dt:
                diff_sec = max(0.0, (s_dt - now_et).total_seconds())
                # Bucket 0: Imminent within 4 hours (immediate execution wave)
                # Bucket 1: Same day upcoming (Wave 2, 3, 4)
                # Bucket 2: Next day future waves
                bucket = 0 if diff_sec <= 14400 else (1 if diff_sec <= 64800 else 2)
                w_num = int(x.get("wave_num") or 99)
                return (bucket, w_num, s_dt, -x["historical_hit_rate"], -x["edge_pct"])
            return (3, 99, datetime.max.replace(tzinfo=ZoneInfo("America/New_York")), -x["historical_hit_rate"], -x["edge_pct"])

        scored.sort(key=_sort_key)
        top_picks = scored[:cls.TOP_N_HARVEST]

        # Gemini Sports Syndicate Arbiter Audit (Capital Guard & Institutional Theses)
        try:
            from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter, is_sports_ai_available
            if is_sports_ai_available("SHADOW_INCOME") and top_picks:
                audited = GeminiSportsArbiter.audit_shadow_income_harvest(top_picks, top_n=cls.TOP_N_HARVEST)
                if audited:
                    top_picks = audited
        except Exception as e:
            logger.warning(f"[ShadowIncomeRanker] Gemini Sports audit pass: {e}")

        # Assign rank numbers 1..N
        for idx, p in enumerate(top_picks):
            p["rank_num"] = idx + 1

        with cls._cache_lock:
            cls._cached_picks = top_picks
            cls._cached_time = now_ts
            cls._cached_key = cache_key
            try:
                import os, json
                cache_path = os.path.join(os.path.dirname(__file__), "..", "data", "shadow_income_cache.json")
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump({"time": now_ts, "picks": top_picks}, f, default=str)
            except Exception:
                pass

        return top_picks





