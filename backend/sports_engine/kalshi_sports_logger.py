"""
Full Kalshi Sports Event & Market Training Logger + Settlement Grader.

Passively snapshots ALL open `category=Sports` events and markets from Kalshi REST
(every 30 minutes) into a dedicated SQLite database (`kalshi_sports_training.db`)
and grades resolved markets on settlement (`yes`/`no`/`void`), preserving opening vs
pre-close prices, spreads, volume, and line movement for calibration and ML modeling.
Never places orders and runs independently from the trading/cache hot paths.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

logger = logging.getLogger("KalshiSportsLogger")

_KALSHI_BASE = "https://api.elections.kalshi.com/trade-api/v2"
_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
TRAINING_DB_PATH = os.path.join(_DATA_DIR, "kalshi_sports_training.db")

_SYNC_INTERVAL_SEC = 1800.0  # 30 minutes
_MAX_EVENT_PAGES = 200
_BATCH_GRADE_LIMIT = 80

_start_lock = threading.Lock()
_started = False


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dollars(val: Any, cents_fallback: Any = None) -> Optional[float]:
    if val is not None and val != "":
        try:
            return round(float(val), 4)
        except (TypeError, ValueError):
            pass
    if cents_fallback is not None and cents_fallback != "":
        try:
            return round(float(cents_fallback) / 100.0, 4)
        except (TypeError, ValueError):
            pass
    return None


def _derive_quotes(m: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float], Optional[float]]:
    yb = _dollars(m.get("yes_bid_dollars"), m.get("yes_bid"))
    ya = _dollars(m.get("yes_ask_dollars"), m.get("yes_ask"))
    nb = _dollars(m.get("no_bid_dollars"), m.get("no_bid"))
    na = _dollars(m.get("no_ask_dollars"), m.get("no_ask"))
    if na is None and yb is not None:
        na = round(min(0.99, max(0.01, 1.0 - yb)), 4)
    if nb is None and ya is not None:
        nb = round(min(0.99, max(0.01, 1.0 - ya)), 4)
    if ya is None and nb is not None:
        ya = round(min(0.99, max(0.01, 1.0 - nb)), 4)
    if yb is None and na is not None:
        yb = round(min(0.99, max(0.01, 1.0 - na)), 4)
    spr = round(ya - yb, 4) if (ya is not None and yb is not None and ya > 0 and yb > 0) else None
    return yb, ya, nb, na, spr


def _classify_series(series_ticker: str) -> Tuple[str, str]:
    st = str(series_ticker or "").upper()
    for token, sport in (
        ("NBA", "NBA"), ("NHL", "NHL"), ("NFL", "NFL"), ("MLB", "MLB"),
        ("NCAAF", "NCAAF"), ("NCAAMB", "NCAAMB"), ("NCAAWB", "NCAAWB"),
        ("EPL", "SOCCER"), ("LALIGA", "SOCCER"), ("SERIEA", "SOCCER"),
        ("BUNDES", "SOCCER"), ("LIGUE1", "SOCCER"), ("UCL", "SOCCER"),
        ("UEL", "SOCCER"), ("UECL", "SOCCER"), ("MLS", "SOCCER"),
        ("SAUDIPL", "SOCCER"), ("EFL", "SOCCER"), ("COPA", "SOCCER"),
        ("ATP", "TENNIS"), ("WTA", "TENNIS"), ("UFC", "MMA"),
        ("PGA", "GOLF"), ("LPGA", "GOLF"), ("KHL", "HOCKEY"),
        ("EUROLEAGUE", "BASKETBALL"), ("EUROCUP", "BASKETBALL"),
    ):
        if token in st:
            break
    else:
        sport = "OTHER"

    if "SPREAD" in st:
        mtype = "SPREAD"
    elif "TOTAL" in st:
        mtype = "TOTAL"
    elif any(p in st for p in ("PTS", "REB", "AST", "3PT", "SOG", "GOAL", "YDS", "TD", "REC")):
        mtype = "PLAYER_PROP"
    elif any(p in st for p in ("GAME", "MATCH", "FIGHT")):
        mtype = "MONEYLINE"
    else:
        mtype = "OTHER"
    return sport, mtype


def _get_conn() -> sqlite3.Connection:
    os.makedirs(_DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(TRAINING_DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db() -> None:
    """Creates tables and indexes for full Kalshi sports event/market logging."""
    with _get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kalshi_sports_events (
                event_ticker TEXT PRIMARY KEY,
                series_ticker TEXT,
                sport TEXT,
                title TEXT,
                sub_title TEXT,
                strike_date TEXT,
                mutually_exclusive INTEGER,
                market_count INTEGER DEFAULT 0,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kalshi_sports_markets (
                ticker TEXT PRIMARY KEY,
                event_ticker TEXT,
                series_ticker TEXT,
                sport TEXT,
                market_type TEXT,
                title TEXT,
                subtitle TEXT,
                open_time TEXT,
                close_time TEXT,
                expected_expiration_time TEXT,
                status TEXT,
                result TEXT,
                open_yes_bid REAL,
                open_yes_ask REAL,
                close_yes_bid REAL,
                close_yes_ask REAL,
                close_no_bid REAL,
                close_no_ask REAL,
                close_spread REAL,
                volume REAL,
                open_interest REAL,
                first_seen_at TEXT NOT NULL,
                last_updated_at TEXT NOT NULL,
                settled_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kalshi_sports_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                ts TEXT NOT NULL,
                yes_bid REAL,
                yes_ask REAL,
                no_bid REAL,
                no_ask REAL,
                spread REAL,
                volume REAL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ksm_event ON kalshi_sports_markets(event_ticker)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ksm_series_res ON kalshi_sports_markets(series_ticker, result)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ksm_exp_res ON kalshi_sports_markets(expected_expiration_time, result)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kss_ticker_ts ON kalshi_sports_snapshots(ticker, ts)")
        conn.commit()


def _http_get_json(session: requests.Session, url: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    for attempt in range(4):
        try:
            resp = session.get(url, params=params, timeout=12.0)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.0 * (attempt + 1))
                continue
            return None
        except Exception:
            time.sleep(0.8 * (attempt + 1))
    return None


def sync_all_open_sports_events(max_pages: int = _MAX_EVENT_PAGES) -> Dict[str, Any]:
    """Fetches all open Kalshi Sports events & nested markets and logs snapshots."""
    init_db()
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})

    events_logged = 0
    markets_logged = 0
    snapshots_written = 0
    series_seen = set()
    now_iso = _now_iso()
    cursor = ""
    pages = 0

    with _get_conn() as conn:
        while pages < max_pages:
            params: Dict[str, Any] = {
                "status": "open",
                "limit": 200,
                "with_nested_markets": "true",
            }
            if cursor:
                params["cursor"] = cursor
            data = _http_get_json(session, f"{_KALSHI_BASE}/events", params=params)
            if not data:
                break
            evs = data.get("events") or []
            pages += 1

            for ev in evs:
                if str(ev.get("category") or "").lower() != "sports":
                    continue
                ev_tk = str(ev.get("event_ticker") or "")
                ser_tk = str(ev.get("series_ticker") or (ev_tk.split("-", 1)[0] if ev_tk else ""))
                if not ev_tk:
                    continue
                sport, _ = _classify_series(ser_tk)
                mkts = ev.get("markets") or []
                series_seen.add(ser_tk)
                events_logged += 1

                conn.execute(
                    """
                    INSERT INTO kalshi_sports_events (
                        event_ticker, series_ticker, sport, title, sub_title,
                        strike_date, mutually_exclusive, market_count, first_seen_at, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(event_ticker) DO UPDATE SET
                        series_ticker = COALESCE(excluded.series_ticker, kalshi_sports_events.series_ticker),
                        market_count = MAX(kalshi_sports_events.market_count, excluded.market_count),
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        ev_tk,
                        ser_tk,
                        sport,
                        str(ev.get("title") or ""),
                        str(ev.get("sub_title") or ""),
                        str(ev.get("strike_date") or ""),
                        1 if ev.get("mutually_exclusive") else 0,
                        len(mkts),
                        now_iso,
                        now_iso,
                    ),
                )

                for m in mkts:
                    tk = str(m.get("ticker") or "")
                    if not tk:
                        continue
                    _, mtype = _classify_series(ser_tk or tk)
                    yb, ya, nb, na, spr = _derive_quotes(m)
                    vol = float(m.get("volume_fp") or m.get("volume") or 0.0)
                    oi = float(m.get("open_interest_fp") or m.get("open_interest") or 0.0)
                    res = str(m.get("result") or "").strip().lower() or None
                    settled_at = now_iso if res else None

                    conn.execute(
                        """
                        INSERT INTO kalshi_sports_markets (
                            ticker, event_ticker, series_ticker, sport, market_type,
                            title, subtitle, open_time, close_time, expected_expiration_time,
                            status, result, open_yes_bid, open_yes_ask,
                            close_yes_bid, close_yes_ask, close_no_bid, close_no_ask,
                            close_spread, volume, open_interest,
                            first_seen_at, last_updated_at, settled_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(ticker) DO UPDATE SET
                            status = excluded.status,
                            result = COALESCE(kalshi_sports_markets.result, excluded.result),
                            open_yes_bid = COALESCE(kalshi_sports_markets.open_yes_bid, excluded.open_yes_bid),
                            open_yes_ask = COALESCE(kalshi_sports_markets.open_yes_ask, excluded.open_yes_ask),
                            close_yes_bid = COALESCE(excluded.close_yes_bid, kalshi_sports_markets.close_yes_bid),
                            close_yes_ask = COALESCE(excluded.close_yes_ask, kalshi_sports_markets.close_yes_ask),
                            close_no_bid = COALESCE(excluded.close_no_bid, kalshi_sports_markets.close_no_bid),
                            close_no_ask = COALESCE(excluded.close_no_ask, kalshi_sports_markets.close_no_ask),
                            close_spread = COALESCE(excluded.close_spread, kalshi_sports_markets.close_spread),
                            volume = MAX(COALESCE(kalshi_sports_markets.volume, 0.0), excluded.volume),
                            open_interest = MAX(COALESCE(kalshi_sports_markets.open_interest, 0.0), excluded.open_interest),
                            last_updated_at = excluded.last_updated_at,
                            settled_at = COALESCE(kalshi_sports_markets.settled_at, excluded.settled_at)
                        """,
                        (
                            tk, ev_tk, ser_tk, sport, mtype,
                            str(m.get("title") or ""), str(m.get("yes_sub_title") or m.get("subtitle") or ""),
                            str(m.get("open_time") or ""), str(m.get("close_time") or ""),
                            str(m.get("expected_expiration_time") or ""),
                            str(m.get("status") or ""), res, yb, ya,
                            yb, ya, nb, na, spr, vol, oi,
                            now_iso, now_iso, settled_at,
                        ),
                    )
                    markets_logged += 1

                    # Record snapshot ticks for traded/two-way markets to track pre-game steam
                    if (yb is not None and ya is not None) and (vol > 0 or (spr is not None and spr <= 0.08)):
                        conn.execute(
                            "INSERT INTO kalshi_sports_snapshots (ticker, ts, yes_bid, yes_ask, no_bid, no_ask, spread, volume) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (tk, now_iso, yb, ya, nb, na, spr, vol),
                        )
                        snapshots_written += 1

            conn.commit()
            cursor = data.get("cursor") or ""
            if not cursor or not evs:
                break
            time.sleep(0.05)

    return {
        "pages": pages,
        "events_logged": events_logged,
        "series_count": len(series_seen),
        "markets_logged": markets_logged,
        "snapshots_written": snapshots_written,
    }


def grade_settled_sports_markets(max_batches: int = 25) -> Dict[str, int]:
    """Batch-queries unresolved expired Kalshi sports markets and records official settlement."""
    init_db()
    now_iso = _now_iso()
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})

    with _get_conn() as conn:
        pending_rows = conn.execute(
            """
            SELECT ticker FROM kalshi_sports_markets
            WHERE (result IS NULL OR result = '')
              AND expected_expiration_time IS NOT NULL AND expected_expiration_time != ''
              AND expected_expiration_time <= ?
            ORDER BY expected_expiration_time ASC
            LIMIT ?
            """,
            (now_iso, max_batches * _BATCH_GRADE_LIMIT),
        ).fetchall()

        tickers = [str(r["ticker"]) for r in pending_rows]
        if not tickers:
            return {"checked": 0, "settled": 0}

        settled_cnt = 0
        for i in range(0, len(tickers), _BATCH_GRADE_LIMIT):
            chunk = tickers[i:i + _BATCH_GRADE_LIMIT]
            data = _http_get_json(session, f"{_KALSHI_BASE}/markets", params={"tickers": ",".join(chunk)})
            if not data:
                continue
            for m in (data.get("markets") or []):
                tk = str(m.get("ticker") or "")
                res = str(m.get("result") or "").strip().lower()
                st = str(m.get("status") or "").strip().lower()
                if not tk:
                    continue
                if res in ("yes", "no", "void", "scalar"):
                    conn.execute(
                        "UPDATE kalshi_sports_markets SET status = ?, result = ?, settled_at = ?, last_updated_at = ? WHERE ticker = ?",
                        (st or "settled", res, now_iso, now_iso, tk),
                    )
                    settled_cnt += 1
                elif st in ("finalized", "settled", "closed"):
                    conn.execute(
                        "UPDATE kalshi_sports_markets SET status = ?, last_updated_at = ? WHERE ticker = ?",
                        (st, now_iso, tk),
                    )
            conn.commit()
            time.sleep(0.05)

    return {"checked": len(tickers), "settled": settled_cnt}


def run_once() -> Dict[str, Any]:
    """Runs one full Sports event/market snapshot pass and settlement grading pass."""
    sync_stats = sync_all_open_sports_events()
    grade_stats = grade_settled_sports_markets()
    logger.info(
        f"[KalshiSportsLogger] Synced {sync_stats['events_logged']} events / {sync_stats['markets_logged']} mkts "
        f"({sync_stats['series_count']} series, {sync_stats['snapshots_written']} ticks) | "
        f"Graded {grade_stats['settled']}/{grade_stats['checked']} settled markets."
    )
    return {"sync": sync_stats, "grade": grade_stats}


def get_summary() -> Dict[str, Any]:
    """Returns high-level row counts from kalshi_sports_training.db."""
    init_db()
    with _get_conn() as conn:
        ev_cnt = conn.execute("SELECT COUNT(*) FROM kalshi_sports_events").fetchone()[0]
        mkt_cnt = conn.execute("SELECT COUNT(*) FROM kalshi_sports_markets").fetchone()[0]
        settled_cnt = conn.execute("SELECT COUNT(*) FROM kalshi_sports_markets WHERE result IS NOT NULL AND result != ''").fetchone()[0]
        snap_cnt = conn.execute("SELECT COUNT(*) FROM kalshi_sports_snapshots").fetchone()[0]
        ser_cnt = conn.execute("SELECT COUNT(DISTINCT series_ticker) FROM kalshi_sports_markets").fetchone()[0]
    return {
        "events": ev_cnt,
        "series": ser_cnt,
        "markets": mkt_cnt,
        "settled": settled_cnt,
        "snapshots": snap_cnt,
    }


def start_kalshi_sports_logger() -> None:
    """Launches idempotent 30-minute daemon thread to log & grade all Kalshi Sports markets."""
    global _started
    with _start_lock:
        if _started:
            return
        _started = True

    def _loop() -> None:
        time.sleep(8.0)  # Let core trading worker warm up first
        while True:
            try:
                run_once()
            except Exception as err:
                logger.warning(f"[KalshiSportsLogger] Cycle error: {err}")
            time.sleep(_SYNC_INTERVAL_SEC)

    t = threading.Thread(target=_loop, daemon=True, name="KalshiSportsTrainingLogger")
    t.start()
