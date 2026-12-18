"""
No-blocks crypto mode (Dec 14).

When backend/data/entry_rules.json has "no_blocks": true:
  * Shadow AI never stands down on indicator / AI / timing rules. When its normal logic says PASS, the
    direction comes from indicator_vote() instead: a weighted read of spot-vs-strike, 5m/15m/30m/1h
    momentum, 1m EMA9 / Bollinger slope, 1h macro trend and RSI extremes.
  * The indicator, AI and timing vetoes in saas_broadcaster.py are skipped (each one logs "[NoBlocks] ignored ...").
  * Still enforced: the entry price limits (entry_rules.json min/max entry price), illiquid spread,
    account / balance / daily-limit checks, duplicate-order protection, and a hard stop in the last 15 seconds.

Turn it off by setting "no_blocks": false in entry_rules.json; everything goes back to the previous behaviour.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

_RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "entry_rules.json")
_cache: Dict[str, Any] = {"t": 0.0, "rules": {}}
_logged: Dict[str, float] = {}


def _rules() -> Dict[str, Any]:
    now = time.time()
    if now - _cache["t"] > 5.0:
        try:
            with open(_RULES_PATH, "r", encoding="utf-8") as f:
                _cache["rules"] = json.load(f) or {}
        except Exception:
            _cache["rules"] = {}
        _cache["t"] = now
    return _cache["rules"]


def is_enabled() -> bool:
    return bool(_rules().get("no_blocks", False))


def asset_model_choice(user, asset, default="") -> str:
    """Per-asset model: users.<asset>_model_choice (btc_/eth_) if set, else the account-wide model_choice."""
    try:
        u = user or {}
        v = str(u.get(f"{str(asset or '').lower()}_model_choice") or "").strip()
        return v or str(u.get("model_choice") or default or "").strip()
    except Exception:
        return str(default or "")


def shadow_only(asset=None, user=None, model_choice=None) -> bool:
    """Dec 15: when "shadow_only": true, every crypto trade must be Shadow AI's own YES/NO call.

    Per-asset exception: if this asset's selected model is a Gemini model AND Gemini is reachable, the
    Shadow-only lock is lifted for that asset only. Unreachable Gemini keeps the safe Shadow AI path."""
    base = bool(_rules().get("shadow_only", False))
    if not base:
        return False
    try:
        mc = model_choice if model_choice is not None else (asset_model_choice(user, asset) if (user is not None and asset) else "")
        if str(mc or "").strip().lower().startswith("gemini-decision"):
            return False  # decision-model-lift: the Decisions adapter handles its own failures (falls back to PASS)
        if str(mc or "").strip().lower().startswith("gemini"):
            from backend.btc.gemini_15m_gate import is_gemini_api_reachable
            if is_gemini_api_reachable():
                return False
    except Exception:
        pass
    return True


def price_limits() -> Tuple[float, float]:
    r = _rules()
    try:
        lo = float(r.get("min_entry_price", 0.39))
        hi = float(r.get("max_entry_price", 0.68))
    except (TypeError, ValueError):
        lo, hi = 0.39, 0.68
    return lo, hi


def bypass(label: str) -> bool:
    """Used at each broadcaster veto: returns True (skip the veto) when no-blocks mode is on."""
    if not is_enabled():
        return False
    now = time.time()
    if now - _logged.get(label, 0.0) > 60.0:
        _logged[label] = now
        logger.info(f"[NoBlocks] ignored {label}")
    return True


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _f(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _norm_price(v: Any) -> float:
    x = _f(v) or 0.0
    return x / 100.0 if x > 1.0 else x


def _exhaustion_thresholds(asset: str = "BTC") -> Tuple[float, float]:
    """Kalshi empirical exhaustion thresholds (roc_1h%, roc_15m%), tightened by per-asset 2-loss adaptive rule."""
    a_up = str(asset or "BTC").upper().strip()
    # KXETH15M calibration: ETH exhaustion cliff is 0.35% (0.25% fades lose -4.68c net on ETH); BTC is 0.20%/0.25%
    r60_t, r15_t = (0.35, 0.35) if a_up == "ETH" else (0.20, 0.25)
    try:
        from backend.btc.loss_analyzer import loss_analyzer
        for _lv in (loss_analyzer.get_loss_regime_vetoes(a_up) or []):
            if _lv.get("veto_type") == "STRICT_1H_EXHAUSTION_FADE":
                r60_t = min(r60_t, float(_lv.get("roc1h_threshold", 0.20) or 0.20))
                r15_t = min(r15_t, float(_lv.get("roc15m_threshold", 0.20) or 0.20))
                break
    except Exception:
        pass
    return r60_t, r15_t


def indicator_vote(
    spot: float,
    strike: float,
    yes_ask: Any = 0.0,
    no_ask: Any = 0.0,
    atr_15m: Any = 0.0,
    roc_5m: Any = None,
    roc_15m: Any = None,
    roc_30m: Any = None,
    roc_1h: Any = None,
    rsi_15m: Any = None,
    ema_9_slope: Any = None,
    bb_pctb_slope: Any = None,
    trend_1h_macro: Any = None,
    asset: str = "BTC",
    oi_delta_5m_pct: Any = None,
    oi_delta_15m_pct: Any = None,
    liq_dominant: Any = None,
    eth_btc_spread_15m: Any = None,
    peer_delta_pct: Any = None,
) -> Dict[str, Any]:
    """Pick YES or NO from the indicators. Returns PASS only when the chosen side's price is outside the limits."""
    spot_f, strike_f = _f(spot) or 0.0, _f(strike) or 0.0
    r15 = _f(roc_15m)
    r1h = _f(roc_1h)
    parts = []
    score = 0.0
    delta_pct = ((spot_f - strike_f) / strike_f * 100.0) if (spot_f > 0 and strike_f > 0) else 0.0
    atr_pct = ((_f(atr_15m) or 0.0) / strike_f * 100.0) if strike_f > 0 else 0.0
    # 1. Where price is vs the strike, scaled by volatility (this is what settles the contract)
    d = _clamp(delta_pct / max(0.02, 0.5 * atr_pct), -2.0, 2.0) * 1.5
    score += d
    parts.append(f"strike {delta_pct:+.3f}% ({d:+.2f})")
    # 2. Momentum (28,234-interval Kalshi calibration: mild <0.25% follows trend; >=0.25% 15m/1h mean-reverts)
    for name, val, scale, w in (("5m", roc_5m, 0.05, 1.0), ("30m", roc_30m, 0.15, 0.5)):
        v = _f(val)
        if v is None:
            continue
        s = _clamp(v / scale) * w
        score += s
        parts.append(f"{name} {v:+.3f}% ({s:+.2f})")
    _exh_15_cut = 0.35 if str(asset or "BTC").upper().strip() == "ETH" else 0.25
    if r15 is not None:
        if r15 >= _exh_15_cut:
            s = -1.5
            parts.append(f"15m {r15:+.3f}% EXHAUST_FADE ({s:+.2f})")
        elif r15 <= -_exh_15_cut:
            s = 1.5
            parts.append(f"15m {r15:+.3f}% EXHAUST_BOUNCE ({s:+.2f})")
        else:
            s = _clamp(r15 / 0.10) * 1.0
            parts.append(f"15m {r15:+.3f}% ({s:+.2f})")
        score += s
    if r1h is not None:
        if r1h >= 0.25:
            s = -1.0
            parts.append(f"1h {r1h:+.3f}% EXHAUST_FADE ({s:+.2f})")
        elif r1h <= -0.25:
            s = 1.0
            parts.append(f"1h {r1h:+.3f}% EXHAUST_BOUNCE ({s:+.2f})")
        else:
            s = _clamp(r1h / 0.25) * 0.5
            parts.append(f"1h {r1h:+.3f}% ({s:+.2f})")
        score += s
    # 3. 1m slope
    v = _f(ema_9_slope)
    if v is not None and v != 0:
        s = 0.5 if v > 0 else -0.5
        score += s
        parts.append(f"1m EMA9 slope ({s:+.2f})")
    v = _f(bb_pctb_slope)
    if v is not None:
        s = _clamp(v / 0.15) * 0.25
        score += s
        parts.append(f"BB%b slope ({s:+.2f})")
    # 4. 1h macro trend (only follow when 1h is not already stretched past +/-0.25% exhaustion)
    t = str(trend_1h_macro or "").upper()
    if t and (r1h is None or abs(r1h) < 0.25):
        s = 0.5 if ("BULL" in t or t in ("UP", "STRONG_UP")) else (-0.5 if ("BEAR" in t or t in ("DOWN", "STRONG_DOWN")) else 0.0)
        if s:
            score += s
            parts.append(f"1h trend {t} ({s:+.2f})")
    # 5. RSI extremes lean against the move
    v = _f(rsi_15m)
    if v is not None and (v >= 75 or v <= 25):
        s = -0.5 if v >= 75 else 0.5
        score += s
        parts.append(f"RSI {v:.0f} ({s:+.2f})")
    # 5b. OKX Live OI Delta & Forced Liquidation Exhaustion / Conviction
    _oi5 = _f(oi_delta_5m_pct)
    _oi15 = _f(oi_delta_15m_pct)
    _liq_dom = str(liq_dominant or "").upper()
    if _oi15 is not None and abs(_oi15) >= 0.15 and r15 is not None:
        if _oi15 > 0:
            # Fresh leverage entering in direction of 15m move -> trend continuation bias
            s = 0.4 if r15 > 0 else (-0.4 if r15 < 0 else 0.0)
            if s:
                score += s
                parts.append(f"OI15m {_oi15:+.2f}% fresh leverage ({s:+.2f})")
        elif _oi15 <= -0.15 and abs(r15) >= 0.15:
            # OI unwinding during sharp move -> short-squeeze / long-flush exhaustion
            s = -0.4 if r15 > 0 else 0.4
            score += s
            parts.append(f"OI15m {_oi15:+.2f}% unwind fade ({s:+.2f})")
    if _liq_dom == "SHORT_SQUEEZE" and (_oi5 is not None and _oi5 <= -0.05):
        score -= 0.4
        parts.append("OKX SHORT_SQUEEZE exhaust (-0.40)")
    elif _liq_dom == "LONG_FLUSH" and (_oi5 is not None and _oi5 <= -0.05):
        score += 0.4
        parts.append("OKX LONG_FLUSH bounce (+0.40)")
    # 5c. ETH/BTC Cross-Asset Divergence (when decoupling >= 0.15% or opposite strike sides, respect ETH lead)
    _eb_spread = _f(eth_btc_spread_15m)
    _peer_d = _f(peer_delta_pct)
    if str(asset or "BTC").upper().strip() == "BTC" and _eb_spread is not None and abs(_eb_spread) >= 0.15:
        s = _clamp(_eb_spread / 0.30) * 0.45
        score += s
        parts.append(f"ETH/BTC spread {_eb_spread:+.2f}% ({s:+.2f})")
    elif _peer_d is not None and abs(_peer_d) >= 0.08:
        s = _clamp(_peer_d / 0.20) * 0.30
        score += s
        parts.append(f"Peer delta {_peer_d:+.2f}% ({s:+.2f})")

    if score > 0:
        side = "YES"
    elif score < 0:
        side = "NO"
    else:
        side = "YES" if delta_pct >= 0 else "NO"

    # 6. 24,995-contract Kalshi Train+OOS settlement alignment:
    #    - Stretched 15m+1H exhaustion (|15m|>=0.25% & |1H|>=0.20%, or |15m|>=0.35%): flip to mean-reversion (+3.0c to +9.0c OOS net).
    #    - Non-exhaustion: never take un-exhausted OTM knife-catches (-3.4c to -4.1c OOS net); align ITM with live spot vs strike.
    r60_t, r15_t = _exhaustion_thresholds(asset)
    joint_exhaust_up = (r1h is not None and r15 is not None and r1h >= r60_t and r15 >= r15_t)
    joint_exhaust_dn = (r1h is not None and r15 is not None and r1h <= -r60_t and r15 <= -r15_t)
    blowoff_15m_up = (r15 is not None and r15 >= 0.35)
    blowoff_15m_dn = (r15 is not None and r15 <= -0.35)
    exhaustion_flipped = False
    is_exhausted = joint_exhaust_up or joint_exhaust_dn or blowoff_15m_up or blowoff_15m_dn
    if side == "YES" and (joint_exhaust_up or blowoff_15m_up):
        side = "NO"
        exhaustion_flipped = True
        parts.append(f"EXHAUSTION_FLIP->NO (15m {r15:+.3f}%, 1h {(r1h or 0.0):+.3f}%)")
    elif side == "NO" and (joint_exhaust_dn or blowoff_15m_dn):
        side = "YES"
        exhaustion_flipped = True
        parts.append(f"EXHAUSTION_FLIP->YES (15m {r15:+.3f}%, 1h {(r1h or 0.0):+.3f}%)")
    elif not is_exhausted and spot_f > 0 and strike_f > 0:
        itm_side = "YES" if spot_f >= strike_f else "NO"
        # TREND_ALIGN_GUARD (Dec 16): don't flip to the counter-trend side just because spot is a hair across a
        # fresh strike. When spot sits within ~0.10% of the strike (a coin-flip) and the 1h trend is clearly up
        # (>=+0.5%) or down (<=-0.5%), do not align against that trend.
        _trend_cut = 0.5
        _near = abs(delta_pct) <= 0.10
        if _near and r1h is not None and r1h >= _trend_cut and itm_side == "NO":
            parts.append(f"TREND_ALIGN_GUARD: kept {side}, skipped NO align into 1h +{r1h:.2f}% uptrend (spot ~strike)")
        elif _near and r1h is not None and r1h <= -_trend_cut and itm_side == "YES":
            parts.append(f"TREND_ALIGN_GUARD: kept {side}, skipped YES align into 1h {r1h:.2f}% downtrend (spot ~strike)")
        elif side != itm_side:
            side = itm_side
            parts.append(f"ITM_SETTLEMENT_ALIGN->{itm_side} (spot {delta_pct:+.3f}% vs strike)")

    conf = round(50.0 + min(30.0, abs(score) * 8.0), 1)
    if exhaustion_flipped:
        conf = max(conf, 66.0)
    ask = _norm_price(yes_ask if side == "YES" else no_ask)
    lo, hi = price_limits()
    reason = f"NoBlocks indicator read {side} (score {score:+.2f}): " + ", ".join(parts)
    if str(asset or "BTC").upper().strip() == "BTC" and ask < 0.60:
        return {"direction": "PASS", "confidence": 50.0, "score": round(score, 3), "delta_pct": round(delta_pct, 4),
                "reason": f"{reason} | BTC < $0.60 floor guard (${ask:.2f})"}
    if str(asset or "BTC").upper().strip() == "ETH" and not is_exhausted and 0.45 <= ask < 0.50:
        return {"direction": "PASS", "confidence": 50.0, "score": round(score, 3), "delta_pct": round(delta_pct, 4),
                "reason": f"{reason} | ETH 45c-49c non-exhaustion OTM guard (${ask:.2f})"}
    if not (lo <= ask <= hi):
        return {"direction": "PASS", "confidence": 50.0, "score": round(score, 3), "delta_pct": round(delta_pct, 4),
                "reason": f"{reason} | {side} ask ${ask:.2f} outside ${lo:.2f}-${hi:.2f} price limit"}
    return {"direction": side, "confidence": conf, "score": round(score, 3), "delta_pct": round(delta_pct, 4), "reason": reason}
