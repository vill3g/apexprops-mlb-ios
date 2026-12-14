"""
Daily loss cap for automated sports trading (audit Dec 14 2026).

Ladders, compounders, Double-or-Nothing, daily singles and shadow income had no daily loss
limit. Once today's realized sports P&L (America/New_York calendar day, counted when each
trade settles) reaches -cap, automated sports entries stop until midnight ET. Positions
already open are not touched, and manual trades you place from the dashboard are allowed.

Settings live in backend/data/sports_risk_limits.json (created with defaults on first use,
re-read whenever the file changes, so no restart is needed):
    {"enabled": true, "daily_loss_cap_live": 20.0, "daily_loss_cap_paper": 0.0}
A cap of 0 turns that mode's limit off.
"""
import json
import logging
import os
import re
import sqlite3
from datetime import datetime
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DEFAULT_LIMITS = {"enabled": True, "daily_loss_cap_live": 20.0, "daily_loss_cap_paper": 0.0}

_ET = ZoneInfo("America/New_York")
_CRYPTO_15M = re.compile(r"^KX[A-Z]+?15M-")
_cache: Dict[str, Any] = {"mtime": None, "limits": dict(DEFAULT_LIMITS)}
_logged: set = set()


def _limits_path() -> str:
    from backend.database.models import DATA_DIR
    return os.path.join(os.path.abspath(DATA_DIR), "sports_risk_limits.json")


def get_limits() -> Dict[str, Any]:
    path = _limits_path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_LIMITS, f, indent=2)
            mtime = os.path.getmtime(path)
        except OSError:
            return dict(DEFAULT_LIMITS)
    if _cache["mtime"] != mtime:
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            lim = dict(DEFAULT_LIMITS)
            lim["enabled"] = bool(raw.get("enabled", True))
            lim["daily_loss_cap_live"] = max(0.0, float(raw.get("daily_loss_cap_live", DEFAULT_LIMITS["daily_loss_cap_live"])))
            lim["daily_loss_cap_paper"] = max(0.0, float(raw.get("daily_loss_cap_paper", DEFAULT_LIMITS["daily_loss_cap_paper"])))
            _cache.update(mtime=mtime, limits=lim)
            logger.info(f"[SportsRiskGuard] Loaded limits {lim}")
        except Exception as e:
            # A broken edit must not remove the protection: keep the last good limits.
            logger.error(f"[SportsRiskGuard] Could not read {path}: {e}. Keeping {_cache['limits']}")
    return dict(_cache["limits"])


def _to_et(v) -> Optional[datetime]:
    """settled_at / timestamp come as epoch floats, ISO strings or 'YYYY-MM-DD hh:mm:ss AM ET'."""
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return datetime.fromtimestamp(x / 1000.0 if x > 1e11 else x, _ET)
    except (TypeError, ValueError):
        pass
    s = str(v).strip().replace(" ET", "").replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d %I:%M:%S %p", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)
            return d.replace(tzinfo=_ET) if d.tzinfo is None else d.astimezone(_ET)
        except ValueError:
            continue
    return None


def is_sports_ticker(ticker: str) -> bool:
    t = str(ticker or "").upper()
    return t.startswith("KX") and not _CRYPTO_15M.match(t)


def realized_sports_pnl_today(user_id: int, mode: str = "LIVE") -> float:
    """Sum of P&L on sports trades that settled today (ET) for this user and mode."""
    from backend.database.models import DB_PATH
    today = datetime.now(_ET).date()
    total = 0.0
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10.0)
    try:
        rows = conn.execute(
            "SELECT ticker, pnl, settled_at, timestamp FROM trades "
            "WHERE user_id = ? AND UPPER(mode) = ? AND status != 'OPEN' AND ticker LIKE 'KX%'",
            (int(user_id), str(mode or "LIVE").upper()),
        ).fetchall()
    finally:
        conn.close()
    for ticker, pnl, settled_at, ts in rows:
        if not is_sports_ticker(ticker):
            continue
        when = _to_et(settled_at) or _to_et(ts)
        if when is None or when.date() != today:
            continue
        try:
            total += float(pnl or 0.0)
        except (TypeError, ValueError):
            continue
    return round(total, 2)


def daily_loss_block(user_id: int, mode: str = "LIVE") -> Tuple[bool, str]:
    """(blocked, reason). Fails open on errors so a bookkeeping problem never stops exits."""
    try:
        lim = get_limits()
        if not lim.get("enabled", True):
            return False, ""
        m = str(mode or "LIVE").upper()
        cap = float(lim.get("daily_loss_cap_live" if m == "LIVE" else "daily_loss_cap_paper") or 0.0)
        if cap <= 0:
            return False, ""
        pnl = realized_sports_pnl_today(user_id, m)
        if pnl <= -cap:
            reason = (f"Daily sports loss cap reached: {m} sports P&L today is ${pnl:+.2f} "
                      f"(cap -${cap:.2f}). Automated sports entries resume after midnight ET.")
            key = (int(user_id), m, datetime.now(_ET).date())
            if key not in _logged:
                _logged.add(key)
                logger.warning(f"[SportsRiskGuard] user {user_id}: {reason}")
            return True, reason
        return False, ""
    except Exception as e:
        logger.warning(f"[SportsRiskGuard] check failed for user {user_id}: {e}")
        return False, ""
