"""
Gemini daily-quota manager for the Head Trader.

Google's free tier allows each project only GEMINI_38_DAILY_LIMIT_PER_KEY (default 20)
gemini-3.8-flash requests per day, resetting at midnight America/Los_Angeles.
This module makes those calls count:

  * Keeps a per-key, per-model usage ledger on disk (survives restarts). Keys are stored
    only as SHA-256 fingerprints, never in plain text.
  * A 429 carrying a "PerDay" quota id puts the key aside for that model until the
    Pacific-midnight reset, so it is not retried every minute.
  * Spends at most one 3.8 call per asset per 15-minute interval (the normal and
    every-interval modes share it).
  * When the remaining free budget can't cover every interval until the reset, 3.6 calls
    are spread evenly across the rest of the day; the other intervals use the lite model.
  * Paid keys (GEMINI_PAID_API_KEYS) are tried first and have a large daily limit
    (GEMINI_PAID_DAILY_LIMIT, default 5000), so with billing enabled every interval gets 3.8.
"""

import datetime
import hashlib
import json
import logging
import math
import os
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

PREMIUM_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

try:
    from zoneinfo import ZoneInfo
    _PT = ZoneInfo("America/Los_Angeles")
except Exception:  # pragma: no cover - tzdata missing
    _PT = None

_LEDGER_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "gemini_key_usage.json")
_LOCK = threading.Lock()
_STATE: Optional[Dict[str, Any]] = None
_MINUTE_COOLDOWN: Dict[Tuple[str, str], float] = {}   # (fingerprint, model) -> unix ts


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, default)).strip())
    except (TypeError, ValueError):
        return default


def free_daily_limit() -> int:
    return _env_int("GEMINI_38_DAILY_LIMIT_PER_KEY", 20)


def paid_daily_limit() -> int:
    return _env_int("GEMINI_PAID_DAILY_LIMIT", 5000)


def assets_per_interval() -> int:
    return max(1, _env_int("GEMINI_PREMIUM_ASSETS", 2))


def _load_paid_keys() -> List[str]:
    raw = os.environ.get("GEMINI_PAID_API_KEYS", "")
    if not raw:
        try:
            from pathlib import Path
            from dotenv import dotenv_values
            raw = dotenv_values(Path(__file__).resolve().parents[2] / ".env").get("GEMINI_PAID_API_KEYS") or ""
        except Exception:
            raw = ""
    return [k.strip() for k in raw.split(",") if k.strip()]


PAID_KEYS: List[str] = _load_paid_keys()


def fingerprint(key: str) -> str:
    return hashlib.sha256(str(key).encode("utf-8")).hexdigest()[:12]


def _now_pt() -> datetime.datetime:
    if _PT is not None:
        return datetime.datetime.now(_PT)
    return datetime.datetime.utcnow() - datetime.timedelta(hours=7)


def _pt_day() -> str:
    return _now_pt().strftime("%Y-%m-%d")


def seconds_until_reset() -> float:
    now = _now_pt()
    nxt = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60.0, (nxt - now).total_seconds())


def _fresh_state() -> Dict[str, Any]:
    return {"day": _pt_day(), "keys": {}, "disabled_keys": {}, "premium_intervals": {}}


def _state() -> Dict[str, Any]:
    """Must be called with _LOCK held. Loads lazily and rolls over at the Pacific-midnight reset."""
    global _STATE
    if _STATE is None:
        try:
            with open(_LEDGER_PATH, "r", encoding="utf-8") as f:
                _STATE = json.load(f)
        except Exception:
            _STATE = _fresh_state()
    if _STATE.get("day") != _pt_day():
        logger.info("[GeminiQuota] Pacific-midnight reset: clearing daily Gemini usage ledger.")
        _STATE = _fresh_state()
        _MINUTE_COOLDOWN.clear()
    _STATE.setdefault("keys", {})
    _STATE.setdefault("disabled_keys", {})
    _STATE.setdefault("premium_intervals", {})
    return _STATE


def _save() -> None:
    """Must be called with _LOCK held."""
    try:
        os.makedirs(os.path.dirname(_LEDGER_PATH), exist_ok=True)
        tmp = _LEDGER_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_STATE, f, indent=1)
        os.replace(tmp, _LEDGER_PATH)
    except Exception as e:
        logger.debug(f"[GeminiQuota] ledger save skipped: {e}")


def _entry(st: Dict[str, Any], key: str, model: str) -> Dict[str, Any]:
    return st["keys"].setdefault(fingerprint(key), {}).setdefault(model, {"used": 0, "exhausted": False})


def _limit(key: str, model: str) -> Optional[int]:
    """Daily cap we enforce ourselves. Only the premium model is budgeted; other models rely on 429s."""
    if model != PREMIUM_MODEL:
        return None
    return paid_daily_limit() if key in PAID_KEYS else free_daily_limit()


ALL_QUOTA_MODELS = (
    PREMIUM_MODEL,
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
_KEY_WIDE_DISABLE_PREFIXES = (
    "HTTP 401",
    "HTTP 402",
    "Challenger HTTP 401",
    "Challenger HTTP 402",
    "quota_limit_value=0",
)


def _key_is_parked(fp: str) -> bool:
    """Return True if a key has been disabled across all models (401/402/zero-quota)."""
    with _LOCK:
        st = _state()
        if fp in st.get("disabled_keys", {}):
            return True
        bucket = st.get("keys", {}).get(fp, {})
        if any(
            isinstance(mv, dict)
            and mv.get("exhausted")
            and str(mv.get("disabled_reason") or "").startswith(_KEY_WIDE_DISABLE_PREFIXES)
            for mv in bucket.values()
        ):
            st.setdefault("disabled_keys", {})[fp] = "parked"
            return True
        return False


def key_available(key: str, model: str) -> bool:
    fp = fingerprint(key)
    if time.time() < _MINUTE_COOLDOWN.get((fp, model), 0.0) or _key_is_parked(fp):
        return False
    with _LOCK:
        e = _entry(_state(), key, model)
        if e.get("exhausted"):
            return False
        lim = _limit(key, model)
        return lim is None or int(e.get("used", 0)) < lim


_TRANSIENT_PENALTIES: Dict[tuple, int] = {}


def record_transient_failure(key: str, model: str) -> None:
    """In-memory session penalty so timed-out or 503-prone keys sort behind healthy ones."""
    with _LOCK:
        k_t = (str(key), str(model))
        _TRANSIENT_PENALTIES[k_t] = int(_TRANSIENT_PENALTIES.get(k_t, 0)) + 1


def order_keys(keys: Iterable[str], model: str) -> List[str]:
    """Usable keys for this model: paid keys first, then the free keys with the most calls left."""
    pool: List[str] = []
    _paid_priority = model in (PREMIUM_MODEL, "gemini-3-flash-preview")
    for k in (list(PAID_KEYS) if _paid_priority else []) + list(keys):
        if k and k not in pool:
            pool.append(k)
    usable = [k for k in pool if key_available(k, model)]
    with _LOCK:
        st = _state()

        def used_count(k: str) -> int:
            return int(_entry(st, k, model).get("used", 0))

        # Round-robin by least-used count first so all live keys rotate evenly
        return sorted(usable, key=lambda k: (k not in PAID_KEYS if _paid_priority else False, int(_TRANSIENT_PENALTIES.get((str(k), str(model)), 0)), used_count(k)))


def record_success(key: str, model: str) -> None:
    with _LOCK:
        _TRANSIENT_PENALTIES.pop((str(key), str(model)), None)
        e = _entry(_state(), key, model)
        e["used"] = int(e.get("used", 0)) + 1
        _save()


def record_key_disabled(key: str, model: Optional[str] = None, reason: str = "") -> None:
    """Park a dead/depleted key (HTTP 401 deleted SA, HTTP 402 depleted credits, or 429 quota_limit=0)
    so it is skipped for the rest of the Pacific day across models (or the target model).
    """
    fp = fingerprint(key)
    reason_str = str(reason or "disabled")[:120]
    with _LOCK:
        st = _state()
        bucket = st.get("keys", {}).get(fp, {})
        if model:
            models = [model]
        else:
            st.setdefault("disabled_keys", {})[fp] = reason_str
            models = list(dict.fromkeys([*ALL_QUOTA_MODELS, *list(bucket.keys())]))
        for m in models:
            if not m:
                continue
            e = _entry(st, key, m)
            e["exhausted"] = True
            e["disabled_reason"] = reason_str
        _save()
    logger.warning(f"[GeminiQuota] Key {fingerprint(key)} parked for today ({reason or 'disabled'}).")


def record_rate_limit(key: str, model: str, resp_json: Any) -> str:
    """Classify a 429. Returns 'daily' (key set aside until the reset) or 'minute' (60s cooldown)."""
    text = (json.dumps(resp_json) if not isinstance(resp_json, str) else resp_json).lower()
    zero_quota = '"quota_limit_value": "0"' in text or '"quota_limit_value":"0"' in text
    daily_tokens = (
        "perday",
        "per_day",
        "requests per day",
        "generaterequestsperday",
        "free_tier_requests_per_day",
    )
    daily = zero_quota or any(tok in text for tok in daily_tokens)
    if daily:
        with _LOCK:
            e = _entry(_state(), key, model)
            e["exhausted"] = True
            if zero_quota:
                e["disabled_reason"] = "quota_limit_value=0"
            lim = _limit(key, model)
            if lim is not None:
                e["used"] = max(int(e.get("used", 0)), lim)
            _save()
        if zero_quota:
            record_key_disabled(key, model=None, reason="quota_limit_value=0")
        else:
            logger.warning(f"[GeminiQuota] Key {fingerprint(key)} hit the {model} daily cap; parked until Pacific-midnight reset.")
        return "daily"
    _MINUTE_COOLDOWN[(fingerprint(key), model)] = time.time() + 60.0
    return "minute"


def _interval_tag(asset: str, interval_id: str) -> str:
    return f"{str(asset).upper()}|{interval_id}"


def mark_premium_spent(asset: str, interval_id: str) -> None:
    with _LOCK:
        st = _state()
        st["premium_intervals"][_interval_tag(asset, interval_id)] = time.time()
        if len(st["premium_intervals"]) > 400:  # keep the ledger small
            for k in sorted(st["premium_intervals"], key=st["premium_intervals"].get)[:200]:
                st["premium_intervals"].pop(k, None)
        _save()


def premium_budget(keys: Iterable[str]) -> Dict[str, Any]:
    pool: List[str] = []
    for k in list(PAID_KEYS) + list(keys):
        if k and k not in pool:
            pool.append(k)
    with _LOCK:
        st = _state()
        total = used = remaining = exhausted = 0
        for k in pool:
            lim = _limit(k, PREMIUM_MODEL) or 0
            e = _entry(st, k, PREMIUM_MODEL)
            total += lim
            used += min(lim, int(e.get("used", 0)))
            if e.get("exhausted"):
                exhausted += 1
            else:
                remaining += max(0, lim - int(e.get("used", 0)))
        spent_intervals = len(st["premium_intervals"])
    slots = math.ceil(seconds_until_reset() / 900.0) * assets_per_interval()
    return {
        "model": PREMIUM_MODEL,
        "pacific_day": _pt_day(),
        "keys_total": len(pool),
        "paid_keys": len([k for k in pool if k in PAID_KEYS]),
        "keys_exhausted": exhausted,
        "daily_budget": total,
        "used_today": used,
        "remaining_calls": remaining,
        "intervals_until_reset": slots,
        "covers_all_intervals": remaining >= slots,
        "hours_until_reset": round(seconds_until_reset() / 3600.0, 2),
        "premium_intervals_served_today": spent_intervals,
    }


def should_use_premium(asset: str, interval_id: str, keys: Iterable[str]) -> Tuple[bool, str]:
    """Decide whether this asset/interval gets a gemini-3.8-flash call.
    Uses gemini-3.8-flash on every actual trade until all keys' daily quota are exhausted.
    """
    keys = list(keys)
    if any(key_available(k, PREMIUM_MODEL) for k in PAID_KEYS):
        return True, "paid key"
    b = premium_budget(keys)
    if b["remaining_calls"] <= 0:
        return False, f"3.8 daily budget exhausted (resets in {b['hours_until_reset']}h)"
    with _LOCK:
        if _interval_tag(asset, interval_id) in _state()["premium_intervals"]:
            return False, "3.8 already spent on this interval"
    # User directive: Use gemini-3.8-flash continuously until all keys are exhausted
    return True, f"3.8 active until keys exhausted ({b['remaining_calls']} calls remaining)"
