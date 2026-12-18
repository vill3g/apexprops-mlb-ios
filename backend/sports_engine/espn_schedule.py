"""
ESPN Real-Time Sports Schedule & Game Status Cross-Referencer.
Cross-references Kalshi betting events with official ESPN live scoreboards
to obtain accurate commencement times and live in-progress/final game status.
Prevents using Kalshi contract expiration/close timestamps as fake game start times.
"""

import logging
import json
import threading
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger(__name__)

_ESPN_HTTP_CLIENT = None
_ESPN_HTTP_CLIENT_LOCK = threading.Lock()


def _get_espn_http_client():
    global _ESPN_HTTP_CLIENT
    if _ESPN_HTTP_CLIENT is None:
        with _ESPN_HTTP_CLIENT_LOCK:
            if _ESPN_HTTP_CLIENT is None:
                import httpx
                _ESPN_HTTP_CLIENT = httpx.Client(
                    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                )
    return _ESPN_HTTP_CLIENT

EASTERN = ZoneInfo("America/New_York")

ESPN_SCOREBOARD_ENDPOINTS = {
    "NCAAF": "https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?groups=80",
    "NCAAF_FCS": "https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?groups=81",
    "NFL": "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard",
    "NBA": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
    "NCAAB": "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard",
    "NHL": "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard",
    "MLB": "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/scoreboard",
    "SOC_FRA": "https://site.api.espn.com/apis/site/v2/sports/soccer/fra.1/scoreboard",
    "SOC_ENG": "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard",
    "SOC_GER": "https://site.api.espn.com/apis/site/v2/sports/soccer/ger.1/scoreboard",
    "SOC_ESP": "https://site.api.espn.com/apis/site/v2/sports/soccer/esp.1/scoreboard",
    "SOC_ITA": "https://site.api.espn.com/apis/site/v2/sports/soccer/ita.1/scoreboard",
    "SOC_USA": "https://site.api.espn.com/apis/site/v2/sports/soccer/usa.1/scoreboard",
    "SOC_UCL": "https://site.api.espn.com/apis/site/v2/sports/soccer/uefa.champions/scoreboard"
}

_SCHEDULE_CACHE: Dict[str, Any] = {}
_ALL_GAMES_LIST: List[Dict[str, Any]] = []
_LAST_CACHE_FETCH: float = 0.0
CACHE_TTL_SECONDS = 90.0  # 1.5 minutes


def fetch_all_espn_schedules(force: bool = False) -> Dict[str, Dict[str, Any]]:
    """
    Fetches real-time schedules from ESPN across all sports.
    Returns a unified lookup map keyed by normalized team names and sport-prefixed names.
    Protects in-progress ('in') and completed ('post') games from being overwritten by future ('pre') games.
    """
    global _SCHEDULE_CACHE, _LAST_CACHE_FETCH, _ALL_GAMES_LIST
    now = time.time()
    if not force and _SCHEDULE_CACHE and (now - _LAST_CACHE_FETCH < CACHE_TTL_SECONDS):
        return _SCHEDULE_CACHE

    games_by_team: Dict[str, Dict[str, Any]] = {}
    all_games_found: Dict[str, Dict[str, Any]] = {}
    import concurrent.futures

    def _fetch_endpoint(sport_key, url):
        res = {}
        games_list = []
        try:
            resp = _get_espn_http_client().get(url, timeout=4.0)
            if resp.status_code == 200:
                data = resp.json()
                events = data.get("events", [])
                for ev in events:
                    date_str = ev.get("date")
                    if not date_str:
                        continue
                    try:
                        start_dt = datetime.fromisoformat(date_str.replace("Z", "+00:00")).astimezone(EASTERN)
                    except Exception:
                        continue

                    status_obj = ev.get("status", {})
                    type_obj = status_obj.get("type", {})
                    state = type_obj.get("state", "pre")  # 'pre', 'in', 'post'
                    detail = type_obj.get("shortDetail") or type_obj.get("description")

                    competitors = ev.get("competitions", [{}])[0].get("competitors", [])
                    comp0 = ev.get("competitions", [{}])[0]
                    comp_names = []
                    home_abbr = ""
                    away_abbr = ""
                    home_names = []
                    away_names = []
                    for c in competitors:
                        t = c.get("team", {})
                        abbr_u = str(t.get("abbreviation") or "").upper()
                        names = [
                            t.get("name"),
                            t.get("displayName"),
                            t.get("shortDisplayName"),
                            t.get("abbreviation"),
                            t.get("location")
                        ]
                        valid_names = [n.lower().strip() for n in names if n]
                        comp_names.extend(valid_names)
                        if c.get("homeAway") == "home":
                            home_abbr = abbr_u
                            home_names = valid_names
                        elif c.get("homeAway") == "away":
                            away_abbr = abbr_u
                            away_names = valid_names

                    odds0 = (comp0.get("odds") or [{}])[0] if isinstance(comp0.get("odds"), list) and comp0.get("odds") else {}
                    over_under_val = None
                    dk_home_prob = None
                    dk_away_prob = None
                    try:
                        if odds0.get("overUnder") is not None:
                            over_under_val = float(odds0["overUnder"])
                        ml = odds0.get("moneyline") or {}
                        h_ml_s = (ml.get("home") or {}).get("close", {}).get("odds") or (ml.get("home") or {}).get("open", {}).get("odds")
                        a_ml_s = (ml.get("away") or {}).get("close", {}).get("odds") or (ml.get("away") or {}).get("open", {}).get("odds")
                        def _am_to_p(val):
                            if val is None:
                                return None
                            v = float(str(val).replace("+", "").strip())
                            if v < 0:
                                return abs(v) / (abs(v) + 100.0)
                            return 100.0 / (v + 100.0)
                        hp_raw, ap_raw = _am_to_p(h_ml_s), _am_to_p(a_ml_s)
                        if hp_raw and ap_raw and (hp_raw + ap_raw) > 0:
                            tot = hp_raw + ap_raw
                            dk_home_prob = round(hp_raw / tot, 4)
                            dk_away_prob = round(ap_raw / tot, 4)
                    except Exception:
                        pass

                    game_info = {
                        "event_id": ev.get("id"),
                        "name": ev.get("name"),
                        "shortName": ev.get("shortName"),
                        "home_abbr": home_abbr,
                        "away_abbr": away_abbr,
                        "home_names": home_names,
                        "away_names": away_names,
                        "over_under": over_under_val,
                        "dk_home_prob": dk_home_prob,
                        "dk_away_prob": dk_away_prob,
                        "start_dt": start_dt,
                        "start_epoch": start_dt.timestamp(),
                        "state": state,  # 'pre', 'in', 'post'
                        "is_live": (state == "in"),
                        "is_final": (state == "post"),
                        "detail": detail,
                        "sport_key": sport_key,
                    }
                    games_list.append(game_info)

                    base_sport = sport_key.split("_")[0].upper()

                    for nm in comp_names:
                        if nm and len(nm) >= 2:
                            # Sport-prefixed entry always specific
                            res[f"{base_sport.lower()}:{nm}"] = game_info
                            # Bare name entry: only store or overwrite if existing is pre and new is in/post,
                            # or if existing game is further away in time
                            res[nm] = game_info
        except Exception as e:
            logger.debug(f"[ESPNSchedule] Failed fetching {sport_key}: {e}")
        return res, games_list

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(12, len(ESPN_SCOREBOARD_ENDPOINTS))) as executor:
        futs = [executor.submit(_fetch_endpoint, sk, u) for sk, u in ESPN_SCOREBOARD_ENDPOINTS.items()]
        for f in concurrent.futures.as_completed(futs):
            try:
                endpoint_items, endpoint_games = f.result()
                for g in endpoint_games:
                    gid = g.get("event_id") or f"{g.get('sport_key')}:{g.get('shortName')}"
                    all_games_found[gid] = g
                for k, v in endpoint_items.items():
                    if k in games_by_team:
                        existing = games_by_team[k]
                        # Don't let a pre-game overwrite an active/live or final game
                        if existing.get("state") in ("in", "post") and v.get("state") == "pre":
                            continue
                        # If both are pre, keep the sooner game
                        if existing.get("state") == "pre" and v.get("state") == "pre":
                            if existing.get("start_dt") and v.get("start_dt") and existing["start_dt"] <= v["start_dt"]:
                                continue
                    games_by_team[k] = v
            except Exception as fe:
                logger.debug(f"[ESPNSchedule] Concurrent fetch err: {fe}")

    _SCHEDULE_CACHE = games_by_team
    _ALL_GAMES_LIST = list(all_games_found.values())
    _LAST_CACHE_FETCH = now
    return _SCHEDULE_CACHE


def _team_matches_side(query_side: str, names: List[str], abbr: str) -> bool:
    """Accurately checks whether a query side matches a team, enforcing State/Tech/Miami(OH) distinctions."""
    import re
    q = query_side.lower().strip()
    if not q:
        return False
    if abbr and q == abbr.lower():
        return True
    if q in names:
        return True

    has_state = "state" in q or "st" in q.split() or "st." in q.split()
    has_tech = "tech" in q
    has_oh = "oh" in q.split() or "(oh)" in q or ("ohio" in q.split() and "miami" in q)

    q_toks = [w for w in re.sub(r'[^a-z0-9]', ' ', q).split() if len(w) >= 3 and w not in ('the', 'and', 'men', 'women')]
    for n in names:
        n_has_state = "state" in n or "st" in n.split() or "st." in n.split()
        n_has_tech = "tech" in n
        n_has_oh = "oh" in n.split() or "(oh)" in n or ("ohio" in n.split() and "miami" in n)

        if has_state != n_has_state:
            continue
        if has_tech != n_has_tech:
            continue
        if "miami" in q and has_oh != n_has_oh:
            continue

        n_toks = [w for w in re.sub(r'[^a-z0-9]', ' ', n).split() if len(w) >= 3]
        if all(w in n_toks or w in n for w in q_toks):
            return True
    return False


def get_espn_game_info(team_or_matchup: str, sport: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Looks up real-world game schedule & status for a given team name or matchup.
    Enforces 2-sided matchup verification to prevent single-token false collisions.
    Optionally accepts a sport parameter ('NBA', 'NHL', 'NFL', etc.) to prevent cross-sport name collisions.
    """
    import re
    if not team_or_matchup:
        return None
    cache = fetch_all_espn_schedules()
    t_clean = team_or_matchup.lower().strip()
    norm_sport = sport.upper().strip() if sport else None

    # Helper to check if a game matches the desired sport
    def _sport_matches(game: Dict[str, Any]) -> bool:
        if not norm_sport or norm_sport in ("SPORTS", "ALL"):
            return True
        game_sk = game.get("sport_key", "").upper()
        return norm_sport in game_sk or game_sk.startswith(norm_sport)

    # 1. Check for 2-sided matchup (e.g. "Ohio State @ Michigan", "BC at Miami", "Duke vs Wake Forest")
    clean_q = re.sub(r'^(?:Will\s+)?(?:over|under)\s+\d+(?:\.\d+)?\s*(?:goals?|points?|pts)?(?:\s+be\s+scored)?\s*(?:in\s+)?', '', t_clean, flags=re.IGNORECASE)
    clean_q = re.sub(r'\s*-\s*\d+(?:\.\d+)?\s*(?:goals?|points?|pts)?\b.*$', '', clean_q, flags=re.IGNORECASE)
    clean_q = re.sub(r'\s+(?:wins|cover|spread)\b.*$', '', clean_q, flags=re.IGNORECASE)
    clean_q = re.sub(r'^(?:NO\s+·\s*|YES\s+·\s*)', '', clean_q, flags=re.IGNORECASE).strip()

    delims = [r'\s+at\s+', r'\s*@\s*', r'\s+vs\.?\s+', r'\s*-\s*']
    s1, s2 = None, None
    for d in delims:
        parts = re.split(d, clean_q, flags=re.IGNORECASE)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            s1, s2 = parts[0].strip(), parts[1].strip()
            break

    global _ALL_GAMES_LIST
    if s1 and s2 and _ALL_GAMES_LIST:
        for g in _ALL_GAMES_LIST:
            if not _sport_matches(g):
                continue
            h_names = g.get("home_names", [])
            a_names = g.get("away_names", [])
            h_abbr = g.get("home_abbr", "")
            a_abbr = g.get("away_abbr", "")

            # Matchup must verify BOTH competitors (s1=away & s2=home, or s1=home & s2=away)
            if (_team_matches_side(s1, a_names, a_abbr) and _team_matches_side(s2, h_names, h_abbr)) or \
               (_team_matches_side(s1, h_names, h_abbr) and _team_matches_side(s2, a_names, a_abbr)):
                return g

    # 2. Smart single-team lookup against _ALL_GAMES_LIST
    if _ALL_GAMES_LIST:
        for g in _ALL_GAMES_LIST:
            if not _sport_matches(g):
                continue
            h_names = g.get("home_names", [])
            a_names = g.get("away_names", [])
            if _team_matches_side(clean_q, h_names, g.get("home_abbr", "")) or \
               _team_matches_side(clean_q, a_names, g.get("away_abbr", "")):
                return g

    # 3. Check sport-prefixed key in cache if sport provided
    if norm_sport:
        sport_prefix = norm_sport.lower()
        if f"{sport_prefix}:{t_clean}" in cache:
            return cache[f"{sport_prefix}:{t_clean}"]

    # 4. Direct match with sport filter preference
    if t_clean in cache:
        cand = cache[t_clean]
        if _sport_matches(cand):
            return cand

    # 5. Substring matches with sport filtering (only for keys >= 4 chars to prevent token collision)
    for k, v in cache.items():
        bare_key = k.split(":", 1)[1] if ":" in k else k
        if len(bare_key) >= 4 and bare_key in t_clean and _sport_matches(v):
            # Guard against "ohio" matching "ohio state"
            if bare_key in ("ohio", "michigan", "florida", "georgia", "arizona", "utah", "kansas", "oregon", "iowa", "mississippi"):
                if f"{bare_key} state" in t_clean and "bobcats" not in t_clean:
                    continue
            return v

    return None


_BPI_SUMMARY_CACHE: Dict[str, Tuple[float, Dict[str, float]]] = {}

_KALSHI_ESPN_ALIASES = {
    "WAS": "WSH", "WSH": "WSH",
    "UTA": "UTAH", "UTAH": "UTAH",
    "NYK": "NY", "NY": "NY",
    "GSW": "GS", "GS": "GS",
    "NOP": "NO", "NO": "NO",
    "SAS": "SA", "SA": "SA",
}


def _norm_abbr(code: str) -> str:
    c = str(code or "").upper().strip()
    return _KALSHI_ESPN_ALIASES.get(c, c)


def get_espn_market_context(
    team_or_matchup: str,
    sport: Optional[str] = None,
    team_side: Optional[str] = None,
    fetch_bpi: bool = False,
    expected_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Returns external ESPN/DraftKings market context (`over_under`, `dk_prob`, `bpi_prob`) for a game/team.
    Verifies opponent & calendar slate date so future games (e.g. 11/18 WASTOR) never collide with today's (11/17 NYKTOR).
    """
    import re as _re
    info = get_espn_game_info(team_or_matchup, sport=sport)
    if not info:
        return {}
    # Verify calendar slate date if provided or inferable
    if expected_date and info.get("start_dt"):
        if info["start_dt"].strftime("%Y-%m-%d") != str(expected_date)[:10]:
            return {}

    h_ab = _norm_abbr(info.get("home_abbr") or "")
    a_ab = _norm_abbr(info.get("away_abbr") or "")

    # Verify both matchup teams align when matchup string contains '@' or 'vs'
    parts_m = _re.split(r'\s*(?:@|vs\.?)\s*', str(team_or_matchup or ""), flags=_re.IGNORECASE)
    if len(parts_m) >= 2 and h_ab and a_ab:
        t1_tok = _norm_abbr(parts_m[0].strip().split()[0]) if parts_m[0].strip() else ""
        t2_tok = _norm_abbr(parts_m[1].strip().split()[0]) if parts_m[1].strip() else ""
        if t1_tok and t2_tok and len(t1_tok) <= 4 and len(t2_tok) <= 4:
            if {t1_tok, t2_tok} != {h_ab, a_ab}:
                return {}

    out: Dict[str, Any] = {
        "over_under": info.get("over_under"),
        "dk_home_prob": info.get("dk_home_prob"),
        "dk_away_prob": info.get("dk_away_prob"),
        "home_abbr": info.get("home_abbr") or "",
        "away_abbr": info.get("away_abbr") or "",
    }
    team_tok = _norm_abbr(team_side or "")
    name_l = str(info.get("name") or "").lower()
    is_home = False
    is_away = False
    if team_tok:
        if team_tok == h_ab or (len(team_tok) >= 3 and team_tok.lower() in name_l.split(" at ")[-1]):
            is_home = True
        elif team_tok == a_ab or (len(team_tok) >= 3 and team_tok.lower() in name_l.split(" at ")[0]):
            is_away = True
    if is_home:
        out["dk_prob"] = out["dk_home_prob"]
    elif is_away:
        out["dk_prob"] = out["dk_away_prob"]

    eid = str(info.get("event_id") or "")
    if fetch_bpi and eid and str(info.get("sport_key") or "").upper() == "NBA":
        now = time.time()
        cached = _BPI_SUMMARY_CACHE.get(eid)
        bpi_map = cached[1] if (cached and now - cached[0] < 900.0) else None
        if bpi_map is None:
            try:
                resp = _get_espn_http_client().get(
                    f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={eid}",
                    timeout=3.5,
                )
                summ = resp.json() if resp.status_code == 200 else {}
                pred = summ.get("predictor") or {}
                hp = (pred.get("homeTeam") or {}).get("gameProjection")
                ap = (pred.get("awayTeam") or {}).get("gameProjection")
                bpi_map = {}
                if hp is not None:
                    bpi_map["home"] = round(float(hp) / 100.0, 4)
                if ap is not None:
                    bpi_map["away"] = round(float(ap) / 100.0, 4)
                _BPI_SUMMARY_CACHE[eid] = (now, bpi_map)
            except Exception:
                bpi_map = {}
        if bpi_map:
            if is_home and "home" in bpi_map:
                out["bpi_prob"] = bpi_map["home"]
            elif is_away and "away" in bpi_map:
                out["bpi_prob"] = bpi_map["away"]
    return out
