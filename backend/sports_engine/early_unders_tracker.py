"""
Early-settling unders paper tracker (no money, record only).

Dec 14 test: 1st-half / 1st-quarter totals bet as UNDER (the "NO" side of Kalshi's "Over X" market) at
85-89c, where both teams' last-10 1H/1Q totals stayed under the line >= 85% of the time, won 89.3% vs an
average price of 87.4c over 392 games. The edge was not consistent (+3.1 then +0.5), so this tracker records
every qualifying leg going forward, without placing any order, so the edge can be confirmed or dropped.

Every 15 minutes it:
  1. Scans open Kalshi 1H/1Q total markets that are allowed in Kalshi combos (NBA, NFL, NCAAF, NCAAMB).
  2. For games starting in 15-75 minutes, records the UNDER side when it costs 85-89c with a spread <= 5c,
     together with its last-10 research (both teams' last 10 games scored on that period and line).
  3. Fills in the result once Kalshi settles the market.

Results: backend/data/early_unders_paper.json. Summary: get_summary() / a log line after each settle pass.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
ESPN = "https://site.api.espn.com/apis/site/v2/sports"

_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
STORE_PATH = os.path.join(_DATA_DIR, "early_unders_paper.json")
ESPN_CACHE_DIR = os.path.join(_DATA_DIR, "espn_linescores")

# series -> (league, period)
SERIES: Dict[str, Tuple[str, str]] = {
    "KXNBA1HTOTAL": ("NBA", "1H"),
    "KXNBA1QTOTAL": ("NBA", "1Q"),
    "KXNFL1HTOTAL": ("NFL", "1H"),
    "KXNFL1QTOTAL": ("NFL", "1Q"),
    "KXNCAAF1HTOTAL": ("NCAAF", "1H"),
    "KXNCAAMB1HTOTAL": ("NCAAMB", "1H"),
}
# league -> (espn path, extra params, days of history needed for 10 games per team)
LEAGUES: Dict[str, Tuple[str, Dict[str, str], int]] = {
    "NBA": ("basketball/nba", {}, 35),
    "NCAAMB": ("basketball/mens-college-basketball", {"groups": "50", "limit": "500"}, 40),
    "NFL": ("football/nfl", {}, 120),
    "NCAAF": ("football/college-football", {"groups": "80", "limit": "500"}, 120),
}
PRICE_MIN, PRICE_MAX = 0.85, 0.89
MAX_SPREAD = 0.05
RESEARCH_MIN = 85.0
MIN_HISTORY_GAMES = 12
WINDOW_MIN, WINDOW_MAX = timedelta(minutes=15), timedelta(minutes=75)
LOOP_SECONDS = 15 * 60

_lock = threading.Lock()
_started = False
_MON = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
_STOP = {"st", "state", "the", "of", "university", "college", "u", "fc"}


# ── storage ───────────────────────────────────────────────────────────────────────────────
def _load() -> Dict[str, Any]:
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"legs": {}}


def _save(store: Dict[str, Any]) -> None:
    os.makedirs(_DATA_DIR, exist_ok=True)
    tmp = STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=1)
    os.replace(tmp, STORE_PATH)


# ── http ──────────────────────────────────────────────────────────────────────────────────
def _get(url: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    for i in range(5):
        try:
            r = requests.get(url, params=params, timeout=20)
            if r.status_code == 429:
                time.sleep(2 + 2 * i)
                continue
            if r.status_code != 200:
                return None
            return r.json()
        except Exception:
            time.sleep(1 + i)
    return None


# ── ESPN period scores (completed past days cached on disk) ───────────────────────────────
_MEM: Dict[Tuple[str, str], Tuple[float, List[Dict[str, Any]]]] = {}


def _espn_day(lg: str, d: date) -> List[Dict[str, Any]]:
    hit = _MEM.get((lg, d.isoformat()))
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    games = _espn_day_fetch(lg, d)
    _MEM[(lg, d.isoformat())] = (time.time(), games)
    return games


def _espn_day_fetch(lg: str, d: date) -> List[Dict[str, Any]]:
    path, extra, _ = LEAGUES[lg]
    cache_file = os.path.join(ESPN_CACHE_DIR, f"{lg}_{d.isoformat()}.json")
    final_day = d < (datetime.now(ET).date() - timedelta(days=1))
    if final_day and os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    j = _get(f"{ESPN}/{path}/scoreboard", {"dates": d.strftime("%Y%m%d"), **extra})
    if j is None:
        return []
    games = []
    for ev in j.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        teams = []
        for t in comp.get("competitors", []):
            tm = t.get("team", {})
            teams.append({
                "id": str(tm.get("id") or ""),
                "names": " ".join(str(tm.get(k) or "") for k in ("displayName", "shortDisplayName", "location", "abbreviation", "name", "nickname")),
                "ls": [float(x.get("value", 0) or 0) for x in (t.get("linescores") or [])],
            })
        if len(teams) == 2:
            games.append({
                "date": d.isoformat(),
                "start": ev.get("date"),
                "completed": bool(comp.get("status", {}).get("type", {}).get("completed")),
                "teams": teams,
            })
    if final_day:
        try:
            os.makedirs(ESPN_CACHE_DIR, exist_ok=True)
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(games, f)
        except Exception:
            pass
    return games


def _period_points(ls: List[float], lg: str, period: str) -> Optional[float]:
    if not ls:
        return None
    if period == "1Q" or lg == "NCAAMB":  # college basketball plays halves
        return ls[0]
    return sum(ls[:2]) if len(ls) >= 2 else None


def _toks(x: str) -> set:
    x = x.lower().replace("st.", "state").replace("&", "and")
    return {w for w in re.split(r"[^a-z0-9]+", x) if w and w not in _STOP}


def _match_team(name: str, game: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    nt = _toks(name)
    sc = sorted(((len(nt & _toks(t["names"])) / max(1, len(nt)), i) for i, t in enumerate(game["teams"])), reverse=True)
    if sc[0][0] >= 0.5 and sc[0][0] > sc[1][0]:
        return game["teams"][sc[0][1]]
    return None


def _parse_market_game(m: Dict[str, Any]) -> Optional[Tuple[date, str, str]]:
    mm = re.search(r"-(\d\d)([A-Z]{3})(\d\d)", m.get("event_ticker") or "")
    rr = re.search(r"of the\s+(.*?)\s+vs\.?\s+(.*?)\s+(?:Pro Basketball|Pro Football|men's college basketball|college football)",
                   m.get("rules_primary") or "", re.I)
    if not mm or not rr:
        return None
    d = date(2000 + int(mm.group(1)), _MON[mm.group(2)], int(mm.group(3)))
    return d, re.sub(r"^.*\bof the\s+", "", rr.group(1)), rr.group(2)


def _l10_under(lg: str, period: str, line: float, team_ids: List[str], before: date) -> Tuple[int, int]:
    """Both teams' last 10 completed games before `before`: how often the period total stayed under `line`."""
    _, _, hist_days = LEAGUES[lg]
    per_team: Dict[str, List[Tuple[str, float]]] = {tid: [] for tid in team_ids}
    for back in range(1, hist_days + 1):
        if all(len(v) >= 10 for v in per_team.values()):
            break
        d = before - timedelta(days=back)
        for g in _espn_day(lg, d):
            if not g["completed"]:
                continue
            ids = [t["id"] for t in g["teams"]]
            p = [_period_points(t["ls"], lg, period) for t in g["teams"]]
            if None in p:
                continue
            for tid in team_ids:
                if tid in ids and len(per_team[tid]) < 10:
                    per_team[tid].append((g["date"], p[0] + p[1]))
    hits = total = 0
    for games in per_team.values():
        for _, tot in games:
            total += 1
            hits += int(tot < line)
    return hits, total


# ── scan / settle ─────────────────────────────────────────────────────────────────────────
def scan_once() -> int:
    now = datetime.now(timezone.utc)
    added = 0
    store = _load()
    legs = store.setdefault("legs", {})
    sched_cache: Dict[Tuple[str, date], List[Dict[str, Any]]] = {}
    for series, (lg, period) in SERIES.items():
        # Open markets' close_time is the latest possible expiry (days out), so filter by game date instead.
        today_et = now.astimezone(ET).date()
        wanted = {today_et.strftime("%y%b%d").upper(), (today_et + timedelta(days=1)).strftime("%y%b%d").upper()}
        markets: List[Dict[str, Any]] = []
        cursor = None
        for _page in range(5):
            params: Dict[str, Any] = {"series_ticker": series, "status": "open", "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            j = _get(f"{KALSHI}/markets", params)
            markets += (j or {}).get("markets", [])
            cursor = (j or {}).get("cursor")
            if not cursor or not (j or {}).get("markets"):
                break
        for m in markets:
            if not any(f"-{w}" in str(m.get("event_ticker") or "") for w in wanted):
                continue
            tk = m.get("ticker")
            if not tk or tk in legs or m.get("floor_strike") is None:
                continue
            try:
                yb = float(m.get("yes_bid_dollars") or 0)
                ya = float(m.get("yes_ask_dollars") or 0)
            except (TypeError, ValueError):
                continue
            if not (0 < yb < ya < 1) or (ya - yb) > MAX_SPREAD:
                continue
            no_cost = round(1.0 - yb, 2)
            if not (PRICE_MIN <= no_cost <= PRICE_MAX + 1e-9):
                continue
            parsed = _parse_market_game(m)
            if not parsed:
                continue
            gdate, name_a, name_b = parsed
            game = None
            for dd in (gdate, gdate + timedelta(days=1)):
                key = (lg, dd)
                if key not in sched_cache:
                    sched_cache[key] = _espn_day(lg, dd)
                for g in sched_cache[key]:
                    ta, tb = _match_team(name_a, g), _match_team(name_b, g)
                    if ta and tb and ta is not tb:
                        game = g
                        break
                if game:
                    break
            if not game or not game.get("start"):
                continue
            try:
                start = datetime.fromisoformat(str(game["start"]).replace("Z", "+00:00"))
            except Exception:
                continue
            if not (WINDOW_MIN <= (start - now) <= WINDOW_MAX):
                continue
            line = float(m["floor_strike"])
            hits, total = _l10_under(lg, period, line, [t["id"] for t in game["teams"]], start.astimezone(ET).date())
            rate = round(hits / total * 100.0, 1) if total else None
            legs[tk] = {
                "ticker": tk,
                "series": series,
                "league": lg,
                "period": period,
                "side": "NO",
                "line": line,
                "title": f"{period} under {line} — {name_a} vs {name_b}",
                "game_start": start.isoformat(),
                "recorded_at": now.isoformat(),
                "price": no_cost,
                "spread": round(ya - yb, 2),
                "l10_hits": hits,
                "l10_total": total,
                "l10_under_rate": rate,
                "passes_research": bool(rate is not None and total >= MIN_HISTORY_GAMES and rate >= RESEARCH_MIN),
                "result": None,
                "won": None,
            }
            added += 1
        time.sleep(0.5)
    if added:
        with _lock:
            latest = _load()
            latest.setdefault("legs", {}).update({k: v for k, v in legs.items() if k not in latest["legs"]})
            _save(latest)
        logger.info(f"[EarlyUnders] Recorded {added} new paper leg(s) (no orders placed).")
    return added


def settle_once() -> int:
    with _lock:
        store = _load()
    open_legs = [l for l in store.get("legs", {}).values() if l.get("result") is None]
    now = datetime.now(timezone.utc)
    done = 0
    for leg in open_legs:
        try:
            if datetime.fromisoformat(leg["game_start"]) > now:
                continue
        except Exception:
            pass
        j = _get(f"{KALSHI}/markets/{leg['ticker']}")
        mk = (j or {}).get("market") or {}
        res = mk.get("result")
        if res in ("yes", "no"):
            leg["result"] = res
            leg["won"] = (res == "no")
            done += 1
        time.sleep(0.3)
    if done:
        with _lock:
            latest = _load()
            for leg in open_legs:
                if leg.get("result") is not None and leg["ticker"] in latest.get("legs", {}):
                    latest["legs"][leg["ticker"]].update(result=leg["result"], won=leg["won"])
            _save(latest)
        s = get_summary()
        r = s["passes_research"]
        logger.info(
            f"[EarlyUnders] Settled {done}. Research-passing legs: {r['settled']} settled, "
            f"won {r['win_pct']}% vs avg price {r['avg_price_c']}c (diff {r['diff_pts']:+} pts). No orders placed."
        )
    return done


def get_summary() -> Dict[str, Any]:
    legs = list(_load().get("legs", {}).values())

    def _agg(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        s = [r for r in rows if r.get("won") is not None]
        n = len(s)
        if not n:
            return {"recorded": len(rows), "settled": 0, "win_pct": None, "avg_price_c": None, "diff_pts": 0.0}
        win = sum(1 for r in s if r["won"]) / n * 100.0
        px = sum(r["price"] for r in s) / n * 100.0
        return {"recorded": len(rows), "settled": n, "win_pct": round(win, 1), "avg_price_c": round(px, 1), "diff_pts": round(win - px, 1)}

    out = {
        "all": _agg(legs),
        "passes_research": _agg([l for l in legs if l.get("passes_research")]),
        "fails_research": _agg([l for l in legs if not l.get("passes_research")]),
        "by_series": {},
    }
    for sr in SERIES:
        out["by_series"][sr] = _agg([l for l in legs if l.get("series") == sr and l.get("passes_research")])
    return out


def _loop() -> None:
    while True:
        try:
            scan_once()
        except Exception as e:
            logger.warning(f"[EarlyUnders] scan error: {e}")
        try:
            settle_once()
        except Exception as e:
            logger.warning(f"[EarlyUnders] settle error: {e}")
        time.sleep(LOOP_SECONDS)


def start_early_unders_tracker() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="EarlyUndersPaperTracker").start()
