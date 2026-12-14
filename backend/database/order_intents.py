"""Durable "one automated LIVE entry per account per market" guard.

Why this exists (audit finding M-DUP): when a LIVE order's HTTP response is lost (timeout,
dropped connection), the bot can't tell whether it filled. The in-memory guards
(`last_traded_interval`, the SaaS per-user cache, inflight_orders) either weren't set on
that path or live only in one process's memory, so a later loop - or the other process,
or the same process after a restart - could send the same real-money order again.

Before an automated LIVE entry is sent, the caller `claim()`s (account, ticker). The claim
is a row in users.db behind a UNIQUE constraint, so exactly one caller wins across threads,
processes and restarts. Outcome handling:
  * filled     -> `mark(..., "filled")`     keeps the claim (the market is traded)
  * ambiguous  -> `mark(..., "ambiguous")`  keeps the claim (it MAY have filled)
  * definitive rejection (Kalshi said no, nothing sent, unfilled IOC) -> `release()`
    so the bot may try again later in the same interval, as it did before.

Each 15-minute market has its own ticker, so a claim naturally only blocks that market.
Manual trades, second entries and the RL scalper do not go through this guard.
"""
import logging
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_RETENTION_SECONDS = 3 * 86400
_last_purge = 0.0
_ddl_lock = threading.Lock()
_initialized_intent_dbs: set = set()
_initialized_exit_dbs: set = set()


def _connect() -> sqlite3.Connection:
    # A short-lived dedicated connection (not the shared thread-local one) so a claim is
    # committed immediately and never gets mixed into another caller's open transaction.
    from backend.database import models
    db_path = models.DB_PATH
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.execute("PRAGMA busy_timeout=10000;")
    if db_path not in _initialized_intent_dbs:
        with _ddl_lock:
            if db_path not in _initialized_intent_dbs:
                conn.execute(
                    """CREATE TABLE IF NOT EXISTS order_intents (
                           account_key     TEXT NOT NULL,
                           ticker          TEXT NOT NULL,
                           side            TEXT,
                           state           TEXT NOT NULL DEFAULT 'sending',
                           client_order_id TEXT,
                           created_at      REAL NOT NULL,
                           updated_at      REAL NOT NULL,
                           PRIMARY KEY (account_key, ticker)
                       )"""
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_order_intents_state_updated "
                    "ON order_intents(state, updated_at)"
                )
                conn.commit()
                _initialized_intent_dbs.add(db_path)
    return conn


def account_key_for_user(user_id) -> str:
    return f"user:{int(user_id)}"


def account_key_for_executor(guest_id: Optional[str] = None) -> str:
    return f"guest:{guest_id}" if guest_id else "owner"


def _maybe_purge(conn: sqlite3.Connection) -> None:
    global _last_purge
    now = time.time()
    if now - _last_purge < 3600:
        return
    _last_purge = now
    conn.execute("DELETE FROM order_intents WHERE updated_at < ?", (now - _RETENTION_SECONDS,))


def claim(account_key: str, ticker: str, side: str = "") -> bool:
    """True if this caller now owns the single automated LIVE entry for (account, ticker).
    False if one was already claimed - or if the claim can't be recorded (fail closed:
    with real money, not trading is the safe failure)."""
    if not account_key or not ticker:
        return False
    now = time.time()
    try:
        conn = _connect()
        try:
            with conn:
                _maybe_purge(conn)
                cur = conn.execute(
                    "INSERT OR IGNORE INTO order_intents "
                    "(account_key, ticker, side, state, created_at, updated_at) "
                    "VALUES (?, ?, ?, 'sending', ?, ?)",
                    (account_key, str(ticker), str(side or "").upper(), now, now),
                )
                if cur.rowcount == 1:
                    return True
                # If an existing intent was abandoned or unconfirmed, allow reclaiming it
                cur_upd = conn.execute(
                    "UPDATE order_intents SET state = 'sending', side = ?, updated_at = ? "
                    "WHERE account_key = ? AND ticker = ? AND state = 'abandoned'",
                    (str(side or "").upper(), now, account_key, str(ticker)),
                )
                return cur_upd.rowcount == 1
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"[OrderIntents] Could not record order intent for {account_key} on {ticker}: {e}. "
                     f"Skipping this LIVE entry (fail closed).")
        return False


def mark(account_key: str, ticker: str, state: str, client_order_id: Optional[str] = None) -> None:
    try:
        conn = _connect()
        try:
            with conn:
                conn.execute(
                    "UPDATE order_intents SET state = ?, client_order_id = COALESCE(?, client_order_id), "
                    "updated_at = ? WHERE account_key = ? AND ticker = ?",
                    (state, client_order_id, time.time(), account_key, str(ticker)),
                )
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"[OrderIntents] Could not mark {account_key} {ticker} as {state}: {e}")


def release(account_key: str, ticker: str) -> None:
    """Only call this when the order definitely did NOT fill."""
    try:
        conn = _connect()
        try:
            with conn:
                conn.execute("DELETE FROM order_intents WHERE account_key = ? AND ticker = ?",
                             (account_key, str(ticker)))
        finally:
            conn.close()
    except Exception as e:
        # The claim stays; the worst case is skipping the rest of this interval.
        logger.error(f"[OrderIntents] Could not release {account_key} {ticker}: {e}")


def abandon(account_key: str, ticker: str) -> None:
    """Mark an intent as abandoned without deleting the row.
    claim() will allow this intent to be reclaimed upon retry."""
    mark(account_key, ticker, "abandoned")


def get(account_key: str, ticker: str) -> Optional[dict]:
    try:
        conn = _connect()
        try:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM order_intents WHERE account_key = ? AND ticker = ?",
                               (account_key, str(ticker))).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()
    except Exception:
        return None


def list_unresolved(account_key: str, prefix: str = "", min_age_seconds: float = 0.0) -> list:
    """Claims for this account whose order outcome is still unknown: 'ambiguous' (the response
    was lost) or 'sending' (the process died mid-order). Only claims older than
    min_age_seconds are returned, so an order that is being sent right now is left alone."""
    cutoff = time.time() - float(min_age_seconds or 0.0)
    try:
        conn = _connect()
        try:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM order_intents WHERE account_key = ? AND ticker LIKE ? "
                "AND state IN ('ambiguous', 'sending') AND updated_at <= ?",
                (account_key, f"{prefix}%", cutoff),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"[OrderIntents] Could not list unresolved intents for {account_key}: {e}")
        return []


def settle_outcome(account_key: str, ticker: str, order_res: dict) -> str:
    """Apply a place_order() result to the claim. Returns 'filled', 'ambiguous' or 'released'."""
    order_res = order_res or {}
    cid = order_res.get("client_order_id")
    if order_res.get("success"):
        mark(account_key, ticker, "filled", cid)
        return "filled"
    if order_res.get("ambiguous"):
        mark(account_key, ticker, "ambiguous", cid)
        return "ambiguous"
    release(account_key, ticker)
    return "released"


def has_unresolved_intents(max_age_seconds: float = 1800.0) -> bool:
    """True if any LIVE order intent is currently in 'ambiguous' or 'sending' within max_age_seconds."""
    cutoff = time.time() - float(max_age_seconds or 1800.0)
    try:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT 1 FROM order_intents WHERE state IN ('ambiguous', 'sending') "
                "AND updated_at >= ? LIMIT 1",
                (cutoff,),
            ).fetchone()
            return row is not None
        finally:
            conn.close()
    except Exception:
        return False


def reconcile_stale_sending_intents(
    max_age_seconds: float = 60.0,
    release_unconfirmed: bool = True,
    trader: Optional[Any] = None,
    require_broker_verification: bool = False,
) -> int:
    """Scans order_intents for rows stranded in state='sending' older than max_age_seconds.

    When the worker process crashes or terminates mid-order, intents remain stranded in 'sending'.
    This startup reconciliation routine checks whether the trade was actually executed/confirmed:
      1. Inspects the 'trades' table in users.db (matching client_order_id, user_id, or ticker).
      2. If a broker trader is provided with positions, inspects active positions.
      3. If confirmed: transitions state to 'filled'.
      4. If unconfirmed:
         - When require_broker_verification=True and no broker positions could be checked for a
           LIVE account, transitions state to 'ambiguous' (fail-closed) rather than deleting or
           abandoning the claim, preventing duplicate LIVE orders on Kalshi.
         - Otherwise releases the claim (or marks 'abandoned') per release_unconfirmed.

    Returns the total number of stale intents reconciled.
    """
    cutoff = time.time() - float(max_age_seconds)
    reconciled_count = 0
    try:
        conn = _connect()
        try:
            conn.row_factory = sqlite3.Row
            with conn:
                stale_rows = conn.execute(
                    "SELECT account_key, ticker, side, client_order_id, created_at, updated_at "
                    "FROM order_intents "
                    "WHERE state = 'sending' AND updated_at <= ?",
                    (cutoff,),
                ).fetchall()

                if not stale_rows:
                    return 0

                # Check broker positions if trader is supplied
                broker_positions = {}
                broker_verified = False
                if trader and hasattr(trader, "get_positions"):
                    try:
                        try:
                            pos_res = trader.get_positions(force_refresh=True)
                        except TypeError:
                            pos_res = trader.get_positions()
                        if isinstance(pos_res, dict) and pos_res.get("success"):
                            broker_verified = True
                            for p in pos_res.get("positions", []) or []:
                                if isinstance(p, dict):
                                    tk = str(p.get("ticker") or p.get("market_ticker") or "").strip()
                                    if tk:
                                        broker_positions[tk] = p
                    except Exception as _b_err:
                        logger.warning(f"[OrderIntents] Could not fetch broker positions during reconciliation: {_b_err}")

                for row in stale_rows:
                    acc_key = row["account_key"]
                    intent_ticker = row["ticker"]
                    cid = row["client_order_id"]
                    base_ticker = intent_ticker.split("#")[0]
                    created_at = float(row["created_at"] or 0.0)

                    # Extract user_id from account_key if applicable (e.g. "user:123" or "paper:user:123")
                    user_id = None
                    parts = acc_key.split(":")
                    if "user" in parts:
                        try:
                            idx = parts.index("user")
                            if idx + 1 < len(parts):
                                user_id = int(parts[idx + 1])
                        except (ValueError, IndexError):
                            pass

                    trade_found = False
                    # 1. Check local trades table
                    try:
                        if cid:
                            t_row = conn.execute("SELECT id, status FROM trades WHERE id = ? LIMIT 1", (cid,)).fetchone()
                            if t_row:
                                trade_found = True
                        if not trade_found and user_id is not None:
                            t_row = conn.execute(
                                "SELECT id, status FROM trades WHERE user_id = ? AND (ticker = ? OR ticker = ?) LIMIT 1",
                                (user_id, intent_ticker, base_ticker),
                            ).fetchone()
                            if t_row:
                                trade_found = True
                        if not trade_found and user_id is None:
                            t_row = conn.execute(
                                "SELECT id, status FROM trades WHERE ticker = ? OR ticker = ? LIMIT 1",
                                (intent_ticker, base_ticker),
                            ).fetchone()
                            if t_row:
                                trade_found = True
                    except Exception as _t_err:
                        logger.warning(f"[OrderIntents] Error checking trades table during reconciliation: {_t_err}")

                    # 2. Check broker positions
                    if not trade_found and base_ticker in broker_positions:
                        trade_found = True

                    now = time.time()
                    if trade_found:
                        logger.info(
                            f"[OrderIntents] Reconciled confirmed trade for {acc_key} on {intent_ticker}: "
                            f"transitioning from 'sending' to 'filled'."
                        )
                        conn.execute(
                            "UPDATE order_intents SET state = 'filled', updated_at = ? "
                            "WHERE account_key = ? AND ticker = ?",
                            (now, acc_key, intent_ticker),
                        )
                    elif require_broker_verification and not broker_verified and not str(acc_key).startswith("paper:"):
                        # Fail-closed: never release an unverified LIVE intent without checking Kalshi
                        age = now - created_at
                        logger.warning(
                            f"[OrderIntents] Unverified stale 'sending' intent for {acc_key} on {intent_ticker} "
                            f"(age {age:.1f}s) with no broker verification: marking 'ambiguous' to prevent duplicate LIVE orders."
                        )
                        conn.execute(
                            "UPDATE order_intents SET state = 'ambiguous', updated_at = ? "
                            "WHERE account_key = ? AND ticker = ?",
                            (now, acc_key, intent_ticker),
                        )
                    else:
                        age = now - created_at
                        if release_unconfirmed:
                            logger.info(
                                f"[OrderIntents] Reconciled unconfirmed trade for {acc_key} on {intent_ticker} "
                                f"(age {age:.1f}s): releasing claim so account is not locked out."
                            )
                            conn.execute(
                                "DELETE FROM order_intents WHERE account_key = ? AND ticker = ?",
                                (acc_key, intent_ticker),
                            )
                        else:
                            logger.info(
                                f"[OrderIntents] Reconciled unconfirmed trade for {acc_key} on {intent_ticker} "
                                f"(age {age:.1f}s): marking as 'abandoned'."
                            )
                            conn.execute(
                                "UPDATE order_intents SET state = 'abandoned', updated_at = ? "
                                "WHERE account_key = ? AND ticker = ?",
                                (now, acc_key, intent_ticker),
                            )
                    reconciled_count += 1
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"[OrderIntents] Error during reconcile_stale_sending_intents: {e}")
    return reconciled_count


# ---------------------------------------------------------------------------
# Exit-order registry (audit fix: phantom "Kalshi Manual Trade" rows)
#
# The bot exits a NO position by placing a reduce-only BID on the YES book (and a YES
# position with an ASK). Kalshi reports the NO exit as a YES *buy*, so the order
# reconciler in auth/routes.py could not tell it apart from a trade the user placed by
# hand and inserted it as a brand-new losing "Kalshi Manual Trade". Every exit order's
# client_order_id is recorded here (in users.db, so the web and worker processes share
# it) *before* it is sent, and the reconciler skips anything listed.
# ---------------------------------------------------------------------------
def _connect_exits() -> sqlite3.Connection:
    from backend.database import models
    db_path = models.DB_PATH
    conn = _connect()
    if db_path not in _initialized_exit_dbs:
        with _ddl_lock:
            if db_path not in _initialized_exit_dbs:
                conn.execute(
                    """CREATE TABLE IF NOT EXISTS exit_orders (
                           client_order_id TEXT PRIMARY KEY,
                           order_id        TEXT,
                           ticker          TEXT,
                           side            TEXT,
                           created_at      REAL NOT NULL
                       )"""
                )
                conn.commit()
                _initialized_exit_dbs.add(db_path)
    return conn


def record_exit_order(client_order_id: str, ticker: str = "", side: str = "",
                      order_id: Optional[str] = None) -> None:
    """Remember that this order closes an existing position (never opens one).
    Fails open: a stop-loss must never be blocked because this bookkeeping failed."""
    if not client_order_id:
        return
    now = time.time()
    try:
        conn = _connect_exits()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO exit_orders (client_order_id, order_id, ticker, side, created_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(client_order_id) DO UPDATE SET "
                    "order_id = COALESCE(excluded.order_id, exit_orders.order_id)",
                    (str(client_order_id), order_id, str(ticker or ""), str(side or "").upper(), now),
                )
                conn.execute("DELETE FROM exit_orders WHERE created_at < ?", (now - _RETENTION_SECONDS,))
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"[OrderIntents] Could not record exit order {client_order_id} on {ticker}: {e}")


def exit_order_ids() -> set:
    """client_order_ids and order_ids of every exit order sent in the retention window."""
    ids = set()
    try:
        conn = _connect_exits()
        try:
            for cid, oid in conn.execute("SELECT client_order_id, order_id FROM exit_orders"):
                if cid:
                    ids.add(str(cid))
                if oid:
                    ids.add(str(oid))
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"[OrderIntents] Could not read exit orders: {e}")
    return ids

