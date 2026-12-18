"""
Daily Singles Manager: Manages persistent storage, dynamic balance-scaled sizing,
and state lifecycles for the Top 10 Daily Single-Leg Trader.
"""

import os
import sqlite3
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import List, Dict, Any, Optional

from backend.database.models import DB_PATH as USERS_DB_PATH
from backend.sports_engine.singles_ranker import DailySinglesRanker

logger = logging.getLogger(__name__)
DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "sports_ladder.db"))


class DailySinglesManager:
    """Manages SQLite persistence, dynamic trade sizing, and lifecycle for Daily Single Legs."""

    @classmethod
    def get_db(cls) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=10000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    @classmethod
    def init_schema(cls) -> None:
        """Initializes tables for daily singles and user singles config."""
        with cls.get_db() as conn:
            c = conn.cursor()
            c.execute("""
                CREATE TABLE IF NOT EXISTS sports_daily_singles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    date_str TEXT NOT NULL,
                    rank_num INTEGER NOT NULL,
                    ticker TEXT NOT NULL,
                    event_ticker TEXT,
                    sport TEXT,
                    matchup TEXT,
                    pick_name TEXT,
                    line TEXT,
                    side TEXT DEFAULT 'YES',
                    price REAL NOT NULL,
                    model_prob REAL NOT NULL,
                    edge_pct REAL NOT NULL,
                    ev_pct REAL NOT NULL,
                    wager REAL NOT NULL,
                    payout REAL NOT NULL,
                    order_id TEXT,
                    status TEXT DEFAULT 'PENDING',
                    start_time TEXT,
                    raw_json TEXT,
                    created_at TEXT,
                    updated_at TEXT,
                    UNIQUE(user_id, date_str, rank_num)
                )
            """)

            c.execute("""
                CREATE TABLE IF NOT EXISTS sports_singles_config (
                    user_id INTEGER PRIMARY KEY,
                    is_enabled INTEGER DEFAULT 0,
                    sizing_mode TEXT DEFAULT 'PERCENT',
                    risk_pct_per_trade REAL DEFAULT 2.5,
                    fixed_trade_size REAL DEFAULT 15.0,
                    max_daily_trades INTEGER DEFAULT 10,
                    min_confidence REAL DEFAULT 70.0,
                    min_edge REAL DEFAULT 2.5,
                    updated_at TEXT
                )
            """)
            # Auto-migrate missing columns
            existing_cols = [r[1] for r in c.execute("PRAGMA table_info(sports_singles_config)").fetchall()]
            if "sizing_mode" not in existing_cols:
                c.execute("ALTER TABLE sports_singles_config ADD COLUMN sizing_mode TEXT DEFAULT 'PERCENT'")
            if "fixed_trade_size" not in existing_cols:
                c.execute("ALTER TABLE sports_singles_config ADD COLUMN fixed_trade_size REAL DEFAULT 15.0")
            conn.commit()

    @classmethod
    def get_config(cls, user_id: int) -> Dict[str, Any]:
        """Retrieves user's Daily Singles configuration, defaulting strictly to OFF."""
        cls.init_schema()
        with cls.get_db() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM sports_singles_config WHERE user_id = ?", (user_id,))
            row = c.fetchone()
            if row:
                return dict(row)
            
            # Default configuration: OFF until explicitly enabled
            now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
            c.execute("""
                INSERT INTO sports_singles_config (user_id, is_enabled, sizing_mode, risk_pct_per_trade, fixed_trade_size, max_daily_trades, min_confidence, min_edge, updated_at)
                VALUES (?, 0, 'PERCENT', 2.5, 15.0, 10, 70.0, 2.5, ?)
            """, (user_id, now_iso))
            conn.commit()
            return {
                "user_id": user_id,
                "is_enabled": 0,
                "sizing_mode": "PERCENT",
                "risk_pct_per_trade": 2.5,
                "fixed_trade_size": 15.0,
                "max_daily_trades": 10,
                "min_confidence": 70.0,
                "min_edge": 2.5,
                "updated_at": now_iso
            }

    @classmethod
    def set_config(
        cls,
        user_id: int,
        is_enabled: Optional[int] = None,
        sizing_mode: Optional[str] = None,
        risk_pct_per_trade: Optional[float] = None,
        fixed_trade_size: Optional[float] = None,
        max_daily_trades: Optional[int] = None,
        min_confidence: Optional[float] = None,
        min_edge: Optional[float] = None
    ) -> Dict[str, Any]:
        """Updates user configuration and dynamically refreshes unplaced pending picks."""
        current = cls.get_config(user_id)
        new_enabled = is_enabled if is_enabled is not None else current.get("is_enabled", 0)
        new_mode = str(sizing_mode or current.get("sizing_mode") or "PERCENT").upper()
        new_risk = float(risk_pct_per_trade if risk_pct_per_trade is not None else current.get("risk_pct_per_trade", 2.5))
        new_fixed = float(fixed_trade_size if fixed_trade_size is not None else current.get("fixed_trade_size", 15.0))
        new_max = int(max_daily_trades if max_daily_trades is not None else current.get("max_daily_trades", 10))
        new_conf = float(min_confidence if min_confidence is not None else current.get("min_confidence", 70.0))
        new_edge = float(min_edge if min_edge is not None else current.get("min_edge", 2.5))
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()

        with cls.get_db() as conn:
            c = conn.cursor()
            c.execute("""
                UPDATE sports_singles_config
                SET is_enabled = ?, sizing_mode = ?, risk_pct_per_trade = ?, fixed_trade_size = ?,
                    max_daily_trades = ?, min_confidence = ?, min_edge = ?, updated_at = ?
                WHERE user_id = ?
            """, (new_enabled, new_mode, new_risk, new_fixed, new_max, new_conf, new_edge, now_iso, user_id))

            # Recalculate pending picks wager and payout with new sizing
            new_stake = cls.calculate_scaled_stake(user_id, risk_pct=new_risk, fixed_size=new_fixed, sizing_mode=new_mode)
            c.execute("""
                UPDATE sports_daily_singles
                SET wager = ?, payout = ROUND(? / MAX(0.01, price), 2), updated_at = ?
                WHERE user_id = ? AND status = 'PENDING'
            """, (new_stake, new_stake, now_iso, user_id))
            conn.commit()

        return cls.get_config(user_id)

    @classmethod
    def get_user_sports_balance(cls, user_id: int) -> float:
        """Retrieves user's sports bankroll (paper balance or live balance) from users.db."""
        try:
            conn = sqlite3.connect(USERS_DB_PATH, timeout=10.0)
            conn.execute("PRAGMA busy_timeout=10000;")
            c = conn.cursor()
            c.execute("SELECT paper_balance, sports_trading_mode, trading_mode FROM users WHERE id = ?", (user_id,))
            row = c.fetchone()
            conn.close()
            if row:
                paper_bal = float(row[0] or 100.0)
                s_mode = str(row[1] or row[2] or "PAPER").upper()
                if s_mode == "LIVE":
                    try:
                        from backend.engine.portfolio_governor import PortfolioGovernor
                        cached_live = PortfolioGovernor.get_instance().get_cached_balance(user_id, max_age_seconds=300.0)
                        if cached_live is not None and cached_live > 0:
                            return max(10.0, float(cached_live))
                    except Exception:
                        pass
                return max(10.0, paper_bal)
        except Exception as e:
            logger.warning(f"[DailySinglesManager] Error fetching balance for user {user_id}: {e}")
        return 100.0

    @classmethod
    def calculate_scaled_stake(
        cls,
        user_id: int,
        risk_pct: Optional[float] = None,
        fixed_size: Optional[float] = None,
        sizing_mode: Optional[str] = None
    ) -> float:
        """
        Calculates trade size dynamically based on user config.
        If sizing_mode == 'FIXED': returns user's chosen flat dollar amount (e.g. $15.00).
        If sizing_mode == 'PERCENT': scales dynamically to a percentage of current sports balance (e.g. 2.5% of $652.03 = $16.30).
        """
        cfg = cls.get_config(user_id)
        mode = str(sizing_mode or cfg.get("sizing_mode") or "PERCENT").upper()
        if mode == "FIXED":
            f_size = float(fixed_size if fixed_size is not None else (cfg.get("fixed_trade_size") or 15.0))
            return max(1.00, round(f_size, 2))

        balance = cls.get_user_sports_balance(user_id)
        effective_pct = float(risk_pct if risk_pct is not None else (cfg.get("risk_pct_per_trade") or 2.5))
        effective_pct = max(0.5, min(25.0, effective_pct))
        raw_stake = balance * (effective_pct / 100.0)
        return max(1.00, round(raw_stake, 2))

    @classmethod
    def get_or_create_daily_singles(
        cls,
        user_id: int,
        date_str: Optional[str] = None,
        force_refresh: bool = False
    ) -> List[Dict[str, Any]]:
        """
        Retrieves today's Top 10 Single Legs. If none exist or force_refresh is requested,
        calls DailySinglesRanker to score and persist the slate.
        """
        cls.init_schema()
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today = date_str or now_et.strftime("%Y-%m-%d")

        cfg = cls.get_config(user_id)
        risk_pct = float(cfg.get("risk_pct_per_trade") or 2.5)
        current_scaled_stake = cls.calculate_scaled_stake(user_id)

        with cls.get_db() as conn:
            c = conn.cursor()
            if not force_refresh:
                c.execute("""
                    SELECT * FROM sports_daily_singles
                    WHERE user_id = ? AND date_str = ?
                    ORDER BY rank_num ASC
                """, (user_id, today))
                rows = c.fetchall()
                if rows and len(rows) > 0:
                    results = []
                    for r in rows:
                        d = dict(r)
                        # Dynamically update unplaced pending wagers to reflect latest account growth
                        if d.get("status") == "PENDING":
                            d["wager"] = current_scaled_stake
                            price = max(0.01, float(d.get("price") or 0.75))
                            d["payout"] = round(current_scaled_stake / price, 2)
                            d["profit"] = round(d["payout"] - current_scaled_stake, 2)
                        else:
                            w = float(d.get("wager") or current_scaled_stake)
                            p = float(d.get("payout") or (w * 1.3))
                            d["profit"] = round(p - w, 2)
                        results.append(d)
                    return results

            # Generate fresh Top 10 from live slates
            bankroll = cls.get_user_sports_balance(user_id)
            fresh_picks = DailySinglesRanker.get_top_5_daily_singles(
                target_date=today,
                bankroll=bankroll,
                risk_pct=risk_pct
            )

            if not fresh_picks:
                return []

            now_iso = now_et.isoformat()
            # Insert or replace
            for p in fresh_picks:
                rank = int(p["rank"])
                price = float(p["price"])
                payout = round(current_scaled_stake / max(0.01, price), 2)
                
                c.execute("""
                    INSERT INTO sports_daily_singles (
                        user_id, date_str, rank_num, ticker, event_ticker, sport,
                        matchup, pick_name, line, side, price, model_prob,
                        edge_pct, ev_pct, wager, payout, status, start_time,
                        raw_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?)
                    ON CONFLICT(user_id, date_str, rank_num) DO UPDATE SET
                        ticker = excluded.ticker,
                        event_ticker = excluded.event_ticker,
                        sport = excluded.sport,
                        matchup = excluded.matchup,
                        pick_name = excluded.pick_name,
                        line = excluded.line,
                        side = excluded.side,
                        price = excluded.price,
                        model_prob = excluded.model_prob,
                        edge_pct = excluded.edge_pct,
                        ev_pct = excluded.ev_pct,
                        wager = excluded.wager,
                        payout = excluded.payout,
                        start_time = excluded.start_time,
                        raw_json = excluded.raw_json,
                        updated_at = excluded.updated_at
                    WHERE status = 'PENDING'
                """, (
                    user_id, today, rank, p["ticker"], p.get("event_ticker"), p["sport"],
                    p["matchup"], p["pick_name"], p.get("line"), p.get("side", "YES"),
                    price, p["model_prob"], p["edge_pct"], p["net_ev_pct"],
                    current_scaled_stake, payout, p.get("start_time"),
                    json.dumps(p), now_iso, now_iso
                ))
            conn.commit()

            # Retrieve saved
            c.execute("""
                SELECT * FROM sports_daily_singles
                WHERE user_id = ? AND date_str = ?
                ORDER BY rank_num ASC
            """, (user_id, today))
            rows = c.fetchall()
            results = []
            for r in rows:
                d = dict(r)
                w = float(d.get("wager") or current_scaled_stake)
                p = float(d.get("payout") or (w * 1.3))
                d["profit"] = round(p - w, 2)
                results.append(d)
            return results

    @classmethod
    def update_pick_status(
        cls,
        user_id: int,
        date_str: str,
        rank_num: int,
        status: str,
        order_id: Optional[str] = None
    ) -> bool:
        """Updates execution status and order_id of a specific pick."""
        cls.init_schema()
        now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
        with cls.get_db() as conn:
            c = conn.cursor()
            if order_id:
                c.execute("""
                    UPDATE sports_daily_singles
                    SET status = ?, order_id = ?, updated_at = ?
                    WHERE user_id = ? AND date_str = ? AND rank_num = ?
                """, (status, order_id, now_iso, user_id, date_str, rank_num))
            else:
                c.execute("""
                    UPDATE sports_daily_singles
                    SET status = ?, updated_at = ?
                    WHERE user_id = ? AND date_str = ? AND rank_num = ?
                """, (status, now_iso, user_id, date_str, rank_num))
            conn.commit()
            return c.rowcount > 0

    @classmethod
    def get_daily_summary(cls, user_id: int, date_str: Optional[str] = None) -> Dict[str, Any]:
        """Provides high-level performance and quota metrics for today's singles."""
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today = date_str or now_et.strftime("%Y-%m-%d")
        picks = cls.get_or_create_daily_singles(user_id, today)
        cfg = cls.get_config(user_id)
        balance = cls.get_user_sports_balance(user_id)
        scaled_stake = cls.calculate_scaled_stake(user_id)

        total_picks = len(picks)
        placed_picks = sum(1 for p in picks if p.get("status") in ("PLACED", "IN_PLAY", "SETTLED_WIN", "SETTLED_LOSS"))
        won_picks = sum(1 for p in picks if p.get("status") == "SETTLED_WIN")
        lost_picks = sum(1 for p in picks if p.get("status") == "SETTLED_LOSS")

        total_staked = sum(float(p.get("wager") or 0.0) for p in picks if p.get("status") in ("PLACED", "IN_PLAY", "SETTLED_WIN", "SETTLED_LOSS"))
        net_profit = sum(
            float(p.get("profit") or 0.0) if p.get("status") == "SETTLED_WIN"
            else (-float(p.get("wager") or 0.0) if p.get("status") == "SETTLED_LOSS" else 0.0)
            for p in picks
        )

        return {
            "date": today,
            "total_picks": total_picks,
            "placed_count": placed_picks,
            "won_count": won_picks,
            "lost_count": lost_picks,
            "is_enabled": bool(cfg.get("is_enabled")),
            "sizing_mode": str(cfg.get("sizing_mode") or "PERCENT").upper(),
            "fixed_trade_size": float(cfg.get("fixed_trade_size") or 15.0),
            "risk_pct": float(cfg.get("risk_pct_per_trade") or 2.5),
            "max_daily_trades": int(cfg.get("max_daily_trades") or 10),
            "min_confidence": float(cfg.get("min_confidence") or 70.0),
            "min_edge": float(cfg.get("min_edge") or 2.5),
            "config": cfg,
            "current_bankroll": balance,
            "scaled_stake": scaled_stake,
            "total_staked": round(total_staked, 2),
            "net_profit": round(net_profit, 2),
            "picks": picks
        }
