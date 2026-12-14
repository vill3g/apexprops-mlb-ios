"""
Sports decision log (audit Dec 14 2026).

Records every automated sports bet AT THE MOMENT IT IS PLACED - each leg's ticker, side,
price paid and the model's probability - and later fills in how each leg actually settled.
That is the data needed to answer "does the model beat the price?" honestly. (The older
quant_lab sports_history table recorded AI probabilities after markets had closed, so it
cannot be used for that.)

Storage: backend/data/sports_decisions.db
  bets(bet_id, ts, user_id, mode, strategy, wager, combined_price, order_id, n_legs)
  legs(bet_id, idx, ticker, side, price, model_prob, start_time, result, won, resolved_at)

Logging never raises: a failure here must never affect trading.
"""
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")
_LOCK = threading.Lock()
_RESOLVER_STARTED = False
RESOLVE_EVERY_SECONDS = 15 * 60
RESOLVE_BATCH = 60
GIVE_UP_AFTER_DAYS = 10


def _db_path() -> str:
    from backend.database.models import DATA_DIR
    return os.path.join(os.path.abspath(DATA_DIR), "sports_decisions.db")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(), timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS bets (
               bet_id TEXT PRIMARY KEY, ts REAL NOT NULL, user_id INTEGER, mode TEXT,
               strategy TEXT, wager REAL, combined_price REAL, order_id TEXT, n_legs INTEGER)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS legs (
               bet_id TEXT NOT NULL, idx INTEGER NOT NULL, ticker TEXT, side TEXT, price REAL,
               model_prob REAL, start_time TEXT, result TEXT, won INTEGER, resolved_at REAL,
               PRIMARY KEY (bet_id, idx))"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS legs_unresolved ON legs(result) WHERE result IS NULL")
    return conn


def _f(v) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _prob(leg: Dict[str, Any]) -> Optional[float]:
    """Model probability for the leg on a 0-1 scale, from whichever field the strategy uses."""
    for k in ("model_prob", "calibrated_prob", "gemini_confidence", "confidence", "ai_win_prob"):
        v = _f(leg.get(k))
        if v is not None and v > 0:
            return round(v / 100.0 if v > 1.0 else v, 4)
    return None


def _price(leg: Dict[str, Any]) -> Optional[float]:
    for k in ("price", "entry_price", "ask", "odds_pct"):
        v = _f(leg.get(k))
        if v is not None and v > 0:
            return round(v / 100.0 if v > 1.0 else v, 4)
    return None


def log_bet(user_id: int, strategy: str, legs: Iterable[Dict[str, Any]], wager: float,
            result: Optional[Dict[str, Any]] = None, mode: Optional[str] = None,
            combined_price: Optional[float] = None) -> Optional[str]:
    """Record one placed bet (single or parlay). Call only after the order was accepted."""
    try:
        legs = [l for l in (legs or []) if isinstance(l, dict) and l.get("ticker")]
        if not legs:
            return None
        if mode is None:
            try:
                from backend.database.models import get_user_by_id, get_user_universe_mode
                mode = get_user_universe_mode(get_user_by_id(user_id), "SPORTS")
            except Exception:
                mode = None
        result = result if isinstance(result, dict) else {}
        order_id = str(result.get("combo_id") or result.get("order_id") or "") or None
        if combined_price is None:
            prices = [_price(l) for l in legs]
            if all(p is not None for p in prices):
                combined_price = 1.0
                for p in prices:
                    combined_price *= p
        bet_id = f"bet_{int(time.time())}_{uuid.uuid4().hex[:8]}"
        with _LOCK:
            conn = _connect()
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO bets VALUES (?,?,?,?,?,?,?,?,?)",
                        (bet_id, time.time(), int(user_id), str(mode or "").upper() or None,
                         str(strategy or "").upper() or None, _f(wager),
                         round(combined_price, 4) if combined_price else None, order_id, len(legs)),
                    )
                    conn.executemany(
                        "INSERT INTO legs (bet_id, idx, ticker, side, price, model_prob, start_time) VALUES (?,?,?,?,?,?,?)",
                        [(bet_id, i, str(l.get("ticker")), str(l.get("side") or "YES").upper(), _price(l), _prob(l),
                          str(l.get("start_time") or l.get("start_time_iso") or "") or None)
                         for i, l in enumerate(legs)],
                    )
            finally:
                conn.close()
        return bet_id
    except Exception as e:
        logger.warning(f"[SportsDecisionLog] could not log bet for user {user_id}: {e}")
        return None


def _start_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=_ET)
    except ValueError:
        return None


def resolve_pending(limit: int = RESOLVE_BATCH) -> int:
    """Fill in results for legs whose game should be over. Returns how many were resolved."""
    from backend.btc.kalshi_trader import kalshi_trader
    now = datetime.now(_ET)
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT l.bet_id, l.idx, l.ticker, l.side, l.start_time, b.ts FROM legs l "
                "JOIN bets b ON b.bet_id = l.bet_id WHERE l.result IS NULL ORDER BY b.ts LIMIT ?",
                (limit * 3,),
            ).fetchall()
        finally:
            conn.close()
    done = 0
    checked = 0
    for bet_id, idx, ticker, side, start_time, ts in rows:
        st = _start_dt(start_time)
        logged = datetime.fromtimestamp(ts, _ET)
        ready_at = (st + timedelta(hours=4)) if st else (logged + timedelta(hours=8))
        if now < ready_at:
            continue
        if checked >= limit:
            break
        checked += 1
        res = ""
        try:
            r = kalshi_trader.get_market_result(ticker, fail_fast=True)
            res = str(r.get("result") or "").upper()
            status = str(r.get("status") or "").lower()
            if not res and status in ("finalized", "settled") and r.get("success"):
                res = "VOID"
        except Exception as e:
            logger.debug(f"[SportsDecisionLog] result lookup failed for {ticker}: {e}")
        if not res and now - logged > timedelta(days=GIVE_UP_AFTER_DAYS):
            res = "UNKNOWN"
        if not res:
            continue
        won = None if res not in ("YES", "NO") else int(res == str(side or "YES").upper())
        with _LOCK:
            conn = _connect()
            try:
                with conn:
                    conn.execute("UPDATE legs SET result=?, won=?, resolved_at=? WHERE bet_id=? AND idx=?",
                                 (res, won, time.time(), bet_id, idx))
            finally:
                conn.close()
        done += 1
        time.sleep(0.3)  # stay well under Kalshi rate limits
    return done


def start_result_resolver() -> None:
    """Background thread (worker process) that resolves leg results every 15 minutes."""
    global _RESOLVER_STARTED
    if _RESOLVER_STARTED:
        return
    _RESOLVER_STARTED = True

    def _loop():
        time.sleep(60)
        while True:
            try:
                n = resolve_pending()
                if n:
                    logger.info(f"[SportsDecisionLog] resolved {n} leg result(s)")
            except Exception as e:
                logger.warning(f"[SportsDecisionLog] resolver pass failed: {e}")
            time.sleep(RESOLVE_EVERY_SECONDS)

    threading.Thread(target=_loop, daemon=True, name="SportsDecisionResolver").start()


def scorecard(days: int = 30, strategy: Optional[str] = None) -> Dict[str, Any]:
    """Model vs price on resolved legs: hit rate, average price, average model probability and
    Brier score of each (lower is better). The model has an edge only if its Brier beats the price's."""
    since = time.time() - days * 86400
    q = ("SELECT l.price, l.model_prob, l.won FROM legs l JOIN bets b ON b.bet_id=l.bet_id "
         "WHERE l.won IS NOT NULL AND l.price IS NOT NULL AND b.ts >= ?")
    args: List[Any] = [since]
    if strategy:
        q += " AND b.strategy = ?"
        args.append(str(strategy).upper())
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(q, args).fetchall()
        finally:
            conn.close()
    n = len(rows)
    if not n:
        return {"days": days, "strategy": strategy, "legs": 0}
    hit = sum(r[2] for r in rows) / n
    out = {"days": days, "strategy": strategy, "legs": n, "hit_rate": round(hit, 4),
           "avg_price": round(sum(r[0] for r in rows) / n, 4),
           "brier_price": round(sum((r[0] - r[2]) ** 2 for r in rows) / n, 4)}
    wm = [r for r in rows if r[1] is not None]
    if wm:
        out["legs_with_model_prob"] = len(wm)
        out["avg_model_prob"] = round(sum(r[1] for r in wm) / len(wm), 4)
        out["brier_model"] = round(sum((r[1] - r[2]) ** 2 for r in wm) / len(wm), 4)
        out["brier_price_same_legs"] = round(sum((r[0] - r[2]) ** 2 for r in wm) / len(wm), 4)
    return out
