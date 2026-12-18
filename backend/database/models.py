import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

DB_PATH = os.environ.get("USERS_DB_PATH", os.path.join(os.path.dirname(__file__), '..', 'data', 'users.db'))
DATA_DIR = os.environ.get("USERS_DATA_DIR", os.path.join(os.path.dirname(__file__), '..', 'data'))

_user_locks = {}
_user_locks_lock = threading.Lock()

class CrossProcessLock:
    """Thread lock + OS file lock. The web server and the background worker are separate
    processes that read-modify-write the same per-user files and rows; a plain
    threading.Lock only protected against other threads in the same process."""

    def __init__(self, name: str, timeout: float = 60.0):
        self._thread_lock = threading.RLock()
        self._path = os.path.join(DATA_DIR, "locks", f"{name}.lock")
        self._timeout = timeout
        self._fh = None
        self._count = 0

    def _os_lock(self, timeout: float = None):
        os.makedirs(os.path.dirname(self._path), exist_ok=True)
        self._fh = open(self._path, "a+b")
        eff_timeout = self._timeout if (timeout is None or timeout < 0) else timeout
        deadline = time.time() + eff_timeout
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    self._fh.seek(0)
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if eff_timeout <= 0 or time.time() >= deadline:
                    try:
                        self._fh.close()
                    except Exception:
                        pass
                    self._fh = None
                    raise TimeoutError(f"Timed out waiting for lock {self._path}")
                time.sleep(0.05)

    def _os_unlock(self):
        if self._fh is None:
            return
        try:
            try:
                if os.name == "nt":
                    import msvcrt
                    self._fh.seek(0)
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
        finally:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if not self._thread_lock.acquire(blocking, timeout):
            return False
        if self._count == 0:
            try:
                os_timeout = 0.0 if not blocking else (timeout if timeout >= 0 else self._timeout)
                self._os_lock(timeout=os_timeout)
            except Exception:
                self._thread_lock.release()
                if not blocking:
                    return False
                raise
        self._count += 1
        return True

    def release(self):
        if self._count == 0:
            raise RuntimeError("release unlocked lock")
        self._count -= 1
        if self._count == 0:
            try:
                self._os_unlock()
            finally:
                self._thread_lock.release()
        else:
            self._thread_lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def get_user_lock(user_id):
    user_id = str(user_id)
    with _user_locks_lock:
        if user_id not in _user_locks:
            _user_locks[user_id] = CrossProcessLock(f"user_{user_id}")
        return _user_locks[user_id]

import threading

_thread_local = threading.local()

def _open_db_connection():
    old_conn = getattr(_thread_local, 'connection', None)
    if old_conn is not None:
        try:
            old_conn.close()
        except Exception:
            pass
    conn = sqlite3.connect(DB_PATH, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    _thread_local.connection = conn
    _thread_local.db_path = DB_PATH
    return conn

def get_db_connection():
    conn = getattr(_thread_local, 'connection', None)
    # Reopen if this thread has no connection, it was closed, or DB_PATH changed
    # (tests point DB_PATH at a temporary database).
    if conn is None or getattr(_thread_local, 'db_path', None) != DB_PATH:
        return _open_db_connection()
    try:
        conn.execute('SELECT 1')
    except sqlite3.ProgrammingError:
        return _open_db_connection()
    return conn

REQUIRED_COLUMNS = {
    "crypto_trading_mode": "TEXT DEFAULT 'PAPER'",
    "crypto_ai_enabled": "BOOLEAN DEFAULT 1",
    "must_reset_password": "BOOLEAN DEFAULT 0",
    "sports_trading_mode": "TEXT DEFAULT 'PAPER'",
    "sports_ai_enabled": "BOOLEAN DEFAULT 1",
    "investments_trading_mode": "TEXT DEFAULT 'PAPER'",
    "investments_ai_enabled": "BOOLEAN DEFAULT 1",
    "trade_size_dollars": "REAL DEFAULT 2.0",
    "paper_trade_size_dollars": "REAL DEFAULT 2.0",
    "compounding_enabled": "BOOLEAN DEFAULT 0",
    "compounding_current_size_live": "REAL DEFAULT 0.0",
    "compounding_current_size_paper": "REAL DEFAULT 0.0",
    "compounding_max_dollars": "REAL DEFAULT 250.0",
    "stop_loss_pct": "REAL DEFAULT 75.0",
    "stop_loss_enabled": "BOOLEAN DEFAULT 1",
    "one_click_trade": "BOOLEAN DEFAULT 0",
    "auto_force_trade": "BOOLEAN DEFAULT 0",
    "target_asset": "TEXT DEFAULT 'BTC'",
    "trading_style": "TEXT DEFAULT 'AUTO'",
    "signal_source": "TEXT DEFAULT 'RL_DQN'",
    "take_profit_pct": "REAL DEFAULT 50.0",
    "take_profit_enabled": "BOOLEAN DEFAULT 1",
    "max_daily_trades": "INTEGER DEFAULT 10",
    "max_daily_risk": "REAL DEFAULT 50.0",
    "trailing_stop_enabled": "BOOLEAN DEFAULT 0",
    "trailing_stop_activation_pct": "REAL DEFAULT 35.0",
    "trailing_stop_distance_pct": "REAL DEFAULT 6.0",
    "eth_exit_override": "BOOLEAN DEFAULT 0",
    "btc_model_choice": "TEXT DEFAULT ''",
    "eth_model_choice": "TEXT DEFAULT ''",
    "eth_take_profit_pct": "REAL DEFAULT 50.0",
    "eth_take_profit_enabled": "BOOLEAN DEFAULT 1",
    "eth_stop_loss_pct": "REAL DEFAULT 75.0",
    "eth_stop_loss_enabled": "BOOLEAN DEFAULT 1",
    "eth_trailing_stop_enabled": "BOOLEAN DEFAULT 0",
    "eth_trailing_stop_activation_pct": "REAL DEFAULT 35.0",
    "eth_trailing_stop_distance_pct": "REAL DEFAULT 6.0",
    "second_entry_enabled": "BOOLEAN DEFAULT 0",
    "second_entry_max_ask": "REAL DEFAULT 0.62",
    "reentry_after_stop_loss": "BOOLEAN DEFAULT 0",
    "model_choice": "TEXT DEFAULT 'RL_DQN'",
    "train_window": "INTEGER DEFAULT 4000",
    "regularization_c": "REAL DEFAULT 0.5",
    "class_weight": "TEXT DEFAULT 'balanced'",
    "xgb_estimators": "INTEGER DEFAULT 300",
        "xgb_max_depth": "INTEGER DEFAULT 5",
    "trading_universe": "TEXT DEFAULT 'CRYPTO'",
    "min_sports_confidence": "REAL DEFAULT 70.0",
    "min_sports_edge": "REAL DEFAULT 3.0",
    "sports_max_wager": "REAL DEFAULT 10.0",
    "sports_trade_size_dollars": "REAL DEFAULT 10.0",
    "sports_include_live": "BOOLEAN DEFAULT 0",
    "sports_sport_config": "TEXT",
    "xgb_learning_rate": "REAL DEFAULT 0.1",
    "ignore_pass_technical": "BOOLEAN DEFAULT 0",
    "one_shot_ai": "BOOLEAN DEFAULT 0",
    "profile_pic": "TEXT DEFAULT NULL",
    "notify_trade_results": "BOOLEAN DEFAULT 1",
    "notify_market_trends": "BOOLEAN DEFAULT 1",
    # id of the newest "What's New" update this user has seen (see backend/announcements.json)
    "last_seen_update": "TEXT DEFAULT NULL",
    # id of the update whose header bell the user hid early ("Hide bell")
    "dismissed_update": "TEXT DEFAULT NULL",
    # Edge guard: skip entries whose expected profit after fees is below min_edge_cents
    "edge_gate_enabled": "BOOLEAN DEFAULT 1",
    "min_edge_cents": "REAL DEFAULT 0.0",
    "use_kelly_criterion": "BOOLEAN DEFAULT 0",
    # Dynamic volatility-based risk: scale TP/SL % by the asset's current ATR vs its 24h norm
    "atr_risk_enabled": "BOOLEAN DEFAULT 0",
    "sports_active_leagues": "TEXT DEFAULT 'NFL,MLB,NPB/KBO,SOC,UFC,TEN,NHL'",
    "sports_min_price": "REAL DEFAULT 0.20",
    "sports_max_price": "REAL DEFAULT 0.80",
    "sports_max_daily_trades": "INTEGER DEFAULT 10",
    "sports_max_open_trades": "INTEGER DEFAULT 5",
    "sports_max_daily_risk": "REAL DEFAULT 100.0",
    "sports_tp_enabled": "BOOLEAN DEFAULT 0",
    "sports_tp_pct": "REAL DEFAULT 35.0",
    "sports_use_kelly": "BOOLEAN DEFAULT 0",
    "sports_market_types": "TEXT DEFAULT 'GAME,SPREAD,TOTAL,PROP'",
    "sports_active_props": "TEXT DEFAULT 'ANYTIME_TD,PASSING_YDS,RUSHING_YDS,RECEIVING_YDS,HOME_RUNS,STRIKEOUTS,HITS_RUNS_RBIS,TOTAL_BASES,OTHER'",
    "sports_strategy": "TEXT DEFAULT 'STANDARD'",
    "sports_max_parlay_legs": "INTEGER DEFAULT 2",
    # --- INVESTMENTS UNIVERSE (Robinhood US Stocks, ETFs & Equity Options) ---
    "rh_username_enc": "TEXT DEFAULT NULL",
    "rh_password_enc": "TEXT DEFAULT NULL",
    "rh_totp_secret_enc": "TEXT DEFAULT NULL",
    "rh_api_key_id": "TEXT DEFAULT NULL",
    "rh_api_private_key_enc": "TEXT DEFAULT NULL",
    "rh_mcp_url": "TEXT DEFAULT 'https://agent.robinhood.com/mcp/trading'",
    "rh_mcp_token_enc": "TEXT DEFAULT NULL",
    "rh_mcp_refresh_token_enc": "TEXT DEFAULT NULL",
    "rh_mcp_client_id": "TEXT DEFAULT NULL",
    "rh_auth_mode": "TEXT DEFAULT 'ROBINHOOD_MCP'",
    "rh_account_type": "TEXT DEFAULT 'CASH'",
    "investments_paper_balance": "REAL DEFAULT 10000.0",
    "investments_trade_size_dollars": "REAL DEFAULT 250.0",
    "investments_paper_trade_size_dollars": "REAL DEFAULT 500.0",
    "investments_asset_classes": "TEXT DEFAULT 'STOCKS,ETFS,OPTIONS'",
    "investments_screener_mode": "TEXT DEFAULT 'HYBRID'",
    "investments_watchlist": "TEXT DEFAULT 'SPY,QQQ,NVDA,TSLA,AAPL,META,AMD,AMZN,MSFT,IWM'",
    # 15M Crypto/Forex Volatility Spike & Dip Scalper and Pre-Settlement Expiration Guard
    "spike_dip_strategy_enabled": "BOOLEAN DEFAULT 1",
    "pre_settlement_guard_enabled": "BOOLEAN DEFAULT 1",
    "pre_settlement_seconds": "INTEGER DEFAULT 90",
    # Every-Interval Gemini High-Reasoning Force Execution Mode
    "gemini_every_interval_enabled": "BOOLEAN DEFAULT 0",
    "eit_enabled_assets": "TEXT DEFAULT ''",
    "pure_ai_mode": "BOOLEAN DEFAULT 0",
    "execute_opposite": "BOOLEAN DEFAULT 0",
    "ai_dynamic_exits_enabled": "BOOLEAN DEFAULT 1",
    "eit_pullback_sniper_enabled": "BOOLEAN DEFAULT 0",
    "eit_sniper_max_wait_minutes": "INTEGER DEFAULT 0",
    # Market Regime Adaptive Engine & Specialized Chop Trader
    "regime_mode": "TEXT DEFAULT 'AUTO_ADAPTIVE'",
    "chop_engine_enabled": "BOOLEAN DEFAULT 1",
    "chop_take_profit_cents": "REAL DEFAULT 12.0",
    "investments_strategy": "TEXT DEFAULT 'ALL'",
    "investments_min_confidence": "REAL DEFAULT 72.0",
    "investments_min_rvol": "REAL DEFAULT 1.3",
    "investments_max_daily_trades": "INTEGER DEFAULT 50",
    "investments_max_open_positions": "INTEGER DEFAULT 5",
    "investments_max_daily_risk": "REAL DEFAULT 500.0",
    "investments_stock_tp_pct": "REAL DEFAULT 2.5",
    "investments_stock_sl_pct": "REAL DEFAULT 1.0",
    "investments_option_tp_pct": "REAL DEFAULT 35.0",
    "investments_option_sl_pct": "REAL DEFAULT 20.0",
    "investments_trailing_stop_enabled": "BOOLEAN DEFAULT 1",
    "investments_trailing_stop_pct": "REAL DEFAULT 0.8",
    "investments_eod_auto_flatten": "BOOLEAN DEFAULT 1",
    "investments_extended_hours": "BOOLEAN DEFAULT 0",
    "investments_allow_fractional": "BOOLEAN DEFAULT 1",
    "investments_options_delta_target": "REAL DEFAULT 0.45",
    "investments_options_dte_window": "TEXT DEFAULT '0DTE_WEEKLY'",
    "investments_options_max_spread_pct": "REAL DEFAULT 8.0",
    "investments_options_min_oi": "INTEGER DEFAULT 250",
    "investments_use_kelly": "BOOLEAN DEFAULT 0",
    # LIVE auto-trading opt-in (default OFF) + professional risk engine
    "investments_live_autotrade_enabled": "BOOLEAN DEFAULT 0",
    "investments_live_max_dollars_per_day": "REAL DEFAULT 25.0",
    "investments_risk_per_trade_pct": "REAL DEFAULT 1.0",
    "investments_max_exposure_pct": "REAL DEFAULT 50.0",
    "investments_max_consecutive_losses": "INTEGER DEFAULT 3",
    "investments_cooldown_minutes": "INTEGER DEFAULT 60",
    "investments_kill_switch": "BOOLEAN DEFAULT 0",
    "investments_kill_switch_at": "REAL DEFAULT NULL",
    "investments_dividend_autotrade_enabled": "BOOLEAN DEFAULT 0",
    "investments_daytrade_autotrade_enabled": "BOOLEAN DEFAULT 0",
    "investments_daytrade_trade_size_dollars": "REAL DEFAULT 100.0",
    "investments_daytrade_max_daily_spend": "REAL DEFAULT 2500.0",
    "investments_daytrade_max_open_positions": "INTEGER DEFAULT 5",
}

INVESTMENTS_RISK_COLUMNS = (
    "investments_live_autotrade_enabled", "investments_live_max_dollars_per_day",
    "investments_risk_per_trade_pct", "investments_max_exposure_pct",
    "investments_max_consecutive_losses", "investments_cooldown_minutes",
    "investments_kill_switch", "investments_kill_switch_at",
)

def init_db():
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS trades (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                ticker TEXT,
                side TEXT,
                entry_price REAL,
                exit_price REAL,
                count INTEGER DEFAULT 0,
                pnl REAL DEFAULT 0.0,
                status TEXT DEFAULT 'OPEN',
                mode TEXT DEFAULT 'PAPER',
                reason TEXT,
                exit_reason TEXT,
                trading_style TEXT,
                signal_source TEXT,
                timestamp REAL,
                settled_at REAL,
                ml_reasoning TEXT,
                catalysts TEXT,
                raw_json TEXT,
                min_seen_bid REAL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_user_status ON trades(user_id, status)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_user_mode ON trades(user_id, mode)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_user_ts ON trades(user_id, timestamp DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_user_status_ts ON trades(user_id, status, timestamp DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_user_ticker ON trades(user_id, ticker)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_status_ticker ON trades(status, ticker)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_user_mode_ts ON trades(user_id, mode, timestamp DESC)')

        cursor.executescript('''
            

CREATE TABLE IF NOT EXISTS user_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    profile_name TEXT NOT NULL,
    settings_json TEXT NOT NULL,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS support_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    issue_text TEXT,
    status TEXT DEFAULT 'OPEN',
    bot_recommendation TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                kalshi_key_id TEXT,
                kalshi_priv_key_encrypted TEXT,
                is_active BOOLEAN DEFAULT 1,
                role TEXT DEFAULT 'user',
                trading_mode TEXT DEFAULT 'PAPER',
                paper_balance REAL DEFAULT 500.0,
                ai_enabled BOOLEAN DEFAULT 1,
                stop_loss_pct REAL DEFAULT 75.0,
                one_click_trade BOOLEAN DEFAULT 0
            )
        ''')
        conn.commit()

        # Schema auto-migration: check for missing columns and alter table
        cursor.execute("PRAGMA table_info(users)")
        existing_cols = {row[1] for row in cursor.fetchall()}
        for col_name, col_def in REQUIRED_COLUMNS.items():
            if col_name not in existing_cols:
                try:
                    cursor.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")
                    conn.commit()
                except sqlite3.OperationalError as e:
                    logger.warning(f"Failed to add column {col_name}: {e}")

        # Trades schema auto-migration
        cursor.execute("PRAGMA table_info(trades)")
        existing_trade_cols = {row[1] for row in cursor.fetchall()}
        if "min_seen_bid" not in existing_trade_cols:
            try:
                cursor.execute("ALTER TABLE trades ADD COLUMN min_seen_bid REAL")
                conn.commit()
            except sqlite3.OperationalError as e:
                logger.warning(f"Failed to add min_seen_bid to trades: {e}")
        
        # Ensure performance indexes exist (idempotent with IF NOT EXISTS)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_is_active ON users(is_active)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS revoked_tokens (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER,
                revoked_at REAL
            )
        ''')
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_revoked_tokens_revoked_at ON revoked_tokens(revoked_at)")
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS user_portfolio_configs (
                user_id INTEGER PRIMARY KEY,
                config_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS gemini_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                asset TEXT NOT NULL,
                ticker TEXT NOT NULL,
                direction TEXT NOT NULL,
                confidence REAL NOT NULL,
                ts REAL NOT NULL
            )
        ''')
        cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_gemini_calls_asset_ticker ON gemini_calls(asset, ticker)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_gemini_calls_asset_ts ON gemini_calls(asset, ts DESC)")
        conn.commit()
        _limit_admins_to_owner_once(cursor)
        conn.commit()
        _fix_bot_trades_labeled_manual_once(cursor)
        conn.commit()
        _upgrade_daytrade_slot_caps_once(cursor)
        conn.commit()
        try:
            cursor.execute('''
                UPDATE users
                SET crypto_trading_mode = COALESCE(crypto_trading_mode, trading_mode, 'PAPER'),
                    sports_trading_mode = COALESCE(sports_trading_mode, trading_mode, 'PAPER'),
                    investments_trading_mode = COALESCE(investments_trading_mode, trading_mode, 'PAPER')
                WHERE crypto_trading_mode IS NULL OR sports_trading_mode IS NULL OR investments_trading_mode IS NULL
            ''')
            conn.commit()
        except Exception as _bf_err:
            logger.warning(f"Backfill per-universe mode failed: {_bf_err}")
        try:
            cursor.execute('''
                UPDATE users
                SET crypto_ai_enabled = COALESCE(crypto_ai_enabled, ai_enabled, 1),
                    sports_ai_enabled = COALESCE(sports_ai_enabled, ai_enabled, 1),
                    investments_ai_enabled = COALESCE(investments_ai_enabled, ai_enabled, 1)
                WHERE crypto_ai_enabled IS NULL OR sports_ai_enabled IS NULL OR investments_ai_enabled IS NULL
            ''')
            conn.commit()
        except Exception as _bf_err2:
            logger.warning(f"Backfill per-universe ai_enabled failed: {_bf_err2}")
    finally:
        conn.close()


# ── Manual vs. bot trades ───────────────────────────────────────────────────────────
# A trade is "manual" only if the user OPENED it by hand (trade buttons, owner 1-click,
# or a position found on their Kalshi account that the bot didn't place). How it was
# CLOSED (MANUAL_CLOSE, stop-loss...) never makes an auto trade manual.
_BOT_REASON_MARKERS = ("AI_COPY", "AI_SIGNAL", "FORCE_", "SECOND_ENTRY", "RECONCIL", "SCALPER", "RL_")
_EXIT_REASON_PREFIXES = ("MANUAL_CLOSE", "SETTLEMENT", "STOP_LOSS", "TAKE_PROFIT", "TRAILING_STOP")


def _reason_is_bot(reason) -> bool:
    r = str(reason or "").upper()
    return any(m in r for m in _BOT_REASON_MARKERS)


def is_manual_entry(trade) -> bool:
    if not isinstance(trade, dict):
        return False
    reason = str(trade.get("reason") or "").upper().strip()
    if trade.get("is_auto") is True or trade.get("bot_recovered") or _reason_is_bot(reason):
        return False
    if reason.startswith(_EXIT_REASON_PREFIXES):
        return False  # legacy record with its exit reason stored in 'reason'
    if reason == "MANUAL" or reason.startswith("MANUAL_") or trade.get("manual_sync"):
        return True
    if trade.get("is_manual") is True or str(trade.get("trade_source") or "").upper() == "MANUAL":
        return True
    return (str(trade.get("trading_style") or "").upper() == "MANUAL"
            or str(trade.get("signal_source") or "").upper() == "MANUAL")


def bot_style_from_reason(reason):
    """'AI_COPY (SNIPER)' -> 'SNIPER'"""
    import re
    m = re.search(r"\(([A-Z_]+)\)", str(reason or "").upper())
    return m.group(1) if m else None


def _fix_bot_trades_labeled_manual_once(cursor):
    """One-time repair (Sep 2026): some bot trades were saved with trading_style /
    signal_source 'MANUAL', so they showed as manual trades. Restore the style from
    the trade's reason (e.g. 'AI_COPY (SNIPER)'); the unknown source is cleared so the
    app falls back to the user's signal source. Only labels change, never P&L."""
    key = "bot_trades_manual_labels_fixed_v1"
    try:
        cursor.execute("CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)")
        cursor.execute("SELECT value FROM app_meta WHERE key = ?", (key,))
        if cursor.fetchone():
            return
        cursor.execute("SELECT id, raw_json FROM trades WHERE UPPER(COALESCE(trading_style,'')) = 'MANUAL' "
                       "OR UPPER(COALESCE(signal_source,'')) = 'MANUAL'")
        fixed = 0
        for trade_id, raw in cursor.fetchall():
            try:
                t = json.loads(raw or "{}")
            except (TypeError, ValueError):
                continue
            if not _reason_is_bot(t.get("reason")):
                continue
            style = bot_style_from_reason(t.get("reason")) or "AUTO"
            t["trading_style"] = style
            t.pop("signal_source", None)
            t["is_manual"] = False
            cursor.execute("UPDATE trades SET trading_style = ?, signal_source = NULL, raw_json = ? WHERE id = ?",
                           (style, json.dumps(t), trade_id))
            fixed += 1
        cursor.execute("INSERT INTO app_meta (key, value) VALUES (?, ?)", (key, str(fixed)))
        if fixed:
            logger.warning(f"[Trades] Relabeled {fixed} bot trade(s) that had been saved as MANUAL.")
    except sqlite3.Error as e:
        logger.warning(f"[Trades] Manual-label repair skipped: {e}")


# The owner account: the only account allowed to manage roles, LIVE trading, deletions
# and resets from the admin panel. Override with SAAS_OWNER_USERNAME in .env.
OWNER_USERNAME = os.environ.get("SAAS_OWNER_USERNAME", "Vill3.G").strip()


def is_owner_account(user) -> bool:
    return bool(user) and str(user.get("username", "")).lower() == OWNER_USERNAME.lower()


def _limit_admins_to_owner_once(cursor):
    """One-time cleanup (Sep 2026): every account had been given the admin role.
    Demote everyone except the owner. Runs once; admins promoted later are kept."""
    try:
        cursor.execute("CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)")
        cursor.execute("SELECT value FROM app_meta WHERE key = 'admins_limited_to_owner_v1'")
        if cursor.fetchone():
            return
        cursor.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", (OWNER_USERNAME,))
        if not cursor.fetchone():
            return  # owner account not created yet: don't lock anyone out
        cursor.execute("UPDATE users SET role = 'admin' WHERE LOWER(username) = LOWER(?)", (OWNER_USERNAME,))
        cursor.execute("UPDATE users SET role = 'user' WHERE role = 'admin' AND LOWER(username) != LOWER(?)", (OWNER_USERNAME,))
        demoted = cursor.rowcount
        cursor.execute("INSERT INTO app_meta (key, value) VALUES ('admins_limited_to_owner_v1', ?)",
                       (str(int(time.time())),))
        logger.warning(f"[Security] Admin role limited to owner '{OWNER_USERNAME}'; demoted {demoted} other account(s).")
    except sqlite3.Error as e:
        logger.warning(f"[Security] Admin cleanup skipped: {e}")

def _upgrade_daytrade_slot_caps_once(cursor):
    """One-time upgrade: bump legacy DayTrading defaults (3 slots / 8 trades / $250 spend) to 5 / 50 / $2500."""
    try:
        cursor.execute("CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)")
        cursor.execute("SELECT value FROM app_meta WHERE key = 'daytrade_slot_caps_v2'")
        if cursor.fetchone():
            return
        cursor.execute("UPDATE users SET investments_daytrade_max_open_positions = 5 WHERE investments_daytrade_max_open_positions IS NULL OR investments_daytrade_max_open_positions = 3")
        cursor.execute("UPDATE users SET investments_max_open_positions = 5 WHERE investments_max_open_positions IS NULL OR investments_max_open_positions = 4")
        cursor.execute("UPDATE users SET investments_max_daily_trades = 50 WHERE investments_max_daily_trades IS NULL OR investments_max_daily_trades = 8")
        cursor.execute("UPDATE users SET investments_daytrade_max_daily_spend = 2500.0 WHERE investments_daytrade_max_daily_spend IS NULL OR investments_daytrade_max_daily_spend = 250.0")
        cursor.execute("INSERT INTO app_meta (key, value) VALUES ('daytrade_slot_caps_v2', ?)", (str(int(time.time())),))
    except sqlite3.Error as e:
        logger.warning(f"[DayTrade] One-time slot cap upgrade skipped: {e}")

def update_user_ai_enabled(user_id: int, enabled: bool):
    val_int = 1 if enabled else 0
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT trading_universe FROM users WHERE id = ?", (user_id,))
        row = c.fetchone()
        active_u = (row[0] or "CRYPTO").upper().strip() if row else "CRYPTO"
        if "SPORTS" in active_u:
            col = "sports_ai_enabled"
        elif "INVESTMENTS" in active_u:
            col = "investments_ai_enabled"
        else:
            col = "crypto_ai_enabled"
        c.execute(f"UPDATE users SET ai_enabled = ?, {col} = ? WHERE id = ?", (val_int, val_int, user_id))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception as e:
        logger.warning(f"Failed to invalidate cache: {e}")

VALID_TRADING_UNIVERSES = {"CRYPTO", "SPORTS", "INVESTMENTS", "BOTH", "ALL"}

def _normalize_trading_universe(universe: str) -> str:
    """Map a trading_universe value to one of VALID_TRADING_UNIVERSES.

    Legacy names (FINANCIAL, CRYPTO/FOREX, FOREX, ...) map to CRYPTO. Anything else raises ValueError, so a
    typo can't silently put a user into the wrong universe. None means "not provided" and is
    handled by callers before this is reached."""
    if universe is None:
        return "CRYPTO"
    raw = str(universe).strip().upper()
    if raw in VALID_TRADING_UNIVERSES:
        return raw
    parts = [p.strip().upper() for p in raw.split(",") if p.strip()]
    norm_parts = set()
    for p in parts:
        if p in ("CRYPTO", "CRYPTO/FOREX", "CRYPTO_FOREX", "FOREX", "FINANCIAL"):
            norm_parts.add("CRYPTO")
        elif p == "SPORTS":
            norm_parts.add("SPORTS")
        elif p == "INVESTMENTS":
            norm_parts.add("INVESTMENTS")
        else:
            raise ValueError(f"Invalid trading_universe: {universe!r}")
    if not norm_parts:
        raise ValueError(f"Invalid trading_universe: {universe!r}")
    if norm_parts == {"CRYPTO", "SPORTS", "INVESTMENTS"}:
        return "ALL"
    if norm_parts == {"CRYPTO", "SPORTS"}:
        return "BOTH"
    return ",".join(sorted(list(norm_parts)))

def update_user_trading_universe(user_id: int, universe: str):
    norm = _normalize_trading_universe(universe)
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET trading_universe = ? WHERE id = ?", (norm, user_id))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception as e:
        logger.warning(f"Failed to invalidate cache: {e}")

def get_user_universe_mode(user: dict, universe: str = "CRYPTO") -> str:
    """Return user's PAPER/LIVE trading mode for a specific universe, falling back to legacy trading_mode."""
    if not isinstance(user, dict):
        return "PAPER"
    u = (universe or "CRYPTO").upper().strip()
    if u in ("SPORTS", "SPORT"):
        val = user.get("sports_trading_mode")
    elif u in ("INVESTMENTS", "INVESTMENT", "EQUITY", "OPTIONS", "STOCKS"):
        val = user.get("investments_trading_mode")
    else:
        val = user.get("crypto_trading_mode")
    if not val:
        val = user.get("trading_mode")
    return str(val or "PAPER").upper().strip()

def update_user_universe_trading_mode(user_id: int, universe: str, mode: str):
    """Update trading mode for a specific universe (CRYPTO, SPORTS, INVESTMENTS).
    Also syncs trading_mode if this universe matches the user's active trading_universe."""
    u = (universe or "CRYPTO").upper().strip()
    mode_clean = str(mode or "PAPER").upper().strip()
    if mode_clean not in ("PAPER", "LIVE"):
        mode_clean = "PAPER"
    col_map = {
        "SPORTS": "sports_trading_mode",
        "SPORT": "sports_trading_mode",
        "INVESTMENTS": "investments_trading_mode",
        "INVESTMENT": "investments_trading_mode",
        "EQUITY": "investments_trading_mode",
        "OPTIONS": "investments_trading_mode",
        "STOCKS": "investments_trading_mode",
    }
    col = col_map.get(u, "crypto_trading_mode")
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT trading_universe FROM users WHERE id = ?", (user_id,))
        row = c.fetchone()
        active_u = (row[0] or "CRYPTO").upper().strip() if row else "CRYPTO"
        if u in active_u or active_u in u or active_u in ("ALL", "BOTH"):
            c.execute(f"UPDATE users SET {col} = ?, trading_mode = ? WHERE id = ?", (mode_clean, mode_clean, user_id))
        else:
            c.execute(f"UPDATE users SET {col} = ? WHERE id = ?", (mode_clean, user_id))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor.saas_broadcaster import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception as e:
        logger.warning(f"Failed to invalidate cache: {e}")
    try:
        user_cfg_file = os.path.join(DATA_DIR, "users", str(user_id), "trading_config.json")
        if os.path.exists(user_cfg_file):
            with get_user_lock(user_id):
                with open(user_cfg_file, "r", encoding="utf-8") as f:
                    cfg_data = json.load(f)
                if isinstance(cfg_data, dict):
                    cfg_data[col] = mode_clean
                    if u in active_u or active_u in u:
                        cfg_data["mode"] = mode_clean
                        if "ai_settings" in cfg_data and isinstance(cfg_data["ai_settings"], dict):
                            cfg_data["ai_settings"]["dryRun"] = (mode_clean == "PAPER")
                    with open(user_cfg_file, "w", encoding="utf-8") as f:
                        json.dump(cfg_data, f, indent=2)
    except Exception as e:
        logger.warning(f"Failed to sync user trading_config.json: {e}")

def get_user_universe_ai_enabled(user: dict, universe: str = "CRYPTO") -> bool:
    """Return user's AUTO toggle for a specific universe, falling back to legacy ai_enabled."""
    if not isinstance(user, dict):
        return True
    u = (universe or "CRYPTO").upper().strip()
    if u in ("SPORTS", "SPORT"):
        val = user.get("sports_ai_enabled")
    elif u in ("INVESTMENTS", "INVESTMENT", "EQUITY", "OPTIONS", "STOCKS"):
        val = user.get("investments_ai_enabled")
    else:
        val = user.get("crypto_ai_enabled")
    if val is None:
        val = user.get("ai_enabled", 1)
    return bool(int(val) if isinstance(val, (int, str)) and str(val).isdigit() else val)

def update_user_universe_ai_enabled(user_id: int, universe: str, enabled: bool):
    """Update auto trading toggle for a specific universe (CRYPTO, SPORTS, INVESTMENTS).
    Also syncs legacy ai_enabled if this universe matches the user's active trading_universe."""
    u = (universe or "CRYPTO").upper().strip()
    val_int = 1 if enabled else 0
    col_map = {
        "SPORTS": "sports_ai_enabled",
        "SPORT": "sports_ai_enabled",
        "INVESTMENTS": "investments_ai_enabled",
        "INVESTMENT": "investments_ai_enabled",
        "EQUITY": "investments_ai_enabled",
        "OPTIONS": "investments_ai_enabled",
        "STOCKS": "investments_ai_enabled",
    }
    col = col_map.get(u, "crypto_ai_enabled")
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT trading_universe FROM users WHERE id = ?", (user_id,))
        row = c.fetchone()
        active_u = (row[0] or "CRYPTO").upper().strip() if row else "CRYPTO"
        if u in active_u or active_u in u or active_u in ("ALL", "BOTH"):
            c.execute(f"UPDATE users SET {col} = ?, ai_enabled = ? WHERE id = ?", (val_int, val_int, user_id))
        else:
            c.execute(f"UPDATE users SET {col} = ? WHERE id = ?", (val_int, user_id))
        conn.commit()
    finally:
        conn.close()

    try:
        from backend.btc.auto_executor.saas_broadcaster import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception as e:
        logger.warning(f"Failed to invalidate cache: {e}")

    try:
        user_cfg_file = os.path.join(DATA_DIR, "users", str(user_id), "trading_config.json")
        if os.path.exists(user_cfg_file):
            with get_user_lock(user_id):
                with open(user_cfg_file, "r", encoding="utf-8") as f:
                    cfg_data = json.load(f)
                if isinstance(cfg_data, dict):
                    cfg_data[col] = bool(enabled)
                    if u in active_u or active_u in u:
                        cfg_data["ai_enabled"] = bool(enabled)
                        if "ai_settings" in cfg_data and isinstance(cfg_data["ai_settings"], dict):
                            cfg_data["ai_settings"]["enabled"] = bool(enabled)
                    with open(user_cfg_file, "w", encoding="utf-8") as f:
                        json.dump(cfg_data, f, indent=2)
    except Exception as e:
        logger.warning(f"Failed to sync user trading_config.json: {e}")

def ensure_user_investments_universe(user_id: int) -> str:
    """Ensure INVESTMENTS is included in the user's trading_universe without clobbering existing universes."""
    user = get_user_by_id(user_id)
    cur = str((user or {}).get("trading_universe") or "CRYPTO").upper().strip()
    if "INVESTMENTS" in cur or cur == "ALL":
        return cur
    if cur == "BOTH" or ("CRYPTO" in cur and "SPORTS" in cur):
        new_u = "ALL"
    elif cur in ("CRYPTO", "FINANCIAL", "") or "CRYPTO" in cur:
        new_u = "CRYPTO,INVESTMENTS"
    elif "SPORTS" in cur:
        new_u = "INVESTMENTS,SPORTS"
    else:
        new_u = "INVESTMENTS"
    update_user_trading_universe(user_id, new_u)
    return new_u

def update_user_trading_mode(user_id: int, mode: str):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET trading_mode = ? WHERE id = ?", (mode, user_id))
        conn.commit()
    finally:
        conn.close()

    try:
        from backend.btc.auto_executor.saas_broadcaster import \
            invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception as e:
        logger.warning(f"Failed to invalidate cache: {e}")

    # Synchronize user's isolated trading_config.json
    try:
        user_cfg_file = os.path.join(DATA_DIR, 'users', str(user_id), 'trading_config.json')
        if os.path.exists(user_cfg_file):
            with get_user_lock(user_id):
                with open(user_cfg_file, 'r', encoding='utf-8') as f:
                    cfg_data = json.load(f)
                if isinstance(cfg_data, dict):
                    cfg_data['mode'] = mode
                    if 'ai_settings' in cfg_data and isinstance(cfg_data['ai_settings'], dict):
                        cfg_data['ai_settings']['dryRun'] = (mode.upper() == 'PAPER')
                    from backend.btc.io_utils import atomic_json_write
                    atomic_json_write(user_cfg_file, cfg_data)
    except (json.JSONDecodeError, FileNotFoundError, OSError) as e:
        logger.warning(f"Failed to update user config: {e}")

    # Synchronize in-memory executor if one exists
    try:
        from backend.core.registry import _guest_executors
        key = f"GUEST:{user_id}:BTC"
        if key in _guest_executors:
            ex = _guest_executors[key]
            ex.mode = mode
            if hasattr(ex, "ai_settings") and isinstance(ex.ai_settings, dict):
                ex.ai_settings["dryRun"] = (mode.upper() == "PAPER")
            ex._save_config()
    except Exception as e:
        logger.warning(f"Failed to sync in-memory executor: {e}")

def update_user_paper_balance(user_id: int, new_balance: float):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET paper_balance = ? WHERE id = ?", (new_balance, user_id))
        conn.commit()
    finally:
        conn.close()

    users_dir = os.path.join(DATA_DIR, 'users')
    if not os.path.exists(users_dir):
        os.makedirs(users_dir, exist_ok=True)

def deduct_user_paper_balance(user_id: int, cost: float) -> bool:
    """Atomically deduct cost from user's paper balance if sufficient funds exist."""
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET paper_balance = paper_balance - ? WHERE id = ? AND paper_balance >= ?", (cost, user_id, cost))
        conn.commit()
        return c.rowcount > 0
    finally:
        conn.close()

def credit_user_paper_balance(user_id: int, amount: float) -> None:
    """Atomically credit settlement or profit to user's paper balance."""
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET paper_balance = paper_balance + ? WHERE id = ?", (amount, user_id))
        conn.commit()
    finally:
        conn.close()

def deduct_user_investments_paper_balance(user_id: int, cost: float) -> bool:
    """Atomically deduct cost from user's investments paper balance if sufficient funds exist."""
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            "UPDATE users SET investments_paper_balance = investments_paper_balance - ? WHERE id = ? AND investments_paper_balance >= ?",
            (cost, user_id, cost)
        )
        conn.commit()
        return c.rowcount > 0
    finally:
        conn.close()

def credit_user_investments_paper_balance(user_id: int, amount: float) -> None:
    """Atomically credit settlement or profit to user's investments paper balance."""
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET investments_paper_balance = investments_paper_balance + ? WHERE id = ?", (amount, user_id))
        conn.commit()
    finally:
        conn.close()

def reset_user_investments_paper_balance(user_id: int, balance: float = 10000.0) -> bool:
    """Reset user's investments paper balance to default."""
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET investments_paper_balance = ? WHERE id = ?", (float(balance), user_id))
        conn.commit()
        return c.rowcount > 0
    finally:
        conn.close()

def get_user_by_username(username):
    conn = get_db_connection()
    
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE username = ?", (username,))
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def get_user_by_id(user_id):
    conn = get_db_connection()
    
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def create_user(username, password_hash):
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("INSERT INTO users (username, password_hash, investments_max_daily_trades, investments_max_open_positions, investments_daytrade_max_daily_spend, investments_daytrade_max_open_positions) VALUES (?, ?, 50, 5, 2500.0, 5)", (username, password_hash))
        user_id = cursor.lastrowid
        conn.commit()
        
        user_dir = os.path.join(DATA_DIR, 'users', str(user_id))
        os.makedirs(user_dir, exist_ok=True)
        with open(os.path.join(user_dir, 'trades_history.json'), 'w') as f:
            json.dump([], f)
            
        return user_id
    except sqlite3.IntegrityError:
        return None
    finally:
        conn.close()

def update_user_kalshi_keys(user_id, key_id, priv_key_encrypted):
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET kalshi_key_id = ?, kalshi_priv_key_encrypted = ? WHERE id = ?", 
                      (key_id, priv_key_encrypted, user_id))
        conn.commit()
    finally:
        conn.close()

def save_user_robinhood_credentials(
    user_id: int,
    username_enc: Optional[str] = None,
    password_enc: Optional[str] = None,
    totp_secret_enc: Optional[str] = None,
    api_key_id: Optional[str] = None,
    api_private_key_enc: Optional[str] = None,
    mcp_url: Optional[str] = None,
    mcp_token_enc: Optional[str] = None,
    mcp_refresh_token_enc: Optional[str] = None,
    mcp_client_id: Optional[str] = None,
    auth_mode: Optional[str] = "ROBINHOOD_MCP",
    account_type: Optional[str] = "CASH"
) -> bool:
    """Save encrypted Robinhood credentials / API keys / MCP server token & OAuth refresh token."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE users SET 
                rh_username_enc = COALESCE(?, rh_username_enc),
                rh_password_enc = COALESCE(?, rh_password_enc),
                rh_totp_secret_enc = COALESCE(?, rh_totp_secret_enc),
                rh_api_key_id = COALESCE(?, rh_api_key_id),
                rh_api_private_key_enc = COALESCE(?, rh_api_private_key_enc),
                rh_mcp_url = COALESCE(?, rh_mcp_url, 'https://agent.robinhood.com/mcp/trading'),
                rh_mcp_token_enc = COALESCE(?, rh_mcp_token_enc),
                rh_mcp_refresh_token_enc = COALESCE(?, rh_mcp_refresh_token_enc),
                rh_mcp_client_id = COALESCE(?, rh_mcp_client_id),
                rh_auth_mode = COALESCE(?, rh_auth_mode, 'ROBINHOOD_MCP'),
                rh_account_type = COALESCE(?, rh_account_type, 'CASH')
            WHERE id = ?
            """,
            (
                username_enc,
                password_enc,
                totp_secret_enc,
                api_key_id,
                api_private_key_enc,
                mcp_url,
                mcp_token_enc,
                mcp_refresh_token_enc,
                mcp_client_id,
                auth_mode,
                account_type,
                user_id
            )
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()

def update_user_investments_config(user_id: int, updates: dict) -> bool:
    """Updates Investments Universe configuration settings in users table."""
    allowed_cols = {
        "rh_auth_mode", "rh_account_type", "rh_mcp_url",
        "investments_paper_balance",
        "investments_trade_size_dollars", "investments_paper_trade_size_dollars",
        "investments_asset_classes", "investments_screener_mode", "investments_watchlist", "investments_strategy",
        "investments_min_confidence", "investments_min_rvol",
        "investments_max_daily_trades", "investments_max_open_positions", "investments_max_daily_risk",
        "investments_stock_tp_pct", "investments_stock_sl_pct",
        "investments_option_tp_pct", "investments_option_sl_pct",
        "investments_trailing_stop_enabled", "investments_trailing_stop_pct",
        "investments_eod_auto_flatten", "investments_extended_hours", "investments_allow_fractional",
        "investments_options_delta_target", "investments_options_dte_window",
        "investments_options_max_spread_pct", "investments_options_min_oi", "investments_use_kelly",
        "investments_dividend_autotrade_enabled", "investments_daytrade_autotrade_enabled",
        "investments_daytrade_trade_size_dollars", "investments_daytrade_max_daily_spend",
        "investments_daytrade_max_open_positions",
        *INVESTMENTS_RISK_COLUMNS
    }
    filtered = {k: v for k, v in updates.items() if k in allowed_cols}
    if not filtered:
        return False
    set_clauses = [f"{col} = ?" for col in filtered.keys()]
    values = list(filtered.values()) + [int(user_id)]
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(f"UPDATE users SET {', '.join(set_clauses)} WHERE id = ?", values)
        conn.commit()
        updated = c.rowcount > 0
    finally:
        conn.close()
    if updated:
        try:
            from backend.btc.auto_executor import invalidate_saas_users_cache
            invalidate_saas_users_cache(user_id)
        except Exception:
            pass
    return updated

def get_all_active_users():
    conn = get_db_connection()
    
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE is_active = 1")
        rows = cursor.fetchall()
        return [
            dict(row) for row in rows
            if not str(row['username']).lower().startswith(('reset_test_', 'pytest_', 'test_se_'))
        ]
    finally:
        conn.close()

def get_all_users():
    conn = get_db_connection()
    
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users ORDER BY id ASC")
        rows = cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()

def update_user_pure_ai_mode(user_id: int, enabled: bool):
    conn = get_db_connection()
    try:
        conn.execute("UPDATE users SET pure_ai_mode = ? WHERE id = ?", (1 if enabled else 0, int(user_id)))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception:
        pass

def update_user_execute_opposite(user_id: int, enabled: bool):
    conn = get_db_connection()
    try:
        conn.execute("UPDATE users SET execute_opposite = ? WHERE id = ?", (1 if enabled else 0, int(user_id)))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception:
        pass

def update_user_eit_enabled_assets(user_id: int, eit_assets: str) -> None:
    """Save user's per-asset EIT configuration string (e.g. 'BTC,ETH')."""
    conn = get_db_connection()
    try:
        conn.execute("UPDATE users SET eit_enabled_assets = ? WHERE id = ?", (str(eit_assets or '').strip(), int(user_id)))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception:
        pass


def update_user_gemini_every_interval(user_id: int, enabled: bool) -> None:
    """Save user's Every-Interval Gemini High Reasoning Force Mode toggle."""
    conn = get_db_connection()
    try:
        conn.execute("UPDATE users SET gemini_every_interval_enabled = ? WHERE id = ?", (1 if enabled else 0, int(user_id)))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception:
        pass


def update_user_eit_pullback_sniper(user_id: int, enabled: bool = None, max_wait_minutes: int = None):
    """Save user's EIT Pullback Sniper settings."""
    sets, vals = [], []
    if enabled is not None:
        sets.append("eit_pullback_sniper_enabled = ?")
        vals.append(1 if enabled else 0)
    if max_wait_minutes is not None:
        clamped_wait = 0 if int(max_wait_minutes) <= 0 else max(3, min(7, int(max_wait_minutes)))
        sets.append("eit_sniper_max_wait_minutes = ?")
        vals.append(clamped_wait)
    if not sets:
        return
    vals.append(int(user_id))
    conn = get_db_connection()
    try:
        conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", tuple(vals))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception:
        pass

def update_user_edge_gate(user_id: int, enabled=None, min_edge_cents=None) -> None:
    """Save a user's edge-guard settings. None leaves a value unchanged."""
    from backend.btc.fees import MIN_EDGE_CENTS_LIMIT
    sets, vals = [], []
    if enabled is not None:
        sets.append("edge_gate_enabled = ?"); vals.append(1 if enabled else 0)
    if min_edge_cents is not None:
        sets.append("min_edge_cents = ?"); vals.append(round(min(max(float(min_edge_cents), 0.0), MIN_EDGE_CENTS_LIMIT), 1))
    if not sets:
        return
    conn = get_db_connection()
    conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", vals + [int(user_id)])
    conn.commit()


def update_user_atr_risk(user_id: int, enabled) -> None:
    """Save a user's Dynamic ATR Risk Management toggle. None leaves it unchanged."""
    if enabled is None:
        return
    conn = get_db_connection()
    conn.execute("UPDATE users SET atr_risk_enabled = ? WHERE id = ?", (1 if enabled else 0, int(user_id)))
    conn.commit()


CRYPTO_COMPOUNDING_SKIM_PCT = 0.25  # 25% profit skim / 75% rollover (LIVE & PAPER)


def update_user_compounding_size(user_id: int, mode: str, new_size: float) -> None:
    """Persist updated compounded stake for LIVE or PAPER mode and invalidate broadcaster cache."""
    col = "compounding_current_size_live" if str(mode or "PAPER").upper() == "LIVE" else "compounding_current_size_paper"
    conn = get_db_connection()
    try:
        conn.execute(f"UPDATE users SET {col} = ? WHERE id = ?", (round(max(0.0, float(new_size)), 2), int(user_id)))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(int(user_id))
    except Exception:
        pass


def apply_crypto_compounding_result(
    user: dict,
    mode: str,
    ticker: str,
    pnl: float,
    asset: str = "",
) -> Optional[dict]:
    """Update crypto compounding stake on a closed BTC/ETH trade with a 25% profit skim (75% rollover) and reset on loss."""
    if not user or not bool(user.get("compounding_enabled", 0)):
        return None
    tkr_u = str(ticker or "").upper()
    ast_u = str(asset or ("ETH" if "ETH" in tkr_u else ("BTC" if "BTC" in tkr_u else ""))).upper()
    if ast_u not in ("BTC", "ETH"):
        return None
    mode_u = str(mode or "PAPER").upper()
    is_live = (mode_u == "LIVE")
    base_sz = max(0.50, float(user.get("trade_size_dollars" if is_live else "paper_trade_size_dollars", 2.0) or 2.0))
    raw_cap = float(user.get("compounding_max_dollars", 250.0) or 250.0)
    cap_sz = max(base_sz, raw_cap) if is_live else max(base_sz * 2.0, raw_cap)
    col = "compounding_current_size_live" if is_live else "compounding_current_size_paper"
    cur_sz = max(base_sz, float(user.get(col) or 0.0))
    pnl_f = float(pnl or 0.0)
    skim_dollars = 0.0
    rollover_dollars = 0.0
    if pnl_f > 0:
        roll_mult = 1.0 - CRYPTO_COMPOUNDING_SKIM_PCT  # 0.75 rollover / 0.25 profit skim
        skim_dollars = round(pnl_f * CRYPTO_COMPOUNDING_SKIM_PCT, 2)
        rollover_dollars = round(pnl_f * roll_mult, 2)
        next_sz = round(min(cap_sz, cur_sz + (pnl_f * roll_mult)), 2)
    elif pnl_f < 0:
        next_sz = round(base_sz, 2)
    else:
        next_sz = round(cur_sz, 2)
    update_user_compounding_size(int(user["id"]), mode_u, next_sz)
    user[col] = next_sz
    return {
        "asset": ast_u,
        "mode": mode_u,
        "prev_size": round(cur_sz, 2),
        "next_size": next_sz,
        "skim_dollars": skim_dollars,
        "skim_pct": int(round(CRYPTO_COMPOUNDING_SKIM_PCT * 100)),
        "rollover_dollars": rollover_dollars,
    }


def update_user_compounding_config(
    user_id: int,
    enabled: Optional[bool] = None,
    max_dollars: Optional[float] = None,
    reset_live_size: Optional[float] = None,
    reset_paper_size: Optional[float] = None,
) -> None:
    """Update user compounding toggle, cap, and optional LIVE/PAPER stake resets."""
    sets, vals = [], []
    if enabled is not None:
        sets.append("compounding_enabled = ?")
        vals.append(1 if enabled else 0)
    if max_dollars is not None:
        sets.append("compounding_max_dollars = ?")
        vals.append(round(max(1.0, min(500.0, float(max_dollars))), 2))
    if reset_live_size is not None:
        sets.append("compounding_current_size_live = ?")
        vals.append(round(max(0.50, float(reset_live_size)), 2))
    if reset_paper_size is not None:
        sets.append("compounding_current_size_paper = ?")
        vals.append(round(max(0.50, float(reset_paper_size)), 2))
    if not sets:
        return
    vals.append(int(user_id))
    conn = get_db_connection()
    try:
        conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", tuple(vals))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(int(user_id))
    except Exception:
        pass


def admin_update_user(user_id: int, updates: dict) -> bool:
    """Update user fields directly from admin control panel."""
    allowed_cols = {
        "is_active", "must_reset_password", "role", "trading_mode", "crypto_trading_mode", "sports_trading_mode", "investments_trading_mode", "paper_balance", "ai_enabled",
        "crypto_ai_enabled", "sports_ai_enabled", "investments_ai_enabled",
        "trade_size_dollars", "paper_trade_size_dollars", "compounding_enabled", "compounding_current_size_live", "compounding_current_size_paper", "compounding_max_dollars", "stop_loss_pct", "stop_loss_enabled", "take_profit_pct", "take_profit_enabled",
        "trading_style", "signal_source", "auto_force_trade", "one_click_trade",
        "trailing_stop_enabled", "trailing_stop_activation_pct", "trailing_stop_distance_pct",
        "second_entry_enabled", "second_entry_max_ask", "reentry_after_stop_loss", "ignore_pass_technical",
        "one_shot_ai", "max_daily_trades", "max_daily_risk",
        "model_choice", "train_window", "regularization_c", "class_weight",
        "xgb_estimators", "xgb_max_depth", "xgb_learning_rate",
        "notify_trade_results", "notify_market_trends",
        "edge_gate_enabled", "min_edge_cents", "use_kelly_criterion", "atr_risk_enabled",
        "spike_dip_strategy_enabled", "pre_settlement_guard_enabled", "pre_settlement_seconds",
        "gemini_every_interval_enabled",
        "pure_ai_mode", "execute_opposite", "ai_dynamic_exits_enabled", "eit_pullback_sniper_enabled", "eit_sniper_max_wait_minutes",
        "target_asset", "trading_universe",
        "min_sports_confidence", "min_sports_edge", "sports_max_wager", "sports_include_live",
        "sports_trade_size_dollars", "sports_active_leagues", "sports_min_price", "sports_max_price",
        "sports_max_daily_trades", "sports_max_open_trades", "sports_max_daily_risk",
        "sports_tp_enabled", "sports_tp_pct", "sports_use_kelly", "sports_market_types",
        "sports_active_props", "sports_sport_config", "sports_strategy", "sports_max_parlay_legs",
        "rh_auth_mode", "rh_account_type", "rh_mcp_url", "investments_paper_balance",
        "investments_trade_size_dollars", "investments_paper_trade_size_dollars",
        "investments_asset_classes", "investments_screener_mode", "investments_watchlist", "investments_strategy",
        "investments_min_confidence", "investments_min_rvol",
        "investments_max_daily_trades", "investments_max_open_positions", "investments_max_daily_risk",
        "investments_stock_tp_pct", "investments_stock_sl_pct",
        "investments_option_tp_pct", "investments_option_sl_pct",
        "investments_trailing_stop_enabled", "investments_trailing_stop_pct",
        "investments_eod_auto_flatten", "investments_extended_hours", "investments_allow_fractional",
        "investments_options_delta_target", "investments_options_dte_window",
        "investments_options_max_spread_pct", "investments_options_min_oi", "investments_use_kelly",
        "investments_dividend_autotrade_enabled", "investments_daytrade_autotrade_enabled",
        "investments_daytrade_trade_size_dollars", "investments_daytrade_max_daily_spend",
        "investments_daytrade_max_open_positions",
        *INVESTMENTS_RISK_COLUMNS
    }
    filtered = {k: v for k, v in updates.items() if k in allowed_cols}
    if not filtered:
        return False
    set_clauses = [f"{col} = ?" for col in filtered.keys()]
    values = list(filtered.values()) + [user_id]
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(f"UPDATE users SET {', '.join(set_clauses)} WHERE id = ?", values)
        conn.commit()
    finally:
        conn.close()
    if c.rowcount > 0:
        try:
            from backend.btc.auto_executor import invalidate_saas_users_cache
            invalidate_saas_users_cache(user_id)
        except Exception as e:
            logger.warning(f"Failed to invalidate cache: {e}")
    return c.rowcount > 0

def _is_preserved_investments_trade(trade_dict: dict) -> bool:
    """Never wipe long-term Dividend / Portfolio Builder / Investments holdings when resetting Kalshi/Crypto paper balance."""
    asset_val = str(trade_dict.get("asset") or "").upper()
    t_id_val = str(trade_dict.get("id") or "").upper()
    t_style_val = str(trade_dict.get("trading_style") or "").upper()
    meta_val = trade_dict.get("metadata")
    if isinstance(meta_val, str):
        try:
            meta_val = json.loads(meta_val)
        except Exception:
            meta_val = {}
    if not isinstance(meta_val, dict):
        meta_val = {}
    if asset_val in ("INVESTMENTS", "STOCK", "ETF") or str(meta_val.get("universe") or "").upper() == "INVESTMENTS":
        return True
    if t_id_val.startswith("RH-") or t_id_val.startswith("INV-"):
        return True
    if t_style_val in ("PORTFOLIO_BUILDER", "DIVIDEND_LONGTERM", "AUTO_DEPOSIT_REBALANCE", "SYNC", "ROBINHOOD_SYNC"):
        return True
    if meta_val.get("portfolio_builder") or meta_val.get("long_term_hold") or str(meta_val.get("sub_desk") or "").upper() == "DIVIDEND":
        return True
    return False


def reset_user_paper_balance_and_pnl(user_id: int, balance: float = 500.0, archive_all: bool = False) -> bool:
    """
    Resets a user's paper trading balance to `balance` (default 500.0)
    AND resets their paper trading PnL by archiving trades.
    Preserves INVESTMENTS / long-term Dividend Portfolio Builder positions so Kalshi/Crypto balance resets never wipe stock holdings.
    """
    conn = get_db_connection()
    updated = False
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET paper_balance = ? WHERE id = ?", (float(balance), user_id))
        updated = c.rowcount > 0
        # Preserve INVESTMENTS / long-term Dividend Portfolio Builder paper trades in SQLite
        rows = c.execute("SELECT * FROM trades WHERE user_id = ? AND mode = 'PAPER'", (user_id,)).fetchall()
        preserved_ids = [str(dict(r).get("id")) for r in rows if _is_preserved_investments_trade(dict(r))]
        if preserved_ids:
            placeholders = ",".join("?" for _ in preserved_ids)
            c.execute(
                f"DELETE FROM trades WHERE user_id = ? AND mode = 'PAPER' AND id NOT IN ({placeholders})",
                (user_id, *preserved_ids),
            )
        else:
            c.execute("DELETE FROM trades WHERE user_id = ? AND mode = 'PAPER'", (user_id,))
        conn.commit()
    finally:
        conn.close()

    if not updated:
        return False

    # Reset paper trades & PnL in user directory (preserving INVESTMENTS / Dividend holdings)
    user_dir = os.path.join(DATA_DIR, "users", str(user_id))
    hist_path = os.path.join(user_dir, "trades_history.json")
    archive_path = os.path.join(user_dir, "trades_history_archive.json")

    with get_user_lock(user_id):
        if os.path.exists(hist_path):
            try:
                with open(hist_path, "r", encoding="utf-8") as f:
                    trades = json.load(f)
                if not isinstance(trades, list):
                    trades = []
            except (json.JSONDecodeError, FileNotFoundError, OSError) as e:
                logger.warning(f"Failed to read trades history: {e}")
                trades = []

            trades_to_archive = [
                t for t in trades
                if t.get("mode", "PAPER") == "PAPER" and not _is_preserved_investments_trade(t)
            ]
            trades_to_keep = [
                t for t in trades
                if t.get("mode") == "LIVE" or _is_preserved_investments_trade(t)
            ]

            if trades_to_archive:
                os.makedirs(user_dir, exist_ok=True)
                existing_archive = []
                if os.path.exists(archive_path):
                    try:
                        with open(archive_path, "r", encoding="utf-8") as f:
                            existing_archive = json.load(f)
                        if not isinstance(existing_archive, list):
                            existing_archive = []
                    except (json.JSONDecodeError, FileNotFoundError, OSError) as e:
                        logger.warning(f"Failed to read existing archive: {e}")
                        existing_archive = []

                reset_ts = time.time()
                for pt in trades_to_archive:
                    pt["archived_at_reset"] = reset_ts

                existing_archive.extend(trades_to_archive)
                from backend.btc.io_utils import atomic_json_write
                atomic_json_write(archive_path, existing_archive)

                # Write back remaining trades
                atomic_json_write(hist_path, trades_to_keep)
            else:
                from backend.btc.io_utils import atomic_json_write
                atomic_json_write(hist_path, trades_to_keep)

    # Sync guest balance cache if present
    guest_bal_path = os.path.join(DATA_DIR, "guests", str(user_id), "paper_balance.json")
    if os.path.exists(os.path.dirname(guest_bal_path)):
        try:
            from backend.btc.io_utils import atomic_json_write
            atomic_json_write(guest_bal_path, {"balance": float(balance)})
        except (FileNotFoundError, OSError) as e:
            logger.warning(f"Failed to sync guest balance cache: {e}")

    # Evict in-memory guest executor so it reloads clean history & balance
    try:
        from backend.core.registry import _evict_guest_executor
        _evict_guest_executor(str(user_id))
    except Exception as e:
        logger.warning(f"Failed to evict guest executor: {e}")

    return True

def reset_all_users_paper_balance_and_pnl(balance: float = 500.0, archive_all: bool = True) -> dict:
    """
    Resets paper balance to `balance` (default 500.0) and resets Net PnL to $0.00
    for all registered users. Safely archives historical trades into trades_history_archive.json.
    """
    users = get_all_users()
    results = {}
    for u in users:
        uid = u["id"]
        # Skip transient internal test accounts
        if str(u["username"]).lower().startswith(('reset_test_', 'pytest_', 'test_se_')):
            continue
        results[uid] = reset_user_paper_balance_and_pnl(uid, balance=balance, archive_all=archive_all)
    return results

def admin_reset_paper_balance(user_id: int, balance: float = 500.0) -> bool:
    """Reset a user's paper trading balance and paper PnL."""
    return reset_user_paper_balance_and_pnl(user_id, balance)

def delete_user_by_id(user_id: int) -> bool:
    """Delete a user account, their user directory, and evict in-memory executors."""
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM users WHERE id = ?", (user_id,))
        deleted = c.rowcount > 0
        if deleted:
            # Remove the account's trade records too (otherwise they linger as orphans)
            c.execute("DELETE FROM trades WHERE user_id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()

    if deleted:
        user_dir = os.path.join(DATA_DIR, 'users', str(user_id))
        if os.path.exists(user_dir):
            try:
                shutil.rmtree(user_dir, ignore_errors=True)
            except OSError as e:
                logger.warning(f"Failed to delete user directory: {e}")
        try:
            from backend.core.registry import _evict_guest_executor
            _evict_guest_executor(str(user_id))
        except Exception as e:
            logger.warning(f"Failed to evict guest executor: {e}")

    return deleted

def update_user_config(
    user_id: int, 
    trade_size_dollars: float, 
    paper_trade_size_dollars: float,
    stop_loss_pct: float, 
    stop_loss_enabled: bool = True, 
    one_click_trade: bool = False, 
    auto_force_trade: bool = False, 
    target_asset: str = "BTC",
    trading_style: str = "AUTO", 
    signal_source: str = "RL_DQN", 
    take_profit_pct: float = 50.0,
    take_profit_enabled: bool = True, 
    max_daily_trades: int = 10, 
    max_daily_risk: float = 50.0, 
    trailing_stop_enabled: bool = False, 
    trailing_stop_activation_pct: float = 35.0, 
    trailing_stop_distance_pct: float = 6.0, 
    second_entry_enabled: bool = False,
    second_entry_max_ask: float = 0.62,
    reentry_after_stop_loss: bool = False,
    model_choice: str = "RL_DQN", 
    train_window: int = 4000, 
    regularization_c: float = 0.5, 
    class_weight: str = "balanced", 
    xgb_estimators: int = 300, 
    xgb_max_depth: int = 5, 
    xgb_learning_rate: float = 0.1, 
    ignore_pass_technical: bool = False, 
    one_shot_ai: bool = False,
    notify_trade_results: bool = True,
    notify_market_trends: bool = True,
    use_kelly_criterion: bool = False,
    trading_universe: Optional[str] = None,
    min_sports_confidence: float = 70.0,
    min_sports_edge: float = 3.0,
    sports_max_wager: Optional[float] = None,
    sports_include_live: bool = False,
    sports_trade_size_dollars: Optional[float] = None,
    sports_active_leagues: Optional[str] = None,
    sports_min_price: Optional[float] = None,
    sports_max_price: Optional[float] = None,
    sports_max_daily_trades: Optional[int] = None,
    sports_max_open_trades: Optional[int] = None,
    sports_max_daily_risk: Optional[float] = None,
    sports_tp_enabled: Optional[bool] = None,
    sports_tp_pct: Optional[float] = None,
    sports_use_kelly: Optional[bool] = None,
    sports_market_types: Optional[str] = None,
    sports_active_props: Optional[str] = None,
    sports_sport_config: Optional[str] = None,
    sports_strategy: Optional[str] = None,
    sports_max_parlay_legs: Optional[int] = None
):
    if sports_trade_size_dollars is not None:
        sports_trade_size_dollars = float(sports_trade_size_dollars)
        if sports_max_wager is None:
            sports_max_wager = sports_trade_size_dollars
    elif sports_max_wager is not None:
        sports_max_wager = float(sports_max_wager)
        sports_trade_size_dollars = sports_max_wager
    else:
        sports_trade_size_dollars = None
        sports_max_wager = None

    if trading_universe is not None:
        trading_universe = _normalize_trading_universe(trading_universe)
    else:
        trading_universe = None

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute('''
            UPDATE users 
            SET trade_size_dollars = ?, paper_trade_size_dollars = ?, stop_loss_pct = ?, stop_loss_enabled = ?, one_click_trade = ?, auto_force_trade = ?, 
                target_asset = ?, trading_style = ?, signal_source = ?, take_profit_pct = ?, max_daily_trades = ?, take_profit_enabled = ?, 
                max_daily_risk = ?, trailing_stop_enabled = ?, trailing_stop_activation_pct = ?, 
                trailing_stop_distance_pct = ?, second_entry_enabled = ?, second_entry_max_ask = ?, reentry_after_stop_loss = ?,
                model_choice = ?, train_window = ?, regularization_c = ?, class_weight = ?, 
                xgb_estimators = ?, xgb_max_depth = ?, xgb_learning_rate = ?, 
                ignore_pass_technical = ?, one_shot_ai = ?, notify_trade_results = ?, notify_market_trends = ?,
                use_kelly_criterion = ?, trading_universe = COALESCE(?, trading_universe, 'CRYPTO'),
                min_sports_confidence = ?, min_sports_edge = ?, sports_max_wager = COALESCE(?, sports_max_wager, 10.0), sports_trade_size_dollars = COALESCE(?, sports_trade_size_dollars, sports_max_wager), sports_include_live = ?,
                sports_active_leagues = COALESCE(?, sports_active_leagues, 'NFL,MLB,NPB/KBO,SOC,UFC,TEN,NHL'),
                sports_min_price = COALESCE(?, sports_min_price, 0.20),
                sports_max_price = COALESCE(?, sports_max_price, 0.80),
                sports_max_daily_trades = COALESCE(?, sports_max_daily_trades, 10),
                sports_max_open_trades = COALESCE(?, sports_max_open_trades, 5),
                sports_max_daily_risk = COALESCE(?, sports_max_daily_risk, 100.0),
                sports_tp_enabled = COALESCE(?, sports_tp_enabled, 0),
                sports_tp_pct = COALESCE(?, sports_tp_pct, 35.0),
                sports_use_kelly = COALESCE(?, sports_use_kelly, 0),
                sports_market_types = COALESCE(?, sports_market_types, 'GAME,SPREAD,TOTAL,PROP'),
                sports_active_props = COALESCE(?, sports_active_props, 'ANYTIME_TD,PASSING_YDS,RUSHING_YDS,RECEIVING_YDS,HOME_RUNS,STRIKEOUTS,HITS_RUNS_RBIS,TOTAL_BASES,OTHER'),
                sports_sport_config = COALESCE(?, sports_sport_config),
                sports_strategy = COALESCE(?, sports_strategy, 'STANDARD'),
                sports_max_parlay_legs = COALESCE(?, sports_max_parlay_legs, 2)
            WHERE id = ?
        ''', (
            trade_size_dollars, paper_trade_size_dollars, stop_loss_pct, 1 if stop_loss_enabled else 0, 1 if one_click_trade else 0, 1 if auto_force_trade else 0, 
            target_asset, trading_style, signal_source, take_profit_pct, max_daily_trades, 1 if take_profit_enabled else 0, max_daily_risk, 
            1 if trailing_stop_enabled else 0, trailing_stop_activation_pct, trailing_stop_distance_pct, 
            1 if second_entry_enabled else 0, second_entry_max_ask, 1 if reentry_after_stop_loss else 0,
            model_choice, train_window, regularization_c, class_weight, 
            xgb_estimators, xgb_max_depth, xgb_learning_rate, 
            1 if ignore_pass_technical else 0, 1 if one_shot_ai else 0,  1 if notify_trade_results else 0, 1 if notify_market_trends else 0,
            1 if use_kelly_criterion else 0, trading_universe,
            min_sports_confidence, min_sports_edge, sports_max_wager, sports_trade_size_dollars, 1 if sports_include_live else 0,
            sports_active_leagues,
            sports_min_price,
            sports_max_price,
            sports_max_daily_trades,
            sports_max_open_trades,
            sports_max_daily_risk,
            (1 if sports_tp_enabled else 0) if sports_tp_enabled is not None else None,
            sports_tp_pct,
            (1 if sports_use_kelly else 0) if sports_use_kelly is not None else None,
            sports_market_types,
            sports_active_props,
            sports_sport_config,
            sports_strategy,
            sports_max_parlay_legs,
            user_id
        ))
        conn.commit()
    finally:
        conn.close()
    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(user_id)
    except Exception as e:
        logger.warning(f"Failed to invalidate cache: {e}")


def copy_user_settings(source_user_id: int, target_user_id: int) -> dict:
    """
    Copies all trading strategy, AI model, and execution risk settings from
    source_user_id to target_user_id, STRICTLY PRESERVING target user's trade size
    (trade_size_dollars and trade_size_pct remain untouched).
    """
    if int(source_user_id) == int(target_user_id):
        raise ValueError("Cannot copy settings from your own account.")

    source_user = get_user_by_id(source_user_id)
    if not source_user:
        raise ValueError(f"Source trader #{source_user_id} not found.")

    target_user = get_user_by_id(target_user_id)
    if not target_user:
        raise ValueError(f"Target trader #{target_user_id} not found.")

    # Strategy, indicators, risk limits, and AI model hyperparameters to copy
    # NOTE: trade_size_dollars, paper_trade_size_dollars, trade_size_pct, sports_trade_size_dollars, and sports_max_wager
    # are STRICTLY EXCLUDED to preserve caller's capital allocation.
    copy_fields = {
        "stop_loss_pct": float(source_user.get("stop_loss_pct", 50.0)),
        "stop_loss_enabled": int(bool(source_user.get("stop_loss_enabled", 1))),
        "take_profit_pct": float(source_user.get("take_profit_pct", 50.0)),
        "take_profit_enabled": int(bool(source_user.get("take_profit_enabled", 1))),
        "one_click_trade": int(bool(source_user.get("one_click_trade", 0))),
        "auto_force_trade": int(bool(source_user.get("auto_force_trade", 0))),
        "target_asset": str(source_user.get("target_asset", "BTC") or "BTC"),
        "trading_style": str(source_user.get("trading_style", "AUTO") or "AUTO"),
        "signal_source": str(source_user.get("signal_source", "RL_DQN") or "RL_DQN"),
        "max_daily_trades": int(source_user.get("max_daily_trades", 10)),
        "max_daily_risk": float(source_user.get("max_daily_risk", 50.0)),
        "trailing_stop_enabled": int(bool(source_user.get("trailing_stop_enabled", 0))),
        "trailing_stop_activation_pct": float(source_user.get("trailing_stop_activation_pct", 35.0)),
        "trailing_stop_distance_pct": float(source_user.get("trailing_stop_distance_pct", 6.0)),
        "second_entry_enabled": int(bool(source_user.get("second_entry_enabled", 0))),
        "second_entry_max_ask": float(source_user.get("second_entry_max_ask", 0.62)),
        "reentry_after_stop_loss": int(bool(source_user.get("reentry_after_stop_loss", 0))),
        "model_choice": str(source_user.get("model_choice", "RL_DQN") or "RL_DQN"),
        "train_window": int(source_user.get("train_window", 4000)),
        "regularization_c": float(source_user.get("regularization_c", 0.5)),
        "class_weight": str(source_user.get("class_weight", "balanced") or "balanced"),
        "xgb_estimators": int(source_user.get("xgb_estimators", 300)),
        "xgb_max_depth": int(source_user.get("xgb_max_depth", 5)),
        "xgb_learning_rate": float(source_user.get("xgb_learning_rate", 0.1)),
        "ignore_pass_technical": int(bool(source_user.get("ignore_pass_technical", 0))),
        "one_shot_ai": int(bool(source_user.get("one_shot_ai", 0))),
        "edge_gate_enabled": int(bool(source_user.get("edge_gate_enabled", 1))),
        "min_edge_cents": float(source_user.get("min_edge_cents", 0.0) or 0.0),
        "use_kelly_criterion": int(bool(source_user.get("use_kelly_criterion", 0))),
        "atr_risk_enabled": int(bool(source_user.get("atr_risk_enabled", 0))),
        "min_sports_confidence": float(source_user.get("min_sports_confidence", 70.0)),
        "min_sports_edge": float(source_user.get("min_sports_edge", 3.0)),
        "sports_include_live": int(bool(source_user.get("sports_include_live", 0))),
        "sports_active_leagues": str(source_user.get("sports_active_leagues") or "NFL,MLB,NPB/KBO,SOC,UFC,TEN,NHL"),
        "sports_min_price": float(source_user.get("sports_min_price") if source_user.get("sports_min_price") is not None else 0.20),
        "sports_max_price": float(source_user.get("sports_max_price") if source_user.get("sports_max_price") is not None else 0.80),
        "sports_max_daily_trades": int(source_user.get("sports_max_daily_trades") if source_user.get("sports_max_daily_trades") is not None else 10),
        "sports_max_open_trades": int(source_user.get("sports_max_open_trades") if source_user.get("sports_max_open_trades") is not None else 5),
        "sports_max_daily_risk": float(source_user.get("sports_max_daily_risk") if source_user.get("sports_max_daily_risk") is not None else 100.0),
        "sports_tp_enabled": int(bool(source_user.get("sports_tp_enabled", 0))),
        "sports_tp_pct": float(source_user.get("sports_tp_pct") if source_user.get("sports_tp_pct") is not None else 35.0),
        "sports_use_kelly": int(bool(source_user.get("sports_use_kelly", 0))),
        "sports_market_types": str(source_user.get("sports_market_types") or "GAME,SPREAD,TOTAL,PROP"),
        "sports_active_props": str(source_user.get("sports_active_props") or "ANYTIME_TD,PASSING_YDS,RUSHING_YDS,RECEIVING_YDS,HOME_RUNS,STRIKEOUTS,HITS_RUNS_RBIS,TOTAL_BASES,OTHER"),
        "sports_sport_config": source_user.get("sports_sport_config"),
        "sports_strategy": str(source_user.get("sports_strategy") or "STANDARD"),
        "sports_max_parlay_legs": int(source_user.get("sports_max_parlay_legs") if source_user.get("sports_max_parlay_legs") is not None else 2),
        "investments_asset_classes": str(source_user.get("investments_asset_classes") or "STOCKS,ETFS,OPTIONS"),
        "investments_watchlist": str(source_user.get("investments_watchlist") or "SPY,QQQ,NVDA,TSLA,AAPL,META,AMD,AMZN,MSFT,IWM"),
        "investments_strategy": str(source_user.get("investments_strategy") or "ALL"),
        "investments_min_confidence": float(source_user.get("investments_min_confidence") if source_user.get("investments_min_confidence") is not None else 72.0),
        "investments_min_rvol": float(source_user.get("investments_min_rvol") if source_user.get("investments_min_rvol") is not None else 1.3),
        "investments_max_daily_trades": int(source_user.get("investments_max_daily_trades") if source_user.get("investments_max_daily_trades") is not None else 50),
        "investments_max_open_positions": int(source_user.get("investments_max_open_positions") if source_user.get("investments_max_open_positions") is not None else 5),
        "investments_max_daily_risk": float(source_user.get("investments_max_daily_risk") if source_user.get("investments_max_daily_risk") is not None else 500.0),
        "investments_stock_tp_pct": float(source_user.get("investments_stock_tp_pct") if source_user.get("investments_stock_tp_pct") is not None else 2.5),
        "investments_stock_sl_pct": float(source_user.get("investments_stock_sl_pct") if source_user.get("investments_stock_sl_pct") is not None else 1.0),
        "investments_option_tp_pct": float(source_user.get("investments_option_tp_pct") if source_user.get("investments_option_tp_pct") is not None else 35.0),
        "investments_option_sl_pct": float(source_user.get("investments_option_sl_pct") if source_user.get("investments_option_sl_pct") is not None else 20.0),
        "investments_trailing_stop_enabled": int(bool(source_user.get("investments_trailing_stop_enabled", 1))),
        "investments_trailing_stop_pct": float(source_user.get("investments_trailing_stop_pct") if source_user.get("investments_trailing_stop_pct") is not None else 0.8),
        "investments_eod_auto_flatten": int(bool(source_user.get("investments_eod_auto_flatten", 1))),
        "investments_extended_hours": int(bool(source_user.get("investments_extended_hours", 0))),
        "investments_allow_fractional": int(bool(source_user.get("investments_allow_fractional", 1))),
        "investments_options_delta_target": float(source_user.get("investments_options_delta_target") if source_user.get("investments_options_delta_target") is not None else 0.45),
        "investments_options_dte_window": str(source_user.get("investments_options_dte_window") or "0DTE_WEEKLY"),
        "investments_options_max_spread_pct": float(source_user.get("investments_options_max_spread_pct") if source_user.get("investments_options_max_spread_pct") is not None else 8.0),
        "investments_options_min_oi": int(source_user.get("investments_options_min_oi") if source_user.get("investments_options_min_oi") is not None else 250),
        "investments_use_kelly": int(bool(source_user.get("investments_use_kelly", 0))),
    }

    set_clauses = [f"{col} = ?" for col in copy_fields.keys()]
    values = list(copy_fields.values()) + [int(target_user_id)]

    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(f"UPDATE users SET {', '.join(set_clauses)} WHERE id = ?", values)
        conn.commit()
    finally:
        conn.close()

    try:
        from backend.btc.auto_executor import invalidate_saas_users_cache
        invalidate_saas_users_cache(int(target_user_id))
    except Exception as e:
        logger.warning(f"Failed to invalidate SaaS users cache: {e}")

    # Evict executor cache so new settings load cleanly into memory
    try:
        from backend.core.registry import _evict_guest_executor
        _evict_guest_executor(str(target_user_id))
    except Exception as e:
        logger.warning(f"Failed to evict guest executor: {e}")

    # Update in-memory executor if active
    try:
        from backend.core.registry import get_auto_executor
        ex = get_auto_executor("BTC", guest_id=int(target_user_id))
        new_settings = ex.ai_settings.copy() if hasattr(ex, 'ai_settings') else {}
        for k, v in copy_fields.items():
            new_settings[k] = v
        ex.set_ai_settings(new_settings)
        ex.set_risk_limits(
            max_daily_risk=copy_fields["max_daily_risk"],
            max_daily_trades=copy_fields["max_daily_trades"]
        )
    except Exception as e:
        logger.warning(f"Failed to update in-memory executor: {e}")

    return {
        "source_user_id": int(source_user_id),
        "source_username": source_user.get("username"),
        "target_user_id": int(target_user_id),
        "target_username": target_user.get("username"),
        "copied_settings": copy_fields,
        "preserved_trade_size_dollars": target_user.get("trade_size_dollars", 2.0),
        "preserved_sports_trade_size_dollars": target_user.get("sports_trade_size_dollars") or target_user.get("sports_max_wager", 10.0)
    }


def enrich_trade_metadata(trade: dict, default_style: str = "AUTO", default_source: str = "RL_DQN", default_model: str = "RL_DQN") -> dict:
    """Enriches a raw trade record with resolved trading_style, signal_source,
    model_choice, and tactical booleans (is_manual, is_profit_reentry, is_reversal).
    Mutates and returns the trade dict for convenience.
    """
    if not isinstance(trade, dict):
        return trade

    reason = str(trade.get("reason", "") or "").upper()

    is_manual = is_manual_entry(trade)
    trade["is_manual"] = is_manual
    if not is_manual:
        # older bot trades were sometimes saved with style/source "MANUAL"
        if str(trade.get("trading_style") or "").upper() == "MANUAL":
            trade["trading_style"] = bot_style_from_reason(reason)
        if str(trade.get("signal_source") or "").upper() == "MANUAL":
            trade["signal_source"] = None

    # 1. Trading Style
    style = trade.get("trading_style")
    if not style:
        if is_manual:
            style = "MANUAL"
        elif "MOMENTUM" in reason:
            style = "MOMENTUM_SURFER"
        elif "SNIPER" in reason:
            style = "SNIPER"
        elif "AMBUSH" in reason:
            style = "AMBUSH"
        elif "CHOP" in reason:
            style = "CHOP"
        elif "THIRD_ENTRY" in reason or trade.get("is_third_entry") or trade.get("reentry_index") == 3:
            style = "THIRD_ENTRY"
        elif "SECOND_ENTRY" in reason or trade.get("is_second_entry") or trade.get("reentry_index") == 2:
            style = "SECOND_ENTRY"
        elif "AUTO_FORCE" in reason or "FORCE" in reason:
            style = "FORCE"
        else:
            style = default_style or "AUTO"
    trade["trading_style"] = str(style)

    # 2. Signal Source
    source = trade.get("signal_source")
    if not source:
        if is_manual:
            source = "MANUAL"
        elif "TECHNICAL" in reason:
            source = "TECHNICAL_ONLY"
        elif "SWARM" in reason or "ENSEMBLE" in reason:
            source = "SWARM"
        elif "RL_DQN" in reason or "DQN" in reason:
            source = "RL_DQN"
        elif "AI_SIGNAL" in reason or "AI_COPY" in reason:
            source = default_source or "BLEND"
        else:
            source = default_source or "BLEND"
    trade["signal_source"] = str(source)

    # 3. Model Choice
    if not trade.get("model_choice"):
        trade["model_choice"] = default_model or "RL_DQN"

    # 4. Tactical booleans
    trade["is_profit_reentry"] = bool(trade.get("is_profit_reentry") or trade.get("is_second_entry") or trade.get("is_third_entry") or "SECOND_ENTRY" in reason or "THIRD_ENTRY" in reason)
    trade["is_third_entry"] = bool(trade.get("is_third_entry") or trade.get("reentry_index") == 3 or "THIRD_ENTRY" in reason)
    trade["is_reversal"] = bool(trade.get("is_reversal") or trade.get("is_reverse") or "REVERSAL" in reason)

    # 5. AI Edge & Conviction Probability
    if trade.get("probability_percent") is None:
        snap = trade.get("market_snapshot")
        if isinstance(snap, str):   # stored as a JSON string by the trade engine
            try:
                snap = json.loads(snap)
            except (TypeError, ValueError):
                snap = None
        snap = snap if isinstance(snap, dict) else {}
        if trade.get("confidence") is not None:
            trade["probability_percent"] = float(trade["confidence"])
        elif trade.get("predicted_probability") is not None:
            trade["probability_percent"] = round(float(trade["predicted_probability"]) * 100.0, 1)
        elif trade.get("ml_prob") is not None:
            mp = float(trade["ml_prob"])
            trade["probability_percent"] = round(max(mp, 1.0 - mp) * 100.0, 1)
        elif snap.get("probability_percent") is not None:
            trade["probability_percent"] = float(snap["probability_percent"])
        elif snap.get("confidence") is not None:
            trade["probability_percent"] = float(snap["confidence"])

    return trade

_REVOKED_TOKENS_LOCK = threading.Lock()
_REVOKED_TOKENS_CACHE: set = set()
_REVOKED_TOKENS_SYNC_TS: float = 0.0
_REVOKED_TOKENS_DB_PATH: Optional[str] = None
_REVOKED_TOKENS_TTL_SEC = 15.0


def _refresh_revoked_tokens_cache(force: bool = False) -> None:
    global _REVOKED_TOKENS_CACHE, _REVOKED_TOKENS_SYNC_TS, _REVOKED_TOKENS_DB_PATH
    now = time.time()
    if (
        not force
        and _REVOKED_TOKENS_DB_PATH == DB_PATH
        and (now - _REVOKED_TOKENS_SYNC_TS) < _REVOKED_TOKENS_TTL_SEC
    ):
        return
    with _REVOKED_TOKENS_LOCK:
        now2 = time.time()
        if (
            not force
            and _REVOKED_TOKENS_DB_PATH == DB_PATH
            and (now2 - _REVOKED_TOKENS_SYNC_TS) < _REVOKED_TOKENS_TTL_SEC
        ):
            return
        try:
            conn = get_db_connection()
            rows = conn.execute("SELECT token_hash FROM revoked_tokens").fetchall()
            _REVOKED_TOKENS_CACHE = {r[0] for r in rows if r and r[0]}
            _REVOKED_TOKENS_SYNC_TS = now2
            _REVOKED_TOKENS_DB_PATH = DB_PATH
        except Exception as e:
            logger.debug(f"[Auth] Revoked token cache sync notice: {e}")


def revoke_jwt_token(token_hash: str, user_id: int = None) -> bool:
    try:
        conn = get_db_connection()
        conn.execute(
            "INSERT OR REPLACE INTO revoked_tokens (token_hash, user_id, revoked_at) VALUES (?, ?, ?)",
            (token_hash, user_id, time.time())
        )
        conn.commit()
        with _REVOKED_TOKENS_LOCK:
            if token_hash:
                _REVOKED_TOKENS_CACHE.add(token_hash)
        return True
    except Exception as e:
        logger.error(f"[Auth] Failed to record revoked token: {e}")
        return False


def is_jwt_token_revoked(token_hash: str) -> bool:
    """S10 fix: O(1) in-memory revoked-token check (synced from SQLite every 15s + immediately on revoke)."""
    if not token_hash:
        return False
    try:
        _refresh_revoked_tokens_cache(force=False)
        with _REVOKED_TOKENS_LOCK:
            return token_hash in _REVOKED_TOKENS_CACHE
    except Exception as e:
        logger.error(f"[Auth] Error checking token revocation: {e}")
        return False

def update_user_password(user_id: int, new_password_hash: str) -> bool:
    """Update a user's password hash and clear the must_reset_password flag."""
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET password_hash = ?, must_reset_password = 0 WHERE id = ?", (new_password_hash, int(user_id)))
        conn.commit()
        return c.rowcount > 0
    finally:
        conn.close()
