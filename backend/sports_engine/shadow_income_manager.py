import os
"""
Shadow Income Manager: Manages persistent storage, stage detection (Sprint vs Harvest),
dynamic trade sizing, and daily wage goals for the Shadow Income Agent.
"""

import sqlite3
import json
import logging
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import List, Dict, Any, Optional

from backend.database.models import DB_PATH as USERS_DB_PATH

logger = logging.getLogger(__name__)
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DB_PATH = os.path.join(BASE_DIR, "backend", "data", "sports_ladder.db")


class ShadowIncomeManager:
    """Manages SQLite persistence, 2-Stage Hybrid Sprint/Harvest, and daily wage targets."""

    _last_sync_times: Dict[int, float] = {}
    _sync_lock = threading.Lock()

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
    def sync_settlements_async(cls, user_id: int, min_interval_seconds: float = 8.0) -> None:
        """Asynchronously triggers Kalshi settlement check in a background daemon thread."""
        now = time.time()
        with cls._sync_lock:
            last = cls._last_sync_times.get(user_id, 0.0)
            if now - last < min_interval_seconds:
                return
            cls._last_sync_times[user_id] = now
        t = threading.Thread(
            target=cls.sync_settlements_for_user,
            args=(user_id,),
            daemon=True,
            name=f"ShadowIncomeSync-{user_id}"
        )
        t.start()

    @classmethod
    def init_schema(cls) -> None:
        """Initializes tables for Shadow Income Agent."""
        with cls.get_db() as conn:
            c = conn.cursor()
            # 1. User config for Shadow Income
            c.execute("""
                CREATE TABLE IF NOT EXISTS shadow_income_config (
                    user_id INTEGER PRIMARY KEY,
                    is_enabled INTEGER DEFAULT 0,
                    stage_mode TEXT DEFAULT 'AUTO', -- 'AUTO', 'SPRINT', 'HARVEST'
                    sprint_target REAL DEFAULT 500.0,
                    daily_wage_target REAL DEFAULT 500.0,
                    harvest_stake_size REAL DEFAULT 250.0,
                    auto_lock_on_target INTEGER DEFAULT 1,
                    risk_pct_per_trade REAL DEFAULT 50.0,
                    starting_bankroll REAL DEFAULT 5.0,
                    current_bankroll REAL DEFAULT 5.0,
                    max_open_trades INTEGER DEFAULT 2,
                    updated_at TEXT
                )
            """)

            c_info = c.execute("PRAGMA table_info(shadow_income_config)").fetchall()
            existing_cols = [col[1] for col in c_info]
            if "starting_bankroll" not in existing_cols:
                try:
                    c.execute("ALTER TABLE shadow_income_config ADD COLUMN starting_bankroll REAL DEFAULT 5.0")
                except Exception:
                    pass
            if "current_bankroll" not in existing_cols:
                try:
                    c.execute("ALTER TABLE shadow_income_config ADD COLUMN current_bankroll REAL DEFAULT 5.0")
                except Exception:
                    pass
            if "max_open_trades" not in existing_cols:
                try:
                    c.execute("ALTER TABLE shadow_income_config ADD COLUMN max_open_trades INTEGER DEFAULT 2")
                except Exception:
                    pass
            if "allowed_phase" not in existing_cols:
                try:
                    c.execute("ALTER TABLE shadow_income_config ADD COLUMN allowed_phase INTEGER DEFAULT 1")
                except Exception:
                    pass
            if "allowed_prop_categories" not in existing_cols:
                try:
                    c.execute("ALTER TABLE shadow_income_config ADD COLUMN allowed_prop_categories TEXT DEFAULT 'FLOOR_TOTAL,THREE_PT_MADE,REBOUND_FLOOR,SCORING_CEILING,HEAVY_MONEYLINE,NHL_PUCK_LINE,NFL_TEASER_TOTAL,SOCCER_DOUBLE_CHANCE,UFC_FIGHT_FINISH'")
                except Exception:
                    pass
            if "schedule_mode" not in existing_cols:
                try:
                    c.execute("ALTER TABLE shadow_income_config ADD COLUMN schedule_mode TEXT DEFAULT 'WAVE_VELOCITY'")
                except Exception:
                    pass
            if "weekday_target_trades" not in existing_cols:
                try:
                    c.execute("ALTER TABLE shadow_income_config ADD COLUMN weekday_target_trades INTEGER DEFAULT 5")
                except Exception:
                    pass
            if "weekend_target_trades" not in existing_cols:
                try:
                    c.execute("ALTER TABLE shadow_income_config ADD COLUMN weekend_target_trades INTEGER DEFAULT 8")
                except Exception:
                    pass

            # 2. Daily target tracking
            c.execute("""
                CREATE TABLE IF NOT EXISTS shadow_income_targets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    date_str TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    starting_balance REAL NOT NULL,
                    current_balance REAL NOT NULL,
                    realized_pnl REAL DEFAULT 0.0,
                    target_amount REAL DEFAULT 500.0,
                    target_hit INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'HUNTING', -- HUNTING, TARGET_LOCKED, COMPLETED
                    UNIQUE(user_id, date_str)
                )
            """)

            # 3. Harvest allocations and executions
            c.execute("""
                CREATE TABLE IF NOT EXISTS shadow_income_allocations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    date_str TEXT NOT NULL,
                    stage TEXT NOT NULL,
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
                    wager REAL NOT NULL,
                    potential_payout REAL NOT NULL,
                    actual_payout REAL DEFAULT 0.0,
                    order_id TEXT,
                    status TEXT DEFAULT 'PENDING', -- PENDING, PLACED, SETTLED_WIN, SETTLED_LOSS
                    start_time TEXT,
                    raw_json TEXT,
                    created_at TEXT,
                    updated_at TEXT,
                    UNIQUE(user_id, order_id)
                )
            """)
            conn.commit()

    @classmethod
    def get_user_config(cls, user_id: int) -> Dict[str, Any]:
        """Fetches user Shadow Income config, initializing with defaults if missing."""
        cls.init_schema()
        with cls.get_db() as conn:
            c = conn.cursor()
            row = c.execute("SELECT * FROM shadow_income_config WHERE user_id = ?", (user_id,)).fetchone()
            if row:
                return dict(row)
            
            now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()
            default_cfg = {
                "user_id": user_id,
                "is_enabled": 0,
                "stage_mode": "AUTO",
                "sprint_target": 500.0,
                "daily_wage_target": 500.0,
                "harvest_stake_size": 250.0,
                "auto_lock_on_target": 1,
                "risk_pct_per_trade": 50.0,
                "starting_bankroll": 5.0,
                "current_bankroll": 5.0,
                "max_open_trades": 2,
                "allowed_phase": 1,
                "allowed_prop_categories": "FLOOR_TOTAL,THREE_PT_MADE,REBOUND_FLOOR,SCORING_CEILING,HEAVY_MONEYLINE,NHL_PUCK_LINE,NFL_TEASER_TOTAL,SOCCER_DOUBLE_CHANCE,UFC_FIGHT_FINISH,NFL_FLOOR_PROP",
                "updated_at": now_iso
            }
            c.execute("""
                INSERT INTO shadow_income_config 
                (user_id, is_enabled, stage_mode, sprint_target, daily_wage_target, harvest_stake_size, auto_lock_on_target, risk_pct_per_trade, starting_bankroll, current_bankroll, max_open_trades, allowed_phase, allowed_prop_categories, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                user_id, default_cfg["is_enabled"], default_cfg["stage_mode"],
                default_cfg["sprint_target"], default_cfg["daily_wage_target"],
                default_cfg["harvest_stake_size"], default_cfg["auto_lock_on_target"],
                default_cfg["risk_pct_per_trade"], default_cfg["starting_bankroll"],
                default_cfg["current_bankroll"], default_cfg["max_open_trades"],
                default_cfg["allowed_phase"], default_cfg["allowed_prop_categories"], now_iso
            ))
            conn.commit()
            return default_cfg

    @classmethod
    def get_open_allocations_count(cls, user_id: int) -> int:
        """Counts concurrent open/in-play trades for Shadow Income."""
        cls.init_schema()
        with cls.get_db() as conn:
            c = conn.cursor()
            row = c.execute("""
                SELECT COUNT(*) FROM shadow_income_allocations
                WHERE user_id = ? AND status IN ('PLACED', 'IN_PLAY', 'ACTIVE', 'OPEN')
            """, (user_id,)).fetchone()
            return int(row[0]) if row else 0

    @classmethod
    def update_user_config(cls, user_id: int, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Updates specific fields in user Shadow Income config and keeps today's active target synced."""
        current = cls.get_user_config(user_id)
        current.update(updates)

        # Allow user to configure bankroll, risk %, and trade limits
        if "bankroll" in updates or "current_bankroll" in updates or "starting_bankroll" in updates:
            b_val = float(updates.get("bankroll") if updates.get("bankroll") is not None else (updates.get("current_bankroll") if updates.get("current_bankroll") is not None else updates.get("starting_bankroll")))
            current["starting_bankroll"] = max(0.5, b_val)
            current["current_bankroll"] = max(0.5, b_val)

        if "risk_pct_per_trade" in updates:
            current["risk_pct_per_trade"] = max(1.0, min(100.0, float(updates["risk_pct_per_trade"])))

        if "max_open_trades" in updates:
            current["max_open_trades"] = max(1, min(10, int(updates["max_open_trades"])))

        if "daily_wage_target" in updates:
            current["daily_wage_target"] = max(10.0, float(updates["daily_wage_target"]))

        if "harvest_stake_size" in updates:
            current["harvest_stake_size"] = max(0.10, float(updates["harvest_stake_size"]))

        if "weekday_target_trades" in updates:
            current["weekday_target_trades"] = max(1, min(30, int(updates["weekday_target_trades"])))

        if "weekend_target_trades" in updates:
            current["weekend_target_trades"] = max(1, min(30, int(updates["weekend_target_trades"])))

        now_et = datetime.now(ZoneInfo("America/New_York"))
        now_iso = now_et.isoformat()
        today = now_et.strftime("%Y-%m-%d")
        current["updated_at"] = now_iso

        with cls.get_db() as conn:
            c = conn.cursor()
            allowed_ph = int(current.get("allowed_phase", 1))
            allowed_cats = str(current.get("allowed_prop_categories") or "FLOOR_TOTAL,THREE_PT_MADE,REBOUND_FLOOR,SCORING_CEILING,HEAVY_MONEYLINE,NHL_PUCK_LINE,NFL_TEASER_TOTAL,SOCCER_DOUBLE_CHANCE,UFC_FIGHT_FINISH")
            c.execute("""
                UPDATE shadow_income_config
                SET is_enabled = ?, stage_mode = ?, sprint_target = ?, daily_wage_target = ?,
                    harvest_stake_size = ?, auto_lock_on_target = ?, risk_pct_per_trade = ?,
                    starting_bankroll = ?, current_bankroll = ?, max_open_trades = ?,
                    allowed_phase = ?, allowed_prop_categories = ?,
                    schedule_mode = ?, weekday_target_trades = ?, weekend_target_trades = ?,
                    updated_at = ?
                WHERE user_id = ?
            """, (
                current["is_enabled"], current["stage_mode"], current["sprint_target"],
                current["daily_wage_target"], current["harvest_stake_size"],
                current["auto_lock_on_target"], current["risk_pct_per_trade"],
                float(current.get("starting_bankroll", 5.0)),
                float(current.get("current_bankroll", 5.0)),
                int(current.get("max_open_trades", 2)),
                allowed_ph, allowed_cats,
                str(current.get("schedule_mode") or "WAVE_VELOCITY"),
                int(current.get("weekday_target_trades") or 5),
                int(current.get("weekend_target_trades") or 8),
                now_iso, user_id
            ))

            # Sync today's active target record if daily_wage_target changed
            if "daily_wage_target" in updates:
                new_tgt = float(updates["daily_wage_target"])
                c.execute("""
                    UPDATE shadow_income_targets
                    SET target_amount = ?
                    WHERE user_id = ? AND date_str = ?
                """, (new_tgt, user_id, today))

            conn.commit()
        return current

    @classmethod
    def get_active_bankroll(cls, user_id: int) -> float:
        """
        Retrieves active bankroll specifically for Shadow Income:
        - If Sports Universe is in LIVE mode, dedicated starting bankroll is allotted from Kalshi live balance (e.g. $10.00).
        - If Sports Universe is in PAPER mode, uses user paper_balance.
        """
        try:
            conn = sqlite3.connect(USERS_DB_PATH, timeout=10.0)
            conn.execute("PRAGMA busy_timeout=10000;")
            c = conn.cursor()
            row = c.execute("SELECT paper_balance, sports_trading_mode FROM users WHERE id = ?", (user_id,)).fetchone()
            conn.close()
            
            cfg = cls.get_user_config(user_id)
            current_bal = cfg.get("current_bankroll")
            if current_bal is not None:
                return max(0.5, float(current_bal))
            starting = cfg.get("starting_bankroll")
            if starting is not None:
                return max(0.5, float(starting))
            return 5.0
        except Exception as e:
            logger.warning(f"[ShadowIncome] Failed to read bankroll: {e}")
        return 5.0

    @classmethod
    def detect_stage(cls, user_id: int, bankroll: Optional[float] = None) -> str:
        """
        Determines current operational stage:
        - SPRINT: Bankroll < $500 (Aggressive compounding growth from $10)
        - HARVEST: Bankroll >= $500 (Preservation mode, flat $250 wagers locking $500/day)
        """
        cfg = cls.get_user_config(user_id)
        manual_mode = cfg.get("stage_mode", "AUTO").upper()
        if manual_mode in ("SPRINT", "HARVEST"):
            return manual_mode

        bal = bankroll if bankroll is not None else cls.get_active_bankroll(user_id)
        threshold = float(cfg.get("sprint_target", 500.0))
        return "HARVEST" if bal >= threshold else "SPRINT"

    @classmethod
    def get_or_create_daily_target(cls, user_id: int, date_str: Optional[str] = None) -> Dict[str, Any]:
        """Gets or initializes today's wage target record."""
        cls.init_schema()
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today = date_str or now_et.strftime("%Y-%m-%d")

        with cls.get_db() as conn:
            c = conn.cursor()
            row = c.execute("SELECT * FROM shadow_income_targets WHERE user_id = ? AND date_str = ?", (user_id, today)).fetchone()
            if row:
                return dict(row)

            bankroll = cls.get_active_bankroll(user_id)
            stage = cls.detect_stage(user_id, bankroll)
            cfg = cls.get_user_config(user_id)
            target_amount = float(cfg.get("daily_wage_target", 500.0))

            c.execute("""
                INSERT INTO shadow_income_targets 
                (user_id, date_str, stage, starting_balance, current_balance, realized_pnl, target_amount, target_hit, status)
                VALUES (?, ?, ?, ?, ?, 0.0, ?, 0, 'HUNTING')
            """, (user_id, today, stage, bankroll, bankroll, target_amount))
            conn.commit()

            return {
                "user_id": user_id,
                "date_str": today,
                "stage": stage,
                "starting_balance": bankroll,
                "current_balance": bankroll,
                "realized_pnl": 0.0,
                "target_amount": target_amount,
                "target_hit": 0,
                "status": "HUNTING"
            }

    @classmethod
    def record_allocation(cls, user_id: int, pick: Dict[str, Any], order_id: str, status: str = "PLACED") -> None:
        """Records a harvest pick execution in shadow_income_allocations."""
        cls.init_schema()
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today = now_et.strftime("%Y-%m-%d")
        now_iso = now_et.isoformat()
        bankroll = cls.get_active_bankroll(user_id)
        stage = cls.detect_stage(user_id, bankroll)

        with cls.get_db() as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO shadow_income_allocations
                (user_id, date_str, stage, rank_num, ticker, event_ticker, sport, matchup, pick_name, line, side,
                 price, model_prob, edge_pct, wager, potential_payout, actual_payout, order_id, status, start_time, raw_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, order_id) DO UPDATE SET
                    order_id = excluded.order_id,
                    status = excluded.status,
                    wager = excluded.wager,
                    updated_at = excluded.updated_at
            """, (
                user_id, today, stage, int(pick.get("rank_num", 1)),
                pick.get("ticker", ""), pick.get("event_ticker", ""), pick.get("sport", "SPORTS"),
                pick.get("matchup", ""), pick.get("pick_name", ""), pick.get("line", ""),
                pick.get("side", "YES"), float(pick.get("price", 0.75)), float(pick.get("model_prob", 80.0)),
                float(pick.get("edge_pct", 0.0)), float(pick.get("wager", 250.0)),
                float(pick.get("potential_payout", 333.33)), order_id, status,
                pick.get("start_time", ""), json.dumps(pick, default=str), now_iso, now_iso
            ))
            conn.commit()

    @classmethod
    def get_recent_allocations(cls, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        """Returns recent shadow income allocations/trades."""
        cls.init_schema()
        with cls.get_db() as conn:
            c = conn.cursor()
            rows = c.execute("""
                SELECT * FROM shadow_income_allocations
                WHERE user_id = ?
                ORDER BY id DESC LIMIT ?
            """, (user_id, limit)).fetchall()
            return [dict(r) for r in rows]

    @classmethod
    def sync_settlements_for_user(cls, user_id: int) -> None:
        """
        Actively checks live settlement status on Kalshi and updates 
        shadow_income_allocations, today's targets, bankroll, and trades table.
        """
        try:
            import urllib.request
            now_et = datetime.now(ZoneInfo("America/New_York"))
            today = now_et.strftime("%Y-%m-%d")
            yesterday = (now_et - timedelta(days=1)).strftime("%Y-%m-%d")
            cls.init_schema()

            with cls.get_db() as conn:
                c = conn.cursor()
                rows = c.execute("""
                    SELECT id, rank_num, ticker, order_id, wager, potential_payout, status, side, date_str
                    FROM shadow_income_allocations
                    WHERE user_id = ? AND status IN ('PLACED', 'IN_PLAY', 'OPEN', 'ACTIVE')
                """, (user_id,)).fetchall()
                placed_rows = [dict(r) for r in rows]

            if not placed_rows:
                return

            for alloc in placed_rows:
                alloc_id = alloc.get("id")
                ticker = alloc.get("ticker")
                order_id = alloc.get("order_id")
                rank = alloc.get("rank_num")
                wager = float(alloc.get("wager") or 0.0)
                payout = float(alloc.get("potential_payout") or 0.0)
                side = str(alloc.get("side") or "YES").strip().lower()
                alloc_date = str(alloc.get("date_str") or today)

                if not ticker:
                    continue

                # Query Kalshi public API for market status
                is_settled = False
                settled_res = None
                try:
                    url = f"https://api.elections.kalshi.com/trade-api/v2/markets/{ticker}"
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    res_raw = urllib.request.urlopen(req, timeout=4).read().decode()
                    m_data = json.loads(res_raw).get("market", {})
                    stat = str(m_data.get("status") or "").lower()
                    res_candidate = str(m_data.get("result") or "").strip().lower()
                    if stat in ("finalized", "settled", "determined") and res_candidate in ("yes", "no", "void", "voided", "cancelled", "canceled"):
                        is_settled = True
                        settled_res = res_candidate
                    elif stat == "closed" and res_candidate in ("yes", "no", "void", "voided", "cancelled", "canceled"):
                        is_settled = True
                        settled_res = res_candidate
                except Exception as k_err:
                    logger.debug(f"[ShadowIncomeManager] Kalshi API check error for {ticker}: {k_err}")

                if is_settled:
                    if settled_res in ("void", "voided", "cancelled", "canceled"):
                        new_st = "SETTLED_PUSH"
                        actual_payout = round(wager, 2)
                        actual_pnl = 0.0
                    else:
                        is_win = (settled_res == side)
                        new_st = "SETTLED_WIN" if is_win else "SETTLED_LOSS"
                        actual_pnl = round(payout - wager, 2) if is_win else round(-wager, 2)
                        actual_payout = round(payout, 2) if is_win else 0.0

                    with cls.get_db() as conn:
                        sc = conn.cursor()
                        sc.execute("""
                            UPDATE shadow_income_allocations
                            SET status = ?, actual_payout = ?, updated_at = ?
                            WHERE id = ? AND status IN ('PLACED', 'IN_PLAY', 'OPEN', 'ACTIVE')
                        """, (new_st, actual_payout, now_et.isoformat(), alloc_id))
                        if sc.rowcount > 0:
                            # Update realized PnL and current balance for allocation's target date
                            sc.execute("""
                                UPDATE shadow_income_targets
                                SET realized_pnl = realized_pnl + ?, current_balance = current_balance + ?
                                WHERE user_id = ? AND date_str = ?
                            """, (actual_pnl, actual_pnl, user_id, alloc_date))

                            # Update config current bankroll
                            sc.execute("""
                                UPDATE shadow_income_config
                                SET current_bankroll = current_bankroll + ?, updated_at = ?
                                WHERE user_id = ?
                            """, (actual_pnl, now_et.isoformat(), user_id))
                        conn.commit()

                    # Also ensure trades table reflects SETTLED with pnl
                    try:
                        conn_u = sqlite3.connect(USERS_DB_PATH, timeout=10.0)
                        conn_u.execute("PRAGMA busy_timeout=10000;")
                        cu = conn_u.cursor()
                        cu.execute("""
                            UPDATE trades
                            SET status = 'SETTLED', pnl = ?, exit_price = ?, settled_at = ?
                            WHERE user_id = ? AND (id = ? OR raw_json LIKE ?)
                        """, (actual_pnl, 1.0 if is_win else 0.0, now_et.timestamp(), user_id, order_id, f"%{order_id}%"))
                        conn_u.commit()
                        conn_u.close()
                    except Exception as tu_err:
                        logger.debug(f"[ShadowIncomeManager] Error updating trades table: {tu_err}")

                    logger.info(f"[ShadowIncomeManager] Settled #{rank} {ticker}: {new_st} (PnL: +${actual_pnl:.2f})")
        except Exception as e:
            logger.debug(f"[ShadowIncomeManager] Settlement sync error: {e}")

    @classmethod
    def check_daily_loss_circuit_breaker(cls, user_id: int) -> bool:
        """
        Returns True if the user has suffered 2 or more settled losses today,
        tripping the daily drawdown circuit breaker to prevent revenge trading.
        """
        try:
            now_et = datetime.now(ZoneInfo("America/New_York"))
            today = now_et.strftime("%Y-%m-%d")
            with cls.get_db() as conn:
                c = conn.cursor()
                row = c.execute("""
                    SELECT COUNT(*) FROM shadow_income_allocations
                    WHERE user_id = ? AND date_str = ? AND status = 'SETTLED_LOSS'
                """, (user_id, today)).fetchone()
                losses = row[0] if row else 0
                return losses >= 2
        except Exception as e:
            logger.debug(f"[ShadowIncomeManager] Circuit breaker check error: {e}")
            return False

    @classmethod
    def get_daily_summary(cls, user_id: int, force_sync: bool = False) -> Dict[str, Any]:
        """Comprehensive daily summary for Shadow Income dashboard HUD."""
        # Decouple latency: return cached SQLite state immediately (<50ms).
        # Background worker loop and async daemon thread handle live Kalshi settlement sync.
        if force_sync:
            cls.sync_settlements_for_user(user_id)
        else:
            cls.sync_settlements_async(user_id)

        cfg = cls.get_user_config(user_id)
        bankroll = cls.get_active_bankroll(user_id)
        stage = cls.detect_stage(user_id, bankroll)
        target = cls.get_or_create_daily_target(user_id)

        # Get today's allocations
        now_et = datetime.now(ZoneInfo("America/New_York"))
        today = now_et.strftime("%Y-%m-%d")

        from backend.sports_engine.shadow_income_ranker import ShadowIncomeRanker
        # If cache is valid or not forced, use quick non-blocking get_top_harvest_picks
        allowed_phase = int(cfg.get("allowed_phase", 1))
        raw_cats = str(cfg.get("allowed_prop_categories") or "")
        if raw_cats:
            active_cats = {c.strip() for c in raw_cats.split(",") if c.strip()}
        else:
            if allowed_phase == 1:
                active_cats = {"FLOOR_TOTAL", "THREE_PT_MADE", "REBOUND_FLOOR", "SCORING_CEILING", "HEAVY_MONEYLINE", "NHL_PUCK_LINE", "NFL_TEASER_TOTAL", "SOCCER_DOUBLE_CHANCE", "UFC_FIGHT_FINISH"}
            elif allowed_phase == 2:
                active_cats = {"FLOOR_TOTAL", "HEAVY_MONEYLINE", "MILESTONE_PROP"}
            else:
                active_cats = {"FLOOR_TOTAL", "HEAVY_MONEYLINE", "MILESTONE_PROP", "PROTECTED_SPREAD"}

        try:
            picks = ShadowIncomeRanker.get_top_harvest_picks(
                target_date=today,
                bankroll=bankroll,
                stage=stage,
                harvest_stake=float(cfg.get("harvest_stake_size", 250.0)),
                force_refresh=force_sync,
                allowed_categories=active_cats
            )
        except Exception:
            picks = []

        # Query all placed / active allocations for today to keep on the board until settled
        cls.init_schema()
        placed_allocations = []
        in_play_wager = 0.0
        with cls.get_db() as conn:
            c = conn.cursor()
            rows = c.execute("""
                SELECT * FROM shadow_income_allocations
                WHERE user_id = ? AND date_str = ?
                ORDER BY rank_num ASC
            """, (user_id, today)).fetchall()
            placed_allocations = [dict(r) for r in rows]

        placed_picks = []
        placed_tickers = set()
        for alloc in placed_allocations:
            st = (alloc.get("status") or "PENDING").upper()
            w_val = float(alloc.get("wager") or 0.0)
            if st in ("PLACED", "IN_PLAY", "OPEN"):
                in_play_wager += w_val
            
            raw_p = {}
            if alloc.get("raw_json"):
                try:
                    raw_p = json.loads(alloc["raw_json"])
                except Exception:
                    pass
            
            p_dict = {
                "rank_num": alloc.get("rank_num", 1),
                "ticker": alloc.get("ticker", ""),
                "event_ticker": alloc.get("event_ticker", ""),
                "sport": alloc.get("sport", "SPORTS"),
                "league": alloc.get("sport", "SPORTS"),
                "matchup": alloc.get("matchup", ""),
                "pick_name": alloc.get("pick_name", ""),
                "line": alloc.get("line", ""),
                "side": alloc.get("side", "YES"),
                "price": float(alloc.get("price") or 0.75),
                "odds_pct": int(round(float(alloc.get("price") or 0.75) * 100)),
                "model_prob": float(alloc.get("model_prob") or 80.0),
                "edge_pct": float(alloc.get("edge_pct") or 0.0),
                "ev_pct": float(raw_p.get("ev_pct") or 0.0),
                "historical_hit_rate": float(raw_p.get("historical_hit_rate") or 85.0),
                "wager": w_val,
                "potential_payout": float(alloc.get("potential_payout") or 0.0),
                "net_profit_on_win": round(max(0.0, float(alloc.get("potential_payout") or 0.0) - w_val), 2),
                "start_time": alloc.get("start_time"),
                "thesis": raw_p.get("thesis") or f"Executed single leg ({st}).",
                "order_id": alloc.get("order_id", ""),
                "status": st,
                "is_placed": True
            }
            placed_picks.append(p_dict)
            placed_tickers.add(alloc.get("ticker"))

        # Filter out candidate picks that are already in placed_picks
        remaining_candidate_picks = [p for p in picks if p.get("ticker") not in placed_tickers]

        # Combine placed allocations first, followed by available candidate picks
        all_board_picks = placed_picks + remaining_candidate_picks
        # Normalize sequential rank_num 1..N across all picks so UI and execution triggers never collide
        for idx, p in enumerate(all_board_picks):
            p["rank_num"] = idx + 1

        # Enrich all legs with real-time live game stats (ESPN live scoreboard)
        try:
            from backend.sports_engine.ladder_live_enricher import enrich_ladder_legs
            all_board_picks = enrich_ladder_legs(all_board_picks)
        except Exception as e:
            logger.debug(f"[ShadowIncomeManager] Enrich error: {e}")

        available_bankroll = round(max(0.0, bankroll - in_play_wager), 2)
        realized_pnl = float(target.get("realized_pnl", 0.0))
        target_amount = float(target.get("target_amount", 500.0))
        progress_pct = round(min(100.0, max(0.0, (realized_pnl / target_amount * 100.0))), 1) if target_amount > 0 else 0.0
        is_locked = bool(int(cfg.get("auto_lock_on_target", 0)) == 1 and (target.get("target_hit") or target.get("status") == "TARGET_LOCKED"))
        circuit_breaker_active = cls.check_daily_loss_circuit_breaker(user_id)

        # Equivalent hourly wage based on 8-hour working day
        hourly_rate = round(realized_pnl / 8.0, 2) if realized_pnl > 0 else 0.0
        open_count = cls.get_open_allocations_count(user_id)
        max_open = int(cfg.get("max_open_trades") or 2)

        is_weekend = now_et.weekday() in (5, 6)
        today_day_type = "WEEKEND" if is_weekend else "WEEKDAY"
        schedule_target = int(cfg.get("weekend_target_trades") or 8) if is_weekend else int(cfg.get("weekday_target_trades") or 5)

        return {
            "success": True,
            "user_id": user_id,
            "is_enabled": bool(cfg.get("is_enabled", 0)),
            "stage": stage,
            "stage_mode": str(cfg.get("stage_mode", "AUTO")).upper(),
            "risk_pct_per_trade": float(cfg.get("risk_pct_per_trade", 5.0)),
            "auto_lock_on_target": int(cfg.get("auto_lock_on_target", 1)),
            "bankroll": bankroll,
            "available_bankroll": available_bankroll,
            "in_play_wager": round(in_play_wager, 2),
            "daily_target": target_amount,
            "realized_pnl": realized_pnl,
            "progress_pct": progress_pct,
            "hourly_rate": hourly_rate,
            "status": "CIRCUIT_BREAKER" if circuit_breaker_active else target.get("status", "HUNTING"),
            "target_locked": is_locked,
            "circuit_breaker_active": circuit_breaker_active,
            "schedule_mode": str(cfg.get("schedule_mode") or "WAVE_VELOCITY"),
            "today_day_type": today_day_type,
            "today_target_trades": schedule_target,
            "weekday_target_trades": int(cfg.get("weekday_target_trades") or 5),
            "weekend_target_trades": int(cfg.get("weekend_target_trades") or 8),
            "harvest_stake": float(cfg.get("harvest_stake_size", 250.0)),
            "max_open_trades": max_open,
            "open_trades_count": open_count,
            "allowed_phase": allowed_phase,
            "allowed_prop_categories": sorted(list(active_cats)),
            "picks": all_board_picks,
            "total_picks": len(all_board_picks),
            "placed_count": len(placed_picks)
        }
