"""
Universal Free ESPN Vegas Sharp Fair-Value Anchor (All Major Sports).

Replaces exhausted monthly OddsAPI quotas with unlimited, free live Vegas odds
(spread, over/under, moneyline) directly from ESPN's public scoreboard endpoints
across NFL, NCAAF, NBA, NCAAB, WNBA, NHL, MLB, and top Soccer leagues.

Computes calibrated no-vig fair probabilities for GAME, SPREAD, and TOTAL legs
and vetoes clear negative-EV overpay traps where Kalshi Ask > Sharp Fair Prob + max_overpay.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")

_ODDS_CACHE: Dict[str, Tuple[float, Dict[str, Dict[str, Any]]]] = {}
_ODDS_LOCK = threading.Lock()
_ODDS_TTL = 300.0  # 5-minute TTL

# Map Kalshi ticker prefix / sport tag -> (espn_path, spread_sigma, total_sigma)
_SPORT_CONFIG: Dict[str, Tuple[str, float, float]] = {
    "KXNFL": ("football/nfl", 13.5, 13.5),
    "KXNCAAF": ("football/college-football", 16.0, 15.5),
    "KXCFB": ("football/college-football", 16.0, 15.5),
    "KXNBA": ("basketball/nba", 12.0, 18.5),
    "KXNCAAB": ("basketball/mens-college-basketball", 10.5, 15.0),
    "KXCBB": ("basketball/mens-college-basketball", 10.5, 15.0),
    "KXWNBA": ("basketball/wnba", 10.5, 15.5),
    "KXNHL": ("hockey/nhl", 2.15, 2.25),
    "KXMLB": ("baseball/mlb", 2.65, 3.10),
    "KXEPL": ("soccer/eng.1", 1.55, 1.55),
    "KXLALIGA": ("soccer/esp.1", 1.50, 1.50),
    "KXSERIEA": ("soccer/ita.1", 1.50, 1.50),
    "KXBUNDESLIGA": ("soccer/ger.1", 1.65, 1.65),
    "KXLIGUE1": ("soccer/fra.1", 1.55, 1.55),
    "KXUCL": ("soccer/uefa.champions", 1.60, 1.60),
    "KXUEL": ("soccer/uefa.europa", 1.60, 1.60),
    "KXMLS": ("soccer/usa.1", 1.60, 1.60),
    "KXLIGAMX": ("soccer/mex.1", 1.55, 1.55),
    "KXEREDIVISIE": ("soccer/ned.1", 1.70, 1.70),
}

_MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}


# Normalize Kalshi 3-letter codes <-> ESPN abbreviations so matchups always match cleanly
_ESPN_TO_KALSHI_ABBR: Dict[str, Tuple[str, ...]] = {
    "WSH": ("WSH", "WAS"), "WAS": ("WAS", "WSH"),
    "NO": ("NO", "NOP"), "NOP": ("NOP", "NO"),
    "SA": ("SA", "SAS"), "SAS": ("SAS", "SA"),
    "GS": ("GS", "GSW"), "GSW": ("GSW", "GS"),
    "UTAH": ("UTAH", "UTA"), "UTA": ("UTA", "UTAH"),
    "NY": ("NY", "NYK", "NYR", "NYI"), "NYK": ("NYK", "NY"),
    "SJ": ("SJ", "SJS"), "SJS": ("SJS", "SJ"),
    "TB": ("TB", "TBL"), "TBL": ("TBL", "TB"),
    "NJ": ("NJ", "NJD"), "NJD": ("NJD", "NJ"),
    "LA": ("LA", "LAK", "LAR", "LAL", "LAC"),
}


def _abbr_variants(ab: str) -> Tuple[str, ...]:
    u = str(ab or "").upper().strip()
    return _ESPN_TO_KALSHI_ABBR.get(u, (u,)) if u else ()


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def american_to_implied(ml: Optional[float]) -> Optional[float]:
    if ml is None:
        return None
    try:
        v = float(ml)
    except Exception:
        return None
    if v == 0:
        return None
    if v < 0:
        return (-v) / ((-v) + 100.0)
    return 100.0 / (v + 100.0)


def devig_two_way(p_a: Optional[float], p_b: Optional[float]) -> Tuple[Optional[float], Optional[float]]:
    if p_a is None or p_b is None or (p_a + p_b) <= 0:
        return None, None
    s = p_a + p_b
    return p_a / s, p_b / s


def _detect_sport_config(ticker: str, sport: str = "") -> Optional[Tuple[str, float, float]]:
    tk_u = str(ticker or "").upper()
    for pfx, cfg in _SPORT_CONFIG.items():
        if tk_u.startswith(pfx):
            return cfg
    sp_u = str(sport or "").upper()
    fallback = {
        "NFL": "KXNFL", "NCAAF": "KXNCAAF", "NBA": "KXNBA", "NCAAB": "KXNCAAB",
        "WNBA": "KXWNBA", "NHL": "KXNHL", "MLB": "KXMLB",
        "EPL": "KXEPL", "LALIGA": "KXLALIGA", "SERIEA": "KXSERIEA",
        "BUNDESLIGA": "KXBUNDESLIGA", "LIGUE1": "KXLIGUE1", "UCL": "KXUCL",
        "MLS": "KXMLS", "LIGAMX": "KXLIGAMX", "EREDIVISIE": "KXEREDIVISIE",
    }
    pfx = fallback.get(sp_u)
    return _SPORT_CONFIG.get(pfx) if pfx else None


def _extract_date_ymd(ticker: str, start_time: str = "") -> str:
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})", str(ticker or "").upper())
    if m and m.group(2) in _MONTHS:
        return f"20{m.group(1)}{_MONTHS[m.group(2)]:02d}{int(m.group(3)):02d}"
    if start_time:
        m2 = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(start_time))
        if m2:
            return f"{m2.group(1)}{m2.group(2)}{m2.group(3)}"
    return datetime.now(ET).strftime("%Y%m%d")


def _fetch_espn_scoreboard_odds(espn_path: str, date_ymd: str) -> Dict[str, Dict[str, Any]]:
    """
    Returns dict keyed by normalized matchup tokens (e.g. 'away_abbr:home_abbr', team names)
    mapping to {'home_abbr', 'away_abbr', 'home_name', 'away_name', 'spread_home', 'over_under',
                'home_ml', 'away_ml', 'draw_ml', 'details'}.
    """
    ck = f"{espn_path}|{date_ymd}"
    now_t = time.time()
    with _ODDS_LOCK:
        hit = _ODDS_CACHE.get(ck)
        if hit and (now_t - hit[0]) < _ODDS_TTL:
            return hit[1]

    out: Dict[str, Dict[str, Any]] = {}
    try:
        resp = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/{espn_path}/scoreboard",
            params={"dates": date_ymd},
            timeout=5,
        )
        if resp.status_code == 200:
            for ev in (resp.json().get("events") or []):
                comps = ev.get("competitions") or []
                if not comps:
                    continue
                comp = comps[0]
                odds_arr = comp.get("odds") or []
                if not odds_arr:
                    continue
                od = odds_arr[0]
                home_c = next((c for c in (comp.get("competitors") or []) if c.get("homeAway") == "home"), None)
                away_c = next((c for c in (comp.get("competitors") or []) if c.get("homeAway") == "away"), None)
                if not home_c or not away_c:
                    continue
                h_tm = home_c.get("team") or {}
                a_tm = away_c.get("team") or {}
                h_ab = str(h_tm.get("abbreviation") or "").upper()
                a_ab = str(a_tm.get("abbreviation") or "").upper()
                h_nm = str(h_tm.get("displayName") or h_tm.get("shortDisplayName") or "").lower()
                a_nm = str(a_tm.get("displayName") or a_tm.get("shortDisplayName") or "").lower()

                # ESPN `spread` is typically negative when home team is favored (e.g. -6.5 means Home -6.5)
                ps_block = od.get("pointSpread") or {}
                raw_spread = ((ps_block.get("home") or {}).get("close") or {}).get("line")
                if raw_spread is None:
                    raw_spread = od.get("spread")
                spread_home: Optional[float] = None
                if raw_spread is not None:
                    try:
                        sv = float(str(raw_spread).replace("+", ""))
                        if abs(sv) < 50.0:  # Guard: never mistake an NHL/MLB moneyline (-162) for a point spread!
                            spread_home = sv
                    except Exception:
                        spread_home = None
                details = str(od.get("details") or "").strip()
                # Cross-check sign using `details` (e.g. "BOS -10.5" or "LAL -6.5"); ignore moneylines (|val| >= 50)
                if details and spread_home is not None:
                    dm = re.match(r"^([A-Z]{2,5})\s+([+-]?\d+(?:\.\d+)?)$", details.upper())
                    if dm and abs(float(dm.group(2))) < 50.0:
                        fav_ab, fav_val = dm.group(1), float(dm.group(2))
                        if fav_ab == a_ab and fav_val < 0:
                            spread_home = abs(fav_val)  # Away is favored -> Home is +X
                        elif fav_ab == h_ab and fav_val < 0:
                            spread_home = -abs(fav_val)

                ou_val: Optional[float] = None
                if od.get("overUnder") is not None:
                    try:
                        ou_val = float(od["overUnder"])
                    except Exception:
                        ou_val = None

                ml_block = od.get("moneyline") or {}
                h_ml = (od.get("homeTeamOdds") or {}).get("moneyLine") or ((ml_block.get("home") or {}).get("close") or {}).get("odds")
                a_ml = (od.get("awayTeamOdds") or {}).get("moneyLine") or ((ml_block.get("away") or {}).get("close") or {}).get("odds")
                d_ml = (od.get("drawOdds") or {}).get("moneyLine") or ((ml_block.get("draw") or {}).get("close") or {}).get("odds")

                rec = {
                    "home_abbr": h_ab,
                    "away_abbr": a_ab,
                    "home_name": h_nm,
                    "away_name": a_nm,
                    "spread_home": spread_home,
                    "over_under": ou_val,
                    "home_ml": h_ml,
                    "away_ml": a_ml,
                    "draw_ml": d_ml,
                    "details": details,
                }
                for av in _abbr_variants(a_ab):
                    for hv in _abbr_variants(h_ab):
                        out[f"{av}{hv}"] = rec
                        out[f"{hv}{av}"] = rec
                        out[f"{av}:{hv}"] = rec
    except Exception as exc:
        logger.debug(f"[ESPNSharpAnchor] Fetch error ({espn_path} {date_ymd}): {exc}")

    with _ODDS_LOCK:
        _ODDS_CACHE[ck] = (now_t, out)
    return out


def _match_game_odds(
    cand: Dict[str, Any],
    odds_map: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not odds_map:
        return None
    tk_u = str(cand.get("ticker") or "").upper()
    parts = tk_u.split("-")
    if len(parts) >= 2:
        code_pair = re.sub(r"^\d{2}[A-Z]{3}\d{2}", "", parts[1])
        if code_pair in odds_map:
            return odds_map[code_pair]
    matchup_l = str(cand.get("matchup") or cand.get("title") or "").lower()
    if matchup_l:
        for rec in odds_map.values():
            h_last = rec["home_name"].split()[-1] if rec["home_name"] else ""
            a_last = rec["away_name"].split()[-1] if rec["away_name"] else ""
            if h_last and a_last and h_last in matchup_l and a_last in matchup_l:
                return rec
    return None


def compute_fair_prob_from_vegas(
    cand: Dict[str, Any],
    vegas: Dict[str, Any],
    spread_sigma: float,
    total_sigma: float,
) -> Optional[Tuple[float, str]]:
    """
    Computes calibrated no-vig fair probability for a SPREAD, TOTAL, or GAME market
    given ESPN Vegas odds. Returns `(fair_prob_for_side, summary_str)` or `None`.
    """
    tk_u = str(cand.get("ticker") or "").upper()
    sd_u = str(cand.get("side") or "YES").upper()
    sub_u = str(cand.get("line") or cand.get("title") or cand.get("sub_title") or "").upper()
    tail = tk_u.split("-")[-1] if "-" in tk_u else ""

    # 1. TOTAL markets (Over/Under X.5)
    if "TOTAL" in tk_u and "TEAMTOTAL" not in tk_u and "1H" not in tk_u and "2H" not in tk_u and "1P" not in tk_u:
        ou = vegas.get("over_under")
        if ou is None or total_sigma <= 0:
            return None
        line_val: Optional[float] = None
        m = re.search(r"(?:OVER|UNDER)\s+(\d+(?:\.\d+)?)", sub_u)
        if m:
            line_val = float(m.group(1))
        else:
            m2 = re.match(r"^(\d+(?:\.\d+)?)$", tail)
            if m2:
                v2 = float(m2.group(1))
                line_val = (v2 - 0.5) if v2.is_integer() else v2
        if line_val is None:
            return None
        # P(Total > line_val) using Normal(mean=ou, std=total_sigma)
        p_over = 1.0 - _normal_cdf((line_val - float(ou)) / total_sigma)
        p_yes = max(0.01, min(0.99, p_over))
        fair_p = p_yes if sd_u == "YES" else (1.0 - p_yes)
        return round(fair_p, 4), f"Vegas O/U {ou} -> fair {fair_p*100:.1f}%"

    # 2. SPREAD markets ("Team X wins by over K.5")
    if "SPREAD" in tk_u:
        sp_home = vegas.get("spread_home")
        if sp_home is None or spread_sigma <= 0:
            return None
        m = re.match(r"^([A-Z0-9]+?)(\d+(?:\.\d+)?)$", tail)
        if not m:
            return None
        tm_code = m.group(1)
        raw_k = float(m.group(2))
        margin_req = (raw_k - 0.5) if raw_k.is_integer() else raw_k
        h_ab = vegas.get("home_abbr", "")
        a_ab = vegas.get("away_abbr", "")
        h_vars = _abbr_variants(h_ab)
        a_vars = _abbr_variants(a_ab)
        # Expected margin for home team = -sp_home (if home is -6.5, expected home margin is +6.5)
        if tm_code in h_vars or (h_ab and (tm_code in h_ab or h_ab in tm_code)):
            exp_margin = -float(sp_home)
        elif tm_code in a_vars or (a_ab and (tm_code in a_ab or a_ab in tm_code)):
            exp_margin = float(sp_home)
        else:
            return None
        # P(Team margin > margin_req)
        p_yes = 1.0 - _normal_cdf((margin_req - exp_margin) / spread_sigma)
        p_yes = max(0.01, min(0.99, p_yes))
        fair_p = p_yes if sd_u == "YES" else (1.0 - p_yes)
        return round(fair_p, 4), f"Vegas {vegas.get('details') or f'Home {sp_home:+.1f}'} -> fair {fair_p*100:.1f}%"

    # 3. GAME / Moneyline markets
    if "GAME" in tk_u:
        p_h_raw = american_to_implied(vegas.get("home_ml"))
        p_a_raw = american_to_implied(vegas.get("away_ml"))
        p_d_raw = american_to_implied(vegas.get("draw_ml"))
        if p_h_raw is None or p_a_raw is None:
            return None
        if p_d_raw is not None:
            tot = p_h_raw + p_a_raw + p_d_raw
            p_h, p_a, p_d = p_h_raw / tot, p_a_raw / tot, p_d_raw / tot
        else:
            p_h, p_a = devig_two_way(p_h_raw, p_a_raw)
            p_d = None
        if p_h is None or p_a is None:
            return None
        h_ab = vegas.get("home_abbr", "")
        a_ab = vegas.get("away_abbr", "")
        h_vars = _abbr_variants(h_ab)
        a_vars = _abbr_variants(a_ab)
        if tail == "TIE" and p_d is not None:
            p_yes = p_d
        elif tail in h_vars or (h_ab and (tail in h_ab or h_ab in tail)):
            p_yes = p_h
        elif tail in a_vars or (a_ab and (tail in a_ab or a_ab in tail)):
            p_yes = p_a
        else:
            return None
        fair_p = p_yes if sd_u == "YES" else (1.0 - p_yes)
        return round(fair_p, 4), f"Vegas ML devig -> fair {fair_p*100:.1f}%"

    return None


def evaluate_espn_sharp_fair_value(
    cand: Dict[str, Any],
    max_overpay_cents: float = 5.0,
    odds_map_override: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Universal multi-sport Vegas fair-value gate using free ESPN scoreboard odds.
    Returns `{"matched", "fair_prob", "edge_cents", "vetoed", "reason", "vegas_summary"}`.
    """
    tk_u = str(cand.get("ticker") or "").upper()
    if not any(tok in tk_u for tok in ("SPREAD", "TOTAL", "GAME")):
        return {"matched": False, "vetoed": False, "reason": None}

    cfg = _detect_sport_config(tk_u, str(cand.get("sport") or ""))
    if not cfg:
        return {"matched": False, "vetoed": False, "reason": None}
    espn_path, sp_sigma, tot_sigma = cfg

    if odds_map_override is not None:
        odds_map = odds_map_override
    else:
        date_ymd = _extract_date_ymd(tk_u, str(cand.get("start_time") or cand.get("start_time_iso") or ""))
        odds_map = _fetch_espn_scoreboard_odds(espn_path, date_ymd)

    vegas = _match_game_odds(cand, odds_map)
    if not vegas:
        return {"matched": False, "vetoed": False, "reason": None}

    res = compute_fair_prob_from_vegas(cand, vegas, sp_sigma, tot_sigma)
    if not res:
        return {"matched": False, "vetoed": False, "reason": None}

    fair_prob, summary = res
    ask_price = float(cand.get("price") or 0.0)
    if ask_price > 1.0:
        ask_price = ask_price / 100.0
    if ask_price <= 0.0:
        return {"matched": True, "fair_prob": fair_prob, "edge_cents": 0.0, "vetoed": False, "reason": None, "vegas_summary": summary}

    edge_cents = round((fair_prob - ask_price) * 100.0, 2)
    overpay_cents = round((ask_price - fair_prob) * 100.0, 2)
    if overpay_cents > max_overpay_cents:
        return {
            "matched": True,
            "fair_prob": fair_prob,
            "edge_cents": edge_cents,
            "vetoed": True,
            "reason": f"Negative EV vs Vegas ({summary} vs {ask_price*100:.1f}c ask, -{overpay_cents:.1f}c edge)",
            "vegas_summary": summary,
        }

    return {
        "matched": True,
        "fair_prob": fair_prob,
        "edge_cents": edge_cents,
        "vetoed": False,
        "reason": None,
        "vegas_summary": summary,
    }
