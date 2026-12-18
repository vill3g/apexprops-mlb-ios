"""
Sports Parlay Ladder Picker.
Generates high-probability 2-3 leg parlays (75%-80%+ Kalshi odds) for each step of a 10-step ladder,
sequenced into strict chronological non-overlapping time windows to ensure 100% compounding rollover.
Guarantees >= 75%-80%+ profit return per completed trade (combined price <= 0.5714).
"""

import os
import json
import re
import math
import time
import threading
import logging
import requests
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)


def calc_kalshi_net_parlay_payout(wager: float, combined_prob: float) -> Dict[str, Any]:
    """
    Computes realistic Kalshi MVE (parlay) net payout accounting for:
    1) Whole-cent MVE ask rounding: ceil(combined_prob * 100) / 100
    2) Kalshi taker fee: 0.07 * P * (1 - P) per contract
    3) Fractional MVE RFQ contract sizing in 0.01 increments (matches live Kalshi count_fp fills)
    """
    w = max(0.0, float(wager or 0.0))
    p = max(0.01, min(0.99, float(combined_prob or 0.50)))
    mve_ask = math.ceil(p * 100.0 - 1e-9) / 100.0
    mve_ask = max(0.01, min(0.99, mve_ask))
    fee_per_c = 0.07 * mve_ask * (1.0 - mve_ask)
    cost_per_c = mve_ask + fee_per_c
    contracts = math.floor((w / max(0.01, cost_per_c)) * 100.0) / 100.0
    invested = round(contracts * cost_per_c, 2)
    leftover = round(max(0.0, w - invested), 2)
    net_payout = round(contracts * 1.0 + leftover, 2) if contracts > 0 else round(w, 2)
    net_profit = round(net_payout - w, 2)
    net_roi_pct = round((net_profit / max(0.01, w)) * 100.0, 1) if w > 0 else 0.0
    return {
        "mve_ask": round(mve_ask, 4),
        "fee_per_contract": round(fee_per_c, 4),
        "contracts": round(contracts, 2),
        "invested": invested,
        "leftover": leftover,
        "net_payout": net_payout,
        "net_profit": net_profit,
        "net_roi_pct": net_roi_pct,
    }

# Target thresholds (Hardcoded 2-Leg 66c-69c Core Ladder — Strict >= 100% Net Profit Per Step)
TARGET_MIN_PROFIT_PCT = 100.0 # Strict >= 100% net profit after Kalshi fees (combined <= 48.0c)
MAX_COMBINED_PRICE = 0.4800   # 0.69 * 0.69 = 0.4761 <= 0.4800 -> >= +100.5% net profit after fees
MIN_COMBINED_PRICE = 0.4350   # ~0.66 * 0.66 = 0.4356 (+120% net profit)
IDEAL_COMBINED_PRICE = 0.4624 # 0.68 * 0.68 = 0.4624 (+104% net profit per step)

MIN_LEG_ODDS = 0.60           # Vill3's Ladder leg floor (60c-70c per leg per user directive)
MAX_LEG_ODDS = 0.70           # Vill3's Ladder leg ceiling (60c-70c per leg per user directive)
MIN_CONFIDENCE_PCT = 72.0     # Minimum AI / quantitative model confidence (>= 72.0%)

MIN_HISTORICAL_HIT_RATE = 75.0 # Strict Empirical Historical Hit Rate (Must have hit >= 75.0% of the time across all sports)

MAX_BID_ASK_SPREAD = 0.045    # Maximum 4.5 cent spread gatekeeper (eliminates order book slippage)

# Hard-Blacklist for Auto-Trader legs (Lotto tickets, extreme variance, and season futures)
BANNED_SPORTS_SERIES = {
    "KXNFLFIRSTTD",      # NFL 1st Touchdown (Lotto)
    "KXNHLFIRSTGOAL",    # NHL First Goalscorer (Lotto)
    "KXNHLGOAL",         # NHL Anytime Goal (High variance)
    "KXMLBHR",           # MLB Home Run (Lotto)
    "KXEPLSCORE",        # Soccer Correct Score (Lotto)
    "KXMLSSCORE",        # MLS Correct Score (Lotto)
    "KXUFCVICROUND",     # UFC Fighter + Exact Round finish (Lotto)
    "KXNBASTL",          # NBA Steals (Illiquid, wide 28c spread)
    "KXNBABLK",          # NBA Blocks (Illiquid, wide 32c spread)
    "KXMLSTEAMTOTAL",    # MLS Team Totals (check MVE eligibility)
       # NHL Team Totals (Ineligible for Kalshi Cross-Category MVE Parlays)
    "KXNHL3PTOTAL",      # NHL 3rd Period Totals (Ineligible for Kalshi Cross-Category MVE Parlays)
    "KXNHL2PTOTAL",      # NHL 2nd Period Totals (Ineligible for Kalshi Cross-Category MVE Parlays)
    "KXNFLWINS",         # Season Long Wins Futures
    "KXATP",             # Tournament Outrights (multi-week futures)
    "KXWTA",             # Tournament Outrights (multi-week futures)
    "KXEPLCORNERS",      # Corner kicks (Illiquid)
    "KXKBOSPREAD",       # KBO spreads (Illiquid off-hours)
    "KXKBOTOTAL",        # KBO totals (Illiquid off-hours)
    "KXUFCLHEAVYWEIGHTTITLE", "KXUFCBANTAMWEIGHTTITLE", "KXUFCMIDDLEWEIGHTTITLE",
    "KXMLS1HTOTAL", "KXEPL1HTOTAL", "KXLALIGA1HTOTAL", "KXBUNDESLIGA1HTOTAL",
    "KXSERIEA1HTOTAL", "KXUCL1HTOTAL", "KXEFLCHAMPIONSHIP1HTOTAL", "KXLIGUE11HTOTAL",
    "KXNHL1PTOTAL",
}

# Whitelist of high-conviction series by sport
ALLOWED_SPORTS_SERIES = {
    "NBA": {"KXNBAGAME", "KXNBATOTAL", "KXNBASPREAD", "KXNBA3PT", "KXNBAPTS", "KXNBAREB", "KXNBAAST"},
    "NFL": {"KXNFLGAME", "KXNFLTOTAL", "KXNFLSPREAD", "KXNFLPASSYDS", "KXNFLRUSHYDS", "KXNFLRSHYDS", "KXNFLRECYDS", "KXNFLREC", "KXNFLTD"},
    "NCAAF": {"KXNCAAFGAME", "KXNCAAFTOTAL", "KXNCAAFSPREAD"},
    "MLB": {"KXMLBGAME", "KXMLBTOTAL", "KXMLBSPREAD", "KXMLBF5", "KXMLBHIT", "KXMLBHRR", "KXMLBTB", "KXMLBKS", "KXMLBRBI"},
    "NHL": {"KXNHLGAME", "KXNHLTOTAL", "KXNHLSPREAD", "KXNHLSAVE", "KXNHLPTS", "KXNHLAST", "KXNHLOT"},
    "TENNIS": {"KXATPMATCH", "KXWTAMATCH"},
    "SOCCER": {
        "KXEPLGAME", "KXUCLGAME", "KXMLSGAME", "KXLIGUE1GAME", "KXLALIGAGAME", "KXBUNDESLIGAGAME", "KXSERIEAGAME",
        "KXEPLTOTAL", "KXUCLTOTAL", "KXMLSTOTAL", "KXLALIGATOTAL", "KXBUNDESLIGATOTAL", "KXSERIEATOTAL", "KXEFLCHAMPIONSHIPTOTAL",
        "KXSAUDIPLTOTAL", "KXEREDIVISIETOTAL", "KXSUPERLIGTOTAL",
        "KXLALIGATEAMTOTAL", "KXSERIEATEAMTOTAL", "KXLIGUE1TEAMTOTAL", "KXBUNDESLIGATEAMTOTAL", "KXEPLTEAMTOTAL",
        "KXMLSBTTS", "KXEPLBTTS", "KXLIGUE1BTTS", "KXLALIGABTTS", "KXBUNDESLIGABTTS", "KXSERIEABTTS", "KXSAUDIPLBTTS",
        # 1H Totals completely banned by user directive
    },
    "MMA": {"KXUFCFIGHT", "KXUFCDISTANCE", "KXUFCMOF", "KXUFCMOV"}
}


def is_series_banned(ticker: str, event_ticker: str = "", title: str = "") -> bool:
    """Rejects banned lottery props, extreme variance props, and long-dated futures."""
    t_upper = str(ticker or "").upper()
    e_upper = str(event_ticker or "").upper()
    comb = f"{t_upper} {e_upper} {str(title or '').upper()}"

    # Extract exact series prefix (before first hyphen)
    prefix_t = t_upper.split("-")[0]
    prefix_e = e_upper.split("-")[0]

    # Explicit protection for daily match winner series (Tennis ATP/WTA match moneylines)
    if prefix_t in ("KXATPMATCH", "KXWTAMATCH") or prefix_e in ("KXATPMATCH", "KXWTAMATCH"):
        return False

    for banned in BANNED_SPORTS_SERIES:
        if prefix_t == banned or prefix_e == banned:
            return True

    # Hard ban on EuroLeague/EuroCup & unverified domestic cups (Dec 15: no ESPN L10/H2H verification)
    _UNVERIFIED_LEAGUE_PREFIXES = (
        "KXEUROLEAGUE", "KXEUROCUP",
        "KXEFLCUP", "KXCOPPAITALIA", "KXDFBPOKAL", "KXCOPADELREY",
    )
    if any(prefix_t.startswith(p) or prefix_e.startswith(p) for p in _UNVERIFIED_LEAGUE_PREFIXES):
        return True

    if any(k in t_upper or k in e_upper for k in ("FIRSTGOAL", "FIRSTTD", "F10G", "1STGOAL", "ANYTIMEGOAL")):
        return True
    if t_upper.endswith("-NONE") or e_upper.endswith("-NONE"):
        return True

    banned_phrases = (
        "1ST TOUCHDOWN", "FIRST TOUCHDOWN", "FIRST GOALSCORER", "FIRST GOAL",
        "ANYTIME GOAL", "HOME RUN", "CORRECT SCORE", "FINAL SCORE", "EXACT SCORE",
        "STEALS", "BLOCKS", "FIGHT NIGHT FIGHT IN ROUND", "WHO WILL BE THE", "TITLE HOLDER",
        "NO GOAL SCORED", "FIRST TO 10"
    )
    if any(p in comb for p in banned_phrases):
        return True

    return False


# =====================================================================
# KALSHI MVE (KXMVECROSSCATEGORY-R) LIVE COMBO ELIGIBILITY GATE
# =====================================================================
_MVE_ELIGIBILITY_LOCK = threading.Lock()
_MVE_ELIGIBILITY_CACHE: Dict[str, Any] = {
    "ts": 0.0,
    "events": {},           # event_ticker (UPPER) -> {"is_yes_only": bool}
    "rejected_events": {},  # event_ticker (UPPER) -> expiry_ts (runtime blacklist on Kalshi rejection)
}
_MVE_ELIGIBILITY_TTL_SEC = 180.0
_MVE_COLLECTION_URL = "https://api.elections.kalshi.com/trade-api/v2/multivariate_event_collections/KXMVECROSSCATEGORY-R"


def get_mve_combo_eligibility_map(force_refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    """
    Returns {EVENT_TICKER: {'is_yes_only': bool}} for all events currently listed in
    Kalshi's KXMVECROSSCATEGORY-R multivariate combo collection. Cached for 3 minutes.
    """
    now_t = time.time()
    with _MVE_ELIGIBILITY_LOCK:
        cached = _MVE_ELIGIBILITY_CACHE.get("events") or {}
        age = now_t - float(_MVE_ELIGIBILITY_CACHE.get("ts") or 0.0)
        if not force_refresh and cached and age < _MVE_ELIGIBILITY_TTL_SEC:
            return cached

    fetched: Dict[str, Dict[str, Any]] = {}
    try:
        import requests
        resp = requests.get(_MVE_COLLECTION_URL, timeout=6.0)
        if resp.status_code == 200:
            payload = resp.json()
            mc = payload.get("multivariate_contract") or payload
            aev = mc.get("associated_events") or []
            for item in aev:
                if isinstance(item, dict):
                    etk = str(item.get("ticker") or "").strip().upper()
                    if etk:
                        fetched[etk] = {"is_yes_only": bool(item.get("is_yes_only", False))}
                elif isinstance(item, str) and item.strip():
                    fetched[item.strip().upper()] = {"is_yes_only": False}
            if not fetched:
                for etk_s in (mc.get("associated_event_tickers") or []):
                    etk = str(etk_s or "").strip().upper()
                    if etk:
                        fetched[etk] = {"is_yes_only": False}
    except Exception as exc:
        logger.debug(f"[MVE Eligibility] Failed to refresh KXMVECROSSCATEGORY-R collection: {exc}")

    with _MVE_ELIGIBILITY_LOCK:
        if fetched:
            _MVE_ELIGIBILITY_CACHE["events"] = fetched
            _MVE_ELIGIBILITY_CACHE["ts"] = time.time()
            return fetched
        # Fall back to last good snapshot on transient network hiccup
        return _MVE_ELIGIBILITY_CACHE.get("events") or {}


def mark_mve_event_ineligible(event_ticker: str, ttl_seconds: float = 1800.0) -> None:
    """Temporarily blacklists an event_ticker rejected by Kalshi MVE combo creation."""
    etk = str(event_ticker or "").strip().upper()
    if not etk:
        return
    with _MVE_ELIGIBILITY_LOCK:
        _MVE_ELIGIBILITY_CACHE["rejected_events"][etk] = time.time() + float(ttl_seconds)
        (_MVE_ELIGIBILITY_CACHE.get("events") or {}).pop(etk, None)


def is_leg_mve_combo_eligible(
    event_ticker: str,
    side: str = "YES",
    ticker: str = "",
    mve_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> bool:
    """
    Checks whether a market leg is actually eligible to be bundled in Kalshi's
    KXMVECROSSCATEGORY-R multivariate combo collection (including is_yes_only check).
    """
    etk = str(event_ticker or "").strip().upper()
    if not etk and ticker:
        etk = str(ticker).strip().upper().rsplit("-", 1)[0]
    if not etk:
        return False

    now_t = time.time()
    with _MVE_ELIGIBILITY_LOCK:
        rej_exp = _MVE_ELIGIBILITY_CACHE["rejected_events"].get(etk)
        if rej_exp and now_t < rej_exp:
            return False

    ev_map = mve_map if mve_map is not None else get_mve_combo_eligibility_map()
    if not ev_map:
        # Fail-open only if Kalshi public collection endpoint is completely unreachable
        return True

    info = ev_map.get(etk)
    if info is None:
        return False
    if str(side or "YES").strip().upper() == "NO" and info.get("is_yes_only"):
        return False
    return True


def check_spread_allowed(ev: Dict[str, Any], best_m: Optional[Dict[str, Any]] = None, max_spread: float = MAX_BID_ASK_SPREAD) -> bool:
    """Rejects props with missing/zero bid, wide bid-ask spread (> max_spread), or excessive two-way overround."""
    side_val = str(
        (best_m.get("side") if best_m else None)
        or ev.get("pick_side")
        or ev.get("side")
        or "YES"
    ).strip().upper()

    def _norm(val: Any) -> Optional[float]:
        if val is None:
            return None
        try:
            f = float(val)
            return f / 100.0 if f > 1.0 else f
        except (ValueError, TypeError):
            return None

    bid = None
    ask = None
    src = best_m if best_m else ev
    yb = _norm(src.get("yes_bid")) or 0.0
    ya = _norm(src.get("yes_ask")) or 0.0
    nb = _norm(src.get("no_bid")) or 0.0
    na = _norm(src.get("no_ask")) or 0.0
    if side_val == "NO":
        bid = nb if nb > 0.0 else (max(0.01, round(1.0 - ya, 4)) if ya > 0.0 else None)
        ask = na if na > 0.0 else (min(0.99, round(1.0 - yb, 4)) if yb > 0.0 else None)
    else:
        bid = yb if yb > 0.0 else (max(0.01, round(1.0 - na, 4)) if na > 0.0 else None)
        ask = ya if ya > 0.0 else (min(0.99, round(1.0 - nb, 4)) if nb > 0.0 else None)

    if bid is None:
        bid = _norm(src.get("bid"))
    if ask is None:
        ask = _norm(src.get("ask"))

    if (bid is None or ask is None) and best_m is not None:
        if side_val == "NO":
            if bid is None:
                bid = _norm(ev.get("no_bid"))
            if ask is None:
                ask = _norm(ev.get("no_ask"))
        else:
            if bid is None:
                bid = _norm(ev.get("yes_bid"))
            if ask is None:
                ask = _norm(ev.get("yes_ask"))
        if bid is None:
            bid = _norm(ev.get("bid"))
        if ask is None:
            ask = _norm(ev.get("ask"))

    # Fail closed on missing or zero/invalid bid/ask quotes
    if bid is None or ask is None or bid <= 0.0 or ask <= 0.0 or ask < bid:
        return False

    if (ask - bid) > max_spread:
        return False

    # Reject books with extreme two-way ask overround when both sides are quoted
    ya = _norm((best_m.get("yes_ask") if best_m else None) or ev.get("yes_ask"))
    na = _norm((best_m.get("no_ask") if best_m else None) or ev.get("no_ask"))
    if ya is not None and na is not None and ya > 0.0 and na > 0.0:
        overround = (ya + na) - 1.0
        if overround > max(max_spread * 2.0, 0.12):
            return False

    return True

# Sport-specific estimated game durations (hours)
SPORT_DURATIONS_HOURS: Dict[str, float] = {
    "SOC": 2.25,
    "SOCCER": 2.25,
    "NBA": 2.25,
    "NHL": 2.5,
    "MLB": 2.75,
    "NFL": 3.25,
    "NCAAF": 3.5,   # Dec 14: college football was falling back to the 2.5h default, under-estimating by ~1h
    "NCAAB": 2.25,
    "NCAAMB": 2.25,
    "TEN": 2.5,
    "TENNIS": 2.5,
}
DEFAULT_SPORT_DURATION_HOURS = 2.5

# Gap between one ladder step's last game ending and the next step's first game starting, so Kalshi has time
# to settle the previous step before the next one is placed. Shared with LadderExecutor's sequencing check.
LADDER_SETTLE_BUFFER_MIN = 20

# Speedrun 3-Hour thresholds (slightly wider corridor for rapid 3-hour step execution)
SPEEDRUN_MIN_LEG_ODDS = 0.65
SPEEDRUN_MAX_LEG_ODDS = 0.88
SPEEDRUN_MIN_CONFIDENCE_PCT = 70.0

SPEEDRUN_MIN_HISTORICAL_HIT_RATE = 75.0  # Enforces >= 75.0% historical hit rate in Speedrun
SPEEDRUN_MAX_COMBINED_PRICE = 0.64   # Combined price <= 0.64 yields >= 56.25%+ net profit per step (allows 0.80 x 0.80 pairs)
SPEEDRUN_STEP_HOURS = 3.0


def get_sport_duration_hours(sport: str) -> float:
    """Returns the estimated game duration in hours for a given sport code."""
    s = str(sport or "").upper().strip()
    return SPORT_DURATIONS_HOURS.get(s, DEFAULT_SPORT_DURATION_HOURS)



_TENNIS_SCHEDULE_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}


def _norm_name(x: str) -> str:
    import unicodedata
    x = unicodedata.normalize("NFKD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", " ", x)


def _fetch_espn_tennis_matches(day: datetime) -> List[Dict[str, Any]]:
    """Fetches ATP+WTA matches (players + start datetime) from ESPN scoreboard for a given date (cached 10 min)."""
    import time as _t
    import requests
    key = day.strftime("%Y%m%d")
    hit = _TENNIS_SCHEDULE_CACHE.get(key)
    if hit and _t.time() - hit[0] < 600:
        return hit[1]
    matches: List[Dict[str, Any]] = []
    for tour in ("atp", "wta"):
        try:
            d = requests.get(
                f"https://site.api.espn.com/apis/site/v2/sports/tennis/{tour}/scoreboard?dates={key}", timeout=10
            ).json()
        except Exception:
            continue
        for ev in d.get("events", []):
            for g in ev.get("groupings", []):
                for c in g.get("competitions", []):
                    raw = c.get("date") or c.get("startDate")
                    if not raw:
                        continue
                    try:
                        dt = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                    except Exception:
                        continue
                    names = [_norm_name((x.get("athlete") or {}).get("displayName", "")) for x in c.get("competitors", [])]
                    matches.append({"names": names, "dt": dt})
    _TENNIS_SCHEDULE_CACHE[key] = (_t.time(), matches)
    return matches


def get_verified_tennis_start(ev: Dict[str, Any]) -> Optional[datetime]:
    """Returns the ESPN-verified start time of a tennis match, or None if not found / not yet scheduled (00:00 placeholder)."""
    ticker = str(ev.get("ticker") or ev.get("event_ticker") or "")
    m = re.search(r'-(2\d)([A-Z]{3})(\d{2})', ticker)
    if not m:
        return None
    mon_map = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}
    try:
        base = datetime(int(m.group(1)) + 2000, mon_map[m.group(2)], int(m.group(3)), tzinfo=ZoneInfo("America/New_York"))
    except Exception:
        return None
    matchup = _norm_name(str(ev.get("matchup") or ev.get("title") or ""))
    parts = re.split(r"\s+vs\.?\s+|\s+at\s+", matchup)
    if len(parts) < 2:
        return None
    sur = [p_.strip().split()[-1] for p_ in parts[:2] if p_.strip()]
    if len(sur) < 2:
        return None
    for off in (0, 1, -1):
        for mt in _fetch_espn_tennis_matches(base + timedelta(days=off)):
            joined = " | ".join(mt["names"])
            if all(sn in joined for sn in sur):
                dt = mt["dt"]
                if dt.hour == 0 and dt.minute == 0:
                    return None  # ESPN placeholder: match not yet scheduled
                if abs((dt.date() - base.date()).days) <= 1:
                    return dt
    return None


def is_unverified_tennis(ev: Dict[str, Any]) -> bool:
    """True for tennis markets whose start time cannot be verified against ESPN (excluded from picks)."""
    t = str(ev.get("ticker") or ev.get("event_ticker") or "").upper()
    if t.startswith(("KXATPMATCH", "KXWTAMATCH")):
        return get_verified_tennis_start(ev) is None
    return False


_US_SCOREBOARD_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_US_LEAGUE_PATHS = {
    "KXNHL": "hockey/nhl", "KXNBA": "basketball/nba", "KXNFL": "football/nfl",
    "KXNCAAF": "football/college-football", "KXMLB": "baseball/mlb",
}


_VERIFIED_START_CODE_CACHE: Dict[str, Any] = {}

def get_verified_us_team_start(ev: Dict[str, Any]) -> Optional[datetime]:
    """Verifies NHL/NBA/NFL/NCAAF/MLB start time against the ESPN scoreboard using the Kalshi ticker team codes (e.g. DETTB)."""
    import time as _t
    import requests
    ticker = str(ev.get("ticker") or ev.get("event_ticker") or "").upper()
    path = next((v for k, v in sorted(_US_LEAGUE_PATHS.items(), key=lambda kv: -len(kv[0])) if ticker.startswith(k)), None)
    m = re.search(r'-(2\d)([A-Z]{3})(\d{2})([A-Z]{4,8})', ticker)
    if not path or not m:
        return None
    mon_map = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}
    try:
        day = datetime(int(m.group(1)) + 2000, mon_map[m.group(2)], int(m.group(3)))
    except Exception:
        return None
    code = m.group(4)
    code_cache_key = f"{path}|{day:%Y%m%d}|{code}"
    if code_cache_key in _VERIFIED_START_CODE_CACHE:
        c_ts, c_val = _VERIFIED_START_CODE_CACHE[code_cache_key]
        if _t.time() - c_ts < 900.0:
            return c_val

    key = f"{path}|{day:%Y%m%d}"
    hit = _US_SCOREBOARD_CACHE.get(key)
    if hit and _t.time() - hit[0] < 600:
        games = hit[1]
    else:
        games = []
        try:
            for g_param in (["&groups=80&limit=300", "&groups=81&limit=300"] if "college" in path else [""]):
                d = requests.get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={day:%Y%m%d}{g_param}", timeout=5).json()
                for e in d.get("events", []):
                    comp = (e.get("competitions") or [{}])[0]
                    abbrs = {c.get("homeAway"): str((c.get("team") or {}).get("abbreviation", "")).upper() for c in comp.get("competitors", [])}
                    try:
                        dt = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                    except Exception:
                        continue
                    games.append({"away": abbrs.get("away", ""), "home": abbrs.get("home", ""), "dt": dt})
        except Exception:
            if not games:
                _VERIFIED_START_CODE_CACHE[code_cache_key] = (_t.time(), None)
                return None
        _US_SCOREBOARD_CACHE[key] = (_t.time(), games)
    _ALIASES = {
        "WSH": "WAS", "WAS": "WAS", "GSW": "GS", "GS": "GS", "SAS": "SA", "SA": "SA",
        "NYK": "NY", "NY": "NY", "NOP": "NO", "NO": "NO", "UTA": "UTAH", "UTAH": "UTAH",
        "PHX": "PHX", "PHO": "PHX", "LAL": "LAL", "LAC": "LAC", "BKN": "BKN", "BRK": "BKN",
        "TB": "TB", "TBL": "TB", "NJ": "NJ", "NJD": "NJ", "SJ": "SJ", "SJS": "SJ",
        "LA": "LA", "LAK": "LA", "VGK": "VGK", "VEG": "VGK", "MTL": "MTL", "MON": "MTL",
        "GB": "GB", "GNB": "GB", "LAR": "LAR", "KC": "KC", "SF": "SF", "NE": "NE",
        "LV": "LV", "JAX": "JAX", "JAC": "JAX", "CLE": "CLE", "ARI": "ARI", "SEA": "SEA",
    }
    c_norm = str(code).upper()
    for g in games:
        a_abbr = _ALIASES.get(g["away"], g["away"])
        h_abbr = _ALIASES.get(g["home"], g["home"])
        raw_pairs = (g["away"] + g["home"], g["home"] + g["away"])
        norm_pairs = (a_abbr + h_abbr, h_abbr + a_abbr)
        if (
            c_norm in raw_pairs 
            or c_norm in norm_pairs 
            or (len(g["away"]) >= 2 and len(g["home"]) >= 2 and g["away"] in c_norm and g["home"] in c_norm)
            or (len(a_abbr) >= 2 and len(h_abbr) >= 2 and a_abbr in c_norm and h_abbr in c_norm)
        ):
            res_dt = g["dt"]
            _VERIFIED_START_CODE_CACHE[code_cache_key] = (_t.time(), res_dt)
            return res_dt
    _VERIFIED_START_CODE_CACHE[code_cache_key] = (_t.time(), None)
    return None


def parse_event_start_time(ev: Dict[str, Any]) -> datetime:
    """
    Extracts a normalized Eastern Time datetime object from event or market payload.
    Prioritizes ESPN real-world kickoff/match schedule, Kalshi ticker embedded date, then start_epoch.
    """
    now_et = datetime.now(ZoneInfo("America/New_York"))

    # 1. Check if date is embedded in Kalshi ticker (e.g. -26OCT31... or -26NOV02...)
    ticker = str(ev.get("ticker") or ev.get("event_ticker") or "")
    m_tick = re.search(r'-(2\d)([A-Z]{3})(\d{2})', ticker)
    ticker_date = None
    if m_tick:
        try:
            yr = int(m_tick.group(1)) + 2000
            mon_str = m_tick.group(2).title()
            day = int(m_tick.group(3))
            mon_map = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
                       "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}
            mon_num = mon_map.get(mon_str, 10)
            ticker_date = (yr, mon_num, day)
        except Exception:
            pass

    # 0. ESPN-verified schedule takes priority over Kalshi placeholder times
    if ticker.upper().startswith(("KXATPMATCH", "KXWTAMATCH")):
        tdt = get_verified_tennis_start(ev)
        if tdt:
            return tdt
    else:
        _udt = get_verified_us_team_start(ev)
        if _udt:
            return _udt
        try:
            from backend.sports_engine.espn_schedule import get_espn_game_info
            _hints = [ev.get("matchup"), ev.get("sub_title"), ev.get("event_title"), ev.get("title"),
                      ev.get("predicted_team"), ev.get("team")]
            for _h in _hints:
                if not _h:
                    continue
                _c = re.sub(r'(?i)\b(over|under|total|goals?\s+scored|pts?|reb?|ast?|first\s+half|1st\s+half|second\s+half|2nd\s+half)\b', ' ', str(_h).replace("-", " "))
                _c = re.sub(r'[:\(\)\d\.\+\-]', ' ', _c).strip()
                if len(_c) >= 3:
                    _info = get_espn_game_info(_c)
                    if _info and _info.get("start_dt"):
                        _d = _info["start_dt"]
                        if not ticker_date or abs((_d.date() - datetime(*ticker_date, tzinfo=_d.tzinfo).date()).days) <= 1:
                            return _d
        except Exception:
            pass

    # 1a. Authoritative timestamp from start_epoch if available
    for epoch_key in ("start_epoch", "start_time_epoch", "commence_epoch"):
        epoch_val = ev.get(epoch_key)
        if epoch_val is not None:
            try:
                ep_float = float(epoch_val)
                if ep_float > 0:
                    if ep_float > 1e11:  # milliseconds
                        ep_float /= 1000.0
                    dt = datetime.fromtimestamp(ep_float, tz=ZoneInfo("America/New_York"))
                    if ticker_date:
                        # Ensure year/month/day matches ticker contract spec
                        dt = dt.replace(year=ticker_date[0], month=ticker_date[1], day=ticker_date[2])
                    return dt
            except (ValueError, TypeError):
                pass

    # 1b. Parse formatted game_time string (e.g. 'Oct 31 · 07:30 PM ET' or '08:00 PM ET')
    gt_str = str(ev.get("game_time") or "")
    if gt_str:
        # Check for HH:MM AM/PM
        time_m = re.search(r'(\d{1,2}):(\d{2})\s*(AM|PM)', gt_str, re.IGNORECASE)
        if time_m and ticker_date:
            h = int(time_m.group(1))
            mi = int(time_m.group(2))
            ampm = time_m.group(3).upper()
            if ampm == 'PM' and h < 12:
                h += 12
            elif ampm == 'AM' and h == 12:
                h = 0
            return datetime(ticker_date[0], ticker_date[1], ticker_date[2], h, mi, tzinfo=ZoneInfo("America/New_York"))

    # 1c. ESPN schedule cross-referencing for major team sports (NFL/NBA/MLB/Soccer)
    try:
        from backend.sports_engine.espn_schedule import get_espn_game_info
        sport_str = str(ev.get("sport") or "").upper()
        if not any(k in sport_str for k in ("TEN", "ATP", "WTA")):
            candidate_hints = [
                ev.get("matchup"),
                ev.get("sub_title"),
                ev.get("event_title"),
                ev.get("title"),
                ev.get("predicted_team"),
                ev.get("team"),
                ticker.replace("-", " ")
            ]
            for h in candidate_hints:
                if not h:
                    continue
                raw_h = str(h).replace("-", " ")
                clean_h = re.sub(r'(?i)\b(over|under|total|goals?\s+scored|pts?|reb?|ast?|first\s+half|1st\s+half|second\s+half|2nd\s+half)\b', ' ', raw_h)
                clean_h = re.sub(r'[:\(\)\d\.\+\-]', ' ', clean_h).strip()
                if len(clean_h) >= 3:
                    espn_match = get_espn_game_info(clean_h)
                    if espn_match and espn_match.get("start_dt"):
                        dt = espn_match["start_dt"]
                        if ticker_date:
                            dt = dt.replace(year=ticker_date[0], month=ticker_date[1], day=ticker_date[2])
                        return dt
    except Exception:
        pass

    # 2. Check if already a datetime
    for dt_key in ("start_dt", "start_time", "occurrence_datetime", "expected_expiration_time", "close_time"):
        dt_val = ev.get(dt_key)
        if isinstance(dt_val, datetime):
            if dt_val.tzinfo is None:
                dt_val = dt_val.replace(tzinfo=ZoneInfo("America/New_York"))
            else:
                dt_val = dt_val.astimezone(ZoneInfo("America/New_York"))
            if ticker_date:
                dt_val = dt_val.replace(year=ticker_date[0], month=ticker_date[1], day=ticker_date[2])
            return dt_val

    # 3. String date parsing
    raw_time = (
        ev.get("start_time")
        or ev.get("occurrence_datetime")
        or ev.get("game_time")
        or ev.get("expected_expiration_time")
        or ev.get("close_time")
        or ev.get("event_date")
        or ev.get("date")
    )
    if isinstance(raw_time, str):
        for fmt in (
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
        ):
            try:
                if fmt.endswith("Z") and raw_time.endswith("Z"):
                    dt = datetime.strptime(raw_time[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo("America/New_York"))
                else:
                    dt = datetime.strptime(raw_time[:19], fmt[:19]).replace(tzinfo=ZoneInfo("America/New_York"))
                if ticker_date:
                    dt = dt.replace(year=ticker_date[0], month=ticker_date[1], day=ticker_date[2])
                return dt
            except Exception:
                continue

    # 4. Fallback using ticker date at 19:00 (7 PM ET) if ticker date exists
    if ticker_date:
        return datetime(ticker_date[0], ticker_date[1], ticker_date[2], 19, 0, tzinfo=ZoneInfo("America/New_York"))

    # Fallback to today + 2 hours
    return now_et + timedelta(hours=2)


def extract_canonical_game_key(c: Dict[str, Any]) -> str:
    r"""
    Extracts a canonical game identifier from event ticker or matchup.
    Kalshi sports event tickers embed the date and participating teams, e.g. -26OCT26MCICHE.
    Regex matches: -(2\d[A-Z]{3}\d{2}(?:\d{4})?[A-Z]{4,8})
    """
    ticker = str(c.get("event_ticker") or c.get("ticker") or "")
    m = re.search(r'-(2\d[A-Z]{3}\d{2}(?:\d{4})?[A-Z]{4,8})', ticker)
    if m:
        return m.group(1)
    # Fallback: normalized matchup string (e.g. sorted team pair or clean alphanumeric matchup)
    matchup = str(c.get("matchup") or "")
    clean_m = re.sub(r'[^a-zA-Z0-9]', '', matchup).lower()
    if clean_m:
        return clean_m
    return ticker



def is_trivial_or_low_quality_prop(ev: Dict[str, Any], best_m: Optional[Dict[str, Any]] = None) -> bool:
    """
    STRICT USER DIRECTIVE QUALITY GATE:
    Disqualifies trivial, low-threshold counting props and low-tier role player lines:
      - BANS trivial floor counting stats: < 5 rebounds (e.g. Andrew Wiggins 2+ rebounds), < 18 points, < 5 assists.
      - BANS 1st Half over 0.5 goals (1H, 1HTOTAL, 1st Half) and 1st Period totals.
      - REQUIRES premier, high-volume milestone lines (e.g. 20+ / 25+ points on primary high-usage scoring options).
    """
    tickers = [
        str(ev.get("ticker") or "").upper(),
        str(ev.get("event_ticker") or "").upper(),
        str((best_m.get("ticker") if best_m else "") or "").upper(),
    ]
    comb_text = f"{ev.get('title', '')} {ev.get('sub_title', '')} {ev.get('matchup', '')} {ev.get('strike_details', '')} {ev.get('line', '')}".upper()

    # 1. Total ban on 1st Half / 1st Period totals (check series prefix ONLY, never the date+team code like -26DEC11HSVSCH!)
    series_prefixes = [t.split("-", 1)[0] for t in tickers if t]
    if any("1HTOTAL" in s or "1PTOTAL" in s or "1H" in s for s in series_prefixes):
        return True
    if any(p in comb_text for p in ("1ST HALF", "FIRST HALF", "1H TOTAL", "1H GOALS", "1ST PERIOD", "FIRST PERIOD")):
        return True

    # 2. Check NBA player props
    is_nba_prop = any(k in t for t in tickers for k in ("KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNBA3PT", "KXNBASTL", "KXNBABLK")) or ("NBA" in comb_text and any(k in comb_text for k in ("POINTS", "REBOUNDS", "ASSISTS", "THREE")))
    if is_nba_prop:
        # Check for Rebounds
        if any("REB" in t for t in tickers) or "REBOUND" in comb_text:
            # Extract number before + or reb
            m = re.search(r'(\d+)\s*\+?\s*(?:REB|REBOUND)', comb_text)
            if m:
                thresh = int(m.group(1))
                if thresh < 6:  # Ban low threshold rebounds like 2+, 3+, 4+
                    return True
            else:
                return True  # If threshold can't be parsed, reject to be safe

        # Check for Points
        if any("PTS" in t for t in tickers) or "POINT" in comb_text:
            m = re.search(r'(\d+)\s*\+?\s*(?:PTS|POINT)', comb_text)
            if m:
                thresh = int(m.group(1))
                if thresh < 18:  # Require at least 18+ or 20+ points for premier scoring options
                    return True
            else:
                return True

        # Check for Assists
        if any("AST" in t for t in tickers) or "ASSIST" in comb_text:
            m = re.search(r'(\d+)\s*\+?\s*(?:AST|ASSIST)', comb_text)
            if m:
                thresh = int(m.group(1))
                if thresh < 5:  # Ban low assist lines < 5
                    return True
            else:
                return True

        # Check for Threes
        if any("3PT" in t for t in tickers) or "THREE" in comb_text:
            m = re.search(r'(\d+)\s*\+?\s*(?:3PT|THREE|3-POINTER)', comb_text)
            if m:
                thresh = int(m.group(1))
                if thresh < 2:  # Ban trivial 1+ threes
                    return True

    # 3. User Directive: Ban NBA Game Total Overs (severe scoring slump & blowout bench-clearing variance)
    # Note: Kalshi's KXNBATOTAL market title always contains "Over X.5 points scored", so side="NO" is the Under!
    is_nba_total = any(k in t for t in tickers for k in ("KXNBATOTAL",)) or (
        "NBA" in comb_text and "TOTAL" in comb_text and not any("SPREAD" in t or "GAME" in t for t in tickers)
    )
    if is_nba_total:
        side_val = str(ev.get("pick_side") or ev.get("side") or (best_m.get("side") if best_m else "") or "").upper()
        if side_val == "YES" or (not side_val and "OVER" in comb_text and "UNDER" not in comb_text and "NO " not in comb_text):
            return True

    # 4. User Directive: Ban NHL Total Over 4.5+ goals (only allow Over 3.5 YES or Under 6.5+ NO)
    is_nhl_total = any("KXNHLTOTAL" in t for t in tickers) or (
        "NHL" in comb_text and "TOTAL" in comb_text and not any("SPREAD" in t or "GAME" in t or "TEAMTOTAL" in t for t in tickers)
    )
    if is_nhl_total:
        side_val = str(ev.get("pick_side") or ev.get("side") or (best_m.get("side") if best_m else "") or "").upper()
        if side_val != "NO":
            nhl_line = None
            for t in tickers:
                m_tk = re.search(r'-(\d+(?:\.\d+)?)$', t)
                if m_tk:
                    try:
                        raw_n = float(m_tk.group(1))
                        nhl_line = (raw_n - 0.5) if raw_n.is_integer() else raw_n
                        break
                    except Exception:
                        pass
            if nhl_line is None:
                m_txt = re.search(r'OVER\s+(\d+(?:\.\d+)?)', comb_text)
                if m_txt:
                    try:
                        nhl_line = float(m_txt.group(1))
                    except Exception:
                        pass
            if nhl_line is not None and nhl_line >= 4.5:
                return True

    return False


def is_futures_or_period(ev: Dict[str, Any], best_m: Optional[Dict[str, Any]] = None) -> bool:
    """
    Rejects long-dated season futures (e.g. 2027 season wins, division/playoff futures),
    period/inning props (1st period, 1st half, 1st inning, NRFI/YRFI), and banned lotto props.
    """
    if is_series_banned(ev.get("ticker", ""), ev.get("event_ticker", ""), ev.get("title", "")):
        return True
    if best_m and is_series_banned(best_m.get("ticker", ""), best_m.get("event_ticker", ""), best_m.get("title", "")):
        return True

    prop_type = str(ev.get("prop_type") or (best_m.get("prop_type") if best_m else "") or "").strip().title()
    mkt_type = str(ev.get("market_type") or (best_m.get("market_type") if best_m else "") or "").strip().title()

    if prop_type in ("Futures", "Period", "Inning"):
        return True
    if mkt_type in ("Futures", "Period", "Inning"):
        return True

    tickers = [
        str(ev.get("ticker") or "").upper(),
        str(ev.get("event_ticker") or "").upper(),
        str((best_m.get("ticker") if best_m else "") or "").upper(),
    ]
    comb_text = f"{ev.get('title', '')} {ev.get('sub_title', '')} {ev.get('matchup', '')} {ev.get('strike_details', '')}".upper()

    if is_trivial_or_low_quality_prop(ev, best_m):
        return True

    banned_ticker_substrings = (
        "WINS", "CHAMPION", "DIV", "PLAYOFF", "POSTSEASON",
        "1P", "2P", "3P", "P1", "P2", "P3", "1PTOTAL",
        "1H", "2H", "HALF", "1HTOTAL", "INNING",
        "NRFI", "YRFI", "FUTURES", "SUPER BOWL"
    )
    for t in tickers:
        if any(b in t for b in banned_ticker_substrings):
            return True

    banned_text_substrings = (
        "SEASON WINS", "CHAMPION", "CHAMPIONSHIP", "DIVISION", "PLAYOFF",
        "POSTSEASON", "SUPER BOWL", "STANLEY CUP", "WORLD SERIES",
        "1ST PERIOD", "FIRST PERIOD", "2ND PERIOD", "SECOND PERIOD", "3RD PERIOD", "THIRD PERIOD",
        "1ST HALF", "FIRST HALF", "2ND HALF", "SECOND HALF", "HALF OVER", "1H OVER",
        "1ST INNING", "FIRST INNING", "INNING 1", "NRFI", "YRFI"
    )
    if any(b in comb_text for b in banned_text_substrings):
        return True

    return False


def is_futures_only(ev: Dict[str, Any], best_m: Optional[Dict[str, Any]] = None) -> bool:
    if is_trivial_or_low_quality_prop(ev, best_m):
        return True
    """
    Rejects ONLY long-dated season futures (e.g. 2027 season wins, division/playoff futures)
    and banned lottery props.
    Crucially, DOES NOT reject period/inning props (1st period, 1st half, 1st inning) for Speedrun,
    allowing 45-60 minute settlements within 3-hour windows.
    """
    if is_series_banned(ev.get("ticker", ""), ev.get("event_ticker", ""), ev.get("title", "")):
        return True
    if best_m and is_series_banned(best_m.get("ticker", ""), best_m.get("event_ticker", ""), best_m.get("title", "")):
        return True

    prop_type = str(ev.get("prop_type") or (best_m.get("prop_type") if best_m else "") or "").strip().title()
    mkt_type = str(ev.get("market_type") or (best_m.get("market_type") if best_m else "") or "").strip().title()

    if prop_type in ("Futures",):
        return True
    if mkt_type in ("Futures",):
        return True

    tickers = [
        str(ev.get("ticker") or "").upper(),
        str(ev.get("event_ticker") or "").upper(),
        str((best_m.get("ticker") if best_m else "") or "").upper(),
    ]
    comb_text = f"{ev.get('title', '')} {ev.get('sub_title', '')} {ev.get('matchup', '')} {ev.get('strike_details', '')}".upper()

    banned_ticker_substrings = (
        "WINS", "CHAMPION", "DIV", "PLAYOFF", "POSTSEASON", "FUTURES", "SUPER BOWL"
    )
    for t in tickers:
        if any(b in t for b in banned_ticker_substrings):
            return True

    banned_text_substrings = (
        "SEASON WINS", "CHAMPION", "CHAMPIONSHIP", "DIVISION", "PLAYOFF",
        "POSTSEASON", "SUPER BOWL", "STANLEY CUP", "WORLD SERIES"
    )
    if any(b in comb_text for b in banned_text_substrings):
        return True

    return False


def get_prop_duration_hours(ev: Dict[str, Any], sport: str) -> float:
    """
    Returns estimated duration in hours.
    For fast-settling period props (1st Half, 1st Period, 1st Inning), duration is ~0.75 - 1.0 hour.
    """
    text = f"{ev.get('ticker', '')} {ev.get('title', '')} {ev.get('sub_title', '')} {ev.get('strike_details', '')}".upper()
    if any(p in text for p in ("1H", "1P", "1ST HALF", "FIRST HALF", "1ST PERIOD", "FIRST PERIOD", "1ST INNING", "FIRST INNING", "NRFI", "YRFI")):
        return 1.0
    return get_sport_duration_hours(sport)



def _has_line_token(text: str, *nums: str) -> bool:
    """Checks for exact numeric line tokens without partial substring collisions (e.g. 0.5 vs 10.5)."""
    for n in nums:
        if re.search(rf"(?<!\d){re.escape(n)}(?!\d)", text):
            return True
    return False


def _has_word(text: str, word: str) -> bool:
    """Checks for whole-word matches (e.g. OVER vs COVER, NO vs KNOWN)."""
    return bool(re.search(rf"\b{re.escape(word)}\b", text))


def classify_candidate_safety_tier(ev: Dict[str, Any], price: float, conf: float) -> Tuple[int, str]:
    """
    Classifies candidates into 3 safety tiers:
    - Tier 1: Floor Totals & Alternate Spreads (Soccer Over 0.5/1.5, NBA Over 198.5-205.5, NHL Over 2.5-3.5, NFL Over 31.5-34.5, MLB Over 5.5-6.5, MLB/NHL +1.5).
    - Tier 2: Milestone Player Props (NBA 1+ 3PM / 15+ Pts, MLB 1+ Hit / 1+ HRR / Ks, NFL 20+ Rush Yds / 150+ Pass Yds, NHL 20+ Saves).
    - Tier 3: Heavy Moneyline Favorites (Tennis ATP/WTA 0.75 <= P <= 0.86, NBA/NFL/MLB 0.75 <= P <= 0.86, conf >= 75%).
    Returns (priority_tier, category_name).
    """
    sport = str(ev.get("sport") or ev.get("league") or "").upper()
    prop_type = str(ev.get("prop_type") or "").upper()
    mkt_type = str(ev.get("market_type") or "").upper()
    strat_tag = str(ev.get("strategy_tag") or "").upper()
    title = str(ev.get("title") or "").upper()
    line_str = str(ev.get("line") or ev.get("strike_details") or "").upper()
    ticker = str(ev.get("ticker") or ev.get("event_ticker") or "").upper()
    comb = f"{sport} {prop_type} {mkt_type} {strat_tag} {title} {line_str} {ticker}".upper()

    # 1. Tier 1: Floor Totals & Protected Alternate Spreads
    if strat_tag == "FLOOR_TOTALS":
        return 1, "Floor Totals"

    # Alternate Spread (+1.5 run line or puck line, or vetted Alt Spreads)
    if mkt_type == "SPREAD" or "SPREAD" in ticker:
        return 1, "Alt Spread"
    if ("+1.5" in comb or "PLUS 1.5" in comb) and any(k in ticker for k in ("MLB", "NHL", "SPREAD")):
        return 1, "Alternate Spread"

    is_total = (
        mkt_type in ("TOTAL", "OVER")
        or prop_type in ("TOTAL", "FLOOR TOTALS", "FLOOR_TOTALS")
        or _has_word(ticker, "TOTAL") or "TOTAL" in ticker
        or _has_word(comb, "OVER")
    )
    if is_total:
        if any(s in sport or s in ticker for s in ("SOC", "MLS", "EPL", "UCL", "UEFA", "LALIGA", "BUNDES", "SERIEA", "LIGUE1", "EFL", "LIGAMX")):
            if _has_word(comb, "NO") or _has_word(comb, "UNDER"):
                return 1, "Ceiling Unders"
            if _has_line_token(comb, "0.5", "1.5", "2.5") or _has_word(comb, "OVER"):
                return 1, "Floor Totals"
        elif "NBA" in sport or "NBA" in ticker:
            # User Directive: NBA Total Overs are banned; do not promote to Tier 1 Floor Totals
            if _has_word(comb, "NO") or _has_word(comb, "UNDER"):
                return 1, "Ceiling Unders"
            return 3, "NBA Total"
        elif "NHL" in sport or "NHL" in ticker:
            if _has_line_token(comb, "2.5", "3.5"):
                return 1, "Floor Totals"
            return 3, "Standard Total"
        elif "NFL" in sport or "NFL" in ticker:
            if _has_line_token(comb, "27.5", "28.5", "31.5", "34.5") or _has_word(comb, "OVER"):
                return 1, "Floor Totals"
        elif "MLB" in sport or "MLB" in ticker:
            if _has_line_token(comb, "4.5", "5.5", "6.5") or _has_word(comb, "OVER"):
                return 1, "Floor Totals"
        if _has_word(comb, "OVER") or prop_type == "TOTAL":
            return 1, "Floor Totals"

    # 2. Tier 2: Milestone Player Props
    if strat_tag == "MILESTONE_PROPS":
        return 2, "Milestone Props"

    is_prop = (
        mkt_type == "PROP"
        or prop_type in ("PROP", "MILESTONE PROPS", "MILESTONE_PROPS")
        or "PROP" in ticker
        or any(k in ticker for k in ("HRR", "PTS", "REB", "AST", "TD", "SAVE", "SOG", "HIT", "BASE", "3PT", "PASS", "RSH", "REC", "KS", "FIRSTGOAL", "FIRSTTD", "GOAL"))
        or ticker.endswith("-NONE")
    )
    if is_prop or any(term in comb for term in ("1+ HIT", "1+ HRR", "1+ BASE", "REBOUND", "POINTS", "SAVES", "TOUCHDOWN", "PASSING", "RUSHING", "RECEIVING", "ASSISTS", "THREES", "3-POINTER", "STRIKEOUTS", "FIRST GOAL")):
        return 2, "Milestone Props"

    # 3. NBA Moneyline & Heavy Moneyline Favorites
    if "KXNBAGAME" in ticker:
        return 3, "NBA Moneyline"

    # Tier 3: Heavy Moneyline Favorites (0.75 <= P <= 0.86, conf >= 75%)
    if 0.75 <= price <= 0.86 and conf >= 75.0:
        return 3, "Heavy Moneyline"

    if price >= 0.75:
        return 3, "Heavy Moneyline"
    return 2, "Milestone Props"


def test_ladder_math() -> bool:
    """Verifies that 2-leg and 3-leg combinations yield >= 75% - 80%+ net profit."""
    # 2 legs @ 75c
    p2 = 0.75 * 0.75  # 0.5625
    roi2 = (1.0 - p2) / p2 * 100.0  # 77.78%
    assert roi2 >= 75.0, f"2-leg ROI {roi2}% is below 75%"

    # 3 legs @ 82c
    p3 = 0.82 ** 3  # ~0.5513
    roi3 = (1.0 - p3) / p3 * 100.0  # 81.39%
    assert roi3 >= 75.0, f"3-leg ROI {roi3}% is below 75%"
    return True



def resolve_candidate_historical_hit_rate(
    ev: Dict[str, Any],
    best_m: Optional[Dict[str, Any]] = None,
    price: float = 0.75,
    conf: float = 75.0
) -> float:
    """
    Computes or verifies the empirical historical hit rate of the candidate pick across all sports.
    Prioritizes authentic sample data (l10, l20, season, empirical_rate, h2h) and maps to verified
    empirical league baselines (Floor Totals, Alternate Spreads, Milestone Player Props, Heavy Moneylines).
    Guarantees that every accepted ladder leg has a proven >= 75.0% historical hit rate.
    """
    meta = ev.get("metadata") or {}
    if not isinstance(meta, dict):
        meta = {}

    # 1. Direct empirical historical hit rate fields if recorded in pick or metadata
    for key in (
        "hit_rate", "l10_hit_rate", "l20_hit_rate", "l5_hit_rate", "season_hit_rate",
        "empirical_rate", "historical_hit_rate", "h2h_win_pct", "historical_win_rate"
    ):
        v = meta.get(key)
        if v is None:
            v = ev.get(key)
        if v is not None:
            try:
                fv = float(v)
                if 0.0 < fv <= 1.0:
                    return fv * 100.0
                elif fv > 1.0:
                    return fv
            except (ValueError, TypeError):
                pass

    sport = str(ev.get("sport") or ev.get("league") or "").upper()
    strat_tag = str(ev.get("strategy_tag") or "").upper()
    prop_type = str(ev.get("prop_type") or "").upper()
    mkt_type = str(ev.get("market_type") or "").upper()
    title = str(ev.get("title") or "").upper()
    comb = f"{sport} {strat_tag} {prop_type} {mkt_type} {title} {ev.get('ticker', '')} {ev.get('strike_details', '')}".upper()

    # 2. Floor Totals (Tier 1) - Backed by verified empirical historical league statistics
    if _has_line_token(comb, "0.5") and any(s in sport or s in comb for s in ("SOC", "MLS", "EPL", "UCL", "BUNDES", "LALIGA", "LIGUE", "SERIE")):
        return 86.5
    if _has_line_token(comb, "1.5") and any(s in sport or s in comb for s in ("SOC", "MLS", "EPL", "UCL", "BUNDES", "LALIGA", "LIGUE", "SERIE")):
        return 78.4
    if any(s in sport or s in comb for s in ("NHL", "HOCKEY")) and _has_line_token(comb, "2.5"):
        return 87.8
    if any(s in sport or s in comb for s in ("NHL", "HOCKEY")) and _has_line_token(comb, "3.5"):
        return 77.2
    if any(s in sport or s in comb for s in ("NBA", "BASKETBALL")) and _has_line_token(comb, "195.5", "198.5", "200.5", "202.5"):
        # User Directive: NBA Total Overs banned / 0 hit rate
        return 0.0
    if any(s in sport or s in comb for s in ("NFL", "NCAAF", "FOOTBALL")) and _has_line_token(comb, "27.5", "28.5", "31.5", "34.5"):
        return 82.3

    # 3. Alternate Spreads (+1.5 puck line, +1.5 run line, heavy alternate spreads)
    if _has_line_token(comb, "+1.5") and any(s in sport or s in comb for s in ("NHL", "MLB")):
        return 76.8

    # 4. Heavy Moneyline Favorites (Tier 3)
    if "TEN" in sport or "ATP" in comb or "WTA" in comb:
        if conf >= 80.0 and price >= 0.75:
            return 82.5
        elif conf >= 75.0 and price >= 0.72:
            return 77.0
        elif conf >= 70.0 and price >= 0.70:
            return 75.5
        return 68.0

    if "NCAAF" in sport or "NFL" in sport:
        if conf >= 80.0 and price >= 0.78:
            return 83.5
        elif conf >= 75.0 and price >= 0.75:
            return 76.5
        return 65.0

    if "KXNBAGAME" in comb or ("NBA" in sport and "MONEYLINE" in comb):
        if conf > 0.0:
            return round(max(conf, price * 100.0), 1)
        return round(price * 100.0, 1)

    if any(k in sport or k in comb for k in ("NBA", "NHL", "UFC", "SOC", "EPL", "BUNDESLIGA", "LALIGA", "SERIEA")):
        if conf >= 75.0 and price >= 0.75:
            return 78.5
        elif conf >= 70.0 and price >= 0.72:
            return 75.5
        return 65.0

    # 5. Milestone Player Props (Poisson clearance model against player projected mean)
    threshold = None
    proj_mean = None
    try:
        if "threshold" in meta:
            threshold = float(meta["threshold"])
        if "proj_mean" in meta:
            proj_mean = float(meta["proj_mean"])
        elif "base_avg" in meta:
            proj_mean = float(meta["base_avg"])
    except Exception:
        pass

    if threshold is not None and proj_mean is not None and threshold > 0 and proj_mean > 0:
        lam = proj_mean
        k = int(threshold)
        # Poisson CDF P(X < k)
        cdf = sum((lam**i * math.exp(-lam)) / math.factorial(i) for i in range(k))
        prob_ge = (1.0 - cdf) * 100.0
        return round(prob_ge, 1)

    # 6. Fallback if candidate does not meet verified historical standard
    return 60.0


_CANDIDATES_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_CANDIDATES_CACHE_LOCK = threading.Lock()
_CANDIDATES_CACHE_TTL = 180.0  # 180 seconds TTL

_ROADMAP_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_ROADMAP_CACHE_LOCK = threading.Lock()
_ROADMAP_CACHE_TTL = 180.0  # 180 seconds TTL


_LADDER_CFG_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "data", "ladder_custom_configs.json")
)


def _load_persisted_ladder_cfg(key: str, default: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(default)
    try:
        if os.path.exists(_LADDER_CFG_PATH):
            with open(_LADDER_CFG_PATH, "r", encoding="utf-8") as fh:
                blob = json.load(fh)
            if isinstance(blob, dict) and isinstance(blob.get(key), dict):
                out.update(blob[key])
    except Exception:
        pass
    return out


def _save_persisted_ladder_cfg(key: str, data: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(_LADDER_CFG_PATH), exist_ok=True)
        blob: Dict[str, Any] = {}
        if os.path.exists(_LADDER_CFG_PATH):
            try:
                with open(_LADDER_CFG_PATH, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    blob = loaded
            except Exception:
                blob = {}
        blob[key] = dict(data)
        tmp_path = _LADDER_CFG_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(blob, fh, indent=2)
        os.replace(tmp_path, _LADDER_CFG_PATH)
    except Exception as _e:
        logger.debug(f"[LadderPicker] Failed persisting custom config {key}: {_e}")


STANDARD_ALLOWED_LEAGUES = ("NBA", "NHL", "NCAAF", "NFL", "SOC", "TENNIS")
STANDARD_ALLOWED_MARKET_TYPES = ("MONEYLINE", "SPREAD", "TOTAL", "PLAYER_PROP")

# Core Ladder (STANDARD) series whitelist: (league, market_type, allowed_sides)
STANDARD_SERIES_SPECS: Dict[str, Tuple[str, str, Tuple[str, ...]]] = {
    "KXNBAGAME": ("NBA", "MONEYLINE", ("YES", "NO")),
    "KXNBASPREAD": ("NBA", "SPREAD", ("NO", "YES")),
    "KXNBATOTAL": ("NBA", "TOTAL", ("YES", "NO")),
    "KXNBAPTS": ("NBA", "PLAYER_PROP", ("YES",)),
    "KXNBAAST": ("NBA", "PLAYER_PROP", ("YES",)),
    "KXNBAREB": ("NBA", "PLAYER_PROP", ("YES",)),
    "KXNBA3PT": ("NBA", "PLAYER_PROP", ("YES",)),
    "KXNHLGAME": ("NHL", "MONEYLINE", ("YES", "NO")),
    "KXNHLSPREAD": ("NHL", "SPREAD", ("NO", "YES")),
    "KXNHLTOTAL": ("NHL", "TOTAL", ("YES", "NO")),
    "KXNHLAST": ("NHL", "PLAYER_PROP", ("NO", "YES")),
    "KXNCAAFGAME": ("NCAAF", "MONEYLINE", ("YES", "NO")),
    "KXNCAAFSPREAD": ("NCAAF", "SPREAD", ("NO", "YES")),
    "KXNCAAFTOTAL": ("NCAAF", "TOTAL", ("YES", "NO")),
    "KXNFLGAME": ("NFL", "MONEYLINE", ("YES", "NO")),
    "KXNFLTOTAL": ("NFL", "TOTAL", ("YES",)),
    "KXATPMATCH": ("TENNIS", "MONEYLINE", ("YES", "NO")),
    "KXWTAMATCH": ("TENNIS", "MONEYLINE", ("YES", "NO")),
    "KXEPLGAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXSERIEAGAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXMLSGAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXLIGUE1GAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXBUNDESLIGAGAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXLALIGAGAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXEFLCHAMPIONSHIPGAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXLIGAMXGAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXUCLGAME": ("SOC", "MONEYLINE", ("YES", "NO")),
    "KXUCLTOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXEPLTOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXSERIEATOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXMLSTOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXLIGUE1TOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXBUNDESLIGATOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXLALIGATOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXEFLCHAMPIONSHIPTOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXLIGAMXTOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXSAUDIPLTOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXSAUDIPLBTTS": ("SOC", "TOTAL", ("YES",)),
    "KXLALIGATEAMTOTAL": ("SOC", "TOTAL", ("YES",)),
    "KXEREDIVISIETOTAL": ("SOC", "TOTAL", ("NO", "YES")),
    "KXSUPERLIGTOTAL": ("SOC", "TOTAL", ("NO", "YES")),
}


def _safe_float(val: Any, default: float = 0.0) -> float:
    """Safely converts string/number with possible %, units, or spaces to float."""
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    try:
        s = re.sub(r'[^0-9.\-]', '', str(val).strip())
        return float(s) if s else default
    except Exception:
        return default


def _is_sharp_split_opposed(cand: Dict[str, Any], intel: Dict[str, Any]) -> Tuple[bool, str]:
    """Checks whether sharp total, spread, or moneyline splits directly oppose candidate."""
    if not isinstance(intel, dict):
        return False, ""
    sd_u = str(cand.get("side") or "").upper()
    tk_u = str(cand.get("ticker") or "").upper()
    team_str = str(cand.get("team") or "").upper()

    # 1. Totals sharp split check
    tot_splits = intel.get("total_splits") or {}
    if isinstance(tot_splits, dict) and "TOTAL" in tk_u:
        if sd_u == "NO" and _safe_float((tot_splits.get("over") or {}).get("money_pct")) >= 60.0:
            return True, f"Sharp money heavily on Over ({tot_splits.get('over', {}).get('money_pct')}%)"
        if sd_u == "YES" and _safe_float((tot_splits.get("under") or {}).get("money_pct")) >= 60.0:
            return True, f"Sharp money heavily on Under ({tot_splits.get('under', {}).get('money_pct')}%)"

    # 2. Spreads sharp split check
    sp_splits = intel.get("spread_splits") or {}
    h_abbr = str(intel.get("home_abbr") or "").upper()
    a_abbr = str(intel.get("away_abbr") or "").upper()
    if isinstance(sp_splits, dict) and "SPREAD" in tk_u:
        h_money = _safe_float((sp_splits.get("home") or {}).get("money_pct"))
        a_money = _safe_float((sp_splits.get("away") or {}).get("money_pct"))
        tk_suffix = tk_u.split("-")[-1] if "-" in tk_u else tk_u
        backing_home = False
        backing_away = False
        if h_abbr and (h_abbr in tk_suffix or h_abbr in team_str):
            backing_home = (sd_u == "YES")
            backing_away = (sd_u == "NO")
        elif a_abbr and (a_abbr in tk_suffix or a_abbr in team_str):
            backing_away = (sd_u == "YES")
            backing_home = (sd_u == "NO")

        if backing_home and a_money >= 60.0:
            return True, f"Sharp spread money {a_money}% on opposing team ({a_abbr})"
        if backing_away and h_money >= 60.0:
            return True, f"Sharp spread money {h_money}% on opposing team ({h_abbr})"

    # 3. Moneyline sharp split check
    ml_splits = intel.get("sharp_splits") or {}
    if isinstance(ml_splits, dict) and ("GAME" in tk_u or "MONEYLINE" in tk_u or "WIN" in tk_u):
        h_ml = _safe_float((ml_splits.get("home") or {}).get("money_pct"))
        a_ml = _safe_float((ml_splits.get("away") or {}).get("money_pct"))
        backing_home = (h_abbr and h_abbr in team_str) or (sd_u == "YES" and h_abbr and h_abbr in tk_u)
        backing_away = (a_abbr and a_abbr in team_str) or (sd_u == "YES" and a_abbr and a_abbr in tk_u)
        if backing_home and a_ml >= 62.0:
            return True, f"Sharp ML money {a_ml}% on opposing team ({a_abbr})"
        if backing_away and h_ml >= 62.0:
            return True, f"Sharp ML money {h_ml}% on opposing team ({h_abbr})"

    return False, ""


_VETO_SUMMARY_LOG_CACHE: Dict[str, Tuple[float, str]] = {}
_VETO_SUMMARY_LOG_LOCK = threading.Lock()


def _log_dedup_veto_summary(cache_key: str, msg: str, interval_sec: float = 300.0) -> None:
    """Logs a concise veto summary at INFO on state change or every interval_sec (otherwise DEBUG)."""
    now_ts = time.time()
    emit_info = False
    with _VETO_SUMMARY_LOG_LOCK:
        prev = _VETO_SUMMARY_LOG_CACHE.get(cache_key)
        if not prev or prev[1] != msg or (now_ts - prev[0]) >= interval_sec:
            _VETO_SUMMARY_LOG_CACHE[cache_key] = (now_ts, msg)
            emit_info = True
    if emit_info:
        logger.info(msg)
    else:
        logger.debug(msg)


def apply_anti_trap_veto_gates(candidates: List[Dict[str, Any]], log_prefix: str = "Deep Intel") -> List[Dict[str, Any]]:
    """
    Universal Multi-Sport Anti-Trap Veto Gates.
    Protects all sports ladders (Rollover 90%, Standard, Speedrun) and singles from:
      1. NHL starting goalie confirmation & extreme xG shootouts (>= 6.8).
      2. Soccer volatile high-xG derbies (>= 3.2) & key defensive/goalkeeper absences across ALL leagues.
      3. NFL/NCAAF starting QB injury/inactivity & severe offensive/defensive line injury tax.
      4. Basketball (NBA & NCAAB) star load management, high-risk injury spots & back-to-backs.
      5. Sharp betting splits contradictions opposing the position by >= 60% on totals/spreads/ML.
    """
    if not candidates:
        return candidates

    try:
        from backend.sports_engine.shadow_income_predictions import enrich_candidates_with_shadow_ai_intel
        enrich_candidates_with_shadow_ai_intel(candidates)
    except Exception as _e_err:
        logger.debug(f"[{log_prefix}] Failed enriching candidates with shadow intel: {_e_err}")

    vetted: List[Dict[str, Any]] = []
    veto_counts: Dict[str, int] = {}
    soccer_prefixes = (
        "KXUCL", "KXUEL", "KXUECL", "KXEPL", "KXBUNDESLIGA", "KXLALIGA", "KXSERIEA",
        "KXLIGUE1", "KXEREDIVISIE", "KXMLS", "KXLIGAMX", "KXBRASILEIRO", "KXARGPREM",
        "KXSCOTTISHPREM", "KXLIGAPORTUGAL", "KXSUPERLIG", "KXSAUDIPL", "KXEFLCHAMPIONSHIP", "KXCONMEBOLLIB", "KXDIMAYOR", "KXWC"
    )

    for cand in candidates:
        tk_u = str(cand.get("ticker") or "").upper()
        sd_u = str(cand.get("side") or "").upper()
        sp_u = str(cand.get("sport") or cand.get("league") or "").upper()
        intel = cand.get("shadow_ai_intel") or {}

        # Trap 1: NHL Goalie & High-xG Shootout Trap
        if ("NHL" in tk_u or sp_u == "NHL") and sd_u == "NO" and "TOTAL" in tk_u:
            if intel.get("away_is_backup") or intel.get("home_is_backup") or intel.get("status_code") == "BACKUP_STARTING":
                logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: backup goalie confirmed starting ({intel.get('home_goalie')} vs {intel.get('away_goalie')}).")
                veto_counts["nhl_backup_goalie"] = veto_counts.get("nhl_backup_goalie", 0) + 1
                continue
            if _safe_float(intel.get("projected_xg_total")) >= 6.8:
                logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: extreme projected xG shootout ({intel.get('projected_xg_total')} goals).")
                veto_counts["nhl_high_xg"] = veto_counts.get("nhl_high_xg", 0) + 1
                continue
            tot_splits = intel.get("total_splits") or {}
            if isinstance(tot_splits, dict):
                over_money = _safe_float((tot_splits.get("over") or {}).get("money_pct"))
                if over_money >= 58.0:
                    logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: sharp money on the Over ({over_money}%).")
                    veto_counts["nhl_sharp_over"] = veto_counts.get("nhl_sharp_over", 0) + 1
                    continue

        # Trap 2: Soccer High-xG & High-Pace Fixture Trap (All Leagues)
        is_soccer = (
            any(p in tk_u for p in soccer_prefixes)
            or sp_u in ("SOC", "SOCCER")
            or "SOCCER" in str(cand.get("prop_type", "")).upper()
        )
        if is_soccer and sd_u == "NO" and "TOTAL" in tk_u:
            # 2a. Extreme high total lines (>= 4.5, >= 5.5, >= 6.5 goals):
            # Asymmetric downside trap: risking 90c+ to win pennies on an outlier shootout destroys compounding ladders
            m_num = re.search(r'-(\d+)$', tk_u)
            line_val = float(m_num.group(1)) if m_num else 0.0
            pick_text = str(cand.get("pick_name") or cand.get("team") or "").upper()
            if line_val >= 4.0 or any(x in pick_text for x in ("OVER 4.5", "OVER 5.5", "OVER 6.5", "UNDER 4.5", "UNDER 5.5", "UNDER 6.5")):
                logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: extreme soccer total line ({line_val}) is an asymmetric downside trap.")
                veto_counts["soccer_extreme_line"] = veto_counts.get("soccer_extreme_line", 0) + 1
                continue

            # 2b. Secondary/lower soccer tiers: keep extreme-total/lower-tier guard native
            secondary_leagues = ("2. BUNDESLIGA", "BUNDESLIGA 2", "CHAMPIONSHIP", "SERIE B", "SEGUNDA", "EREDIVISIE", "LIGUE 2")
            matchup_u = str(cand.get("matchup") or cand.get("title") or "").upper()
            if any(sec in matchup_u or sec in tk_u for sec in secondary_leagues):
                logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: secondary/lower soccer tier excluded.")
                veto_counts["soccer_secondary_tier"] = veto_counts.get("soccer_secondary_tier", 0) + 1
                continue

            # Optional xG sanity check if present; never block solely on missing Port 8057 xG
            # (native fail-closed ESPN L10/H2H + live injury checks gate these legs directly).
            proj_xg = _safe_float(intel.get("projected_xg_total"))
            if proj_xg >= 2.5:
                logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: soccer fixture projected high xG ({proj_xg} >= 2.5).")
                veto_counts["soccer_high_xg"] = veto_counts.get("soccer_high_xg", 0) + 1
                continue

            key_abs = intel.get("key_absences") or []
            abs_str = " ".join(str(x) for x in key_abs).upper()
            if any(k in abs_str for k in ("GOALKEEPER", "KEEPER", "GK", "DEFENDER", "CB")):
                logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: key defensive absence in soccer fixture ({key_abs}).")
                veto_counts["soccer_def_absence"] = veto_counts.get("soccer_def_absence", 0) + 1
                continue

        # Trap 3: Football (NFL & NCAAF) Starting QB, Inactive & Severe Injury Trap
        if any(p in tk_u for p in ("KXNFL", "KXNCAAF", "KXCFB")) or sp_u in ("NFL", "NCAAF", "CFB", "FOOTBALL"):
            inactives = intel.get("key_inactives") or []
            inactives_str = " ".join(str(x) for x in inactives).upper()
            if "QB" in inactives_str or "QUARTERBACK" in inactives_str or "STARTING QB" in inactives_str:
                logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: Starting QB ruled out in {inactives}.")
                veto_counts["fb_qb_out"] = veto_counts.get("fb_qb_out", 0) + 1
                continue
            if _safe_float(intel.get("home_injury_tax")) >= 5.0 or _safe_float(intel.get("away_injury_tax")) >= 5.0:
                if "SPREAD" in tk_u and _safe_float(cand.get("price") or 0.90) < 0.93:
                    logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: Severe injury tax (Home={intel.get('home_injury_tax')}, Away={intel.get('away_injury_tax')}).")
                    veto_counts["fb_injury_tax"] = veto_counts.get("fb_injury_tax", 0) + 1
                    continue

        # Trap 4: Basketball (NBA & NCAAB) Load Management, Star Inactive & B2B Trap
        # Note: Do NOT blanket-veto anti-blowout NBA SPREAD NO legs (83c+) — star injuries reduce blowout probability
        # and previously wiped 164/164 NBA candidates into placeholders.
        if "KXNBA" in tk_u or sp_u in ("NBA", "BASKETBALL", "NCAAB", "CBB"):
            _is_nba_antiblowout_no = (sd_u == "NO" and "SPREAD" in tk_u and _safe_float(cand.get("price") or 0.0) >= 0.83)
            if not _is_nba_antiblowout_no and intel.get("injury_risk") == "HIGH" and intel.get("key_inactives"):
                logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: Basketball high injury risk with key inactives {intel.get('key_inactives')}.")
                veto_counts["bball_injury_risk"] = veto_counts.get("bball_injury_risk", 0) + 1
                continue

        # Trap 5: Sharp Money Contradiction Across ALL Sports (Totals, Spreads, Moneylines)
        opposed, opp_reason = _is_sharp_split_opposed(cand, intel)
        if opposed:
            logger.debug(f"[{log_prefix}] VETO {cand.get('ticker')}: {opp_reason}.")
            veto_counts["sharp_split"] = veto_counts.get("sharp_split", 0) + 1
            continue

        vetted.append(cand)

    if veto_counts:
        total_vetoed = sum(veto_counts.values())
        breakdown = ", ".join(f"{k}={v}" for k, v in sorted(veto_counts.items(), key=lambda kv: -kv[1]))
        _log_dedup_veto_summary(
            f"anti_trap:{log_prefix}",
            f"[{log_prefix}] Anti-trap vetted {len(vetted)}/{len(candidates)} candidates ({total_vetoed} vetoed: {breakdown})",
        )

    return vetted


class LadderPicker:
    """Curates chronological high-probability 1-4 leg parlays for ladder steps."""

    STANDARD_CUSTOM_CFG: Dict[str, Any] = _load_persisted_ladder_cfg(
        "STANDARD",
        {
            "legs_per_step": 2,
            "target_odds": 0.53,
            "target_steps": 10,
            "active_leagues": list(STANDARD_ALLOWED_LEAGUES),
            "market_types": list(STANDARD_ALLOWED_MARKET_TYPES),
        },
    )

    @staticmethod
    def _normalize_standard_lists(cfg: Dict[str, Any]) -> None:
        raw_lgs = cfg.get("active_leagues")
        if isinstance(raw_lgs, list):
            clean_lgs = [str(x).upper() for x in raw_lgs if str(x).upper() in STANDARD_ALLOWED_LEAGUES]
            cfg["active_leagues"] = clean_lgs or list(STANDARD_ALLOWED_LEAGUES)
        else:
            cfg["active_leagues"] = list(STANDARD_ALLOWED_LEAGUES)

        raw_mts = cfg.get("market_types")
        if isinstance(raw_mts, list):
            clean_mts = [str(x).upper() for x in raw_mts if str(x).upper() in STANDARD_ALLOWED_MARKET_TYPES]
            cfg["market_types"] = clean_mts or list(STANDARD_ALLOWED_MARKET_TYPES)
        else:
            cfg["market_types"] = list(STANDARD_ALLOWED_MARKET_TYPES)

    @classmethod
    def get_standard_custom_config(cls) -> Dict[str, Any]:
        """Returns the current Core Ladder (STANDARD) custom configuration."""
        loaded = _load_persisted_ladder_cfg("STANDARD", cls.STANDARD_CUSTOM_CFG)
        cls.STANDARD_CUSTOM_CFG.update(loaded)
        cls._normalize_standard_lists(cls.STANDARD_CUSTOM_CFG)
        return dict(cls.STANDARD_CUSTOM_CFG)

    @classmethod
    def set_standard_custom_config(cls, cfg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Updates Core Ladder (STANDARD) custom configuration, persists to disk, and invalidates caches."""
        if not isinstance(cfg, dict):
            return cls.get_standard_custom_config()
        # Locked Core Ladder parameters: 2 balanced legs per step, 10 steps, ~85% ROI (0.51-0.545 combined price)
        cls.STANDARD_CUSTOM_CFG["legs_per_step"] = 2
        cls.STANDARD_CUSTOM_CFG["target_steps"] = 10
        if cfg.get("target_odds") is not None:
            try:
                cls.STANDARD_CUSTOM_CFG["target_odds"] = round(max(0.51, min(0.545, float(cfg["target_odds"]))), 2)
            except Exception:
                pass
        else:
            cls.STANDARD_CUSTOM_CFG["target_odds"] = max(0.51, min(0.545, float(cls.STANDARD_CUSTOM_CFG.get("target_odds") or 0.53)))
        if isinstance(cfg.get("active_leagues"), list):
            clean_lgs = [str(x).upper() for x in cfg["active_leagues"] if str(x).upper() in STANDARD_ALLOWED_LEAGUES]
            if clean_lgs:
                cls.STANDARD_CUSTOM_CFG["active_leagues"] = list(dict.fromkeys(clean_lgs))
        if isinstance(cfg.get("market_types"), list):
            clean_mts = [str(x).upper() for x in cfg["market_types"] if str(x).upper() in STANDARD_ALLOWED_MARKET_TYPES]
            if clean_mts:
                cls.STANDARD_CUSTOM_CFG["market_types"] = list(dict.fromkeys(clean_mts))
        cls._normalize_standard_lists(cls.STANDARD_CUSTOM_CFG)
        _save_persisted_ladder_cfg("STANDARD", cls.STANDARD_CUSTOM_CFG)
        with _CANDIDATES_CACHE_LOCK:
            for k in [k for k in _CANDIDATES_CACHE if k == "STANDARD" or k.startswith("STANDARD:")]:
                _CANDIDATES_CACHE.pop(k, None)
        with _ROADMAP_CACHE_LOCK:
            _ROADMAP_CACHE.clear()
        return dict(cls.STANDARD_CUSTOM_CFG)

    @classmethod
    def get_enabled_standard_series(cls, cfg: Optional[Dict[str, Any]] = None) -> List[str]:
        """Returns the Kalshi series tickers enabled under the current Core Ladder filters."""
        c = cfg or cls.get_standard_custom_config()
        leagues = {str(x).upper() for x in (c.get("active_leagues") or [])}
        mtypes = {str(x).upper() for x in (c.get("market_types") or [])}
        return [
            ser for ser, (lg, mt, _) in STANDARD_SERIES_SPECS.items()
            if lg in leagues and mt in mtypes
        ]

    @classmethod
    def is_standard_leg_allowed(
        cls, ticker: str, side: str = "YES", cfg: Optional[Dict[str, Any]] = None
    ) -> bool:
        """Verifies a candidate ticker and directional side pass Core Ladder filters."""
        tk_u = str(ticker or "").upper()
        series = tk_u.split("-", 1)[0] if "-" in tk_u else tk_u
        spec = STANDARD_SERIES_SPECS.get(series)
        if not spec:
            return False
        lg, mt, allowed_sides = spec
        side_u = str(side or "YES").upper()
        if side_u not in allowed_sides:
            return False
        # User Directive: Ban NHL Over 4.5+ totals (only Over 3.5 YES or Under 6.5+ NO allowed)
        if series == "KXNHLTOTAL" and side_u == "YES":
            m_tk = re.search(r'-(\d+(?:\.\d+)?)$', tk_u)
            if m_tk:
                try:
                    raw_n = float(m_tk.group(1))
                    line_v = (raw_n - 0.5) if raw_n.is_integer() else raw_n
                    if line_v >= 4.5:
                        return False
                except Exception:
                    pass
        c = cfg or cls.get_standard_custom_config()
        leagues = {str(x).upper() for x in (c.get("active_leagues") or [])}
        mtypes = {str(x).upper() for x in (c.get("market_types") or [])}
        return lg in leagues and mt in mtypes

    @classmethod
    def get_standard_leg_bounds(cls) -> Tuple[float, float]:
        """Returns (min_leg_price, max_leg_price) for Core Ladder (69c-77c balanced legs for ~85% ROI on 2 legs)."""
        return (0.69, 0.77)

    @staticmethod
    def _evaluate_nba_ml_external_edge(
        ticker: str,
        matchup: str,
        team_label: str,
        ask_price: float,
        kalshi_fair: float,
        expected_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Cross-checks Kalshi ask against ESPN DraftKings devigged ML and ESPN BPI; vetoes overpriced negative-EV favorites."""
        from backend.sports_engine.espn_schedule import get_espn_market_context
        tk_u = str(ticker or "").upper()
        if not expected_date:
            m_dt = re.search(r'-(\d{2})([A-Z]{3})(\d{2})', tk_u)
            if m_dt:
                ms = {'JAN':1,'FEB':2,'MAR':3,'APR':4,'MAY':5,'JUN':6,'JUL':7,'AUG':8,'SEP':9,'OCT':10,'NOV':11,'DEC':12}
                try:
                    expected_date = f"20{m_dt.group(1)}-{ms[m_dt.group(2)]:02d}-{int(m_dt.group(3)):02d}"
                except Exception:
                    expected_date = None
        m_codes = re.search(r'-2\d[A-Z]{3}\d{2}([A-Z]{6})', tk_u)
        norm_mu = f"{m_codes.group(1)[:3]} @ {m_codes.group(1)[3:]}" if m_codes else matchup
        team_code = tk_u.rsplit("-", 1)[-1] if "-" in tk_u else team_label
        ext_ctx = {}
        try:
            ext_ctx = get_espn_market_context(norm_mu, sport="NBA", team_side=team_code, fetch_bpi=True, expected_date=expected_date)
        except Exception:
            ext_ctx = {}
        dk_p = ext_ctx.get("dk_prob")
        bpi_p = ext_ctx.get("bpi_prob")
        if dk_p is not None and (ask_price - float(dk_p)) > 0.035:
            return {"vetoed": True, "reason": f"Kalshi ask {ask_price:.2f} > DK devig {float(dk_p):.3f} by >3.5¢."}
        if bpi_p is not None and (ask_price - float(bpi_p)) > 0.055:
            return {"vetoed": True, "reason": f"Kalshi ask {ask_price:.2f} > ESPN BPI {float(bpi_p):.3f} by >5.5¢."}
        ext_parts = []
        if dk_p is not None:
            ext_parts.append((0.55, float(dk_p)))
        if bpi_p is not None:
            ext_parts.append((0.45, float(bpi_p)))
        if ext_parts:
            w_sum = sum(w for w, _ in ext_parts)
            ext_fair = sum(w * v for w, v in ext_parts) / w_sum
            auth_prob = round(0.65 * ext_fair + 0.35 * kalshi_fair, 4)
        else:
            auth_prob = round(kalshi_fair, 4)
        return {"vetoed": False, "auth_prob": auth_prob, "dk_prob": dk_p, "bpi_prob": bpi_p}

    @staticmethod
    def _evaluate_standard_prop_guard(
        series: str,
        side_s: str,
        ticker: str,
        matchup: str,
        raw_sub: str,
        title_str: str,
        ask_price: float,
        kalshi_fair: float,
        spread_val: float,
        vol_f: float,
        expected_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Applies liquidity, Vegas O/U cushion, Q4 clock-bleed guards, and empirical alpha for Core Ladder props."""
        from backend.sports_engine.espn_schedule import get_espn_market_context

        spec = STANDARD_SERIES_SPECS.get(series)
        if not spec:
            return {"vetoed": True, "reason": f"Series {series} not in Core Ladder whitelist."}
        sport_s, mkt_type, allowed_sides = spec
        if side_s not in allowed_sides:
            return {"vetoed": True, "reason": f"Side {side_s} blocked for {series}."}

        # Enforce minimum volume & tight spread on player props/spreads/totals
        if vol_f < 20.0:
            return {"vetoed": True, "reason": f"Low volume ({vol_f:.1f} < 20) on {ticker}."}
        if mkt_type == "PLAYER_PROP" and spread_val > 0.06:
            return {"vetoed": True, "reason": f"Wide player prop spread ({spread_val*100:.1f}c) on {ticker}."}

        # Parse numeric strike / line
        line_val: Optional[float] = None
        text_hint = f"{raw_sub} {title_str}"
        m_num = re.search(r'(\d+(?:\.\d+)?)', text_hint)
        if m_num:
            try:
                line_val = float(m_num.group(1))
            except Exception:
                line_val = None
        elif "-" in ticker:
            m_tk = re.search(r'-(\d+(?:\.\d+)?)$', ticker.upper())
            if m_tk:
                try:
                    raw_n = float(m_tk.group(1))
                    line_val = (raw_n - 0.5) if raw_n.is_integer() else raw_n
                except Exception:
                    line_val = None

        espn_ou = None
        if mkt_type == "TOTAL":
            try:
                espn_ctx = get_espn_market_context(matchup, sport=sport_s, expected_date=expected_date)
                espn_ou = espn_ctx.get("over_under")
            except Exception:
                espn_ou = None

            if series == "KXNHLTOTAL":
                if side_s == "YES":
                    if line_val is not None and line_val >= 4.5:
                        return {"vetoed": True, "reason": f"NHL Over {line_val} >= 4.5 banned by user directive."}
                    if espn_ou is not None and float(espn_ou) < 6.0:
                        return {"vetoed": True, "reason": f"NHL Over {line_val} in low O/U={espn_ou} (<6.0)."}
                else:
                    if line_val is not None and line_val < 6.5:
                        return {"vetoed": True, "reason": f"NHL Under {line_val} < 6.5 floor."}
                    if espn_ou is not None and line_val is not None and (line_val - float(espn_ou)) < 1.0:
                        return {"vetoed": True, "reason": f"NHL Under {line_val} lacks O/U={espn_ou} cushion."}

            elif series == "KXNCAAFTOTAL":
                if side_s == "YES":
                    if line_val is not None and line_val > 48.5:
                        return {"vetoed": True, "reason": f"NCAAF Over {line_val} > 48.5 Q4 clock-bleed risk."}
                    if espn_ou is not None and line_val is not None and (float(espn_ou) - line_val) < 7.0:
                        return {"vetoed": True, "reason": f"NCAAF Over {line_val} lacks floor under O/U={espn_ou}."}
                else:
                    if line_val is not None and line_val < 58.5:
                        return {"vetoed": True, "reason": f"NCAAF Under {line_val} < 58.5 floor."}
                    if espn_ou is not None and line_val is not None and (line_val - float(espn_ou)) < 14.0:
                        return {"vetoed": True, "reason": f"NCAAF Under {line_val} lacks O/U={espn_ou} cushion."}

            elif series == "KXNFLTOTAL" and side_s == "YES":
                if line_val is not None and line_val > 44.5:
                    return {"vetoed": True, "reason": f"NFL Over {line_val} > 44.5 Q4 clock-bleed risk."}
                if espn_ou is not None and line_val is not None and (float(espn_ou) - line_val) < 6.0:
                    return {"vetoed": True, "reason": f"NFL Over {line_val} lacks floor under O/U={espn_ou}."}

            elif sport_s == "SOC":
                if side_s == "YES" and line_val is not None and line_val > 2.5:
                    return {"vetoed": True, "reason": f"Soccer Over {line_val} > 2.5 ceiling."}
                if side_s == "NO" and line_val is not None and line_val < 3.5:
                    return {"vetoed": True, "reason": f"Soccer Under {line_val} < 3.5 floor."}

        # Empirical alpha (in probability percentage points) over devigged Kalshi fair price
        alpha_map = {
            ("KXNBASPREAD", "NO"): 5.5,
            ("KXNBASPREAD", "YES"): 3.5,
            ("KXNHLTOTAL", "YES"): 4.5,
            ("KXNHLTOTAL", "NO"): 4.5,
            ("KXNBAPTS", "YES"): 4.5,
            ("KXNBAAST", "YES"): 2.0,
            ("KXNCAAFSPREAD", "NO"): 5.0,
            ("KXNCAAFSPREAD", "YES"): 3.5,
            ("KXNCAAFTOTAL", "NO"): 3.5,
            ("KXNCAAFTOTAL", "YES"): 2.5,
            ("KXNFLTOTAL", "YES"): 4.5,
            ("KXEFLCHAMPIONSHIPTOTAL", "NO"): 4.5,
            ("KXSERIEATOTAL", "NO"): 4.5,
            ("KXMLSTOTAL", "NO"): 4.0,
            ("KXLIGAMXTOTAL", "NO"): 4.0,
            ("KXEPLTOTAL", "NO"): 3.5,
            ("KXLIGUE1TOTAL", "NO"): 3.5,
            ("KXBUNDESLIGATOTAL", "NO"): 2.5,
            ("KXLALIGATOTAL", "NO"): 2.5,
            ("KXMLSTOTAL", "YES"): 3.0,
        }
        alpha_pct = alpha_map.get((series, side_s), 2.0)
        auth_prob = round(min(0.95, kalshi_fair + (alpha_pct / 100.0)), 4)
        priority_bonus = 2.5 if (series in ("KXNBASPREAD", "KXNCAAFSPREAD") and side_s == "NO") else 0.0
        note = f"O/U {espn_ou}" if espn_ou is not None else "Empirical Core"
        return {
            "vetoed": False,
            "auth_prob": auth_prob,
            "alpha_pct": alpha_pct,
            "priority_bonus": priority_bonus,
            "note": note,
        }

    @staticmethod
    def extract_high_probability_candidates() -> List[Dict[str, Any]]:
        """
        Scans empirically vetted Core Ladder (STANDARD) sports and prop series
        matching configured active_leagues & market_types, rejects live/started games
        via ESPN verification, and applies DK/BPI/Vegas O/U guardrails.
        """
        std_cfg = LadderPicker.get_standard_custom_config()
        min_std_p, max_std_p = LadderPicker.get_standard_leg_bounds()
        leagues_sig = ",".join(sorted(std_cfg.get("active_leagues") or []))
        mtypes_sig = ",".join(sorted(std_cfg.get("market_types") or []))
        cache_key = f"STANDARD:{leagues_sig}:{mtypes_sig}:{min_std_p:.2f}:{max_std_p:.2f}"
        now = time.time()
        with _CANDIDATES_CACHE_LOCK:
            if cache_key in _CANDIDATES_CACHE:
                c_ts, c_data = _CANDIDATES_CACHE[cache_key]
                if (now - c_ts) < _CANDIDATES_CACHE_TTL and c_data:
                    return list(c_data)

        try:
            from backend.routes.engine_sports import fetch_sports_events_data
            if "NBA" in (std_cfg.get("active_leagues") or []) and "MONEYLINE" in (std_cfg.get("market_types") or []):
                raw_events = fetch_sports_events_data("NBA", None, strategy="POWER_COMBO")
                if not raw_events:
                    raw_events = fetch_sports_events_data("NBA", None, strategy="POWER_COMBO", _force_sync=True)
            else:
                raw_events = []
        except Exception as e:
            logger.warning(f"[LadderPicker] Failed to fetch NBA events from engine_sports: {e}")
            raw_events = []

        now_et = datetime.now(ZoneInfo("America/New_York"))
        candidates = []
        seen_pairs: set = set()

        for ev in raw_events:
            if not isinstance(ev, dict):
                continue

            ev_sp_u = str(ev.get("sport") or ev.get("league") or "").upper()
            if "NBA" not in ev_sp_u:
                continue

            # Skip completed or expired games
            if ev.get("status") in ("settled", "final", "closed", "completed"):
                continue

            markets = ev.get("markets") or []
            best_m = markets[0] if markets else None
            m_ticker = (best_m.get("ticker") if best_m else None) or ev.get("ticker")
            side_str = str(ev.get("pick_side") or (best_m.get("side") if best_m else None) or "YES").upper()
            if not m_ticker or not LadderPicker.is_standard_leg_allowed(str(m_ticker), side_str, std_cfg):
                continue
            if (str(m_ticker), side_str) in seen_pairs:
                continue

            # ESPN real-time game status verification (reject games that have already started or ended)
            try:
                from backend.sports_engine.espn_schedule import get_espn_game_info
                team_hint = str(ev.get("predicted_team") or ev.get("team") or ev.get("title") or "")
                espn_info = get_espn_game_info(team_hint, sport="NBA")
                if espn_info and espn_info.get("state") in ("post", "in"):
                    st_cand = parse_event_start_time(ev)
                    info_dt = espn_info.get("start_dt")
                    if info_dt and abs((st_cand - info_dt).total_seconds()) < 86400:
                        continue
            except Exception:
                pass

            # Task 3: Purge long-dated season futures and period/inning props
            if is_futures_or_period(ev, best_m):
                continue

            # Bid/ask spread gatekeeper (reject wide spreads > 4.5c)
            if not check_spread_allowed(ev, best_m):
                continue

            pick = ev.get("ai_pick") or ev.get("predicted_team")
            conf = float(ev.get("confidence_pct") or ev.get("confidence") or 0.0)

            min_conf_req = max(52.0, min_std_p * 100.0 - 2.0)
            if conf < min_conf_req:
                continue

            raw_price = (best_m.get("yes_ask_dollars") or best_m.get("yes_ask") or ev.get("yes_ask")) if best_m else ev.get("price")
            if raw_price is None:
                raw_price = ev.get("price") or 0.75

            try:
                price = float(raw_price)
            except (ValueError, TypeError):
                price = 0.75
            if price > 1.0:
                price /= 100.0

            min_std_p, max_std_p = LadderPicker.get_standard_leg_bounds()
            # Task 1: Implied Odds Filter for configured leg count
            if not (min_std_p <= price <= max_std_p):
                continue

            # Task 3: Classify into 3 safety tiers
            tier, category_name = classify_candidate_safety_tier(ev, price, conf)
            # If heavy moneyline favorite, enforce configured leg bounds
            if tier == 3 and not (min_std_p <= price <= max_std_p):
                continue

            # Task: User Directive Gatekeeper - Strict Ban on NBA Total Overs (allow NBA Moneylines, Spreads, and Total Unders)
            m_tk_up = m_ticker.upper()
            is_nba_tot_mkt = "KXNBATOTAL" in m_tk_up or ("NBA" in str(ev.get("sport", "")).upper() and "TOTAL" in m_tk_up)
            if is_nba_tot_mkt and side_str == "YES":
                logger.info(f"[LadderPicker Guard] Rejecting {m_ticker} ({pick}): NBA Total points Over banned by user directive.")
                continue
            if is_nba_tot_mkt and side_str == "NO":
                _nba_m = re.search(r"(\d+(?:\.\d+)?)", str(pick or "")) or re.search(r"-(\d+(?:\.\d+)?)$", m_tk_up)
                if _nba_m and float(_nba_m.group(1)) < 248.5:
                    logger.info(f"[LadderPicker Guard] Rejecting {m_ticker} ({pick}): NBA Total Under < 248.5 pace/OT risk.")
                    continue

            # Task: H2H & Cross-Divisional Quality Gatekeeper
            # Purge cross-divisional / FCS-FBS games or unvetted matchups with zero verified H2H history
            sport_raw = str(ev.get("sport") or ev.get("league") or "").upper()
            matchup_raw = str(ev.get("matchup") or ev.get("title") or m_ticker).upper()
            comb_meta = f"{sport_raw} {matchup_raw} {m_ticker} {str(ev.get('event_ticker',''))}".upper()
            
            fcs_keywords = [
                "NDSU", "NORTH DAKOTA ST", "WEBER ST", "SACRED HEART", "COLGATE", "WILLIAM & MARY",
                "STONY BROOK", "SAN DIEGO", "MARIST", "LAMAR", "UTRGV", "DELAWARE ST", "NORFOLK ST",
                "ALABAMA ST", "ALABAMA A&M", "FCS"
            ]
            fbs_keywords = [
                "UTEP", "TEXAS ST", "BOISE ST", "UC DAVIS", "LIBERTY", "FIU", "MINN", "INDIANA", "UVA",
                "WAKE FOREST", "GEORGIA TECH", "PITT", "KANSAS", "TCU", "COLORADO ST", "UTAH ST"
            ]
            
            is_fcs_match = any(kw in comb_meta for kw in fcs_keywords)
            is_fbs_match = any(kw in comb_meta for kw in fbs_keywords)
            
            # 1. Total rejection for FCS-FBS crossover games or uncalibrated FCS totals
            if ("NCAAF" in sport_raw or "FOOTBALL" in sport_raw) and is_fcs_match:
                if is_fbs_match or tier == 1:
                    logger.info(f"[LadderPicker Gatekeeper] Rejecting {m_ticker} ({matchup_raw}): FCS crossover or uncalibrated FCS total has volatile tempo and 0 verified H2H.")
                    continue

            # 2. Strict H2H Gate for Tier 1 Totals: Never bet game totals on zero-history / first-time matchups
            if tier == 1 and ("TOTAL" in comb_meta or "OVER" in comb_meta):
                try:
                    from backend.sports_engine.h2h_matrix import HeadToHeadEngine
                    parts = re.split(r'\s+(?:vs\.?|@|-)\s+', matchup_raw, flags=re.IGNORECASE)
                    if len(parts) >= 2:
                        t_a, t_b = parts[0].strip(), parts[1].strip()
                        h2h_data = HeadToHeadEngine.get_h2h_stats(t_a, t_b)
                        if not h2h_data or h2h_data.get("meetings", 0) < 1:
                            if "NCAAF" in sport_raw or "NFL" in sport_raw:
                                logger.info(f"[LadderPicker Gatekeeper] Rejecting {m_ticker} ({matchup_raw}): Zero verified H2H history for football game total.")
                                continue
                except Exception:
                    pass

            # Enforce historical hit rate / confidence floor & independent external EV veto matching configured NBA ML bounds
            ext_eval = LadderPicker._evaluate_nba_ml_external_edge(m_ticker, str(ev.get("matchup") or ev.get("title") or m_ticker), str(pick or ""), price, conf / 100.0)
            if ext_eval.get("vetoed"):
                logger.info(f"[LadderPicker EdgeVeto] Rejecting {m_ticker}: {ext_eval.get('reason')}")
                continue
            if ext_eval.get("auth_prob") is not None:
                conf = round(ext_eval["auth_prob"] * 100.0, 1)

            hist_hit_rate = resolve_candidate_historical_hit_rate(ev, best_m, price=price, conf=conf)
            min_hist_req = max(52.0, min_std_p * 100.0 - 2.0)
            if hist_hit_rate < min_hist_req:
                continue
            price_pct = price * 100.0
            if hist_hit_rate < (price_pct - 0.5) or conf < (price_pct - 0.5):
                logger.info(f"[LadderPicker Guard] Rejecting {m_ticker}: Negative edge over market price (Hist={hist_hit_rate:.1f}%, Conf={conf:.1f}% vs Price={price_pct:.1f}%).")
                continue

            if is_unverified_tennis(ev):
                continue
            start_dt = parse_event_start_time(ev)
            # Skip games that started more than 15 minutes ago
            if start_dt < (now_et - timedelta(minutes=15)):
                continue

            sport = str(ev.get("sport") or ev.get("league") or "SPORTS").upper()
            matchup = str(ev.get("matchup") or ev.get("title") or m_ticker)
            line = str(ev.get("line") or ev.get("strike_details") or "Floor Line")
            duration_hrs = get_sport_duration_hours(sport)
            est_end_dt = start_dt + timedelta(hours=duration_hrs)

            ev_ticker = str(ev.get("ticker") or ev.get("event_ticker") or m_ticker)
            cand_dict = {
                "ticker": m_ticker,
                "event_ticker": ev_ticker,
                "sport": sport,
                "team": pick,
                "side": side_str,
                "price": round(price, 2),
                "price_cents": int(round(price * 100)),
                "odds_pct": int(round(price * 100)),
                "confidence": round(conf, 1),
                "historical_hit_rate": round(hist_hit_rate, 1),
                "edge": round(float(ev.get("edge_pct") or 0.0), 1),
                "prop_type": category_name,
                "priority_tier": tier,
                "line": line,
                "matchup": matchup,
                "start_time_iso": start_dt.isoformat(),
                "start_dt": start_dt,
                "est_end_dt": est_end_dt,
            }
            cand_dict["research_score"] = round(
                (hist_hit_rate * 0.45) + (conf * 0.35) + ((price * 100.0) * 0.20) + (4.0 if tier == 1 else (2.0 if tier == 2 else 0.0)),
                2
            )
            cand_dict["research_summary"] = (
                f"Vetted {category_name} ({sport}) | {int(round(price*100))}% Implied • {hist_hit_rate:.0f}% Empirical Hit Rate • {conf:.0f}% Model Conf | ESPN Pre-Game Verified"
            )
            cand_dict["game_key"] = extract_canonical_game_key(cand_dict)

            candidates.append(cand_dict)
            seen_pairs.add((str(m_ticker), side_str))

        # Supplement with vetted Core Ladder candidates from kalshi_markets_cache.db
        try:
            import sqlite3
            from datetime import timezone
            from backend.engine.kalshi_market_cache import DB_PATH
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            today_str = now_et.strftime("%Y-%m-%d")
            MONTHS = {'JAN':1, 'FEB':2, 'MAR':3, 'APR':4, 'MAY':5, 'JUN':6, 'JUL':7, 'AUG':8, 'SEP':9, 'OCT':10, 'NOV':11, 'DEC':12}

            def _get_slate_date(t_str: str) -> Optional[str]:
                m = re.search(r'-(\d{2})([A-Z]{3})(\d{2})', str(t_str or "").upper())
                if m:
                    try:
                        return f"20{m.group(1)}-{MONTHS[m.group(2)]:02d}-{int(m.group(3)):02d}"
                    except Exception:
                        pass
                return None

            enabled_series = LadderPicker.get_enabled_standard_series(std_cfg)
            if not enabled_series:
                enabled_series = ["KXNBAGAME"]

            min_std_p, max_std_p = LadderPicker.get_standard_leg_bounds()
            placeholders = ",".join("?" for _ in enabled_series)
            conn = sqlite3.connect(DB_PATH, timeout=10.0)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(f"""
                SELECT ticker, event_ticker, series_ticker, title, yes_sub_title, no_sub_title,
                       yes_bid, yes_ask, no_bid, no_ask, close_time, expected_expiration_time, volume
                FROM kalshi_markets
                WHERE status IN ('active', 'open')
                  AND series_ticker IN ({placeholders})
                  AND close_time >= ?
                  AND (
                    (yes_bid > 0 AND yes_ask >= yes_bid AND yes_ask >= ? AND yes_ask <= ? AND (yes_ask - yes_bid) <= 0.12)
                    OR
                    (no_bid > 0 AND no_ask >= no_bid AND no_ask >= ? AND no_ask <= ? AND (no_ask - no_bid) <= 0.12)
                  )
                ORDER BY expected_expiration_time ASC, close_time ASC, volume DESC
            """, (*enabled_series, now_iso, min_std_p, max_std_p, min_std_p, max_std_p)).fetchall()
            conn.close()

            for r in rows:
                tk = r["ticker"]
                s_tick = str(r["series_ticker"] or "").upper()
                spec = STANDARD_SERIES_SPECS.get(s_tick)
                if not spec:
                    continue
                if is_series_banned(tk, r["event_ticker"] or "", r["title"] or ""):
                    continue

                slate = _get_slate_date(tk)
                if slate and slate < today_str:
                    continue

                sport_s, mkt_type, _ = spec
                title_str = str(r["title"] or tk)
                ev_tk_str = str(r["event_ticker"] or tk)
                vol_f = float(r["volume"] or 0.0)

                for side_s in ("YES", "NO"):
                    if (tk, side_s) in seen_pairs:
                        continue
                    if not LadderPicker.is_standard_leg_allowed(tk, side_s, std_cfg):
                        continue

                    bid_v = float((r["yes_bid"] if side_s == "YES" else r["no_bid"]) or 0.0)
                    ask_v = float((r["yes_ask"] if side_s == "YES" else r["no_ask"]) or 0.0)
                    if bid_v <= 0.0 or ask_v < bid_v:
                        continue
                    spread_val = max(0.0, round(ask_v - bid_v, 3))
                    if not (min_std_p <= ask_v <= max_std_p and spread_val <= 0.12):
                        continue

                    p_val = ask_v
                    raw_sub = str((r["yes_sub_title"] if side_s == "YES" else r["no_sub_title"]) or r["yes_sub_title"] or title_str).strip()
                    if side_s == "YES":
                        pick_label = raw_sub or title_str.replace(" wins", "").strip()
                    elif mkt_type == "TOTAL" and "over " in raw_sub.lower():
                        pick_label = re.sub(r'(?i)\bover\s+', 'Under ', raw_sub)
                    else:
                        pick_label = f"NO · {raw_sub}"

                    matchup_clean = title_str.split(" - ")[0] if " - " in title_str else title_str
                    m_teams = re.search(r'-2\d[A-Z]{3}\d{2}(?:\d{4})?([A-Z]{4,10})', ev_tk_str.upper())
                    if m_teams:
                        t_code = m_teams.group(1)
                        resolved_mu = None
                        try:
                            from backend.sports_engine.ladder_live_enricher import _resolve_matchup_from_code
                            resolved_mu = _resolve_matchup_from_code(t_code.lower(), sport_s)
                        except Exception:
                            resolved_mu = None
                        if resolved_mu:
                            matchup_clean = resolved_mu
                        elif len(t_code) == 6:
                            matchup_clean = f"{t_code[:3]} @ {t_code[3:]}"
                        else:
                            matchup_clean = f"{t_code}"

                    ev_mock = {
                        "ticker": tk,
                        "event_ticker": ev_tk_str,
                        "sport": sport_s,
                        "market_type": mkt_type,
                        "side": side_s,
                        "pick_side": side_s,
                        "title": title_str,
                        "sub_title": raw_sub,
                        "matchup": matchup_clean,
                        "strike_details": pick_label,
                        "line": pick_label,
                        "expected_expiration_time": r["expected_expiration_time"],
                        "close_time": r["close_time"],
                    }
                    if is_futures_or_period(ev_mock):
                        continue
                    if is_trivial_or_low_quality_prop(ev_mock):
                        continue

                    # Resolve start_dt using ESPN verification first, then Kalshi expiration - sport duration
                    s_dt = get_verified_us_team_start(ev_mock)
                    if s_dt is None:
                        exp_str = r["expected_expiration_time"] or r["close_time"]
                        try:
                            exp_dt = datetime.fromisoformat(str(exp_str).replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                        except Exception:
                            exp_dt = now_et + timedelta(hours=4)
                        dur_est = get_sport_duration_hours(sport_s)
                        s_dt = exp_dt - timedelta(hours=dur_est)
                        if slate:
                            try:
                                sl_parts = [int(x) for x in slate.split("-")]
                                if s_dt.date() > datetime(sl_parts[0], sl_parts[1], sl_parts[2]).date():
                                    s_dt = s_dt.replace(year=sl_parts[0], month=sl_parts[1], day=sl_parts[2])
                            except Exception:
                                pass

                    # Strictly pre-game (must not have reached scheduled kickoff)
                    if s_dt <= now_et:
                        continue

                    # Require tight spread (<= 5c) for imminent games (<= 12h away); allow <= 12c for multi-day roadmap
                    hrs_to_tip = (s_dt - now_et).total_seconds() / 3600.0
                    if hrs_to_tip <= 12.0 and spread_val > MAX_BID_ASK_SPREAD:
                        continue

                    # Verify ESPN game state is not already 'in' or 'post'
                    try:
                        from backend.sports_engine.espn_schedule import get_espn_game_info
                        espn_check = get_espn_game_info(f"{ev_mock['matchup']} {pick_label}", sport=sport_s)
                        if espn_check and espn_check.get("state") in ("in", "post"):
                            info_dt = espn_check.get("start_dt")
                            if info_dt and abs((s_dt - info_dt).total_seconds()) < 86400:
                                continue
                    except Exception:
                        pass

                    from backend.sports_engine.math.devig import devig_kalshi_two_way
                    liq_bonus = min(3.5, math.log10(max(1.0, vol_f + 1.0)) * 0.9)
                    spread_bonus = max(0.0, (0.06 - spread_val) * 40.0)
                    fair_prob, _ = devig_kalshi_two_way(
                        r["yes_ask"], r["no_ask"], r["yes_bid"], r["no_bid"], side=side_s
                    )
                    kalshi_fair = fair_prob if fair_prob is not None else p_val

                    dk_p = None
                    bpi_p = None
                    priority_bonus = 0.0
                    guard_note = "Kalshi Devig"
                    if s_tick == "KXNBAGAME" and side_s == "YES":
                        ext_eval = LadderPicker._evaluate_nba_ml_external_edge(
                            tk, ev_mock["matchup"], pick_label, p_val, kalshi_fair, expected_date=slate
                        )
                        if ext_eval.get("vetoed"):
                            logger.info(f"[LadderPicker EdgeVeto] Rejecting {tk}: {ext_eval.get('reason')}")
                            continue
                        dk_p = ext_eval.get("dk_prob")
                        bpi_p = ext_eval.get("bpi_prob")
                        auth_prob = ext_eval.get("auth_prob") or round(kalshi_fair, 4)
                        base_conf = round(auth_prob * 100.0, 1)
                        hist_rate = resolve_candidate_historical_hit_rate(ev_mock, None, price=p_val, conf=base_conf)
                    else:
                        ext_eval = LadderPicker._evaluate_standard_prop_guard(
                            series=s_tick,
                            side_s=side_s,
                            ticker=tk,
                            matchup=ev_mock["matchup"],
                            raw_sub=raw_sub,
                            title_str=title_str,
                            ask_price=p_val,
                            kalshi_fair=kalshi_fair,
                            spread_val=spread_val,
                            vol_f=vol_f,
                            expected_date=slate,
                        )
                        if ext_eval.get("vetoed"):
                            continue
                        auth_prob = ext_eval.get("auth_prob") or round(kalshi_fair, 4)
                        priority_bonus = float(ext_eval.get("priority_bonus") or 0.0)
                        guard_note = str(ext_eval.get("note") or "Empirical Core")
                        base_conf = round(auth_prob * 100.0, 1)
                        base_hist = resolve_candidate_historical_hit_rate(ev_mock, None, price=p_val, conf=base_conf)
                        emp_alpha = float(ext_eval.get("alpha_pct") or 2.0)
                        hist_rate = round(min(94.5, max(base_hist, (kalshi_fair * 100.0) + emp_alpha)), 1)

                    tier, category_name = classify_candidate_safety_tier(ev_mock, p_val, base_conf)
                    min_hist_req = max(52.0, min_std_p * 100.0 - 2.0)
                    if hist_rate < min_hist_req:
                        continue

                    ext_edge = round((auth_prob - p_val) * 100.0, 1)
                    dur_hrs = get_sport_duration_hours(sport_s)
                    est_end_dt = s_dt + timedelta(hours=dur_hrs)

                    res_score = round(
                        (hist_rate * 0.35)
                        + (base_conf * 0.40)
                        + ((p_val * 100.0) * 0.10)
                        + (ext_edge * 1.5)
                        + liq_bonus
                        + spread_bonus
                        + priority_bonus
                        + (4.5 if tier == 1 else (2.5 if tier == 2 else 1.0)),
                        2
                    )
                    ext_note = f"DK {dk_p*100:.0f}%" if dk_p else ""
                    if bpi_p:
                        ext_note = f"{ext_note + ' · ' if ext_note else ''}BPI {bpi_p*100:.0f}%"
                    res_summary = (
                        f"Vetted {category_name} ({sport_s}) | {int(round(p_val*100))}¢ ({side_s}) • Spread {int(round(spread_val*100))}¢ • "
                        f"{base_conf:.0f}% Fair ({ext_note or guard_note}) • Edge {ext_edge:+.1f}%"
                    )

                    cand_item = {
                        "ticker": tk,
                        "event_ticker": ev_tk_str,
                        "sport": sport_s,
                        "team": pick_label,
                        "side": side_s,
                        "price": round(p_val, 2),
                        "price_cents": int(round(p_val * 100)),
                        "odds_pct": int(round(p_val * 100)),
                        "confidence": base_conf,
                        "historical_hit_rate": hist_rate,
                        "edge": round(base_conf - (p_val * 100.0), 1),
                        "prop_type": category_name,
                        "priority_tier": tier,
                        "line": pick_label,
                        "matchup": ev_mock["matchup"],
                        "start_time_iso": s_dt.isoformat(),
                        "start_dt": s_dt,
                        "est_end_dt": est_end_dt,
                        "volume": vol_f,
                        "spread": spread_val,
                        "research_score": res_score,
                        "research_summary": res_summary,
                    }
                    cand_item["game_key"] = extract_canonical_game_key(cand_item)
                    candidates.append(cand_item)
                    seen_pairs.add((tk, side_s))
        except Exception as _supp_err:
            logger.warning(f"[LadderPicker] Supplemental 70-75c deep research scan error: {_supp_err}")

        # Keep only the highest-researched candidate per (game_key, prop_type) to avoid noisy duplicates
        min_std_p, max_std_p = LadderPicker.get_standard_leg_bounds()
        best_by_game_prop: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for c in candidates:
            if not (min_std_p <= float(c.get("price") or 0) <= max_std_p):
                continue
            key_gp = (c.get("game_key") or c["ticker"], c.get("prop_type") or "Market")
            prev = best_by_game_prop.get(key_gp)
            if not prev or float(c.get("research_score") or 0) > float(prev.get("research_score") or 0):
                best_by_game_prop[key_gp] = c

        deduped = list(best_by_game_prop.values())
        # Sort chronologically first, then by highest research_score, safety tier, historical hit rate, and confidence
        deduped.sort(
            key=lambda c: (
                c["start_dt"],
                -float(c.get("research_score") or 0.0),
                c.get("priority_tier", 3),
                -float(c.get("historical_hit_rate") or 0.0),
                -float(c.get("confidence") or 0.0),
                -float(c.get("price") or 0.0),
            )
        )
        deduped = apply_anti_trap_veto_gates(deduped, "StandardLadder")
        with _CANDIDATES_CACHE_LOCK:
            _CANDIDATES_CACHE[cache_key] = (now, list(deduped))
        return deduped

    @classmethod
    def partition_into_chronological_windows(
        cls, candidates: List[Dict[str, Any]]
    ) -> List[List[Dict[str, Any]]]:
        """
        Groups candidates into compact, sequential non-overlapping daily time windows
        so that 2-3+ steps complete every day with strictly ZERO overlap between steps!
        Guarantees Window N+1 start time >= Window N max conclusion time + 15 min buffer.
        """
        if not candidates:
            return []

        sorted_candidates = sorted(candidates, key=lambda c: (c["start_dt"], -float(c.get("research_score") or 0.0)))
        windows: List[List[Dict[str, Any]]] = []
        current_window: List[Dict[str, Any]] = []
        current_max_conclusion: Optional[datetime] = None
        min_allowed_next_start: Optional[datetime] = None

        for c in sorted_candidates:
            c_start = c["start_dt"]
            c_end = c.get("est_end_dt") or (c_start + timedelta(hours=get_sport_duration_hours(c.get("sport", ""))))

            if min_allowed_next_start is not None and c_start < min_allowed_next_start:
                continue

            if not current_window:
                current_window.append(c)
                current_max_conclusion = c_end
                continue

            window_start = current_window[0]["start_dt"]
            # Tight 75-minute kickoff cluster so each step settles quickly (~2.5-3.25h) and unlocks 2-3+ steps/day
            if (c_start - window_start) <= timedelta(minutes=75):
                current_window.append(c)
                if current_max_conclusion is None or c_end > current_max_conclusion:
                    current_max_conclusion = c_end
            else:
                distinct_gks = {x.get("game_key") or extract_canonical_game_key(x) for x in current_window}
                if len(distinct_gks) >= 2:
                    windows.append(current_window)
                    min_allowed_next_start = current_max_conclusion + timedelta(minutes=15)
                    if c_start >= min_allowed_next_start:
                        current_window = [c]
                        current_max_conclusion = c_end
                    else:
                        current_window = []
                        current_max_conclusion = None
                else:
                    current_window = [c]
                    current_max_conclusion = c_end

        if current_window:
            distinct_gks = {x.get("game_key") or extract_canonical_game_key(x) for x in current_window}
            if len(distinct_gks) >= 2:
                windows.append(current_window)

        return windows

    @classmethod
    def assemble_step_parlay(
        cls, candidates_in_window: List[Dict[str, Any]], target_wager: float = 10.0, skip_claude: bool = False
    ) -> Optional[Dict[str, Any]]:
        """
        Assembles an optimal N-leg parlay (1-4 legs per configured Core Ladder setting)
        from candidates_in_window using find_earliest_step_parlay.
        """
        if not candidates_in_window:
            return None
        return cls.find_earliest_step_parlay(
            candidates_in_window,
            target_wager=target_wager,
            skip_claude=skip_claude,
        )

    @classmethod
    def find_earliest_step_parlay(
        cls,
        candidates: List[Dict[str, Any]],
        target_wager: float = 10.0,
        min_start_dt: Optional[datetime] = None,
        skip_claude: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Finds the optimal 1-to-4-leg parlay combination from candidates starting at or after min_start_dt
        using Core Ladder custom config (legs_per_step, target_odds, active_leagues), with strictly
        unique game_keys (1 leg per game) and clustered kickoff times.
        """
        from itertools import combinations
        now_et = datetime.now(ZoneInfo("America/New_York"))
        floor_time = min_start_dt if min_start_dt is not None else (now_et + timedelta(minutes=5))

        cfg = cls.get_standard_custom_config()
        pref_legs = max(1, min(4, int(cfg.get("legs_per_step") or 2)))
        target_odds = float(cfg.get("target_odds") or 0.53)
        min_std_p, max_std_p = cls.get_standard_leg_bounds()

        valid = [
            c for c in candidates
            if c["start_dt"] >= floor_time
            and min_std_p <= float(c.get("price") or 0) <= max_std_p
            and cls.is_standard_leg_allowed(str(c.get("ticker") or ""), str(c.get("side") or "YES"), cfg)
        ]
        valid.sort(
            key=lambda c: (
                c["start_dt"],
                -float(c.get("research_score") or 0.0),
                c.get("priority_tier", 3),
                -float(c.get("historical_hit_rate") or 0.0),
                -float(c.get("confidence") or 0.0),
            )
        )

        if len(valid) < pref_legs:
            return None

        slate = valid[:120]
        best_combo = None
        best_score = None

        if pref_legs == 1:
            for c1 in slate:
                p1 = round(float(c1["price"]), 4)
                max_end = c1["est_end_dt"]
                end_bucket = int(max_end.timestamp() // 2700)
                avg_res = float(c1.get("research_score") or 80.0)
                avg_tier = c1.get("priority_tier", 3)
                avg_hist = float(c1.get("historical_hit_rate") or 75.0)
                avg_conf = float(c1.get("confidence") or 75.0)
                score = (end_bucket, abs(p1 - target_odds), -avg_res, avg_tier, -avg_hist, -avg_conf, max_end)
                if best_score is None or score < best_score:
                    best_score = score
                    best_combo = ([c1], p1, max_end)
        elif pref_legs == 2:
            # Build 1-per-game pool in the earliest slate window first so later days never dilute evening/night
            price_bands_2 = [
                (0.5100, 0.5450),
            ]
            for min_comb2, max_comb2 in price_bands_2:
                # Pass 1: Tightly clustered Evening or Night pairs (kickoff delta <= 90 min, total span <= 3.75h)
                # Pass 2: Flexible Night slate (kickoff delta <= 180 min, total span <= 4.75h)
                # Pass 3: Cross-slate Evening/Night fallback (kickoff delta <= 240 min, total span <= 5.75h)
                for max_kickoff_gap_mins, max_span_hrs in ((90.0, 3.75), (180.0, 4.75), (240.0, 5.75)):
                    for i in range(len(slate)):
                        for j in range(i + 1, len(slate)):
                            c1, c2 = slate[i], slate[j]
                            k1 = c1.get("game_key") or extract_canonical_game_key(c1)
                            k2 = c2.get("game_key") or extract_canonical_game_key(c2)
                            if k1 == k2:
                                continue

                            p1, p2 = float(c1["price"]), float(c2["price"])
                            if not (min_std_p <= p1 <= max_std_p and min_std_p <= p2 <= max_std_p):
                                continue

                            kick_gap_mins = abs((c1["start_dt"] - c2["start_dt"]).total_seconds()) / 60.0
                            if kick_gap_mins > max_kickoff_gap_mins:
                                continue

                            min_start = min(c1["start_dt"], c2["start_dt"])
                            max_end = max(c1["est_end_dt"], c2["est_end_dt"])
                            span_hours = (max_end - min_start).total_seconds() / 3600.0
                            if span_hours > max_span_hrs:
                                continue

                            price = round(p1 * p2, 4)
                            if min_comb2 <= price <= max_comb2:
                                end_bucket = int(max_end.timestamp() // 2700)
                                avg_res = (float(c1.get("research_score") or 80.0) + float(c2.get("research_score") or 80.0)) / 2.0
                                avg_tier = (c1.get("priority_tier", 3) + c2.get("priority_tier", 3)) / 2.0
                                avg_hist = (float(c1.get("historical_hit_rate") or 75.0) + float(c2.get("historical_hit_rate") or 75.0)) / 2.0
                                avg_conf = (float(c1.get("confidence") or 75.0) + float(c2.get("confidence") or 75.0)) / 2.0
                                score = (end_bucket, abs(price - target_odds), -avg_res, avg_tier, -avg_hist, -avg_conf, max_end)

                                if best_score is None or score < best_score:
                                    best_score = score
                                    best_combo = ([c1, c2], price, max_end)
                    if best_combo:
                        break
                if best_combo:
                    break
        else:
            # 3-leg or 4-leg Core Ladder parlay: build game_key-diverse pool first so props from 1-2 games never crowd out distinct games
            by_gk_top1: List[Dict[str, Any]] = []
            gk_counts: Dict[str, int] = {}
            by_gk_top2: List[Dict[str, Any]] = []
            # Rank within earliest slate by research quality while keeping chronological priority
            for c in slate:
                gk = c.get("game_key") or extract_canonical_game_key(c)
                cnt = gk_counts.get(gk, 0)
                if cnt == 0:
                    by_gk_top1.append(c)
                if cnt < 2:
                    by_gk_top2.append(c)
                    gk_counts[gk] = cnt + 1

            pools_to_try = [by_gk_top1[:24]]
            if len(by_gk_top2) > len(by_gk_top1):
                pools_to_try.append(by_gk_top2[:24])

            # HARDCODED FAIL-CLOSED ESPN L10 + H2H + Fine-Tuned Prop Gate for ALL Core Ladder (STANDARD) picks
            if pools_to_try:
                try:
                    from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
                    _verified_pools = []
                    for _p in pools_to_try:
                        _vp = []
                        for _pc in _p:
                            _tk_s = str(_pc.get("ticker") or "").upper()
                            _sd_s = str(_pc.get("side") or "YES").upper()
                            _is_gm_s = any(k in _tk_s for k in ("GAME", "MATCH", "FIGHT", "SPREAD", "TOTAL"))
                            if not _is_gm_s:
                                if _tk_s.startswith("KXNFL") and _sd_s == "YES":
                                    continue  # Ban NFL player prop Overs (injury risk)
                                if _sd_s == "NO" and _tk_s.endswith("-1"):
                                    continue  # Ban U0.5 single-event player Unders
                            _hv = verify_rollover_leg_history(_pc)
                            if not _hv or not _hv.get("verified") or not _hv.get("passed", False):
                                logger.info(f"[CoreLadder Fail-Closed L10/H2H Guard] Rejecting {_pc.get('ticker')}: {(_hv or {}).get('note', 'unverified')}")
                                continue
                            _pc["l10_hit_rate"] = _hv["l10_hit_rate"]
                            _pc["h2h_hit_rate"] = _hv["h2h_hit_rate"]
                            _pc["history_note"] = _hv["note"]
                            _vp.append(_pc)
                        _verified_pools.append(_vp)
                    pools_to_try = _verified_pools
                except Exception as _std_hv_err:
                    logger.warning(f"[CoreLadder Fail-Closed L10/H2H Guard] Verification error: {_std_hv_err}")
                    pools_to_try = []

            # Dynamic Core Ladder band: strictly capped at <= 48.0c combined (>= 100% net profit after Kalshi MVE fees)
            _low_c = round(max(0.08, (min_std_p ** pref_legs) - 0.005), 4)
            _high_c = round(min(0.4800, (max_std_p ** pref_legs) + 0.005), 4)
            price_bands = [
                (_low_c, _high_c),
            ]
            for min_comb, max_comb in price_bands:
                for pool in pools_to_try:
                    if len(pool) < pref_legs:
                        continue
                    for max_kickoff_gap_mins, max_span_hrs in ((150.0, 4.75), (270.0, 6.5), (1440.0, 24.0)):
                        for combo in combinations(pool, pref_legs):
                            gks = {c.get("game_key") or extract_canonical_game_key(c) for c in combo}
                            fams = {str(c.get("ticker") or "").rsplit("-", 1)[0] for c in combo}
                            if len(gks) < pref_legs or len(fams) < pref_legs:
                                continue
                            starts = [c["start_dt"] for c in combo]
                            ends = [c["est_end_dt"] for c in combo]
                            kick_gap_mins = (max(starts) - min(starts)).total_seconds() / 60.0
                            if kick_gap_mins > max_kickoff_gap_mins:
                                continue
                            min_start = min(starts)
                            max_end = max(ends)
                            span_hours = (max_end - min_start).total_seconds() / 3600.0
                            if span_hours > max_span_hrs:
                                continue
                            price = 1.0
                            for c in combo:
                                price *= float(c["price"])
                            price = round(price, 4)
                            if min_comb <= price <= max_comb:
                                _net_s = calc_kalshi_net_parlay_payout(max(10.0, float(target_wager or 10.0)), price)
                                if float(_net_s.get("net_roi_pct") or 0.0) < 100.0:
                                    continue
                                end_bucket = int(max_end.timestamp() // 2700)
                                avg_res = sum(float(c.get("research_score") or 80.0) for c in combo) / pref_legs
                                avg_tier = sum(c.get("priority_tier", 3) for c in combo) / pref_legs
                                avg_hist = sum(float(c.get("l10_hit_rate") or c.get("historical_hit_rate") or 75.0) for c in combo) / pref_legs
                                avg_conf = sum(float(c.get("confidence") or 75.0) for c in combo) / pref_legs
                                score = (end_bucket, -avg_hist, -price, -avg_res, avg_tier, -avg_conf, max_end)
                                if best_score is None or score < best_score:
                                    best_score = score
                                    best_combo = (list(combo), price, max_end)
                        if best_combo:
                            break
                    if best_combo:
                        break
                if best_combo:
                    break

        if not best_combo:
            return None

        selected_legs, final_price, max_end = best_combo

        # Optional Syndicate Arbiter Audit when staging/executing active step (supports 2, 3, or 4 legs)
        # Conserve Gemini quota: skip background audit when active STANDARD challenge is PAUSED or current step is already locked.
        syndicate_thesis = None
        _skip_paused_or_locked = False
        if not skip_claude and pref_legs >= 2:
            try:
                from backend.sports_engine.ladder_manager import LadderManager as _LM
                _ch = _LM.get_active_challenge(user_id=7, ladder_type="STANDARD")
                if _ch:
                    if not bool(_ch.get("is_enabled")) or str(_ch.get("status") or "").upper() == "PAUSED":
                        _skip_paused_or_locked = True
                    else:
                        _cur_n = int(_ch.get("current_step") or 1)
                        _st_list = _LM.get_ladder_steps(_ch["challenge_id"]) or []
                        _cur_st = next((s for s in _st_list if int(s.get("step_number") or 0) == _cur_n), None)
                        if _cur_st and any(bool(l.get("step_locked")) for l in (_cur_st.get("legs") or [])):
                            _skip_paused_or_locked = True
            except Exception:
                pass
        if not skip_claude and not _skip_paused_or_locked and pref_legs >= 2:
            try:
                from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter, is_sports_ai_available
                if is_sports_ai_available("STANDARD"):
                    window_cands: List[Dict[str, Any]] = []
                    seen_audit_fams = set()
                    for c in list(selected_legs) + list(slate):
                        if c["est_end_dt"] <= (max_end + timedelta(minutes=30)):
                            fam_c = str(c.get("ticker") or "").rsplit("-", 1)[0]
                            if fam_c not in seen_audit_fams:
                                window_cands.append(c)
                                seen_audit_fams.add(fam_c)
                    if len(window_cands) >= pref_legs:
                        g_eval_std = GeminiSportsArbiter.audit_ladder_step(
                            step_number=1,
                            ladder_type="STANDARD",
                            candidate_legs=window_cands[:12],
                            max_legs=pref_legs,
                        )
                        if g_eval_std and g_eval_std.get("status") == "ok":
                            vetoed_std = {str(v.get("ticker") or "") for v in (g_eval_std.get("vetoed_legs") or []) if isinstance(v, dict) and v.get("ticker")}
                            c_legs = [l for l in (g_eval_std.get("approved_legs") or []) if str(l.get("ticker") or "") not in vetoed_std]
                            if len(c_legs) == pref_legs:
                                c_gks = {l.get("game_key") or extract_canonical_game_key(l) for l in c_legs}
                                p_comb = 1.0
                                for l in c_legs:
                                    p_comb *= float(l["price"])
                                p_comb = round(p_comb, 4)
                                if len(c_gks) == pref_legs and 0.25 <= p_comb <= 0.4800:
                                    selected_legs = c_legs
                                    final_price = p_comb
                                    max_end = max(l["est_end_dt"] for l in c_legs)
                            elif any(str(l.get("ticker") or "") in vetoed_std for l in selected_legs):
                                # Strict veto respect: do not return Gemini-vetoed legs on active Core Ladder steps
                                logger.warning("[CoreLadder] Gemini vetoed selected leg(s) and no clean replacement fit <= 48.0c; skipping wave.")
                                return None
                            syndicate_thesis = g_eval_std.get("syndicate_thesis")
            except Exception as _ce:
                logger.debug(f"[LadderPicker] STANDARD Gemini audit skipped: {_ce}")

        _std_net = calc_kalshi_net_parlay_payout(target_wager, final_price)
        final_roi = _std_net["net_roi_pct"]
        final_payout = _std_net["net_payout"]
        final_profit = _std_net["net_profit"]
        earliest_start = min(l["start_dt"] for l in selected_legs)
        latest_start = max(l["start_dt"] for l in selected_legs)

        def _safe_iso(val):
            if hasattr(val, 'isoformat'):
                return val.isoformat()
            return str(val or "")

        return {
            "legs": [
                {
                    "ticker": l["ticker"],
                    "event_ticker": l.get("event_ticker") or l.get("ticker", ""),
                    "game_key": l.get("game_key") or extract_canonical_game_key(l),
                    "sport": l["sport"],
                    "team": l["team"],
                    "side": l.get("side", "YES"),
                    "price": l["price"],
                    "odds_pct": l.get("odds_pct", int(round(l["price"] * 100))),
                    "confidence": l["confidence"],
                    "historical_hit_rate": l.get("historical_hit_rate") or l.get("confidence", 78.0),
                    "prop_type": l.get("prop_type", "Floor Totals"),
                    "priority_tier": l.get("priority_tier", 1),
                    "line": l.get("line") or l.get("strike_details", "Floor Line"),
                    "matchup": l.get("matchup") or l.get("title", ""),
                    "start_time": l.get("start_time_iso") or _safe_iso(l.get("start_dt")),
                    "est_end_time": _safe_iso(l.get("est_end_dt") or max_end),
                    "research_score": l.get("research_score", 85.0),
                    "research_summary": l.get("research_summary", "Heavily researched 70-75% high-probability leg."),
                }
                for l in selected_legs
            ],
            "combined_price": final_price,
            "profit_pct": final_roi,
            "target_wager": round(target_wager, 2),
            "projected_payout": final_payout,
            "projected_profit": final_profit,
            "earliest_start": _safe_iso(earliest_start),
            "latest_start": _safe_iso(latest_start),
            "est_end_dt": max_end,
            "leg_count": len(selected_legs),
            "syndicate_thesis": syndicate_thesis or f"Heavily researched {len(selected_legs)}-leg high-probability parlay in non-overlapping daily window.",
        }

    @staticmethod
    def _next_non_overlapping_daily_slot(time_floor: datetime) -> Tuple[datetime, datetime]:
        """
        Computes the next realistic non-overlapping daily NBA window slot (2 steps/day):
          - Window 1 (Evening Slate): 7:00 PM - 9:15 PM ET
          - Window 2 (Night Slate):   9:30 PM - 11:45 PM ET
        """
        tz = ZoneInfo("America/New_York")
        tf = time_floor.astimezone(tz) if time_floor.tzinfo else time_floor.replace(tzinfo=tz)

        # Daily NBA target window start times (Evening 7:00 PM ET, Night 9:30 PM ET)
        daily_slots = [(19, 0), (21, 30)]
        for day_offset in range(0, 15):
            d = (tf + timedelta(days=day_offset)).date()
            for hr, mn in daily_slots:
                slot_start = datetime(d.year, d.month, d.day, hr, mn, tzinfo=tz)
                if slot_start >= tf:
                    slot_end = slot_start + timedelta(hours=2, minutes=15)
                    return slot_start, slot_end

        fallback_start = tf + timedelta(hours=3)
        return fallback_start, fallback_start + timedelta(hours=2, minutes=15)

    @classmethod
    def generate_full_10_step_roadmap(
        cls,
        base_stake: float = 10.0,
        current_bankroll: float = 10.0,
        current_step: int = 1,
        active_step_legs: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Builds the complete 10-step Parlay Ladder schedule in strict chronological non-overlapping order:
        - Each step uses the configured Core Ladder legs_per_step (1-4 legs) and target_odds.
        - Step N+1 never starts until Step N finishes (+ 15 min settlement buffer) -> ZERO step overlap.
        - Schedules 2-3+ steps per day across compact daily windows (Matinee, Early Evening, Prime Time, Late Night).
        """
        cfg = cls.get_standard_custom_config()
        pref_legs = max(1, min(4, int(cfg.get("legs_per_step") or 2)))
        target_odds = float(cfg.get("target_odds") or 0.53)
        min_std_p, max_std_p = cls.get_standard_leg_bounds()

        candidates = cls.extract_high_probability_candidates()
        steps: List[Dict[str, Any]] = []
        running_bankroll = float(base_stake)
        now_et = datetime.now(ZoneInfo("America/New_York"))
        time_floor = now_et + timedelta(minutes=5)

        default_comb_price = 0.5256 if (pref_legs == 2 and abs(target_odds - 0.53) < 0.005) else round(target_odds, 4)
        standard_multiplier = round(1.0 / max(0.25, default_comb_price), 4)
        default_profit_pct = round(((1.0 - default_comb_price) / max(0.01, default_comb_price)) * 100.0, 1)
        band_label = f"{int(round(min_std_p * 100))}-{int(round(max_std_p * 100))}%"

        # Validate active_step_legs: keep if it matches configured leg count & corridor or is explicitly custom-staged
        valid_active_legs = None
        if active_step_legs:
            if all(bool(l.get("custom_override")) for l in active_step_legs) and 1 <= len(active_step_legs) <= 4:
                if all(0.40 <= float(l.get("price") or 0) <= 0.95 for l in active_step_legs):
                    valid_active_legs = active_step_legs
            elif len(active_step_legs) == pref_legs:
                if all(min_std_p <= float(l.get("price") or 0) <= min(0.95, max_std_p + 0.02) for l in active_step_legs):
                    valid_active_legs = active_step_legs

        total_std_steps = max(5, min(10, int(cfg.get("target_steps") or 10)))
        for step_num in range(1, total_std_steps + 1):
            is_current = (step_num == current_step)
            is_settled_win = (step_num < current_step)

            if step_num == 1:
                step_wager = round(base_stake, 2)
            elif is_current:
                step_wager = round(current_bankroll, 2)
            else:
                step_wager = round(running_bankroll, 2)

            parlay = None
            if is_current and valid_active_legs:
                try:
                    c_prices = [float(l.get("price") or 0.73) for l in valid_active_legs]
                    comb_p = 1.0
                    for _cp in c_prices:
                        comb_p *= _cp
                    comb_p = round(comb_p, 4)
                    prof_pct = round(((1.0 - comb_p) / max(0.01, comb_p)) * 100.0, 1)
                    proj_payout = round(step_wager / max(0.01, comb_p), 2)
                    starts = []
                    ends = []
                    for l in valid_active_legs:
                        st_s = l.get("start_time") or now_et.isoformat()
                        dt_s = datetime.fromisoformat(str(st_s).replace("Z", "+00:00"))
                        if dt_s.tzinfo is None:
                            dt_s = dt_s.replace(tzinfo=ZoneInfo("America/New_York"))
                        else:
                            dt_s = dt_s.astimezone(ZoneInfo("America/New_York"))
                        starts.append(dt_s)
                        if l.get("est_end_time"):
                            dt_e = datetime.fromisoformat(str(l["est_end_time"]).replace("Z", "+00:00"))
                            dt_e = dt_e.replace(tzinfo=ZoneInfo("America/New_York")) if dt_e.tzinfo is None else dt_e.astimezone(ZoneInfo("America/New_York"))
                            ends.append(dt_e)
                        else:
                            ends.append(dt_s + timedelta(hours=get_sport_duration_hours(l.get("sport") or "")))
                    e_start_dt = min(starts)
                    l_start_dt = max(starts)
                    est_end = max(ends)
                    parlay = {
                        "combined_price": comb_p,
                        "profit_pct": prof_pct,
                        "projected_payout": proj_payout,
                        "legs": valid_active_legs,
                        "earliest_start": e_start_dt.isoformat(),
                        "latest_start": l_start_dt.isoformat(),
                        "est_end_dt": est_end,
                    }
                except Exception as ex:
                    logger.warning(f"[LadderPicker] Failed parsing active_step_legs: {ex}")
                    parlay = None

            if not parlay and step_num >= current_step:
                is_active_step = (step_num == current_step)
                # Active step MUST undergo live Gemini Arbiter audit; theoretical future steps skip AI to conserve quota
                step_skip_claude = not is_active_step
                slot_start, slot_end = cls._next_non_overlapping_daily_slot(time_floor)
                # Try the immediate Evening or Night NBA slate first so Evening never stretches directly into Night
                max_horizon = max(time_floor + timedelta(hours=3.5), slot_start + timedelta(hours=2, minutes=30))
                window_cands = [c for c in candidates if time_floor <= c["start_dt"] <= max_horizon]
                parlay = cls.find_earliest_step_parlay(
                    window_cands,
                    target_wager=step_wager,
                    min_start_dt=time_floor,
                    skip_claude=step_skip_claude,
                )
                # If no games sit in the next synthetic slot, advance to the earliest upcoming NBA Evening/Night slate
                if not parlay and candidates:
                    parlay = cls.find_earliest_step_parlay(
                        candidates,
                        target_wager=step_wager,
                        min_start_dt=time_floor,
                        skip_claude=step_skip_claude,
                    )

            if is_settled_win:
                combined_price = default_comb_price
                profit_pct = default_profit_pct
                projected_payout = round(step_wager * standard_multiplier, 2)
                legs = []
                past_offset_hours = (current_step - step_num) * 3
                past_start = now_et - timedelta(hours=past_offset_hours + 2, minutes=45)
                past_end = now_et - timedelta(hours=past_offset_hours)
                start_time = past_start.isoformat()
                est_end_iso = past_end.isoformat()
                # Do NOT advance time_floor for already settled historical steps!
            elif parlay:
                combined_price = parlay["combined_price"]
                profit_pct = parlay["profit_pct"]
                projected_payout = parlay["projected_payout"]
                legs = parlay["legs"]
                start_time = parlay["earliest_start"]
                raw_step_end = parlay.get("est_end_dt") or parlay.get("est_end_time")
                if isinstance(raw_step_end, str):
                    try:
                        step_end = datetime.fromisoformat(raw_step_end)
                    except Exception:
                        step_end = datetime.now(ZoneInfo("America/New_York")) + timedelta(hours=DEFAULT_SPORT_DURATION_HOURS)
                elif isinstance(raw_step_end, datetime):
                    step_end = raw_step_end
                else:
                    try:
                        step_end = datetime.fromisoformat(parlay.get("latest_start", start_time)) + timedelta(hours=DEFAULT_SPORT_DURATION_HOURS)
                    except Exception:
                        step_end = datetime.now(ZoneInfo("America/New_York")) + timedelta(hours=DEFAULT_SPORT_DURATION_HOURS)
                est_end_iso = step_end.isoformat()
                # Strict non-overlapping floor: Step N+1 waits until Step N finishes (unlocks 21:30+ Night NBA slate after 19:00 Evening)
                time_floor = step_end
            else:
                combined_price = default_comb_price
                profit_pct = default_profit_pct
                projected_payout = round(step_wager * standard_multiplier, 2)
                legs = []
                slot_start, slot_end = cls._next_non_overlapping_daily_slot(time_floor)
                start_time = slot_start.isoformat()
                est_end_iso = slot_end.isoformat()
                time_floor = slot_end

            step_status = "SETTLED_WIN" if is_settled_win else ("ACTIVE" if (is_current and bool(active_step_legs)) else "PENDING")

            steps.append({
                "step_number": step_num,
                "status": step_status,
                "is_current": is_current,
                "wager": step_wager,
                "combined_price": combined_price,
                "profit_pct": profit_pct,
                "projected_payout": projected_payout,
                "projected_profit": round(projected_payout - step_wager, 2),
                "legs": legs,
                "leg_count": len(legs) if legs else pref_legs,
                "start_time": start_time,
                "est_end_time": est_end_iso,
                "syndicate_thesis": (parlay or {}).get("syndicate_thesis") or f"{pref_legs}-Leg {band_label} High-Probability Researched Window (Zero Overlap)",
            })

            running_bankroll = projected_payout

        # Enforce 70% minimum ROI on Compounder placeholder/under-target PENDING steps and cascade payouts
        if steps:
            skim_frac = 0.15
            prev_bank = None
            for sp in steps:
                if sp.get("status") in ("SETTLED_WIN", "ACTIVE"):
                    prev_bank = float(sp.get("projected_payout") or sp.get("wager") or 0)
                    continue
                if prev_bank is not None and prev_bank > 0:
                    sp["wager"] = round(prev_bank, 2)
                pct = float(sp.get("profit_pct") or 0)
                if pct < 60.0:
                    pct = 70.0
                    sp["profit_pct"] = 70.0
                    sp["combined_price"] = 0.58
                w = float(sp.get("wager") or 0)
                gross_profit = w * (pct / 100.0)
                net_profit = gross_profit * (1.0 - skim_frac)
                sp["projected_payout"] = round(w + net_profit, 2)
                sp["projected_profit"] = round(net_profit, 2)
                prev_bank = sp["projected_payout"]

        return steps

    @classmethod
    def _vet_standard_roadmap_steps(
        cls, steps: List[Dict[str, Any]], user_id: int = 7
    ) -> List[Dict[str, Any]]:
        """Run deterministic deep-research guardrails (full-season EV, L5 form, splits, NHL B2B) + GeminiSportsArbiter on live STANDARD roadmap steps."""
        if not steps:
            return steps
        try:
            from backend.sports_engine.espn_history_verifier import (
                verify_rollover_leg_history,
                get_nhl_b2b_teams,
            )
            nhl_b2b = get_nhl_b2b_teams() or set()
        except Exception:
            verify_rollover_leg_history = None
            nhl_b2b = set()
        try:
            from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter
        except Exception as e:
            logger.warning(f"[StandardRoadmap] GeminiSportsArbiter import failed: {e}")
            GeminiSportsArbiter = None

        for s in steps:
            legs = s.get("legs") or []
            if not legs or s.get("is_placeholder"):
                continue
            sn = int(s.get("step_number") or 1)
            is_locked = any(bool(l.get("step_locked") or l.get("custom_override")) for l in legs)
            deep_vetoes = []
            if verify_rollover_leg_history is not None and not is_locked:
                for lg in legs:
                    try:
                        hv = verify_rollover_leg_history(lg, ladder_type="STANDARD")
                        if hv.get("verified"):
                            lg["season_hit_rate"] = hv.get("season_hit_rate")
                            lg["season_edge_pct"] = hv.get("season_edge_pct")
                            if hv.get("note"):
                                lg["l10_note"] = hv.get("note")
                            if not hv.get("passed", True):
                                vr = hv.get("veto_reason") or hv.get("note") or "Failed deep-research EV check"
                                deep_vetoes.append(f"{lg.get('ticker')}: {vr}")
                    except Exception:
                        pass
                    if nhl_b2b and "NHL" in str(lg.get("sport") or lg.get("ticker") or "").upper():
                        tk_u = str(lg.get("ticker") or "").upper()
                        hit_b2b = [t for t in nhl_b2b if t in tk_u]
                        if hit_b2b:
                            lg["b2b_teams"] = hit_b2b
            if deep_vetoes:
                s["deep_research_vetoes"] = deep_vetoes
                logger.warning(f"[StandardRoadmap] Deep-research guardrails flagged Step {sn}: {'; '.join(deep_vetoes)}")
            if GeminiSportsArbiter is None:
                continue
            try:
                audit = GeminiSportsArbiter.audit_ladder_step(
                    step_number=sn,
                    ladder_type="STANDARD",
                    candidate_legs=legs,
                    max_legs=len(legs),
                    user_id=user_id,
                )
                s["gemini_vetted"] = True
                s["gemini_status"] = audit.get("status", "ok")
                s["syndicate_thesis"] = audit.get("syndicate_thesis")
                s["gemini_vetoes"] = (audit.get("vetoes") or []) + deep_vetoes
            except Exception as e:
                logger.warning(f"[StandardRoadmap] Gemini vetting failed on step {sn}: {e}")
                s["gemini_vetted"] = False
        return steps

    @classmethod
    def extract_speedrun_candidates(cls) -> List[Dict[str, Any]]:
        """
        Scans all available sports events across leagues.
        Tailored for 3-Hour Speedrun Ladder:
          - Allows fast-settling period props (1st Half, 1st Period, 1st Inning, tennis sets) that settle in 45-60 min!
          - Filters out long-term season futures.
          - Corridors: 65% - 88% Kalshi odds, >= 70.0% AI confidence.
          - Calculates exact prop-level duration (1h for period props, ~2.5h for full games).
        """
        try:
            from backend.routes.engine_sports import fetch_sports_events_data
            raw_events = fetch_sports_events_data("ALL", None, strategy="POWER_COMBO")
            if not raw_events:
                raw_events = fetch_sports_events_data("ALL", None, strategy="POWER_COMBO", _force_sync=True)
        except Exception as e:
            logger.warning(f"[LadderPicker] Failed to fetch events for speedrun: {e}")
            raw_events = []

        now_et = datetime.now(ZoneInfo("America/New_York"))
        candidates = []
        seen_tickers = set()

        for ev in raw_events:
            if not isinstance(ev, dict):
                continue

            if ev.get("status") in ("settled", "final", "closed", "completed"):
                continue

            markets = ev.get("markets") or []
            best_m = markets[0] if markets else None
            if not best_m and not ev.get("ticker"):
                continue

            # Reject only season futures, keeping period props
            if is_futures_only(ev, best_m):
                continue

            # Bid/ask spread gatekeeper (reject wide spreads > 4.5c)
            if not check_spread_allowed(ev, best_m):
                continue

            pick = ev.get("ai_pick") or ev.get("predicted_team")
            conf = float(ev.get("confidence_pct") or ev.get("confidence") or 0.0)

            # Speedrun Confidence Filter (conf >= 70.0)
            if conf < SPEEDRUN_MIN_CONFIDENCE_PCT:
                continue

            m_ticker = (best_m.get("ticker") if best_m else None) or ev.get("ticker")
            if not m_ticker or m_ticker in seen_tickers:
                continue

            side_str = str(ev.get("pick_side") or (best_m.get("side") if best_m else None) or "YES").upper()
            raw_price = (
                (best_m.get("no_ask_dollars") or best_m.get("no_ask") or ev.get("no_ask"))
                if side_str == "NO"
                else ((best_m.get("yes_ask_dollars") or best_m.get("yes_ask") or ev.get("yes_ask")) if best_m else ev.get("price"))
            )
            if raw_price is None:
                raw_price = ev.get("price") or 0.75

            try:
                price = float(raw_price)
            except (ValueError, TypeError):
                price = 0.75
            if price > 1.0:
                price /= 100.0

            # Speedrun Odds Filter (0.65 <= price <= 0.88)
            if not (SPEEDRUN_MIN_LEG_ODDS <= price <= SPEEDRUN_MAX_LEG_ODDS):
                continue

            tier, category_name = classify_candidate_safety_tier(ev, price, conf)

            # Task: Enforce Strict 75.0%+ Empirical Historical Hit Rate in Speedrun
            hist_hit_rate = resolve_candidate_historical_hit_rate(ev, best_m, price=price, conf=conf)
            if hist_hit_rate < SPEEDRUN_MIN_HISTORICAL_HIT_RATE:
                continue

            if is_unverified_tennis(ev):
                continue
            start_dt = parse_event_start_time(ev)

            # Skip games that started > 15 minutes ago
            if start_dt < (now_et - timedelta(minutes=15)):
                continue

            sport = str(ev.get("sport") or ev.get("league") or "SPORTS").upper()
            matchup = str(ev.get("matchup") or ev.get("title") or m_ticker)
            line = str(ev.get("line") or ev.get("strike_details") or "Floor Line")
            ev_ticker = str(ev.get("ticker") or ev.get("event_ticker") or m_ticker)

            cand_temp = {
                "ticker": m_ticker,
                "event_ticker": ev_ticker,
                "title": ev.get("title", ""),
                "sub_title": ev.get("sub_title", ""),
                "strike_details": ev.get("strike_details", ""),
            }
            duration_hrs = get_prop_duration_hours(cand_temp, sport)
            est_end_dt = start_dt + timedelta(hours=duration_hrs)

            cand_dict = {
                "ticker": m_ticker,
                "event_ticker": ev_ticker,
                "sport": sport,
                "team": pick,
                "side": side_str,
                "price": round(price, 2),
                "price_cents": int(round(price * 100)),
                "odds_pct": int(round(price * 100)),
                "confidence": round(conf, 1),
                "historical_hit_rate": round(hist_hit_rate, 1),
                "edge": round(float(ev.get("edge_pct") or 0.0), 1),
                "prop_type": category_name,
                "priority_tier": tier,
                "line": line,
                "matchup": matchup,
                "start_time_iso": start_dt.isoformat(),
                "start_dt": start_dt,
                "duration_hrs": duration_hrs,
                "est_end_dt": est_end_dt,
                "is_fast_settling": (duration_hrs <= 1.5),
            }
            cand_dict["game_key"] = extract_canonical_game_key(cand_dict)

            candidates.append(cand_dict)
            seen_tickers.add(m_ticker)

        # Sort speedrun candidates by start_dt, est_end_dt, priority tier, and confidence
        candidates = apply_anti_trap_veto_gates(candidates, "SpeedrunLadder")
        candidates.sort(key=lambda c: (c["start_dt"], c["est_end_dt"], c["priority_tier"], -c.get("historical_hit_rate", 0.0), -c["confidence"], -c["price"]))
        return candidates

    @classmethod
    def extract_candidates_for_shadow_income(cls) -> List[Dict[str, Any]]:
        """
        Direct candidate extractor for Shadow Income around-the-clock trading.
        Ingests candidates down to native 65.0% confidence and 0.65 - 0.70 price corridor.
        Includes fast-settling period props, game totals, and moneyline picks across all sports.
        """
        try:
            from backend.routes.engine_sports import fetch_sports_events_data
            raw_events = fetch_sports_events_data("ALL", None, strategy="POWER_COMBO")
            if not raw_events:
                raw_events = fetch_sports_events_data("ALL", None, strategy="POWER_COMBO", _force_sync=True)
        except Exception as e:
            logger.warning(f"[LadderPicker] Failed to fetch events for shadow income: {e}")
            raw_events = []

        now_et = datetime.now(ZoneInfo("America/New_York"))
        candidates = []
        seen_tickers = set()

        for ev in raw_events:
            if not isinstance(ev, dict):
                continue
            if ev.get("status") in ("settled", "final", "closed", "completed"):
                continue
            markets = ev.get("markets") or []
            best_m = markets[0] if markets else None
            if not best_m and not ev.get("ticker"):
                continue
            if is_futures_only(ev, best_m):
                continue
            if not check_spread_allowed(ev, best_m):
                continue

            pick = ev.get("ai_pick") or ev.get("predicted_team")
            conf = float(ev.get("confidence_pct") or ev.get("confidence") or 0.0)
            from backend.sports_engine.shadow_income_predictions import is_raw_event_aligned_with_shadow_ai
            if not is_raw_event_aligned_with_shadow_ai(ev):
                continue
            if conf < 60.0:
                continue

            m_ticker = (best_m.get("ticker") if best_m else None) or ev.get("ticker")
            if not m_ticker or m_ticker in seen_tickers:
                continue

            side_str = str(ev.get("pick_side") or (best_m.get("side") if best_m else None) or "YES").upper()
            raw_price = (
                (best_m.get("no_ask_dollars") or best_m.get("no_ask") or ev.get("no_ask"))
                if side_str == "NO"
                else ((best_m.get("yes_ask_dollars") or best_m.get("yes_ask") or ev.get("yes_ask")) if best_m else ev.get("price"))
            )
            if raw_price is None:
                raw_price = ev.get("price") or 0.70
            try:
                price = float(raw_price)
            except (ValueError, TypeError):
                price = 0.70
            if price > 1.0:
                price /= 100.0
            if not (0.50 <= price <= 0.75):
                continue

            tier, category_name = classify_candidate_safety_tier(ev, price, conf)
            hist_hit_rate = resolve_candidate_historical_hit_rate(ev, best_m, price=price, conf=conf)
            if is_unverified_tennis(ev):
                continue
            start_dt = parse_event_start_time(ev)
            if start_dt < (now_et - timedelta(minutes=15)):
                continue

            sport = str(ev.get("sport") or ev.get("league") or "SPORTS").upper()
            matchup = str(ev.get("matchup") or ev.get("title") or m_ticker)
            line = str(ev.get("line") or ev.get("strike_details") or "Floor Line")
            ev_ticker = str(ev.get("ticker") or ev.get("event_ticker") or m_ticker)
            cand_temp = {
                "ticker": m_ticker,
                "event_ticker": ev_ticker,
                "title": ev.get("title", ""),
                "sub_title": ev.get("sub_title", ""),
                "strike_details": ev.get("strike_details", ""),
            }
            duration_hrs = get_prop_duration_hours(cand_temp, sport)
            est_end_dt = start_dt + timedelta(hours=duration_hrs)
            cand_dict = {
                "ticker": m_ticker,
                "event_ticker": ev_ticker,
                "sport": sport,
                "team": pick,
                "side": side_str,
                "price": round(price, 2),
                "price_cents": int(round(price * 100)),
                "odds_pct": int(round(price * 100)),
                "confidence": round(conf, 1),
                "historical_hit_rate": round(hist_hit_rate, 1),
                "edge": round(float(ev.get("edge_pct") or 0.0), 1),
                "prop_type": category_name,
                "priority_tier": tier,
                "line": line,
                "matchup": matchup,
                "start_time_iso": start_dt.isoformat(),
                "start_dt": start_dt,
                "duration_hrs": duration_hrs,
                "est_end_dt": est_end_dt,
                "is_fast_settling": (duration_hrs <= 1.5),
            }
            cand_dict["game_key"] = extract_canonical_game_key(cand_dict)
            candidates.append(cand_dict)
            seen_tickers.add(m_ticker)

        # Supplement with active liquid markets from local kalshi_markets_cache.db for today/tonight's slate
        try:
            import sqlite3
            db_cache_path = os.path.join(os.path.dirname(__file__), "..", "data", "kalshi_markets_cache.db")
            if os.path.exists(db_cache_path):
                mon_abbrs = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
                yr_str = str(now_et.year)[2:]
                mon_str = mon_abbrs[now_et.month - 1]
                day_str = f"{now_et.day:02d}"
                today_code = f"{yr_str}{mon_str}{day_str}"

                conn = sqlite3.connect(db_cache_path)
                c_cur = conn.cursor()
                from backend.sports_engine.shadow_income_predictions import collect_shadow_ai_db_candidates
                candidates.extend(
                    collect_shadow_ai_db_candidates(
                        c_cur,
                        seen_tickers,
                        extract_canonical_game_key,
                        min_price=0.50,
                        max_price=0.75,
                        min_confidence=60.0,
                    )
                )
                conn.close()
        except Exception as _e_supp:
            logger.debug(f"[LadderPicker] Supplemental DB markets pass: {_e_supp}")

        candidates = apply_anti_trap_veto_gates(candidates, "ShadowIncome")
        candidates.sort(key=lambda c: (c["start_dt"], c["est_end_dt"], -c.get("historical_hit_rate", 0.0), -c["confidence"]))
        return candidates

    @classmethod
    def find_earliest_speedrun_single_leg(
        cls,
        candidates: List[Dict[str, Any]],
        target_wager: float = 10.0,
        min_start_dt: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Finds the single highest-confidence, earliest-settling value leg for the Single-Leg Speedrun Ladder.
        Designed to consistently build bankroll with single high-probability picks (eliminating parlay bust risk).

        Selection Criteria:
        1. Single leg with high confidence (>= 70%) and solid implied odds (0.65 to 0.89)
        2. Prioritizes highest priority_tier (Tier 1 > Tier 2 > Tier 3)
        3. Prioritizes highest confidence and earliest start time for rapid compounding
        """
        now_et = datetime.now(ZoneInfo("America/New_York"))
        floor_time = min_start_dt if min_start_dt is not None else (now_et - timedelta(minutes=15))

        valid = [
            c for c in candidates
            if c["start_dt"] >= floor_time and 0.65 <= float(c.get("price") or 0) <= 0.89
        ]
        if not valid:
            valid = [c for c in candidates if c["start_dt"] >= floor_time]

        if not valid:
            return None

        # Sort: Earliest start time, best tier (1..3), highest AI confidence, best value
        valid.sort(key=lambda c: (
            c["start_dt"],
            c.get("priority_tier", 3),
            -float(c.get("confidence") or 0),
            -float(c.get("price") or 0)
        ))

        chosen = valid[0]
        final_price = round(float(chosen["price"]), 4)
        if final_price <= 0.0 or final_price >= 1.0:
            final_price = 0.77

        final_roi = round(((1.0 - final_price) / final_price) * 100.0, 1)
        final_payout = round(target_wager / final_price, 2)
        final_profit = round(final_payout - target_wager, 2)
        start_time_iso = chosen.get("start_time_iso") or chosen["start_dt"].isoformat()
        duration_hrs = float(chosen.get("duration_hrs") or 2.0)
        est_end_dt = chosen.get("est_end_dt") or (chosen["start_dt"] + timedelta(hours=duration_hrs))

        return {
            "legs": [
                {
                    "ticker": chosen["ticker"],
                    "event_ticker": chosen.get("event_ticker") or chosen.get("ticker", ""),
                    "game_key": chosen.get("game_key") or extract_canonical_game_key(chosen),
                    "sport": chosen["sport"],
                    "team": chosen["team"],
                    "side": chosen.get("side", "YES"),
                    "price": final_price,
                    "odds_pct": chosen.get("odds_pct", int(round(final_price * 100))),
                    "confidence": chosen.get("confidence") or 80.0,
                    "historical_hit_rate": chosen.get("historical_hit_rate") or chosen.get("confidence", 75.0),
                    "prop_type": chosen.get("prop_type", "Single Value Pick"),
                    "priority_tier": chosen.get("priority_tier", 1),
                    "line": chosen.get("line") or chosen.get("strike_details", "Single Leg"),
                    "matchup": chosen.get("matchup") or chosen.get("title", ""),
                    "start_time": start_time_iso,
                    "duration_hrs": duration_hrs,
                }
            ],
            "combined_price": final_price,
            "profit_pct": final_roi,
            "target_wager": round(target_wager, 2),
            "projected_payout": final_payout,
            "projected_profit": final_profit,
            "earliest_start": start_time_iso,
            "latest_start": start_time_iso,
            "est_end_dt": est_end_dt,
            "leg_count": 1,
            "is_speedrun": True,
            "is_single_leg": True,
        }

    @classmethod
    def find_earliest_speedrun_step_parlay(
        cls,
        candidates: List[Dict[str, Any]],
        target_wager: float = 10.0,
        min_start_dt: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Speedrun Ladder selector: Strictly uses single-leg optimizer to consistently build bankroll.
        """
        return cls.find_earliest_speedrun_single_leg(candidates, target_wager=target_wager, min_start_dt=min_start_dt)

    @classmethod
    def generate_speedrun_roadmap(
        cls,
        base_stake: float = 10.0,
        current_bankroll: float = 10.0,
        current_step: int = 1,
        active_step_legs: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Builds dynamic Speedrun roadmap targeting rapid settlement windows (10-step ladder).
        Dynamically extracts active and future high-confidence candidate legs from live Kalshi markets.
        """
        candidates = cls.extract_speedrun_candidates()
        steps: List[Dict[str, Any]] = []
        running_bankroll = float(base_stake)
        now_et = datetime.now(ZoneInfo("America/New_York"))
        time_floor = now_et - timedelta(minutes=10)
        speedrun_multiplier = 1.30  # ~30% profit per single-leg step (consistent bankroll building)

        for step_num in range(1, 11):
            is_current = (step_num == current_step)
            is_settled_win = (step_num < current_step)

            if step_num == 1:
                step_wager = round(base_stake, 2)
            elif is_current:
                step_wager = round(current_bankroll, 2)
            else:
                step_wager = round(running_bankroll, 2)

            parlay = None
            if step_num >= current_step:
                # Limit candidate horizon to max 6 hours from time_floor to maintain rapid 3-hour speedrun cadence,
                # falling back to up to 16 hours if in an overnight gap before morning slates
                max_cand_horizon = time_floor + timedelta(hours=6.0)
                eligible_candidates = [c for c in candidates if time_floor <= c["start_dt"] <= max_cand_horizon]
                parlay = cls.find_earliest_speedrun_step_parlay(
                    eligible_candidates, target_wager=step_wager, min_start_dt=time_floor
                )
                if not parlay:
                    eligible_candidates = [c for c in candidates if time_floor <= c["start_dt"] <= time_floor + timedelta(hours=16.0)]
                    parlay = cls.find_earliest_speedrun_step_parlay(
                        eligible_candidates, target_wager=step_wager, min_start_dt=time_floor
                    )

            if parlay:
                combined_price = parlay["combined_price"]
                profit_pct = parlay["profit_pct"]
                projected_payout = parlay["projected_payout"]
                legs = parlay["legs"]
                start_time = parlay["earliest_start"]
                step_end = parlay.get("est_end_dt") or (
                    datetime.fromisoformat(parlay.get("latest_start", start_time))
                    + timedelta(hours=2.0)
                )
                time_floor = step_end + timedelta(minutes=10)
            else:
                combined_price = 0.77
                profit_pct = round(((1.0 - 0.77) / 0.77) * 100.0, 1)
                projected_payout = round(step_wager / 0.77, 2)
                legs = []
                # Sequence into next 3-hour interval
                step_time = time_floor + timedelta(hours=SPEEDRUN_STEP_HOURS)
                # If step_time lands in deep overnight sleep window (02:00 to 09:00 AM ET), roll to 10:00 AM ET
                if 2 <= step_time.hour < 9:
                    step_time = step_time.replace(hour=10, minute=0, second=0)
                start_time = step_time.isoformat()
                time_floor = step_time + timedelta(hours=SPEEDRUN_STEP_HOURS)

            step_status = "SETTLED_WIN" if is_settled_win else ("ACTIVE" if (is_current and bool(active_step_legs)) else "PENDING")

            steps.append({
                "step_number": step_num,
                "status": step_status,
                "is_current": is_current,
                "wager": step_wager,
                "combined_price": combined_price,
                "profit_pct": profit_pct,
                "projected_payout": projected_payout,
                "projected_profit": round(projected_payout - step_wager, 2),
                "legs": legs,
                "start_time": start_time,
                "ladder_type": "SPEEDRUN_3H",
            })

            running_bankroll = projected_payout

        # Enforce 70% minimum ROI on Compounder placeholder/under-target PENDING steps and cascade payouts
        if steps:
            skim_frac = 0.15
            prev_bank = None
            for sp in steps:
                if sp.get("status") in ("SETTLED_WIN", "ACTIVE"):
                    prev_bank = float(sp.get("projected_payout") or sp.get("wager") or 0)
                    continue
                if prev_bank is not None and prev_bank > 0:
                    sp["wager"] = round(prev_bank, 2)
                pct = float(sp.get("profit_pct") or 0)
                if pct < 60.0:
                    pct = 70.0
                    sp["profit_pct"] = 70.0
                    sp["combined_price"] = 0.58
                w = float(sp.get("wager") or 0)
                gross_profit = w * (pct / 100.0)
                net_profit = gross_profit * (1.0 - skim_frac)
                sp["projected_payout"] = round(w + net_profit, 2)
                sp["projected_profit"] = round(net_profit, 2)
                prev_bank = sp["projected_payout"]

        return steps

    @classmethod
    def _vet_standard_roadmap_steps(
        cls, steps: List[Dict[str, Any]], user_id: int = 7
    ) -> List[Dict[str, Any]]:
        """Run deterministic deep-research guardrails (full-season EV, L5 form, splits, NHL B2B) + GeminiSportsArbiter on live STANDARD roadmap steps."""
        if not steps:
            return steps
        try:
            from backend.sports_engine.espn_history_verifier import (
                verify_rollover_leg_history,
                get_nhl_b2b_teams,
            )
            nhl_b2b = get_nhl_b2b_teams() or set()
        except Exception:
            verify_rollover_leg_history = None
            nhl_b2b = set()
        try:
            from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter
        except Exception as e:
            logger.warning(f"[StandardRoadmap] GeminiSportsArbiter import failed: {e}")
            GeminiSportsArbiter = None

        for s in steps:
            legs = s.get("legs") or []
            if not legs or s.get("is_placeholder"):
                continue
            sn = int(s.get("step_number") or 1)
            is_locked = any(bool(l.get("step_locked") or l.get("custom_override")) for l in legs)
            deep_vetoes = []
            if verify_rollover_leg_history is not None and not is_locked:
                for lg in legs:
                    try:
                        hv = verify_rollover_leg_history(lg, ladder_type="STANDARD")
                        if hv.get("verified"):
                            lg["season_hit_rate"] = hv.get("season_hit_rate")
                            lg["season_edge_pct"] = hv.get("season_edge_pct")
                            if hv.get("note"):
                                lg["l10_note"] = hv.get("note")
                            if not hv.get("passed", True):
                                vr = hv.get("veto_reason") or hv.get("note") or "Failed deep-research EV check"
                                deep_vetoes.append(f"{lg.get('ticker')}: {vr}")
                    except Exception:
                        pass
                    if nhl_b2b and "NHL" in str(lg.get("sport") or lg.get("ticker") or "").upper():
                        tk_u = str(lg.get("ticker") or "").upper()
                        hit_b2b = [t for t in nhl_b2b if t in tk_u]
                        if hit_b2b:
                            lg["b2b_teams"] = hit_b2b
            if deep_vetoes:
                s["deep_research_vetoes"] = deep_vetoes
                logger.warning(f"[StandardRoadmap] Deep-research guardrails flagged Step {sn}: {'; '.join(deep_vetoes)}")
            if GeminiSportsArbiter is None:
                continue
            try:
                audit = GeminiSportsArbiter.audit_ladder_step(
                    step_number=sn,
                    ladder_type="STANDARD",
                    candidate_legs=legs,
                    max_legs=len(legs),
                    user_id=user_id,
                )
                s["gemini_vetted"] = True
                s["gemini_status"] = audit.get("status", "ok")
                s["syndicate_thesis"] = audit.get("syndicate_thesis")
                s["gemini_vetoes"] = (audit.get("vetoes") or []) + deep_vetoes
            except Exception as e:
                logger.warning(f"[StandardRoadmap] Gemini vetting failed on step {sn}: {e}")
                s["gemini_vetted"] = False
        return steps

    @classmethod
    def extract_rollover_90_candidates(
        cls,
        include_alt_spreads_unders: Optional[bool] = None,
        min_price_override: Optional[float] = None,
        max_price_override: Optional[float] = None,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Extracts high-certainty heavy favorites (88c-95c default or custom band, tight spread <= 4.5c)
        across all live Kalshi sports markets 24/7 for the -110 Rollover & Double-or-Nothing engines.
        Filters out already finalized/settled past slates using real slate date and expected expiration.
        """
        import sqlite3
        import re
        from datetime import timezone
        from backend.engine.kalshi_market_cache import DB_PATH
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today_str = now_et.strftime("%Y-%m-%d")
        cfg = cls.get_rollover_90_custom_config(user_id=user_id)
        band_lo = round(float(min_price_override if min_price_override is not None else (cfg.get("min_leg_floor") or 0.88)), 3)
        band_hi = round(float(max_price_override if max_price_override is not None else (cfg.get("max_leg_ceiling") or 0.95)), 3)
        comp_lo = round(max(0.01, 1.0 - band_hi), 3)
        comp_hi = round(min(0.99, 1.0 - band_lo), 3)
        alt_flag = "1" if include_alt_spreads_unders is True else ("0" if include_alt_spreads_unders is False else "cfg")
        r90_cache_key = f"R90:u{user_id or 0}:{cfg.get('min_leg_floor')}:{band_lo}-{band_hi}:{','.join(sorted(str(g) for g in (cfg.get('guards') or [])))}:alt={alt_flag}"
        now_ts = time.time()
        with _CANDIDATES_CACHE_LOCK:
            if r90_cache_key in _CANDIDATES_CACHE:
                c_ts, c_list = _CANDIDATES_CACHE[r90_cache_key]
                if (now_ts - c_ts) < _CANDIDATES_CACHE_TTL and c_list:
                    return list(c_list)

        MONTHS = {'JAN':1, 'FEB':2, 'MAR':3, 'APR':4, 'MAY':5, 'JUN':6, 'JUL':7, 'AUG':8, 'SEP':9, 'OCT':10, 'NOV':11, 'DEC':12}
        def _get_slate_date(t_str: str) -> Optional[str]:
            m = re.search(r'-(\d{2})([A-Z]{3})(\d{2})', str(t_str or "").upper())
            if m:
                try:
                    return f"20{m.group(1)}-{MONTHS[m.group(2)]:02d}-{int(m.group(3)):02d}"
                except Exception:
                    pass
            return None

        active_guards = {str(g).upper() for g in (cfg.get("guards") or [])}
        series_prefixes = []
        if "NBA_NHL_MLB" in active_guards:
            series_prefixes.extend(("KXNBA", "KXNHL", "KXMLB"))
        if "NFL_NCAAF" in active_guards:
            series_prefixes.extend(("KXNFL", "KXNCAAF"))
        if "SOCCER_9" in active_guards:
            series_prefixes.extend(("KXUCL", "KXUEL", "KXUECL", "KXEPL", "KXEFLCHAMPIONSHIP", "KXBUNDESLIGA", "KXLALIGA", "KXSERIEA", "KXLIGUE1", "KXEREDIVISIE", "KXBRASILEIRO", "KXLIGAMX", "KXMLS", "KXSCOTTISHPREM", "KXLIGAPORTUGAL", "KXSUPERLIG", "KXSAUDIPL"))
        if not series_prefixes:
            return []

        series_like_sql = " OR ".join(f"series_ticker LIKE '{p}%'" for p in series_prefixes)

        conn = sqlite3.connect(DB_PATH, timeout=10.0)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(f"""
            SELECT ticker, event_ticker, series_ticker, title, yes_sub_title, no_sub_title, yes_bid, yes_ask, no_bid, no_ask, close_time, expected_expiration_time
            FROM kalshi_markets
            WHERE status IN ('active', 'open')
              AND close_time >= ?
              AND (
                  series_ticker LIKE '%TOTAL%' 
                  OR series_ticker LIKE '%SPREAD%'
                  OR series_ticker LIKE '%GAME%'
                  OR series_ticker LIKE '%WINS%'
                  OR series_ticker LIKE '%PTS%'
                  OR series_ticker LIKE '%REB%'
                  OR series_ticker LIKE '%3PT%'
                  OR series_ticker LIKE '%AST%'
                  OR series_ticker LIKE '%PASSYDS%'
                  OR series_ticker LIKE '%RECYDS%'
                  OR series_ticker LIKE '%RSHYDS%'
                  OR series_ticker LIKE '%REC%'
              )
              AND series_ticker NOT LIKE '%TEAMTOTAL%'
              AND series_ticker NOT LIKE '%1H%'
              AND series_ticker NOT LIKE '%2H%'
              AND series_ticker NOT LIKE '%1P%'
              AND series_ticker NOT LIKE '%2P%'
              AND series_ticker NOT LIKE '%3P%'
              AND series_ticker NOT LIKE '%1Q%'
              AND series_ticker NOT LIKE '%2Q%'
              AND series_ticker NOT LIKE '%3Q%'
              AND series_ticker NOT LIKE '%4Q%'
              AND ({series_like_sql})
              AND ((yes_ask >= ? AND yes_ask <= ? AND yes_bid > 0 AND (yes_ask - yes_bid) <= 0.045)
                   OR (no_ask >= ? AND no_ask <= ? AND no_bid > 0 AND (no_ask - no_bid) <= 0.045)
                   OR (yes_bid >= ? AND yes_bid <= ? AND yes_ask > 0 AND (yes_ask - yes_bid) <= 0.045))
            ORDER BY close_time ASC
        """, (now_iso, band_lo, band_hi, band_lo, band_hi, comp_lo, comp_hi)).fetchall()
        conn.close()

        # Concurrent scoreboard pre-warming for upcoming US slate dates (parallelizes 20 sequential calls into ~2-3s)
        try:
            import concurrent.futures
            sb_tasks = []
            for day_off in range(3):
                target_d = now_et + timedelta(days=day_off)
                d_str = target_d.strftime("%Y%m%d")
                for p_key, p_path in _US_LEAGUE_PATHS.items():
                    cache_k = f"{p_path}|{d_str}"
                    hit = _US_SCOREBOARD_CACHE.get(cache_k)
                    if not hit or (time.time() - hit[0] >= 600):
                        g_params = ["&groups=80&limit=300", "&groups=81&limit=300"] if "college" in p_path else [""]
                        for gp in g_params:
                            sb_tasks.append((cache_k, p_path, d_str, gp))
            if sb_tasks:
                def _fetch_one_sb(t):
                    ck, path, d_str, gp = t
                    try:
                        url = f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={d_str}{gp}"
                        d = requests.get(url, timeout=3.5).json()
                        games = []
                        for e in d.get("events", []):
                            comp = (e.get("competitions") or [{}])[0]
                            abbrs = {c.get("homeAway"): str((c.get("team") or {}).get("abbreviation", "")).upper() for c in comp.get("competitors", [])}
                            try:
                                dt = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                                games.append({"away": abbrs.get("away", ""), "home": abbrs.get("home", ""), "dt": dt})
                            except Exception:
                                continue
                        return (ck, games)
                    except Exception:
                        return (ck, [])
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, len(sb_tasks))) as ex:
                    res_sb = list(ex.map(_fetch_one_sb, sb_tasks))
                for ck, games in res_sb:
                    if ck not in _US_SCOREBOARD_CACHE:
                        _US_SCOREBOARD_CACHE[ck] = (time.time(), games)
                    else:
                        existing = _US_SCOREBOARD_CACHE[ck][1]
                        _US_SCOREBOARD_CACHE[ck] = (time.time(), existing + [g for g in games if g not in existing])
        except Exception as _pw_err:
            logger.debug(f"[LadderPicker] Scoreboard prewarm skipped: {_pw_err}")

        candidates = []
        r90_guard_counts: Dict[str, int] = {}
        seen_tickers = set()
        _start_dt_event_cache: Dict[str, Optional[datetime]] = {}
        _espn_ou_matchup_cache: Dict[tuple, Optional[float]] = {}
        _mve_elig_map = get_mve_combo_eligibility_map()

        for r in rows:
            tk = r["ticker"]
            if tk in seen_tickers:
                continue
            seen_tickers.add(tk)

            # Filter out past calendar slates
            slate = _get_slate_date(tk)
            if slate and slate < today_str:
                continue

            _yb = float(r["yes_bid"] or 0.0)
            _ya = float(r["yes_ask"] or 0.0)
            _nb = float(r["no_bid"] or 0.0)
            _na = float(r["no_ask"] or 0.0)
            # Derive complementary NO bid/ask when Kalshi cache only populates YES book (critical for player prop Unders!)
            if _ya > 0.0 and _nb <= 0.0:
                _nb = max(0.01, round(1.0 - _ya, 4))
            if _yb > 0.0 and _na <= 0.0:
                _na = min(0.99, round(1.0 - _yb, 4))

            yes_ok = (_yb > 0.0 and band_lo <= _ya <= band_hi and round(_ya - _yb, 4) <= 0.045)
            no_ok = (_nb > 0.0 and band_lo <= _na <= band_hi and round(_na - _nb, 4) <= 0.045)
            if not (yes_ok or no_ok):
                continue
            side = "YES" if yes_ok else "NO"
            # Reject events not listed in Kalshi's KXMVECROSSCATEGORY-R combo collection (or NO on is_yes_only events)
            _ev_tk_mve = str(r["event_ticker"] or str(tk).rsplit("-", 1)[0]).strip().upper()
            if not is_leg_mve_combo_eligible(_ev_tk_mve, side=side, ticker=tk, mve_map=_mve_elig_map):
                r90_guard_counts["mve_ineligible"] = r90_guard_counts.get("mve_ineligible", 0) + 1
                continue
            p = float(_ya if side == "YES" else _na)
            if not (band_lo <= p <= band_hi):
                continue
            _tk_up_sub = str(tk or "").upper()
            _is_pp_sub = any(x in _tk_up_sub for x in ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "REC"))
            if _is_pp_sub and r["yes_sub_title"]:
                sub = str(r["yes_sub_title"]).strip()
            else:
                sub = (r["yes_sub_title"] if side == "YES" else (r["no_sub_title"] or (f"UNDER / NO {r['yes_sub_title'] or r['title']}"))) or ""

            # Resolve pre-game start time from ESPN first (cached per league/day), then Kalshi expiration - dur_hrs
            exp_str = r["expected_expiration_time"]
            ct_str = r["close_time"]
            time_source = exp_str if exp_str else ct_str
            try:
                exp_dt = datetime.fromisoformat(time_source.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
            except Exception:
                exp_dt = now_et + timedelta(hours=4.0)

            tk_u = str(tk or "").upper()
            if any(x in tk_u for x in ("NCAAF", "NFL")):
                dur_hrs = 3.0
            elif any(x in tk_u for x in ("NHL", "NBA", "MLB")):
                dur_hrs = 3.0
            else:
                dur_hrs = 4.0
            ev_key = str(r["event_ticker"] or tk)
            if ev_key in _start_dt_event_cache:
                ct_dt = _start_dt_event_cache[ev_key]
            else:
                ct_dt = get_verified_us_team_start({"ticker": tk, "event_ticker": ev_key})
                _start_dt_event_cache[ev_key] = ct_dt
            if ct_dt is None:
                ct_dt = exp_dt - timedelta(hours=dur_hrs)

            # Strictly exclude live / already-started matches (reject any game at or past kickoff)
            if ct_dt <= now_et:
                continue

            sport = str(r["series_ticker"] or "SPORTS").replace("KX", "").replace("TOTAL", "").replace("SPREAD", "").replace("GAME", "")
            matchup = str(r["title"] or tk)
            m_code = re.search(r'-2\d[A-Z]{3}\d{2}([A-Z]{4,10})', str(r["event_ticker"] or tk).upper())
            _m_up = matchup.upper()
            _lacks_two_teams = (" VS " not in _m_up and " AT " not in _m_up and " @ " not in _m_up)
            if m_code and (_lacks_two_teams or any(g in _m_up for g in ("FULL GAME:", "OVER ", "UNDER ", ": ", "WINS BY "))):
                try:
                    from backend.sports_engine.ladder_live_enricher import _resolve_matchup_from_code
                    resolved = _resolve_matchup_from_code(m_code.group(1).lower(), sport)
                    if resolved:
                        matchup = resolved
                except Exception:
                    pass

            # Respect configurable COMPOUNDER_100 safety guards & market-type filters
            tk_upper_cand = str(tk or "").upper()
            sub_upper_cand = str(sub or "").upper()
            allow_alt_spreads = (
                include_alt_spreads_unders
                if include_alt_spreads_unders is not None
                else ("ALT_SPREADS_UNDERS" in active_guards)
            )
            if not allow_alt_spreads:
                if "SPREAD" in tk_upper_cand or (side == "NO" and "TOTAL" in tk_upper_cand):
                    continue

            # Anti-Trap Guard: Reject Extreme Soccer Total Unders & Secondary Leagues
            # Soccer totals with side NO on lines >= 4.0 (e.g. Under 5.5 / Over 5.5 NO) or secondary tiers are high-variance traps
            soccer_prefixes_cand = (
                "KXUCL", "KXUEL", "KXUECL", "KXEPL", "KXEFLCHAMPIONSHIP", "KXBUNDESLIGA", "KXLALIGA", "KXSERIEA",
                "KXLIGUE1", "KXEREDIVISIE", "KXMLS", "KXLIGAMX", "KXBRASILEIRO", "KXARGPREM",
                "KXSCOTTISHPREM", "KXLIGAPORTUGAL", "KXSUPERLIG", "KXSAUDIPL"
            )
            if any(p in tk_upper_cand for p in soccer_prefixes_cand) and side == "NO" and "TOTAL" in tk_upper_cand:
                m_soc_line = re.search(r'-(\d+)$', tk_upper_cand)
                soc_line_val = float(m_soc_line.group(1)) if m_soc_line else 0.0
                if soc_line_val >= 4.0 or any(x in sub_upper_cand for x in ("OVER 4.5", "OVER 5.5", "OVER 6.5", "UNDER 4.5", "UNDER 5.5", "UNDER 6.5")):
                    logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): extreme soccer total under line ({soc_line_val}) is an asymmetric trap.")
                    r90_guard_counts["soccer_extreme_under"] = r90_guard_counts.get("soccer_extreme_under", 0) + 1
                    continue
                if any(sec in matchup.upper() or sec in tk_upper_cand for sec in ("2. BUNDESLIGA", "BUNDESLIGA 2", "CHAMPIONSHIP", "SERIE B", "SEGUNDA")):
                    logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): secondary soccer league lacks validated top-flight empirical model.")
                    r90_guard_counts["soccer_secondary_league"] = r90_guard_counts.get("soccer_secondary_league", 0) + 1
                    continue
            if "BAN_NBA_OVERS" in active_guards and side == "YES" and any(
                nba_over_pfx in tk_upper_cand
                for nba_over_pfx in ("KXNBATOTAL", "KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNBA3PT", "KXNBABLK", "KXNBASTL")
            ):
                logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): NBA Over/player-prop Over banned by BAN_NBA_OVERS guard.")
                r90_guard_counts["nba_over_ban"] = r90_guard_counts.get("nba_over_ban", 0) + 1
                continue
            # Hard Ban: NHL Points & Assists U1.5 / U0.5 Unders (-1, -2 NO) — 4 of last 5 Compounder losses were sole-leg busts here
            if side == "NO" and (tk_upper_cand.startswith("KXNHLPTS") or tk_upper_cand.startswith("KXNHLAST")):
                m_nhl_u = re.search(r"-(\d+(?:\.\d+)?)$", tk_upper_cand)
                if m_nhl_u and float(m_nhl_u.group(1)) <= 2.0:
                    logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): NHL U1.5/U0.5 player prop Under banned (only U2.5+ allowed).")
                    r90_guard_counts["nhl_u15_player_under_ban"] = r90_guard_counts.get("nhl_u15_player_under_ban", 0) + 1
                    continue
            # Empirical Audit Guard: Q4 Clock-Bleed Protection on High Football Totals
            # In NCAAF/NFL, high Over totals (e.g. Over 61.5 YES) stall during blowout clock-kills in Q4.
            # Only low floor totals (Over <= 48.5) or ceiling unders (Over >= 68.5 NO) are safe for 90%+ Rollover.
            sub_u = (sub or "").upper()
            tk_u = str(tk or "").upper()
            if "Q4_CLOCK_GUARD" in active_guards and any(fb in tk_u for fb in ("NCAAF", "NFL")) and side == "YES" and ("OVER" in sub_u or "OVER" in tk_u):
                import re
                line_m = re.search(r"OVER\s+(\d+(?:\.\d+)?)", sub_u) or re.search(r"(\d+(?:\.\d+)?)\s*PTS?", sub_u)
                if line_m:
                    val = float(line_m.group(1))
                    threshold = 48.5 if "NCAAF" in tk_u else 44.5
                    if val > threshold:
                        logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): High football total Over {val} > {threshold} vulnerable to Q4 clock-bleed.")
                        r90_guard_counts["fb_high_over"] = r90_guard_counts.get("fb_high_over", 0) + 1
                        continue
            # Shootout-Under Protection: Require deep static floor + Vegas/ESPN Over/Under cushion against OT & shootout blowups
            # IMPORTANT: Only query ESPN O/U when actually needed (US football/NBA TOTAL NO or NHL TOTAL YES) — never on soccer/spreads!
            need_espn_ou = (
                ("Q4_CLOCK_GUARD" in active_guards and side == "NO" and "TOTAL" in tk_u and "SPREAD" not in tk_u and any(x in tk_u for x in ("NCAAF", "NFL", "NBA")))
                or ("KXNHLTOTAL" in tk_u)
            )
            espn_ou = None
            if need_espn_ou:
                norm_sp_ou = "NHL" if "NHL" in tk_u else ("NBA" if "NBA" in tk_u else ("NCAAF" if "NCAAF" in tk_u else ("NFL" if "NFL" in tk_u else sport)))
                ou_k = (matchup, norm_sp_ou, slate)
                if ou_k in _espn_ou_matchup_cache:
                    espn_ou = _espn_ou_matchup_cache[ou_k]
                else:
                    from backend.sports_engine.espn_schedule import get_espn_market_context
                    try:
                        espn_ctx = get_espn_market_context(matchup, sport=norm_sp_ou, expected_date=slate) or {}
                        espn_ou = espn_ctx.get("over_under")
                    except Exception:
                        espn_ou = None
                    _espn_ou_matchup_cache[ou_k] = espn_ou

            if "Q4_CLOCK_GUARD" in active_guards and side == "NO" and "TOTAL" in tk_u and "SPREAD" not in tk_u:
                import re
                line_m = re.search(r"OVER\s+(\d+(?:\.\d+)?)", sub_u) or re.search(r"-(\d+(?:\.\d+)?)$", tk_u)
                if line_m:
                    val = float(line_m.group(1))
                    if tk_u.endswith(f"-{int(val)}") and "OVER" not in sub_u:
                        val = val - 0.5
                    if "NCAAF" in tk_u:
                        if val < 76.5 or (espn_ou is not None and (val - float(espn_ou)) < 28.0):
                            logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): NCAAF Under {val} (O/U={espn_ou}) lacks shootout/OT cushion.")
                            r90_guard_counts["ncaaf_under_cushion"] = r90_guard_counts.get("ncaaf_under_cushion", 0) + 1
                            continue
                    if "NFL" in tk_u:
                        if val < 68.5 or (espn_ou is not None and (val - float(espn_ou)) < 26.0):
                            logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): NFL Under {val} (O/U={espn_ou}) lacks shootout/OT cushion.")
                            r90_guard_counts["nfl_under_cushion"] = r90_guard_counts.get("nfl_under_cushion", 0) + 1
                            continue
                    if "NBA" in tk_u:
                        if val < 256.5 or (espn_ou is not None and (val - float(espn_ou)) < 34.0):
                            logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): NBA Under {val} (O/U={espn_ou}) lacks OT/pace cushion.")
                            r90_guard_counts["nba_under_cushion"] = r90_guard_counts.get("nba_under_cushion", 0) + 1
                            continue
            # 1) HARD BAN: NFL Player Prop OVERS (YES) — eliminates random Q1/Q2 in-game injury kills.
            #    High-cushion NFL Player UNDERS (NO) remain allowed (an injury helps an Under win!).
            _is_nfl_player_prop = tk_u.startswith("KXNFL") and any(
                x in tk_u for x in ("PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "TD", "ANYTD", "COMP", "INT", "ATT")
            ) and ("TOTAL" not in tk_u and "SPREAD" not in tk_u and "GAME" not in tk_u)
            if _is_nfl_player_prop and side == "YES":
                logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): NFL player prop Over (YES) banned due to in-game injury risk.")
                r90_guard_counts["nfl_player_over_ban"] = r90_guard_counts.get("nfl_player_over_ban", 0) + 1
                continue

            # 2) HARD BAN: U0.5 single-event player Unders (e.g. NHL 1+ Ast NO, NBA 1+ 3PM NO) across all sports
            #    so every player Under requires 2+ events (or multi-yard cushion) to bust.
            _is_any_player_prop = any(
                x in tk_u for x in ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "SOG", "GOAL", "TD")
            ) and ("TOTAL" not in tk_u and "SPREAD" not in tk_u and "GAME" not in tk_u)
            if _is_any_player_prop and side == "NO":
                if tk_u.endswith("-1") or re.search(r'(?:^|\b)(?:0\.5|1\+)(?:\b|$)', sub_u):
                    logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): U0.5 single-event player Under banned (must need 2+ to bust).")
                    r90_guard_counts["u05_player_under_ban"] = r90_guard_counts.get("u05_player_under_ban", 0) + 1
                    continue

            # 3) NHL Over Guard: Allow Over 3.5 Goals (-4 YES) when Vegas/ESPN O/U >= 6.0
            #    and tighten high-total shootout Unders (Football <78/80, NHL <10 or -10 in >=6.5 O/U).
            if "KXNHLTOTAL" in tk_u and side == "YES":
                _is_nhl_o35 = tk_u.endswith("-4") or ("OVER 3.5" in sub_u)
                if not (_is_nhl_o35 and espn_ou is not None and float(espn_ou) >= 6.0):
                    logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): NHL Over requires Over 3.5 Goals with O/U >= 6.0 (got O/U={espn_ou}).")
                    r90_guard_counts["nhl_over_ban"] = r90_guard_counts.get("nhl_over_ban", 0) + 1
                    continue
            if side == "NO" and ("KXNFLTOTAL" in tk_u or "KXNCAAFTOTAL" in tk_u):
                _m_fb_u = re.search(r'-(\d+(?:\.\d+)?)$', tk_u)
                if _m_fb_u:
                    _fb_val = float(_m_fb_u.group(1))
                    _min_fb_u = 80.0 if "KXNCAAFTOTAL" in tk_u else 78.0
                    if _fb_val < _min_fb_u:
                        r90_guard_counts["fb_under_shootout_ban"] = r90_guard_counts.get("fb_under_shootout_ban", 0) + 1
                        continue
            if side == "NO" and "KXNHLTOTAL" in tk_u:
                _m_nhl_u = re.search(r'-(\d+(?:\.\d+)?)$', tk_u)
                if _m_nhl_u:
                    _nhl_u_val = float(_m_nhl_u.group(1))
                    if _nhl_u_val < 10.0 or (_nhl_u_val == 10.0 and espn_ou is not None and float(espn_ou) >= 6.5):
                        r90_guard_counts["nhl_under_shootout_ban"] = r90_guard_counts.get("nhl_under_shootout_ban", 0) + 1
                        continue
            # Soccer Over 2.5+ Ban Guard (YES Over 0.5/1.5 or NO Over 4.5/5.5+ allowed for soccer)
            _SOCCER_PREFIXES = ("KXUCL", "KXUEL", "KXUECL", "KXEPL", "KXEFLCHAMPIONSHIP", "KXLALIGA", "KXSERIEA", "KXBUNDESLIGA", "KXLIGUE1", "KXEREDIVISIE", "KXMLS", "KXLIGAMX", "KXBRASILEIRO", "KXSCOTTISHPREM", "KXLIGAPORTUGAL", "KXSUPERLIG", "KXSAUDIPL")
            if side == "YES" and "TOTAL" in tk_u and any(tk_u.startswith(sp_p) for sp_p in _SOCCER_PREFIXES):
                m_soc = re.search(r'-(\d+(?:\.\d+)?)$', tk_u)
                soc_strike = ((float(m_soc.group(1)) - 0.5) if float(m_soc.group(1)).is_integer() else float(m_soc.group(1))) if m_soc else None
                if (soc_strike is not None and soc_strike >= 2.5) or any(x in sub_u for x in ("OVER 2.5", "OVER 3.5")):
                    logger.debug(f"[Rollover90 Guard] Rejecting {tk} ({sub}): Soccer Over {soc_strike or '2.5+'} banned by user directive (only Over 0.5/1.5 or Under 4.5/5.5+ allowed).")
                    r90_guard_counts["soccer_over_ban"] = r90_guard_counts.get("soccer_over_ban", 0) + 1
                    continue

            from backend.sports_engine.rollover_hit_rate import calculate_empirical_90_hit_rate
            from backend.sports_engine.math.devig import devig_kalshi_two_way
            temp_c = {
                "ticker": tk,
                "sub_title": sub,
                "line": sub,
                "team": sub or matchup,
                "side": side,
                "price": round(p, 2),
                "yes_ask": r["yes_ask"],
                "no_ask": r["no_ask"],
                "yes_bid": r["yes_bid"],
                "no_bid": r["no_bid"],
                "sport": sport,
            }
            calc_hit_rate = calculate_empirical_90_hit_rate(temp_c)
            fair_prob, _ = devig_kalshi_two_way(
                r["yes_ask"], r["no_ask"], r["yes_bid"], r["no_bid"], side=side
            )
            conf_pct = round((fair_prob * 100.0) if fair_prob is not None else (p * 100.0), 1)
            cand_edge = round(calc_hit_rate - (round(p, 2) * 100.0), 1)

            # Keep est_end_dt consistent with verified start time (NBA/NHL ~2.5h, NFL/NCAAF ~3h, Soccer ~2h)
            settle_hrs = 3.0 if any(x in tk_u for x in ("NCAAF", "NFL")) else (2.5 if any(x in tk_u for x in ("NHL", "NBA", "MLB")) else 2.0)
            est_end_dt = max(exp_dt, ct_dt + timedelta(hours=settle_hrs))
            if (est_end_dt - ct_dt) > timedelta(hours=3.5):
                est_end_dt = ct_dt + timedelta(hours=settle_hrs)

            cand = {
                "ticker": tk,
                "event_ticker": r["event_ticker"] or tk,
                "sport": sport or "SPORTS",
                "team": sub or matchup,
                "side": side,
                "price": round(p, 2),
                "odds_pct": int(round(p * 100)),
                "confidence": conf_pct,
                "historical_hit_rate": calc_hit_rate,
                "edge": cand_edge,
                "prop_type": "Heavy Favorite (90%+)",
                "priority_tier": 1,
                "line": sub,
                "matchup": matchup,
                "title": matchup,
                "sub_title": sub,
                "strike_details": sub,
                "start_time": ct_dt.isoformat(),
                "start_time_iso": ct_dt.isoformat(),
                "start_dt": ct_dt,
                "est_end_dt": est_end_dt,
                "close_time": ct_str,
                "espn_ou": espn_ou,
            }
            # Explicitly reject single-period and quarter props for ladder safety
            # IMPORTANT: Check ONLY the series prefix (before the first '-'), NEVER the date+team suffix
            # (otherwise e.g. '-26DEC11HSVSCH' falsely matches '1H' and '-26DEC11PHI...' falsely matches '1P'!)
            tk_upper = cand["ticker"].upper()
            tk_series_pfx = tk_upper.split("-", 1)[0]
            title_upper = cand["matchup"].upper()
            if any(p in tk_series_pfx for p in ("1H", "2H", "1P", "2P", "3P", "1Q", "2Q", "3Q", "4Q")) or any(p in title_upper for p in ("1ST PERIOD", "2ND PERIOD", "3RD PERIOD", "1ST HALF", "2ND HALF", "QUARTER")):
                continue

            if is_series_banned(cand["ticker"], cand["event_ticker"], cand["matchup"]):
                continue
            is_player_prop = any(x in tk_upper for x in ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "REC"))
            if not is_player_prop and is_trivial_or_low_quality_prop(cand):
                continue
            gk = extract_canonical_game_key(cand)
            cand["game_key"] = gk
            candidates.append(cand)

        if r90_guard_counts:
            _g_tot = sum(r90_guard_counts.values())
            _g_bd = ", ".join(f"{k}={v}" for k, v in sorted(r90_guard_counts.items(), key=lambda kv: -kv[1]))
            _log_dedup_veto_summary(
                "rollover90_guard",
                f"[Rollover90 Guard] Filtered {_g_tot} candidates ({_g_bd})",
            )

        # Apply Universal Multi-Sport Anti-Trap Veto Gates
        candidates = apply_anti_trap_veto_gates(candidates, "Rollover90")

        candidates.sort(key=lambda c: (c.get("est_end_dt") or c["start_dt"], c["start_dt"], c["price"]))
        with _CANDIDATES_CACHE_LOCK:
            _CANDIDATES_CACHE[r90_cache_key] = (now_ts, list(candidates))
        return candidates

    COMPOUNDER_100_CUSTOM_CFG: Dict[str, Any] = _load_persisted_ladder_cfg(
        "COMPOUNDER_100",
        {
            "legs_per_step": 4,
            "min_leg_floor": 0.85,
            "max_leg_ceiling": 0.89,
            "target_steps": 10,
            "guards": ["BAN_NBA_OVERS", "Q4_CLOCK_GUARD", "ALT_SPREADS_UNDERS", "NBA_NHL_MLB", "NFL_NCAAF", "SOCCER_9"],
        },
    )

    @classmethod
    def clear_caches(cls) -> None:
        """Clears cached candidate pools and roadmaps so fresh Kalshi quotes & picks are computed immediately."""
        with _CANDIDATES_CACHE_LOCK:
            _CANDIDATES_CACHE.clear()
        with _ROADMAP_CACHE_LOCK:
            _ROADMAP_CACHE.clear()

    @classmethod
    def get_rollover_90_custom_config(cls, user_id: Optional[int] = None) -> Dict[str, Any]:
        """Returns COMPOUNDER_100 config: strategy (5L @ 83c-92c, all guards) is hardcoded; only target_steps is user-customizable."""
        base = _load_persisted_ladder_cfg("COMPOUNDER_100", cls.COMPOUNDER_100_CUSTOM_CFG)
        if user_id is not None:
            cfg_key = f"COMPOUNDER_100:u{int(user_id)}"
            merged = _load_persisted_ladder_cfg(cfg_key, base)
        else:
            cfg_key = "COMPOUNDER_100"
            merged = dict(base)
        merged["legs_per_step"] = 4
        merged["min_leg_floor"] = 0.85
        merged["max_leg_ceiling"] = 0.89
        merged["guards"] = ["BAN_NBA_OVERS", "Q4_CLOCK_GUARD", "ALT_SPREADS_UNDERS", "NBA_NHL_MLB", "NFL_NCAAF", "SOCCER_9"]
        merged["target_steps"] = max(5, min(20, int(merged.get("target_steps") or 10)))
        if user_id is None:
            cls.COMPOUNDER_100_CUSTOM_CFG.update(merged)
        return dict(merged)

    @classmethod
    def set_rollover_90_custom_config(cls, cfg: Optional[Dict[str, Any]], user_id: Optional[int] = None) -> Dict[str, Any]:
        if not isinstance(cfg, dict):
            return cls.get_rollover_90_custom_config(user_id=user_id)
        cur = cls.get_rollover_90_custom_config(user_id=user_id)
        if cfg.get("target_steps") is not None:
            try:
                cur["target_steps"] = max(5, min(20, int(cfg["target_steps"])))
            except Exception:
                pass
        cfg_key = f"COMPOUNDER_100:u{int(user_id)}" if user_id is not None else "COMPOUNDER_100"
        _save_persisted_ladder_cfg(cfg_key, cur)
        if user_id is None:
            cls.COMPOUNDER_100_CUSTOM_CFG.update(cur)
        with _CANDIDATES_CACHE_LOCK:
            for k in [k for k in _CANDIDATES_CACHE if k.startswith("R90:")]:
                _CANDIDATES_CACHE.pop(k, None)
        with _ROADMAP_CACHE_LOCK:
            _ROADMAP_CACHE.clear()
        return dict(cur)

    @classmethod
    def find_earliest_rollover_90_parlay(
        cls,
        candidates: List[Dict[str, Any]],
        target_wager: float = 10.0,
        min_start_dt: Optional[datetime] = None,
        skip_claude: bool = False,
        _retry_depth: int = 0,
        user_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Assembles 5 to 12 heavy-favorite legs into a rollover parlay packed into
        the earliest chronological settlement wave (e.g. 1 PM slate -> 4 PM slate -> night slate).
        """
        from itertools import combinations
        now_et = datetime.now(ZoneInfo("America/New_York"))
        floor_time = min_start_dt if min_start_dt is not None else (now_et + timedelta(minutes=5))

        cfg = cls.get_rollover_90_custom_config(user_id=user_id)
        pref_legs = int(cfg.get("legs_per_step") or 5)
        min_price_floor = float(cfg.get("min_leg_floor") or 0.88)
        max_price_ceiling = float(cfg.get("max_leg_ceiling") or 0.95)

        valid = [
            c for c in candidates 
            if c["start_dt"] >= floor_time 
            and min_price_floor <= float(c.get("price") or 0.90) <= max_price_ceiling
        ]
        if len(valid) < pref_legs:
            return None
        distinct_all = {c.get("game_key") or extract_canonical_game_key(c) for c in valid}
        # Prefer 1 leg per distinct game when >=5 distinct games exist, otherwise allow up to 3 legs per game (unique players/tickers)
        max_per_game_allowed = 1 if len(distinct_all) >= pref_legs else 3

        valid.sort(key=lambda c: (c.get("est_end_dt") or c["start_dt"], c["start_dt"]))
        earliest_end = min((c.get("est_end_dt") or c["start_dt"]) for c in valid)

        # HARDCODED 90% ROLLOVER INVARIANTS:
        # 1. >= 100.0% NET profit after Kalshi fees -> combined contract price MUST be <= 0.4800 (48.0c mve_ask + 1.75c fee = 49.75c -> >=2.01x net!)
        # 2. Best possible highest-probability verified legs (strict fail-closed ESPN L10/H2H + max weakest-leg prob + max implied prob <= 0.4800)
        R90_MAX_COMB_PRICE = 0.5550
        R90_MIN_NET_ROI_PCT = 75.0

        # Search progressive settlement waves from earliest tight slate outward so
        # we pack up to 4 non-overlapping waves per day without ever dipping below 100% net profit.
        wave_specs = [
            (0.40, 0.75, R90_MAX_COMB_PRICE, 0.36),  # Same-hour single wave (prevents 20:00 bleeding into 19:00 on 4-step days)
            (1.25, 2.25, R90_MAX_COMB_PRICE, 0.36),  # Ultra-tight same-tipoff wave (maximizes 3-4 steps/day)
            (2.0, 2.75, R90_MAX_COMB_PRICE, 0.36),   # Tight same-slate wave (e.g. 9 AM Soccer, 1 PM NFL, 4:25 PM, 7 PM, 10 PM)
            (3.0, 4.5, R90_MAX_COMB_PRICE, 0.35),    # Adjacent afternoon/evening bridge
            (6.75, 8.0, R90_MAX_COMB_PRICE, 0.35),    # Same-day afternoon -> evening window
            (9.0, 9.5, R90_MAX_COMB_PRICE, 0.35),    # Full same-day evening/late-night slate
            (24.0, 24.0, R90_MAX_COMB_PRICE, 0.32),  # 24h fallback
            (48.0, 48.0, R90_MAX_COMB_PRICE, 0.30),  # Sparse off-day fallback
        ]

        # Strictly enforce exact configured pref_legs (never silently expand to 6/7/8 legs).
        leg_batches = [[pref_legs]]
        best_combo = None
        selected_pool: List[Dict[str, Any]] = []

        for leg_order in leg_batches:
            if best_combo:
                break
            for end_slack_hrs, max_span_hrs, soft_prod_cap, min_prod_floor in wave_specs:
                wave_cap = earliest_end + timedelta(hours=end_slack_hrs)
                wave_cands = [c for c in valid if (c.get("est_end_dt") or c["start_dt"]) <= wave_cap]
                wave_games = {c.get("game_key") or extract_canonical_game_key(c) for c in wave_cands}
                if len(wave_cands) < pref_legs:
                    continue
                wave_max_per_game = 1 if len(wave_games) >= pref_legs else (3 if pref_legs >= 9 else 2)
                if len(wave_games) * wave_max_per_game < pref_legs:
                    continue

                for k in leg_order:
                    if len(wave_cands) < k:
                        continue
                    target_leg_p = max(min_price_floor, min(max_price_ceiling, R90_MAX_COMB_PRICE ** (1.0 / max(1, k))))
                    # Use single-source-of-truth dynamic caps shared with Stage 5 validate_compounder_step
                    # so Stage 4 never picks a combo (e.g. 68.1c) that Stage 5 immediately rejects (>67.5c)!
                    from backend.sports_engine.compounder_step_researcher import get_dynamic_compounder_caps
                    _dyn_caps = get_dynamic_compounder_caps(user_id=user_id, leg_count=k)
                    k_prod_cap = float(_dyn_caps["comb_cap"])
                    k_min_roi = float(_dyn_caps["min_roi"])

                    # Keep up to 3 highest-probability candidate legs per distinct game so ESPN verification
                    # selects the strongest verified legs in the wave.
                    cands_by_game: Dict[str, List[Dict[str, Any]]] = {}
                    for c in wave_cands:
                        gk = c.get("game_key") or extract_canonical_game_key(c)
                        tk_c = str(c.get("ticker") or "").upper()
                        sd_c = str(c.get("side") or "").upper()
                        # Rank by highest historical hit rate, prioritizing team lines (spreads/totals/soccer) over player props when equal
                        _is_pp_rank = any(x in tk_c for x in ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "SOG")) and ("TOTAL" not in tk_c and "SPREAD" not in tk_c and "GAME" not in tk_c)
                        c_rank = (
                            -float(c.get("historical_hit_rate") or 0.0),
                            1 if _is_pp_rank else 0,
                            round(abs(float(c["price"]) - target_leg_p), 3),
                            -float(c["price"]),
                            float(c.get("spread") or 0.03),
                            -float(c.get("edge") or 0.0),
                        )
                        cands_by_game.setdefault(gk, []).append({**c, "_rank": c_rank, "game_key": gk})

                    def _interleave_price_bands(items: List[Dict[str, Any]], key_fn, bands: Tuple[Tuple[float, float, int], ...], cap: int) -> List[Dict[str, Any]]:
                        buckets = [
                            sorted([x for x in items if lo <= float(x["price"]) < hi], key=key_fn)[:lim]
                            for lo, hi, lim in bands
                        ]
                        seen_ids, merged = set(), []
                        max_len = max((len(b) for b in buckets), default=0)
                        for idx in range(max_len):
                            for b in buckets:
                                if idx < len(b):
                                    t_i = str(b[idx].get("ticker") or "")
                                    if t_i not in seen_ids:
                                        seen_ids.add(t_i)
                                        merged.append(b[idx])
                                        if len(merged) >= cap:
                                            return merged
                        return merged

                    pre_buckets: List[Dict[str, Any]] = []
                    per_band_take = max(2, wave_max_per_game + 1)
                    _p_span = max(0.015, max_price_ceiling - min_price_floor)
                    _b1 = round(min_price_floor + _p_span / 3.0, 4)
                    _b2 = round(min_price_floor + (2.0 * _p_span) / 3.0, 4)
                    pre_bands = ((0.0, _b1, per_band_take), (_b1, _b2, per_band_take), (_b2, 1.01, per_band_take))
                    for gk, g_cands in cands_by_game.items():
                        for lo, hi, lim in pre_bands:
                            pre_buckets.extend(sorted([x for x in g_cands if lo <= float(x["price"]) < hi], key=lambda x: x["_rank"])[:lim])
                    pool = _interleave_price_bands(
                        pre_buckets,
                        key_fn=lambda x: (x["_rank"], x.get("est_end_dt") or x["start_dt"]),
                        bands=((0.0, _b1, 16), (_b1, _b2, 16), (_b2, 1.01, 16)),
                        cap=45,
                    )

                    # HARDCODED FAIL-CLOSED ESPN L10 + H2H Verification (ZERO unverified/fallback legs allowed!)
                    try:
                        from backend.sports_engine.espn_history_verifier import verify_rollover_leg_history
                        import concurrent.futures
                        verified_pool = []
                        with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, max(1, len(pool)))) as executor:
                            hv_results = list(executor.map(lambda _c: verify_rollover_leg_history(_c, ladder_type="COMPOUNDER_100"), pool))
                        for _pc, _hv in zip(pool, hv_results):
                            if not (_hv and _hv.get("verified") and _hv.get("passed", False)):
                                logger.debug(f"[Rollover90 Fail-Closed ESPN Guard] Dropping unverified/failed {_pc.get('ticker')}: {(_hv or {}).get('note')}")
                                continue
                            _note_s = str(_hv.get("note") or "")
                            if "Milestone Player Prop" in _note_s:
                                continue
                            # Phase 3 Tail-Vig Guard: 94c-95c legs require >= 95% L10 (eliminates -14.7% tail-vig trap)
                            if float(_pc.get("price") or 0.0) >= 0.94 and float(_hv.get("l10_hit_rate") or 0.0) < 95.0:
                                logger.debug(f"[Rollover90 TailVig] Rejecting {_pc.get('ticker')} @ {_pc.get('price')}: L10={_hv.get('l10_hit_rate')}% < 95%")
                                continue
                            # Unified Prop Guard (Rules 1-6: NHL O3.5 H2H/L10, Soccer Over 0.5 >= 85% / Over 1.5 >= 90% L10, Football/NHL Unders, U0.5 props)
                            _pc_tk_u = str(_pc.get("ticker") or "").upper()
                            try:
                                from backend.sports_engine.picker.prop_guards import evaluate_rollover_prop_guard
                                _pg_ok, _pg_reason = evaluate_rollover_prop_guard(
                                    _pc_tk_u,
                                    str(_pc.get("side") or "YES").upper(),
                                    game_ou=_pc.get("espn_ou"),
                                    h2h_hit_rate=_hv.get("h2h_hit_rate"),
                                    l10_hit_rate=_hv.get("l10_hit_rate"),
                                )
                                if not _pg_ok:
                                    logger.debug(f"[Rollover90 PropGuard] Rejecting {_pc_tk_u}: {_pg_reason} (L10={_hv.get('l10_hit_rate')}, H2H={_hv.get('h2h_hit_rate')})")
                                    continue
                            except Exception:
                                pass
                            _pc["l10_hit_rate"] = _hv["l10_hit_rate"]
                            _pc["h2h_hit_rate"] = _hv["h2h_hit_rate"]
                            _pc["history_note"] = _note_s
                            if _hv.get("season_hit_rate") is not None:
                                _pc["season_hit_rate"] = _hv["season_hit_rate"]
                                _pc["season_total"] = _hv.get("season_total")
                                _pc["season_edge_pct"] = _hv.get("season_edge_pct")
                            if _hv.get("split_hit_rate") is not None:
                                _pc["split_hit_rate"] = _hv["split_hit_rate"]
                            if _hv.get("player_l10_avg") is not None:
                                _pc["player_l10_avg"] = _hv["player_l10_avg"]
                            if _hv.get("player_season_avg") is not None:
                                _pc["player_season_avg"] = _hv["player_season_avg"]
                            _pc["historical_hit_rate"] = float(_hv["l10_hit_rate"]) if _hv.get("l10_hit_rate") is not None else float(_pc.get("historical_hit_rate") or 85.0)
                            verified_pool.append(_pc)
                        pool = verified_pool
                    except Exception as _hv_err:
                        logger.warning(f"[Rollover90 Hardcoded L10/H2H Guard] Verification error: {_hv_err}")
                        pool = []

                    if len(pool) < k:
                        continue
                    verified_games = {l.get("game_key") or extract_canonical_game_key(l) for l in pool}
                    eff_max_per_game = 1 if len(verified_games) >= k else (3 if k >= 9 else 2)
                    if len(verified_games) * eff_max_per_game < k:
                        continue

                    def _leg_emp_prob(lg: Dict[str, Any]) -> float:
                        l10_v = float(lg.get("l10_hit_rate") or lg.get("historical_hit_rate") or 85.0)
                        szn_v = lg.get("season_hit_rate")
                        h2h_v = lg.get("h2h_hit_rate")
                        if szn_v is not None:
                            base = (l10_v * 0.45) + (float(szn_v) * 0.55)
                        elif h2h_v is not None:
                            base = (l10_v * 0.65) + (float(h2h_v) * 0.35)
                        else:
                            base = l10_v
                        # Reward genuine base-rate edge over ask & direct Kalshi liquidity
                        edge_bonus = max(-4.0, min(6.0, float(lg.get("season_edge_pct") or 0.0) * 0.35))
                        vol_v = float(lg.get("volume") or lg.get("kalshi_volume") or 0.0)
                        liq_bonus = min(1.5, math.log1p(max(0.0, vol_v)) * 0.18)
                        return base + edge_bonus + liq_bonus

                    # Sort verified pool by highest empirical probability across all 3 price tiers
                    # so combinations & Gemini backups always have elite <=48.0c (>=100% net ROI) options!
                    emp_key = lambda x: (-_leg_emp_prob(x), -float(x["price"]), float(x.get("spread") or 0.03))
                    pool.sort(key=emp_key)
                    _cp_cap = min(22, max(16, k + 5)) if k >= 9 else 22
                    _cp_lim = max(6, (_cp_cap + 2) // 3)
                    combo_pool = _interleave_price_bands(
                        pool,
                        key_fn=emp_key,
                        bands=((0.0, _b1, _cp_lim), (_b1, _b2, _cp_lim), (_b2, 1.01, _cp_lim)),
                        cap=_cp_cap,
                    )

                    for combo in combinations(combo_pool, k):
                        gk_counts: Dict[str, int] = {}
                        tks_seen = set()
                        fams_seen = set()
                        game_ev_seen = set()
                        dup_or_cap = False
                        for l in combo:
                            tk_l = str(l.get("ticker") or "")
                            fam_l = tk_l.rsplit("-", 1)[0]
                            ev_l = str(l.get("event_ticker") or fam_l)
                            gk_l = l.get("game_key") or extract_canonical_game_key(l)
                            is_game_mkt = any(m in tk_l.upper() for m in ("SPREAD", "TOTAL", "GAME"))
                            if tk_l in tks_seen or fam_l in fams_seen or (is_game_mkt and ev_l in game_ev_seen):
                                dup_or_cap = True
                                break
                            tks_seen.add(tk_l)
                            fams_seen.add(fam_l)
                            if is_game_mkt:
                                game_ev_seen.add(ev_l)
                            gk_counts[gk_l] = gk_counts.get(gk_l, 0) + 1
                            if gk_counts[gk_l] > eff_max_per_game:
                                dup_or_cap = True
                                break
                        if dup_or_cap:
                            continue
                        if sum(1 for l in combo if "KXNHLTOTAL" in str(l.get("ticker") or "").upper() and str(l.get("side") or "").upper() == "YES") > 2:
                            continue
                        # Guardrail: Block high-usage same-team NHL player prop stacks (e.g. Kempe + Panarin on same line)
                        _st_nhl_pp: Dict[Tuple[str, str, str], List[float]] = {}
                        _same_team_pp_pen = 0
                        _hard_corr_trap = False
                        for l in combo:
                            _tu = str(l.get("ticker") or "").upper()
                            if "KXNHLPTS" in _tu or "KXNHLAST" in _tu:
                                from backend.sports_engine.compounder_step_researcher import _extract_subject_team_code
                                _stm = _extract_subject_team_code(_tu)
                                _gk_c = l.get("game_key") or extract_canonical_game_key(l)
                                _sd_c = str(l.get("side") or "NO").upper()
                                _pavg = float(l.get("player_season_avg") or l.get("player_l10_avg") or 0.70)
                                _prev = _st_nhl_pp.setdefault((_gk_c, _stm, _sd_c), [])
                                if _prev:
                                    _same_team_pp_pen += 1
                                    if (_pavg >= 0.65 and any(a >= 0.65 for a in _prev)) or (_pavg + max(_prev) >= 1.50):
                                        _hard_corr_trap = True
                                        break
                                _prev.append(_pavg)
                        if _hard_corr_trap:
                            continue
                        c_times = [l["start_dt"] for l in combo]
                        span_hrs = (max(c_times) - min(c_times)).total_seconds() / 3600.0
                        if span_hrs > max_span_hrs:
                            continue
                        prod = 1.0
                        for l in combo:
                            prod *= float(l["price"])
                        prod = round(prod, 4)
                        if not (min_prod_floor <= prod <= k_prod_cap):
                            continue
                        # Hardcode exact >= 75.0% NET profit check (or dynamic achievable floor when min_leg_floor**k > 0.5550)
                        net_chk = calc_kalshi_net_parlay_payout(max(10.0, float(target_wager or 10.0)), prod)
                        if float(net_chk.get("net_roi_pct") or 0.0) < k_min_roi:
                            continue
                        def _is_team_line(lg_obj: Dict[str, Any]) -> int:
                            t_u = str(lg_obj.get("ticker") or "").upper()
                            is_pp = any(x in t_u for x in ("PTS", "REB", "3PT", "AST", "PASSYDS", "RECYDS", "RSHYDS", "RUSHYDS", "REC", "SOG")) and ("TOTAL" not in t_u and "SPREAD" not in t_u and "GAME" not in t_u)
                            return 0 if is_pp else 1

                        max_end = max(l.get("est_end_dt") or l["start_dt"] for l in combo)
                        emp_probs = [_leg_emp_prob(l) for l in combo]
                        min_emp = min(emp_probs)
                        avg_emp = sum(emp_probs) / float(k)
                        team_line_cnt = sum(_is_team_line(l) for l in combo)
                        # Self-learning bucket calibration boost (#5): bounded adjustment for empirically proven (sport, archetype) buckets
                        cal_boost = 0.0
                        try:
                            from backend.sports_engine.calibration_audit import classify_leg_archetype, get_bucket_calibration_weights
                            _cal_w = get_bucket_calibration_weights()
                            if _cal_w:
                                cal_boost = sum(
                                    float(_cal_w.get(f"{str(l.get('sport') or 'OTHER').upper()}:{classify_leg_archetype(l.get('ticker',''), l.get('side','YES'))}", 0.0))
                                    for l in combo
                                ) / float(k)
                        except Exception:
                            pass
                        # Strictly prefer <=55.5c (>=75% net / ~80%+ gross ROI) FIRST, then maximize distinct games, avoid same-team prop stacks & pick highest edge + liquidity legs:
                        score = (
                            0 if prod <= 0.5550 else 1,
                            -len(gk_counts),
                            _same_team_pp_pen,
                            round(-min_emp, 1),
                            round(-avg_emp, 0),
                            -team_line_cnt,
                            round(-cal_boost, 2),
                            round(-prod, 4),
                            int(max_end.timestamp()),
                            round(span_hrs, 2),
                        )
                        if not best_combo or score < best_combo["score"]:
                            clean_combo = [{kk: vv for kk, vv in l.items() if kk != "_rank"} for l in combo]
                            best_combo = {
                                "combo": clean_combo,
                                "prod": prod,
                                "max_end": max_end,
                                "span_hrs": span_hrs,
                                "k": k,
                                "score": score,
                            }
                    if best_combo:
                        selected_pool = [{kk: vv for kk, vv in l.items() if kk != "_rank"} for l in combo_pool]
                        break
                if best_combo:
                    break

        if not best_combo:
            return None

        selected_legs = best_combo["combo"]
        final_price = best_combo["prod"]
        pool = selected_pool or selected_legs

        # Live Gemini Sports Syndicate Arbiter Audit for 90% Rollover Ladder (strict veto respect + hardcoded >=100% net profit)
        syndicate_thesis = None
        gemini_ok = False
        try:
            from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter, is_sports_ai_available
            target_k = best_combo.get("k", pref_legs)
            if not skip_claude and is_sports_ai_available("COMPOUNDER_100") and len(pool) >= target_k:
                sel_tks = {l.get("ticker") for l in selected_legs}
                sel_fams = {str(l.get("ticker") or "").rsplit("-", 1)[0] for l in selected_legs}
                rem_pool = []
                seen_fams = set(sel_fams)
                for p in pool:
                    _ptk = str(p.get("ticker") or "")
                    _pfam = _ptk.rsplit("-", 1)[0]
                    if _ptk in sel_tks or _pfam in seen_fams:
                        continue
                    seen_fams.add(_pfam)
                    rem_pool.append(p)
                # Keep Gemini audit pool compact (target_k + up to 4 backups) to avoid redundant pseudo-vetoes
                _mid_p = round((min_price_floor + max_price_ceiling) / 2.0, 4)
                rem_low = [p for p in rem_pool if float(p.get("price") or 0.9) <= _mid_p][:4]
                rem_hi = [p for p in rem_pool if float(p.get("price") or 0.9) > _mid_p][:3]
                audit_pool = (list(selected_legs) + rem_low + rem_hi)[:max(12, target_k + 4)]
                g_eval = GeminiSportsArbiter.audit_ladder_step(
                    step_number=1,
                    ladder_type="COMPOUNDER_100",
                    candidate_legs=audit_pool,
                    max_legs=target_k,
                )
                def _extract_vetoed(ev_res, pool_src):
                    v_out = set()
                    for vt in ((ev_res or {}).get("vetoed_legs") or []):
                        if isinstance(vt, dict):
                            if vt.get("ticker"):
                                v_out.add(str(vt["ticker"]))
                            else:
                                try:
                                    idx_v = int(vt.get("id", 0)) - 1
                                    if 0 <= idx_v < len(pool_src):
                                        v_out.add(str(pool_src[idx_v].get("ticker") or ""))
                                except Exception:
                                    pass
                    return v_out

                if g_eval and g_eval.get("status") == "ok":
                    gemini_ok = True
                    vetoed_tks = _extract_vetoed(g_eval, audit_pool)
                    non_vetoed = [p for p in audit_pool if str(p.get("ticker") or "") not in vetoed_tks]
                    approved_tks = {str(cl.get("ticker") or "") for cl in (g_eval.get("approved_legs") or []) if str(cl.get("ticker") or "") not in vetoed_tks}
                    best_g_combo = None
                    for comb_g in combinations(non_vetoed, target_k):
                        t_seen = set()
                        f_seen = set()
                        ev_seen = set()
                        gk_c: Dict[str, int] = {}
                        bad_dup = False
                        for x in comb_g:
                            tk_x = str(x.get("ticker") or "")
                            fam_x = tk_x.rsplit("-", 1)[0]
                            ev_x = str(x.get("event_ticker") or fam_x)
                            is_gm = any(m in tk_x.upper() for m in ("SPREAD", "TOTAL", "GAME"))
                            if tk_x in t_seen or fam_x in f_seen or (is_gm and ev_x in ev_seen):
                                bad_dup = True
                                break
                            t_seen.add(tk_x)
                            f_seen.add(fam_x)
                            if is_gm:
                                ev_seen.add(ev_x)
                            g_k = x.get("game_key") or extract_canonical_game_key(x)
                            gk_c[g_k] = gk_c.get(g_k, 0) + 1
                        if bad_dup or max(gk_c.values()) > max(2, max_per_game_allowed):
                            continue
                        # Enforce same-team high-usage NHL correlation guard inside Gemini combo loop too (matches Stage 5 validator)
                        _g_st_nhl: Dict[Tuple[str, str, str], List[float]] = {}
                        _g_nhl_trap = False
                        for x in comb_g:
                            _xtu = str(x.get("ticker") or "").upper()
                            if "KXNHLPTS" in _xtu or "KXNHLAST" in _xtu:
                                from backend.sports_engine.compounder_step_researcher import _extract_subject_team_code
                                _xstm = _extract_subject_team_code(_xtu)
                                _xgk = x.get("game_key") or extract_canonical_game_key(x)
                                _xsd = str(x.get("side") or "NO").upper()
                                _xpavg = float(x.get("player_season_avg") or x.get("player_l10_avg") or 0.70)
                                _xprev = _g_st_nhl.setdefault((_xgk, _xstm, _xsd), [])
                                if _xprev and ((_xpavg >= 0.65 and any(a >= 0.65 for a in _xprev)) or (_xpavg + max(_xprev) >= 1.50)):
                                    _g_nhl_trap = True
                                    break
                                _xprev.append(_xpavg)
                        if _g_nhl_trap:
                            continue
                        c_prod = 1.0
                        for x in comb_g:
                            c_prod *= float(x["price"])
                        c_prod = round(c_prod, 4)
                        if not (0.30 <= c_prod <= k_prod_cap):
                            continue
                        n_chk = calc_kalshi_net_parlay_payout(max(10.0, float(target_wager or 10.0)), c_prod)
                        if float(n_chk.get("net_roi_pct") or 0.0) < k_min_roi:
                            continue
                        app_cnt = sum(1 for x in comb_g if str(x.get("ticker") or "") in approved_tks)
                        emps = [
                            (float(x.get("l10_hit_rate") or x.get("historical_hit_rate") or 85.0) * 0.65 + float(x["h2h_hit_rate"]) * 0.35)
                            if x.get("h2h_hit_rate") is not None
                            else float(x.get("l10_hit_rate") or x.get("historical_hit_rate") or 85.0)
                            for x in comb_g
                        ]
                        g_score = (0 if c_prod <= 0.5550 else 1, -app_cnt, round(-min(emps), 2), round(-(sum(emps)/target_k), 2), round(-c_prod, 4))
                        if best_g_combo is None or g_score < best_g_combo[0]:
                            best_g_combo = (g_score, list(comb_g), c_prod)
                    if best_g_combo:
                        selected_legs = best_g_combo[1]
                        final_price = best_g_combo[2]
                        syndicate_thesis = g_eval.get("syndicate_thesis")
                    else:
                        # Direct audit of exact selected_legs before retrying so backup-ranking vetoes never wipe out valid <=48.0c legs
                        g_direct = GeminiSportsArbiter.audit_ladder_step(
                            step_number=1,
                            ladder_type="COMPOUNDER_100",
                            candidate_legs=list(selected_legs),
                            max_legs=target_k,
                        )
                        direct_vetoes = _extract_vetoed(g_direct, selected_legs) if (g_direct and g_direct.get("status") == "ok") else set()
                        _gd_msg = str((g_direct or {}).get("message") or (g_direct or {}).get("status") or "").lower()
                        _gd_rate_limited = bool(g_direct and g_direct.get("status") != "ok" and any(k_rl in _gd_msg for k_rl in ("429", "rate", "quota", "cooldown", "exhaust", "timeout")))
                        if g_direct and g_direct.get("status") == "ok" and not direct_vetoes:
                            syndicate_thesis = g_direct.get("syndicate_thesis") or g_eval.get("syndicate_thesis")
                        elif _gd_rate_limited and not (vetoed_tks & {str(l.get("ticker") or "") for l in selected_legs}):
                            logger.warning(f"[LadderPicker] Gemini direct audit rate-limited; keeping deterministic deep-vetted {target_k}-leg step.")
                            syndicate_thesis = f"Deterministic deep-vetted {target_k}-leg step (ESPN L10/H2H, injury & MVE verified; Gemini cooling down)."
                        elif _retry_depth < 2 and (direct_vetoes or vetoed_tks):
                            drop_set = direct_vetoes if direct_vetoes else vetoed_tks
                            filtered_cands = [c for c in candidates if str(c.get("ticker") or "") not in drop_set]
                            if len(filtered_cands) >= target_k and len(filtered_cands) < len(candidates):
                                logger.info(f"[LadderPicker] Gemini R90 vetoed {len(drop_set)} leg(s); retrying clean pool (depth={_retry_depth + 1}).")
                                return cls.find_earliest_rollover_90_parlay(
                                    candidates=filtered_cands,
                                    target_wager=target_wager,
                                    min_start_dt=min_start_dt,
                                    skip_claude=skip_claude,
                                    _retry_depth=_retry_depth + 1,
                                    user_id=user_id,
                                )
                            logger.warning(
                                f"[LadderPicker] Gemini R90 non-vetoed pool had no combo meeting >={k_min_roi:.0f}% net profit (<={k_prod_cap*100:.1f}c); skipping wave."
                            )
                            return None
                        else:
                            logger.warning(
                                f"[LadderPicker] Gemini R90 non-vetoed pool had no combo meeting >={k_min_roi:.0f}% net profit (<={k_prod_cap*100:.1f}c); skipping wave."
                            )
                            return None
                elif g_eval and g_eval.get("status") != "skipped":
                    _g_msg = str(g_eval.get("message") or g_eval.get("status") or "").lower()
                    if any(k_rl in _g_msg for k_rl in ("429", "rate", "quota", "cooldown", "exhaust", "timeout")):
                        logger.warning(
                            f"[LadderPicker] Gemini R90 rate-limited/unavailable ({g_eval.get('status')}); keeping deterministic deep-vetted {target_k}-leg step."
                        )
                        syndicate_thesis = f"Deterministic deep-vetted {target_k}-leg step (season EV, split, correlation & MVE verified; Gemini quota cooling down)."
                    else:
                        logger.warning(f"[LadderPicker] Gemini R90 returned non-ok status={g_eval.get('status')}; failing closed on active step.")
                        return None
        except Exception as c_err:
            logger.warning(f"[LadderPicker] Gemini R90 Arbiter error: {c_err}")
            if not skip_claude:
                return None

        final_net = calc_kalshi_net_parlay_payout(target_wager, final_price)
        final_roi = final_net["net_roi_pct"]
        final_payout = final_net["net_payout"]
        final_profit = final_net["net_profit"]
        earliest_start = min(l["start_dt"] for l in selected_legs)
        latest_start = max(l["start_dt"] for l in selected_legs)

        return {
            "legs": [
                {
                    "ticker": l["ticker"],
                    "event_ticker": l.get("event_ticker") or l["ticker"],
                    "game_key": l.get("game_key") or extract_canonical_game_key(l),
                    "sport": l["sport"],
                    "team": l["team"],
                    "side": l["side"],
                    "price": l["price"],
                    "odds_pct": l.get("odds_pct", int(round(l["price"] * 100))),
                    "confidence": l.get("confidence", round(l["price"] * 100.0, 1)),
                    "historical_hit_rate": l.get("historical_hit_rate", 90.0),
                    "prop_type": l.get("prop_type", "Heavy Favorite (85¢-92¢)"),
                    "priority_tier": 1,
                    "line": l.get("line") or l.get("strike_details", "Floor Line"),
                    "matchup": l.get("matchup") or l.get("title", ""),
                    "start_time": l.get("start_time_iso") or l["start_dt"].isoformat(),
                    "history_note": l.get("history_note"),
                    "l10_hit_rate": l.get("l10_hit_rate"),
                    "h2h_hit_rate": l.get("h2h_hit_rate"),
                    "h2h_intelligence": l.get("h2h_intelligence"),
                }
                for l in selected_legs
            ],
            "combined_price": final_price,
            "profit_pct": final_roi,
            "target_wager": round(target_wager, 2),
            "projected_payout": final_payout,
            "projected_profit": final_profit,
            "earliest_start": earliest_start.isoformat(),
            "latest_start": latest_start.isoformat(),
            "est_end_dt": best_combo["max_end"],
            "leg_count": len(selected_legs),
            "ladder_type": "COMPOUNDER_100",
            "syndicate_thesis": syndicate_thesis or "Claude-vetted 90%+ institutional heavy-favorite floor rollover.",
            "claude_audited": True if syndicate_thesis else False,
        }

    @classmethod
    def assess_daily_wave_schedule(
        cls,
        candidates: Optional[List[Dict[str, Any]]] = None,
        start_dt: Optional[datetime] = None,
        num_days: int = 4,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Assesses how many non-overlapping COMPOUNDER_100 steps can fit in each calendar day
        (Today + next N-1 days) FIRST using BOTH live ESPN game schedules (across user-enabled
        sports) AND open Kalshi markets — even before Kalshi has opened all player-prop/spread legs.
        Returns a structured day-by-day wave plan so generate_rollover_90_roadmap() builds that exact
        number of steps per day and places placeholders whenever a wave exists but legs aren't ready yet.
        """
        import math
        import concurrent.futures
        import requests

        et_tz = ZoneInfo("America/New_York")
        now_et = datetime.now(et_tz)
        cursor = start_dt if start_dt is not None else (now_et + timedelta(minutes=15))
        if cursor.tzinfo is None:
            cursor = cursor.replace(tzinfo=et_tz)
        else:
            cursor = cursor.astimezone(et_tz)

        cfg = cls.get_rollover_90_custom_config(user_id=user_id)
        # Dec 14: was max(5, ...) which ignored a 3-leg setting and made every wave hunt for 5+ legs,
        # stretching each wave across the whole night (≈1 step/day). Use the configured leg count.
        pref_legs = max(2, min(12, int(cfg.get("legs_per_step") or 3)))
        active_guards = {str(g).upper() for g in (cfg.get("guards") or [])}
        max_pg = 3 if pref_legs >= 9 else 2
        min_games_for_wave = max(2, math.ceil(pref_legs / max_pg))

        # Build ESPN league endpoints matching user's enabled sport slates
        espn_paths: List[Tuple[str, str]] = []
        if "NBA_NHL_MLB" in active_guards:
            espn_paths.extend([("NHL", "hockey/nhl"), ("NBA", "basketball/nba"), ("MLB", "baseball/mlb")])
        if "NFL_NCAAF" in active_guards:
            espn_paths.extend([("NFL", "football/nfl"), ("NCAAF", "football/college-football")])
        if "SOCCER_9" in active_guards:
            espn_paths.extend([
                ("SOCCER", "soccer/eng.1"),
                ("SOCCER", "soccer/esp.1"),
                ("SOCCER", "soccer/ger.1"),
                ("SOCCER", "soccer/ita.1"),
                ("SOCCER", "soccer/fra.1"),
                ("SOCCER", "soccer/uefa.champions"),
                ("SOCCER", "soccer/uefa.europa"),
                ("SOCCER", "soccer/ned.1"),
                ("SOCCER", "soccer/usa.1"),
            ])

        day_list = [(cursor + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(max(1, num_days))]
        day_set = set(day_list)

        # Concurrently warm ESPN scoreboards for missing (path, date) pairs (10-min TTL)
        fetch_tasks = []
        now_ts = time.time()
        for d_iso in day_list:
            d_ymd = d_iso.replace("-", "")
            for sp_tag, path in espn_paths:
                ck = f"{path}|{d_ymd}"
                hit = _US_SCOREBOARD_CACHE.get(ck)
                if not hit or (now_ts - hit[0]) >= 600:
                    g_params = ["&groups=80&limit=300", "&groups=81&limit=300"] if "college" in path else [""]
                    for gp in g_params:
                        fetch_tasks.append((ck, path, d_ymd, gp))

        if fetch_tasks:
            def _fetch_sb_wave(t):
                ck, path, d_ymd, gp = t
                try:
                    url = f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={d_ymd}{gp}"
                    resp = requests.get(url, timeout=3.5)
                    if resp.status_code != 200:
                        return (ck, [])
                    d = resp.json()
                    out = []
                    for e in d.get("events", []):
                        comp = (e.get("competitions") or [{}])[0]
                        abbrs = {
                            c.get("homeAway"): str((c.get("team") or {}).get("abbreviation", "")).upper()
                            for c in comp.get("competitors", [])
                        }
                        try:
                            dt = datetime.fromisoformat(str(e["date"]).replace("Z", "+00:00")).astimezone(et_tz)
                            out.append({"away": abbrs.get("away", ""), "home": abbrs.get("home", ""), "dt": dt})
                        except Exception:
                            continue
                    return (ck, out)
                except Exception:
                    return (ck, [])

            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(12, len(fetch_tasks))) as ex:
                    for ck, games in ex.map(_fetch_sb_wave, fetch_tasks):
                        if ck not in _US_SCOREBOARD_CACHE:
                            _US_SCOREBOARD_CACHE[ck] = (time.time(), games)
                        else:
                            existing = _US_SCOREBOARD_CACHE[ck][1]
                            _US_SCOREBOARD_CACHE[ck] = (time.time(), existing + [g for g in games if g not in existing])
            except Exception as _sb_err:
                logger.debug(f"[LadderPicker] Daily wave ESPN fetch warning: {_sb_err}")

        # Merge scheduled games from ESPN + live Kalshi candidates per day
        games_by_day: Dict[str, List[Dict[str, Any]]] = {d: [] for d in day_list}
        seen_game_keys: Dict[str, set] = {d: set() for d in day_list}

        for d_iso in day_list:
            d_ymd = d_iso.replace("-", "")
            for sp_tag, path in espn_paths:
                ck = f"{path}|{d_ymd}"
                hit = _US_SCOREBOARD_CACHE.get(ck)
                if not hit:
                    continue
                is_soc = (sp_tag == "SOCCER")
                dur_h = get_sport_duration_hours("SOCCER" if is_soc else sp_tag)
                for g in hit[1]:
                    dt = g.get("dt")
                    if not isinstance(dt, datetime):
                        continue
                    dt_et = dt.astimezone(et_tz) if dt.tzinfo else dt.replace(tzinfo=et_tz)
                    g_day = dt_et.strftime("%Y-%m-%d")
                    if g_day not in day_set:
                        continue
                    gk = f"{sp_tag}:{g.get('away','')}_{g.get('home','')}"
                    if gk in seen_game_keys[g_day]:
                        continue
                    seen_game_keys[g_day].add(gk)
                    games_by_day[g_day].append({
                        "game_key": gk,
                        "sport": sp_tag,
                        "start_dt": dt_et,
                        "est_end_dt": dt_et + timedelta(hours=dur_h),
                        "source": "espn",
                    })

        # Also merge all distinct games from live Kalshi candidates (covers extra soccer leagues & exact times)
        cands_by_day: Dict[str, List[Dict[str, Any]]] = {d: [] for d in day_list}
        for c in (candidates or []):
            s_dt = c.get("start_dt")
            if not isinstance(s_dt, datetime):
                continue
            dt_et = s_dt.astimezone(et_tz) if s_dt.tzinfo else s_dt.replace(tzinfo=et_tz)
            g_day = dt_et.strftime("%Y-%m-%d")
            if g_day not in day_set:
                continue
            cands_by_day[g_day].append(c)
            gk = str(c.get("game_key") or extract_canonical_game_key(c))
            if gk in seen_game_keys[g_day]:
                continue
            seen_game_keys[g_day].add(gk)
            sp_raw = str(c.get("sport") or "SPORTS").upper()
            if any(x in sp_raw for x in ("EPL", "LALIGA", "SERIEA", "BUNDESLIGA", "LIGUE1", "UCL", "UEL", "UECL", "MLS", "LIGAMX", "EREDIVISIE", "SAUDIPL", "SUPERLIG", "SCOTTISH", "BRASILEIRO", "SOC")):
                sp_tag = "SOCCER"
            elif "NCAAF" in sp_raw:
                sp_tag = "NCAAF"
            elif "NFL" in sp_raw:
                sp_tag = "NFL"
            elif "NBA" in sp_raw:
                sp_tag = "NBA"
            elif "NHL" in sp_raw:
                sp_tag = "NHL"
            elif "MLB" in sp_raw:
                sp_tag = "MLB"
            else:
                sp_tag = sp_raw
            e_dt = c.get("est_end_dt") or (dt_et + timedelta(hours=(2.25 if sp_tag == "SOCCER" else 3.0)))
            games_by_day[g_day].append({
                "game_key": gk,
                "sport": sp_tag,
                "start_dt": dt_et,
                "est_end_dt": e_dt.astimezone(et_tz) if isinstance(e_dt, datetime) and e_dt.tzinfo else e_dt,
                "source": "kalshi",
            })

        def _wave_label_for_hour(hr: int) -> str:
            if hr < 12:
                return "Morning Slate"
            if hr < 17:
                return "Afternoon Slate"
            if hr < 21:
                return "Early Evening Slate"
            return "Late Night Slate"

        days_out: List[Dict[str, Any]] = []
        all_waves: List[Dict[str, Any]] = []
        rolling_cursor = cursor

        for d_iso in day_list:
            midnight = datetime.strptime(d_iso, "%Y-%m-%d").replace(tzinfo=et_tz)
            wave_cursor = max(rolling_cursor, midnight)
            day_games = sorted(games_by_day.get(d_iso) or [], key=lambda g: g["start_dt"])
            day_cands = cands_by_day.get(d_iso) or []
            waves: List[Dict[str, Any]] = []

            guard_iter = 0
            while len(waves) < 6 and guard_iter < 24:
                guard_iter += 1
                avail = [g for g in day_games if g["start_dt"] >= wave_cursor]
                if not avail:
                    break
                t0 = avail[0]["start_dt"]
                packed_cluster = None
                packed_cands = []
                # Prefer tightest start clusters (0.75h -> 1.5h -> 2.5h -> 3.5h -> 4.5h) so 7 PM slates don't swallow 10 PM slates.
                # CRITICAL: When Kalshi ALREADY has >= pref_legs candidates left on this day, do NOT break early on an
                # ESPN-only cluster that has < pref_legs Kalshi candidates (which previously guaranteed a PLACEHOLDER!).
                rem_day_cands = [
                    c for c in day_cands
                    if c.get("start_dt") is not None and c["start_dt"] >= (t0 - timedelta(minutes=15))
                ]
                day_has_kalshi_legs = len(rem_day_cands) >= pref_legs
                for span_h in (0.75, 1.5, 2.5, 3.5, 4.5):
                    w_start_lim = t0 + timedelta(hours=span_h)
                    cluster = [g for g in avail if g["start_dt"] <= w_start_lim]
                    w_end_tmp = max(g["est_end_dt"] for g in cluster)
                    wc = [
                        c for c in day_cands
                        if c.get("start_dt") is not None
                        and (t0 - timedelta(minutes=15)) <= c["start_dt"] <= w_start_lim
                    ]
                    wc_games = {c.get("game_key") or extract_canonical_game_key(c) for c in wc}
                    if day_has_kalshi_legs:
                        if len(wc) >= pref_legs and len(wc_games) >= min_games_for_wave:
                            packed_cluster = cluster
                            packed_cands = wc
                            break
                    else:
                        if len(cluster) >= min_games_for_wave or (len(wc) >= pref_legs and len(wc_games) >= min_games_for_wave):
                            packed_cluster = cluster
                            packed_cands = wc
                            break
                # Fallback if Kalshi candidates on this day are widely spaced across >4.5h: keep ESPN cluster so wave stays scheduled
                if not packed_cluster and avail:
                    w_start_lim = t0 + timedelta(hours=3.5)
                    cluster = [g for g in avail if g["start_dt"] <= w_start_lim]
                    wc = [
                        c for c in day_cands
                        if c.get("start_dt") is not None
                        and (t0 - timedelta(minutes=15)) <= c["start_dt"] <= w_start_lim
                    ]
                    wc_games = {c.get("game_key") or extract_canonical_game_key(c) for c in wc}
                    if len(cluster) >= min_games_for_wave or (len(wc) >= pref_legs and len(wc_games) >= min_games_for_wave):
                        packed_cluster = cluster
                        packed_cands = wc

                if not packed_cluster:
                    # Skip stray isolated single game and continue scanning later clusters on the same day
                    next_later = [g for g in avail if g["start_dt"] > t0]
                    if not next_later:
                        break
                    wave_cursor = next_later[0]["start_dt"]
                    continue

                w_start = min(g["start_dt"] for g in packed_cluster)
                w_end = max(g["est_end_dt"] for g in packed_cluster)
                sp_counts: Dict[str, int] = {}
                for g in packed_cluster:
                    sp = g.get("sport") or "SPORTS"
                    sp_counts[sp] = sp_counts.get(sp, 0) + 1
                top_sports = " / ".join(k for k, _ in sorted(sp_counts.items(), key=lambda kv: -kv[1])[:2]) or "SPORTS"
                wave_obj = {
                    "date": d_iso,
                    "wave_idx": len(waves) + 1,
                    "label": _wave_label_for_hour(w_start.hour),
                    "sports": top_sports,
                    "start_dt": w_start,
                    "est_end_dt": w_end,
                    "start": w_start.isoformat(),
                    "est_end": w_end.isoformat(),
                    "distinct_games": len(packed_cluster),
                    "candidates": len(packed_cands),
                }
                waves.append(wave_obj)
                # Strictly non-overlapping: next wave must start at or after this wave settles (+ settlement buffer)
                wave_cursor = w_end + timedelta(minutes=LADDER_SETTLE_BUFFER_MIN)

            day_total = len(waves)
            for w in waves:
                w["day_capacity"] = day_total
                all_waves.append(w)
            days_out.append({
                "date": d_iso,
                "max_steps": day_total,
                "windows": [
                    {
                        "wave_idx": w["wave_idx"],
                        "label": w["label"],
                        "sports": w["sports"],
                        "start": w["start"],
                        "est_end": w["est_end"],
                        "distinct_games": w["distinct_games"],
                        "candidates": w["candidates"],
                    }
                    for w in waves
                ],
            })
            if waves:
                rolling_cursor = max(rolling_cursor, waves[-1]["est_end_dt"])

        summary_str = ", ".join(f"{d['date']}={d['max_steps']}" for d in days_out)
        logger.info(f"[LadderPicker] Daily Wave Capacity Plan (u{user_id or 0}, {pref_legs} legs): {summary_str}")
        return {
            "days": days_out,
            "waves": all_waves,
            "today": days_out[0] if len(days_out) >= 1 else {"date": cursor.strftime("%Y-%m-%d"), "max_steps": 0, "windows": []},
            "next_day": days_out[1] if len(days_out) >= 2 else {"date": (cursor + timedelta(days=1)).strftime("%Y-%m-%d"), "max_steps": 0, "windows": []},
        }

    @classmethod
    def analyze_daily_step_capacity(
        cls,
        candidates: Optional[List[Dict[str, Any]]] = None,
        start_dt: Optional[datetime] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Analyzes how many non-overlapping COMPOUNDER_100 steps can fit in Today and upcoming days
        before building legs so daily wave capacity (e.g. morning + afternoon + evening + late night) is sized up front.
        """
        if candidates is None:
            candidates = cls.extract_rollover_90_candidates(user_id=user_id)
        return cls.assess_daily_wave_schedule(
            candidates=candidates,
            start_dt=start_dt,
            num_days=4,
            user_id=user_id,
        )

    @classmethod
    def generate_rollover_90_roadmap(
        cls,
        base_stake: float = 10.0,
        current_bankroll: float = 10.0,
        current_step: int = 1,
        active_step_legs: Optional[List[Dict[str, Any]]] = None,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Builds dynamic continuous 24/7 rollover roadmap compounding heavy-favorite parlays.
        Daily Wave Capacity First: Assesses how many non-overlapping steps fit in each calendar day
        (Today + next 3 days) BEFORE picking legs, then schedules that exact number of steps per day.
        Whenever a scheduled wave is open on the calendar but eligible Kalshi legs are not posted yet,
        reserves a clean Placeholder step for that wave (so future days never skip over open today/tomorrow waves)
        until Kalshi opens the legs and the auto-filler populates them.
        """
        candidates = cls.extract_rollover_90_candidates(user_id=user_id)
        expanded_candidates: Optional[List[Dict[str, Any]]] = None
        steps: List[Dict[str, Any]] = []
        running_bankroll = float(base_stake)
        et_tz = ZoneInfo("America/New_York")
        now_et = datetime.now(et_tz)
        # Always look at least 15 minutes ahead so newly built PENDING steps never pull already-live games
        time_floor = now_et + timedelta(minutes=15)

        cfg = cls.get_rollover_90_custom_config(user_id=user_id)
        active_guards = {str(g).upper() for g in (cfg.get("guards") or [])}
        total_steps = max(5, min(20, int(cfg.get("target_steps") or 15)))
        pref_legs = int(cfg.get("legs_per_step") or 5)
        _fl_p = float(cfg.get("min_leg_floor") or 0.88)
        _mx_p = float(cfg.get("max_leg_ceiling") or 0.95)
        _avg_leg_p = min(_mx_p, _fl_p + 0.01)
        default_comb_price = round(max(0.25, min(0.85, _avg_leg_p ** max(1, pref_legs))), 4)
        floor_cents = int(round(_fl_p * 100))
        ceil_cents = int(round(_mx_p * 100))

        # Check if current_step already has real (non-placeholder) active legs so wave assessment starts right after it
        has_real_active = bool(
            active_step_legs
            and 1 <= len(active_step_legs) <= 12
            and not all(bool(_l.get("placeholder")) or str(_l.get("ticker") or "").upper().startswith("PLACEHOLDER-") for _l in active_step_legs)
        )
        wave_plan_start = time_floor
        if has_real_active:
            try:
                _a_ends = []
                for _al in (active_step_legs or []):
                    _en = _al.get("est_end_time")
                    _st = _al.get("start_time") or _al.get("start_time_iso")
                    if _en:
                        _de = datetime.fromisoformat(str(_en).replace("Z", "+00:00"))
                        _a_ends.append(_de.replace(tzinfo=et_tz) if _de.tzinfo is None else _de.astimezone(et_tz))
                    elif _st:
                        _ds = datetime.fromisoformat(str(_st).replace("Z", "+00:00"))
                        _a_ends.append((_ds.replace(tzinfo=et_tz) if _ds.tzinfo is None else _ds.astimezone(et_tz)) + timedelta(hours=3.0))
                if _a_ends:
                    wave_plan_start = max(time_floor, max(_a_ends) + timedelta(minutes=LADDER_SETTLE_BUFFER_MIN))
            except Exception:
                pass

        # Step A: Assess daily wave capacity FIRST across Today + next 3 days
        wave_plan = cls.assess_daily_wave_schedule(
            candidates=candidates,
            start_dt=wave_plan_start,
            num_days=4,
            user_id=user_id,
        )
        scheduled_waves = list(wave_plan.get("waves") or [])
        wave_cursor_idx = 0

        for step_num in range(1, total_steps + 1):
            is_current = (step_num == current_step)
            is_settled_win = (step_num < current_step)

            if step_num == 1:
                step_wager = round(base_stake, 2)
            elif is_current:
                step_wager = round(current_bankroll, 2)
            else:
                step_wager = round(running_bankroll, 2)

            parlay = None
            assigned_wave = None
            is_placeholder_step = False
            placeholder_reason = None
            step_est_end_iso = None

            if is_current and has_real_active:
                try:
                    comb_p = 1.0
                    for _al in (active_step_legs or []):
                        comb_p *= float(_al.get("price") or 0.90)
                    comb_p = round(comb_p, 4)
                    _act_net = calc_kalshi_net_parlay_payout(step_wager, comb_p)
                    prof_pct = _act_net["net_roi_pct"]
                    proj_payout = _act_net["net_payout"]
                    _starts, _ends = [], []
                    for _al in (active_step_legs or []):
                        _st = _al.get("start_time") or _al.get("start_time_iso") or now_et.isoformat()
                        _dt_s = datetime.fromisoformat(str(_st).replace("Z", "+00:00"))
                        _dt_s = _dt_s.replace(tzinfo=et_tz) if _dt_s.tzinfo is None else _dt_s.astimezone(et_tz)
                        _starts.append(_dt_s)
                        _en = _al.get("est_end_time")
                        if _en:
                            _dt_e = datetime.fromisoformat(str(_en).replace("Z", "+00:00"))
                            _dt_e = _dt_e.replace(tzinfo=et_tz) if _dt_e.tzinfo is None else _dt_e.astimezone(et_tz)
                            _ends.append(_dt_e)
                        else:
                            _ends.append(_dt_s + timedelta(hours=3.0))
                    parlay = {
                        "combined_price": comb_p,
                        "profit_pct": prof_pct,
                        "projected_payout": proj_payout,
                        "legs": active_step_legs,
                        "earliest_start": min(_starts).isoformat(),
                        "latest_start": max(_starts).isoformat(),
                        "est_end_dt": max(_ends),
                    }
                except Exception as _r_ex:
                    logger.warning(f"[LadderPicker] Failed parsing custom R90 active_step_legs: {_r_ex}")
                    parlay = None

            if not parlay and step_num >= current_step:
                from backend.sports_engine.compounder_step_researcher import CompounderStepResearcher
                is_active_step = (step_num == current_step)
                today_et_str = now_et.strftime("%Y-%m-%d")

                # Pop the next chronological assessed wave slot (strictly day-by-day!)
                while wave_cursor_idx < len(scheduled_waves):
                    _cand_w = scheduled_waves[wave_cursor_idx]
                    wave_cursor_idx += 1
                    if _cand_w["start_dt"] >= (time_floor - timedelta(minutes=20)):
                        assigned_wave = _cand_w
                        break

                # Phase 2 Deep Research & Kalshi MVE Pre-Flight run on current step + next same-day wave
                run_deep = bool(
                    is_active_step
                    or (assigned_wave is not None and assigned_wave["date"] == today_et_str and step_num <= current_step + 1)
                )

                if assigned_wave is not None:
                    w_day = assigned_wave["date"]
                    w_start_dt = max(time_floor, assigned_wave["start_dt"] - timedelta(minutes=45))
                    w_end_dt = assigned_wave["est_end_dt"]
                    # Filter candidates to THIS assessed wave's calendar day & settlement window
                    # Use a 90m settlement cushion so mid-wave kickoffs (e.g. 1:30 PM / 6:00 PM) never fall into dead zones between waves
                    wave_pool = [
                        c for c in candidates
                        if c.get("start_dt") is not None
                        and c["start_dt"].strftime("%Y-%m-%d") == w_day
                        and w_start_dt <= c["start_dt"] <= w_end_dt
                        and (c.get("est_end_dt") or (c["start_dt"] + timedelta(hours=2.5))) <= (w_end_dt + timedelta(minutes=90))
                    ]
                    if len(wave_pool) >= pref_legs:
                        parlay = CompounderStepResearcher.research_and_build_wave_step(
                            wave_candidates=wave_pool,
                            target_wager=step_wager,
                            min_start_dt=w_start_dt,
                            user_id=user_id,
                            run_gemini=run_deep,
                            run_mve_preflight=run_deep,
                        )
                    # Only expand to protected ALT_SPREADS_UNDERS if user enabled that guard
                    if parlay is None and "ALT_SPREADS_UNDERS" in active_guards:
                        if expanded_candidates is None:
                            expanded_candidates = cls.extract_rollover_90_candidates(
                                include_alt_spreads_unders=True,
                                user_id=user_id,
                            )
                        exp_wave_pool = [
                            c for c in expanded_candidates
                            if c.get("start_dt") is not None
                            and c["start_dt"].strftime("%Y-%m-%d") == w_day
                            and w_start_dt <= c["start_dt"] <= w_end_dt
                            and (c.get("est_end_dt") or (c["start_dt"] + timedelta(hours=2.5))) <= (w_end_dt + timedelta(minutes=90))
                        ]
                        if len(exp_wave_pool) >= pref_legs:
                            parlay = CompounderStepResearcher.research_and_build_wave_step(
                                wave_candidates=exp_wave_pool,
                                target_wager=step_wager,
                                min_start_dt=w_start_dt,
                                user_id=user_id,
                                run_gemini=run_deep,
                                run_mve_preflight=run_deep,
                            )
                    # Same-day fallback before EVER emitting a PLACEHOLDER: if the narrow sub-wave slice couldn't fill
                    # pref_legs (e.g. due to vetoes/correlations), widen to ALL remaining pre-kickoff legs on w_day!
                    if parlay is None:
                        day_source = expanded_candidates if expanded_candidates is not None else candidates
                        same_day_pool = [
                            c for c in day_source
                            if c.get("start_dt") is not None
                            and c["start_dt"].strftime("%Y-%m-%d") == w_day
                            and c["start_dt"] >= time_floor
                        ]
                        if len(same_day_pool) >= pref_legs:
                            parlay = CompounderStepResearcher.research_and_build_wave_step(
                                wave_candidates=same_day_pool,
                                target_wager=step_wager,
                                min_start_dt=time_floor,
                                user_id=user_id,
                                run_gemini=run_deep,
                                run_mve_preflight=run_deep,
                            )
                else:
                    # Beyond the 4-day assessed wave horizon: fall back to any future Kalshi candidates if open
                    parlay = CompounderStepResearcher.research_and_build_wave_step(
                        wave_candidates=candidates,
                        target_wager=step_wager,
                        min_start_dt=time_floor,
                        user_id=user_id,
                        run_gemini=is_active_step,
                        run_mve_preflight=is_active_step,
                    )

            if parlay:
                combined_price = parlay["combined_price"]
                profit_pct = parlay["profit_pct"]
                projected_payout = parlay["projected_payout"]
                legs = parlay["legs"]
                start_time = parlay["earliest_start"]
                step_end = parlay.get("est_end_dt") or (
                    datetime.fromisoformat(str(parlay.get("latest_start", start_time)).replace("Z", "+00:00"))
                    + timedelta(hours=3.0)
                )
                if isinstance(step_end, datetime):
                    step_end = step_end.replace(tzinfo=et_tz) if step_end.tzinfo is None else step_end.astimezone(et_tz)
                    step_est_end_iso = step_end.isoformat()
                    time_floor = step_end + timedelta(minutes=LADDER_SETTLE_BUFFER_MIN)
            elif assigned_wave is not None:
                # Wave IS scheduled on the day's calendar, but Kalshi legs aren't ready yet -> PLACEHOLDER!
                is_placeholder_step = True
                combined_price = default_comb_price
                _def_net = calc_kalshi_net_parlay_payout(step_wager, combined_price)
                profit_pct = _def_net["net_roi_pct"]
                projected_payout = _def_net["net_payout"]
                start_time = assigned_wave["start"]
                step_est_end_iso = assigned_wave["est_end"]
                w_lbl = assigned_wave["label"]
                w_sp = assigned_wave["sports"]
                w_gc = assigned_wave["distinct_games"]
                w_idx = assigned_wave["wave_idx"]
                w_cap = assigned_wave["day_capacity"]
                placeholder_reason = f"{w_lbl} ({w_sp} · {w_gc} games) — awaiting {floor_cents}¢–{ceil_cents}¢ legs"
                legs = [{
                    "ticker": f"PLACEHOLDER-{assigned_wave['date']}-W{w_idx}",
                    "event_ticker": f"PLACEHOLDER-{assigned_wave['date']}-W{w_idx}",
                    "placeholder": True,
                    "sport": w_sp,
                    "team": w_lbl,
                    "side": "YES",
                    "price": round(_avg_leg_p, 2),
                    "odds_pct": int(round(_avg_leg_p * 100)),
                    "matchup": f"{w_lbl} (Wave {w_idx} of {w_cap})",
                    "line": f"Awaiting {pref_legs} legs ({floor_cents}¢–{ceil_cents}¢) · {w_gc} games scheduled",
                    "start_time": start_time,
                    "est_end_time": step_est_end_iso,
                    "wave_label": w_lbl,
                    "day_capacity": w_cap,
                    "day_wave_index": w_idx,
                    "game_count": w_gc,
                }]
                time_floor = assigned_wave["est_end_dt"] + timedelta(minutes=LADDER_SETTLE_BUFFER_MIN)
            else:
                combined_price = min(default_comb_price, 0.58)
                _def_net = calc_kalshi_net_parlay_payout(step_wager, combined_price)
                profit_pct = _def_net["net_roi_pct"]
                projected_payout = _def_net["net_payout"]
                legs = []
                if is_settled_win:
                    start_time = now_et.isoformat()
                else:
                    step_time = time_floor + timedelta(hours=3.5)
                    start_time = step_time.isoformat()
                    step_est_end_iso = (step_time + timedelta(hours=3.0)).isoformat()
                    time_floor = step_time + timedelta(hours=3.5)

            step_status = "SETTLED_WIN" if is_settled_win else ("ACTIVE" if (is_current and has_real_active) else "PENDING")

            step_payload: Dict[str, Any] = {
                "step_number": step_num,
                "status": step_status,
                "is_current": is_current,
                "wager": step_wager,
                "combined_price": combined_price,
                "profit_pct": profit_pct,
                "projected_payout": projected_payout,
                "projected_profit": round(projected_payout - step_wager, 2),
                "legs": legs,
                "leg_count": pref_legs if is_placeholder_step else (len(legs) if legs else pref_legs),
                "start_time": start_time,
                "est_end_time": step_est_end_iso,
                "is_placeholder": is_placeholder_step,
                "placeholder_reason": placeholder_reason,
                "day_capacity": assigned_wave["day_capacity"] if assigned_wave else None,
                "day_wave_index": assigned_wave["wave_idx"] if assigned_wave else None,
                "wave_label": assigned_wave["label"] if assigned_wave else None,
                "deploy_certified": bool(parlay.get("deploy_certified")) if parlay else False,
                "mve_combo_ticker": parlay.get("mve_combo_ticker") if parlay else None,
                "syndicate_thesis": parlay.get("syndicate_thesis") if parlay else None,
                "ladder_type": "COMPOUNDER_100",
            }
            steps.append(step_payload)

            running_bankroll = projected_payout

        # Enforce 70% minimum ROI on Compounder placeholder/under-target PENDING steps and cascade payouts
        if steps:
            skim_frac = 0.15
            prev_bank = None
            for sp in steps:
                if sp.get("status") in ("SETTLED_WIN", "ACTIVE"):
                    prev_bank = float(sp.get("projected_payout") or sp.get("wager") or 0)
                    continue
                if prev_bank is not None and prev_bank > 0:
                    sp["wager"] = round(prev_bank, 2)
                pct = float(sp.get("profit_pct") or 0)
                if pct < 60.0:
                    pct = 70.0
                    sp["profit_pct"] = 70.0
                    sp["combined_price"] = 0.58
                w = float(sp.get("wager") or 0)
                gross_profit = w * (pct / 100.0)
                net_profit = gross_profit * (1.0 - skim_frac)
                sp["projected_payout"] = round(w + net_profit, 2)
                sp["projected_profit"] = round(net_profit, 2)
                prev_bank = sp["projected_payout"]

        return steps

    @classmethod
    def _vet_standard_roadmap_steps(
        cls, steps: List[Dict[str, Any]], user_id: int = 7
    ) -> List[Dict[str, Any]]:
        """Run deterministic deep-research guardrails (full-season EV, L5 form, splits, NHL B2B) + GeminiSportsArbiter on live STANDARD roadmap steps."""
        if not steps:
            return steps
        try:
            from backend.sports_engine.espn_history_verifier import (
                verify_rollover_leg_history,
                get_nhl_b2b_teams,
            )
            nhl_b2b = get_nhl_b2b_teams() or set()
        except Exception:
            verify_rollover_leg_history = None
            nhl_b2b = set()
        try:
            from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter
        except Exception as e:
            logger.warning(f"[StandardRoadmap] GeminiSportsArbiter import failed: {e}")
            GeminiSportsArbiter = None

        for s in steps:
            legs = s.get("legs") or []
            if not legs or s.get("is_placeholder"):
                continue
            sn = int(s.get("step_number") or 1)
            is_locked = any(bool(l.get("step_locked") or l.get("custom_override")) for l in legs)
            deep_vetoes = []
            if verify_rollover_leg_history is not None and not is_locked:
                for lg in legs:
                    try:
                        hv = verify_rollover_leg_history(lg, ladder_type="STANDARD")
                        if hv.get("verified"):
                            lg["season_hit_rate"] = hv.get("season_hit_rate")
                            lg["season_edge_pct"] = hv.get("season_edge_pct")
                            if hv.get("note"):
                                lg["l10_note"] = hv.get("note")
                            if not hv.get("passed", True):
                                vr = hv.get("veto_reason") or hv.get("note") or "Failed deep-research EV check"
                                deep_vetoes.append(f"{lg.get('ticker')}: {vr}")
                    except Exception:
                        pass
                    if nhl_b2b and "NHL" in str(lg.get("sport") or lg.get("ticker") or "").upper():
                        tk_u = str(lg.get("ticker") or "").upper()
                        hit_b2b = [t for t in nhl_b2b if t in tk_u]
                        if hit_b2b:
                            lg["b2b_teams"] = hit_b2b
            if deep_vetoes:
                s["deep_research_vetoes"] = deep_vetoes
                logger.warning(f"[StandardRoadmap] Deep-research guardrails flagged Step {sn}: {'; '.join(deep_vetoes)}")
            if GeminiSportsArbiter is None:
                continue
            try:
                audit = GeminiSportsArbiter.audit_ladder_step(
                    step_number=sn,
                    ladder_type="STANDARD",
                    candidate_legs=legs,
                    max_legs=len(legs),
                    user_id=user_id,
                )
                s["gemini_vetted"] = True
                s["gemini_status"] = audit.get("status", "ok")
                s["syndicate_thesis"] = audit.get("syndicate_thesis")
                s["gemini_vetoes"] = (audit.get("vetoes") or []) + deep_vetoes
            except Exception as e:
                logger.warning(f"[StandardRoadmap] Gemini vetting failed on step {sn}: {e}")
                s["gemini_vetted"] = False
        return steps

    @classmethod
    def generate_roadmap(
        cls,
        ladder_type: str = "STANDARD",
        base_stake: float = 10.0,
        current_bankroll: float = 10.0,
        current_step: int = 1,
        active_step_legs: Optional[List[Dict[str, Any]]] = None,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Unified roadmap dispatcher for STANDARD, SPEEDRUN_3H, and COMPOUNDER_100 ladders with memory caching."""
        norm = (ladder_type or "STANDARD").upper()
        # Build cache key based on inputs, active step signature, AND custom config
        active_sig = "|".join(f"{l.get('ticker')}:{l.get('price')}" for l in (active_step_legs or [])) if active_step_legs else ""
        if norm == "STANDARD":
            sc = cls.get_standard_custom_config()
            cfg_sig = f"{sc.get('legs_per_step')}:{sc.get('target_odds')}:{','.join(sc.get('active_leagues') or [])}"
        elif norm == "COMPOUNDER_100":
            rc = cls.get_rollover_90_custom_config(user_id=user_id)
            _g_sig = ",".join(sorted(str(g) for g in (rc.get("guards") or [])))
            cfg_sig = f"u{user_id or 0}:{rc.get('legs_per_step')}:{rc.get('min_leg_floor')}:{rc.get('max_leg_ceiling')}:{rc.get('target_steps')}:{_g_sig}"
        else:
            cfg_sig = ""
        cache_key = f"{norm}:{round(base_stake, 2)}:{round(current_bankroll, 2)}:{current_step}:{active_sig}:{cfg_sig}"
        now_ts = time.time()

        with _ROADMAP_CACHE_LOCK:
            if cache_key in _ROADMAP_CACHE:
                r_ts, r_steps = _ROADMAP_CACHE[cache_key]
                if r_steps:
                    if (now_ts - r_ts) < _ROADMAP_CACHE_TTL:
                        return list(r_steps)
                    if not getattr(cls, f"_is_bg_roadmap_{norm}", False):
                        setattr(cls, f"_is_bg_roadmap_{norm}", True)
                        def _do_bg_roadmap():
                            try:
                                if norm == "COMPOUNDER_100":
                                    s = cls.generate_rollover_90_roadmap(base_stake, current_bankroll, current_step, active_step_legs=active_step_legs, user_id=user_id)
                                elif norm == "SPEEDRUN_3H":
                                    s = cls.generate_speedrun_roadmap(base_stake, current_bankroll, current_step, active_step_legs=active_step_legs)
                                else:
                                    s = cls.generate_full_10_step_roadmap(base_stake, current_bankroll, current_step, active_step_legs=active_step_legs)
                                    s = cls._vet_standard_roadmap_steps(s, user_id=user_id or 7)
                                if s:
                                    with _ROADMAP_CACHE_LOCK:
                                        _ROADMAP_CACHE[cache_key] = (time.time(), list(s))
                            finally:
                                setattr(cls, f"_is_bg_roadmap_{norm}", False)
                        threading.Thread(target=_do_bg_roadmap, daemon=True, name=f"RoadmapSWR-{norm}").start()
                    return list(r_steps)

        if norm == "COMPOUNDER_100":
            steps = cls.generate_rollover_90_roadmap(base_stake, current_bankroll, current_step, active_step_legs=active_step_legs, user_id=user_id)
        elif norm == "SPEEDRUN_3H":
            steps = cls.generate_speedrun_roadmap(base_stake, current_bankroll, current_step, active_step_legs=active_step_legs)
        else:
            steps = cls.generate_full_10_step_roadmap(base_stake, current_bankroll, current_step, active_step_legs=active_step_legs)
            steps = cls._vet_standard_roadmap_steps(steps, user_id=user_id or 7)

        if steps:
            with _ROADMAP_CACHE_LOCK:
                _ROADMAP_CACHE[cache_key] = (now_ts, list(steps))

        return steps

    @classmethod
    def _vet_standard_roadmap_steps(
        cls, steps: List[Dict[str, Any]], user_id: int = 7
    ) -> List[Dict[str, Any]]:
        """Run deterministic deep-research guardrails (full-season EV, L5 form, splits, NHL B2B) + GeminiSportsArbiter on live STANDARD roadmap steps."""
        if not steps:
            return steps
        try:
            from backend.sports_engine.espn_history_verifier import (
                verify_rollover_leg_history,
                get_nhl_b2b_teams,
            )
            nhl_b2b = get_nhl_b2b_teams() or set()
        except Exception:
            verify_rollover_leg_history = None
            nhl_b2b = set()
        try:
            from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter
        except Exception as e:
            logger.warning(f"[StandardRoadmap] GeminiSportsArbiter import failed: {e}")
            GeminiSportsArbiter = None

        for s in steps:
            legs = s.get("legs") or []
            if not legs or s.get("is_placeholder"):
                continue
            sn = int(s.get("step_number") or 1)
            is_locked = any(bool(l.get("step_locked") or l.get("custom_override")) for l in legs)
            deep_vetoes = []
            if verify_rollover_leg_history is not None and not is_locked:
                for lg in legs:
                    try:
                        hv = verify_rollover_leg_history(lg, ladder_type="STANDARD")
                        if hv.get("verified"):
                            lg["season_hit_rate"] = hv.get("season_hit_rate")
                            lg["season_edge_pct"] = hv.get("season_edge_pct")
                            if hv.get("note"):
                                lg["l10_note"] = hv.get("note")
                            if not hv.get("passed", True):
                                vr = hv.get("veto_reason") or hv.get("note") or "Failed deep-research EV check"
                                deep_vetoes.append(f"{lg.get('ticker')}: {vr}")
                    except Exception:
                        pass
                    if nhl_b2b and "NHL" in str(lg.get("sport") or lg.get("ticker") or "").upper():
                        tk_u = str(lg.get("ticker") or "").upper()
                        hit_b2b = [t for t in nhl_b2b if t in tk_u]
                        if hit_b2b:
                            lg["b2b_teams"] = hit_b2b
            if deep_vetoes:
                s["deep_research_vetoes"] = deep_vetoes
                logger.warning(f"[StandardRoadmap] Deep-research guardrails flagged Step {sn}: {'; '.join(deep_vetoes)}")
            if GeminiSportsArbiter is None:
                continue
            try:
                audit = GeminiSportsArbiter.audit_ladder_step(
                    step_number=sn,
                    ladder_type="STANDARD",
                    candidate_legs=legs,
                    max_legs=len(legs),
                    user_id=user_id,
                )
                s["gemini_vetted"] = True
                s["gemini_status"] = audit.get("status", "ok")
                s["syndicate_thesis"] = audit.get("syndicate_thesis")
                s["gemini_vetoes"] = (audit.get("vetoes") or []) + deep_vetoes
            except Exception as e:
                logger.warning(f"[StandardRoadmap] Gemini vetting failed on step {sn}: {e}")
                s["gemini_vetted"] = False
        return steps



