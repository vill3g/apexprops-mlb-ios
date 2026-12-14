import base64
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.auth.routes import get_current_user
from backend.database.models import DATA_DIR, DB_PATH

logger = logging.getLogger(__name__)

VAPID_KEYS_PATH = os.path.join(DATA_DIR, "vapid_keys.json")
_VAPID_LOCK = threading.Lock()
_VAPID_CACHE: Optional[Dict[str, str]] = None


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
        conn.commit()
    finally:
        conn.close()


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


def send_push_to_user(user_id: int, title: str, body: str, url: str = "/") -> None:
    """Fire-and-forget Web Push notification to all subscribed devices for user_id."""
    def _worker():
        try:
            _ensure_push_table()
            conn = sqlite3.connect(DB_PATH)
            try:
                rows = conn.execute(
                    "SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = ?",
                    (int(user_id),),
                ).fetchall()
            finally:
                conn.close()
            if not rows:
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
                    else:
                        logger.debug(f"[Push] WebPush error for user {user_id}: {exc}")
                except Exception as exc:
                    logger.debug(f"[Push] Error for user {user_id}: {exc}")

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
            logger.debug(f"[Push] Worker error: {exc}")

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


@router.post("/test")
def api_push_test(current_user: Dict[str, Any] = Depends(get_current_user)):
    uid = int(current_user["id"])
    send_push_to_user(uid, "ShadowTrade", "Push notifications are active for your account.")
    send_push_to_user(uid, "BTC YES Filled", "Entry @ $0.47 • Conf 78% • LIVE")
    send_push_to_user(uid, "BTC YES Won", "Settled +$0.51 • LIVE")
    return {"success": True}
