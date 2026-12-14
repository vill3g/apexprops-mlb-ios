"""
Singles Ranker: Curates the Top 10 highest quality, most profitable single-leg sports picks per day.
Evaluates market edge, Net Expected Value (incorporating Kalshi taker fees), AI model win probability,
and chronological game spacing across live Kalshi slates.
"""

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import List, Dict, Any, Optional

from backend.sports_engine.ladder_picker import LadderPicker, extract_canonical_game_key, is_series_banned, is_trivial_or_low_quality_prop
from backend.sports_engine.master_capper import MasterSportsCapper, calculate_kalshi_taker_fee
from backend.sports_engine.math.devig import devig_kalshi_two_way

logger = logging.getLogger(__name__)

class DailySinglesRanker:
    """
    Ranks prospective sports single legs and selects the Daily Top 10 highest-quality picks.
    """

    MIN_CONFIDENCE_PCT: float = 70.0
    MIN_PRICE: float = 0.65       # Focus on high-conviction value picks (65% to 89% odds)
    MAX_PRICE: float = 0.89
    MIN_EDGE_PCT: float = 2.5      # Minimum 2.5% market edge over Kalshi implied odds
    TOP_N_DAILY: int = 10

    @classmethod
    def get_top_5_daily_singles(
        cls,
        target_date: Optional[str] = None,
        bankroll: float = 1000.0,
        risk_pct: float = 2.5
    ) -> List[Dict[str, Any]]:
        """
        Scans all available sports candidates for the target date (or today),
        evaluates master handicapper edge & net EV, and returns the top 10 ranked picks.
        """
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today_str = target_date or now_et.strftime("%Y-%m-%d")

        # 1. Extract candidates from live market cache / slates
        all_candidates = LadderPicker.extract_speedrun_candidates()
        if not all_candidates:
            all_candidates = LadderPicker.extract_high_probability_candidates()

        floor_time = now_et - timedelta(minutes=15)
        # Limit horizon to today's slate (within 28 hours) so all 10 picks trade and settle today
        daily_horizon = now_et + timedelta(hours=28.0)
        valid_pool = [
            c for c in all_candidates
            if c.get("start_dt") and floor_time <= c["start_dt"] <= daily_horizon
        ]
        # If fewer than 10 available within 28 hours, fall back to 48 hours
        if len(valid_pool) < cls.TOP_N_DAILY:
            valid_pool = [
                c for c in all_candidates
                if c.get("start_dt") and floor_time <= c["start_dt"] <= (now_et + timedelta(hours=48.0))
            ]

        # 2. Score each candidate through MasterCapper for net EV and Edge
        scored_candidates: List[Dict[str, Any]] = []
        seen_events = set()

        for cand in valid_pool:
            sport = str(cand.get("sport") or "SPORTS").upper()
            matchup = str(cand.get("matchup") or cand.get("title") or "Matchup")
            team = str(cand.get("team") or cand.get("line") or "Pick")
            market_type = str(cand.get("prop_type") or "Moneyline")
            price = float(cand.get("price") or 0.75)

            if not (cls.MIN_PRICE <= price <= cls.MAX_PRICE):
                continue

            # Hard gatekeeper: purge banned lottery series
            if is_series_banned(cand.get("ticker", ""), cand.get("event_ticker", ""), cand.get("matchup", "")) or is_trivial_or_low_quality_prop(cand):
                continue

            raw_conf = cand.get("confidence")
            if raw_conf is not None:
                conf = float(raw_conf)
            else:
                devig_p, _ = devig_kalshi_two_way(
                    cand.get("yes_ask"),
                    cand.get("no_ask"),
                    cand.get("yes_bid"),
                    cand.get("no_bid"),
                    side=str(cand.get("side", "YES")),
                )
                conf = round(devig_p * 100.0, 2) if devig_p is not None else (price * 100.0)
            if conf < cls.MIN_CONFIDENCE_PCT:
                continue

            # Deduplicate by canonical game key to avoid 2 picks in the same game
            game_key = cand.get("game_key") or extract_canonical_game_key(cand)
            if game_key in seen_events:
                continue

            # Evaluate capper edge
            capper_eval = MasterSportsCapper.evaluate_capper_edge(
                sport=sport,
                matchup=matchup,
                pick_name=team,
                market_type=market_type,
                model_win_prob=conf,
                kalshi_price_dollars=price,
                situational_factors=cand.get("situational_factors"),
                bankroll=bankroll,
                max_bankroll_pct=risk_pct
            )

            adj_conf = float(capper_eval.get("model_win_pct") or conf)
            edge_pct = float(capper_eval.get("raw_edge_pct") if capper_eval.get("raw_edge_pct") is not None else (adj_conf - (price * 100.0)))
            net_ev_pct = float(capper_eval.get("net_ev_pct") or 0.0)

            # Quality gate: must satisfy minimum raw edge AND strictly positive net EV after Kalshi taker fees
            if edge_pct < cls.MIN_EDGE_PCT or net_ev_pct <= 0.0:
                continue

            start_dt = cand.get("start_dt")
            start_iso = cand.get("start_time_iso") or (start_dt.isoformat() if start_dt else "")
            duration = float(cand.get("duration_hrs") or 2.0)
            priority_tier = int(cand.get("priority_tier") or 2)

            # Combined quality score: prioritizes Net EV, Win Probability, and Priority Tier
            quality_score = round(
                (net_ev_pct * 1.5) + (edge_pct * 1.0) + (adj_conf * 0.5) - (priority_tier * 2.0),
                2
            )

            scored_candidates.append({
                "ticker": cand["ticker"],
                "event_ticker": cand.get("event_ticker") or cand["ticker"],
                "game_key": game_key,
                "sport": sport,
                "matchup": matchup,
                "pick_name": team,
                "line": cand.get("line") or cand.get("strike_details") or "Moneyline",
                "side": cand.get("side", "YES"),
                "price": round(price, 4),
                "odds_pct": int(round(price * 100)),
                "model_prob": round(adj_conf, 1),
                "edge_pct": round(edge_pct, 1),
                "net_ev_pct": round(net_ev_pct, 1),
                "quality_score": quality_score,
                "priority_tier": priority_tier,
                "start_time": start_iso,
                "start_dt": start_dt,
                "duration_hrs": duration,
                "prop_type": market_type,
            })
            seen_events.add(game_key)

        # 3. Sort by: Quality Score (descending), then chronological start time
        scored_candidates.sort(key=lambda x: (
            -x["quality_score"],
            x["start_dt"] if x["start_dt"] else datetime.max.replace(tzinfo=ZoneInfo("America/New_York"))
        ))

        # Select top 10
        top_5 = scored_candidates[:cls.TOP_N_DAILY]

        # Re-sort the final 5 chronologically so the user sees their slate progression across the day
        top_5.sort(key=lambda x: x["start_dt"] if x["start_dt"] else datetime.max.replace(tzinfo=ZoneInfo("America/New_York")))

        # Assign rank 1..10
        for idx, p in enumerate(top_5, 1):
            p["rank"] = idx
            # Clean up non-serializable datetime
            if "start_dt" in p:
                del p["start_dt"]

        return top_5
