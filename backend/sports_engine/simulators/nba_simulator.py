"""
ShadowTrader Native NBA Simulator: Possession-Level Monte Carlo & Vegas Consensus Engine.
Self-contained in-process simulator combining:
1. Vectorized possession-level Monte Carlo simulation (with Newton-Raphson calibration,
   clutch late-game tie-hunting, multi-OT mechanics, and altitude HCA).
2. Discrete NBA key-number spread cover probabilities (5, 7, 6, 3, 4, 8, 2, 1, 9, 10).
3. Live free ESPN Vegas-consensus devigging via `espn_sharp_anchor` when available.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# Altitude-adjusted home court advantages (extra points on top of base HCA)
ALTITUDE_VENUES: Dict[str, float] = {
    "denver nuggets": 1.45,
    "utah jazz": 1.10,
}

# Empirical NBA Margin of Victory key-number weights
NBA_KEY_MARGINS: Dict[int, float] = {
    5: 0.072,
    7: 0.068,
    6: 0.065,
    3: 0.062,
    4: 0.059,
    8: 0.054,
    2: 0.048,
    1: 0.042,
    9: 0.038,
    10: 0.035,
}

# Baseline team efficiency priors (ORtg, DRtg, Pace) so offline/unmatched matchups
# produce realistic, differentiated projections instead of 50.0% placeholders.
_NBA_TEAM_PRIORS: Dict[str, Tuple[float, float, float]] = {
    "boston celtics": (121.5, 110.2, 97.5),
    "oklahoma city thunder": (120.2, 107.8, 100.2),
    "cleveland cavaliers": (120.8, 111.0, 99.4),
    "denver nuggets": (118.6, 113.4, 98.2),
    "new york knicks": (118.2, 112.5, 96.8),
    "minnesota timberwolves": (115.8, 109.6, 97.6),
    "dallas mavericks": (117.4, 113.8, 99.8),
    "milwaukee bucks": (117.0, 113.5, 99.6),
    "memphis grizzlies": (117.2, 112.0, 102.4),
    "houston rockets": (115.4, 110.4, 99.1),
    "golden state warriors": (116.2, 112.4, 100.5),
    "los angeles lakers": (115.6, 114.2, 99.3),
    "los angeles clippers": (114.8, 111.8, 97.4),
    "la clippers": (114.8, 111.8, 97.4),
    "indiana pacers": (117.8, 115.6, 101.8),
    "orlando magic": (111.8, 108.5, 96.5),
    "phoenix suns": (115.9, 114.8, 98.7),
    "sacramento kings": (116.1, 114.9, 100.1),
    "miami heat": (113.5, 111.9, 96.4),
    "san antonio spurs": (114.0, 113.8, 99.9),
    "philadelphia 76ers": (113.2, 114.5, 97.9),
    "atlanta hawks": (115.0, 116.2, 102.1),
    "detroit pistons": (113.8, 113.2, 99.5),
    "chicago bulls": (114.2, 116.5, 101.5),
    "portland trail blazers": (111.5, 115.8, 99.7),
    "toronto raptors": (112.0, 116.0, 100.0),
    "brooklyn nets": (111.2, 115.9, 97.8),
    "charlotte hornets": (110.4, 116.8, 98.9),
    "utah jazz": (111.8, 118.2, 100.4),
    "new orleans pelicans": (111.0, 116.4, 99.2),
    "washington wizards": (108.5, 118.8, 101.9),
}


_NBA_TEAM_ALIASES: Dict[str, str] = {
    "bos": "boston celtics", "boston": "boston celtics",
    "okc": "oklahoma city thunder", "oklahoma city": "oklahoma city thunder",
    "cle": "cleveland cavaliers", "cleveland": "cleveland cavaliers",
    "den": "denver nuggets", "denver": "denver nuggets",
    "nyk": "new york knicks", "ny": "new york knicks", "new york": "new york knicks", "ny knicks": "new york knicks",
    "min": "minnesota timberwolves", "minnesota": "minnesota timberwolves",
    "dal": "dallas mavericks", "dallas": "dallas mavericks",
    "mil": "milwaukee bucks", "milwaukee": "milwaukee bucks",
    "mem": "memphis grizzlies", "memphis": "memphis grizzlies",
    "hou": "houston rockets", "houston": "houston rockets",
    "gsw": "golden state warriors", "gs": "golden state warriors", "golden state": "golden state warriors",
    "lal": "los angeles lakers", "los angeles l": "los angeles lakers", "la lakers": "los angeles lakers",
    "lac": "los angeles clippers", "los angeles c": "los angeles clippers", "la clippers": "los angeles clippers",
    "ind": "indiana pacers", "indiana": "indiana pacers",
    "orl": "orlando magic", "orlando": "orlando magic",
    "phx": "phoenix suns", "pho": "phoenix suns", "phoenix": "phoenix suns",
    "sac": "sacramento kings", "sacramento": "sacramento kings",
    "mia": "miami heat", "miami": "miami heat",
    "sas": "san antonio spurs", "sa": "san antonio spurs", "san antonio": "san antonio spurs",
    "phi": "philadelphia 76ers", "philadelphia": "philadelphia 76ers", "76ers": "philadelphia 76ers",
    "atl": "atlanta hawks", "atlanta": "atlanta hawks",
    "det": "detroit pistons", "detroit": "detroit pistons",
    "chi": "chicago bulls", "chicago": "chicago bulls",
    "por": "portland trail blazers", "portland": "portland trail blazers",
    "tor": "toronto raptors", "toronto": "toronto raptors",
    "bkn": "brooklyn nets", "brk": "brooklyn nets", "brooklyn": "brooklyn nets",
    "cha": "charlotte hornets", "cho": "charlotte hornets", "charlotte": "charlotte hornets",
    "uta": "utah jazz", "utah": "utah jazz",
    "nop": "new orleans pelicans", "no": "new orleans pelicans", "new orleans": "new orleans pelicans",
    "was": "washington wizards", "wsh": "washington wizards", "washington": "washington wizards",
}


def _get_stat(d: Any, key: str, default: float) -> float:
    if not isinstance(d, dict):
        return default
    val = d.get(key)
    if val is None:
        return default
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (ValueError, TypeError):
        return default


def _resolve_nba_team_name(team_name: str) -> Optional[str]:
    key = str(team_name or "").strip().lower()
    if not key:
        return None
    if key in _NBA_TEAM_PRIORS:
        return key
    if key in _NBA_TEAM_ALIASES:
        return _NBA_TEAM_ALIASES[key]
    for k in _NBA_TEAM_PRIORS:
        last = k.split()[-1]
        if last and last in key:
            return k
    return None


def _lookup_team_prior(team_name: str) -> Tuple[float, float, float]:
    canonical = _resolve_nba_team_name(team_name)
    if canonical and canonical in _NBA_TEAM_PRIORS:
        return _NBA_TEAM_PRIORS[canonical]
    return (115.0, 115.0, 99.0)


class NBASimulator:
    """High-speed, vectorized possession-level Monte Carlo engine for NBA basketball."""

    LEAGUE_AVERAGE_ORTG: float = 115.0
    LEAGUE_AVERAGE_PACE: float = 99.0
    DEFAULT_HCA_PTS: float = 2.50

    BASE_PROBS: np.ndarray = np.array([0.520, 0.040, 0.280, 0.160], dtype=np.float64)
    POINT_WEIGHTS: np.ndarray = np.array([0, 1, 2, 3], dtype=np.int64)

    DEFAULT_3PAR: float = 0.392
    DEFAULT_FTR: float = 0.245
    DEFAULT_EFG: float = 0.540

    @classmethod
    def calibrate_possession_probabilities(
        cls,
        target_ppp: float,
        tpar: float = DEFAULT_3PAR,
        ftr: float = DEFAULT_FTR,
        efg: float = DEFAULT_EFG,
    ) -> np.ndarray:
        p = cls.BASE_PROBS.copy()

        d_3par = (tpar - cls.DEFAULT_3PAR) * 0.12
        p[3] += d_3par
        p[2] -= d_3par

        d_ftr = (ftr - cls.DEFAULT_FTR) * 0.06
        p[1] += 0.5 * d_ftr
        p[2] += 0.5 * d_ftr
        p[0] -= d_ftr

        d_efg = (efg - cls.DEFAULT_EFG) * 0.10
        p[0] -= d_efg
        p[2] += 0.6 * d_efg
        p[3] += 0.4 * d_efg

        p = np.clip(p, 0.01, 0.90)
        p /= np.sum(p)

        k = cls.POINT_WEIGHTS.astype(np.float64)
        theta = 0.0
        for _ in range(6):
            w = p * np.exp(theta * k)
            z = np.sum(w)
            probs = w / z
            mean = np.sum(k * probs)
            var = np.sum(((k - mean) ** 2) * probs)
            diff = mean - target_ppp
            if abs(diff) < 1e-6 or var < 1e-8:
                break
            theta -= diff / var

        w = p * np.exp(theta * k)
        return w / np.sum(w)

    @classmethod
    def simulate_nba_game(
        cls,
        home_ortg: float = 115.0,
        home_drtg: float = 115.0,
        home_pace: float = 99.0,
        away_ortg: float = 115.0,
        away_drtg: float = 115.0,
        away_pace: float = 99.0,
        home_advanced: Optional[Dict[str, float]] = None,
        away_advanced: Optional[Dict[str, float]] = None,
        home_court_advantage_pts: float = DEFAULT_HCA_PTS,
        pace_multiplier: float = 1.0,
        net_rating_shift_home: float = 0.0,
        net_rating_shift_away: float = 0.0,
        num_sims: int = 5000,
        seed: Optional[int] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        rng = np.random.default_rng(seed)

        base_pace = (home_pace + away_pace) / 2.0
        expected_pace = max(75.0, min(120.0, base_pace * pace_multiplier))

        hca_ppp = (home_court_advantage_pts / 2.0) / 100.0
        home_exp_ortg = (home_ortg * away_drtg / cls.LEAGUE_AVERAGE_ORTG) + net_rating_shift_home
        away_exp_ortg = (away_ortg * home_drtg / cls.LEAGUE_AVERAGE_ORTG) + net_rating_shift_away

        home_target_ppp = max(0.70, min(1.60, (home_exp_ortg / 100.0) + hca_ppp))
        away_target_ppp = max(0.70, min(1.60, (away_exp_ortg / 100.0) - hca_ppp))

        h_adv = home_advanced or {}
        a_adv = away_advanced or {}

        p_home = cls.calibrate_possession_probabilities(
            home_target_ppp,
            tpar=float(h_adv.get("tpar", cls.DEFAULT_3PAR)),
            ftr=float(h_adv.get("ftr", cls.DEFAULT_FTR)),
            efg=float(h_adv.get("efg", cls.DEFAULT_EFG)),
        )
        p_away = cls.calibrate_possession_probabilities(
            away_target_ppp,
            tpar=float(a_adv.get("tpar", cls.DEFAULT_3PAR)),
            ftr=float(a_adv.get("ftr", cls.DEFAULT_FTR)),
            efg=float(a_adv.get("efg", cls.DEFAULT_EFG)),
        )

        regulation_poss = rng.normal(expected_pace, 3.5, size=num_sims).round().astype(np.int64)
        regulation_poss = np.clip(regulation_poss, 70, 120)

        c_h = rng.multinomial(regulation_poss - 1, p_home)
        c_a = rng.multinomial(regulation_poss - 1, p_away)
        h_scores = c_h @ cls.POINT_WEIGHTS
        a_scores = c_a @ cls.POINT_WEIGHTS

        # Clutch final-possession resolution
        diff = h_scores - a_scores
        h_last = rng.choice(cls.POINT_WEIGHTS, size=num_sims, p=p_home)
        a_last = rng.choice(cls.POINT_WEIGHTS, size=num_sims, p=p_away)
        rand_draw = rng.random(size=num_sims)

        m_a3 = (diff == 3) & (rand_draw < 0.35)
        h_last[m_a3], a_last[m_a3] = 0, 3
        m_h3 = (diff == -3) & (rand_draw < 0.35)
        h_last[m_h3], a_last[m_h3] = 3, 0

        m_a2 = (diff == 2) & (rand_draw < 0.42)
        h_last[m_a2], a_last[m_a2] = 0, 2
        m_h2 = (diff == -2) & (rand_draw < 0.42)
        h_last[m_h2], a_last[m_h2] = 2, 0

        m_a1 = (diff == 1) & (rand_draw < 0.25)
        h_last[m_a1], a_last[m_a1] = 0, 1
        m_h1 = (diff == -1) & (rand_draw < 0.25)
        h_last[m_h1], a_last[m_h1] = 1, 0

        h_scores += h_last
        a_scores += a_last

        # Overtime mechanics
        tied_mask = h_scores == a_scores
        ot_games_count = int(np.sum(tied_mask))
        ot_pace_mean = expected_pace * (5.0 / 48.0)

        for _ in range(10):
            if not np.any(tied_mask):
                break
            n_tied = int(np.sum(tied_mask))
            ot_poss = rng.normal(ot_pace_mean, 1.2, size=n_tied).round().astype(np.int64)
            ot_poss = np.clip(ot_poss, 7, 16)
            c_h_ot = rng.multinomial(ot_poss, p_home)
            c_a_ot = rng.multinomial(ot_poss, p_away)
            h_scores[tied_mask] += c_h_ot @ cls.POINT_WEIGHTS
            a_scores[tied_mask] += c_a_ot @ cls.POINT_WEIGHTS
            tied_mask = h_scores == a_scores

        if np.any(tied_mask):
            h_scores[tied_mask] += 1

        margins = h_scores - a_scores
        totals = h_scores + a_scores
        home_wins = int(np.sum(margins > 0))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        return {
            "home_win_prob": round(home_wins / num_sims, 4),
            "away_win_prob": round((num_sims - home_wins) / num_sims, 4),
            "projected_home_score": round(float(np.mean(h_scores)), 2),
            "projected_away_score": round(float(np.mean(a_scores)), 2),
            "projected_total": round(float(np.mean(totals)), 2),
            "projected_margin": round(float(np.mean(margins)), 2),
            "margin_sd": round(float(np.std(margins)), 2),
            "total_sd": round(float(np.std(totals)), 2),
            "overtime_prob": round(ot_games_count / num_sims, 4),
            "execution_time_ms": round(elapsed_ms, 2),
        }


def calculate_nba_spread_cover(
    projected_margin: float,
    spread_line: float,
    sigma: float = 12.0,
) -> Dict[str, float]:
    """
    Calculates discrete spread cover, push, and loss probabilities in [0, 100]
    incorporating NBA key-number clustering.
    """
    sigma_safe = max(1.0, float(sigma))
    target = -float(spread_line)
    is_integer = abs(target - round(target)) < 1e-6

    pmf: Dict[int, float] = {}
    total_mass = 0.0
    for m in range(-60, 61):
        if m == 0:
            pmf[0] = 0.0
            continue
        z_up = (m + 0.5 - projected_margin) / (sigma_safe * math.sqrt(2.0))
        z_low = (m - 0.5 - projected_margin) / (sigma_safe * math.sqrt(2.0))
        p_norm = 0.5 * (math.erf(z_up) - math.erf(z_low))
        k = abs(m)
        if k in NBA_KEY_MARGINS:
            z_u0 = (k + 0.5) / (sigma_safe * math.sqrt(2.0))
            z_l0 = (k - 0.5) / (sigma_safe * math.sqrt(2.0))
            p_norm0 = math.erf(z_u0) - math.erf(z_l0)
            p = p_norm * (NBA_KEY_MARGINS[k] / max(1e-6, p_norm0))
        else:
            p = p_norm
        pmf[m] = p
        total_mass += p

    if total_mass > 0:
        for m in pmf:
            pmf[m] /= total_mass

    p_cover = sum(p for m, p in pmf.items() if m > target + 1e-6)
    p_push = pmf.get(round(target), 0.0) if is_integer else 0.0
    p_lose = max(0.0, 1.0 - p_cover - p_push)

    return {
        "cover_prob": round(p_cover * 100.0, 1),
        "push_prob": round(p_push * 100.0, 1),
        "loss_prob": round(p_lose * 100.0, 1),
    }


def _fetch_vegas_consensus(
    home_team: str,
    away_team: str,
    ticker: str = "",
    title: str = "",
    sport: str = "NBA",
) -> Optional[Dict[str, Any]]:
    """
    Fetches live ESPN Vegas consensus odds and performs two-way devigging.
    Returns None gracefully if ESPN is unreachable or game is not on the slate.
    """
    try:
        from backend.sports_engine.espn_sharp_anchor import (
            _detect_sport_config,
            _extract_date_ymd,
            _fetch_espn_scoreboard_odds,
            _match_game_odds,
            american_to_implied,
            devig_two_way,
        )

        cfg = _detect_sport_config(ticker, sport)
        if not cfg:
            return None
        espn_path, _, _ = cfg
        date_ymd = _extract_date_ymd(ticker)
        odds_map = _fetch_espn_scoreboard_odds(espn_path, date_ymd)
        cand = {
            "ticker": ticker,
            "matchup": f"{away_team} vs {home_team}",
            "title": title,
            "sport": sport,
        }
        vegas = _match_game_odds(cand, odds_map)
        if not vegas:
            return None

        p_h_raw = american_to_implied(vegas.get("home_ml"))
        p_a_raw = american_to_implied(vegas.get("away_ml"))
        p_h_devig, p_a_devig = devig_two_way(p_h_raw, p_a_raw)

        return {
            "matched": True,
            "home_prob_pct": round(p_h_devig * 100.0, 1) if p_h_devig is not None else None,
            "away_prob_pct": round(p_a_devig * 100.0, 1) if p_a_devig is not None else None,
            "spread_home": vegas.get("spread_home"),
            "over_under": vegas.get("over_under"),
            "details": vegas.get("details") or "",
        }
    except Exception as exc:
        logger.debug(f"[NBASimulator] Vegas consensus lookup skipped: {exc}")
        return None


def simulate_nba_matchup(
    home_team: str,
    away_team: str,
    home_stats: Optional[Dict[str, Any]] = None,
    away_stats: Optional[Dict[str, Any]] = None,
    spread_line: Optional[float] = None,
    total_line: Optional[float] = None,
    ticker: str = "",
    title: str = "",
    sport: str = "NBA",
    num_sims: int = 4000,
    seed: Optional[int] = None,
    use_vegas_consensus: bool = True,
) -> Dict[str, Any]:
    """
    Simulates an NBA / NCAAB / WNBA matchup and returns probabilities on a 0-100 scale
    plus structured factor_impacts matching `NativeSportsClient` & `explainer.py`.
    """
    s_upper = (sport or "NBA").upper()
    h_prior = _lookup_team_prior(home_team)
    a_prior = _lookup_team_prior(away_team)

    h_s = home_stats or {}
    a_s = away_stats or {}

    h_ortg = _get_stat(h_s, "ortg", h_prior[0])
    h_drtg = _get_stat(h_s, "drtg", h_prior[1])
    h_pace = _get_stat(h_s, "pace", h_prior[2])

    a_ortg = _get_stat(a_s, "ortg", a_prior[0])
    a_drtg = _get_stat(a_s, "drtg", a_prior[1])
    a_pace = _get_stat(a_s, "pace", a_prior[2])

    if s_upper == "NCAAB" and not home_stats and not away_stats:
        h_pace = 68.5
        a_pace = 68.5
    elif s_upper == "WNBA" and not home_stats and not away_stats:
        h_pace = 79.0
        a_pace = 79.0

    canonical_home = _resolve_nba_team_name(home_team) or ""
    hca_pts = NBASimulator.DEFAULT_HCA_PTS + ALTITUDE_VENUES.get(canonical_home, 0.0)

    sim = NBASimulator.simulate_nba_game(
        home_ortg=h_ortg,
        home_drtg=h_drtg,
        home_pace=h_pace,
        away_ortg=a_ortg,
        away_drtg=a_drtg,
        away_pace=a_pace,
        home_court_advantage_pts=hca_pts,
        num_sims=num_sims,
        seed=seed,
    )

    sim_home_pct = sim["home_win_prob"] * 100.0
    sim_away_pct = sim["away_win_prob"] * 100.0

    vegas = (
        _fetch_vegas_consensus(home_team, away_team, ticker=ticker, title=title, sport=s_upper)
        if use_vegas_consensus
        else None
    )

    # Blend Vegas devigged consensus (65%) with possession Monte Carlo (35%) when available
    if vegas and vegas.get("home_prob_pct") is not None and vegas.get("away_prob_pct") is not None:
        home_win_prob = round(0.65 * vegas["home_prob_pct"] + 0.35 * sim_home_pct, 1)
        away_win_prob = round(100.0 - home_win_prob, 1)
        vegas_matched = True
    else:
        home_win_prob = round(sim_home_pct, 1)
        away_win_prob = round(100.0 - home_win_prob, 1)
        vegas_matched = False

    eff_spread = (
        float(spread_line)
        if spread_line is not None
        else (
            float(vegas["spread_home"])
            if vegas and vegas.get("spread_home") is not None
            else round(-sim["projected_margin"], 1)
        )
    )
    eff_total = (
        float(total_line)
        if total_line is not None
        else (
            float(vegas["over_under"])
            if vegas and vegas.get("over_under") is not None
            else round(sim["projected_total"], 1)
        )
    )

    spread_res = calculate_nba_spread_cover(
        projected_margin=sim["projected_margin"],
        spread_line=eff_spread,
        sigma=max(9.0, sim["margin_sd"]),
    )

    tot_sd = max(12.0, sim["total_sd"])
    z_tot = (sim["projected_total"] - eff_total) / (tot_sd * math.sqrt(2.0))
    over_prob = round(max(20.0, min(80.0, 50.0 * (1.0 + math.erf(z_tot)))), 1)
    under_prob = round(100.0 - over_prob, 1)

    h_net = h_ortg - h_drtg
    a_net = a_ortg - a_drtg
    net_diff = round(h_net - a_net, 1)

    return {
        "home_team": home_team,
        "away_team": away_team,
        "home_win_prob": home_win_prob,
        "away_win_prob": away_win_prob,
        "spread_line": eff_spread,
        "total_line": eff_total,
        "projected_total": sim["projected_total"],
        "projected_margin": sim["projected_margin"],
        "home_cover_spread_prob": spread_res["cover_prob"],
        "away_cover_spread_prob": round(100.0 - spread_res["cover_prob"] - spread_res["push_prob"], 1),
        "push_prob": spread_res["push_prob"],
        "over_prob": over_prob,
        "under_prob": under_prob,
        "overtime_prob": round(sim["overtime_prob"] * 100.0, 1),
        "vegas_matched": vegas_matched,
        "vegas_details": vegas.get("details", "") if vegas else "",
        "factor_impacts": {
            "net_rating_differential": net_diff,
            "home_court_advantage_pts": round(hca_pts, 2),
            "projected_pace": round((h_pace + a_pace) / 2.0, 1),
            "vegas_consensus_matched": vegas_matched,
            "vegas_home_prob_pct": vegas.get("home_prob_pct") if vegas else None,
            "key_number_significance": "NBA clusters (5, 7, 6, 3, 4)",
        },
    }
