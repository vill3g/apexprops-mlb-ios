import urllib.request
import json
import logging
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

def _get_urls() -> list:
    now_et = datetime.now(ZoneInfo("America/New_York"))
    # Sports day rolls over at 5:00 AM ET so late-night West Coast games stay live past midnight
    today_key = (now_et - timedelta(hours=5)).strftime("%Y%m%d")
    return [
        ("NBA", f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={today_key}&limit=100"),
        ("NHL", f"https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard?dates={today_key}&limit=100"),
        ("NFL", f"https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates={today_key}&limit=100"),
        ("NCAAF", f"https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?dates={today_key}&groups=80&limit=300"),
        ("NCAAF", f"https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?dates={today_key}&groups=81&limit=300"),
        ("NCAAB", f"https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard?dates={today_key}&limit=300"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/eng.2/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/eng.league_cup/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/esp.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/ger.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/ita.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/ita.coppa_italia/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/fra.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/ned.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/usa.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC_UCL", f"https://site.api.espn.com/apis/site/v2/sports/soccer/uefa.champions/scoreboard?dates={today_key}&limit=100"),
        ("SOC_UEL", f"https://site.api.espn.com/apis/site/v2/sports/soccer/uefa.europa/scoreboard?dates={today_key}&limit=100"),
        ("SOC_UECL", f"https://site.api.espn.com/apis/site/v2/sports/soccer/uefa.europa.conf/scoreboard?dates={today_key}&limit=100"),
        ("SOC_MEX", f"https://site.api.espn.com/apis/site/v2/sports/soccer/mex.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC_BRA", f"https://site.api.espn.com/apis/site/v2/sports/soccer/bra.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/ksa.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/tur.1/scoreboard?dates={today_key}&limit=100"),
        ("SOC", f"https://site.api.espn.com/apis/site/v2/sports/soccer/por.1/scoreboard?dates={today_key}&limit=100"),
    ]

# Kalshi ticker code aliases to ESPN team abbreviations
_KALSHI_ABBR_ALIASES = {
    "RCC": ["CEL", "VGO"],
    "CEL": ["RCC"],
    "DIN": ["DZG", "DZ"],
    "DZG": ["DIN"],
    "LEV": ["B04", "BAY"],
    "B04": ["LEV"],
    "SKB": ["SKBR", "BRA"],
    "SKBR": ["SKB"],
    "CRY": ["CRY", "CP"],
    "RSO": ["RSO", "SOC"],
    "BBL": ["BOR", "BBL"],
    "ATA": ["ATN", "ATA"],
    "TSG": ["HOF", "TSG"],
    "STU": ["STU", "STG"],
    "PAC": ["PAC"],
    "CDG": ["GDL", "CHIV", "CDG"],
    "NY": ["NYK"],
    "NYK": ["NY"],
    "GS": ["GSW"],
    "GSW": ["GS"],
    "NO": ["NOP"],
    "NOP": ["NO"],
    "SA": ["SAS"],
    "SAS": ["SA"],
    "UTAH": ["UTA"],
    "UTA": ["UTAH"],
    "WSH": ["WAS"],
    "WAS": ["WSH"],
    "PHX": ["PHO"],
    "PHO": ["PHX"],
    "TA&M": ["TXAM", "TAMU"],
    "SC": ["SCAR"],
    "JAC": ["JKST", "JSU"],
    "JXST": ["JVST"],
    "CONN": ["UCONN"],
    "UCONN": ["CONN"],
    "ULM": ["ULM"],
    "ARST": ["ARKST"],
    "TB": ["TBL"],
    "TBL": ["TB"],
    "NJ": ["NJD"],
    "NJD": ["NJ"],
    "LA": ["LAK"],
    "LAK": ["LA"],
    "SJ": ["SJS"],
    "SJS": ["SJ"],
    "VGK": ["VEG", "LV"],
    "VEG": ["VGK"],
    "CBJ": ["CLB"],
    "CLB": ["CBJ"],
    "STL": ["ST LOUIS"],
    "MTL": ["MON"],
    "MON": ["MTL"],
    "AHL": ["AAS", "AHL"],
    "AAS": ["AHL"],
    "ALF": ["FAI", "ALF"],
    "FAI": ["ALF"],
    "NSR": ["ALN", "NSR"],
    "ALN": ["NSR"],
    "ITT": ["ITJ", "ITT"],
    "ITJ": ["ITT"],
    "NEOM": ["NEO", "NEOM"],
    "NEO": ["NEOM"],
    "KHO": ["AKH", "KHO"],
    "AKH": ["KHO"],
}

_LIVE_TRACKER_CACHE: Dict[str, Any] = {}
_LIVE_TRACKER_CACHE_TIME: float = 0.0
_LIVE_TRACKER_LOCK = threading.Lock()
_LIVE_TRACKER_UPDATING = False
_LIVE_TRACKER_TTL: float = 12.0

def _do_refresh_tracker() -> Dict[str, Any]:
    global _LIVE_TRACKER_CACHE, _LIVE_TRACKER_CACHE_TIME, _LIVE_TRACKER_UPDATING
    tracker: Dict[str, Any] = {}
    import concurrent.futures

    def _fetch_single_sport(sport, url):
        res_items = {}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for ev in data.get("events", []):
                    status_obj = ev.get("status", {})
                    type_obj = status_obj.get("type", {})
                    state = type_obj.get("state", "pre")  # 'pre', 'in', 'post'
                    detail = type_obj.get("shortDetail") or type_obj.get("detail") or "Scheduled"
                    comps = ev.get("competitions", [{}])[0].get("competitors", [])

                    home_c = next((c for c in comps if c.get("homeAway") == "home"), {})
                    away_c = next((c for c in comps if c.get("homeAway") == "away"), {})

                    home_abbr = str(home_c.get("team", {}).get("abbreviation", "HOME")).upper()
                    away_abbr = str(away_c.get("team", {}).get("abbreviation", "AWAY")).upper()
                    home_score = int(home_c.get("score") or 0)
                    away_score = int(away_c.get("score") or 0)

                    score_display = f"{away_abbr} {away_score} - {home_score} {home_abbr}"
                    matchup_display = f"{away_abbr} @ {home_abbr}"

                    info = {
                        "event_id": str(ev.get("id") or ""),
                        "sport": sport,
                        "state": state,
                        "is_live": (state == "in"),
                        "is_final": (state == "post"),
                        "clock": detail,
                        "score": score_display,
                        "matchup": matchup_display,
                        "home_team": str(home_c.get("team", {}).get("displayName") or home_abbr),
                        "away_team": str(away_c.get("team", {}).get("displayName") or away_abbr),
                        "home_score": home_score,
                        "away_score": away_score,
                        "home_abbr": home_abbr,
                        "away_abbr": away_abbr,
                    }

                    # Index by both team codes (e.g. "fsubc")
                    code_pair = f"{away_abbr}{home_abbr}".lower()
                    res_items[f"{sport.lower()}:code:{code_pair}"] = info
                    res_items[f"code:{code_pair}"] = info

                    # Check aliases for Kalshi code matching
                    away_aliases = [away_abbr] + _KALSHI_ABBR_ALIASES.get(away_abbr, [])
                    home_aliases = [home_abbr] + _KALSHI_ABBR_ALIASES.get(home_abbr, [])
                    for a_al in away_aliases:
                        for h_al in home_aliases:
                            al_pair = f"{a_al}{h_al}".lower()
                            res_items[f"{sport.lower()}:code:{al_pair}"] = info
                            res_items[f"code:{al_pair}"] = info
                            rev_pair = f"{h_al}{a_al}".lower()
                            res_items[f"{sport.lower()}:code:{rev_pair}"] = info
                            res_items[f"code:{rev_pair}"] = info

                    # Index by team display names and keywords
                    for c_side in (home_c, away_c):
                        t_data = c_side.get("team", {})
                        names_to_index = [
                            t_data.get("displayName"),
                            t_data.get("name"),
                            t_data.get("shortDisplayName"),
                            t_data.get("abbreviation")
                        ]
                        for n in names_to_index:
                            if n and len(str(n)) >= 3:
                                res_items[f"{sport.lower()}:{str(n).lower().strip()}"] = info
                                res_items[str(n).lower().strip()] = info
        except Exception as e:
            logger.debug(f"[LiveGameTracker] Error fetching {sport} scoreboard: {e}")
        return res_items

    def _fetch_single_tennis(tour: str):
        res_items = {}
        today_key = datetime.now(ZoneInfo("America/New_York")).strftime("%Y%m%d")
        url = f"https://site.api.espn.com/apis/site/v2/sports/tennis/{tour}/scoreboard?dates={today_key}&limit=100"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for ev in data.get("events", []):
                    for comp in ev.get("competitions", []):
                        status_obj = comp.get("status", {})
                        type_obj = status_obj.get("type", {})
                        state = type_obj.get("state", "pre")  # 'pre', 'in', 'post'
                        clock_detail = type_obj.get("shortDetail") or type_obj.get("detail") or "Scheduled"
                        competitors = comp.get("competitors", [])
                        if len(competitors) >= 2:
                            is_doubles = any("/" in ((c.get("athlete") or {}).get("displayName") or "") for c in competitors)
                            if is_doubles:
                                continue

                            p1 = competitors[0]
                            p2 = competitors[1]
                            p1_name = (p1.get("athlete") or {}).get("displayName") or ""
                            p2_name = (p2.get("athlete") or {}).get("displayName") or ""
                            if not p1_name or not p2_name:
                                continue

                            p1_lines = [int(s.get("value", 0)) for s in p1.get("linescores", []) if s.get("value") is not None]
                            p2_lines = [int(s.get("value", 0)) for s in p2.get("linescores", []) if s.get("value") is not None]

                            score_parts = []
                            max_sets = max(len(p1_lines), len(p2_lines))
                            for idx in range(max_sets):
                                s1 = p1_lines[idx] if idx < len(p1_lines) else 0
                                s2 = p2_lines[idx] if idx < len(p2_lines) else 0
                                score_parts.append(f"{s1}-{s2}")
                            tennis_score_str = ", ".join(score_parts) if score_parts else "0-0"

                            p1_sets = sum(1 for s in p1.get("linescores", []) if s.get("winner"))
                            p2_sets = sum(1 for s in p2.get("linescores", []) if s.get("winner"))

                            current_p1_games = p1_lines[-1] if p1_lines else 0
                            current_p2_games = p2_lines[-1] if p2_lines else 0

                            t_info = {
                                "sport": "TEN",
                                "tour": tour.upper(),
                                "state": state,
                                "is_live": (state == "in"),
                                "is_final": (state == "post"),
                                "clock": clock_detail,
                                "score": f"{p1_name.split()[-1]} {tennis_score_str} {p2_name.split()[-1]}",
                                "score_detail": tennis_score_str,
                                "home_team": p1_name,
                                "away_team": p2_name,
                                "home_score": p1_sets,
                                "away_score": p2_sets,
                                "current_set_score": f"{current_p1_games}-{current_p2_games}",
                            }

                            for p in (p1_name, p2_name):
                                res_items[f"ten:{p.lower().strip()}"] = t_info
                                res_items[p.lower().strip()] = t_info
                                p_last = p.split()[-1].lower().strip()
                                if len(p_last) >= 4:
                                    res_items[p_last] = t_info
        except Exception as e:
            logger.debug(f"[LiveGameTracker] Error fetching tennis {tour}: {e}")
        return res_items

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as executor:
        futures = [executor.submit(_fetch_single_sport, s, u) for s, u in _get_urls()]
        futures.extend([executor.submit(_fetch_single_tennis, tour) for tour in ("wta", "atp")])
        for fut in concurrent.futures.as_completed(futures):
            try:
                res = fut.result()
                if res:
                    for k, info in res.items():
                        existing = tracker.get(k)
                        if existing:
                            if existing.get("is_live") and not info.get("is_live"):
                                continue
                            if existing.get("is_final") and not (info.get("is_live") or info.get("is_final")):
                                continue
                        tracker[k] = info
            except Exception as fe:
                logger.debug(f"[LiveGameTracker] Concurrent fetch error: {fe}")

    with _LIVE_TRACKER_LOCK:
        _LIVE_TRACKER_CACHE = tracker
        _LIVE_TRACKER_CACHE_TIME = time.time()
        _LIVE_TRACKER_UPDATING = False

    return tracker


def fetch_live_game_tracker(force_refresh: bool = False) -> Dict[str, Any]:
    """Returns a lookup mapping of team names / keywords / ticker codes to live in-game status and scores."""
    global _LIVE_TRACKER_CACHE, _LIVE_TRACKER_CACHE_TIME, _LIVE_TRACKER_UPDATING
    now = time.time()
    with _LIVE_TRACKER_LOCK:
        if _LIVE_TRACKER_CACHE:
            if not force_refresh and (now - _LIVE_TRACKER_CACHE_TIME < _LIVE_TRACKER_TTL):
                return _LIVE_TRACKER_CACHE
            if _LIVE_TRACKER_UPDATING:
                return _LIVE_TRACKER_CACHE
            if not force_refresh:
                _LIVE_TRACKER_UPDATING = True
                threading.Thread(target=_do_refresh_tracker, daemon=True, name="LiveGameTrackerRefresh").start()
                return _LIVE_TRACKER_CACHE

    return _do_refresh_tracker()
