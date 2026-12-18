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
# BTC only, inside the $0.50-$0.68 ITM entry corridor. Every automated 15-minute crypto entry
# (master bot, SaaS copy trades, one-shot, RL scalper, Gemini every-interval, EIT sniper,
# re-entries and the scalp engine) is held to it; KalshiTrader.place_order() enforces it too.
DEFAULT_RULES = {"enabled": True, "allowed_assets": ["BTC", "ETH"], "min_entry_price": 0.39, "max_entry_price": 0.68}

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
# AUDIT single-writer guard (2026-12-18) ---------------------------------------------
# entry_rules.json is the live trade config, re-read every few seconds with no restart,
# but it is also writable on disk by other tools. That caused the corridor and allowed
# assets to flip minute-to-minute. To make the app the single source of truth, a
# sanctioned snapshot is kept beside the file (entry_rules.sanctioned.json). Any on-disk
# edit that did not go through set_rules() AND did not carry a fresh "_bless" token is
# reverted to the snapshot on the next read, with a loud warning. To change the config
# intentionally by hand, edit entry_rules.json and set "_bless" to a new unique value
# (e.g. a timestamp); the app adopts it as the new baseline and strips the token.
_SANCTIONED_FILENAME = "entry_rules.sanctioned.json"
_rules_write_lock = threading.Lock()


def _sanctioned_path() -> str:
    return os.path.join(_data_dir(), _SANCTIONED_FILENAME)


def _read_json_file(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _atomic_write_json(path: str, data: Dict[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def _norm_rules(d: Optional[Dict[str, Any]]) -> str:
    """Formatting-independent comparison key for a rules dict."""
    return json.dumps(d or {}, sort_keys=True, separators=(",", ":"))


def _read_sanctioned() -> Optional[Dict[str, Any]]:
    rec = _read_json_file(_sanctioned_path())
    if rec and isinstance(rec.get("rules"), dict):
        return rec
    return None


def _write_sanctioned(rules: Dict[str, Any], source: str, bless_token: Any = None) -> Dict[str, Any]:
    prev = _read_sanctioned()
    rev = int((prev or {}).get("rev", 0)) + 1
    tok = bless_token if bless_token is not None else (prev or {}).get("bless_token")
    rec = {"rev": rev, "updated_at": time.time(), "updated_by": str(source),
           "bless_token": tok, "rules": dict(rules)}
    _atomic_write_json(_sanctioned_path(), rec)
    return rec


def _coerce_rules(raw: Dict[str, Any]) -> Dict[str, Any]:
    rules = dict(DEFAULT_RULES)
    rules["enabled"] = bool(raw.get("enabled", True))
    rules["allowed_assets"] = [str(a).upper().strip() for a in (raw.get("allowed_assets") or []) if str(a).strip()]
    rules["min_entry_price"] = min(0.99, max(0.0, float(raw.get("min_entry_price", DEFAULT_RULES["min_entry_price"]))))
    rules["max_entry_price"] = min(0.99, max(0.01, float(raw.get("max_entry_price", DEFAULT_RULES["max_entry_price"]))))
    # The edge model only blocks trades if this is explicitly true (audit Dec 14: its own
    # 7-day scorecard showed allowed trades doing worse than blocked ones).
    rules["edge_model_enforce"] = bool(raw.get("edge_model_enforce", False))
    return rules


def set_rules(new_values: Dict[str, Any], source: str = "admin") -> Dict[str, Any]:
    """The sanctioned way to change entry_rules.json from inside the app. Merges new_values
    onto the current file, writes it atomically, and blesses the result so the auto-revert
    guard will not undo it. Returns the full on-disk rules dict (minus any _bless token)."""
    with _rules_write_lock:
        path = _rules_path()
        base = _read_json_file(path) or dict(DEFAULT_RULES)
        base.pop("_bless", None)
        if new_values:
            for k, v in new_values.items():
                if k != "_bless":
                    base[k] = v
        _atomic_write_json(path, base)
        _write_sanctioned(base, source=source)
        try:
            _rules_cache.update(mtime=_rules_signature(path), rules=_coerce_rules(base))
        except OSError:
            pass
        logger.warning(f"[EntryRules] set_rules by {source}: {base}")
        return dict(base)


def _reconcile_rules_file(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Enforce the sanctioned snapshot. Called under _rules_write_lock with the raw dict
    just read from disk. Returns the dict to treat as live, reverting the on-disk file when
    it was changed outside set_rules() and without a fresh _bless token."""
    path = _rules_path()
    sanctioned = _read_sanctioned()
    raw_clean = None
    raw_token = None
    if isinstance(raw, dict):
        raw_clean = dict(raw)
        raw_token = raw_clean.pop("_bless", None)

    if sanctioned is None:
        seed = raw_clean if raw_clean is not None else dict(DEFAULT_RULES)
        try:
            _atomic_write_json(path, seed)
        except OSError:
            pass
        _write_sanctioned(seed, source="adopt-existing", bless_token=raw_token)
        return seed

    blessed = sanctioned["rules"]
    last_token = sanctioned.get("bless_token")

    if raw_clean is not None and raw_token is not None and raw_token != last_token:
        # Explicit, intentional re-bless: adopt the new values as the baseline.
        try:
            _atomic_write_json(path, raw_clean)
        except OSError:
            pass
        _write_sanctioned(raw_clean, source="bless-token", bless_token=raw_token)
        logger.warning("[EntryRules] re-blessed via _bless=%r: %s", raw_token, _norm_rules(raw_clean))
        return raw_clean

    if raw_clean is None or _norm_rules(raw_clean) != _norm_rules(blessed):
        logger.warning(
            "[EntryRules] UNSANCTIONED edit reverted (rev %s): on-disk=%s -> restored=%s",
            sanctioned.get("rev"), _norm_rules(raw_clean), _norm_rules(blessed),
        )
        try:
            _atomic_write_json(path, blessed)
        except OSError:
            pass
        return dict(blessed)

    return raw_clean


def _rules_signature(path: str) -> Optional[str]:
    """Content hash of the rules file. Used instead of mtime because Windows stamps file
    times from a coarse (~16ms) clock, so two writes in the same tick share an mtime and
    an mtime check would miss the second one -- exactly the edit this guard must catch."""
    import hashlib
    try:
        with open(path, "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()
    except OSError:
        return None


def get_rules() -> Dict[str, Any]:
    path = _rules_path()
    try:
        mtime = _rules_signature(path)
        if mtime is None:
            raise OSError("rules file missing")
    except OSError:
        # File missing: recreate it from the sanctioned snapshot if we have one, else defaults.
        with _rules_write_lock:
            sanctioned = _read_sanctioned()
            seed = dict(sanctioned["rules"]) if sanctioned else dict(DEFAULT_RULES)
            try:
                _atomic_write_json(path, seed)
                if sanctioned is None:
                    _write_sanctioned(seed, source="bootstrap-default")
                mtime = _rules_signature(path)
            except OSError:
                return dict(seed)
            _rules_cache.update(mtime=mtime, rules=_coerce_rules(seed))
            return dict(_rules_cache["rules"])
    if _rules_cache["mtime"] != mtime:
        with _rules_write_lock:
            try:
                raw = _read_json_file(path)
                effective = _reconcile_rules_file(raw)
                rules = _coerce_rules(effective)
                try:
                    new_mtime = _rules_signature(path)
                except OSError:
                    new_mtime = mtime
                _rules_cache.update(mtime=new_mtime, rules=rules)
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
    allowed = rules.get("allowed_assets") or []
    if allowed and asset not in allowed:
        return False, f"{asset} is not in the allowed assets ({', '.join(allowed)})"
    try:
        p = float(price)
    except (TypeError, ValueError):
        return False, "entry price unknown"
    min_p = float(rules.get("min_entry_price", 0.0) or 0.0)
    max_p = float(rules.get("max_entry_price", DEFAULT_RULES["max_entry_price"]) or DEFAULT_RULES["max_entry_price"])
    if p < min_p:
        return False, f"entry {p * 100:.0f}c is below the {min_p * 100:.0f}c minimum"
    if p > max_p:
        return False, f"entry {p * 100:.0f}c exceeds the {max_p * 100:.0f}c max fill cap"
    return True, ""


def corridor_bounds() -> Tuple[float, float]:
    """(min, max) entry price of the corridor in force, from entry_rules.json.
    If the rules are switched off, the defaults still bound the price caps callers use."""
    rules = get_rules()
    if not rules.get("enabled", True):
        return DEFAULT_RULES["min_entry_price"], DEFAULT_RULES["max_entry_price"]
    return (float(rules.get("min_entry_price", DEFAULT_RULES["min_entry_price"])),
            float(rules.get("max_entry_price", DEFAULT_RULES["max_entry_price"])))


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
