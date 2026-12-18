"""
Targeted Gemini 3.8 Flash Final Veto Gate for Crypto 15M Directional Entries.

Runs ONLY after a candidate trade passes all quantitative gates
(Shadow AI / Empirical15M v2.1 + 1H Macro + Corridor + 1m PA + OKX Perp Flow),
right before live/paper order dispatch.

Design goals:
- Strictly prioritizes `gemini-3.8-flash`, with fast fallback to `gemini-3.5-flash-lite`
  when Google returns temporary 503 high-demand errors or timeouts.
- Singleflight per-interval/side cache so multi-user broadcasts make at most 1 LLM call
  (45s cache on APPROVE, 20s cache on VETO).
- Fail-open on network/API outage so external downtime never halts execution.
- Only blocks on high-conviction structural traps (decision == "VETO" and confidence >= 65).
"""

import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

# Ordered Flash/Reasoning veto ladder (quota-0 models 3.6-flash/3.5-flash removed):
# 3-flash-preview (~1.1-3.2s, verified 200 OK across all keys) -> 3.8-flash -> 4-hydrogen
VETO_MODEL_LADDER = (
    ("gemini-3-flash-preview", 7.5),
    ("gemini-3.8-flash", 2.5),
    ("gemini-4-hydrogen", 4.0),
    ("gemini-3.5-flash-lite", 4.5),
    ("gemini-flash-lite-latest", 4.5),
)
VETO_ENABLED = os.getenv("GEMINI_FINAL_VETO_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

APPROVE_CACHE_TTL_S = 180.0
VETO_CACHE_TTL_S = 60.0
FAILOPEN_CACHE_TTL_S = 15.0
MODEL_COOLDOWN_S = 20.0

_cache_lock = threading.Lock()
_verdict_cache: Dict[str, Dict[str, Any]] = {}
_inflight_locks: Dict[str, threading.Lock] = {}
_dead_keys: set = set()
_model_cooldown_until: Dict[str, float] = {}
_last_verdict_by_asset: Dict[str, Dict[str, Any]] = {}
_GEMINI_SESSION = requests.Session()
VETO_MAX_TOTAL_BUDGET_S = 12.0

# Non-blocking 5-minute crypto news cache (Cointelegraph + TheBlock + CryptoPanic via news_fetcher.py)
_news_lock = threading.Lock()
_news_cache: Dict[str, Any] = {"ts": 0.0, "headlines": [], "refreshing": False}
_NEWS_TTL_S = 300.0


def _refresh_news_bg() -> None:
    try:
        from backend.btc.news_fetcher import fetch_crypto_news
        raw = fetch_crypto_news() or []
        items = []
        for h in raw[:8]:
            title = str(h.get("title") or "").strip()
            src = str(h.get("source") or "").strip()
            if title:
                items.append(f"[{src}] {title[:130]}" if src else title[:130])
        with _news_lock:
            if items:
                _news_cache["headlines"] = items
            _news_cache["ts"] = time.time()
            _news_cache["refreshing"] = False
    except Exception as e:
        logger.debug(f"[GeminiFinalVeto] Background news refresh skipped: {e}")
        with _news_lock:
            _news_cache["ts"] = time.time()
            _news_cache["refreshing"] = False


def _get_cached_news_headlines(max_items: int = 6) -> List[str]:
    """Return cached live crypto headlines (<0.1ms) and trigger async refresh every 5 minutes."""
    now = time.time()
    need_refresh = False
    with _news_lock:
        headlines = list(_news_cache.get("headlines") or [])[:max_items]
        if (now - float(_news_cache.get("ts") or 0.0)) >= _NEWS_TTL_S and not _news_cache.get("refreshing"):
            _news_cache["refreshing"] = True
            need_refresh = True
    if need_refresh:
        threading.Thread(target=_refresh_news_bg, daemon=True, name="GeminiVetoNewsRefresher").start()
    return headlines


# Warm news cache on module import in background so first veto call has live headlines immediately
_get_cached_news_headlines()


def get_last_gemini_veto(asset: str = "") -> Optional[Dict[str, Any]]:
    """Read-only telemetry: returns the most recent Gemini Final Veto verdict for an asset (or overall)."""
    asset_u = str(asset or "").upper().strip()
    with _cache_lock:
        rec = _last_verdict_by_asset.get(asset_u) or _last_verdict_by_asset.get("__ALL__")
        if not rec:
            return None
        out = dict(rec)
    out["age_s"] = max(0, int(time.time() - float(out.get("ts") or time.time())))
    return out


def _load_gemini_keys() -> List[str]:
    """Collect deduplicated Gemini API keys from .env (falling back to OS env only if .env is absent)."""
    raw_parts: List[str] = []
    try:
        from pathlib import Path
        from dotenv import dotenv_values
        env_file = Path(__file__).resolve().parents[2] / ".env"
        if env_file.exists():
            ev = dotenv_values(env_file)
            for name in ("GEMINI_PAID_API_KEYS", "GEMINI_API_KEYS", "GEMINI_API_KEY", "DEFAULT_GEMINI_KEY"):
                if ev.get(name):
                    raw_parts.append(str(ev.get(name)))
    except Exception:
        pass
    if not raw_parts:
        for name in ("GEMINI_PAID_API_KEYS", "GEMINI_API_KEYS", "GEMINI_API_KEY", "DEFAULT_GEMINI_KEY"):
            if os.getenv(name):
                raw_parts.append(str(os.getenv(name)))
    keys: List[str] = []
    for part in raw_parts:
        for k in str(part or "").split(","):
            k = k.strip()
            if k and k not in keys and k not in _dead_keys:
                keys.append(k)
    return keys


def _format_recent_1m_candles(candles_1m: Any, n: int = 8) -> str:
    """Compact OHLC + wick profile of the last N 1-minute candles."""
    if candles_1m is None:
        return "unavailable"
    try:
        if hasattr(candles_1m, "empty") and candles_1m.empty:
            return "unavailable"
        tail = candles_1m.tail(n) if hasattr(candles_1m, "tail") else list(candles_1m)[-n:]
        rows: List[str] = []
        if hasattr(tail, "iterrows"):
            it = [row for _, row in tail.iterrows()]
        else:
            it = list(tail)
        for idx, row in enumerate(it, 1):
            o = float(row.get("open", 0) or 0)
            h = float(row.get("high", 0) or 0)
            l = float(row.get("low", 0) or 0)
            c = float(row.get("close", 0) or 0)
            v = float(row.get("volume", 0) or 0)
            rng = max(1e-9, h - l)
            body_pct = abs(c - o) / rng * 100.0
            uw_pct = (h - max(o, c)) / rng * 100.0
            lw_pct = (min(o, c) - l) / rng * 100.0
            chg_pct = ((c - o) / o * 100.0) if o > 0 else 0.0
            color = "G" if c >= o else "R"
            rows.append(
                f"m-{len(it)-idx}: {color} O={o:.2f} H={h:.2f} L={l:.2f} C={c:.2f} "
                f"({chg_pct:+.3f}% body={body_pct:.0f}% UW={uw_pct:.0f}% LW={lw_pct:.0f}% vol={v:.1f})"
            )
        return "\n".join(rows) if rows else "unavailable"
    except Exception:
        return "unavailable"


def _parse_json_response(text: str) -> Optional[Dict[str, Any]]:
    raw = str(text or "").strip()
    if not raw:
        return None
    if raw.startswith("```"):
        lines = raw.splitlines()
        raw = "\n".join(line for line in lines if not line.strip().startswith("```")).strip()
    try:
        return json.loads(raw)
    except Exception:
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(raw[start : end + 1])
            except Exception:
                return None
    return None


def _call_gemini_model(model_name: str, prompt: str, keys: List[str], timeout_s: float) -> Optional[Dict[str, Any]]:
    """Try up to 3 ordered keys for a given Gemini model and return parsed JSON + telemetry."""
    try:
        from backend.btc.gemini_quota import order_keys, record_rate_limit, record_success
    except Exception:
        order_keys = lambda ks, _m: ks
        record_rate_limit = None
        record_success = None

    with _cache_lock:
        _dead_snapshot = set(_dead_keys)
    ordered = [k for k in order_keys(keys, model_name) if k not in _dead_snapshot][:8]
    if not ordered:
        return None

    gen_cfg: Dict[str, Any] = {
        "temperature": 0.1,
        "maxOutputTokens": 1024,
        "responseMimeType": "application/json",
    }
    if "lite" not in model_name.lower():
        gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": gen_cfg,
    }

    for k in ordered:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={k}"
        t0 = time.time()
        try:
            resp = _GEMINI_SESSION.post(url, json=payload, timeout=timeout_s)
            latency_ms = round((time.time() - t0) * 1000.0, 1)
            if resp.status_code == 200:
                if record_success:
                    try:
                        record_success(k, model_name)
                    except Exception:
                        pass
                body = resp.json()
                parts = body.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = ""
                for p in parts:
                    if isinstance(p, dict) and p.get("text") and not p.get("thought"):
                        text = p["text"]
                if not text and parts:
                    text = parts[-1].get("text", "")
                parsed = _parse_json_response(text)
                if parsed and str(parsed.get("decision", "")).upper() in ("APPROVE", "VETO"):
                    parsed["_model"] = model_name
                    parsed["_latency_ms"] = latency_ms
                    return parsed
                logger.warning(f"[GeminiFinalVeto] {model_name} unparseable JSON ({latency_ms}ms): {str(text)[:160]}")
                continue
            elif resp.status_code in (401, 403):
                with _cache_lock:
                    _dead_keys.add(k)
                logger.warning(f"[GeminiFinalVeto] Key {k[:8]}... returned HTTP {resp.status_code} — quarantined from veto pool.")
                continue
            elif resp.status_code == 429:
                if record_rate_limit:
                    try:
                        record_rate_limit(k, model_name, resp.text)
                    except Exception:
                        pass
                logger.debug(f"[GeminiFinalVeto] {model_name} 429 rate-limited on key {k[:8]}...")
                continue
            elif resp.status_code == 503:
                with _cache_lock:
                    _model_cooldown_until[model_name] = time.time() + MODEL_COOLDOWN_S
                logger.info(f"[GeminiFinalVeto] {model_name} HTTP 503 ({latency_ms}ms) — cooling down {int(MODEL_COOLDOWN_S)}s, advancing ladder.")
                # 503 is model-wide high demand; advance immediately to next tier in ladder
                break
            else:
                logger.warning(f"[GeminiFinalVeto] {model_name} HTTP {resp.status_code}: {resp.text[:160]}")
                continue
        except requests.Timeout:
            with _cache_lock:
                _model_cooldown_until[model_name] = time.time() + MODEL_COOLDOWN_S
            logger.info(f"[GeminiFinalVeto] {model_name} timed out after {timeout_s:.1f}s — cooling down {int(MODEL_COOLDOWN_S)}s, advancing ladder.")
            break
        except Exception as e:
            logger.debug(f"[GeminiFinalVeto] {model_name} request error: {e}")
            continue
    return None


def evaluate_gemini_final_veto(
    *,
    asset: str,
    interval_id: str,
    side: str,
    spot_price: float,
    strike_price: float,
    sec_elapsed: float,
    kalshi_ask: float,
    kalshi_bid: float = 0.0,
    emp_p_true: float = 0.0,
    emp_edge_cents: float = 0.0,
    emp_confluence: Optional[Dict[str, Any]] = None,
    pa_reason: str = "",
    okx_reason: str = "",
    candles_1m: Any = None,
) -> Dict[str, Any]:
    """
    Final LLM Veto check on confirmed directional 15M candidates.

    Returns dict:
      {
        "allowed": bool,
        "decision": "APPROVE" | "VETO" | "FAILOPEN",
        "confidence": float,
        "model": str,
        "reason": str,
        "latency_ms": float,
        "cached": bool,
      }
    """
    if not VETO_ENABLED:
        return {
            "allowed": True,
            "decision": "FAILOPEN",
            "confidence": 0.0,
            "model": "disabled",
            "reason": "Gemini final veto disabled by env",
            "latency_ms": 0.0,
            "cached": False,
        }

    side_u = str(side or "").upper().strip()
    asset_u = str(asset or "").upper().strip()
    cache_key = f"{asset_u}:{interval_id}:{side_u}"

    # Fast cache check
    now = time.time()
    with _cache_lock:
        entry = _verdict_cache.get(cache_key)
        if entry and now < entry["expires_at"]:
            res = dict(entry["result"])
            res["cached"] = True
            return res
        lock = _inflight_locks.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _inflight_locks[cache_key] = lock

    # Singleflight per (asset, interval_id, side) so multi-user broadcasts only call Gemini ONCE
    with lock:
        now = time.time()
        with _cache_lock:
            entry = _verdict_cache.get(cache_key)
            if entry and now < entry["expires_at"]:
                res = dict(entry["result"])
                res["cached"] = True
                return res

        keys = _load_gemini_keys()
        if not keys:
            return {
                "allowed": True,
                "decision": "FAILOPEN",
                "confidence": 0.0,
                "model": "no_keys",
                "reason": "No Gemini API keys configured (fail-open)",
                "latency_ms": 0.0,
                "cached": False,
            }

        delta_usd = float(spot_price) - float(strike_price)
        delta_pct = (delta_usd / float(strike_price) * 100.0) if strike_price > 0 else 0.0
        sec_left = max(0, int(900 - float(sec_elapsed)))
        conf_dict = emp_confluence if isinstance(emp_confluence, dict) else {}
        roc_15m = float(conf_dict.get("roc_15m", 0.0) or 0.0)
        roc_60m = float(conf_dict.get("roc_60m", 0.0) or 0.0)
        candle_str = _format_recent_1m_candles(candles_1m, n=8)
        contract_rule = "spot >= strike at expiry" if side_u == "YES" else "spot < strike at expiry"
        _news_items = _get_cached_news_headlines(max_items=6)
        _news_block = "\n".join(f"  - {h}" for h in _news_items) if _news_items else "  - none available"
        _p15h = float(conf_dict.get("p15_high", 0.0) or 0.0)
        _p15l = float(conf_dict.get("p15_low", 0.0) or 0.0)
        _p15_st = str(conf_dict.get("p15_status", "INSIDE_RANGE"))
        _p15_pen = float(conf_dict.get("p15_pen_bps", 0.0) or 0.0)
        _p15_rvol = float(conf_dict.get("rvol", 1.0) or 1.0)
        _p15_line = (
            f"P15H=${_p15h:,.2f}, P15L=${_p15l:,.2f} | Status={_p15_st} (penetration={_p15_pen:+.1f}bps, RVOL={_p15_rvol:.2f}x)"
            if (_p15h > 0 and _p15l > 0)
            else f"Status={_p15_st} (RVOL={_p15_rvol:.2f}x)"
        )

        prompt = (
            f"You are the Chief Risk Officer Final Veto Gate for a Kalshi 15-minute {asset_u} binary contract.\n"
            f"Proposed Trade: BUY {side_u} (wins if {contract_rule}) on {interval_id}\n"
            f"Timing: {int(sec_elapsed)}s elapsed / {sec_left}s remaining in 15m candle\n"
            f"Spot: ${spot_price:,.2f} vs Strike: ${strike_price:,.2f} (Delta: {delta_usd:+,.2f} / {delta_pct:+.3f}%)\n"
            f"Kalshi Quote: Ask=${kalshi_ask:.2f}, Bid=${kalshi_bid:.2f}\n"
            f"Quant Model (Empirical15M v2.1): Calibrated Win Prob={emp_p_true:.1f}%, Edge={emp_edge_cents:+.1f}c | "
            f"ROC15m={roc_15m:+.2f}%, ROC60m={roc_60m:+.2f}%\n"
            f"P15H/P15L Microstructure: {_p15_line}\n"
            f"Confluence: {json.dumps(conf_dict, default=str)}\n"
            f"1m Price Action Gate: {pa_reason or 'passed'}\n"
            f"OKX Perp Flow Gate: {okx_reason or 'aligned'}\n"
            f"Live Crypto Market Headlines (cached 5m):\n{_news_block}\n"
            f"Last 8 1-minute candles (oldest -> newest):\n{candle_str}\n\n"
            f"RULES:\n"
            f"1. This setup ALREADY passed quantitative positive-EV, 1H macro trend, 1m PA, and OKX perp checks.\n"
            f"2. APPROVE by default unless you see a CLEAR structural or breaking-news trap:\n"
            f"   - Violent exhaustion/rejection wick (>55% opposing wick) on the latest 1-2 candles directly against {side_u}\n"
            f"   - Sharp V-reversal in the last 2 candles snapping price back toward/across strike against {side_u}\n"
            f"   - Spot is barely past strike (<0.05%) while momentum is actively fading against {side_u}\n"
            f"   - Shallow 0-8bps UNCONFIRMED_WICK_SWEEP at P15H/P15L rejecting back inside the prior 15m range\n"
            f"   - Severe breaking news catalyst directly opposing {side_u} (e.g., active liquidation crash/panic against YES, or sudden bullish shock against NO)\n"
            f"3. Do NOT veto healthy pullbacks/retests after a CONFIRMED_1M_BODY_BREAK or POWER_BREAK past P15H/P15L (81-89% continuation WR in M5-M10).\n"
            f'Return ONLY valid JSON: {{"decision":"APPROVE"|"VETO","confidence":0-100,"reason":"concise <=20 words"}}'
        )

        # Ordered Flash/Reasoning ladder with 2-minute 503/timeout cooldown + 10s total budget
        parsed = None
        _deadline = time.monotonic() + VETO_MAX_TOTAL_BUDGET_S
        _now_cd = time.time()
        with _cache_lock:
            _active_tiers = [
                (m, t) for m, t in VETO_MODEL_LADDER
                if float(_model_cooldown_until.get(m, 0.0)) <= _now_cd
            ]
        if not _active_tiers:
            # Always keep the primary verified tier active if every tier recently cooled down
            _active_tiers = [VETO_MODEL_LADDER[0]]
        for _model_name, _timeout_s in _active_tiers:
            _rem = _deadline - time.monotonic()
            if _rem < 0.8:
                break
            parsed = _call_gemini_model(_model_name, prompt, keys, timeout_s=min(_timeout_s, _rem))
            if parsed is not None:
                break

        if parsed is None:
            _ladder_label = "->".join(m for m, _ in VETO_MODEL_LADDER)
            result = {
                "allowed": True,
                "decision": "FAILOPEN",
                "confidence": 0.0,
                "model": f"{_ladder_label}(unavailable)",
                "reason": "Gemini Flash/Hydrogen veto tiers unavailable — fail-open",
                "latency_ms": 0.0,
                "cached": False,
            }
            ttl = FAILOPEN_CACHE_TTL_S
        else:
            dec = str(parsed.get("decision", "APPROVE")).upper().strip()
            conf = float(parsed.get("confidence", 70.0) or 70.0)
            reason = str(parsed.get("reason", "")).strip()[:180]
            model_used = str(parsed.get("_model", VETO_MODEL_LADDER[0][0]))
            lat_ms = float(parsed.get("_latency_ms", 0.0) or 0.0)
            # Only block on high-conviction VETO (>= 65% confidence)
            allowed = not (dec == "VETO" and conf >= 65.0)
            result = {
                "allowed": allowed,
                "decision": dec,
                "confidence": conf,
                "model": model_used,
                "reason": reason,
                "latency_ms": lat_ms,
                "cached": False,
            }
            ttl = VETO_CACHE_TTL_S if not allowed else APPROVE_CACHE_TTL_S

        with _cache_lock:
            _now_ts = time.time()
            if len(_verdict_cache) > 64:
                # P0-18 fix: evict only expired verdict entries; NEVER wipe active _inflight_locks!
                _expired = [k for k, v in _verdict_cache.items() if float(v.get("expires_at", 0.0)) <= _now_ts]
                for _ek in _expired:
                    _verdict_cache.pop(_ek, None)
                if len(_verdict_cache) > 64:
                    for _ok in sorted(_verdict_cache, key=lambda k: float(_verdict_cache[k].get("expires_at", 0.0)))[:32]:
                        _verdict_cache.pop(_ok, None)
                # Only prune unlocked inflight locks that are no longer in verdict cache
                if len(_inflight_locks) > 128:
                    for _lk_k, _lk_obj in list(_inflight_locks.items()):
                        if _lk_k != cache_key and _lk_k not in _verdict_cache and not _lk_obj.locked():
                            _inflight_locks.pop(_lk_k, None)
            _verdict_cache[cache_key] = {
                "result": dict(result),
                "expires_at": _now_ts + ttl,
            }
            _snap = dict(result)
            _snap["asset"] = asset_u
            _snap["side"] = side_u
            _snap["interval_id"] = str(interval_id)
            _snap["ts"] = _now_ts
            _last_verdict_by_asset[asset_u] = _snap
            _last_verdict_by_asset["__ALL__"] = _snap

        return result
