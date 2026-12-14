"""
Entry rules + log-only edge model (audit item #4, Oct 26 2026).

WHY
  The bot's confidence % carries no information beyond the contract price: on 1,894
  deduplicated signals (Sep 23 - Oct 26) it scored worse than a flat guess, and with the
  price known its weight was ~0. A walk-forward test of a data-fitted edge gate cut losses
  mostly by trading less, not by picking better trades. The one pattern that held in both
  halves of the data was simple: BTC contracts priced 30c or more.

WHAT THIS MODULE DOES
  1. ENTRY RULES (enforced): only trade the allowed assets, within the configured entry
     price band (including sniper floor and chop deadzone corridor when applicable). Both live
     in backend/data/entry_rules.json (created with defaults, re-read whenever the file
     changes, so no restart is needed to adjust them):
         {"enabled": true, "allowed_assets": ["BTC"], "min_entry_price": 0.45,
          "max_entry_price": 0.70, "sniper_authorized_floor": 0.30,
          "chop_deadzone_floor": 0.45, "chop_deadzone_ceiling": 0.51}
  2. EDGE MODEL (active entry gate): per-contract edge after fees estimated as asset effect
     + price-band effect, fitted on settled bot trades (time-weighted, shrunk toward zero).
     Each placed trade records the model verdict ("edge_model"), every refit writes a
     7-day scorecard to backend/data/edge_model.json, and entries with non-positive
     predicted net edge are blocked when a fitted model is available.
"""
import collections
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple
try:
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:
    _ET = timezone(timedelta(hours=-5))

logger = logging.getLogger(__name__)

# ── Settings ────────────────────────────────────────────────────────────────────────
DEFAULT_RULES = {
    "enabled": True,
    "allowed_assets": ["BTC"],
    "min_entry_price": 0.25,
    "max_entry_price": 0.68,
    "sniper_authorized_floor": 0.25,
    "chop_deadzone_floor": 0.45,
    "chop_deadzone_ceiling": 0.51,
}

HALF_LIFE_DAYS = 7.0       # older settled trades count less (weight halves every 7 days)
SHRINK_K = 60.0            # pseudo-trades of "zero edge" added to every estimate
WINDOW_DAYS = 30           # only trades from the last 30 days are used
REFIT_EVERY_SECONDS = 6 * 3600
SCORECARD_DAYS = 7
EXCLUDED_STYLES = {"MANUAL_KALSHI", "SPORTS_MANUAL", "SPORTS_COMBO"}

_ASSET_RE = re.compile(r"^KX([A-Z]+?)15M-")

_rules_cache: Dict[str, Any] = {"mtime": None, "rules": dict(DEFAULT_RULES)}
_model_cache: Dict[str, Any] = {"mtime": None, "model": None}
_refit_lock = threading.Lock()
_refit_running = False


def _data_dir() -> str:
    from backend.database.models import DATA_DIR
    return os.path.abspath(DATA_DIR)


def _rules_path() -> str:
    return os.path.join(_data_dir(), "entry_rules.json")


def _model_path() -> str:
    return os.path.join(_data_dir(), "edge_model.json")


def _fee(price: float) -> float:
    try:
        from backend.btc.fees import kalshi_order_fee
        return kalshi_order_fee(price, 1)
    except Exception:
        raw = 0.07 * price * (1.0 - price)
        return math.ceil(round(raw * 100.0, 6)) / 100.0 if raw > 0 else 0.0


def asset_of(ticker: str) -> Optional[str]:
    m = _ASSET_RE.match(str(ticker or "").upper())
    return m.group(1) if m else None


def price_band(price: float) -> str:
    p = float(price)
    if p < 0.30:
        return "<30"
    if p < 0.50:
        return "30-50"
    if p < 0.70:
        return "50-70"
    if p < 0.85:
        return "70-85"
    return "85+"


# ── 1. Entry rules (enforced) ───────────────────────────────────────────────────────
def get_rules() -> Dict[str, Any]:
    path = _rules_path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_RULES, f, indent=2)
            mtime = os.path.getmtime(path)
        except OSError:
            return dict(DEFAULT_RULES)
    if _rules_cache["mtime"] != mtime:
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            rules = dict(DEFAULT_RULES)
            rules["enabled"] = bool(raw.get("enabled", True))
            rules["allowed_assets"] = [str(a).upper().strip() for a in (raw.get("allowed_assets") or []) if str(a).strip()]
            rules["min_entry_price"] = min(0.99, max(0.0, float(raw.get("min_entry_price", 0.45))))
            rules["max_entry_price"] = min(0.99, max(0.01, float(raw.get("max_entry_price", 0.68))))
            rules["sniper_authorized_floor"] = min(0.99, max(0.01, float(raw.get("sniper_authorized_floor", 0.30))))
            rules["chop_deadzone_floor"] = min(0.99, max(0.01, float(raw.get("chop_deadzone_floor", 0.45))))
            rules["chop_deadzone_ceiling"] = min(0.99, max(rules["chop_deadzone_floor"], float(raw.get("chop_deadzone_ceiling", 0.51))))
            # The edge model only blocks trades if this is explicitly true (audit Dec 14: its own
            # 7-day scorecard showed allowed trades doing worse than blocked ones).
            rules["edge_model_enforce"] = bool(raw.get("edge_model_enforce", False))
            _rules_cache.update(mtime=mtime, rules=rules)
            logger.info(f"[EntryRules] Loaded {rules}")
        except Exception as e:
            # A broken edit must not silently remove the protection: keep the last good rules.
            logger.error(f"[EntryRules] Could not read {path}: {e}. Keeping {_rules_cache['rules']}")
    return dict(_rules_cache["rules"])


def check_entry_rules(
    ticker: str,
    price: float,
    is_sniper: bool = False,
    is_chop: bool = False,
    allowed_assets_override: Optional[list] = None,
) -> Tuple[bool, str]:
    """(allowed, reason). Applies to automated entries on 15-minute crypto/forex markets."""
    rules = get_rules()
    if not rules.get("enabled", True):
        return True, ""
    asset = asset_of(ticker)
    if asset is None:
        return True, ""  # not a 15-minute market; these rules don't cover it
    allowed = (
        [str(a).upper().strip() for a in allowed_assets_override if str(a).strip()]
        if allowed_assets_override is not None
        else (rules.get("allowed_assets") or [])
    )
    if allowed and asset not in allowed:
        return False, f"{asset} is not in the allowed assets ({', '.join(allowed)})"
    try:
        p = float(price)
    except (TypeError, ValueError):
        return False, "entry price unknown"
    min_p = float(rules.get("min_entry_price", 0.0) or 0.0)
    max_p = float(rules.get("max_entry_price", 0.68) or 0.68)
    if is_sniper:
        sniper_floor = float(rules.get("sniper_authorized_floor", min_p) or min_p)
        min_p = min(min_p, sniper_floor)
    if is_chop:
        chop_floor = float(rules.get("chop_deadzone_floor", 0.45) or 0.45)
        chop_ceil = float(rules.get("chop_deadzone_ceiling", 0.51) or 0.51)
        if chop_floor <= p <= chop_ceil:
            return False, f"chop entry {p * 100:.0f}c falls inside the {chop_floor * 100:.0f}c-{chop_ceil * 100:.0f}c chop deadzone"
    if p < min_p:
        return False, f"entry {p * 100:.0f}c is below the {min_p * 100:.0f}c minimum"
    if p > max_p:
        return False, f"entry {p * 100:.0f}c exceeds the {max_p * 100:.0f}c max fill cap"
    return True, ""


# ── 2. Edge model (log-only) ────────────────────────────────────────────────────────
def _to_dt(v) -> Optional[datetime]:
    """Trade timestamps come as ISO (with offset or Z), 'YYYY-MM-DD hh:mm:ss AM ET' or epoch."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        return datetime.fromtimestamp(x / 1000.0 if x > 1e11 else x, _ET)
    s = str(v).strip()
    try:
        return datetime.fromtimestamp(float(s), _ET)
    except ValueError:
        pass
    s = s.replace(" ET", "").replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d %I:%M:%S %p", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)
            return d.replace(tzinfo=_ET) if d.tzinfo is None else d
        except ValueError:
            continue
    return None


def _load_results() -> Dict[str, str]:
    try:
        with open(os.path.join(_data_dir(), "market_results.json"), "r") as f:
            return {k: v for k, v in (json.load(f) or {}).items() if v in ("YES", "NO")}
    except (OSError, ValueError):
        return {}


def _settled_signals(since: datetime) -> list:
    """One observation per (market, side): bot trades only, outcome = how the market settled."""
    from backend.database.models import DB_PATH
    results = _load_results()
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10.0)
    try:
        rows = conn.execute(
            "SELECT ticker, side, entry_price, trading_style, timestamp, raw_json FROM trades").fetchall()
    finally:
        conn.close()
    groups = collections.defaultdict(list)
    active_assets = set(get_rules().get("allowed_assets") or ["BTC"])
    for ticker, side, entry, style, ts, raw in rows:
        if str(style or "") in EXCLUDED_STYLES:
            continue
        side = str(side or "").upper()
        out = results.get(ticker)
        asset = asset_of(ticker)
        if not out or side not in ("YES", "NO") or asset is None:
            continue
        # P2-1: Exclude retired/inactive assets (SOL/GOLD/NDQ/Forex) from polluting active band_fx fit
        if active_assets and asset not in active_assets:
            continue
        try:
            e = float(entry)
        except (TypeError, ValueError):
            continue
        if not 0.01 <= e <= 0.99:
            continue
        t = _to_dt(ts)
        if t is None or t < since:
            continue
        em = None
        if raw:
            try:
                em = (json.loads(raw) or {}).get("edge_model")
            except ValueError:
                em = None
        groups[(ticker, side)].append((t, e, out == side, em))
    obs = []
    for (ticker, side), v in groups.items():
        t = min(x[0] for x in v)
        price = sum(x[1] for x in v) / len(v)
        em = next((x[3] for x in v if isinstance(x[3], dict)), None)
        obs.append({"ticker": ticker, "asset": asset_of(ticker), "band": price_band(price),
                    "price": price, "win": bool(v[0][2]), "t": t, "edge_model": em})
    return obs


def fit(now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(_ET)
    obs = [o for o in _settled_signals(now - timedelta(days=WINDOW_DAYS)) if o["t"] < now]
    for o in obs:
        o["w"] = 0.5 ** (max(0.0, (now - o["t"]).total_seconds()) / 86400.0 / HALF_LIFE_DAYS)
    asset_fx: Dict[str, float] = {}
    band_fx: Dict[str, float] = {}
    for _ in range(5):  # backfit the two additive effects, each shrunk toward zero
        s, w = collections.defaultdict(float), collections.defaultdict(float)
        for o in obs:
            s[o["band"]] += o["w"] * (o["win"] - o["price"] - asset_fx.get(o["asset"], 0.0))
            w[o["band"]] += o["w"]
        band_fx = {k: s[k] / (w[k] + SHRINK_K) for k in s}
        s, w = collections.defaultdict(float), collections.defaultdict(float)
        for o in obs:
            s[o["asset"]] += o["w"] * (o["win"] - o["price"] - band_fx.get(o["band"], 0.0))
            w[o["asset"]] += o["w"]
        asset_fx = {k: s[k] / (w[k] + SHRINK_K) for k in s}
    model = {
        "fitted_at": now.isoformat(),
        "settings": {"half_life_days": HALF_LIFE_DAYS, "shrink_k": SHRINK_K, "window_days": WINDOW_DAYS},
        "n_signals": len(obs),
        "n_by_asset": dict(collections.Counter(o["asset"] for o in obs)),
        "asset_effect": {k: round(v, 5) for k, v in asset_fx.items()},
        "band_effect": {k: round(v, 5) for k, v in band_fx.items()},
        "scorecard": _scorecard(obs, now),
    }
    return model


def _scorecard(obs: list, now: datetime) -> Dict[str, Any]:
    """For trades placed in the last SCORECARD_DAYS that recorded a log-only verdict: realized
    per-contract edge after fees (held to settlement) of 'would allow' vs 'would block'."""
    since = now - timedelta(days=SCORECARD_DAYS)
    buckets = {"would_allow": [], "would_block": []}
    for o in obs:
        em = o.get("edge_model")
        if o["t"] < since or not isinstance(em, dict) or "would_allow" not in em:
            continue
        realized = (1.0 if o["win"] else 0.0) - o["price"] - _fee(o["price"])
        buckets["would_allow" if em["would_allow"] else "would_block"].append(realized)
    card = {"days": SCORECARD_DAYS}
    for k, v in buckets.items():
        card[k] = {"n": len(v), "avg_edge_cents": round(100.0 * sum(v) / len(v), 2) if v else None}
    a, b = card["would_allow"]["avg_edge_cents"], card["would_block"]["avg_edge_cents"]
    card["model_adds_value"] = (a is not None and b is not None and a > b) if (a is not None and b is not None) else None
    return card


def _save_model(model: Dict[str, Any]) -> None:
    path = _model_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(model, f, indent=2)
    os.replace(tmp, path)


def _refit_worker() -> None:
    global _refit_running
    try:
        model = fit()
        _save_model(model)
        sc = model.get("scorecard") or {}
        logger.info(
            f"[EdgeModel] Refit on {model['n_signals']} settled signals. Asset effects (c): "
            f"{ {k: round(v * 100, 1) for k, v in model['asset_effect'].items()} } | band effects (c): "
            f"{ {k: round(v * 100, 1) for k, v in model['band_effect'].items()} } | "
            f"last {sc.get('days')}d log-only scorecard: would-allow {sc.get('would_allow')}, "
            f"would-block {sc.get('would_block')}, model adds value: {sc.get('model_adds_value')}")
    except Exception as e:
        logger.warning(f"[EdgeModel] Refit failed: {e}")
    finally:
        with _refit_lock:
            _refit_running = False


def maybe_refit_async() -> None:
    """Cheap to call often: starts a background refit when the saved model is older than
    REFIT_EVERY_SECONDS (or missing). Never blocks the trading loop."""
    global _refit_running
    try:
        age = time.time() - os.path.getmtime(_model_path())
    except OSError:
        age = float("inf")
    if age < REFIT_EVERY_SECONDS:
        return
    with _refit_lock:
        if _refit_running:
            return
        _refit_running = True
    threading.Thread(target=_refit_worker, name="edge-model-refit", daemon=True).start()


def _get_model() -> Optional[Dict[str, Any]]:
    path = _model_path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    if _model_cache["mtime"] != mtime:
        try:
            with open(path, "r", encoding="utf-8") as f:
                _model_cache.update(mtime=mtime, model=json.load(f))
        except (OSError, ValueError):
            return _model_cache["model"]
    return _model_cache["model"]


def shadow_evaluate(ticker: str, side: str, price: float, min_edge_cents: float = 0.0) -> Dict[str, Any]:
    """Evaluate expected net edge for this entry using the fitted asset/price-band model."""
    maybe_refit_async()
    model = _get_model()
    out: Dict[str, Any] = {"mode": "enforced"}
    try:
        p = float(price)
        asset = asset_of(ticker)
        if model is None or asset is None:
            out.update(available=False)
            return out
        a = float((model.get("asset_effect") or {}).get(asset, 0.0))
        b = float((model.get("band_effect") or {}).get(price_band(p), 0.0))
        net = a + b - _fee(p)
        allowed = bool(net * 100 > float(min_edge_cents or 0.0))
        out.update(available=True, asset=asset, band=price_band(p), price=round(p, 4),
                   asset_effect_cents=round(a * 100, 2), band_effect_cents=round(b * 100, 2),
                   fee_cents=round(_fee(p) * 100, 2), net_edge_cents=round(net * 100, 2),
                   calibrated_win_prob=round(min(0.99, max(0.01, p + a + b)), 4),
                   would_allow=allowed,
                   allowed=allowed,
                   model_fitted_at=model.get("fitted_at"))
    except Exception as e:
        out.update(available=False, error=str(e))
    return out


def check_edge_gate(ticker: str, side: str, price: float, min_edge_cents: float = 0.0) -> Tuple[bool, str, Dict[str, Any]]:
    """Entry gate powered by edge_model. LOG-ONLY unless entry_rules.json sets
    "edge_model_enforce": true - turn that on only once the scorecard in edge_model.json
    shows "model_adds_value": true over several weeks."""
    verdict = shadow_evaluate(ticker, side, price, min_edge_cents=min_edge_cents)
    if not get_rules().get("edge_model_enforce", False):
        if verdict.get("available") and not verdict.get("would_allow", False):
            logger.debug(f"[EdgeModel] log-only: would have blocked {ticker} {side} @ {float(price):.2f} "
                         f"(net_edge={verdict.get('net_edge_cents')}c)")
        return True, "", verdict
    if verdict.get("available") and not verdict.get("would_allow", False):
        net_c = verdict.get("net_edge_cents")
        req_c = float(min_edge_cents or 0.0)
        return (
            False,
            f"edge_model blocked {verdict.get('asset')} {verdict.get('band')} @ {float(price)*100:.0f}c "
            f"(net_edge={net_c}c <= {req_c:.1f}c)",
            verdict,
        )
    return True, "", verdict
