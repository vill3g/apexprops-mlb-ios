"""
Gemini Sports Syndicate Arbiter.
Dedicated handicapping, anti-fragile parlay vetting, and situational capital guard
for the Sports Universe:
  1. Standard Parlay Ladder (SPORTS_GEMINI_PARLAY_KEY)
  2. Shadow Income / Daily Wage Singles (SPORTS_GEMINI_SHADOW_KEY)
  3. 90%+ Rollover Engine (SPORTS_GEMINI_ROLLOVER_KEY)

Replaces Claude Sonnet 5.5 with dedicated Gemini models per strategy tab.
"""

import os
import json
import time
import logging
import sqlite3
import threading
from typing import Dict, Any, List, Optional
import requests

logger = logging.getLogger(__name__)

GEMINI_API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

_CACHE_LOCK = threading.RLock()
_AUDIT_CACHE: Dict[str, Dict[str, Any]] = {}
_MODEL_429_COOLDOWN: Dict[str, float] = {}  # "{key_tag}:{model}" -> expiry epoch (skips exhausted keys instantly)
_MODEL_429_COOLDOWN_SECONDS = 900.0  # 15 min cooldown after HTTP 429
_MODEL_503_COOLDOWN_SECONDS = 45.0  # 45s cooldown after HTTP 503 (fast recovery on transient overload)
_CACHE_TTL_SECONDS = 21600.0  # 6 hours pre-game cache TTL per candidate slate
_LIVE_CACHE_TTL_SECONDS = 7200.0  # 2 hours adaptive cache TTL for imminent/in-play slates
_INITIALIZED_QUOTA_DBS: set = set()
_INIT_DB_LOCK = threading.Lock()

# Strict Daily Call Limit (User mandate: Max 20 calls per key per day strictly for Shadow Income)
SHADOW_DAILY_CALL_LIMIT_PER_KEY = 20
_SHADOW_KEY_USAGE_TRACKER: Dict[str, Dict[str, int]] = {}  # { 'YYYY-MM-DD': { key_suffix: count } }
_SHADOW_KEY_ROTATION_INDEX = 0


def get_quota_db_path() -> str:
    """Return SQLite database path for quota tracking in sports_data.db."""
    env_path = os.environ.get("SPORTS_DATA_DB_PATH")
    if env_path:
        return env_path
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, "data", "sports_data.db")


def init_quota_db(db_path: Optional[str] = None) -> None:
    """Initialize sports_gemini_quota_tracker and sports_gemini_audit_cache tables in sports_data.db in WAL mode."""
    path = os.path.abspath(db_path or get_quota_db_path())
    if path in _INITIALIZED_QUOTA_DBS:
        return
    with _INIT_DB_LOCK:
        if path in _INITIALIZED_QUOTA_DBS:
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with sqlite3.connect(path, timeout=30.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=10000;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sports_gemini_quota_tracker (
                    key_tag TEXT NOT NULL,
                    date_str TEXT NOT NULL,
                    call_count INTEGER NOT NULL DEFAULT 0,
                    last_called_epoch REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY (key_tag, date_str)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sports_gemini_audit_cache (
                    cache_key TEXT PRIMARY KEY,
                    response_json TEXT NOT NULL,
                    created_epoch REAL NOT NULL
                )
            """)
            conn.commit()
        _INITIALIZED_QUOTA_DBS.add(path)


def _compute_adaptive_ttl(items: List[Dict[str, Any]]) -> float:
    """
    Adaptive Cache TTL:
    - If any candidate starts within 90 minutes (or is already live), use 45-minute TTL (_LIVE_CACHE_TTL_SECONDS).
    - If all candidates are > 90 minutes before tip-off, use 4-hour TTL (_CACHE_TTL_SECONDS).
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now_et = datetime.now(ZoneInfo("America/New_York"))
    for item in items:
        st_raw = item.get("start_time") or item.get("start_time_iso") or item.get("start_dt")
        if not st_raw:
            continue
        try:
            if isinstance(st_raw, datetime):
                dt = st_raw if st_raw.tzinfo else st_raw.replace(tzinfo=ZoneInfo("America/New_York"))
            else:
                dt = datetime.fromisoformat(str(st_raw).replace("Z", "+00:00"))
                dt = dt.astimezone(ZoneInfo("America/New_York")) if dt.tzinfo else dt.replace(tzinfo=ZoneInfo("America/New_York"))
            if (dt - now_et).total_seconds() <= 5400:  # <= 90 minutes to tip-off
                return _LIVE_CACHE_TTL_SECONDS
        except Exception:
            continue
    return _CACHE_TTL_SECONDS


def _get_persisted_audit_cache(cache_keys: List[str], ttl_seconds: float) -> Optional[Any]:
    """Lookup candidate audit results from RAM _AUDIT_CACHE first, then SQLite sports_gemini_audit_cache."""
    now = time.time()
    with _CACHE_LOCK:
        for k in cache_keys:
            cached = _AUDIT_CACHE.get(k)
            if cached and (now - cached.get("timestamp", 0) < ttl_seconds):
                return cached["data"]

    try:
        init_quota_db()
        with sqlite3.connect(get_quota_db_path(), timeout=15.0) as conn:
            conn.execute("PRAGMA busy_timeout=5000;")
            c = conn.cursor()
            placeholders = ",".join("?" for _ in cache_keys)
            c.execute(
                f"SELECT cache_key, response_json, created_epoch FROM sports_gemini_audit_cache WHERE cache_key IN ({placeholders})",
                tuple(cache_keys)
            )
            for row in c.fetchall():
                ck, r_json, c_epoch = row[0], row[1], float(row[2] or 0.0)
                if now - c_epoch < ttl_seconds:
                    data = json.loads(r_json)
                    with _CACHE_LOCK:
                        for k in cache_keys:
                            _AUDIT_CACHE[k] = {"timestamp": c_epoch, "data": data}
                    return data
    except Exception as e:
        logger.debug(f"[GeminiSportsArbiter] SQLite audit cache read error: {e}")
    return None


def _save_persisted_audit_cache(cache_keys: List[str], data: Any) -> None:
    """Persist audit response into both RAM _AUDIT_CACHE and SQLite sports_gemini_audit_cache."""
    now = time.time()
    with _CACHE_LOCK:
        for k in cache_keys:
            _AUDIT_CACHE[k] = {"timestamp": now, "data": data}

    try:
        init_quota_db()
        payload_str = json.dumps(data, default=str)
        with sqlite3.connect(get_quota_db_path(), timeout=15.0) as conn:
            conn.execute("PRAGMA busy_timeout=5000;")
            c = conn.cursor()
            for k in cache_keys:
                c.execute(
                    """
                    INSERT INTO sports_gemini_audit_cache (cache_key, response_json, created_epoch)
                    VALUES (?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        response_json = excluded.response_json,
                        created_epoch = excluded.created_epoch
                    """,
                    (k, payload_str, now)
                )
            conn.commit()
    except Exception as e:
        logger.debug(f"[GeminiSportsArbiter] SQLite audit cache write error: {e}")


def get_key_daily_usage(key_tag: str, date_str: str) -> int:
    """Retrieve persisted daily usage count for a key tag on a specific date."""
    init_quota_db()
    with sqlite3.connect(get_quota_db_path(), timeout=30.0) as conn:
        conn.execute("PRAGMA busy_timeout=10000;")
        c = conn.cursor()
        c.execute(
            "SELECT call_count FROM sports_gemini_quota_tracker WHERE key_tag = ? AND date_str = ?",
            (key_tag, date_str)
        )
        row = c.fetchone()
        return int(row[0]) if row else 0


def increment_key_usage(key_tag: str, date_str: str) -> int:
    """Increment and persist usage count for a key tag in sports_data.db and sync memory tracker."""
    init_quota_db()
    now_epoch = time.time()
    with sqlite3.connect(get_quota_db_path(), timeout=30.0) as conn:
        conn.execute("PRAGMA busy_timeout=10000;")
        c = conn.cursor()
        c.execute("""
            INSERT INTO sports_gemini_quota_tracker (key_tag, date_str, call_count, last_called_epoch)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(key_tag, date_str) DO UPDATE SET
                call_count = call_count + 1,
                last_called_epoch = excluded.last_called_epoch
        """, (key_tag, date_str, now_epoch))
        conn.commit()
        c.execute(
            "SELECT call_count FROM sports_gemini_quota_tracker WHERE key_tag = ? AND date_str = ?",
            (key_tag, date_str)
        )
        row = c.fetchone()
        count = int(row[0]) if row else 1

    with _CACHE_LOCK:
        if date_str not in _SHADOW_KEY_USAGE_TRACKER:
            _SHADOW_KEY_USAGE_TRACKER[date_str] = {}
        _SHADOW_KEY_USAGE_TRACKER[date_str][key_tag] = count

    return count


def refund_key_usage(key_tag: str, date_str: str) -> int:
    """Refund (decrement) usage count if an API call failed without producing a response."""
    init_quota_db()
    with sqlite3.connect(get_quota_db_path(), timeout=30.0) as conn:
        conn.execute("PRAGMA busy_timeout=10000;")
        c = conn.cursor()
        c.execute("""
            UPDATE sports_gemini_quota_tracker
            SET call_count = MAX(0, call_count - 1)
            WHERE key_tag = ? AND date_str = ?
        """, (key_tag, date_str))
        conn.commit()
        c.execute(
            "SELECT call_count FROM sports_gemini_quota_tracker WHERE key_tag = ? AND date_str = ?",
            (key_tag, date_str)
        )
        row = c.fetchone()
        count = int(row[0]) if row else 0

    with _CACHE_LOCK:
        if date_str in _SHADOW_KEY_USAGE_TRACKER and key_tag in _SHADOW_KEY_USAGE_TRACKER[date_str]:
            _SHADOW_KEY_USAGE_TRACKER[date_str][key_tag] = count

    logger.info(f"[GeminiSportsArbiter] Refunded quota for key ...{key_tag} on {date_str} (now {count})")
    return count


def key_to_tag(k: str) -> str:
    """Extract standard key tag (suffix of length 6)."""
    return k[-6:] if len(k) > 6 else k


def get_shadow_keys() -> List[str]:
    """Return all configured Shadow Income keys as a list."""
    raw_keys = get_sports_gemini_key("SHADOW_INCOME")
    if not raw_keys:
        return []
    return [k.strip() for k in raw_keys.split(",") if k.strip()]


def get_next_available_shadow_key() -> Optional[str]:
    """
    Rotates through configured Shadow Income keys, selecting the next healthy key
    that has remaining daily quota (< 20 calls today).
    Persists call counts in sports_data.db (table sports_gemini_quota_tracker).
    """
    global _SHADOW_KEY_ROTATION_INDEX
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")

    keys = get_shadow_keys()
    if not keys:
        return None

    init_quota_db()

    with _CACHE_LOCK:
        if today_str not in _SHADOW_KEY_USAGE_TRACKER:
            _SHADOW_KEY_USAGE_TRACKER[today_str] = {}

        # Check keys starting from rotation index
        for offset in range(len(keys)):
            idx = (_SHADOW_KEY_ROTATION_INDEX + offset) % len(keys)
            k = keys[idx]
            tag = key_to_tag(k)
            used = get_key_daily_usage(tag, today_str)
            _SHADOW_KEY_USAGE_TRACKER[today_str][tag] = used

            if used < SHADOW_DAILY_CALL_LIMIT_PER_KEY:
                new_used = increment_key_usage(tag, today_str)
                _SHADOW_KEY_ROTATION_INDEX = (idx + 1) % len(keys)
                logger.info(
                    f"[GeminiSportsArbiter] Shadow key ...{tag} selected "
                    f"(call {new_used}/{SHADOW_DAILY_CALL_LIMIT_PER_KEY} for {today_str})"
                )
                return k

        logger.warning(
            f"[GeminiSportsArbiter] All {len(keys)} Shadow Income keys reached their daily "
            f"{SHADOW_DAILY_CALL_LIMIT_PER_KEY}-call limit for {today_str}. Yielding to quant engine."
        )
        return None


def get_sports_gemini_key(strategy_tab: str = "STANDARD") -> str:
    """
    Retrieve dedicated isolated Gemini API key for the specific sports tab:
    - 'STANDARD' or 'PARLAY': SPORTS_GEMINI_PARLAY_KEY
    - 'SHADOW_INCOME' or 'DAILY_SINGLES': SPORTS_GEMINI_SHADOW_KEY
    - 'COMPOUNDER_100': SPORTS_GEMINI_ROLLOVER_KEY
    """
    tab_upper = str(strategy_tab or "STANDARD").upper()
    env_var = "SPORTS_GEMINI_PARLAY_KEY"

    if "SHADOW" in tab_upper or "SINGLE" in tab_upper:
        env_var = "SPORTS_GEMINI_SHADOW_KEY"
    elif "ROLLOVER" in tab_upper or "COMPOUNDER" in tab_upper:
        env_var = "SPORTS_GEMINI_ROLLOVER_KEY"

    key = os.environ.get(env_var, "").strip()
    if not key:
        try:
            from dotenv import load_dotenv
            base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            env_path = os.path.join(base_dir, ".env")
            if os.path.exists(env_path):
                load_dotenv(env_path, override=False)
                key = os.environ.get(env_var, "").strip()
        except Exception:
            pass

    # If dedicated key not configured for rollover or parlay, fallback to available sports Gemini keys
    if not key:
        if "ROLLOVER" in tab_upper or "COMPOUNDER" in tab_upper:
            key = os.environ.get("SPORTS_GEMINI_ROLLOVER_KEY", "").strip() or \
                  os.environ.get("SPORTS_GEMINI_PARLAY_KEY", "").strip() or \
                  os.environ.get("SPORTS_GEMINI_SHADOW_KEY", "").strip()
        elif "STANDARD" in tab_upper or "PARLAY" in tab_upper:
            key = os.environ.get("SPORTS_GEMINI_PARLAY_KEY", "").strip() or \
                  os.environ.get("SPORTS_GEMINI_ROLLOVER_KEY", "").strip() or \
                  os.environ.get("SPORTS_GEMINI_SHADOW_KEY", "").strip()

    # For non-shadow calls, split comma-separated keys and return the first clean key
    if key and "," in key and not ("SHADOW" in tab_upper or "SINGLE" in tab_upper):
        key = key.split(",")[0].strip()

    # Strict isolation: Do NOT fallback to general GEMINI_API_KEY (reserved strictly for BTC 15m paid calls)
    return key


def get_sports_gemini_model() -> str:
    """Retrieve configured Sports Gemini model name (defaults to gemini-3.8-flash)."""
    return os.environ.get("SPORTS_GEMINI_MODEL", "gemini-3.8-flash").strip()


def is_sports_ai_available(strategy_tab: str = "STANDARD", user_id: int = 7) -> bool:
    """
    Check if dedicated or fallback Gemini key is configured for the strategy tab
    AND the ladder tab is currently toggled on as visible in the UI.
    When a ladder is hidden/disabled, returns False so ZERO Gemini calls are made.
    """
    if not get_sports_gemini_key(strategy_tab):
        return False
    try:
        from backend.sports_engine.ladder_manager import LadderManager
        if not LadderManager.is_ladder_visible(strategy_tab, user_id=user_id):
            return False
    except Exception:
        pass
    return True


def call_gemini_rest(
    prompt: str,
    system_instruction: str,
    api_key: str,
    model_name: Optional[str] = None,
    key_charged: bool = True,
    allow_shadow_fallback: bool = True,
    use_google_search: bool = False,
) -> Optional[str]:
    """
    Call Google Gemini REST endpoint with high availability model cascade.
    Rotates across comma-separated keys in api_key first, and optionally fails over to
    SPORTS_GEMINI_SHADOW_KEY if allow_shadow_fallback=True.
    Refunds usage count if an API call fails with 503/429/network error and does not produce a response.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")

    shadow_keys = get_shadow_keys() if allow_shadow_fallback else []

    keys_to_attempt = [k.strip() for k in (api_key or "").split(",") if k.strip()]
    if not keys_to_attempt and shadow_keys:
        keys_to_attempt = [shadow_keys[0]]

    for sk in shadow_keys:
        if sk not in keys_to_attempt:
            keys_to_attempt.append(sk)

    if allow_shadow_fallback:
        # Strict isolation: NEVER pull from GEMINI_API_KEYS (reserved exclusively for Crypto Universe)
        for _env_fb in ("SPORTS_GEMINI_PARLAY_KEY", "SPORTS_GEMINI_ROLLOVER_KEY"):
            for _fk in [k.strip() for k in os.environ.get(_env_fb, "").split(",") if k.strip()]:
                if _fk not in keys_to_attempt:
                    keys_to_attempt.append(_fk)

    if not keys_to_attempt:
        logger.warning("[GeminiSports] No API key available for call_gemini_rest.")
        return None

    chosen_model = model_name or get_sports_gemini_model()
    # Prioritize stable low-503 flash models ahead of chronically overloaded lite endpoints
    models_to_try = [chosen_model, "gemini-flash-latest", "gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash-lite"]
    seen_m = set()
    ordered_models = []
    for m in models_to_try:
        if m and m not in seen_m:
            seen_m.add(m)
            ordered_models.append(m)

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json"
        }
    }
    if use_google_search:
        payload["tools"] = [{"google_search": {}}]
    if system_instruction:
        payload["systemInstruction"] = {
            "parts": [{"text": system_instruction}]
        }

    active_charged = key_charged

    for key_idx, current_key in enumerate(keys_to_attempt):
        current_tag = key_to_tag(current_key)

        # If failing over to secondary/alternate shadow key, verify quota and increment
        if key_idx > 0 and current_key in shadow_keys:
            used = get_key_daily_usage(current_tag, today_str)
            if used >= SHADOW_DAILY_CALL_LIMIT_PER_KEY:
                logger.warning(
                    f"[GeminiSports] Failover key ...{current_tag} quota exhausted "
                    f"({used}/{SHADOW_DAILY_CALL_LIMIT_PER_KEY})."
                )
                continue
            increment_key_usage(current_tag, today_str)
            active_charged = True
            logger.info(f"[GeminiSports] Failed over to key ...{current_tag} for Gemini REST call.")
        elif key_idx > 0:
            active_charged = False
            logger.info(f"[GeminiSports] Failed over to dedicated key ...{current_tag} for Gemini REST call.")

        hit_429 = False
        now_ep = time.time()

        for mod in ordered_models:
            cd_key = f"{current_tag}:{mod}"
            with _CACHE_LOCK:
                cd_until = _MODEL_429_COOLDOWN.get(cd_key, 0.0)
            if cd_until <= now_ep:
                # Also honor persisted 429 cooldown across process restarts
                try:
                    _p_cd = _get_persisted_audit_cache([f"cooldown:{cd_key}"], _MODEL_429_COOLDOWN_SECONDS)
                    if isinstance(_p_cd, dict) and float(_p_cd.get("until", 0.0)) > now_ep:
                        cd_until = float(_p_cd["until"])
                        with _CACHE_LOCK:
                            _MODEL_429_COOLDOWN[cd_key] = cd_until
                except Exception:
                    pass
            if cd_until > now_ep:
                hit_429 = True
                continue
            url = f"{GEMINI_API_BASE_URL}/{mod}:generateContent"
            req_headers = {"Content-Type": "application/json", "x-goog-api-key": current_key}
            try:
                resp = requests.post(
                    url,
                    json=payload,
                    headers=req_headers,
                    timeout=15
                )
                # Free-tier keys return HTTP 429/400 when Google Search grounding tool is attached (0 search quota).
                # Retry immediately without tools before penalizing the key with a 15-minute cooldown.
                if resp.status_code in (400, 429) and "tools" in payload:
                    logger.info(
                        f"[GeminiSports] Search grounding returned HTTP {resp.status_code} on ...{current_tag} ({mod}); retrying without search tool."
                    )
                    payload = {k: v for k, v in payload.items() if k != "tools"}
                    resp = requests.post(
                        url,
                        json=payload,
                        headers=req_headers,
                        timeout=15
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        if parts and "text" in parts[0]:
                            return parts[0]["text"]
                elif resp.status_code in (429, 403):
                    _until = time.time() + _MODEL_429_COOLDOWN_SECONDS
                    with _CACHE_LOCK:
                        _MODEL_429_COOLDOWN[cd_key] = _until
                    try:
                        _save_persisted_audit_cache([f"cooldown:{cd_key}"], {"until": _until, "code": resp.status_code})
                    except Exception:
                        pass
                    logger.warning(
                        f"[GeminiSports] HTTP {resp.status_code} on key ...{current_tag} with model {mod}. Cooling down 15m..."
                    )
                    hit_429 = True
                    continue  # Try remaining models on this key before failing over to next key!
                elif resp.status_code in (500, 502, 503, 504):
                    _until_503 = time.time() + _MODEL_503_COOLDOWN_SECONDS
                    with _CACHE_LOCK:
                        _MODEL_429_COOLDOWN[cd_key] = _until_503
                    try:
                        _save_persisted_audit_cache([f"cooldown:{cd_key}"], {"until": _until_503, "code": resp.status_code})
                    except Exception:
                        pass
                    logger.warning(
                        f"[GeminiSports] Model {mod} returned HTTP {resp.status_code} (cooling down 3m): {resp.text[:160]}"
                    )
                else:
                    logger.warning(
                        f"[GeminiSports] Model {mod} returned HTTP {resp.status_code}: {resp.text[:200]}"
                    )
            except Exception as e:
                logger.warning(f"[GeminiSports] Error calling {mod} with key ...{current_tag}: {e}")

        # If current key produced no response, refund if it was charged
        if active_charged:
            refund_key_usage(current_tag, today_str)
            active_charged = False

        if hit_429:
            logger.info(f"[GeminiSports] Initiating failover from key ...{current_tag} due to HTTP 429.")
            continue
        else:
            logger.info(f"[GeminiSports] Key ...{current_tag} failed across models without 429. Trying next key if available.")
            continue

    logger.warning("[GeminiSports] All candidate keys and models failed to generateContent.")
    return None


class GeminiSportsArbiter:
    """
    Syndicate-grade sports auditor powering Ladders, 90%+ Rollover, and Shadow Income.
    1. Vets parlay legs for hidden landmines (fatigue, injuries, lineup volatility, dead rubber spots).
    2. Enforces cross-game anti-fragility (no shared structural variance failure modes).
    3. Audits Shadow Income single harvest plays to ensure genuine market mispricing.
    """

    @classmethod
    def audit_ladder_step(
        cls,
        step_number: int,
        ladder_type: str,
        candidate_legs: List[Dict[str, Any]],
        max_legs: int = 2,
        user_id: int = 7
    ) -> Dict[str, Any]:
        """
        Audits prospective parlay legs for a ladder step using dedicated tab Gemini key.
        Returns approved legs, vetoes, and synthetic syndicate rationale.
        If ladder is hidden or not visible, completely halts/skips Gemini API calls.
        """
        if not candidate_legs:
            return {"status": "error", "message": "No candidate legs provided"}

        # Strict Visibility Gating: Zero Gemini calls if ladder is not toggled on as visible
        try:
            from backend.sports_engine.ladder_manager import LadderManager
            if not LadderManager.is_ladder_visible(ladder_type, user_id=user_id):
                logger.info(
                    f"[GeminiSportsArbiter] Ladder {ladder_type} is not toggled visible (user {user_id}); "
                    "bypassing Gemini AI calls."
                )
                return {
                    "status": "skipped",
                    "approved_legs": candidate_legs[:max_legs],
                    "vetoed_legs": [],
                    "confidence_score": 85,
                    "syndicate_thesis": f"Quantitative filter pass (Ladder {ladder_type} not toggled visible; AI paused).",
                    "model": "skipped-visibility-off"
                }
        except Exception as _ve:
            logger.debug(f"[GeminiSportsArbiter] Visibility check error in audit_ladder_step: {_ve}")

        raw_tokens = [
            str(l.get("ticker") or l.get("event_ticker") or l.get("team")) for l in candidate_legs[:6]
        ]
        exact_cache_key = f"gemini_ladder_v2_{ladder_type}_{step_number}_k{max_legs}_" + "_".join(raw_tokens)
        sorted_cache_key = f"gemini_ladder_v2_{ladder_type}_{step_number}_k{max_legs}_" + "_".join(sorted(raw_tokens))
        cache_keys = [exact_cache_key] if exact_cache_key == sorted_cache_key else [exact_cache_key, sorted_cache_key]
        adaptive_ttl = _compute_adaptive_ttl(candidate_legs[:6])

        def _leg_key(leg: Dict[str, Any]) -> str:
            return str(leg.get("ticker") or leg.get("event_ticker") or leg.get("team") or "")

        cached_data = _get_persisted_audit_cache(cache_keys, adaptive_ttl)
        if isinstance(cached_data, dict):
            approved_keys = cached_data.get("approved_tickers")
            if not isinstance(approved_keys, list) and isinstance(cached_data.get("approved_legs"), list):
                approved_keys = [_leg_key(l) for l in cached_data["approved_legs"] if isinstance(l, dict)]
            if isinstance(approved_keys, list):
                by_key = {_leg_key(l): l for l in candidate_legs if isinstance(l, dict)}
                fresh_approved = [dict(by_key[k]) for k in approved_keys if k in by_key][:max_legs]
                return {
                    "status": cached_data.get("status", "ok"),
                    "approved_legs": fresh_approved,
                    "vetoed_legs": cached_data.get("vetoed_legs", []),
                    "confidence_score": cached_data.get("confidence_score", 86),
                    "syndicate_thesis": cached_data.get("syndicate_thesis", f"Approved by Gemini Sports Syndicate Arbiter ({ladder_type})."),
                    "model": cached_data.get("model"),
                }

        api_key = get_sports_gemini_key(ladder_type)
        if not api_key:
            return {
                "status": "fallback",
                "approved_legs": candidate_legs[:max_legs],
                "vetoed_legs": [],
                "syndicate_thesis": "Math filter baseline (Gemini Sports API key unconfigured)."
            }

        cand_limit = max(14, max_legs * 2)
        target_cands = list(candidate_legs[:cand_limit])
        try:
            from backend.sports_engine.shadow_income_predictions import enrich_candidates_with_shadow_ai_intel
            enrich_candidates_with_shadow_ai_intel(target_cands)
        except Exception:
            pass

        clean_cands = []
        for idx, leg in enumerate(target_cands):
            _side_u = str(leg.get("side") or "YES").upper()
            _pick_s = str(leg.get("team") or leg.get("pick_name") or leg.get("line") or "")
            _line_s = str(leg.get("line") or leg.get("strike_details") or _pick_s)
            if _side_u == "NO":
                _meaning = f"NO side — WINS if '{_line_s}' does NOT occur (i.e. UNDER / opponent cover / fails threshold: {_pick_s})"
            else:
                _meaning = f"YES side — WINS if '{_line_s}' DOES occur ({_pick_s})"
            item: Dict[str, Any] = {
                "id": idx + 1,
                "ticker": leg.get("ticker") or leg.get("event_ticker"),
                "sport": leg.get("sport") or leg.get("league"),
                "matchup": leg.get("matchup") or leg.get("title"),
                "pick": _pick_s,
                "bet_meaning": _meaning,
                "prop_type": leg.get("prop_type") or "Spread/Total",
                "side": _side_u,
                "price": leg.get("price"),
                "confidence": leg.get("confidence") or leg.get("model_prob"),
                "historical_hit_rate": leg.get("historical_hit_rate"),
                "start_time": str(leg.get("start_time") or leg.get("start_dt") or "")
            }
            if leg.get("edge_pct") is not None:
                item["edge_pct"] = leg.get("edge_pct")
            if leg.get("l10_hit_rate") is not None:
                item["l10_hit_rate"] = f"{leg.get('l10_hit_rate')}%"
            if leg.get("h2h_hit_rate") is not None:
                item["h2h_hit_rate"] = f"{leg.get('h2h_hit_rate')}%"
            if leg.get("history_note"):
                item["history_note"] = leg.get("history_note")
            if leg.get("h2h_intelligence"):
                item["h2h_intelligence"] = leg.get("h2h_intelligence")

            # Enrich with Situational Engine catalysts
            try:
                from backend.sports_engine.situational import SituationalEngine
                sit = SituationalEngine.evaluate_situational_catalysts(
                    sport=str(item["sport"]),
                    matchup=str(item["matchup"]),
                    team_selected=str(item["pick"]),
                    market_type="SPREAD" if "SPREAD" in str(item["ticker"]) else "TOTAL",
                    opponent_name=None
                )
                if sit.get("catalysts"):
                    item["situational_catalysts"] = sit.get("catalysts")
            except Exception:
                pass

            intel = leg.get("shadow_ai_intel")
            if isinstance(intel, dict) and intel:
                item["intel"] = intel
            dossier = leg.get("research_dossier")
            if isinstance(dossier, dict) and dossier:
                item["research_dossier"] = dossier
            clean_cands.append(item)

        sel_schema = json.dumps(list(range(1, max(1, int(max_legs or 2)) + 1)))
        _est_ceil_p = max([float(c.get("price") or 0.90) for c in clean_cands] or [0.95])
        _dyn_comb_cap = max(0.555, min(0.78, round((min(0.95, _est_ceil_p) ** max(1, int(max_legs or 5))) * 1.02, 3)))
        system_prompt = (
            "You are the Senior Syndicate Sports Handicapper & Risk Arbiter for an automated high-probability "
            "sports parlay ladder compounding system on Kalshi. Your goal is 100% win consistency across all sports "
            "(NHL, Soccer, NBA, NFL, NCAAF, Tennis, MMA).\n"
            "Evaluate candidate legs for hidden trap spots using any provided intel (starting goalies, goalie GSAx, "
            "key_inactives, key_absences, injury_risk, injury_tax, consensus, sharp_splits, spread_splits, total_splits, "
            "tactical_factors, guard_reasons, projected_xg_total), situational fatigue (e.g. 3rd road game in 4 nights, "
            "back-to-backs, travel), star player volatility, blowout garbage-time variance, weather, or pricing traps.\n"
            "CRITICAL KALSHI SIDE SEMANTICS (READ `bet_meaning` AND `side` CAREFULLY):\n"
            "- When `side` is `NO`, we are betting AGAINST the Kalshi question (we WIN if it does NOT happen!).\n"
            "  * Example 1: `Over 8.5 goals` with `side: NO` means **UNDER 8.5 GOALS** (wins if <= 8 total goals). NEVER confuse this with Over 8.5!\n"
            "  * Example 2: `Team A wins by over 17.5` with `side: NO` means **Opponent +17.5** (wins if Team A does NOT win by 18+ points — large underdog cushion, NOT laying -17.5!).\n"
            "  * Example 3: `Team A wins by over 2.5` (NHL) with `side: NO` means **Opponent +2.5** (wins if Team A does NOT win by 3+ goals).\n"
            "  * Example 4: `Player 20+ points` with `side: NO` means **Player UNDER 19.5 points**.\n"
            "- NEVER veto a `NO` bet using a reason that only applies to the `YES` side!\n"
            "CRITICAL ALL-SPORTS VETO RULES:\n"
            "1. NHL: VETO total unders if backup goalie confirmed starting, both starting goalies have negative GSAx, or projected xG >= 6.8 goals. Note: NHL `Under 8.5` (`Over 8.5` NO) is a valid high-cushion Under when goalies/xG are healthy.\n"
            "2. SOCCER: STRICT TOTAL UNDER VETO RULES:\n"
            "   a. ALWAYS VETO any soccer total under where the line is >= 4.0, >= 4.5, or >= 5.5 goals (extreme high-line trap where fluke shootouts destroy compounding ladders).\n"
            "   b. ALWAYS VETO total unders in secondary/lower-tier leagues (2. Bundesliga, EFL Championship, Serie B, Segunda, Eredivisie) due to high tactical volatility.\n"
            "   c. VETO total unders if projected fixture xG >= 2.50, high-tempo match, or key goalkeeper/central defender absent.\n"
            "   d. Prioritize heavy-favorite double chance, moneyline, or spreads over match total unders.\n"
            "3. FOOTBALL (NFL/NCAAF): VETO if starting QB is ruled out/injured, offensive line injury tax >= 5.0, or extreme weather/wind.\n"
            "4. BASKETBALL (NBA): VETO spreads/totals if key primary ballhandler or rim protector is inactive with HIGH injury risk, or on 2nd night of back-to-back.\n"
            "5. SHARP BETTING SPLITS: VETO any leg where sharp money (money_pct vs tickets_pct) opposes our position by >= 60%.\n"
            "6. INVERTED PRICING TRAPS: VETO any leg where Kalshi pricing creates an asymmetric downside trap (e.g. extreme total unders like Under 5.5 in soccer or Under 9.5 in hockey where a fluke shootout destroys the step to win pennies).\n"
            "7. HEAD-TO-HEAD (H2H) & HISTORICAL MATCHUP VETTING:\n"
            "   a. VETO any leg where direct H2H history shows an opponent consistently breaching the spread cushion or blowing out our pick.\n"
            "   b. VETO any total under where historical H2H matchups frequently devolved into high-pace shootouts.\n"
            "   c. If direct H2H history this season is sparse (< 2 meetings), enforce strict L10 cover rate >= 85% and cross-verify with multi-season rivalry trends.\n"
            "8. MILESTONE PLAYER PROPS & CORRELATION:\n"
            "   a. For player props (points, rebounds, 3PT, passing, rushing, receiving), evaluate THAT SPECIFIC PLAYER'S real full-season & L10 gamelog, home/away split, and personal injury/usage context. VETO any player Under (`NO`) whose full-season hit rate is below the Kalshi ask price (negative base-rate EV), or where backup-to-starter relief appearances distort the average.\n"
            "   b. VETO a player Under (`NO`) if ANY key teammate at the SAME position is OUT / on IR / Questionable (usage-spike trap — e.g., RB1 placed on IR handing bell-cow touches to a backup RB whose L10 Under looks 10/10, or WR1/WR2 out spiking WR3/TE targets) OR if the player himself is injured/questionable (DNP void risk), OR if the opponent secondary/defense ranks bottom-3 in explosive plays allowed.\n"
            "   c. CORRELATION BAN: NEVER approve two high-usage offensive player props from the SAME team in the same game (e.g. two top-6/PP1 NHL teammates like Panarin + Kempe). When 2 legs must share a game, strongly prefer opposing teams or spread + opposing player.\n"
            f"9. PROFIT FLOOR & SELECTION: Select the {max_legs} highest-probability, safest legs from the pool"
            + (f" whose combined price product stays <= {_dyn_comb_cap:.3f} inside the user's configured leg corridor." if ladder_type == "COMPOUNDER_100" else ".") + "\n"
            + ("10. LIVE WEB RESEARCH (100% COMPOUNDER): Cross-check the provided `research_dossier` (live injuries, goalies, xG, Vegas O/U, sharp splits, calibration) AND use Google Search grounding to verify confirmed starting goalies/lineups, key injuries/suspensions, recent player game logs, schedule fatigue, and standings traps before approving any leg.\n" if ladder_type == "COMPOUNDER_100" else "")
            + "Return valid JSON matching this schema:\n"
            "{\n"
            f'  "selected_ids": {sel_schema},\n'
            '  "vetoed_ids": [{"id": 3, "reason": "Trap spot: back-to-back travel"}],\n'
            '  "leg_notes": {"1": "1-line verification note"},\n'
            '  "confidence_score": 88,\n'
            '  "syndicate_thesis": "2-sentence sharp breakdown of why this parlay pairing provides uncorrelated, high-floor edge across the slate."\n'
            "}"
        )

        user_content = f"LADDER STEP: {step_number} ({ladder_type})\nCANDIDATE LEGS:\n{json.dumps(clean_cands, indent=2)}"

        try:
            is_r90 = (str(ladder_type or "").upper() == "COMPOUNDER_100")
            model = get_sports_gemini_model()
            raw_text = call_gemini_rest(
                user_content,
                system_prompt,
                api_key,
                model,
                key_charged=False,
                allow_shadow_fallback=True,
                use_google_search=is_r90,
            )

            if raw_text:
                clean_json_str = raw_text.strip()
                if "```json" in clean_json_str:
                    clean_json_str = clean_json_str.split("```json")[1].split("```")[0].strip()
                elif "```" in clean_json_str:
                    clean_json_str = clean_json_str.split("```")[1].split("```")[0].strip()
                else:
                    start_i = clean_json_str.find("{")
                    end_i = clean_json_str.rfind("}")
                    if start_i != -1 and end_i != -1:
                        clean_json_str = clean_json_str[start_i:end_i+1]

                try:
                    parsed = json.loads(clean_json_str)
                except Exception:
                    try:
                        import re
                        sanitized = re.sub(r',\s*([}\]])', r'\1', clean_json_str)
                        parsed = json.loads(sanitized)
                    except Exception as _je:
                        logger.warning(f"[GeminiSportsArbiter] JSON parse failed, attempting regex extraction: {_je}")
                        import re
                        parsed = {}
                        sel_m = re.search(r'"selected_ids"\s*:\s*\[([\d\s,]+)\]', clean_json_str)
                        if sel_m:
                            parsed["selected_ids"] = [int(x.strip()) for x in sel_m.group(1).split(",") if x.strip().isdigit()]
                        conf_m = re.search(r'"confidence_score"\s*:\s*(\d+)', clean_json_str)
                        if conf_m:
                            parsed["confidence_score"] = int(conf_m.group(1))
                        thesis_m = re.search(r'"syndicate_thesis"\s*:\s*"([^"]+)"', clean_json_str)
                        if thesis_m:
                            parsed["syndicate_thesis"] = thesis_m.group(1)

                default_ids = list(range(1, max_legs + 1))
                selected_ids = parsed.get("selected_ids", default_ids)
                vetoed_set = {v.get("id") for v in parsed.get("vetoed_ids", []) if isinstance(v, dict)}
                leg_notes = parsed.get("leg_notes") if isinstance(parsed.get("leg_notes"), dict) else {}
                approved = []
                gk_counts: Dict[str, int] = {}
                max_g_rep = 3 if (ladder_type == "COMPOUNDER_100" and max_legs >= 9) else (2 if ladder_type == "COMPOUNDER_100" else 1)
                for sid in selected_ids:
                    if isinstance(sid, int) and 1 <= sid <= len(clean_cands) and sid not in vetoed_set:
                        cand_item = dict(candidate_legs[sid - 1])
                        gk = cand_item.get("game_key") or cand_item.get("event_ticker") or cand_item.get("ticker")
                        if gk and gk_counts.get(gk, 0) >= max_g_rep:
                            continue
                        if gk:
                            gk_counts[gk] = gk_counts.get(gk, 0) + 1
                        if str(sid) in leg_notes and leg_notes[str(sid)]:
                            cand_item["gemini_leg_note"] = str(leg_notes[str(sid)])
                        approved.append(cand_item)

                enriched_vetoes = []
                for _v in (parsed.get("vetoed_ids") or []):
                    if not isinstance(_v, dict):
                        continue
                    _vc = dict(_v)
                    try:
                        _vid = int(_vc.get("id", 0))
                        if 1 <= _vid <= len(candidate_legs) and not _vc.get("ticker"):
                            _vc["ticker"] = _leg_key(candidate_legs[_vid - 1])
                    except Exception:
                        pass
                    enriched_vetoes.append(_vc)

                res = {
                    "status": "ok",
                    "approved_legs": approved[:max_legs],
                    "vetoed_legs": enriched_vetoes,
                    "confidence_score": parsed.get("confidence_score", 86),
                    "syndicate_thesis": parsed.get("syndicate_thesis", f"Approved by Gemini Sports Syndicate Arbiter ({ladder_type})."),
                    "model": model
                }
                cache_payload = {
                    "status": "ok",
                    "approved_tickers": [_leg_key(l) for l in approved[:max_legs]],
                    "vetoed_legs": res["vetoed_legs"],
                    "confidence_score": res["confidence_score"],
                    "syndicate_thesis": res["syndicate_thesis"],
                    "model": model,
                }
                _save_persisted_audit_cache(cache_keys, cache_payload)
                logger.info(f"[GeminiSportsArbiter] Step {step_number} ({ladder_type}) audited successfully with {model}.")
                return res
        except Exception as e:
            logger.warning(f"[GeminiSportsArbiter] Ladder step audit fallback: {e}")

        return {
            "status": "fallback",
            "approved_legs": candidate_legs[:max_legs],
            "vetoed_legs": [],
            "syndicate_thesis": "Math filter fallback (Gemini Sports error or timeout)."
        }

    @classmethod
    def audit_shadow_income_harvest(
        cls,
        candidate_picks: List[Dict[str, Any]],
        top_n: int = 10,
        user_id: int = 7
    ) -> List[Dict[str, Any]]:
        """
        Audits and re-ranks top Shadow Income single harvest candidates ($0.65 - $0.70 corridor).
        Uses dedicated SPORTS_GEMINI_SHADOW_KEY. Injects syndicate conviction ratings and institutional theses.
        If Shadow Income is not toggled visible, completely halts/skips Gemini API calls.
        """
        if not candidate_picks:
            return candidate_picks

        # Strict Visibility Gating: Zero Gemini calls if Shadow Income is not toggled on as visible
        try:
            from backend.sports_engine.ladder_manager import LadderManager
            if not LadderManager.is_ladder_visible("SHADOW_INCOME", user_id=user_id):
                logger.info(
                    f"[GeminiSportsArbiter] Shadow Income is not toggled visible (user {user_id}); "
                    "bypassing Gemini AI calls."
                )
                return candidate_picks[:top_n]
        except Exception as _ve:
            logger.debug(f"[GeminiSportsArbiter] Visibility check error in audit_shadow_income_harvest: {_ve}")

        def _pick_key(p: Dict[str, Any]) -> str:
            return str(p.get("ticker") or p.get("pick_name") or p.get("team") or "")

        def _apply_shadow_overlay(
            fresh_picks: List[Dict[str, Any]],
            approved_keys: List[str],
            vetoed_keys: set,
            theses_by_key: Dict[str, str],
        ) -> List[Dict[str, Any]]:
            by_key = {_pick_key(p): p for p in fresh_picks}
            out: List[Dict[str, Any]] = []
            seen_keys = set()
            for k in approved_keys:
                if k in by_key and k not in vetoed_keys and k not in seen_keys:
                    pick_copy = dict(by_key[k])
                    if k in theses_by_key and theses_by_key[k]:
                        pick_copy["thesis"] = theses_by_key[k]
                        pick_copy["gemini_audited"] = True
                    out.append(pick_copy)
                    seen_keys.add(k)
                    if len(out) >= top_n:
                        break
            for idx, p in enumerate(out):
                p["rank_num"] = idx + 1
            return out

        # 1. Check both exact and order-independent sorted cache keys (RAM + SQLite) FIRST before acquiring key
        raw_tokens = [_pick_key(p) for p in candidate_picks[:12]]
        exact_cache_key = "gemini_shadow_harvest_" + "_".join(raw_tokens)
        sorted_cache_key = "gemini_shadow_harvest_" + "_".join(sorted(raw_tokens))
        cache_keys = [exact_cache_key] if exact_cache_key == sorted_cache_key else [exact_cache_key, sorted_cache_key]
        adaptive_ttl = _compute_adaptive_ttl(candidate_picks[:12])

        cached_data = _get_persisted_audit_cache(cache_keys, adaptive_ttl)
        if isinstance(cached_data, dict) and isinstance(cached_data.get("approved_tickers"), list):
            overlay_res = _apply_shadow_overlay(
                candidate_picks,
                cached_data["approved_tickers"],
                set(cached_data.get("vetoed_tickers") or []),
                cached_data.get("theses") or {},
            )
            if overlay_res:
                return overlay_res
        elif isinstance(cached_data, list):
            # Legacy list cache: apply only ranking/thesis metadata onto fresh candidate_picks (never stale wager/price)
            legacy_keys = [_pick_key(p) for p in cached_data if isinstance(p, dict)]
            legacy_theses = {
                _pick_key(p): str(p.get("thesis") or "")
                for p in cached_data
                if isinstance(p, dict) and p.get("gemini_audited")
            }
            overlay_res = _apply_shadow_overlay(candidate_picks, legacy_keys, set(), legacy_theses)
            if overlay_res:
                return overlay_res

        # 2. Acquire rotated healthy key with quota remaining
        api_key = get_next_available_shadow_key()
        if not api_key:
            return candidate_picks

        target_picks = list(candidate_picks[:12])
        try:
            from backend.sports_engine.shadow_income_predictions import enrich_candidates_with_shadow_ai_intel
            enrich_candidates_with_shadow_ai_intel(target_picks)
        except Exception:
            pass

        clean_picks = []
        for idx, p in enumerate(target_picks):
            item: Dict[str, Any] = {
                "id": idx + 1,
                "ticker": p.get("ticker"),
                "sport": p.get("sport") or p.get("league"),
                "matchup": p.get("matchup"),
                "pick": p.get("pick_name") or p.get("team") or p.get("line"),
                "side": p.get("side", "YES"),
                "price": p.get("price"),
                "model_prob": p.get("model_prob") or p.get("confidence"),
                "edge_pct": p.get("edge_pct", 0.0),
                "historical_hit_rate": p.get("historical_hit_rate", 80.0)
            }
            intel = p.get("shadow_ai_intel")
            if isinstance(intel, dict) and intel:
                item["intel"] = intel
            clean_picks.append(item)

        system_prompt = (
            "You are the Syndicate Sports Handicapper vetting large-stake ($250 Daily Wage Harvest) "
            "single-leg binary options trades on Kalshi. Your mandate is Capital Preservation.\n"
            "Review quantitative candidates and any attached intel (key_inactives, injury_risk, consensus, "
            "sharp_splits, dual_aligned, sharp_aligned, projected_mean, guard_reasons). "
            "Veto false favorites with high variance, injury risks, or questionable motivation.\n"
            "Rank the top approved plays and provide a sharp 1-2 sentence institutional thesis for each.\n"
            "Return valid JSON matching this schema:\n"
            "{\n"
            '  "ranked_ids": [1, 3, 2],\n'
            '  "theses": {\n'
            '    "1": "High-conviction edge with rested roster advantage and mismatch against weak perimeter defense.",\n'
            '    "3": "Strong road favorite with significant tactical matchup leverage."\n'
            '  },\n'
            '  "vetoed_ids": [{"id": 4, "reason": "Rest disadvantage on second night of back-to-back."}]\n'
            "}"
        )

        try:
            model = get_sports_gemini_model()
            raw_text = call_gemini_rest(
                f"HARVEST CANDIDATES:\n{json.dumps(clean_picks, indent=2)}",
                system_prompt,
                api_key,
                model,
                key_charged=True
            )

            if raw_text:
                clean_json_str = raw_text.strip()
                if "```json" in clean_json_str:
                    clean_json_str = clean_json_str.split("```json")[1].split("```")[0].strip()
                elif "```" in clean_json_str:
                    clean_json_str = clean_json_str.split("```")[1].split("```")[0].strip()
                else:
                    start_i = clean_json_str.find("{")
                    end_i = clean_json_str.rfind("}")
                    if start_i != -1 and end_i != -1:
                        clean_json_str = clean_json_str[start_i:end_i+1]

                try:
                    parsed = json.loads(clean_json_str)
                except Exception:
                    try:
                        import re
                        sanitized = re.sub(r',\s*([}\]])', r'\1', clean_json_str)
                        parsed = json.loads(sanitized)
                    except Exception as _je:
                        logger.warning(f"[GeminiSportsArbiter] JSON parse failed, attempting regex extraction: {_je}")
                        import re
                        parsed = {}
                        sel_m = re.search(r'"selected_ids"\s*:\s*\[([\d\s,]+)\]', clean_json_str)
                        if sel_m:
                            parsed["selected_ids"] = [int(x.strip()) for x in sel_m.group(1).split(",") if x.strip().isdigit()]
                        conf_m = re.search(r'"confidence_score"\s*:\s*(\d+)', clean_json_str)
                        if conf_m:
                            parsed["confidence_score"] = int(conf_m.group(1))
                        thesis_m = re.search(r'"syndicate_thesis"\s*:\s*"([^"]+)"', clean_json_str)
                        if thesis_m:
                            parsed["syndicate_thesis"] = thesis_m.group(1)

                ranked_ids = parsed.get("ranked_ids", [])
                theses = parsed.get("theses", {})
                vetoed = {v.get("id") for v in parsed.get("vetoed_ids", []) if isinstance(v, dict)}

                approved_tickers: List[str] = []
                vetoed_tickers: List[str] = [
                    _pick_key(target_picks[vid - 1])
                    for vid in vetoed
                    if isinstance(vid, int) and 1 <= vid <= len(target_picks)
                ]
                theses_by_key: Dict[str, str] = {}

                for rid in ranked_ids:
                    if isinstance(rid, int) and 1 <= rid <= len(target_picks) and rid not in vetoed:
                        k = _pick_key(target_picks[rid - 1])
                        if k and k not in approved_tickers:
                            approved_tickers.append(k)
                            if str(rid) in theses:
                                theses_by_key[k] = str(theses[str(rid)])

                # Only include remaining non-vetoed audited candidates up to top_n if ranked_ids was incomplete
                for idx, p in enumerate(target_picks):
                    if len(approved_tickers) >= top_n:
                        break
                    curr_id = idx + 1
                    k = _pick_key(p)
                    if curr_id not in vetoed and k and k not in approved_tickers:
                        approved_tickers.append(k)

                reordered = _apply_shadow_overlay(candidate_picks, approved_tickers, set(vetoed_tickers), theses_by_key)
                if reordered:
                    _save_persisted_audit_cache(
                        cache_keys,
                        {
                            "approved_tickers": approved_tickers[:top_n],
                            "vetoed_tickers": vetoed_tickers,
                            "theses": theses_by_key,
                        },
                    )
                    logger.info(f"[GeminiSportsArbiter] Harvest candidates re-ranked by {model} (Shadow Income).")
                    return reordered
        except Exception as e:
            logger.warning(f"[GeminiSportsArbiter] Harvest audit fallback: {e}")

        return candidate_picks


# Backwards compatibility alias so existing callers seamlessly work
ClaudeSportsArbiter = GeminiSportsArbiter
is_sports_claude_available = is_sports_ai_available
