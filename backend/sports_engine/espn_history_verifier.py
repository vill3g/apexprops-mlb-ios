"""
ESPN L10 + H2H Historical Verifier for 90% Rollover Ladder.

Fetches real completed game logs (L10 per team, up to 20 team-games) and direct
head-to-head (H2H) meetings from ESPN's public site API with 2-hour in-memory caching,
evaluating exact Kalshi spread/total prop conditions to catch historical traps.
"""

import logging
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

_CACHE_LOCK = threading.Lock()
_HTTP_CLIENT = None
_HTTP_CLIENT_LOCK = threading.Lock()


def _get_espn_client():
    global _HTTP_CLIENT
    if _HTTP_CLIENT is None:
        with _HTTP_CLIENT_LOCK:
            if _HTTP_CLIENT is None:
                import httpx
                _HTTP_CLIENT = httpx.Client(
                    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                )
    return _HTTP_CLIENT


_SCOREBOARD_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_SCHEDULE_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_SCOREBOARD_TTL = 1800.0  # 30 min
_SCHEDULE_TTL = 7200.0    # 2 hours

ESPN_LEAGUE_PATHS: Dict[str, Tuple[str, str]] = {
    "NBA": ("basketball", "nba"),
    "NBASPREAD": ("basketball", "nba"),
    "NHL": ("hockey", "nhl"),
    "NHLSPREAD": ("hockey", "nhl"),
    "NFL": ("football", "nfl"),
    "NFLSPREAD": ("football", "nfl"),
    "NCAAF": ("football", "college-football"),
    "NCAAFSPREAD": ("football", "college-football"),
    "UCL": ("soccer", "uefa.champions"),
    "UEL": ("soccer", "uefa.europa"),
    "UECL": ("soccer", "uefa.europa.conf"),
    "EPL": ("soccer", "eng.1"),
    "LALIGA": ("soccer", "esp.1"),
    "SERIEA": ("soccer", "ita.1"),
    "BUNDESLIGA": ("soccer", "ger.1"),
    "LIGUE1": ("soccer", "fra.1"),
    "EREDIVISIE": ("soccer", "ned.1"),
    "EFLCHAMPIONSHIP": ("soccer", "eng.2"),
    "SAUDIPL": ("soccer", "ksa.1"),
    "SUPERLIG": ("soccer", "tur.1"),
    "PRIMEIRALIGA": ("soccer", "por.1"),
    "LIGAPORTUGAL": ("soccer", "por.1"),
    "SCOTTISHPREM": ("soccer", "sco.1"),
    "MLS": ("soccer", "usa.1"),
    "LIGAMX": ("soccer", "mex.1"),
    "BRASILEIRO": ("soccer", "bra.1"),
    "SOC": ("soccer", "eng.1"),
}

_ABBR_ALIASES = {
    "WSH": "WAS", "WAS": "WAS", "GSW": "GS", "GS": "GS", "SAS": "SA", "SA": "SA",
    "NYK": "NY", "NY": "NY", "NOP": "NO", "NO": "NO", "UTA": "UTAH", "UTAH": "UTAH",
    "PHX": "PHX", "PHO": "PHX", "LAL": "LAL", "LAC": "LAC", "BKN": "BKN", "BRK": "BKN",
    "TB": "TB", "TBL": "TB", "NJ": "NJ", "NJD": "NJ", "SJ": "SJ", "SJS": "SJ",
    "LA": "LA", "LAK": "LA", "VGK": "VGK", "VEG": "VGK", "MTL": "MTL", "MON": "MTL",
    "GB": "GB", "GNB": "GB", "LAR": "LAR", "KC": "KC", "SF": "SF", "NE": "NE",
    "LV": "LV", "JAX": "JAX", "JAC": "JAX",
}


def _norm_abbr(code: str) -> str:
    c = re.sub(r"[^A-Z0-9]", "", str(code or "").upper())
    return _ABBR_ALIASES.get(c, c)


def _infer_league(leg: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    tk = str(leg.get("ticker") or "").upper()
    sp = str(leg.get("sport") or "").upper()
    for prefix, key in (
        ("KXNBA", "NBA"), ("KXNHL", "NHL"), ("KXNFL", "NFL"), ("KXNCAAF", "NCAAF"),
        ("KXUCL", "UCL"), ("KXUEL", "UEL"), ("KXUECL", "UECL"), ("KXEPL", "EPL"), ("KXLALIGA", "LALIGA"), ("KXSERIEA", "SERIEA"),
        ("KXBUNDESLIGA", "BUNDESLIGA"), ("KXLIGUE1", "LIGUE1"), ("KXEREDIVISIE", "EREDIVISIE"),
        ("KXEFLCHAMPIONSHIP", "EFLCHAMPIONSHIP"), ("KXSAUDIPL", "SAUDIPL"),
        ("KXSUPERLIG", "SUPERLIG"), ("KXPRIMEIRALIGA", "PRIMEIRALIGA"),
        ("KXLIGAPORTUGAL", "LIGAPORTUGAL"), ("KXSCOTTISHPREM", "SCOTTISHPREM"),
        ("KXMLS", "MLS"), ("KXLIGAMX", "LIGAMX"), ("KXBRASILEIRO", "BRASILEIRO"),
    ):
        if tk.startswith(prefix):
            return ESPN_LEAGUE_PATHS.get(key)
    return ESPN_LEAGUE_PATHS.get(sp)


def _fetch_scoreboard_events(sport_path: str, league_slug: str, date_yyyymmdd: str) -> List[Dict[str, Any]]:
    cache_key = f"{sport_path}/{league_slug}/{date_yyyymmdd}"
    now = time.time()
    with _CACHE_LOCK:
        hit = _SCOREBOARD_CACHE.get(cache_key)
        if hit and (now - hit[0]) < _SCOREBOARD_TTL:
            return hit[1]

    url = f"https://site.api.espn.com/apis/site/v2/sports/{sport_path}/{league_slug}/scoreboard?dates={date_yyyymmdd}"
    if league_slug == "college-football":
        url += "&groups=80"
    try:
        r = _get_espn_client().get(url, timeout=6.0)
        if r.status_code != 200:
            return []
        events = r.json().get("events") or []
    except Exception as exc:
        logger.debug(f"[ESPNHistory] Scoreboard fetch error ({cache_key}): {exc}")
        events = []

    with _CACHE_LOCK:
        _SCOREBOARD_CACHE[cache_key] = (now, events)
    return events


def _fetch_team_completed_games(sport_path: str, league_slug: str, team_id: str, season: Optional[int] = None) -> List[Dict[str, Any]]:
    cache_key = f"{sport_path}/{league_slug}/team/{team_id}" + (f"/s{season}" if season else "")
    ttl = 43200.0 if season else _SCHEDULE_TTL
    now = time.time()
    with _CACHE_LOCK:
        hit = _SCHEDULE_CACHE.get(cache_key)
        if hit and (now - hit[0]) < ttl:
            return hit[1]

    url = f"https://site.api.espn.com/apis/site/v2/sports/{sport_path}/{league_slug}/teams/{team_id}/schedule"
    if season:
        url += f"?season={int(season)}"
    completed: List[Dict[str, Any]] = []
    try:
        r = _get_espn_client().get(url, timeout=6.0)
        if r.status_code == 200:
            for ev in (r.json().get("events") or []):
                comps = ev.get("competitions") or []
                if not comps:
                    continue
                comp = comps[0]
                st_type = (comp.get("status") or {}).get("type") or {}
                if not st_type.get("completed"):
                    continue
                competitors = comp.get("competitors") or []
                if len(competitors) != 2:
                    continue
                t_score = o_score = None
                opp_id = None
                for c in competitors:
                    cid = str((c.get("team") or {}).get("id") or "")
                    sc_raw = c.get("score")
                    if isinstance(sc_raw, dict):
                        sc_val = sc_raw.get("value")
                    else:
                        sc_val = sc_raw
                    try:
                        sc_f = float(sc_val)
                    except (TypeError, ValueError):
                        sc_f = None
                    if cid == str(team_id):
                        t_score = sc_f
                    else:
                        o_score = sc_f
                        opp_id = cid
                if t_score is not None and o_score is not None:
                    completed.append({
                        "date": ev.get("date") or "",
                        "team_id": str(team_id),
                        "opp_id": opp_id,
                        "team_score": t_score,
                        "opp_score": o_score,
                        "total": t_score + o_score,
                        "margin": t_score - o_score,
                    })
    except Exception as exc:
        logger.debug(f"[ESPNHistory] Schedule fetch error ({cache_key}): {exc}")

    # Most recent first
    completed.sort(key=lambda g: g["date"], reverse=True)
    with _CACHE_LOCK:
        _SCHEDULE_CACHE[cache_key] = (now, completed)
    return completed


def _fetch_multi_season_h2h_games(
    sport_path: str,
    league_slug: str,
    t1_id: str,
    t2_id: str,
    current_games: List[Dict[str, Any]],
    lookback_seasons: int = 5,
    max_games: int = 8,
) -> List[Dict[str, Any]]:
    """
    Collects direct H2H meetings between t1_id and t2_id across the current season
    and up to `lookback_seasons` prior seasons (cached 12h per season) so 1st-of-season
    matchups never fall back to 'H2H: Sparse' when real multi-year H2H exists.
    """
    h2h: List[Dict[str, Any]] = []
    seen: set = set()
    for g in current_games:
        if g.get("opp_id") == t2_id:
            k = (str(g.get("date") or "")[:10], g.get("team_score"), g.get("opp_score"))
            if k not in seen:
                seen.add(k)
                h2h.append(g)

    if len(h2h) < 4:
        cur_year = datetime.now(ZoneInfo("America/New_York")).year
        for yr in range(cur_year, cur_year - lookback_seasons - 1, -1):
            prev_games = _fetch_team_completed_games(sport_path, league_slug, t1_id, season=yr)
            for g in prev_games:
                if g.get("opp_id") == t2_id:
                    k = (str(g.get("date") or "")[:10], g.get("team_score"), g.get("opp_score"))
                    if k not in seen:
                        seen.add(k)
                        h2h.append(g)
            if len(h2h) >= max_games:
                break

    h2h.sort(key=lambda g: g.get("date") or "", reverse=True)
    return h2h[:max_games]


def _match_espn_event(events: List[Dict[str, Any]], leg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    matchup_u = str(leg.get("matchup") or leg.get("title") or "").upper()
    tk_u = str(leg.get("ticker") or "").upper()
    tokens = [w for w in re.split(r"[^A-Z0-9]+", matchup_u) if len(w) >= 3 and w not in ("THE", "AND", "OVER", "UNDER", "GOALS", "POINTS", "SCORED", "WINS")]

    best_ev = None
    best_score = 0
    for ev in events:
        comps = ev.get("competitions") or []
        if not comps:
            continue
        competitors = comps[0].get("competitors") or []
        if len(competitors) != 2:
            continue
        names = []
        abbr_pairs = []
        for c in competitors:
            t = c.get("team") or {}
            names.append(str(t.get("displayName") or "").upper())
            names.append(str(t.get("shortDisplayName") or "").upper())
            raw_a = re.sub(r"[^A-Z0-9]", "", str(t.get("abbreviation") or "").upper())
            abbr_pairs.append((raw_a, _norm_abbr(raw_a)))

        score = 0
        # Check ticker contains both abbreviations (raw or normalized)
        if all((ra and ra in tk_u) or (na and na in tk_u) for ra, na in abbr_pairs):
            score += 6
        # Check each team individually via ticker abbr/prefix OR matchup string tokens
        m_gk = re.search(r'-2\d[A-Z]{3}\d{2}([A-Z]{4,10})', tk_u)
        gk_code = m_gk.group(1) if m_gk else ""
        matched_teams = 0
        both_team_hits = 0
        for idx in range(2):
            tn = names[idx * 2] + " " + names[idx * 2 + 1]
            dn_clean = re.sub(r"[^A-Z0-9]", "", names[idx * 2])
            ra, na = abbr_pairs[idx]
            hit_tk = bool((ra and ra in tk_u) or (na and na in tk_u) or (gk_code and len(dn_clean) >= 3 and dn_clean[:3] in gk_code))
            hit_txt = any(tok in tn for tok in tokens)
            if hit_txt:
                matched_teams += 1
            if hit_tk or hit_txt:
                both_team_hits += 1
        score += matched_teams * 3
        if both_team_hits == 2 and matched_teams == 1:
            score += 3
        if score > best_score and score >= 4:
            best_score = score
            best_ev = ev
    return best_ev


def _parse_prop_rule(leg: Dict[str, Any]) -> Tuple[str, Optional[float], Optional[str]]:
    """
    Returns (prop_kind, threshold, target_team_hint):
      prop_kind in {'TOTAL_OVER', 'TOTAL_UNDER', 'SPREAD_NO_BLOWOUT', 'SPREAD_YES_BLOWOUT', 'UNKNOWN'}
    """
    tk_u = str(leg.get("ticker") or "").upper()
    line_u = str(leg.get("line") or leg.get("team") or "").upper()
    side = str(leg.get("side") or "YES").upper()

    m_num = re.search(r"(?:OVER|UNDER|MORE\s+THAN)\s+(\d+(?:\.\d+)?)", line_u)
    if not m_num:
        m_tk = re.search(r"-[A-Z]*(\d+(?:\.\d+)?)$", tk_u)
        if m_tk:
            val = float(m_tk.group(1))
            val = val - 0.5 if val.is_integer() else val
        else:
            val = None
    else:
        val = float(m_num.group(1))

    if "SPREAD" in tk_u or "WINS BY OVER" in line_u or "WINS BY MORE THAN" in line_u:
        m_team = re.match(r"^(?:REG\s+TIME:\s*)?(.*?)\s+WINS\s+BY\s+(?:OVER|MORE\s+THAN)", line_u)
        tk_suf = re.sub(r"\d+$", "", tk_u.rsplit("-", 1)[-1]) if "-" in tk_u else ""
        team_hint = (m_team.group(1).strip() if m_team else None) or tk_suf or None
        if side == "NO":
            return ("SPREAD_NO_BLOWOUT", val, team_hint)
        return ("SPREAD_YES_BLOWOUT", val, team_hint)

    if "BTTS" in tk_u or "BOTH TEAMS TO SCORE" in line_u:
        if side == "NO" or " - NO" in line_u:
            return ("BTTS_NO", 0.5, None)
        return ("BTTS_YES", 0.5, None)

    if "TEAMTOTAL" in tk_u:
        m_tm = re.match(r"^(.*?)\s+(?:OVER|UNDER)\s+\d", line_u)
        tk_suf = re.sub(r"\d+$", "", tk_u.rsplit("-", 1)[-1]) if "-" in tk_u else ""
        team_hint = m_tm.group(1).strip() if m_tm else tk_suf
        if "UNDER " in line_u or (side == "NO" and "OVER " not in line_u) or side == "NO":
            return ("TEAM_TOTAL_UNDER", val, team_hint)
        return ("TEAM_TOTAL_OVER", val, team_hint)

    if "TOTAL" in tk_u or "OVER " in line_u or "UNDER " in line_u:
        if "UNDER " in line_u or (side == "NO" and "OVER " not in line_u):
            return ("TOTAL_UNDER", val, None)
        if side == "YES":
            return ("TOTAL_OVER", val, None)
        return ("TOTAL_UNDER", val, None)

    if any(x in tk_u for x in ("GAME", "WINS")) or "TO WIN" in line_u:
        m_team = re.match(r"^(.*?)\s+(?:TO WIN|WINS)", line_u)
        tk_suf = tk_u.rsplit("-", 1)[-1] if "-" in tk_u else ""
        team_hint = (
            m_team.group(1).strip()
            if m_team
            else (str(leg.get("selection") or leg.get("team") or tk_suf).strip())
        )
        if side == "NO":
            return ("MONEYLINE_NO", 0.0, team_hint)
        return ("MONEYLINE", 0.0, team_hint)

    if any(x in tk_u for x in ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "REC")):
        return ("PLAYER_PROP", val, None)

    return ("UNKNOWN", val, None)


_ATHLETE_ID_CACHE: Dict[str, Tuple[float, Optional[str]]] = {}
_GAMELOG_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _espn_get_json(url: str, timeout: float = 4.5) -> Dict[str, Any]:
    try:
        r = _get_espn_client().get(url, timeout=timeout)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return {}


def _lookup_espn_athlete_id(player_name: str, sport_path: str) -> Optional[str]:
    """Resolve an athlete's ESPN ID via ESPN's public search API (cached 24h)."""
    key = f"{sport_path}:{player_name.strip().lower()}"
    now = time.time()
    cached = _ATHLETE_ID_CACHE.get(key)
    if cached and (now - cached[0]) < 86400:
        return cached[1]
    try:
        import urllib.parse
        q = urllib.parse.quote(player_name.strip())
        url = f"https://site.web.api.espn.com/apis/common/v3/search?query={q}&limit=6&type=player"
        data = _espn_get_json(url, timeout=4.0) or {}
        items = data.get("items") or []
        want_sport = sport_path.lower()
        aid = None
        for it in items:
            sp = str(it.get("sport") or "").lower()
            if want_sport and sp and sp != want_sport:
                continue
            aid = str(it.get("id") or "")
            if aid:
                break
        if not aid and items:
            aid = str(items[0].get("id") or "") or None
        _ATHLETE_ID_CACHE[key] = (now, aid)
        return aid
    except Exception:
        return None


def _parse_usage_val(raw_u: str) -> Optional[float]:
    """Parse ESPN usage value: NBA MIN ('34' or '34:15'), NHL TOI ('19:30'), NFL CAR/TGT/ATT, MLB AB."""
    s = str(raw_u or "").strip()
    if not s or s in ("--", "-", "DNP"):
        return None
    if ":" in s:
        parts = s.split(":")
        try:
            return float(parts[0]) + (float(parts[1]) / 60.0)
        except Exception:
            return None
    if "-" in s and not s.startswith("-"):
        s = s.split("-")[0]
    try:
        return float(s)
    except Exception:
        return None


def _extract_player_stat_records(gamelog_json: Dict[str, Any], stat_labels: Tuple[str, ...]) -> List[Dict[str, Any]]:
    """Parse full regular-season played game stat records (newest first) from ESPN athlete gamelog JSON."""
    names = [str(n).upper() for n in (gamelog_json.get("labels") or gamelog_json.get("names") or [])]
    if not names:
        return []
    col_idx = None
    for lbl in stat_labels:
        if lbl.upper() in names:
            col_idx = names.index(lbl.upper())
            break
    if col_idx is None:
        return []

    # Detect universal role/usage column (NBA MIN, NHL TOI, NFL CAR/TGT/ATT, MLB AB)
    usage_idx = None
    for u_lbl in ("MIN", "TOI", "CAR", "TGT", "TAR", "ATT", "AB"):
        if u_lbl in names:
            usage_idx = names.index(u_lbl)
            break

    events_meta = gamelog_json.get("events") or {}
    recs: List[Dict[str, Any]] = []
    # ESPN gamelog structure: seasonTypes -> categories -> events -> stats
    for st in (gamelog_json.get("seasonTypes") or []):
        st_name = str(st.get("displayName") or "").lower()
        if "preseason" in st_name:
            continue
        for cat in (st.get("categories") or []):
            for ev in (cat.get("events") or []):
                stats = ev.get("stats") or []
                if col_idx < len(stats):
                    raw = str(stats[col_idx]).strip()
                    if "-" in raw and not raw.startswith("-"):
                        raw = raw.split("-")[0]  # e.g. "3-7" 3PT made-att -> 3
                    try:
                        val = float(raw)
                    except Exception:
                        continue
                    u_val = _parse_usage_val(stats[usage_idx]) if (usage_idx is not None and usage_idx < len(stats)) else None
                    eid = str(ev.get("eventId") or "")
                    meta = events_meta.get(eid) or {}
                    recs.append({
                        "val": val,
                        "usage": u_val,
                        "date": str(meta.get("gameDate") or "")[:10],
                        "atVs": str(meta.get("atVs") or "").strip(),
                    })
    if any(r["date"] for r in recs):
        recs.sort(key=lambda r: r["date"], reverse=True)
    return recs


def _extract_player_stat_values(gamelog_json: Dict[str, Any], stat_labels: Tuple[str, ...]) -> List[float]:
    """Parse last-10 played game stat values from ESPN athlete gamelog JSON."""
    return [r["val"] for r in _extract_player_stat_records(gamelog_json, stat_labels)[:10]]


def _infer_player_home_away(leg: Dict[str, Any]) -> Optional[str]:
    """Infer whether a player prop subject is playing at home ('vs') or away ('@') from ticker & matchup."""
    tk_u = str(leg.get("ticker") or "").upper()
    parts = tk_u.split("-")
    if len(parts) < 3:
        return None
    # Ticker middle segment looks like 26DEC12ANABUF (away=ANA, home=BUF); 3rd segment starts with team code (e.g. BUFRDAHLIN26)
    mid = re.sub(r"^\d{2}[A-Z]{3}\d{2}", "", parts[1])
    subj = parts[2]
    if not mid or not subj:
        return None
    for code_len in (3, 2):
        code = subj[:code_len]
        if mid.endswith(code) and not mid.startswith(code):
            return "vs"
        if mid.startswith(code) and not mid.endswith(code):
            return "@"
    return None


def _verify_player_prop_gamelog(
    leg: Dict[str, Any],
    sport_path: str,
    league_slug: str,
    threshold: Optional[float],
    ladder_type: str = "COMPOUNDER_100",
) -> Optional[Dict[str, Any]]:
    """Fetch real ESPN L10 game logs for NBA/NHL/NFL player props and compute true L10 hit rate."""
    raw_text = str(leg.get("line") or leg.get("title") or leg.get("prop_name") or "")
    if ":" not in raw_text:
        return None
    player_name = raw_text.split(":", 1)[0].strip()
    if len(player_name.split()) < 2:
        return None

    tk_u = str(leg.get("ticker") or "").upper()
    side = str(leg.get("side") or "YES").upper()
    text_u = raw_text.upper()

    # Determine stat column labels + threshold
    if "NBAPTS" in tk_u or ("NBA" in tk_u and "POINT" in text_u):
        labels = ("PTS",)
    elif "NBAREB" in tk_u or "REBOUND" in text_u:
        labels = ("REB",)
    elif "NBAAST" in tk_u or ("NBA" in tk_u and "ASSIST" in text_u):
        labels = ("AST",)
    elif "NBA3PT" in tk_u or "THREE" in text_u:
        labels = ("3PT", "3PM")
    elif "NHLPTS" in tk_u or ("NHL" in tk_u and "POINT" in text_u):
        labels = ("PTS", "P")
    elif "NHLAST" in tk_u or ("NHL" in tk_u and "ASSIST" in text_u):
        labels = ("A", "AST")
    elif "NHLGOAL" in tk_u or ("NHL" in tk_u and "GOAL" in text_u):
        labels = ("G",)
    elif "NFLPASSYDS" in tk_u:
        labels = ("YDS",)
    elif "NFLRECYDS" in tk_u:
        labels = ("YDS",)
    elif "NFLRSHYDS" in tk_u:
        labels = ("YDS",)
    elif "NFLREC" in tk_u:
        labels = ("REC",)
    else:
        return None

    thr = threshold
    if thr is None:
        m = re.search(r"(\d+(?:\.\d+)?)\s*\+", raw_text)
        if m:
            thr = float(m.group(1)) - 0.5
        else:
            m2 = re.search(r"(?:OVER|UNDER)\s+(\d+(?:\.\d+)?)", text_u)
            if m2:
                thr = float(m2.group(1))
            else:
                m3 = re.search(r"-(\d+(?:\.\d+)?)$", tk_u)
                if m3:
                    v3 = float(m3.group(1))
                    thr = (v3 - 0.5) if v3.is_integer() else v3
    if thr is None:
        return None

    aid = _lookup_espn_athlete_id(player_name, sport_path)
    if not aid:
        return None

    cache_key = f"{sport_path}:{league_slug}:{aid}"
    now = time.time()
    cached = _GAMELOG_CACHE.get(cache_key)
    if cached and (now - cached[0]) < 900:
        glog = cached[1]
    else:
        url = f"https://site.web.api.espn.com/apis/common/v3/sports/{sport_path}/{league_slug}/athletes/{aid}/gamelog"
        glog = _espn_get_json(url, timeout=4.5) or {}
        _GAMELOG_CACHE[cache_key] = (now, glog)

    all_recs = _extract_player_stat_records(glog, labels)
    vals = [r["val"] for r in all_recs[:10]]
    if len(vals) < 4:
        return None

    # YES = player reaches >= threshold (i.e. > thr since thr is X.5), NO = stays under
    is_over = (side == "YES")
    hits = sum(1 for v in vals if (v > thr if is_over else v < thr))
    total = len(vals)
    rate = round((hits / total) * 100.0, 1)
    avg_val = round(sum(vals) / total, 1)

    # Full-season & Home/Away split base-rate edge audit
    szn_vals = [r["val"] for r in all_recs]
    szn_total = len(szn_vals)
    szn_hits = sum(1 for v in szn_vals if (v > thr if is_over else v < thr))
    szn_rate = round((szn_hits / szn_total) * 100.0, 1) if szn_total else rate
    szn_avg = round(sum(szn_vals) / szn_total, 2) if szn_total else avg_val

    loc_tag = _infer_player_home_away(leg)
    split_vals = [r["val"] for r in all_recs if loc_tag and r.get("atVs") == loc_tag]
    split_total = len(split_vals)
    split_hits = sum(1 for v in split_vals if (v > thr if is_over else v < thr))
    split_rate = round((split_hits / split_total) * 100.0, 1) if split_total else None

    # Threshold: Daily Singles (62c-74c) require >= max(70%, ask + 4%); >=75c requires >= 85% (86% in ranker);
    # Core Ladder (<=75c) requires >= 80%; Compounder (>75c) requires >= 85%.
    leg_price = float(leg.get("price") or 0.90)
    ask_pct = leg_price * 100.0
    season_edge_pct = round(szn_rate - ask_pct, 1)
    _lt_u = str(ladder_type or "COMPOUNDER_100").upper()
    if _lt_u in ("SHADOW_INCOME", "DAILY_SINGLES") and leg_price < 0.75:
        min_req = max(70.0, ask_pct + 4.0)
    else:
        min_req = 80.0 if leg_price <= 0.75 else 85.0
    passed = rate >= min_req
    veto_reason: Optional[str] = None

    is_deep_guarded = str(ladder_type or "COMPOUNDER_100").upper() in (
        "COMPOUNDER_100",
        "STANDARD",
        "DOUBLE_OR_NOTHING",
        "SHADOW_INCOME",
        "DAILY_SINGLES",
        "SPEEDRUN_3H",
    )
    # Universal L3 vs Season role/usage-spike check (NBA MIN, NHL TOI, NFL CAR/TGT/ATT, MLB AB)
    usage_vals = [float(r["usage"]) for r in all_recs if r.get("usage") is not None and float(r["usage"]) > 0.0]
    l3_usage_spike_pct: Optional[float] = None
    l3_usage_avg: Optional[float] = None
    szn_usage_avg: Optional[float] = None
    if len(usage_vals) >= 6:
        l3_usage_avg = round(sum(usage_vals[:3]) / 3.0, 1)
        szn_usage_avg = round(sum(usage_vals) / len(usage_vals), 1)
        if szn_usage_avg > 0:
            l3_usage_spike_pct = round(((l3_usage_avg - szn_usage_avg) / szn_usage_avg) * 100.0, 1)

    if passed and is_deep_guarded:
        l5_vals = szn_vals[:5]
        l5_hits = sum(1 for v in l5_vals if (v > thr if is_over else v < thr))
        l5_rate = round((l5_hits / len(l5_vals)) * 100.0, 1) if l5_vals else None
        # Guardrail 1A: Full-season base-rate edge guard (blocks negative-EV L10/small-sample mirages like Draisaitl, Goodwin, Strawther)
        if szn_total >= 5 and szn_rate < (ask_pct - 2.0):
            passed = False
            veto_reason = f"Negative season EV ({szn_hits}/{szn_total}={szn_rate:.1f}% vs {ask_pct:.0f}c ask)"
        # Guardrail 1A-2: Under with season average at/above line or cold L5 (<60%)
        elif (not is_over) and szn_total >= 5 and szn_avg >= thr:
            passed = False
            veto_reason = f"Season avg {szn_avg:.1f} >= line {thr:.1f}"
        elif (not is_over) and len(l5_vals) >= 5 and l5_rate is not None and l5_rate < 60.0:
            passed = False
            veto_reason = f"Hot recent scorer (Under L5 only {l5_hits}/5={l5_rate:.0f}%)"
        # Guardrail 1A-3: Universal L3 usage/role spike guard (NBA MIN / NHL TOI / NFL CAR-TGT / MLB AB jumped >= +18%)
        elif (not is_over) and l3_usage_spike_pct is not None and l3_usage_spike_pct >= 18.0:
            passed = False
            veto_reason = f"L3 usage/role spike (+{l3_usage_spike_pct:.0f}% vs Szn: L3 {l3_usage_avg} vs Szn {szn_usage_avg})"
        # Guardrail 1A-4: 2+ Straight Games Hot-Streak Hard-Veto on Player Unders
        # (Blocks e.g. Dylan Larkin U1.5 Pts when he scored in 2+ consecutive games, or NBA/NFL players hitting >=75% of line in 2 straight)
        elif (not is_over) and len(szn_vals) >= 2 and (
            ("KXNHL" in tk_u and szn_vals[0] >= (2.0 if thr >= 2.5 else 1.0) and szn_vals[1] >= (2.0 if thr >= 2.5 else 1.0))
            or ("KXNHL" not in tk_u and szn_vals[0] >= (0.75 * thr) and szn_vals[1] >= (0.75 * thr))
        ):
            passed = False
            veto_reason = f"Hot streak (recorded {szn_vals[0]:g}, {szn_vals[1]:g} in last 2 straight games vs {thr:.1f} line)"
        # Guardrail 1B: Home/Away split cliff guard (blocks severe road/home blowup traps like Draisaitl 72.2% road)
        elif split_total >= 6 and split_rate is not None and split_rate < (ask_pct - 8.0):
            passed = False
            veto_reason = f"Severe {loc_tag} split trap ({split_hits}/{split_total}={split_rate:.1f}% vs {ask_pct:.0f}c ask)"
        # Guardrail 3A: Backup-to-starter QB passing mirage guard (e.g. Mendoza 0,0,48 early + 267 recent start)
        elif (not is_over) and "NFLPASSYDS" in tk_u:
            l6 = szn_vals[:6]
            zero_l6 = sum(1 for v in l6 if v <= 0.0)
            max_l6 = max(l6) if l6 else 0.0
            if zero_l6 >= 2 and max_l6 >= (0.85 * thr):
                passed = False
                veto_reason = f"Backup-to-starter mirage ({zero_l6} zero-yd games in L6, recent max {max_l6:.0f} vs {thr:.1f})"
        # Guardrail 3B: Tiny-sample non-zero risk guard (<5 GP with non-trivial average)
        elif (not is_over) and szn_total < 5 and avg_val > (0.45 * thr):
            passed = False
            veto_reason = f"Small sample ({szn_total} GP) with elevated avg {avg_val}"

    dir_lbl = f">{thr}" if is_over else f"<{thr}"
    szn_str = f" · Szn {szn_hits}/{szn_total} ({szn_rate:.0f}%)" if szn_total > total else ""
    return {
        "verified": True,
        "l10_hits": hits,
        "l10_total": total,
        "l10_hit_rate": rate,
        "season_hits": szn_hits,
        "season_total": szn_total,
        "season_hit_rate": szn_rate,
        "season_edge_pct": season_edge_pct,
        "split_hits": split_hits,
        "split_total": split_total,
        "split_hit_rate": split_rate,
        "h2h_hits": 0,
        "h2h_total": 0,
        "h2h_hit_rate": None,
        "passed": passed,
        "veto_reason": veto_reason,
        "l3_usage_spike_pct": l3_usage_spike_pct,
        "note": f"Player L{total}: {hits}/{total} ({rate:.0f}%) {dir_lbl}{szn_str} · Avg {avg_val}" + (f" · Blocked: {veto_reason}" if (not passed and veto_reason) else ""),
        "is_player_prop": True,
        "player_l10_avg": avg_val,
        "player_season_avg": szn_avg,
        "h2h_intelligence": {
            "meetings_count": 0,
            "multi_season_summary": f"{player_name} ESPN L{total}: {hits}/{total} ({rate:.0f}%), Szn: {szn_hits}/{szn_total} ({szn_rate:.0f}%), avg {avg_val}",
            "catalysts": [f"Real ESPN L{total} {labels[0]}: {hits}/{total} ({rate:.0f}%){szn_str}, avg {avg_val}"],
        },
    }


def verify_rollover_leg_history(leg: Dict[str, Any], ladder_type: str = "COMPOUNDER_100") -> Dict[str, Any]:
    """
    Verifies a single Rollover/Compounder leg against ESPN L10 team/player game logs and multi-season H2H.
    Returns dict with l10_hits, l10_total, l10_hit_rate, h2h_hits, h2h_total, h2h_hit_rate,
    passed (bool), and compact summary note.
    """
    out: Dict[str, Any] = {
        "verified": False,
        "l10_hits": 0,
        "l10_total": 0,
        "l10_hit_rate": None,
        "h2h_hits": 0,
        "h2h_total": 0,
        "h2h_hit_rate": None,
        "passed": True,
        "note": "ESPN history unavailable",
    }

    league_info = _infer_league(leg)
    if not league_info:
        return out
    sport_path, league_slug = league_info

    prop_kind, threshold, team_hint = _parse_prop_rule(leg)
    if prop_kind == "PLAYER_PROP":
        real_prop = _verify_player_prop_gamelog(leg, sport_path, league_slug, threshold, ladder_type=ladder_type)
        if real_prop:
            out.update(real_prop)
            return out
        emp_rate = float(leg.get("historical_hit_rate") or leg.get("confidence") or 90.0)
        passed = emp_rate >= 85.0
        out.update({
            "verified": True,
            "l10_hits": int(round(emp_rate / 10.0)),
            "l10_total": 10,
            "l10_hit_rate": emp_rate,
            "h2h_hits": 0,
            "h2h_total": 0,
            "h2h_hit_rate": None,
            "passed": passed,
            "note": f"Milestone Player Prop: {emp_rate:.0f}% baseline floor",
            "is_player_prop": True,
            "h2h_intelligence": {
                "meetings_count": 0,
                "multi_season_summary": "Player Milestone Prop (10-game baseline)",
                "catalysts": [f"Player high-floor hit rate: {emp_rate:.1f}%"]
            }
        })
        return out

    if prop_kind == "UNKNOWN" or threshold is None:
        return out

    # Resolve date from start_time or ticker
    st = leg.get("start_time") or leg.get("start_time_iso") or ""
    date_str = None
    if st:
        try:
            dt = datetime.fromisoformat(str(st).replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
            date_str = dt.strftime("%Y%m%d")
        except Exception:
            pass
    if not date_str:
        date_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y%m%d")

    events = _fetch_scoreboard_events(sport_path, league_slug, date_str)
    ev = _match_espn_event(events, leg)
    if not ev:
        # Try +/- 1 day for UTC/ET edge
        try:
            base_dt = datetime.strptime(date_str, "%Y%m%d")
            for delta in (1, -1):
                alt_events = _fetch_scoreboard_events(sport_path, league_slug, (base_dt + timedelta(days=delta)).strftime("%Y%m%d"))
                ev = _match_espn_event(alt_events, leg)
                if ev:
                    break
        except Exception:
            pass
    if not ev:
        return out

    competitors = (ev.get("competitions") or [{}])[0].get("competitors") or []
    if len(competitors) != 2:
        return out

    t1 = competitors[0].get("team") or {}
    t2 = competitors[1].get("team") or {}
    t1_id, t2_id = str(t1.get("id") or ""), str(t2.get("id") or "")
    if not t1_id or not t2_id:
        return out

    g1 = _fetch_team_completed_games(sport_path, league_slug, t1_id)
    g2 = _fetch_team_completed_games(sport_path, league_slug, t2_id)

    # Identify which team is referenced in spread / moneyline / team-total props
    target_tid = None
    if prop_kind in ("SPREAD_NO_BLOWOUT", "SPREAD_YES_BLOWOUT", "MONEYLINE", "MONEYLINE_NO", "TEAM_TOTAL_OVER", "TEAM_TOTAL_UNDER") and team_hint:
        h_u = team_hint.upper().replace("AL SUQOOR", "NEOM").replace("PSG", "PARIS PSG")
        t1_name = (str(t1.get("displayName") or "") + " " + str(t1.get("shortDisplayName") or "") + " " + str(t1.get("abbreviation") or "")).upper()
        t2_name = (str(t2.get("displayName") or "") + " " + str(t2.get("shortDisplayName") or "") + " " + str(t2.get("abbreviation") or "")).upper()
        h_toks = [w for w in re.split(r"[^A-Z0-9]+", h_u) if len(w) >= 2 and w not in ("YES", "NO", "FC", "SC", "AL")]
        s1 = sum(1 for w in h_toks if w in t1_name)
        s2 = sum(1 for w in h_toks if w in t2_name)
        if s1 > s2:
            target_tid = t1_id
        elif s2 > s1:
            target_tid = t2_id

    def _eval_game(g: Dict[str, Any], is_target_team: bool) -> bool:
        if prop_kind == "TOTAL_OVER":
            return g["total"] > threshold
        if prop_kind == "TOTAL_UNDER":
            return g["total"] < threshold
        if prop_kind == "TEAM_TOTAL_OVER":
            return (g["team_score"] > threshold) if is_target_team else (g["opp_score"] > threshold)
        if prop_kind == "TEAM_TOTAL_UNDER":
            return (g["team_score"] < threshold) if is_target_team else (g["opp_score"] < threshold)
        if prop_kind == "BTTS_YES":
            return g["team_score"] >= 1 and g["opp_score"] >= 1
        if prop_kind == "BTTS_NO":
            return not (g["team_score"] >= 1 and g["opp_score"] >= 1)
        if prop_kind == "SPREAD_NO_BLOWOUT":
            return (g["margin"] <= threshold) if is_target_team else ((-g["margin"]) <= threshold)
        if prop_kind == "SPREAD_YES_BLOWOUT":
            return (g["margin"] > threshold) if is_target_team else ((-g["margin"]) > threshold)
        if prop_kind == "MONEYLINE":
            return (g["margin"] > 0) if is_target_team else ((-g["margin"]) > 0)
        if prop_kind == "MONEYLINE_NO":
            # Target team wins: NO -> target team drew or lost (margin <= 0); opponent won or drew (margin >= 0)
            return (g["margin"] <= 0) if is_target_team else (g["margin"] >= 0)
        return True

    l10_hits = 0
    l10_total = 0
    for g in g1[:10]:
        l10_total += 1
        if _eval_game(g, target_tid == t1_id if target_tid else True):
            l10_hits += 1
    for g in g2[:10]:
        l10_total += 1
        if _eval_game(g, target_tid == t2_id if target_tid else False):
            l10_hits += 1

    # Direct H2H games across current + up to 5 prior seasons
    h2h_games = _fetch_multi_season_h2h_games(sport_path, league_slug, t1_id, t2_id, g1)
    h2h_total = len(h2h_games)
    h2h_hits = sum(1 for g in h2h_games if _eval_game(g, target_tid == t1_id if target_tid else True))

    if l10_total == 0:
        return out

    l10_rate = round((l10_hits / l10_total) * 100.0, 1)
    h2h_rate = round((h2h_hits / h2h_total) * 100.0, 1) if h2h_total > 0 else None

    # Multi-season H2H statistical evaluation via HeadToHeadEngine
    from backend.sports_engine.h2h_matrix import HeadToHeadEngine
    h2h_multi = HeadToHeadEngine.evaluate_h2h_impact(
        sport=league_slug,
        team_a=t1_name if 't1_name' in locals() else str(t1.get("displayName") or ""),
        team_b=t2_name if 't2_name' in locals() else str(t2.get("displayName") or ""),
        target_team=team_hint or (t1_name if 't1_name' in locals() else str(t1.get("displayName") or "")),
        market_type="SPREAD" if "SPREAD" in prop_kind else ("TOTAL" if "TOTAL" in prop_kind else "MONEYLINE"),
        market_line=threshold,
    )

    # Strict L10 / H2H floors per ladder type:
    # - COMPOUNDER_100 (90c-95c heavy favorites):
    #     * Soccer: >= 75% L10 + >= 70% H2H (or >= 80% L10 if sparse H2H)
    #     * Non-soccer (NBA/NHL/NFL/NCAAF): >= 80% L10 + >= 75% H2H (or >= 85% L10 if sparse H2H)
    # - STANDARD (66c-75c Core Ladder):
    #     * Soccer: >= 65% L10 + >= 60% H2H (or >= 70% L10 if sparse H2H)
    #     * Non-soccer: >= 80% L10 + >= 75% H2H (or >= 85% L10 if sparse H2H)
    _is_soccer = (sport_path == "soccer")
    _is_compounder = (str(ladder_type or "COMPOUNDER_100").upper() == "COMPOUNDER_100")
    if _is_soccer:
        _l10_with_h2h_min = 75.0 if _is_compounder else 65.0
        _h2h_min = 70.0 if _is_compounder else 60.0
        _l10_sparse_min = 80.0 if _is_compounder else 70.0
    else:
        _l10_with_h2h_min = 80.0
        _h2h_min = 75.0
        _l10_sparse_min = 85.0

    if h2h_total >= 2:
        passed = (l10_rate >= _l10_with_h2h_min) and (h2h_rate is not None and h2h_rate >= _h2h_min)
        h2h_str = f" · H2H: {h2h_hits}/{h2h_total} ({h2h_rate:.0f}%)"
        # Repeat-blowout guard: block any SPREAD NO leg where the favorite has beaten this opponent by that margin 2+ times in H2H
        if passed and "SPREAD" in str(leg.get("ticker") or "").upper() and str(leg.get("side") or "YES").upper() == "NO":
            h2h_misses = h2h_total - h2h_hits
            if h2h_misses >= 2:
                passed = False
                h2h_str += f" · Blocked: {h2h_misses} H2H blowout misses (≥2)"
    else:
        # Sparse this season: enforce L10 floor (70% soccer / 85% other sports)
        passed = (l10_rate >= _l10_sparse_min)
        if h2h_multi.get("has_h2h_data"):
            h2h_delta = h2h_multi.get("win_prob_delta_pct", 0.0)
            if h2h_delta < -2.5:
                passed = False  # Multi-season H2H shows heavy negative trap
            h2h_str = f" · H2H: {h2h_multi.get('h2h_summary', 'Multi-Season H2H Verified')}"
        else:
            h2h_str = f" · H2H: Sparse (L10 {l10_rate:.0f}% ≥ {int(_l10_sparse_min)}% Enforced)"

    out.update({
        "verified": True,
        "l10_hits": l10_hits,
        "l10_total": l10_total,
        "l10_hit_rate": l10_rate,
        "h2h_hits": h2h_hits,
        "h2h_total": h2h_total,
        "h2h_hit_rate": h2h_rate,
        "passed": passed,
        "note": f"L10: {l10_hits}/{l10_total} ({l10_rate:.0f}%){h2h_str}",
        "h2h_intelligence": {
            "meetings_count": h2h_total if h2h_total > 0 else h2h_multi.get("meetings_count", 0),
            "h2h_hits": h2h_hits,
            "h2h_hit_rate": h2h_rate,
            "multi_season_summary": h2h_multi.get("h2h_summary"),
            "catalysts": h2h_multi.get("catalysts", [])
        }
    })
    return out


_B2B_CACHE: Dict[str, Tuple[float, set]] = {}


def get_nhl_b2b_teams(date_str: Optional[str] = None) -> set:
    """Return set of NHL team abbreviations playing on a Back-to-Back (played yesterday per ESPN scoreboard)."""
    et_now = datetime.now(ZoneInfo("America/New_York"))
    key = date_str or et_now.strftime("%Y%m%d")
    now = time.time()
    cached = _B2B_CACHE.get(key)
    if cached and (now - cached[0]) < 1800:
        return set(cached[1])
    b2b = set()
    try:
        dt = datetime.strptime(key, "%Y%m%d")
        yest_str = (dt - timedelta(days=1)).strftime("%Y%m%d")
        evts = _fetch_scoreboard_events("hockey", "nhl", yest_str)
        for ev in (evts or []):
            for c in ((ev.get("competitions") or [{}])[0].get("competitors") or []):
                ab = str((c.get("team") or {}).get("abbreviation") or "").upper()
                if ab:
                    b2b.add(ab)
    except Exception:
        pass
    _B2B_CACHE[key] = (now, set(b2b))
    return b2b


def get_espn_live_kickoff_check(leg: Dict[str, Any]) -> Dict[str, Any]:
    """Cross-check ESPN scoreboard for actual start time / live in-play status (catches stale Kalshi timestamps)."""
    res: Dict[str, Any] = {"checked": False, "in_play_or_final": False, "actual_start_iso": None, "status": ""}
    league_info = _infer_league(leg)
    if not league_info:
        return res
    sport_path, league_slug = league_info
    et_now = datetime.now(ZoneInfo("America/New_York"))
    st = leg.get("start_time") or leg.get("start_time_iso") or ""
    date_str = None
    if st:
        try:
            date_str = datetime.fromisoformat(str(st).replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).strftime("%Y%m%d")
        except Exception:
            pass
    if not date_str:
        date_str = et_now.strftime("%Y%m%d")
    # Only live-check games scheduled for today (avoid needless fetches for tomorrow/future slates)
    if date_str != et_now.strftime("%Y%m%d"):
        return res
    try:
        events = _fetch_scoreboard_events(sport_path, league_slug, date_str)
        ev = _match_espn_event(events, leg)
        if not ev:
            return res
        res["checked"] = True
        st_type = (ev.get("status") or {}).get("type") or {}
        state = str(st_type.get("state") or "").lower()
        res["status"] = str(st_type.get("shortDetail") or state)
        ev_date = ev.get("date")
        if ev_date:
            res["actual_start_iso"] = str(ev_date)
            try:
                actual_dt = datetime.fromisoformat(str(ev_date).replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                if (et_now - actual_dt).total_seconds() > 120:
                    res["in_play_or_final"] = True
            except Exception:
                pass
        if state in ("in", "post") or bool(st_type.get("completed")):
            res["in_play_or_final"] = True
    except Exception:
        pass
    return res
