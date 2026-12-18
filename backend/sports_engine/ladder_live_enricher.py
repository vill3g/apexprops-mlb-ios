import re
import sys
import os
import math
import time
import json
import urllib.request
import unicodedata
from typing import Dict, Any, List, Optional
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.append(r"C:\Users\Vill3\Desktop\kalshi-ai-trader")
from backend.sports_engine.live_game_tracker import fetch_live_game_tracker

_SPORT_NORM_MAP = {
    "NBA": "NBA",
    "NBASPREAD": "NBA",
    "NBATOTAL": "NBA",
    "BASKETBALL": "NBA",
    "NHL": "NHL",
    "NHLSPREAD": "NHL",
    "NHLTOTAL": "NHL",
    "HOCKEY": "NHL",
    "NFL": "NFL",
    "NFLSPREAD": "NFL",
    "NFLTOTAL": "NFL",
    "FOOTBALL": "NFL",
    "NCAAF": "NCAAF",
    "NCAAFSPREAD": "NCAAF",
    "NCAAFTOTAL": "NCAAF",
    "CFB": "NCAAF",
    "NCAAB": "NCAAB",
    "CBB": "NCAAB",
    "MLB": "MLB",
    "MLBSPREAD": "MLB",
    "MLBTOTAL": "MLB",
    "BASEBALL": "MLB",
    "SOC": "SOC",
    "SOCCER": "SOC",
    "SOC_UCL": "SOC",
    "UCL": "SOC",
    "SOC_UEL": "SOC",
    "UEL": "SOC",
    "SOC_UECL": "SOC",
    "UECL": "SOC",
    "SOC_MEX": "SOC",
    "LIGAMX": "SOC",
    "SOC_BRA": "SOC",
    "BRASILEIRO": "SOC",
    "EPL": "SOC",
    "LALIGA": "SOC",
    "BUNDESLIGA": "SOC",
    "SERIEA": "SOC",
    "LIGUE1": "SOC",
    "EFLCHAMPIONSHIP": "SOC",
    "EREDIVISIE": "SOC",
    "MLS": "SOC",
    "ARGPREM": "SOC",
    "KXARGPREMDIVTOTAL": "SOC",
    "ARGENTINA": "SOC",
    "SCOTTISHPREM": "SOC",
    "KXSCOTTISHPREMTOTAL": "SOC",
    "SCOTLAND": "SOC",
    "SAUDIPL": "SOC",
    "KXSAUDIPLTOTAL": "SOC",
    "SAUDI": "SOC",
    "CONMEBOLLIB": "SOC",
    "KXCONMEBOLLIBTOTAL": "SOC",
    "LIBERTADORES": "SOC",
    "DIMAYOR": "SOC",
    "KXDIMAYORTOTAL": "SOC",
    "COLOMBIA": "SOC",
    "WC": "SOC",
    "KXWC": "SOC",
    "WORLDCUP": "SOC",
    "TEN": "TEN",
    "TENNIS": "TEN",
    "UFC": "MMA",
    "MMA": "MMA",
    "KXUFC": "MMA",
    "WNBA": "NBA",
}

_TEAM_STOP_WORDS = {
    "new", "york", "los", "angeles", "san", "bay", "city", "state",
    "united", "real", "inter", "club", "fc", "sc", "cf", "ac",
    "win", "wins", "moneyline", "yes", "no", "over", "under", "the", "and",
}


def _is_pick_home_team(pick_text: Any, home_team: Any, away_team: Any) -> bool:
    """Determines whether a pick belongs to home_team rather than away_team using non-generic token scoring."""
    home_clean = re.sub(r'[^a-z0-9\s]', ' ', str(home_team or "").lower())
    away_clean = re.sub(r'[^a-z0-9\s]', ' ', str(away_team or "").lower())
    pick_clean = re.sub(r'[^a-z0-9\s]', ' ', str(pick_text or "").lower())

    home_words = home_clean.split()
    away_words = away_clean.split()
    all_tokens = [w for w in pick_clean.split() if len(w) >= 3]
    tokens = [w for w in all_tokens if w not in _TEAM_STOP_WORDS] or all_tokens

    def _score(team_str: str, team_words: list) -> int:
        s = 0
        for w in tokens:
            if w in team_words:
                s += 2
            elif w in team_str:
                s += 1
        return s

    h_score = _score(home_clean, home_words)
    a_score = _score(away_clean, away_words)
    if h_score != a_score:
        return h_score > a_score
    return any(w in home_words or w in home_clean for w in all_tokens)


_PLAYER_BOXSCORE_CACHE: Dict[str, tuple] = {}
_PLAYER_BOXSCORE_TTL = 15.0
_ESPN_SUMMARY_PATHS = {
    "NHL": "hockey/nhl",
    "NBA": "basketball/nba",
    "NCAAB": "basketball/mens-college-basketball",
    "NFL": "football/nfl",
    "NCAAF": "football/college-football",
    "MLB": "baseball/mlb",
}


def _norm_player_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9\s]", " ", s.lower()).strip()


def _safe_int(val: Any) -> int:
    try:
        return int(float(str(val or 0).strip()))
    except Exception:
        return 0


def _fetch_event_player_boxscore(sport: str, event_id: str) -> Dict[str, Dict[str, Any]]:
    if not event_id:
        return {}
    sp = _SPORT_NORM_MAP.get(str(sport or "").upper(), str(sport or "").upper())
    espn_path = _ESPN_SUMMARY_PATHS.get(sp)
    if not espn_path:
        return {}
    cache_key = f"{sp}:{event_id}"
    now = time.time()
    cached = _PLAYER_BOXSCORE_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _PLAYER_BOXSCORE_TTL:
        return cached[1]
    players_map: Dict[str, Dict[str, Any]] = {}
    try:
        url = f"https://site.api.espn.com/apis/site/v2/sports/{espn_path}/summary?event={event_id}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for team_blk in data.get("boxscore", {}).get("players", []):
            for stat_grp in team_blk.get("statistics", []):
                grp_name = str(stat_grp.get("name") or "").strip().lower()
                labels = [str(lb).upper() for lb in stat_grp.get("labels", [])]
                for ath in stat_grp.get("athletes", []):
                    disp = str((ath.get("athlete") or {}).get("displayName") or "").strip()
                    if not disp:
                        continue
                    norm_k = _norm_player_name(disp)
                    entry = players_map.setdefault(norm_k, {"_display": disp})
                    raw_stats = ath.get("stats") or []
                    for idx, lb in enumerate(labels):
                        if idx < len(raw_stats):
                            entry[lb] = raw_stats[idx]
                            if grp_name:
                                entry[f"{grp_name}:{lb}"] = raw_stats[idx]
        _PLAYER_BOXSCORE_CACHE[cache_key] = (now, players_map)
    except Exception:
        if cached:
            return cached[1]
    return players_map


def _find_player_in_boxscore(players_map: Dict[str, Dict[str, Any]], pick_name: str) -> Optional[Dict[str, Any]]:
    if not players_map:
        return None
    raw = str(pick_name or "")
    cand = raw.split(":")[0] if ":" in raw else re.split(r'\b(?:over|under)\b|\d+\+', raw, flags=re.I)[0]
    cand_norm = _norm_player_name(cand)
    stop = {"over", "under", "points", "pts", "threes", "rebounds", "reb", "assists", "ast", "goals", "shots", "sog", "saves", "touchdown", "yards", "rec", "yds", "pass", "rush"}
    suffixes = {"jr", "sr", "ii", "iii", "iv", "v"}
    tokens = [w for w in cand_norm.split() if len(w) >= 2 and w not in stop]
    core_tokens = [w for w in tokens if w not in suffixes] or tokens
    if not core_tokens:
        return None
    for joined in (" ".join(tokens), " ".join(core_tokens)):
        if joined in players_map:
            return players_map[joined]
    # Substring match: e.g. "thomas chabot" inside "ottawa senators nashville predators thomas chabot"
    best_sub = None
    best_len = 0
    for p_key, p_stats in players_map.items():
        p_core = " ".join([w for w in p_key.split() if w not in suffixes])
        for probe in (p_key, p_core):
            if len(probe) >= 5 and re.search(r'\b' + re.escape(probe) + r'\b', cand_norm):
                if len(probe) > best_len:
                    best_len = len(probe)
                    best_sub = p_stats
    if best_sub:
        return best_sub
    for p_key, p_stats in players_map.items():
        p_words = [w for w in p_key.split() if w not in suffixes]
        if all(t in p_words for t in core_tokens):
            return p_stats
    last_tok = core_tokens[-1]
    first_init = core_tokens[0][0] if len(core_tokens) > 1 else ""
    for p_key, p_stats in players_map.items():
        p_words = [w for w in p_key.split() if w not in suffixes]
        if last_tok in p_words and (not first_init or (p_words and p_words[0].startswith(first_init))):
            return p_stats
    return None


def _build_player_prop_telemetry(pick_name: str, side_up: str, ticker_up: str, live_data: Dict[str, Any]) -> Dict[str, Any]:
    """Fetches live player boxscore stats from ESPN and formats prop progress telemetry."""
    sport = _SPORT_NORM_MAP.get(str(live_data.get("sport") or "").upper(), str(live_data.get("sport") or "").upper())
    event_id = str(live_data.get("event_id") or "")
    clock_str = str(live_data.get("clock") or "Live")
    pick_lower = str(pick_name or "").lower()
    raw_player = str(pick_name or "").split(":")[0].strip() or "Player"
    short_player = raw_player.split()[-1] if len(raw_player.split()) >= 2 else raw_player

    if not (live_data.get("is_live") or live_data.get("is_final")) or not event_id:
        return {"stat_note": f"{raw_player} • Live ({clock_str})", "clinched": False, "outcome": None, "progress": None}

    players_map = _fetch_event_player_boxscore(sport, event_id)
    p_stats = _find_player_in_boxscore(players_map, pick_name)
    if not p_stats:
        if sport in ("NFL", "NCAAF") and players_map:
            # ESPN omits 0-stat football players until their first target/carry/pass attempt
            p_stats = {"_display": raw_player}
        else:
            return {"stat_note": f"{raw_player} • Awaiting boxscore ({clock_str})", "clinched": False, "outcome": None, "progress": None}

    disp_name = str(p_stats.get("_display") or raw_player)
    name_parts = disp_name.split()
    label_name = f"{name_parts[0][0]}. {' '.join(name_parts[1:])}" if len(name_parts) >= 2 else disp_name

    # Parse line & direction (prefer explicit 'Under'/'Over' in pick text before falling back to side)
    is_under = False
    line_val: Optional[float] = None
    m_ou = re.search(r'(over|under)\s+(\d+(?:\.\d+)?)', pick_lower)
    m_plus = re.search(r'(\d+(?:\.\d+)?)\s*\+', pick_lower)
    if m_ou:
        line_val = float(m_ou.group(2))
        is_under = True if m_ou.group(1) == "under" else (side_up == "NO")
    elif m_plus:
        line_val = float(m_plus.group(1)) - 0.5
        is_under = (side_up == "NO")

    cur_val: Optional[int] = None
    unit = "Pts"
    detail = ""

    if sport == "NHL":
        g = _safe_int(p_stats.get("G"))
        a = _safe_int(p_stats.get("A"))
        pts = g + a
        sog = _safe_int(p_stats.get("SOG"))
        toi = str(p_stats.get("TOI") or "0:00")
        if "SOG" in ticker_up or "shot" in pick_lower:
            cur_val, unit = sog, "SOG"
            detail = f"{sog} SOG ({g}G, {a}A, {toi} TOI)"
        elif "GOAL" in ticker_up or "goal" in pick_lower:
            cur_val, unit = g, "G"
            detail = f"{g} G ({sog} SOG, {toi} TOI)"
        elif "AST" in ticker_up or "assist" in pick_lower:
            cur_val, unit = a, "A"
            detail = f"{a} A ({g}G, {sog} SOG, {toi} TOI)"
        else:
            cur_val, unit = pts, "Pts"
            detail = f"{pts} Pts ({g}G, {a}A, {sog} SOG, {toi} TOI)"
    elif sport in ("NBA", "NCAAB"):
        pts = _safe_int(p_stats.get("PTS"))
        reb = _safe_int(p_stats.get("REB"))
        ast = _safe_int(p_stats.get("AST"))
        min_s = str(p_stats.get("MIN") or "0")
        threes = _safe_int(str(p_stats.get("3PT") or "0-0").split("-")[0])
        if "3PT" in ticker_up or "THREE" in ticker_up or "three" in pick_lower or "3-pointer" in pick_lower:
            cur_val, unit = threes, "3PM"
            detail = f"{threes} 3PM ({pts} Pts, {min_s} MIN)"
        elif "REB" in ticker_up or "rebound" in pick_lower:
            cur_val, unit = reb, "Reb"
            detail = f"{reb} Reb ({pts} Pts, {ast} Ast, {min_s} MIN)"
        elif "AST" in ticker_up or "assist" in pick_lower:
            cur_val, unit = ast, "Ast"
            detail = f"{ast} Ast ({pts} Pts, {reb} Reb, {min_s} MIN)"
        elif "PRA" in ticker_up:
            cur_val, unit = pts + reb + ast, "PRA"
            detail = f"{cur_val} PRA ({pts}P/{reb}R/{ast}A, {min_s} MIN)"
        else:
            cur_val, unit = pts, "Pts"
            detail = f"{pts} Pts ({reb}R, {ast}A, {threes} 3PM, {min_s} MIN)"
    elif sport in ("NFL", "NCAAF"):
        rec = _safe_int(p_stats.get("receiving:REC"))
        rec_yds = _safe_int(p_stats.get("receiving:YDS"))
        rec_td = _safe_int(p_stats.get("receiving:TD"))
        tgts = _safe_int(p_stats.get("receiving:TGTS"))
        rush_car = _safe_int(p_stats.get("rushing:CAR"))
        rush_yds = _safe_int(p_stats.get("rushing:YDS"))
        rush_td = _safe_int(p_stats.get("rushing:TD"))
        pass_yds = _safe_int(p_stats.get("passing:YDS"))
        pass_td = _safe_int(p_stats.get("passing:TD"))
        pass_int = _safe_int(p_stats.get("passing:INT"))
        pass_catt = str(p_stats.get("passing:C/ATT") or "0/0")
        pass_comp = _safe_int(pass_catt.split("/")[0]) if "/" in pass_catt else 0
        any_td = rec_td + rush_td

        if "RECYDS" in ticker_up or "receiving yard" in pick_lower or "rec yds" in pick_lower:
            cur_val, unit = rec_yds, "Rec Yds"
            detail = f"{rec_yds} Rec Yds ({rec} Rec, {tgts} Tgt)"
        elif ("NFLREC" in ticker_up or "NCAAF" in ticker_up and "REC" in ticker_up) or "reception" in pick_lower or re.search(r'\brec\b', pick_lower):
            cur_val, unit = rec, "Rec"
            detail = f"{rec} Rec ({rec_yds} Yds, {tgts} Tgt)"
        elif "PASSYDS" in ticker_up or "passing yard" in pick_lower or "pass yds" in pick_lower:
            cur_val, unit = pass_yds, "Pass Yds"
            detail = f"{pass_yds} Pass Yds ({pass_catt}, {pass_td} TD)"
        elif "PASSTD" in ticker_up or "passing td" in pick_lower or "passing touchdown" in pick_lower:
            cur_val, unit = pass_td, "Pass TD"
            detail = f"{pass_td} Pass TD ({pass_catt}, {pass_yds} Yds)"
        elif "PASSCOMP" in ticker_up or "COMP" in ticker_up or "completion" in pick_lower:
            cur_val, unit = pass_comp, "Comp"
            detail = f"{pass_comp} Comp ({pass_catt}, {pass_yds} Yds)"
        elif "PASSINT" in ticker_up or "interception" in pick_lower:
            cur_val, unit = pass_int, "INT"
            detail = f"{pass_int} INT ({pass_catt}, {pass_yds} Yds)"
        elif "RSHYDS" in ticker_up or "RUSHYDS" in ticker_up or "rushing yard" in pick_lower or "rush yds" in pick_lower:
            cur_val, unit = rush_yds, "Rush Yds"
            detail = f"{rush_yds} Rush Yds ({rush_car} Car, {rush_td} TD)"
        elif "RSHATT" in ticker_up or "RUSHATT" in ticker_up or "carries" in pick_lower or "rushing attempt" in pick_lower:
            cur_val, unit = rush_car, "Car"
            detail = f"{rush_car} Car ({rush_yds} Yds, {rush_td} TD)"
        elif "ANYTD" in ticker_up or "2TD" in ticker_up or "TD" in ticker_up or "touchdown" in pick_lower:
            cur_val, unit = any_td, "TD"
            detail = f"{any_td} TD ({rec} Rec/{rec_yds}Y, {rush_car} Car/{rush_yds}Y)"
        else:
            # Generic fallback: receiving yards if player has targets/rec, else rushing, else passing
            if rec or tgts or rec_yds:
                cur_val, unit = rec_yds, "Rec Yds"
                detail = f"{rec_yds} Rec Yds ({rec} Rec, {tgts} Tgt)"
            elif rush_car or rush_yds:
                cur_val, unit = rush_yds, "Rush Yds"
                detail = f"{rush_yds} Rush Yds ({rush_car} Car)"
            elif pass_yds or pass_comp:
                cur_val, unit = pass_yds, "Pass Yds"
                detail = f"{pass_yds} Pass Yds ({pass_catt})"

    if cur_val is None:
        return {"stat_note": f"{label_name} • Live ({clock_str})", "clinched": False, "outcome": None, "progress": None}

    if line_val is None:
        return {"stat_note": f"{label_name}: {detail}", "clinched": False, "outcome": None, "progress": None}

    clinched = False
    outcome = None
    progress_pct = None
    is_fin = bool(live_data.get("is_final"))

    if is_under:
        if cur_val > line_val:
            status_txt = f"LOST ✗ (Over {line_val:g})"
            outcome = "LOST"
            progress_pct = 100
        else:
            cushion = round(line_val - cur_val, 1)
            if is_fin:
                status_txt = f"WON ✓ (Under {line_val:g})"
                outcome = "WON"
            else:
                status_txt = f"Under {line_val:g} (+{cushion:g} cushion)"
            progress_pct = min(99, max(0, int(round((max(0, cur_val) / max(line_val, 0.5)) * 100))))
    else:
        target_int = int(math.floor(line_val) + 1)
        if cur_val > line_val:
            clinched = True
            outcome = "WON"
            status_txt = f"HIT ✓ ({target_int}+)"
            progress_pct = 100
        else:
            rem = max(1, target_int - cur_val)
            if is_fin:
                status_txt = f"LOST ✗ (Needed {rem} more)"
                outcome = "LOST"
            else:
                status_txt = f"Need {rem} more ({target_int}+)"
            progress_pct = min(99, max(0, int(round((max(0, cur_val) / max(target_int, 1)) * 100))))

    return {
        "stat_note": f"{label_name}: {detail} • {status_txt}",
        "clinched": clinched,
        "outcome": outcome,
        "progress": progress_pct,
    }


def calculate_in_play_odds(base_price: float, live_data: Dict[str, Any], pick_name: str, side: str = "YES", ticker: str = "") -> Dict[str, Any]:
    """
    Computes real-time dynamic winning odds, live score, clock, and total/margin telemetry based on:
    - Pre-game entry price (or live Kalshi orderbook quote when available)
    - Current score / total points / spread margin
    - Game clock / elapsed period
    """
    live_kalshi_p = None
    kalshi_settled_outcome = None
    if ticker:
        try:
            km = None
            from backend.engine.kalshi_market_cache import KalshiMarketCache, DB_PATH as _MKT_DB_PATH
            if KalshiMarketCache._instance:
                km = KalshiMarketCache._instance.get_market(ticker)
            if not km:
                import sqlite3 as _sq
                _mc = _sq.connect(_MKT_DB_PATH, timeout=2.0)
                _mc.row_factory = _sq.Row
                _mr = _mc.execute(
                    "SELECT status, result, yes_bid, yes_ask, no_bid, no_ask, last_price FROM kalshi_markets WHERE ticker=?",
                    (ticker,),
                ).fetchone()
                _mc.close()
                if _mr:
                    km = dict(_mr)
            _km_st = str((km or {}).get("status") or "").lower()
            _km_res = str((km or {}).get("result") or "").lower()
            if km and _km_st in ("finalized", "settled", "determined") and _km_res in ("yes", "no"):
                _want_res = str(side or "YES").lower()
                kalshi_settled_outcome = "WON" if _km_res == _want_res else "LOST"
                live_kalshi_p = 1.0 if kalshi_settled_outcome == "WON" else 0.0
            elif km and _km_st in ("active", "open"):
                yb = float(km.get("yes_bid") or 0)
                ya = float(km.get("yes_ask") or 0)
                nb = float(km.get("no_bid") or 0)
                na = float(km.get("no_ask") or 0)
                lp = float(km.get("last_price") or 0)
                # Always derive complementary NO bid/ask cleanly when YES book is present
                if ya > 0:
                    nb = max(0.01, round(1.0 - ya, 2))
                if yb > 0:
                    na = min(0.99, round(1.0 - yb, 2))
                is_no = str(side or "YES").upper() == "NO"
                bid = nb if is_no else yb
                ask = na if is_no else ya
                side_last = (round(1.0 - lp, 2) if is_no else round(lp, 2)) if 0.0 < lp < 1.0 else None
                spread = round(ask - bid, 2) if (bid > 0 and ask > 0) else 1.0
                # Match Kalshi UI: tight book (<=6c) -> midpoint; wider in-play book -> last traded price
                if bid > 0 and ask > 0 and spread <= 0.06:
                    live_kalshi_p = round((bid + ask) / 2.0, 2)
                elif side_last is not None and 0.01 <= side_last <= 0.99:
                    live_kalshi_p = side_last
                elif bid > 0 and ask > 0:
                    live_kalshi_p = round((bid + ask) / 2.0, 2)
                elif ask > 0:
                    live_kalshi_p = round(ask, 2)
                elif bid > 0:
                    live_kalshi_p = round(bid, 2)
        except Exception:
            pass

    if not live_data:
        if kalshi_settled_outcome:
            p_out = 1.0 if kalshi_settled_outcome == "WON" else 0.0
            return {
                "current_price": p_out,
                "odds_pct": int(round(p_out * 100)),
                "live_status": "FINAL",
                "score": None,
                "clock": "Final",
                "is_live": False,
                "is_final": True,
                "live_stat_note": f"Kalshi Settled • {kalshi_settled_outcome} {'✓' if kalshi_settled_outcome == 'WON' else '✗'}",
                "live_stat_progress": 100,
                "leg_outcome": kalshi_settled_outcome,
            }
        p_out = live_kalshi_p if live_kalshi_p is not None else base_price
        return {
            "current_price": p_out,
            "odds_pct": int(round(p_out * 100)),
            "live_status": "SCHEDULED",
            "score": None,
            "clock": None,
            "is_live": False,
            "is_final": False,
            "live_stat_note": None
        }

    home_score = int(live_data.get("home_score") or 0)
    away_score = int(live_data.get("away_score") or 0)
    total_pts = home_score + away_score
    score_str = str(live_data.get("score") or f"{live_data.get('away_abbr', 'AWY')} {away_score} - {home_score} {live_data.get('home_abbr', 'HME')}")
    clock_str = str(live_data.get("clock") or "Scheduled")

    # Compute contextual stat note and live win/loss outcome for Spreads, Totals, and Moneylines
    stat_note = None
    stat_progress: Optional[int] = None
    leg_clinched_win = False
    leg_final_outcome = None  # "WON" or "LOST" when is_final is True
    pick_lower = str(pick_name or "").lower()
    side_up = str(side or "YES").upper()
    ticker_up = str(ticker or "").upper()
    is_game_line = ("TOTAL" in ticker_up or "SPREAD" in ticker_up or "GAME" in ticker_up)
    is_player_prop = (not is_game_line) and (
        any(k in ticker_up for k in ("PTS", "REB", "AST", "3PT", "THREE", "HRR", "HIT", "KS", "TD", "PASS", "RSH", "REC", "SOG", "SAVE", "FIRSTGOAL"))
        or any(k in pick_lower for k in ("rebounds", "assists", "threes", "3-pointers", "saves", "touchdown", "strikeouts", "passing", "rushing", "receiving"))
    )
    m_spr = re.search(r'wins\s+by\s+over\s+(\d+(?:\.\d+)?)', pick_lower) if not is_player_prop else None
    m_tot = re.search(r'(?:over|under)\s+(\d+(?:\.\d+)?)', pick_lower) if (not m_spr and not is_player_prop) else None
    if is_player_prop:
        prop_tel = _build_player_prop_telemetry(pick_name, side_up, ticker_up, live_data)
        stat_note = prop_tel["stat_note"]
        stat_progress = prop_tel["progress"]
        if prop_tel["clinched"]:
            leg_clinched_win = True
        if prop_tel["outcome"]:
            leg_final_outcome = prop_tel["outcome"]
    elif "TEAMTOTAL" in ticker_up and m_tot:
        line_val = float(m_tot.group(1))
        is_home_tt = _is_pick_home_team(pick_lower.split("over")[0].split("under")[0], live_data.get("home_team"), live_data.get("away_team"))
        team_pts = home_score if is_home_tt else away_score
        t_lbl = str((live_data.get("home_abbr") if is_home_tt else live_data.get("away_abbr")) or "Team")
        unit = "goals" if (line_val <= 10.0 or "goal" in pick_lower) else "pts"
        unit_lbl = ("goal" if unit == "goals" else "pt") if team_pts == 1 else unit
        is_under_tt = ("under" in pick_lower) or (side_up == "NO")
        if is_under_tt:
            if team_pts > line_val:
                leg_final_outcome = "LOST"
                stat_progress = 100
                stat_note = f"{t_lbl}: {team_pts} {unit_lbl} • LOST ✗ (Under {line_val:g})"
            elif live_data.get("is_final"):
                leg_final_outcome = "WON"
                stat_progress = 100
                stat_note = f"{t_lbl}: {team_pts} {unit_lbl} • WON ✓ (Under {line_val:g})"
            else:
                buf = round(line_val - team_pts, 1)
                stat_progress = min(99, max(0, int(round((team_pts / max(line_val, 0.5)) * 100))))
                stat_note = f"{t_lbl}: {team_pts} {unit_lbl} • +{buf:g} cushion (Under {line_val:g})"
        else:
            target_int = int(math.floor(line_val) + 1)
            if team_pts > line_val:
                leg_clinched_win = True
                stat_progress = 100
                stat_note = f"{t_lbl}: {team_pts} {unit_lbl} • HIT ✓ (Over {line_val:g})"
            else:
                rem = max(1, target_int - team_pts)
                stat_progress = min(99, max(0, int(round((team_pts / max(target_int, 1)) * 100))))
                stat_note = f"{t_lbl}: {team_pts} {unit_lbl} • Need {rem} more (Over {line_val:g})"
            if live_data.get("is_final"):
                leg_final_outcome = "WON" if team_pts > line_val else "LOST"
    elif m_tot:
        line_val = float(m_tot.group(1))
        unit = "goals" if (line_val <= 10.0 or any(k in pick_lower for k in ("goal", "goals", "soccer", "soc"))) else "pts"
        unit_sg = "goal" if unit == "goals" else "pt"
        unit_lbl = unit_sg if total_pts == 1 else unit
        is_under_tot = ("under" in pick_lower) or (side_up == "NO" and "over" not in pick_lower) or (side_up == "NO" and "over" in pick_lower)
        if "under" in pick_lower:
            is_under_tot = True
        elif "over" in pick_lower:
            is_under_tot = (side_up == "NO")

        if is_under_tot:
            buf = round(line_val - total_pts, 1)
            if total_pts > line_val:
                status_t = f"LOST ✗ (Over {line_val:g})"
                leg_final_outcome = "LOST"
                stat_progress = 100
            elif live_data.get("is_final"):
                status_t = f"WON ✓ (Under {line_val:g})"
                leg_final_outcome = "WON"
                stat_progress = 100
            else:
                status_t = f"+{buf:g} {unit} cushion (Under {line_val:g})"
                stat_progress = min(99, max(0, int(round((total_pts / max(line_val, 0.5)) * 100))))
            stat_note = f"Total: {total_pts} {unit_lbl} • {status_t}"
        else:
            target_int = int(math.floor(line_val) + 1)
            if total_pts > line_val:
                leg_clinched_win = True
                stat_progress = 100
                stat_note = f"Total: {total_pts} {unit_lbl} • HIT ✓ (Over {line_val:g})"
            else:
                rem = max(1, target_int - total_pts)
                stat_progress = min(99, max(0, int(round((total_pts / max(target_int, 1)) * 100))))
                stat_note = f"Total: {total_pts} {unit_lbl} • Need {rem} more (Over {line_val:g})"
            if live_data.get("is_final"):
                leg_final_outcome = "WON" if total_pts > line_val else "LOST"
    elif m_spr:
        line_val = float(m_spr.group(1))
        is_home_t = _is_pick_home_team(pick_lower.split("wins")[0], live_data.get("home_team"), live_data.get("away_team"))
        team_margin = (home_score - away_score) if is_home_t else (away_score - home_score)
        if side_up == "NO":
            cushion = round(line_val - team_margin, 1)
            status_s = "COVERED ✓" if (live_data.get("is_final") and team_margin <= line_val) else f"{cushion:+.1f} pts cushion"
            stat_note = f"Spread Margin: {team_margin:+d} • {status_s}"
            if live_data.get("is_final"):
                leg_final_outcome = "WON" if team_margin <= line_val else "LOST"
        else:
            status_s = "COVERING ✓" if team_margin > line_val else f"Need +{round(line_val - team_margin + 0.5, 1)} more"
            stat_note = f"Spread Margin: {team_margin:+d} • {status_s}"
            if live_data.get("is_final"):
                leg_final_outcome = "WON" if team_margin > line_val else "LOST"
    else:
        # Moneyline / Winner pick
        is_home_t = _is_pick_home_team(pick_lower, live_data.get("home_team"), live_data.get("away_team"))
        team_margin = (home_score - away_score) if is_home_t else (away_score - home_score)
        allows_draw = str(live_data.get("sport") or "").upper() in ("SOC", "SOCCER", "EPL", "MLS", "UCL", "LA LIGA", "BUNDESLIGA")
        if side_up == "NO":
            status_m = "COVERING ✓" if team_margin <= 0 else f"Trailing by {team_margin}"
            stat_note = f"Margin: {-team_margin:+d} • {status_m}"
            if live_data.get("is_final") and (team_margin != 0 or allows_draw):
                leg_final_outcome = "WON" if team_margin <= 0 else "LOST"
        else:
            status_m = "LEADING ✓" if team_margin > 0 else f"Need +{1 - team_margin} pts"
            stat_note = f"Margin: {team_margin:+d} • {status_m}"
            if live_data.get("is_final") and (team_margin != 0 or allows_draw):
                leg_final_outcome = "WON" if team_margin > 0 else "LOST"

    if not live_data.get("is_live"):
        is_fin = bool(live_data.get("is_final"))
        if is_fin and leg_final_outcome == "WON":
            p_out = 1.00
        elif is_fin and leg_final_outcome == "LOST":
            p_out = 0.00
        else:
            p_out = live_kalshi_p if live_kalshi_p is not None else base_price
        return {
            "current_price": p_out,
            "odds_pct": int(round(p_out * 100)),
            "live_status": "FINAL" if is_fin else "SCHEDULED",
            "score": score_str if (is_fin or home_score > 0 or away_score > 0) else None,
            "clock": clock_str,
            "is_live": False,
            "is_final": is_fin,
            "live_stat_note": stat_note if (is_fin or home_score > 0 or away_score > 0) else None,
            "live_stat_progress": stat_progress if (is_fin or home_score > 0 or away_score > 0) else None,
            "leg_outcome": leg_final_outcome
        }

    is_home_pick = _is_pick_home_team(
        pick_lower.replace("over", " ").replace("under", " "),
        live_data.get("home_team"),
        live_data.get("away_team"),
    )
    diff = (home_score - away_score) if is_home_pick else (away_score - home_score)

    if live_data.get("sport") == "TEN":
        p1_name = str(live_data.get("p1_name") or "").lower()
        p1_sets = int(live_data.get("p1_sets") or 0)
        p2_sets = int(live_data.get("p2_sets") or 0)
        p1_games = int(live_data.get("p1_current_games") or 0)
        p2_games = int(live_data.get("p2_current_games") or 0)
        is_p1 = any(w in p1_name for w in pick_lower.split() if len(w) >= 3)
        set_diff = (p1_sets - p2_sets) if is_p1 else (p2_sets - p1_sets)
        game_diff = (p1_games - p2_games) if is_p1 else (p2_games - p1_games)
        shift = (set_diff * 0.15) + (game_diff * 0.025)
        current_price = live_kalshi_p if live_kalshi_p is not None else round(max(0.05, min(0.99, base_price + shift)), 2)
        return {
            "current_price": current_price,
            "odds_pct": int(round(current_price * 100)),
            "live_status": "LIVE",
            "score": score_str,
            "clock": live_data.get("clock"),
            "is_live": True,
            "is_final": False,
            "point_diff": game_diff,
            "live_stat_note": stat_note
        }

    clock_low = clock_str.lower()
    progress = 0.25
    if "1st" in clock_low:
        progress = 0.15
    elif "2nd" in clock_low:
        progress = 0.38
    elif "half" in clock_low:
        progress = 0.50
    elif "3rd" in clock_low:
        progress = 0.65
    elif "4th" in clock_low:
        progress = 0.85
    elif "ot" in clock_low:
        progress = 0.95

    sport = live_data.get("sport", "NBA")
    scale = 1.8 if sport in ("NBA", "NCAAF", "NFL") else 0.4
    odds_shift = 0.0 if is_player_prop else (diff / scale) * (0.02 + 0.05 * progress)
    if leg_clinched_win:
        current_price = 1.00
    elif leg_final_outcome == "LOST":
        current_price = 0.00
    else:
        current_price = live_kalshi_p if live_kalshi_p is not None else round(max(0.05, min(0.99, base_price + odds_shift)), 2)

    return {
        "current_price": current_price,
        "odds_pct": int(round(current_price * 100)),
        "live_status": "LIVE",
        "score": score_str,
        "clock": clock_str,
        "is_live": True,
        "is_final": False,
        "point_diff": diff,
        "live_stat_note": stat_note,
        "live_stat_progress": stat_progress,
        "leg_outcome": "WON" if leg_clinched_win else leg_final_outcome
    }

_RESOLVED_CODE_CACHE: Dict[str, Optional[str]] = {}

def _resolve_matchup_from_code(code_pair: str, sport: str = "") -> Optional[str]:
    """Resolves a Kalshi ticker team-code pair (e.g. 'jmuconn') to 'Away @ Home' via ESPN schedules with caching."""
    cache_key = f"{sport}:{code_pair}"
    if cache_key in _RESOLVED_CODE_CACHE:
        return _RESOLVED_CODE_CACHE[cache_key]

    try:
        from backend.sports_engine.espn_schedule import fetch_all_espn_schedules
        sched = fetch_all_espn_schedules() or {}
    except Exception:
        return None
    sp = (sport or "").lower()

    _SOC_CODE_ALIASES = {
        "aux": "aja", "tfc": "tou", "udi": "udi", "fro": "fro", "elc": "elc", "sev": "sev",
        "hsv": "hsv", "sch": "s04", "bol": "bol", "wre": "wrx",
    }

    def _get(k):
        al = _SOC_CODE_ALIASES.get(k)
        return (
            (sched.get(f"{sp}:{k}") if sp else None)
            or sched.get(k)
            or (sched.get(f"{sp}:{al}") if (sp and al) else None)
            or (sched.get(al) if al else None)
        )

    def _fmt(g):
        name = str(g.get("name") or "")
        return name.replace(" at ", " @ ") if name else None

    fallback = None
    for i in range(2, len(code_pair) - 1):
        a, b = code_pair[:i], code_pair[i:]
        ga, gb = _get(a), _get(b)
        if ga and gb and ga.get("name") == gb.get("name"):
            res = _fmt(ga)
            _RESOLVED_CODE_CACHE[cache_key] = res
            return res
        for g, other in ((ga, b), (gb, a)):
            if g and not fallback:
                short = str(g.get("shortName") or "").lower()
                full = str(g.get("name") or "").lower()
                other_al = _SOC_CODE_ALIASES.get(other, other)
                if other in short or other in full or other_al in short or other_al in full:
                    fallback = _fmt(g)

    # Sibling Kalshi market fallback: read the two team names directly from *GAME / *SPREAD / *TEAMTOTAL titles for this match code
    if not fallback and len(code_pair) >= 4:
        try:
            import sqlite3 as _sq_res
            from backend.engine.kalshi_market_cache import DB_PATH as _MKT_DB_RES
            _rc = _sq_res.connect(_MKT_DB_RES, timeout=3.0)
            _rows = _rc.execute(
                """
                SELECT title, yes_sub_title, series_ticker
                FROM kalshi_markets
                WHERE ticker LIKE ?
                  AND (series_ticker LIKE '%GAME%' OR series_ticker LIKE '%SPREAD%' OR series_ticker LIKE '%TEAMTOTAL%')
                LIMIT 20
                """,
                (f"%{code_pair.upper()}%",),
            ).fetchall()
            _rc.close()
            _teams: List[str] = []
            for _tit, _sub, _ser in _rows:
                _t_raw = str(_tit or "").strip()
                _s_raw = str(_sub or "").strip()
                _cand_team = None
                if "GAME" in str(_ser or "").upper() and _s_raw and _s_raw.lower() not in ("tie", "draw"):
                    _cand_team = _s_raw
                else:
                    _m_wb = re.match(r'^(.+?)\s+wins\s+by\s+more\s+than', _t_raw, re.I)
                    if _m_wb:
                        _cand_team = _m_wb.group(1).strip()
                    else:
                        _m_sc = re.match(r'^Will\s+(.+?)\s+score\s+over', _t_raw, re.I)
                        if _m_sc:
                            _cand_team = _m_sc.group(1).strip()
                if _cand_team and _cand_team not in _teams:
                    _teams.append(_cand_team)
                if len(_teams) >= 2:
                    break
            if len(_teams) >= 2:
                fallback = f"{_teams[0]} vs {_teams[1]}"
        except Exception:
            pass

    _RESOLVED_CODE_CACHE[cache_key] = fallback
    return fallback


def enrich_ladder_legs(legs: List[Dict[str, Any]], tracker: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Enriches a list of parlay or single legs with live scores, game clock, matchup titles, and live in-play odds."""
    if tracker is None:
        tracker = fetch_live_game_tracker()
    enriched = []

    for leg in legs:
        ticker = str(leg.get("ticker") or leg.get("event_ticker") or "")
        team = str(leg.get("team") or leg.get("pick_name") or leg.get("line") or "")
        matchup = str(leg.get("matchup") or "")
        sport = str(leg.get("sport") or "").upper()
        side = str(leg.get("side") or "YES").upper()
        base_price = float(leg.get("price") or 0.75)
        query = f"{team} {matchup}".lower()

        # Normalize leg sport (e.g. NCAAFSPREAD -> NCAAF)
        norm_leg_sport = _SPORT_NORM_MAP.get(sport, sport)
        for prefix, mapped in _SPORT_NORM_MAP.items():
            if sport.startswith(prefix):
                norm_leg_sport = mapped
                break

        matched_data = None

        # 1. Exact Kalshi ticker code pair match (e.g. -26NOV07FSUBC-78 -> code:fsubc)
        m_code = re.search(r'-2\d[A-Z]{3}\d{2}([A-Z]{4,10})', ticker.upper())
        if m_code:
            code_pair = m_code.group(1).lower()
            if norm_leg_sport:
                matched_data = tracker.get(f"{norm_leg_sport.lower()}:code:{code_pair}")
            if not matched_data:
                matched_data = tracker.get(f"code:{code_pair}")

        # 2. Fallback: Match longest team key with word boundaries and sport consistency
        if not matched_data:
            best_match_len = 0
            for k, v in tracker.items():
                if ":code:" in k or k.startswith("code:"):
                    continue
                bare_k = k.split(":", 1)[1] if ":" in k else k
                if len(bare_k) < 3 and bare_k not in ("tb", "nj", "la", "bc"):
                    continue

                tracker_sport_raw = str(v.get("sport") or "").upper()
                tracker_sport = _SPORT_NORM_MAP.get(tracker_sport_raw, tracker_sport_raw)

                if norm_leg_sport and tracker_sport and norm_leg_sport != tracker_sport:
                    continue

                escaped_k = re.escape(bare_k)
                if not re.search(r'\b' + escaped_k + r'\b', query):
                    continue

                # Guard against false partial state/college collisions: e.g. "ohio" matching "ohio state"
                if bare_k in ("ohio", "michigan", "washington", "penn", "florida", "georgia", "arizona", "utah", "kansas", "oregon", "iowa", "mississippi"):
                    if f"{bare_k} state" in query and "bobcats" not in query and "spartans" not in query:
                        continue

                # Guard: ensure game has meaningful overlap with query
                m_home = str(v.get("home_team") or "").lower()
                m_away = str(v.get("away_team") or "").lower()
                m_words = {w for w in re.findall(r"[a-z0-9]+", f"{m_home} {m_away}") if len(w) >= 4}
                q_words = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) >= 4}
                if not (m_words & q_words):
                    continue

                sport_boost = 100 if (norm_leg_sport and norm_leg_sport == tracker_sport) else 0
                prefix_boost = 50 if (":" in k) else 0
                effective_score = len(bare_k) + sport_boost + prefix_boost
                if effective_score > best_match_len:
                    best_match_len = effective_score
                    matched_data = v

        pick_desc = f"{team} {leg.get('line', '')} {leg.get('pick', '')}".strip()
        calc = calculate_in_play_odds(base_price, matched_data, pick_desc, side=side, ticker=ticker)

        leg_copy = dict(leg)
        leg_copy["sport"] = norm_leg_sport or sport
        _prop_like = (not matchup) or matchup.startswith("Full Game:") or matchup == team or matchup == str(leg.get("line") or "") or bool(re.match(r'^[A-Z]{2,4}\s*@\s*[A-Z]{2,4}$', matchup.strip()))
        if matched_data and matched_data.get("away_team") and matched_data.get("home_team"):
            if _prop_like:
                leg_copy["matchup"] = f"{matched_data['away_team']} @ {matched_data['home_team']}"
                _prop_like = False
        if _prop_like and m_code:
            _resolved = _resolve_matchup_from_code(m_code.group(1).lower(), norm_leg_sport)
            if _resolved:
                leg_copy["matchup"] = _resolved
        leg_copy["live_score"] = calc["score"]
        leg_copy["live_clock"] = calc["clock"]
        leg_copy["is_live"] = calc["is_live"]
        leg_copy["is_final"] = calc["is_final"]
        leg_copy["live_status"] = calc["live_status"]
        leg_copy["live_price"] = calc["current_price"]
        leg_copy["live_odds_pct"] = calc["odds_pct"]
        leg_copy["live_stat_note"] = calc.get("live_stat_note")
        leg_copy["live_stat_progress"] = calc.get("live_stat_progress")
        if calc.get("leg_outcome") == "WON":
            leg_copy["status"] = "WON"
            leg_copy["is_hit"] = True
            leg_copy["hit_label"] = "WON"
        elif calc.get("leg_outcome") == "LOST":
            leg_copy["status"] = "LOST"
            leg_copy["is_hit"] = False
            leg_copy["hit_label"] = "LOST"

        # Ensure human-readable kickoff_display is always populated
        st_raw = leg_copy.get("start_time") or leg_copy.get("start_time_iso")
        if st_raw and not leg_copy.get("kickoff_display"):
            try:
                dt_k = datetime.fromisoformat(str(st_raw).replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                time_part = dt_k.strftime("%I:%M %p").lstrip("0")
                date_part = dt_k.strftime("%b %d")
                leg_copy["kickoff_display"] = f"{date_part}, {time_part} ET"
            except Exception:
                pass

        enriched.append(leg_copy)

    return enriched
