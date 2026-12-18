"""
ShadowTrader Native Sports Prediction Client.
Generates in-process sports simulations, probabilities, edges, and explanations
with zero outbound HTTP loopbacks to port 8057.
"""

import logging
import re
import time
import threading
from typing import Dict, List, Any, Optional, Tuple

from backend.sports_engine.math.devig import american_to_implied, calculate_ev
from backend.sports_engine.math.calibrator import calibrate_probability
from backend.sports_engine.simulators.mlb_simulator import simulate_mlb_game
from backend.sports_engine.simulators.nhl_simulator import simulate_hockey_match
from backend.sports_engine.simulators.nfl_simulator import simulate_nfl_matchup
from backend.sports_engine.simulators.soccer_simulator import simulate_soccer_match
from backend.sports_engine.simulators.tennis_simulator import simulate_tennis_match
from backend.sports_engine.simulators.ufc_simulator import simulate_ufc_fight
from backend.sports_engine.simulators.nba_simulator import simulate_nba_matchup
from backend.sports_engine.explainer import generate_pick_explanation

logger = logging.getLogger(__name__)

_MEM_PICKS_CACHE: Dict[str, Tuple[float, Any]] = {}
_MEM_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 90.0  # seconds


class NativeSportsClient:
    """In-process native sports AI prediction engine."""

    def __init__(self):
        self._cache_time = 0.0
        self._cached_picks: List[Dict[str, Any]] = []

    def fetch_latest_picks(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Returns the active list of sports AI predictions."""
        now = time.time()
        with _MEM_CACHE_LOCK:
            if not force_refresh and self._cached_picks and (now - self._cache_time < _CACHE_TTL):
                return list(self._cached_picks)

        # Generate fresh native predictions across all active sports
        picks: List[Dict[str, Any]] = []

        # 1. Inspect open Kalshi sports events to generate tailored predictions for current slate
        try:
            from backend.routes.engine_sports import _fetch_kalshi_series_events, _SPORTS_SERIES_MAP
            _allowed_suffixes = ("GAME", "MATCH", "FIGHT", "SPREAD", "TOTAL")
            for sport_name, series_list in _SPORTS_SERIES_MAP.items():
                for series_ticker in series_list:
                    if not any(series_ticker.endswith(sfx) for sfx in _allowed_suffixes):
                        continue
                    try:
                        events = _fetch_kalshi_series_events(series_ticker)
                        for ev in events[:30]:  # Full active slate per series
                            tk = ev.get("event_ticker") or ev.get("ticker")
                            title = (ev.get("title") or "").strip()
                            sub = (ev.get("sub_title") or "").strip()
                            eff_title = title if (title and re.search(r'\s+(?:vs\.?|at|@)\s+', title, re.IGNORECASE)) else f"{title} {sub}".strip()
                            m_price = None
                            ev_markets = ev.get("markets")
                            if isinstance(ev_markets, list) and ev_markets:
                                m0 = ev_markets[0]
                                raw_p = m0.get("yes_ask_dollars") or m0.get("yes_ask") or m0.get("last_price_dollars") or m0.get("last_price")
                                if raw_p is not None:
                                    try:
                                        pv = float(raw_p)
                                        pv = pv / 100.0 if pv > 1.0 else pv
                                        if 0.01 <= pv <= 0.99:
                                            m_price = round(pv, 2)
                                    except (TypeError, ValueError):
                                        pass
                            pred = self.predict_for_event(tk, title=eff_title, sport=sport_name, market_price=m_price)
                            if pred:
                                picks.append(pred)
                    except Exception as e:
                        logger.debug(f"[NativeSportsClient] Series {series_ticker} scan error: {e}")
        except Exception as e:
            logger.debug(f"[NativeSportsClient] Kalshi series scan error: {e}")

        # Fallback / baseline simulated slate if no active Kalshi events are currently open
        if not picks:
            picks.extend(self._generate_baseline_slate())

        with _MEM_CACHE_LOCK:
            self._cached_picks = picks
            self._cache_time = now

        return list(picks)

    def predict_for_event(
        self,
        event_ticker: str,
        title: str = "",
        sport: str = "",
        market_price: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Generates an on-demand native AI simulation and explanation for a specific Kalshi sports event.
        Zero external HTTP roundtrips.
        """
        if not event_ticker:
            return None

        tk_clean = str(event_ticker).upper().strip()
        title_clean = str(title or "").strip()

        # 1. Infer sport
        s = (sport or "").upper()
        if s == "BASKETBALL":
            s = "NBA"
        if not s:
            if "NCAAB" in tk_clean or "CBB" in tk_clean:
                s = "NCAAB"
            elif "WNBA" in tk_clean:
                s = "WNBA"
            elif "NBA" in tk_clean:
                s = "NBA"
            elif "NHL" in tk_clean or "HOCKEY" in tk_clean:
                s = "NHL"
            elif "NFL" in tk_clean:
                s = "NFL"
            elif "MLB" in tk_clean:
                s = "MLB"
            elif any(k in tk_clean for k in ("EPL", "MLS", "SOC")):
                s = "SOC"
            elif any(k in tk_clean for k in ("ATP", "WTA", "TEN")):
                s = "TEN"
            elif "UFC" in tk_clean:
                s = "UFC"
            elif any(k in tk_clean for k in ("NPB", "KBO")):
                s = "NPB/KBO"
            else:
                s = "SPORTS"

        # 2. Extract teams / matchup from title or ticker
        team_a, team_b = self._parse_matchup(tk_clean, title_clean)
        if not team_a or not team_b:
            team_a = "Team A"
            team_b = "Team B"

        matchup_str = f"{team_a} vs {team_b}"

        # 3. Determine market type
        market_type = "MONEYLINE"
        if "TOTAL" in tk_clean or "TOTAL" in title_clean.upper():
            market_type = "TOTAL"
        elif "SPREAD" in tk_clean or "SPREAD" in title_clean.upper():
            market_type = "SPREAD"

        # 4. Run appropriate native simulator
        sim_res = {}
        pick = team_a
        win_prob = 50.0
        edge = 0.0

        if s == "NHL":
            sim_res = simulate_hockey_match(home_team=team_b, away_team=team_a)
            if market_type == "TOTAL":
                pick = f"Over {sim_res.get('total_line', 5.5)}"
                win_prob = sim_res.get("over_prob", 50.0)
            else:
                pick = team_b if sim_res.get("home_win_prob", 50) >= 50 else team_a
                win_prob = max(sim_res.get("home_win_prob", 50), sim_res.get("away_win_prob", 50))

        elif s == "NFL":
            sim_res = simulate_nfl_matchup(home_team=team_b, away_team=team_a)
            if market_type == "TOTAL":
                line_val = sim_res.get('total_line', 44.5)
                o_prob = sim_res.get("over_prob", 50.0)
                u_prob = sim_res.get("under_prob", 50.0)
                if o_prob >= u_prob:
                    pick = f"Over {line_val}"
                    win_prob = o_prob
                else:
                    pick = f"Under {line_val}"
                    win_prob = u_prob
            elif market_type == "SPREAD":
                pick = team_b if sim_res.get("home_cover_spread_prob", 50) >= 50 else team_a
                win_prob = max(sim_res.get("home_cover_spread_prob", 50), sim_res.get("away_cover_spread_prob", 50))
            else:
                pick = team_b if sim_res.get("home_win_prob", 50) >= 50 else team_a
                win_prob = max(sim_res.get("home_win_prob", 50), sim_res.get("away_win_prob", 50))

        elif s in ("MLB", "NPB/KBO", "NPB", "KBO"):
            sim_res = simulate_mlb_game(home_team=team_b, away_team=team_a)
            if market_type == "TOTAL":
                pick = f"Under {sim_res.get('total_line', 8.5)}"
                win_prob = sim_res.get("under_prob", 50.0)
            else:
                pick = team_b if sim_res.get("home_win_prob", 50) >= 50 else team_a
                win_prob = max(sim_res.get("home_win_prob", 50), sim_res.get("away_win_prob", 50))

        elif s in ("SOC", "SOCCER"):
            sim_res = simulate_soccer_match(home_team=team_b, away_team=team_a, league="EPL")
            if market_type == "TOTAL":
                pick = "Over 2.5 Goals"
                win_prob = sim_res.get("over_25_prob", 50.0)
            else:
                h_p = sim_res.get("home_win_prob", 33.3)
                a_p = sim_res.get("away_win_prob", 33.3)
                pick = team_b if h_p >= a_p else team_a
                win_prob = max(h_p, a_p)

        elif s in ("TEN", "TENNIS"):
            sim_res = simulate_tennis_match(player_a=team_a, player_b=team_b)
            p_a_prob = sim_res.get("player_a_win_prob", 50.0)
            p_b_prob = sim_res.get("player_b_win_prob", 50.0)
            pick = team_a if p_a_prob >= p_b_prob else team_b
            win_prob = max(p_a_prob, p_b_prob)

        elif s in ("UFC", "MMA"):
            sim_res = simulate_ufc_fight(fighter_a=team_a, fighter_b=team_b)
            f_a_prob = sim_res.get("fighter_a_win_prob", 50.0)
            f_b_prob = sim_res.get("fighter_b_win_prob", 50.0)
            pick = team_a if f_a_prob >= f_b_prob else team_b
            win_prob = max(f_a_prob, f_b_prob)

        elif s in ("NBA", "NCAAB", "WNBA"):
            sim_res = simulate_nba_matchup(
                home_team=team_b,
                away_team=team_a,
                ticker=tk_clean,
                title=title_clean,
                sport=s,
            )
            if market_type == "TOTAL":
                line_val = sim_res.get("total_line", 222.5)
                o_prob = sim_res.get("over_prob", 50.0)
                u_prob = sim_res.get("under_prob", 50.0)
                if o_prob >= u_prob:
                    pick = f"Over {line_val}"
                    win_prob = o_prob
                else:
                    pick = f"Under {line_val}"
                    win_prob = u_prob
            elif market_type == "SPREAD":
                h_cov = sim_res.get("home_cover_spread_prob", 50.0)
                a_cov = sim_res.get("away_cover_spread_prob", 50.0)
                pick = team_b if h_cov >= a_cov else team_a
                win_prob = max(h_cov, a_cov)
            else:
                h_p = sim_res.get("home_win_prob", 50.0)
                a_p = sim_res.get("away_win_prob", 50.0)
                pick = team_b if h_p >= a_p else team_a
                win_prob = max(h_p, a_p)

        else:
            win_prob = 50.0
            pick = team_a

        # 4b. Blend free ESPN Vegas Sharp Anchor fair probability when available (65% Vegas / 35% native sim)
        vegas_meta: Dict[str, Any] = {}
        try:
            from backend.sports_engine.espn_sharp_anchor import evaluate_espn_sharp_fair_value
            _vegas_cand = {
                "ticker": tk_clean,
                "sport": s,
                "team": pick,
                "matchup": matchup_str,
                "price": float(market_price) if (market_price is not None and 0.0 < float(market_price) < 1.0) else 0.0,
            }
            _vres = evaluate_espn_sharp_fair_value(_vegas_cand)
            if isinstance(_vres, dict) and _vres.get("matched"):
                _fp = float(_vres.get("fair_prob") or 0.0)
                if 0.05 <= _fp <= 0.95:
                    win_prob = round(0.65 * (_fp * 100.0) + 0.35 * float(win_prob), 1)
                    vegas_meta = {
                        "vegas_fair_prob": round(_fp * 100.0, 1),
                        "vegas_summary": _vres.get("vegas_summary"),
                    }
                    if isinstance(sim_res, dict):
                        sim_res["vegas_fair_prob"] = vegas_meta["vegas_fair_prob"]
                        sim_res["vegas_summary"] = vegas_meta["vegas_summary"]
        except Exception as _ve:
            logger.debug(f"[NativeSportsClient] ESPN Vegas anchor skipped for {tk_clean}: {_ve}")

        if market_price is not None and 0.0 < float(market_price) < 1.0:
            real_price = round(float(market_price), 2)
            edge = round(win_prob - (real_price * 100.0), 1)
        else:
            real_price = round(max(0.10, min(0.90, win_prob / 100.0)), 2)
            edge = 0.0

        # 5. Generate structured explanation natively
        exp_payload = generate_pick_explanation(
            sport=s,
            matchup=matchup_str,
            pick=pick,
            market_type=market_type,
            win_prob=win_prob,
            edge_pct=edge,
            sim_data=sim_res
        )

        # 6. Master Sports Capper Evaluation
        from backend.sports_engine.master_capper import MasterSportsCapper
        capper_eval = MasterSportsCapper.evaluate_capper_edge(
            sport=s,
            matchup=matchup_str,
            pick_name=pick,
            market_type=market_type,
            model_win_prob=win_prob,
            kalshi_price_dollars=real_price,
            situational_factors=sim_res.get("factor_impacts", {})
        )
        exp_payload["capper"] = capper_eval
        if capper_eval.get("capper_thesis"):
            exp_payload["narrative"] = capper_eval["capper_thesis"]

        return {
            "sport": s,
            "league": s,
            "market_type": market_type,
            "predicted_team": pick,
            "opponent": matchup_str,
            "confidence_pct": round(win_prob, 1),
            "edge_pct": round(edge, 1),
            "metadata": {
                "name": pick,
                "matchup": matchup_str,
                "home_team": team_b,
                "away_team": team_a,
                "league": s,
                "game_id": tk_clean,
                "start_label": "Today",
                "explain": exp_payload,
                "narrative": exp_payload.get("narrative", ""),
                "capper": capper_eval,
                "capper_grade": capper_eval.get("grade", "A"),
                "capper_stars": capper_eval.get("stars", "⭐⭐⭐⭐"),
                "capper_tier": capper_eval.get("tier_label", "SHARP_VALUE"),
                "net_ev_pct": capper_eval.get("net_ev_pct", 0.0),
                "kelly_bankroll_pct": capper_eval.get("kelly_bankroll_pct", 0.0)
            }
        }

    def _parse_matchup(self, ticker: str, title: str) -> Tuple[str, str]:
        """Extracts matchup participant names from Kalshi event title or ticker."""
        if title:
            # Check for "at" or "vs" in title
            parts = re.split(r'\s+(?:vs\.?|at|@)\s+', title, flags=re.IGNORECASE)
            if len(parts) >= 2:
                t1 = re.sub(r'\(.*?\)', '', parts[0]).strip()
                t2 = re.sub(r'\(.*?\)', '', parts[1]).strip()
                t2 = re.sub(r'\s+(?:winner|game|match|title).*', '', t2, flags=re.IGNORECASE).strip()
                if t1 and t2:
                    return t1, t2

        # Ticker fallback e.g. KXATPMATCH-26OCT09BUBMAC
        m = re.search(r'-(\d{2}[A-Z]{3}\d{2})([A-Z]{3})([A-Z]{3})', ticker)
        if m:
            return m.group(2), m.group(3)

        return "Team A", "Team B"

    def _generate_baseline_slate(self) -> List[Dict[str, Any]]:
        """Generates initial baseline predictions across active sports leagues."""
        slate = [
            self.predict_for_event("KXNBAGAME-BOSLAL", title="Boston Celtics at Los Angeles Lakers", sport="NBA"),
            self.predict_for_event("KXNHLGAME-EDMBOS", title="Edmonton Oilers at Boston Bruins", sport="NHL"),
            self.predict_for_event("KXNFLGAME-KCDAL", title="Kansas City Chiefs at Dallas Cowboys", sport="NFL"),
            self.predict_for_event("KXEPLGAME-ARSCHE", title="Arsenal vs Chelsea", sport="SOC"),
            self.predict_for_event("KXATPMATCH-ALCMED", title="Carlos Alcaraz vs Daniil Medvedev", sport="TEN"),
            self.predict_for_event("KXUFCFIGHT-ALLDUN", title="Arnold Allen vs Chris Duncan", sport="UFC"),
        ]
        return [p for p in slate if p]

    def fetch_all_games(self, sport: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Returns normalized game dicts matching the /api/*/games & /api/*/slate schema
        expected by SportsPredictionClient callers.
        """
        picks = self.fetch_latest_picks()
        target_sport = (sport or "").upper().strip()
        games: List[Dict[str, Any]] = []
        seen_ids = set()

        for p in picks:
            p_sport = str(p.get("sport") or "").upper()
            if target_sport and p_sport != target_sport:
                continue
            md = p.get("metadata") or {}
            gid = md.get("game_id") or p.get("opponent")
            if gid in seen_ids:
                continue
            seen_ids.add(gid)

            home_name = md.get("home_team") or "Home"
            away_name = md.get("away_team") or "Away"
            conf = float(p.get("confidence_pct") or 50.0)
            edge = float(p.get("edge_pct") or 0.0)
            pick_name = p.get("predicted_team") or home_name

            games.append({
                "game_id": gid,
                "id": gid,
                "sport": p_sport,
                "league": p.get("league") or p_sport,
                "home_team": {"name": home_name},
                "away_team": {"name": away_name},
                "commence_time": md.get("start_label") or "Today",
                "ml_prediction": {
                    "best_pick_name": pick_name,
                    "pick": pick_name,
                    "home_win_prob": conf if pick_name == home_name else round(100.0 - conf, 1),
                    "away_win_prob": conf if pick_name == away_name else round(100.0 - conf, 1),
                    "prob": conf,
                    "edge_val": edge,
                },
                "explain": md.get("explain"),
            })
        return games

    def fetch_top_picks(self, sport: Optional[str] = None, limit: int = 10) -> List[Dict[str, Any]]:
        """Returns top native picks sorted by edge and confidence."""
        picks = self.fetch_latest_picks()
        target_sport = (sport or "").upper().strip()
        if target_sport:
            picks = [p for p in picks if str(p.get("sport") or "").upper() == target_sport]
        ranked = sorted(
            picks,
            key=lambda x: (float(x.get("edge_pct") or 0.0), float(x.get("confidence_pct") or 0.0)),
            reverse=True,
        )
        return ranked[:max(1, int(limit))]

    def simulate(
        self,
        sport: str,
        home_team: str,
        away_team: str,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Runs an on-demand native simulation for the requested sport and matchup."""
        s = (sport or "").upper().strip()
        if s in ("NBA", "NCAAB", "WNBA", "BASKETBALL"):
            return simulate_nba_matchup(home_team=home_team, away_team=away_team, sport=s, **kwargs)
        if s == "NHL":
            return simulate_hockey_match(home_team=home_team, away_team=away_team, **kwargs)
        if s == "NFL":
            return simulate_nfl_matchup(home_team=home_team, away_team=away_team, **kwargs)
        if s in ("MLB", "NPB/KBO", "NPB", "KBO"):
            return simulate_mlb_game(home_team=home_team, away_team=away_team, **kwargs)
        if s in ("SOC", "SOCCER", "EPL", "MLS"):
            return simulate_soccer_match(home_team=home_team, away_team=away_team, **kwargs)
        if s in ("TEN", "TENNIS", "ATP", "WTA"):
            return simulate_tennis_match(player_a=away_team, player_b=home_team, **kwargs)
        if s in ("UFC", "MMA"):
            return simulate_ufc_fight(fighter_a=away_team, fighter_b=home_team, **kwargs)
        return {
            "home_team": home_team,
            "away_team": away_team,
            "home_win_prob": 50.0,
            "away_win_prob": 50.0,
            "factor_impacts": {},
        }

    def explain(
        self,
        sport: str,
        matchup: str,
        pick: str,
        market_type: str = "MONEYLINE",
        line: Optional[str] = None,
        win_prob: float = 55.0,
        edge_pct: float = 5.0,
        sim_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Generates a structured native pick explanation."""
        return generate_pick_explanation(
            sport=sport,
            matchup=matchup,
            pick=pick,
            market_type=market_type,
            line=line,
            win_prob=win_prob,
            edge_pct=edge_pct,
            sim_data=sim_data,
        )


# Global singleton
_GLOBAL_NATIVE_CLIENT: Optional[NativeSportsClient] = None


def get_native_sports_client() -> NativeSportsClient:
    global _GLOBAL_NATIVE_CLIENT
    if _GLOBAL_NATIVE_CLIENT is None:
        _GLOBAL_NATIVE_CLIENT = NativeSportsClient()
    return _GLOBAL_NATIVE_CLIENT
