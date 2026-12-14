"""Authoritative prediction bridge & strict alignment matcher for Shadow Income.

Ensures every candidate fed into ShadowIncomeRanker is backed by a real
prediction from ShadowAi Sports (http://127.0.0.1:8057) — either its game-level
slate endpoints (/api/nba/slate, /api/hockey/slate, etc.) or its bot-bridge
predictions (/api/bot-bridge/predictions) — never unpredicted Kalshi markets or
opposing sides.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

_SLATE_LOCK = threading.Lock()
_SLATE_CACHE_TS: float = 0.0
_SLATE_CACHE_DATA: Optional[Dict[str, Any]] = None
_SLATE_CACHE_TTL: float = 90.0

SHADOW_AI_BASE_URL = "http://127.0.0.1:8057"

SLATE_ENDPOINTS: Tuple[Tuple[str, str], ...] = (
    ("NBA", "/api/nba/slate"),
    ("NHL", "/api/hockey/slate"),
    ("NFL", "/api/nfl/games"),
    ("NCAAF", "/api/ncaaf/slate"),
    ("SOC", "/api/soccer/slate"),
    ("TEN", "/api/tennis/slate"),
    ("UFC", "/api/ufc/slate"),
    ("MLB", "/api/mlb/slate"),
)

# Common Kalshi ticker / title abbreviations -> canonical tokens for matching
_TEAM_ALIAS_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ("WAS", "WSH", "WASHINGTON", "WIZARDS", "COMMANDERS", "CAPITALS"),
    ("IND", "INDIANA", "PACERS", "HOOSIERS"),
    ("NYK", "NY", "NEWYORK", "NEWYORKK", "KNICKS"),
    ("NYR", "NEWYORKR", "RANGERS"),
    ("NYI", "NEWYORKI", "ISLANDERS"),
    ("NYG", "GIANTS"),
    ("NYJ", "JETS"),
    ("BOS", "BOSTON", "CELTICS", "BRUINS", "REDSOX"),
    ("TOR", "TORONTO", "RAPTORS", "MAPLELEAFS"),
    ("CLE", "CLEVELAND", "CAVALIERS", "CAVS", "BROWNS", "GUARDIANS"),
    ("BKN", "BRK", "BROOKLYN", "NETS"),
    ("NOP", "NO", "NEWORLEANS", "PELICANS", "SAINTS"),
    ("GSW", "GS", "GOLDENSTATE", "WARRIORS"),
    ("HOU", "HOUSTON", "ROCKETS", "TEXANS"),
    ("SAS", "SA", "SANANTONIO", "SPURS"),
    ("CHI", "CHICAGO", "BULLS", "BLACKHAWKS", "BEARS", "CUBS", "WHITESOX"),
    ("DEN", "DENVER", "NUGGETS", "BRONCOS"),
    ("MEM", "MEMPHIS", "GRIZZLIES"),
    ("LAL", "LOSANGELESL", "LAKERS"),
    ("LAC", "LOSANGELESC", "CLIPPERS"),
    ("MIL", "MILWAUKEE", "BUCKS"),
    ("ORL", "ORLANDO", "MAGIC"),
    ("UTA", "UTAH", "JAZZ", "MAMMOTH"),
    ("OKC", "OKLAHOMACITY", "THUNDER"),
    ("POR", "PORTLAND", "TRAILBLAZERS", "BLAZERS"),
    ("TBL", "TB", "TAMPABAY", "LIGHTNING", "BUCCANEERS", "RAYS"),
    ("BUF", "BUFFALO", "SABRES", "BILLS"),
    ("CGY", "CALGARY", "FLAMES"),
    ("VGK", "VEGAS", "GOLDENKNIGHTS"),
    ("PIT", "PITTSBURGH", "PENGUINS", "STEELERS"),
    ("SJS", "SJ", "SANJOSE", "SHARKS"),
    ("NSH", "NASHVILLE", "PREDATORS", "TITANS"),
    ("ANA", "ANAHEIM", "DUCKS"),
    ("PHI", "PHILADELPHIA", "76ERS", "SIXERS", "FLYERS", "EAGLES"),
    ("EDM", "EDMONTON", "OILERS"),
    ("DAL", "DALLAS", "MAVERICKS", "MAVS", "STARS", "COWBOYS"),
    ("PHX", "PHO", "PHOENIX", "SUNS"),
    ("DET", "DETROIT", "PISTONS", "REDWINGS", "LIONS"),
    ("ATL", "ATLANTA", "HAWKS", "FALCONS"),
    ("MIA", "MIAMI", "HEAT", "DOLPHINS"),
    ("MIN", "MINNESOTA", "TIMBERWOLVES", "WOLVES", "WILD", "VIKINGS"),
    ("SAC", "SACRAMENTO", "KINGS"),
    ("CHA", "CHARLOTTE", "HORNETS"),
)

_ALIAS_GROUP_MAP: Dict[str, int] = {}
for _idx, _grp in enumerate(_TEAM_ALIAS_GROUPS):
    for _tok in _grp:
        _ALIAS_GROUP_MAP[_tok] = _idx


def _norm_token(val: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(val or "").upper())


def _extract_prob(raw: Any) -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if 0.0 < v <= 1.0:
        v *= 100.0
    return round(v, 1)


def _extract_team_info(team_val: Any) -> Tuple[str, str]:
    if isinstance(team_val, dict):
        return str(team_val.get("name") or "").strip(), str(
            team_val.get("abbr") or team_val.get("abbreviation") or ""
        ).strip()
    return str(team_val or "").strip(), ""


def _team_matches_side(
    candidate_text: str,
    ticker_suffix: str,
    team_name: str,
    team_abbr: str = "",
) -> bool:
    """Checks if a Kalshi side label/ticker suffix identifies `team_name`/`team_abbr`."""
    tn_norm = _norm_token(team_name)
    ta_norm = _norm_token(team_abbr)
    suf_norm = _norm_token(ticker_suffix)
    cand_norm = _norm_token(candidate_text)

    # Check exact alias group match on suffix first (e.g. IND <-> Indiana Pacers)
    if suf_norm:
        if ta_norm and suf_norm == ta_norm:
            return True
        suf_grp = _ALIAS_GROUP_MAP.get(suf_norm)
        if suf_grp is not None:
            tn_grp = _ALIAS_GROUP_MAP.get(tn_norm)
            ta_grp = _ALIAS_GROUP_MAP.get(ta_norm)
            word_grps = {
                _ALIAS_GROUP_MAP.get(_norm_token(w))
                for w in str(team_name).split()
            } - {None}
            city_grp = _ALIAS_GROUP_MAP.get(_norm_token("".join(str(team_name).split()[:-1])))
            if suf_grp == tn_grp or suf_grp == ta_grp or suf_grp == city_grp or suf_grp in word_grps:
                return True

    if not cand_norm:
        return False
    if tn_norm and (cand_norm == tn_norm or cand_norm in tn_norm or tn_norm in cand_norm):
        return True
    if ta_norm and cand_norm == ta_norm:
        return True

    cand_grp = _ALIAS_GROUP_MAP.get(cand_norm)
    cand_word_grps = {
        _ALIAS_GROUP_MAP.get(_norm_token(w))
        for w in re.split(r"[\s:/-]+", str(candidate_text or ""))
        if _norm_token(w)
    } - {None}
    if cand_grp is not None:
        cand_word_grps.add(cand_grp)

    team_word_grps = {
        _ALIAS_GROUP_MAP.get(_norm_token(w))
        for w in str(team_name).split()
        if _norm_token(w)
    } - {None}
    if ta_norm and ta_norm in _ALIAS_GROUP_MAP:
        team_word_grps.add(_ALIAS_GROUP_MAP[ta_norm])
    if tn_norm and tn_norm in _ALIAS_GROUP_MAP:
        team_word_grps.add(_ALIAS_GROUP_MAP[tn_norm])
    city_norm = _norm_token("".join(str(team_name).split()[:-1]))
    if city_norm in _ALIAS_GROUP_MAP:
        team_word_grps.add(_ALIAS_GROUP_MAP[city_norm])

    if cand_word_grps & team_word_grps:
        return True

    # Significant word overlap (at least 4 chars) for NCAAF / Tennis / Soccer
    c_words = {w for w in re.findall(r"[a-z0-9]+", str(candidate_text or "").lower()) if len(w) >= 4}
    t_words = {w for w in re.findall(r"[a-z0-9]+", str(team_name or "").lower()) if len(w) >= 4}
    return bool(c_words and t_words and (c_words & t_words))


def parse_spread_pick(spread_pick: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Normalizes 8057 `spread_pick` into `{team, signed_line, prob, raw_pick}`."""
    if not isinstance(spread_pick, dict):
        return None
    raw_pick = str(spread_pick.get("pick") or "").strip()
    prob = _extract_prob(spread_pick.get("prob"))
    if not raw_pick or prob <= 0.0:
        return None

    m = re.match(r"^(.*?)\s*([+\-]\d+(?:\.\d+)?)\s*$", raw_pick)
    if not m:
        return None
    team_part = m.group(1).strip()
    signed_line = float(m.group(2))
    return {
        "team": team_part,
        "signed_line": signed_line,
        "prob": prob,
        "raw_pick": raw_pick,
    }


def parse_totals_pick(totals_pick: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Normalizes 8057 `totals_pick` into `{direction, line, prob, raw_pick}`."""
    if not isinstance(totals_pick, dict):
        return None
    raw_pick = str(totals_pick.get("pick") or "").strip()
    prob = _extract_prob(totals_pick.get("prob"))
    if not raw_pick or prob <= 0.0:
        return None

    m = re.search(r"\b(Over|Under)\s+(\d+(?:\.\d+)?)\b", raw_pick, flags=re.IGNORECASE)
    if not m:
        return None
    return {
        "direction": m.group(1).upper(),
        "line": float(m.group(2)),
        "prob": prob,
        "raw_pick": raw_pick,
    }


def _parse_start_dt(game: Dict[str, Any]) -> Optional[datetime]:
    et_tz = ZoneInfo("America/New_York")
    for key in ("start_time_utc", "start_iso", "commence_time", "game_datetime", "start_time"):
        val = game.get(key)
        if not val or val in ("TBD", "Final"):
            continue
        s = str(val).strip()
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=et_tz)
            return dt.astimezone(et_tz)
        except Exception:
            pass
    return None


def _extract_game_intel(game: Dict[str, Any]) -> Dict[str, Any]:
    """Extract compact injury, consensus, betting-split, goalie, xG, and guard intel from an 8057 slate game."""
    intel: Dict[str, Any] = {}

    pi = game.get("pregame_intel") or game.get("pregameIntel")
    if isinstance(pi, dict):
        if pi.get("risk_level"):
            intel["injury_risk"] = pi["risk_level"]
        if pi.get("key_inactives"):
            intel["key_inactives"] = list(pi["key_inactives"])[:6]
        if pi.get("summary"):
            intel["injury_summary"] = str(pi["summary"])[:220]
        if pi.get("home_injury_tax") is not None:
            intel["home_injury_tax"] = pi["home_injury_tax"]
        if pi.get("away_injury_tax") is not None:
            intel["away_injury_tax"] = pi["away_injury_tax"]
        if pi.get("home_is_backup") is not None:
            intel["home_is_backup"] = bool(pi["home_is_backup"])
        if pi.get("away_is_backup") is not None:
            intel["away_is_backup"] = bool(pi["away_is_backup"])
        if pi.get("status_code"):
            intel["status_code"] = str(pi["status_code"])
        if pi.get("home_goalie"):
            intel["home_goalie"] = str(pi["home_goalie"])
        if pi.get("away_goalie"):
            intel["away_goalie"] = str(pi["away_goalie"])

    # Extract goalies directly from home/away team if present
    ht = game.get("home_team")
    if isinstance(ht, dict):
        if ht.get("starter_goalie"):
            intel.setdefault("home_goalie", str(ht["starter_goalie"]))
        if ht.get("goalie_gsax") is not None:
            intel["home_goalie_gsax"] = ht["goalie_gsax"]
    at = game.get("away_team")
    if isinstance(at, dict):
        if at.get("starter_goalie"):
            intel.setdefault("away_goalie", str(at["starter_goalie"]))
        if at.get("goalie_gsax") is not None:
            intel["away_goalie_gsax"] = at["goalie_gsax"]

    # Extract xG / projected totals
    xg = game.get("xG")
    if isinstance(xg, dict):
        if xg.get("projected_total") is not None:
            intel["projected_xg_total"] = float(xg["projected_total"])
        if xg.get("projected_score"):
            intel["projected_score"] = str(xg["projected_score"])
    elif isinstance(game.get("projected_score"), dict):
        ps = game["projected_score"]
        if ps.get("total") is not None:
            intel["projected_xg_total"] = float(ps["total"])
    if "projected_xg_total" not in intel:
        tp = game.get("total_prediction") or game.get("goals_prediction")
        if isinstance(tp, dict) and tp.get("projected") is not None:
            try:
                intel["projected_xg_total"] = float(tp["projected"])
            except (ValueError, TypeError):
                pass

    msd = game.get("multi_source_decision")
    if isinstance(msd, dict):
        if msd.get("consensus_badge"):
            intel["consensus"] = msd["consensus_badge"]
        if msd.get("ensemble_pick"):
            intel["ensemble_pick"] = msd["ensemble_pick"]
        if msd.get("ensemble_prob") is not None:
            intel["ensemble_prob"] = msd["ensemble_prob"]
    elif game.get("consensus_badge") or game.get("editorial_consensus"):
        intel["consensus"] = game.get("consensus_badge") or game.get("editorial_consensus")

    ti = game.get("tactical_intel")
    if isinstance(ti, dict):
        factors = ti.get("tactical_factors")
        if isinstance(factors, list) and factors:
            intel["tactical_factors"] = factors[:4]
        key_abs = ti.get("key_absences")
        if isinstance(key_abs, list) and key_abs:
            intel["key_absences"] = key_abs[:6]
        splits = ti.get("betting_splits")
        if isinstance(splits, dict):
            ml_splits = splits.get("moneyline_splits")
            if isinstance(ml_splits, dict) and ml_splits:
                intel["sharp_splits"] = ml_splits
            sp_splits = splits.get("spread_splits")
            if isinstance(sp_splits, dict) and sp_splits:
                intel["spread_splits"] = sp_splits
            tot_splits = splits.get("total_splits")
            if isinstance(tot_splits, dict) and tot_splits:
                intel["total_splits"] = tot_splits
            if splits.get("sharp_signal"):
                intel["sharp_signal"] = splits["sharp_signal"]
            if splits.get("sharp_side"):
                intel["sharp_side"] = splits["sharp_side"]
            if splits.get("home_abbr"):
                intel["home_abbr"] = str(splits["home_abbr"]).upper()
            if splits.get("away_abbr"):
                intel["away_abbr"] = str(splits["away_abbr"]).upper()

    tot_pick = game.get("totals_pick")
    if isinstance(tot_pick, dict) and tot_pick.get("pick"):
        intel["model_totals_pick"] = {
            "pick": tot_pick.get("pick"),
            "side": tot_pick.get("side"),
            "line": tot_pick.get("line"),
            "prob": tot_pick.get("prob"),
            "conf": tot_pick.get("conf"),
        }

    guard = game.get("guard")
    if isinstance(guard, dict) and guard.get("reasons"):
        intel["guard_reasons"] = list(guard["reasons"])[:4]

    return intel


def _extract_bridge_intel(p: Dict[str, Any]) -> Dict[str, Any]:
    """Extract compact prop/sharp/edge intel from an 8057 /api/bot-bridge/predictions item."""
    intel: Dict[str, Any] = {}
    for src_k, dst_k in (
        ("dual_aligned", "dual_aligned"),
        ("sharp_aligned", "sharp_aligned"),
        ("expected_value", "expected_value"),
        ("kelly_pct", "kelly_pct"),
        ("projected_mean", "projected_mean"),
        ("base_avg", "base_avg"),
        ("veto_action", "veto_action"),
        ("veto_reason", "veto_reason"),
    ):
        if p.get(src_k) is not None and p.get(src_k) != "":
            intel[dst_k] = p[src_k]
    return intel


def normalize_slate_game(sport: str, game: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extracts structured ML / Spread / Total predictions from an 8057 slate game."""
    if not isinstance(game, dict):
        return None
    if game.get("is_final") or str(game.get("status") or "").strip().lower() == "final":
        return None

    home_name, home_abbr = _extract_team_info(game.get("home_team") or game.get("player_a"))
    away_name, away_abbr = _extract_team_info(game.get("away_team") or game.get("player_b"))
    if not home_name and not away_name:
        return None

    ml_raw = game.get("ml_pick") or game.get("ml_prediction")
    ml_pick = None
    if isinstance(ml_raw, dict):
        ml_team = str(ml_raw.get("team") or ml_raw.get("pick") or "").strip()
        ml_prob = _extract_prob(ml_raw.get("prob") or ml_raw.get("win_prob"))
        if ml_team and ml_prob > 0.0:
            ml_pick = {"team": ml_team, "prob": ml_prob}
    if not ml_pick:
        hwp = _extract_prob(game.get("home_win_prob") or (game.get("ml_prediction") or {}).get("home_win_prob"))
        awp = _extract_prob(game.get("away_win_prob") or (game.get("ml_prediction") or {}).get("away_win_prob"))
        if hwp > awp and hwp > 50.0 and home_name:
            ml_pick = {"team": home_name, "prob": hwp}
        elif awp > hwp and awp > 50.0 and away_name:
            ml_pick = {"team": away_name, "prob": awp}

    spread_pick = parse_spread_pick(game.get("spread_pick") or game.get("spread_prediction"))
    totals_pick = parse_totals_pick(
        game.get("totals_pick")
        or game.get("total_prediction")
        or game.get("goals_prediction")
    )
    intel = _extract_game_intel(game)
    if not (ml_pick or spread_pick or totals_pick or intel):
        return None

    matchup = f"{away_name} vs {home_name}".strip(" vs")
    return {
        "sport": sport.upper(),
        "home_name": home_name,
        "home_abbr": home_abbr,
        "away_name": away_name,
        "away_abbr": away_abbr,
        "matchup": matchup,
        "start_dt": _parse_start_dt(game),
        "kalshi_event_tickers": [
            str(t).strip().upper()
            for t in (game.get("kalshi_event_tickers") or game.get("kalshi_tickers") or [])
            if t
        ],
        "ml_pick": ml_pick,
        "spread_pick": spread_pick,
        "totals_pick": totals_pick,
        "intel": intel,
    }


def build_slate_index(games_by_sport: List[Tuple[str, List[Dict[str, Any]]]]) -> Dict[str, Any]:
    """Indexes normalized 8057 slate games by Kalshi event_ticker and sport."""
    by_event_ticker: Dict[str, Dict[str, Any]] = {}
    by_sport: Dict[str, List[Dict[str, Any]]] = {}

    for sport, games in games_by_sport:
        sp = sport.upper()
        for g in games or []:
            norm = normalize_slate_game(sp, g)
            if not norm:
                continue
            by_sport.setdefault(sp, []).append(norm)
            for ket in norm["kalshi_event_tickers"]:
                by_event_ticker[ket] = norm

    return {
        "by_event_ticker": by_event_ticker,
        "by_sport": by_sport,
    }


_SHADOW_HTTP_CLIENT = None
_SHADOW_HTTP_CLIENT_LOCK = threading.Lock()


def _get_shadow_http_client():
    global _SHADOW_HTTP_CLIENT
    if _SHADOW_HTTP_CLIENT is None:
        with _SHADOW_HTTP_CLIENT_LOCK:
            if _SHADOW_HTTP_CLIENT is None:
                import httpx
                from backend.sports_bridge.apex_bridge import get_internal_worker_headers
                _SHADOW_HTTP_CLIENT = httpx.Client(
                    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
                    headers=get_internal_worker_headers(),
                )
    return _SHADOW_HTTP_CLIENT


def fetch_shadow_ai_slate_predictions(
    base_url: str = SHADOW_AI_BASE_URL,
    force_refresh: bool = False,
    http_timeout: float = 4.0,
) -> Dict[str, Any]:
    """Fetches game-level ML/Spread/Totals predictions from ShadowAi Sports (8057)."""
    global _SLATE_CACHE_TS, _SLATE_CACHE_DATA
    now = time.time()
    with _SLATE_LOCK:
        if not force_refresh and _SLATE_CACHE_DATA is not None and (now - _SLATE_CACHE_TS) < _SLATE_CACHE_TTL:
            return _SLATE_CACHE_DATA

    import concurrent.futures

    client = _get_shadow_http_client()

    def _fetch_one(args: Tuple[str, str]) -> Tuple[str, List[Dict[str, Any]]]:
        sport, ep = args
        try:
            r = client.get(f"{base_url}{ep}", timeout=http_timeout)
            if r.status_code == 200:
                payload = r.json()
                games = (
                    payload.get("games")
                    or payload.get("matches")
                    or payload.get("slate")
                    or payload.get("events")
                    or (payload if isinstance(payload, list) else [])
                )
                if isinstance(games, dict):
                    games = games.get("games") or games.get("matches") or []
                if isinstance(games, list):
                    return (sport, games)
        except Exception as exc:
            logger.debug(f"[ShadowIncomePredictions] Slate fetch failed for {ep}: {exc}")
        return (sport, [])

    results: List[Tuple[str, List[Dict[str, Any]]]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SLATE_ENDPOINTS)) as ex:
        for item in ex.map(_fetch_one, SLATE_ENDPOINTS):
            results.append(item)

    idx = build_slate_index(results)
    if idx["by_event_ticker"] or idx["by_sport"]:
        with _SLATE_LOCK:
            _SLATE_CACHE_DATA = idx
            _SLATE_CACHE_TS = time.time()
        return idx

    with _SLATE_LOCK:
        if _SLATE_CACHE_DATA is not None:
            return _SLATE_CACHE_DATA
    return idx


def build_bridge_ticker_index(picks: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Indexes non-vetoed /api/bot-bridge/predictions items by Kalshi market ticker."""
    by_ticker: Dict[str, Dict[str, Any]] = {}
    for p in picks or []:
        if not isinstance(p, dict) or p.get("vetoed"):
            continue
        meta = p.get("metadata") or {}
        tk = (
            p.get("ticker")
            or p.get("kalshi_market_ticker")
            or p.get("market_ticker")
            or meta.get("kalshi_ticker")
            or meta.get("ticker")
        )
        if not tk:
            continue
        tk_u = str(tk).strip().upper()
        prob = _extract_prob(p.get("confidence_pct") or p.get("probability") or meta.get("prob"))
        if prob <= 0.0:
            continue
        existing = by_ticker.get(tk_u)
        if not existing or prob > existing["prob"]:
            by_ticker[tk_u] = {
                "ticker": tk_u,
                "sport": str(p.get("sport") or meta.get("league") or "SPORTS").upper(),
                "market_type": str(p.get("market_type") or meta.get("type") or "Player Prop"),
                "predicted_team": str(p.get("predicted_team") or meta.get("name") or "").strip(),
                "matchup": str(meta.get("matchup") or p.get("matchup") or "").strip(),
                "prob": prob,
                "edge_pct": float(p.get("edge_pct") or meta.get("edge") or 0.0),
                "intel": _extract_bridge_intel(p),
                "raw": p,
            }
    return by_ticker


def _sport_from_series(series_ticker: str) -> str:
    st = str(series_ticker or "").upper()
    if "NBA" in st:
        return "NBA"
    if "NHL" in st:
        return "NHL"
    if "NCAAF" in st or "CFB" in st:
        return "NCAAF"
    if "NFL" in st:
        return "NFL"
    if "MLB" in st or "BASEBALL" in st:
        return "MLB"
    if "ATP" in st or "WTA" in st or "TEN" in st:
        return "TEN"
    if "UFC" in st or "MMA" in st:
        return "UFC"
    if "NCAAB" in st or "CBB" in st:
        return "NCAAB"
    if any(k in st for k in (
        "EPL", "UCL", "UEL", "UECL", "MLS", "LALIGA", "BUNDES", "SERIEA", "LIGUE1",
        "SOC", "UEFANL", "LIGAMX", "EREDIVISIE", "BRASILEIRO", "ARGPREM", "SCOTTISHPREM",
        "SAUDIPL", "EFLCHAMPIONSHIP", "CONMEBOLLIB", "DIMAYOR", "WC", "SOCCER"
    )):
        return "SOC"
    return "SPORTS"


def _find_slate_game_for_market(
    event_ticker: str,
    series_ticker: str,
    title: str,
    yes_sub: str,
    slate_index: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    et_u = str(event_ticker or "").strip().upper()
    by_ev = slate_index.get("by_event_ticker") or {}
    if et_u in by_ev:
        return by_ev[et_u]

    sport = _sport_from_series(series_ticker)
    candidates = (slate_index.get("by_sport") or {}).get(sport) or []
    if not candidates:
        return None

    # Fallback: check event date-team code suffix e.g. 26NOV11WASIND -> WAS & IND
    suffix_part = et_u.split("-", 1)[1] if "-" in et_u else ""
    code_tail = re.sub(r"^\d{2}[A-Z]{3}\d{2}(?:\d{4})?", "", suffix_part)
    hint_text = f"{yes_sub} {title}".strip()

    for g in candidates:
        h_name, h_abbr = g.get("home_name", ""), g.get("home_abbr", "")
        a_name, a_abbr = g.get("away_name", ""), g.get("away_abbr", "")
        if code_tail and len(code_tail) >= 4:
            for split_i in range(2, len(code_tail) - 1):
                c1, c2 = code_tail[:split_i], code_tail[split_i:]
                if (
                    (_team_matches_side("", c1, a_name, a_abbr) and _team_matches_side("", c2, h_name, h_abbr))
                    or (_team_matches_side("", c1, h_name, h_abbr) and _team_matches_side("", c2, a_name, a_abbr))
                ):
                    return g
        if _team_matches_side(hint_text, "", h_name, h_abbr) or _team_matches_side(hint_text, "", a_name, a_abbr):
            # Only return by single-team text if both or unique suffix agrees
            if " vs " in title.lower() or "@" in title:
                if _team_matches_side(title, "", h_name, h_abbr) and _team_matches_side(title, "", a_name, a_abbr):
                    return g
    return None


def _resolve_start_dt(exp_time: Any, slate_dt: Optional[datetime]) -> Tuple[datetime, datetime, str, str]:
    et_tz = ZoneInfo("America/New_York")
    now_et = datetime.now(et_tz)
    s_dt = slate_dt
    if s_dt is None and exp_time:
        try:
            s_dt = datetime.fromisoformat(str(exp_time).replace("Z", "+00:00")).astimezone(et_tz)
        except Exception:
            s_dt = None
    if s_dt is None:
        s_dt = now_et + timedelta(hours=2)
    e_dt = s_dt + timedelta(minutes=165)
    return s_dt, e_dt, s_dt.strftime("%I:%M %p ET").lstrip("0"), e_dt.strftime("%I:%M %p ET").lstrip("0")


def match_kalshi_market_to_shadow_ai(
    row: Tuple[Any, ...],
    slate_index: Dict[str, Any],
    bridge_index: Dict[str, Dict[str, Any]],
    min_price: float = 0.50,
    max_price: float = 0.75,
    min_confidence: float = 60.0,
) -> Optional[Dict[str, Any]]:
    """Matches a single Kalshi market row against ShadowAi Sports (8057) predictions.

    Returns a candidate dict ONLY when the market side strictly aligns with an
    authoritative 8057 prediction and uses 8057's real model probability.
    """
    t_tick, s_tick, e_tick, m_title, y_sub, n_sub, y_ask, n_ask, exp_time, vol = row[:10]
    t_u = str(t_tick or "").strip().upper()
    s_u = str(s_tick or "").strip().upper()
    e_u = str(e_tick or "").strip().upper()
    sport = _sport_from_series(s_u)
    if sport == "SPORTS" and t_u.startswith("KX") and len(t_u) >= 5:
        sport = t_u[2:5]

    y_price = float(y_ask) if y_ask is not None else 0.0
    n_price = float(n_ask) if n_ask is not None else 0.0

    # 1. Exact market ticker match from /api/bot-bridge/predictions (Player Props & other direct picks)
    bb_pred = bridge_index.get(t_u)
    if bb_pred is not None:
        prob = float(bb_pred["prob"])
        if prob < min_confidence or not (min_price <= y_price <= max_price):
            return None
        team_label = bb_pred["predicted_team"] or str(y_sub or m_title or t_tick)
        matchup = bb_pred["matchup"] or str(m_title or e_tick)
        s_dt, e_dt, s_str, e_str = _resolve_start_dt(exp_time, None)
        return {
            "ticker": t_tick,
            "event_ticker": e_tick,
            "sport": bb_pred["sport"] or sport,
            "league": bb_pred["sport"] or sport,
            "matchup": matchup,
            "team": team_label,
            "line": team_label,
            "prop_type": bb_pred["market_type"] or s_tick,
            "side": "YES",
            "price": y_price,
            "confidence": prob,
            "historical_hit_rate": prob,
            "start_dt": s_dt,
            "est_end_dt": e_dt,
            "start_time": s_str,
            "est_end_time": e_str,
            "volume": float(vol or 0.0),
            "ai_source": "ShadowAi Sports",
            "edge_pct": float(bb_pred.get("edge_pct") or 0.0),
            "shadow_ai_intel": bb_pred.get("intel") or {},
        }

    # 2. Game-level prediction match from 8057 slate endpoints
    game_pred = _find_slate_game_for_market(e_u, s_u, str(m_title or ""), str(y_sub or ""), slate_index)
    if not game_pred:
        return None

    s_dt, e_dt, s_str, e_str = _resolve_start_dt(exp_time, game_pred.get("start_dt"))
    matchup = game_pred.get("matchup") or str(m_title or e_tick)
    h_name, h_abbr = game_pred.get("home_name", ""), game_pred.get("home_abbr", "")
    a_name, a_abbr = game_pred.get("away_name", ""), game_pred.get("away_abbr", "")
    mkt_suffix = t_u.rsplit("-", 1)[-1] if "-" in t_u else ""

    # Reject period/quarter/half/team-total derivatives from matching full-game slate picks
    _is_derivative_series = bool(
        re.search(r"(?:1Q|2Q|3Q|4Q|1H|2H|1P|2P|3P|TEAM|CORNER|RACE|WINMARGIN)", s_u)
    )
    if _is_derivative_series:
        return None

    # 2a. Moneyline (KX*GAME / KX*MATCH / KX*FIGHT): ONLY YES side of 8057's ml_pick
    if s_u.endswith(("GAME", "MATCH", "FIGHT")):
        ml = game_pred.get("ml_pick")
        if not ml or ml["prob"] < min_confidence or not (min_price <= y_price <= max_price):
            return None
        pred_team = ml["team"]
        if _team_matches_side(pred_team, "", h_name, h_abbr):
            pred_name, pred_abbr = h_name, h_abbr
        elif _team_matches_side(pred_team, "", a_name, a_abbr):
            pred_name, pred_abbr = a_name, a_abbr
        else:
            pred_name, pred_abbr = pred_team, ""

        # Reject opposing team (e.g. Washington when Indiana is predicted winner) or Tie/Draw unless predicted
        side_label = str(y_sub or m_title or "")
        if not _team_matches_side(side_label, mkt_suffix, pred_name, pred_abbr):
            return None

        return {
            "ticker": t_tick,
            "event_ticker": e_tick,
            "sport": game_pred["sport"],
            "league": game_pred["sport"],
            "matchup": matchup,
            "team": pred_name,
            "line": "Moneyline",
            "prop_type": "Moneyline",
            "side": "YES",
            "price": y_price,
            "confidence": float(ml["prob"]),
            "historical_hit_rate": float(ml["prob"]),
            "start_dt": s_dt,
            "est_end_dt": e_dt,
            "start_time": s_str,
            "est_end_time": e_str,
            "volume": float(vol or 0.0),
            "ai_source": "ShadowAi Sports",
            "shadow_ai_intel": game_pred.get("intel") or {},
        }

    # 2b. Spread (KX*SPREAD): strictly aligned team & line threshold
    if "SPREAD" in s_u:
        sp = game_pred.get("spread_pick")
        if not sp or sp["prob"] < min_confidence:
            return None
        text_src = str(y_sub or m_title or "")
        sp_m = re.match(r"^(.*?)\s+wins\s+by\s+over\s+(\d+(?:\.\d+)?)\b", text_src, flags=re.IGNORECASE)
        if not sp_m:
            return None
        mkt_team = sp_m.group(1).strip()
        mkt_margin = float(sp_m.group(2))

        sp_team = sp["team"]
        signed_line = float(sp["signed_line"])

        # Resolve picked team vs opponent from matched game
        if _team_matches_side(sp_team, "", h_name, h_abbr):
            pick_name, pick_abbr = h_name, h_abbr
        elif _team_matches_side(sp_team, "", a_name, a_abbr):
            pick_name, pick_abbr = a_name, a_abbr
        else:
            pick_name, pick_abbr = sp_team, ""

        if signed_line < 0:
            # 8057 picked favorite `-L`: only YES on favorite winning by `> X` where `X <= L`
            req_margin = abs(signed_line)
            if not _team_matches_side(mkt_team, mkt_suffix, pick_name, pick_abbr):
                return None
            if mkt_margin > req_margin or not (min_price <= y_price <= max_price):
                return None
            from backend.engine.market_matcher import recompute_alt_line_prob
            alt_sp_prob = recompute_alt_line_prob(float(sp["prob"]), req_margin, mkt_margin, True, sport=game_pred["sport"])
            return {
                "ticker": t_tick,
                "event_ticker": e_tick,
                "sport": game_pred["sport"],
                "league": game_pred["sport"],
                "matchup": matchup,
                "team": f"{pick_name} -{mkt_margin:g}",
                "line": f"-{mkt_margin:g}",
                "prop_type": "Spread",
                "side": "YES",
                "price": y_price,
                "confidence": float(alt_sp_prob),
                "historical_hit_rate": float(alt_sp_prob),
                "start_dt": s_dt,
                "est_end_dt": e_dt,
                "start_time": s_str,
                "est_end_time": e_str,
                "volume": float(vol or 0.0),
                "ai_source": "ShadowAi Sports",
                "shadow_ai_intel": game_pred.get("intel") or {},
            }
        else:
            # 8057 picked underdog `+L`: aligns with NO on opponent winning by `> X` where `X >= L`
            opp_name = a_name if pick_name == h_name else h_name
            opp_abbr = a_abbr if pick_name == h_name else h_abbr
            if not opp_name or not _team_matches_side(mkt_team, "", opp_name, opp_abbr):
                return None
            if mkt_margin < signed_line or not (min_price <= n_price <= max_price):
                return None
            from backend.engine.market_matcher import recompute_alt_line_prob
            alt_sp_prob = recompute_alt_line_prob(float(sp["prob"]), abs(signed_line), mkt_margin, False, sport=game_pred["sport"])
            return {
                "ticker": t_tick,
                "event_ticker": e_tick,
                "sport": game_pred["sport"],
                "league": game_pred["sport"],
                "matchup": matchup,
                "team": f"{pick_name} +{mkt_margin:g}",
                "line": f"+{mkt_margin:g}",
                "prop_type": "Spread",
                "side": "NO",
                "price": n_price,
                "confidence": float(alt_sp_prob),
                "historical_hit_rate": float(alt_sp_prob),
                "start_dt": s_dt,
                "est_end_dt": e_dt,
                "start_time": s_str,
                "est_end_time": e_str,
                "volume": float(vol or 0.0),
                "ai_source": "ShadowAi Sports",
                "shadow_ai_intel": game_pred.get("intel") or {},
            }

    # 2c. Totals (KX*TOTAL): strictly aligned Over/Under & line threshold
    if s_u.endswith("TOTAL"):
        tot = game_pred.get("totals_pick")
        if not tot or tot["prob"] < min_confidence:
            return None
        text_src = str(y_sub or m_title or "")
        tm = re.search(r"\bOver\s+(\d+(?:\.\d+)?)\b", text_src, flags=re.IGNORECASE)
        if not tm:
            return None
        mkt_total = float(tm.group(1))
        if tot["direction"] == "OVER":
            # User Directive: Ban NHL Total Over 4.5+ goals
            if s_u == "KXNHLTOTAL" and mkt_total >= 4.5:
                return None
            if mkt_total > tot["line"] or not (min_price <= y_price <= max_price):
                return None
            from backend.engine.market_matcher import recompute_alt_line_prob
            alt_prob = recompute_alt_line_prob(float(tot["prob"]), float(tot["line"]), mkt_total, True, sport=game_pred["sport"])
            return {
                "ticker": t_tick,
                "event_ticker": e_tick,
                "sport": game_pred["sport"],
                "league": game_pred["sport"],
                "matchup": matchup,
                "team": f"Over {mkt_total:g} points",
                "line": f"Over {mkt_total:g}",
                "prop_type": "Total",
                "side": "YES",
                "price": y_price,
                "confidence": float(alt_prob),
                "historical_hit_rate": float(alt_prob),
                "start_dt": s_dt,
                "est_end_dt": e_dt,
                "start_time": s_str,
                "est_end_time": e_str,
                "volume": float(vol or 0.0),
                "ai_source": "ShadowAi Sports",
                "shadow_ai_intel": game_pred.get("intel") or {},
            }
        else:
            if mkt_total < tot["line"] or not (min_price <= n_price <= max_price):
                return None
            from backend.engine.market_matcher import recompute_alt_line_prob
            alt_prob = recompute_alt_line_prob(float(tot["prob"]), float(tot["line"]), mkt_total, False, sport=game_pred["sport"])
            return {
                "ticker": t_tick,
                "event_ticker": e_tick,
                "sport": game_pred["sport"],
                "league": game_pred["sport"],
                "matchup": matchup,
                "team": f"Under {mkt_total:g} points",
                "line": f"Under {mkt_total:g}",
                "prop_type": "Total",
                "side": "NO",
                "price": n_price,
                "confidence": float(alt_prob),
                "historical_hit_rate": float(alt_prob),
                "start_dt": s_dt,
                "est_end_dt": e_dt,
                "start_time": s_str,
                "est_end_time": e_str,
                "volume": float(vol or 0.0),
                "ai_source": "ShadowAi Sports",
                "shadow_ai_intel": game_pred.get("intel") or {},
            }

    return None


def enrich_candidates_with_shadow_ai_intel(
    candidates: List[Dict[str, Any]],
    base_url: str = SHADOW_AI_BASE_URL,
) -> List[Dict[str, Any]]:
    """Attach cached 8057 ShadowAi Sports intel (injuries, consensus, sharp splits, guard) to candidates."""
    if not candidates:
        return candidates

    try:
        slate_index = fetch_shadow_ai_slate_predictions(base_url=base_url)
    except Exception:
        slate_index = {"by_event_ticker": {}, "by_sport": {}}

    bridge_index: Dict[str, Dict[str, Any]] = {}
    try:
        from backend.sports_bridge.apex_bridge import get_sports_predictions
        bridge_picks = get_sports_predictions() or []
        bridge_index = build_bridge_ticker_index(bridge_picks)
    except Exception:
        bridge_index = {}

    for cand in candidates:
        if not isinstance(cand, dict) or cand.get("shadow_ai_intel"):
            continue
        t_u = str(cand.get("ticker") or "").strip().upper()
        e_u = str(cand.get("event_ticker") or "").strip().upper()
        s_u = str(cand.get("sport") or cand.get("league") or "").strip().upper()
        matchup_str = str(cand.get("matchup") or cand.get("title") or "")
        pick_str = str(cand.get("team") or cand.get("pick_name") or cand.get("line") or "")

        merged_intel: Dict[str, Any] = {}
        bb = bridge_index.get(t_u)
        if isinstance(bb, dict):
            if bb.get("intel"):
                merged_intel.update(bb["intel"])
            if not cand.get("edge_pct") and bb.get("edge_pct"):
                cand["edge_pct"] = bb["edge_pct"]

        game_pred = _find_slate_game_for_market(e_u, s_u, matchup_str, pick_str, slate_index)
        if isinstance(game_pred, dict) and game_pred.get("intel"):
            for k, v in game_pred["intel"].items():
                merged_intel.setdefault(k, v)

        if merged_intel:
            cand["shadow_ai_intel"] = merged_intel

    return candidates


def collect_shadow_ai_db_candidates(
    cursor: Any,
    seen_tickers: set,
    canonical_key_fn: Callable[[Dict[str, Any]], str],
    date_codes: Optional[List[str]] = None,
    min_price: float = 0.50,
    max_price: float = 0.75,
    min_confidence: float = 60.0,
) -> List[Dict[str, Any]]:
    """Queries kalshi_markets_cache.db and returns ONLY ShadowAi Sports-backed candidates."""
    et_now = datetime.now(ZoneInfo("America/New_York"))
    if not date_codes:
        today_code = et_now.strftime("%y%b%d").upper()
        tomorrow_code = (et_now + timedelta(days=1)).strftime("%y%b%d").upper()
        date_codes = [today_code, tomorrow_code]

    like_clauses = " OR ".join("ticker LIKE ?" for _ in date_codes)
    params: List[Any] = [f"%{dc}%" for dc in date_codes]
    params.extend([min_price, max_price, min_price, max_price])

    cursor.execute(
        f"""
        SELECT ticker, series_ticker, event_ticker, title, yes_sub_title, no_sub_title,
               yes_ask, no_ask, expected_expiration_time, volume
        FROM kalshi_markets
        WHERE ({like_clauses})
          AND status = 'active'
          AND (
              (yes_ask >= ? AND yes_ask <= ?) OR
              (no_ask >= ? AND no_ask <= ?)
          )
        ORDER BY volume DESC, yes_ask DESC
        """,
        tuple(params),
    )
    rows = cursor.fetchall()

    slate_index = fetch_shadow_ai_slate_predictions()
    bridge_picks: List[Dict[str, Any]] = []
    try:
        from backend.sports_bridge.apex_bridge import get_sports_predictions
        bridge_picks = get_sports_predictions() or []
    except Exception as exc:
        logger.debug(f"[ShadowIncomePredictions] bridge load skipped: {exc}")
    bridge_index = build_bridge_ticker_index(bridge_picks)

    candidates: List[Dict[str, Any]] = []
    for r in rows:
        t_tick = r[0]
        if t_tick in seen_tickers:
            continue
        cand = match_kalshi_market_to_shadow_ai(
            r,
            slate_index=slate_index,
            bridge_index=bridge_index,
            min_price=min_price,
            max_price=max_price,
            min_confidence=min_confidence,
        )
        if not cand:
            continue
        cand["game_key"] = canonical_key_fn(cand)
        candidates.append(cand)
        seen_tickers.add(t_tick)

    return candidates


def is_raw_event_aligned_with_shadow_ai(
    ev: Dict[str, Any],
    slate_index: Optional[Dict[str, Any]] = None,
    bridge_index: Optional[Dict[str, Dict[str, Any]]] = None,
) -> bool:
    """Validates a pre-built event from fetch_sports_events_data against ShadowAi Sports."""
    if not ev:
        return False
    # Never let Market Consensus fallback (derived from Kalshi market ask) enter Shadow Income
    ai_source_lower = str(ev.get("ai_source") or "").strip().lower()
    if ai_source_lower == "market consensus":
        return False
    if not ev.get("has_ai_prediction", True):
        return False

    t_tick = str(ev.get("ticker") or ev.get("kalshi_market_ticker") or "").strip().upper()
    e_tick = str(ev.get("event_ticker") or "").strip().upper()
    # Direct bot-bridge exact ticker match (covers Player Props and direct market picks)
    if bridge_index and t_tick and t_tick in bridge_index:
        return True

    idx = slate_index if slate_index is not None else fetch_shadow_ai_slate_predictions()
    game_pred = (idx.get("by_event_ticker") or {}).get(e_tick)
    if not game_pred:
        game_pred = _find_slate_game_for_market(
            e_tick,
            str(ev.get("series_ticker") or "").upper(),
            str(ev.get("matchup") or ev.get("title") or ""),
            str(ev.get("sub_title") or ev.get("ai_pick") or ""),
            idx,
        )
    if not game_pred:
        return False

    # Reject derivative period/quarter/half markets from matching full-game slate predictions
    if re.search(r"(?:1Q|2Q|3Q|4Q|1H|2H|1P|2P|3P|TEAM|CORNER|RACE|WINMARGIN)", f"{e_tick} {t_tick}"):
        return False

    prop_type = str(ev.get("prop_type") or ev.get("market_type") or "").upper()
    pick_text = str(ev.get("ai_pick") or ev.get("predicted_team") or ev.get("team") or "").strip()
    if not pick_text:
        return False
    side_up = str(ev.get("pick_side") or ev.get("side") or "YES").strip().upper()
    h_name, h_abbr = game_pred.get("home_name", ""), game_pred.get("home_abbr", "")
    a_name, a_abbr = game_pred.get("away_name", ""), game_pred.get("away_abbr", "")

    is_explicit_non_ml = any(k in prop_type for k in ("SPREAD", "TOTAL", "PROP", "PLAYER", "OVER", "UNDER"))
    if "MONEYLINE" in prop_type or (not is_explicit_non_ml and e_tick.startswith(("KXNBAGAME", "KXNHLGAME", "KXNFLGAME", "KXNCAAFGAME"))):
        ml = game_pred.get("ml_pick")
        if not ml:
            return False
        pred_team = ml["team"]
        if _team_matches_side(pred_team, "", h_name, h_abbr):
            return _team_matches_side(pick_text, "", h_name, h_abbr)
        if _team_matches_side(pred_team, "", a_name, a_abbr):
            return _team_matches_side(pick_text, "", a_name, a_abbr)
        return _team_matches_side(pick_text, "", pred_team, "")

    if "SPREAD" in prop_type or "SPREAD" in e_tick:
        sp = game_pred.get("spread_pick")
        if not sp:
            return False
        sp_team = sp["team"]
        signed_line = float(sp["signed_line"])
        if _team_matches_side(sp_team, "", h_name, h_abbr):
            pick_name, pick_abbr = h_name, h_abbr
            opp_name, opp_abbr = a_name, a_abbr
        elif _team_matches_side(sp_team, "", a_name, a_abbr):
            pick_name, pick_abbr = a_name, a_abbr
            opp_name, opp_abbr = h_name, h_abbr
        else:
            pick_name, pick_abbr = sp_team, ""
            opp_name, opp_abbr = "", ""

        comb_sp = f"{pick_text} {ev.get('line') or ''} {ev.get('sub_title') or ''}".strip()
        m_margin = re.search(r"(?:over|wins by over)\s+(\d+(?:\.\d+)?)\b", comb_sp, flags=re.IGNORECASE)
        m_signed = re.search(r"([+\-]\d+(?:\.\d+)?)\b", comb_sp)

        if signed_line < 0:
            req_margin = abs(signed_line)
            if side_up != "YES" or not _team_matches_side(pick_text, "", pick_name, pick_abbr):
                return False
            if m_margin and float(m_margin.group(1)) > req_margin:
                return False
            if m_signed:
                val = float(m_signed.group(1))
                if val > 0 or abs(val) > req_margin:
                    return False
            return True
        else:
            # Underdog +L: aligns either with YES on underdog +X (X <= L) or NO on favorite winning by > X (X >= L)
            if side_up == "NO":
                if not opp_name or not _team_matches_side(comb_sp, "", opp_name, opp_abbr):
                    return False
                if m_margin and float(m_margin.group(1)) < signed_line:
                    return False
                return True
            if not _team_matches_side(pick_text, "", pick_name, pick_abbr):
                return False
            if m_signed and float(m_signed.group(1)) < 0:
                return False
            return True

    if "TOTAL" in prop_type or "TOTAL" in e_tick or re.search(r"\b(Over|Under)\s+\d+(?:\.\d+)?\b", pick_text, flags=re.IGNORECASE):
        tot = game_pred.get("totals_pick")
        if not tot:
            return False
        comb_tot = f"{pick_text} {ev.get('line') or ''} {ev.get('sub_title') or ''}".strip()
        comb_up = comb_tot.upper()
        if "UNDER" in comb_up and side_up != "NO":
            ev_dir = "UNDER"
        elif "UNDER" in comb_up and side_up == "NO":
            ev_dir = "OVER"
        elif "OVER" in comb_up and side_up == "NO":
            ev_dir = "UNDER"
        elif "OVER" in comb_up:
            ev_dir = "OVER"
        else:
            return False

        if ev_dir != tot["direction"]:
            return False
        m_num = re.search(r"\b(?:Over|Under)\s+(\d+(?:\.\d+)?)\b", comb_tot, flags=re.IGNORECASE)
        if m_num:
            mkt_total = float(m_num.group(1))
            if ev_dir == "OVER" and mkt_total > float(tot["line"]):
                return False
            if ev_dir == "UNDER" and mkt_total < float(tot["line"]):
                return False
        return True

    # Player props / remaining market types must come explicitly from ShadowAi Sports or bridge_index
    return ai_source_lower in ("shadowai sports", "shadowai")
