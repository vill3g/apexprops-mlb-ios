"""Web push (iOS 16.4+ home-screen app, Android, desktop browsers).

Subscriptions are stored per user in <DATA_DIR>/users/<id>/push_subs.json (a list, so a
user's phone and computer both get alerts). VAPID keys live in <DATA_DIR>/vapid.json.
"""
import json
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

try:
    from pywebpush import WebPushException, webpush
except ImportError:          # pip install pywebpush
    webpush = None
    WebPushException = Exception

# Apple rejects push requests whose VAPID "sub" isn't a real https:// URL or mailto: address
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "https://shadowtradeai.com")
MAX_SUBS_PER_USER = 5
_lock = threading.Lock()


def _data_dir():
    from backend.database.models import DATA_DIR
    return os.path.abspath(DATA_DIR)


def _vapid_keys():
    try:
        from backend.push_service import _get_vapid_keys
        return _get_vapid_keys()
    except Exception:
        return None


def vapid_public_key():
    keys = _vapid_keys()
    return keys.get("public_key") if keys else None


def _load_subs(user_id):
    import sqlite3
    from backend.database.models import DB_PATH
    from backend.push_service import _ensure_push_table
    _ensure_push_table()
    subs = []
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = ?",
            (int(user_id),),
        ).fetchall()
        for ep, p256dh, auth in rows:
            subs.append({"endpoint": ep, "keys": {"p256dh": p256dh, "auth": auth}})
    finally:
        conn.close()
    return subs


def save_subscription(user_id, sub: dict) -> bool:
    if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://") \
            or not isinstance(sub.get("keys"), dict) or not sub["keys"].get("p256dh") or not sub["keys"].get("auth"):
        return False
    import sqlite3
    from backend.database.models import DB_PATH
    from backend.push_service import _ensure_push_table
    _ensure_push_table()
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            """
            INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(endpoint) DO UPDATE SET
                user_id = excluded.user_id,
                p256dh = excluded.p256dh,
                auth = excluded.auth
            """,
            (int(user_id), sub["endpoint"], sub["keys"]["p256dh"], sub["keys"]["auth"], time.time()),
        )
        conn.commit()
    finally:
        conn.close()
    return True


def has_subscription(user_id) -> bool:
    return bool(_load_subs(user_id))


def send_web_push(user_id: int, title: str, body: str, url: str = "/saas_dashboard.html") -> int:
    """Send to every device the user subscribed. Returns how many deliveries succeeded.
    Expired subscriptions (404/410) are removed."""
    if webpush is None:
        logger.warning("[WebPush] pywebpush is not installed; run: pip install pywebpush")
        return 0
    keys = _vapid_keys()
    subs = _load_subs(user_id)
    if not keys or not subs:
        return 0
    from py_vapid import Vapid
    vapid_obj = Vapid.from_pem(keys["private_pem"].encode("utf-8"))
    payload = json.dumps({"title": title, "body": body, "url": url})
    sent, dead = 0, set()
    for sub in subs:
        try:
            webpush(subscription_info=sub, data=payload, vapid_private_key=vapid_obj,
                    vapid_claims={"sub": VAPID_SUBJECT}, ttl=3600, headers={"Urgency": "high"}, timeout=10)
            sent += 1
        except WebPushException as ex:
            status = getattr(getattr(ex, "response", None), "status_code", None)
            logger.warning(f"[WebPush] user {user_id}: delivery failed ({status}): {ex}")
            if status in (404, 410):
                dead.add(sub.get("endpoint"))
        except Exception as e:
            logger.warning(f"[WebPush] user {user_id}: {e}")
    if dead:
        import sqlite3
        from backend.database.models import DB_PATH
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.executemany("DELETE FROM push_subscriptions WHERE endpoint = ?", [(ep,) for ep in dead])
            conn.commit()
        finally:
            conn.close()
    return sent


def send_web_push_async(user_id: int, title: str, body: str, url: str = "/saas_dashboard.html") -> None:
    """Fire-and-forget, so a slow push service never delays trading or settlement."""
    threading.Thread(target=send_web_push, args=(user_id, title, body, url), daemon=True,
                     name=f"webpush-{user_id}").start()


_notified_trades_lock = threading.Lock()
_notified_trades_cache = {}  # (user_id, ticker, side) -> timestamp

def notify_trade_closed(user_id, trade: dict) -> None:
    """Called once when a trade goes from OPEN to closed. Sends 'Trade Won' for winning
    trades (paper and live) if the user has trade-result notifications on. Deduplicated by ticker and side."""
    try:
        pnl = float(trade.get("pnl") or 0)
        if pnl <= 0:
            return
        # The user closed it themselves (Close / Close All): they already know, no alert
        if "MANUAL" in str(trade.get("exit_reason") or "").upper():
            return
        from backend.database.models import get_user_by_id
        user = get_user_by_id(int(user_id))
        if not user or not user.get("notify_trade_results", 1) or not has_subscription(user_id):
            return

        ticker = str(trade.get("ticker") or "").strip()
        side = str(trade.get("side") or "").upper().strip()

        # Deduplicate alerts within 300 seconds per (user_id, ticker, side)
        now_ts = time.time()
        dedup_key = (int(user_id), ticker, side)
        with _notified_trades_lock:
            # Clean expired keys > 600s
            for k in list(_notified_trades_cache.keys()):
                if now_ts - _notified_trades_cache[k] > 600.0:
                    del _notified_trades_cache[k]
            last_sent = _notified_trades_cache.get(dedup_key, 0.0)
            if (now_ts - last_sent) < 300.0:
                logger.info(f"[WebPush] Suppressing duplicate push for {ticker} ({side}) for user #{user_id}")
                return
            _notified_trades_cache[dedup_key] = now_ts

        mode = str(trade.get("mode") or "PAPER").upper()
        count = trade.get("count") or 0
        try:
            count = int(float(count)) if float(count).is_integer() else round(float(count), 2)
        except (TypeError, ValueError):
            pass
        how = str(trade.get("exit_reason") or "").split(" (")[0].replace("_", " ").title()
        tk = str(trade.get("ticker") or "Kalshi").upper()
        asset_lbl = str(trade.get("asset") or "").upper().strip() or ("ETH" if "ETH" in tk else ("BTC" if "BTC" in tk else tk.split("-")[0]))
        tf_lbl = " 15m" if "15M" in tk else ""
        title = f"Trade Won! +${pnl:,.2f} ({'LIVE' if mode == 'LIVE' else 'Paper'})"
        body = f"{asset_lbl}{tf_lbl} · {side} x{count}" + (f" · {how}" if how else "")
        send_web_push_async(user_id, title, body)
    except Exception as e:
        logger.warning(f"[WebPush] notify_trade_closed failed: {e}")
