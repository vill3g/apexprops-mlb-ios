import base64
from collections import deque
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Any, Deque, Dict, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
    _ET_TZ = ZoneInfo("America/New_York")
except Exception:
    _ET_TZ = timezone(timedelta(hours=-5))

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.auth.routes import get_current_user
from backend.database.models import DATA_DIR, DB_PATH

logger = logging.getLogger(__name__)

VAPID_KEYS_PATH = os.path.join(DATA_DIR, "vapid_keys.json")
_VAPID_LOCK = threading.Lock()
_VAPID_CACHE: Optional[Dict[str, str]] = None
_PUSH_HISTORY_LOCK = threading.Lock()
_PUSH_HISTORY: Dict[int, Deque[float]] = {}

DEFAULT_PUSH_PREFS: Dict[str, Any] = {
    "enabled": True,
    "quiet_hours_enabled": False,
    "quiet_start_hour": 23,
    "quiet_end_hour": 8,
    "max_per_hour": 10,
    "max_per_day": 30,
    "cooldown_seconds": 60,
    "allow_crypto": True,
    "allow_sports": True,
    "wins_only": False,
    "min_pnl_dollars": 0.0,
}

_PNL_RE = re.compile(r"[+-]\s*\$\s*([0-9]+(?:\.[0-9]+)?)")
_SPORTS_KEYWORDS = ("SPORTS", "NBA", "MLB", "NHL", "NFL", "UFC", "NCAAB", "NCAA", "MLS", "EPL", "PARLAY", "PROP")
_CRYPTO_KEYWORDS = ("BTC", "ETH", "SOL", "XRP", "CRYPTO", "SCALP")


def _ensure_push_table() -> None:
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                endpoint TEXT NOT NULL UNIQUE,
                p256dh TEXT NOT NULL,
                auth TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS push_preferences (
                user_id INTEGER PRIMARY KEY,
                prefs_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def _normalize_push_prefs(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    merged = dict(DEFAULT_PUSH_PREFS)
    if isinstance(raw, dict):
        merged.update({k: v for k, v in raw.items() if k in DEFAULT_PUSH_PREFS and v is not None})
    return {
        "enabled": bool(merged["enabled"]),
        "quiet_hours_enabled": bool(merged["quiet_hours_enabled"]),
        "quiet_start_hour": max(0, min(23, int(merged["quiet_start_hour"]))),
        "quiet_end_hour": max(0, min(23, int(merged["quiet_end_hour"]))),
        "max_per_hour": max(0, min(500, int(merged["max_per_hour"]))),
        "max_per_day": max(0, min(5000, int(merged["max_per_day"]))),
        "cooldown_seconds": max(0, min(86400, int(merged["cooldown_seconds"]))),
        "allow_crypto": bool(merged["allow_crypto"]),
        "allow_sports": bool(merged["allow_sports"]),
        "wins_only": bool(merged["wins_only"]),
        "min_pnl_dollars": round(max(0.0, min(100000.0, float(merged["min_pnl_dollars"]))), 2),
    }


def get_push_preferences(user_id: int) -> Dict[str, Any]:
    _ensure_push_table()
    conn = sqlite3.connect(DB_PATH)
    try:
        row = conn.execute(
            "SELECT prefs_json FROM push_preferences WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return dict(DEFAULT_PUSH_PREFS)
    try:
        parsed = json.loads(row[0])
    except Exception:
        parsed = {}
    return _normalize_push_prefs(parsed)


def save_push_preferences(user_id: int, updates: Dict[str, Any]) -> Dict[str, Any]:
    current = get_push_preferences(user_id)
    current.update({k: v for k, v in updates.items() if k in DEFAULT_PUSH_PREFS and v is not None})
    clean = _normalize_push_prefs(current)
    _ensure_push_table()
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            """
            INSERT INTO push_preferences (user_id, prefs_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                prefs_json = excluded.prefs_json,
                updated_at = excluded.updated_at
            """,
            (int(user_id), json.dumps(clean), time.time()),
        )
        conn.commit()
    finally:
        conn.close()
    return clean


def _is_in_quiet_hours(now_et_hour: int, start_hour: int, end_hour: int) -> bool:
    if start_hour == end_hour:
        return False
    if start_hour < end_hour:
        return start_hour <= now_et_hour < end_hour
    return now_et_hour >= start_hour or now_et_hour < end_hour


def _infer_push_meta(
    title: str,
    body: str,
    category: Optional[str],
    is_win: Optional[bool],
    pnl: Optional[float],
) -> Tuple[Optional[str], Optional[bool], Optional[float]]:
    text = f"{title} {body}".upper()
    resolved_cat = category.upper() if isinstance(category, str) and category else None
    if resolved_cat is None:
        if any(k in text for k in _SPORTS_KEYWORDS):
            resolved_cat = "SPORTS"
        elif any(k in text for k in _CRYPTO_KEYWORDS):
            resolved_cat = "CRYPTO"

    resolved_win = is_win
    if resolved_win is None:
        if "WON" in text or "PROFIT" in text or "WIN!" in text:
            resolved_win = True
        elif "LOST" in text or "LOSS" in text:
            resolved_win = False

    resolved_pnl = abs(float(pnl)) if pnl is not None else None
    if resolved_pnl is None:
        m = _PNL_RE.search(f"{title} {body}")
        if m:
            try:
                resolved_pnl = abs(float(m.group(1)))
            except Exception:
                resolved_pnl = None
    return resolved_cat, resolved_win, resolved_pnl


def _get_push_usage(user_id: int, now_ts: Optional[float] = None) -> Dict[str, int]:
    now = now_ts if now_ts is not None else time.time()
    uid = int(user_id)
    with _PUSH_HISTORY_LOCK:
        dq = _PUSH_HISTORY.get(uid)
        if not dq:
            return {"sent_last_hour": 0, "sent_last_day": 0}
        while dq and (now - dq[0]) > 86400.0:
            dq.popleft()
        sent_day = len(dq)
        sent_hour = sum(1 for ts in dq if (now - ts) <= 3600.0)
        return {"sent_last_hour": sent_hour, "sent_last_day": sent_day}


def _should_allow_push(
    user_id: int,
    title: str,
    body: str,
    *,
    category: Optional[str] = None,
    is_win: Optional[bool] = None,
    pnl: Optional[float] = None,
    now_ts: Optional[float] = None,
    now_et_hour: Optional[int] = None,
) -> Tuple[bool, str]:
    prefs = get_push_preferences(user_id)
    if not prefs["enabled"]:
        return False, "disabled"

    now = now_ts if now_ts is not None else time.time()
    et_hour = now_et_hour if now_et_hour is not None else datetime.fromtimestamp(now, tz=_ET_TZ).hour
    if prefs["quiet_hours_enabled"] and _is_in_quiet_hours(
        et_hour, prefs["quiet_start_hour"], prefs["quiet_end_hour"]
    ):
        return False, f"quiet_hours({prefs['quiet_start_hour']:02d}-{prefs['quiet_end_hour']:02d}ET)"

    resolved_cat, resolved_win, resolved_pnl = _infer_push_meta(title, body, category, is_win, pnl)
    if resolved_cat == "CRYPTO" and not prefs["allow_crypto"]:
        return False, "crypto_muted"
    if resolved_cat == "SPORTS" and not prefs["allow_sports"]:
        return False, "sports_muted"
    if prefs["wins_only"] and resolved_win is False:
        return False, "wins_only"
    if prefs["min_pnl_dollars"] > 0.0 and resolved_pnl is not None and resolved_pnl < prefs["min_pnl_dollars"]:
        return False, f"below_min_pnl({resolved_pnl:.2f}<{prefs['min_pnl_dollars']:.2f})"

    uid = int(user_id)
    with _PUSH_HISTORY_LOCK:
        dq = _PUSH_HISTORY.setdefault(uid, deque())
        while dq and (now - dq[0]) > 86400.0:
            dq.popleft()
        if prefs["cooldown_seconds"] > 0 and dq and (now - dq[-1]) < float(prefs["cooldown_seconds"]):
            return False, f"cooldown({prefs['cooldown_seconds']}s)"
        if prefs["max_per_hour"] > 0:
            sent_hour = sum(1 for ts in dq if (now - ts) <= 3600.0)
            if sent_hour >= prefs["max_per_hour"]:
                return False, f"max_per_hour({prefs['max_per_hour']})"
        if prefs["max_per_day"] > 0 and len(dq) >= prefs["max_per_day"]:
            return False, f"max_per_day({prefs['max_per_day']})"
        dq.append(now)
    return True, "ok"


def _get_vapid_keys() -> Dict[str, str]:
    global _VAPID_CACHE
    if _VAPID_CACHE is not None:
        return _VAPID_CACHE
    with _VAPID_LOCK:
        if _VAPID_CACHE is not None:
            return _VAPID_CACHE
        if os.path.exists(VAPID_KEYS_PATH):
            with open(VAPID_KEYS_PATH, "r", encoding="utf-8") as f:
                _VAPID_CACHE = json.load(f)
                return _VAPID_CACHE

        from cryptography.hazmat.primitives import serialization
        from py_vapid import Vapid

        vapid = Vapid()
        vapid.generate_keys()
        priv_pem = vapid.private_pem().decode("utf-8")
        raw_pub = vapid.public_key.public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        pub_b64 = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("ascii")
        _VAPID_CACHE = {"private_pem": priv_pem, "public_key": pub_b64}
        os.makedirs(os.path.dirname(VAPID_KEYS_PATH), exist_ok=True)
        with open(VAPID_KEYS_PATH, "w", encoding="utf-8") as f:
            json.dump(_VAPID_CACHE, f, indent=2)
        return _VAPID_CACHE


def _host(endpoint: str) -> str:
    try:
        return endpoint.split("/")[2]
    except Exception:
        return "?"


def send_push_to_user(
    user_id: int,
    title: str,
    body: str,
    url: str = "/",
    *,
    category: Optional[str] = None,
    is_win: Optional[bool] = None,
    pnl: Optional[float] = None,
    bypass_limits: bool = False,
) -> None:
    """Fire-and-forget Web Push notification to all subscribed devices for user_id."""
    def _worker():
        try:
            _ensure_push_table()
            if not bypass_limits:
                allowed, reason = _should_allow_push(
                    user_id, title, body, category=category, is_win=is_win, pnl=pnl
                )
                if not allowed:
                    logger.info(f"[Push] Suppressed user={user_id} reason={reason} title={title!r}")
                    return
            conn = sqlite3.connect(DB_PATH)
            try:
                rows = conn.execute(
                    "SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = ?",
                    (int(user_id),),
                ).fetchall()
            finally:
                conn.close()
            if not rows:
                logger.warning(f"[Push] No push subscriptions saved for user {user_id}; open the app on the phone and enable notifications again")
                return

            from py_vapid import Vapid
            from pywebpush import WebPushException, webpush

            keys = _get_vapid_keys()
            vapid_obj = Vapid.from_pem(keys["private_pem"].encode("utf-8"))
            payload = json.dumps({"title": title, "body": body, "url": url})
            stale = []
            for endpoint, p256dh, auth in rows:
                try:
                    webpush(
                        subscription_info={
                            "endpoint": endpoint,
                            "keys": {"p256dh": p256dh, "auth": auth},
                        },
                        data=payload,
                        vapid_private_key=vapid_obj,
                        vapid_claims={"sub": "mailto:alerts@shadowtrade.app"},
                        timeout=8,
                    )
                except WebPushException as exc:
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                    if status in (404, 410):
                        stale.append(endpoint)
                        logger.warning(f"[Push] Removing expired subscription ({status}) for user {user_id}: {_host(endpoint)}")
                    else:
                        body_txt = ""
                        try:
                            body_txt = (exc.response.text or "")[:200]
                        except Exception:
                            pass
                        logger.warning(f"[Push] WebPush FAILED user={user_id} host={_host(endpoint)} status={status} body={body_txt!r} err={exc}")
                except Exception as exc:
                    logger.warning(f"[Push] Send error user={user_id} host={_host(endpoint)}: {exc}")

            if stale:
                conn2 = sqlite3.connect(DB_PATH)
                try:
                    conn2.executemany(
                        "DELETE FROM push_subscriptions WHERE endpoint = ?",
                        [(ep,) for ep in stale],
                    )
                    conn2.commit()
                finally:
                    conn2.close()
        except Exception as exc:
            logger.warning(f"[Push] Worker error: {exc}")

    threading.Thread(target=_worker, daemon=True).start()


router = APIRouter(prefix="/api/push", tags=["push"])


class PushSubKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubRequest(BaseModel):
    endpoint: str
    keys: PushSubKeys


@router.get("/vapid-public-key")
def api_vapid_public_key():
    return {"public_key": _get_vapid_keys()["public_key"]}


@router.post("/subscribe")
def api_push_subscribe(req: PushSubRequest, current_user: Dict[str, Any] = Depends(get_current_user)):
    _ensure_push_table()
    uid = int(current_user["id"])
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
            (uid, req.endpoint, req.keys.p256dh, req.keys.auth, time.time()),
        )
        conn.commit()
    finally:
        conn.close()
    return {"success": True}


class PushPrefsRequest(BaseModel):
    enabled: Optional[bool] = None
    quiet_hours_enabled: Optional[bool] = None
    quiet_start_hour: Optional[int] = None
    quiet_end_hour: Optional[int] = None
    max_per_hour: Optional[int] = None
    max_per_day: Optional[int] = None
    cooldown_seconds: Optional[int] = None
    allow_crypto: Optional[bool] = None
    allow_sports: Optional[bool] = None
    wins_only: Optional[bool] = None
    min_pnl_dollars: Optional[float] = None


@router.get("/preferences")
def api_get_push_preferences(current_user: Dict[str, Any] = Depends(get_current_user)):
    uid = int(current_user["id"])
    return {
        "preferences": get_push_preferences(uid),
        "usage": _get_push_usage(uid),
    }


@router.post("/preferences")
def api_save_push_preferences(req: PushPrefsRequest, current_user: Dict[str, Any] = Depends(get_current_user)):
    uid = int(current_user["id"])
    saved = save_push_preferences(uid, req.model_dump(exclude_none=True))
    return {
        "success": True,
        "preferences": saved,
        "usage": _get_push_usage(uid),
    }


@router.post("/test")
def api_push_test(current_user: Dict[str, Any] = Depends(get_current_user)):
    uid = int(current_user["id"])
    send_push_to_user(uid, "ShadowTrade", "Push notifications are active for your account.", bypass_limits=True)
    send_push_to_user(uid, "BTC YES Filled", "Entry @ $0.47 • Conf 78% • LIVE", bypass_limits=True)
    send_push_to_user(uid, "BTC YES Won", "Settled +$0.51 • LIVE", bypass_limits=True)
    return {"success": True}


# push-diagnostics: shows saved subscriptions and sends one test push synchronously,
# returning the real result per device (status code and push-service reply).
@router.get("/status")
def api_push_status(current_user: Dict[str, Any] = Depends(get_current_user)):
    _ensure_push_table()
    uid = int(current_user["id"])
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT endpoint, created_at FROM push_subscriptions WHERE user_id = ? ORDER BY created_at DESC",
            (uid,),
        ).fetchall()
    finally:
        conn.close()
    now = time.time()
    return {
        "user_id": uid,
        "subscriptions": [
            {"host": _host(ep), "age_hours": round((now - float(ts)) / 3600.0, 1), "tail": ep[-12:]}
            for ep, ts in rows
        ],
    }


@router.post("/test-sync")
def api_push_test_sync(current_user: Dict[str, Any] = Depends(get_current_user)):
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush

    _ensure_push_table()
    uid = int(current_user["id"])
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute(
            "SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = ?", (uid,)
        ).fetchall()
    finally:
        conn.close()
    vapid_obj = Vapid.from_pem(_get_vapid_keys()["private_pem"].encode("utf-8"))
    payload = json.dumps({"title": "ShadowTrade", "body": "Push test: this reached your phone.", "url": "/"})
    results = []
    for endpoint, p256dh, auth in rows:
        item = {"host": _host(endpoint), "tail": endpoint[-12:]}
        try:
            resp = webpush(
                subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
                data=payload,
                vapid_private_key=vapid_obj,
                vapid_claims={"sub": "mailto:alerts@shadowtrade.app"},
                timeout=8,
            )
            item["status"] = getattr(resp, "status_code", 201)
            item["ok"] = True
        except WebPushException as exc:
            r = getattr(exc, "response", None)
            item["ok"] = False
            item["status"] = getattr(r, "status_code", None)
            try:
                item["reply"] = (r.text or "")[:200]
            except Exception:
                item["reply"] = str(exc)[:200]
        except Exception as exc:
            item["ok"] = False
            item["error"] = str(exc)[:200]
        results.append(item)
    return {"subscriptions": len(rows), "results": results}
