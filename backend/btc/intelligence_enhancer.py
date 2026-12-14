"""
Intelligence Enhancer for Kalshi 15m Binary Options Desk.
Provides real-time mathematical, orderbook, sentiment, and volume profile telemetry
to empower Gemini Head Trader with deep institutional alpha.
"""

import math
import time
import logging
from typing import Dict, Any, Optional
import requests

logger = logging.getLogger(__name__)

# Lightweight memory caches to protect execution latency
from collections import deque
import threading

_FNG_CACHE = {"ts": 0.0, "data": {"value": 50, "classification": "Neutral"}}
_EXTERNAL_OB_CACHE: Dict[str, Dict[str, Any]] = {}
_HTF_CACHE: Dict[str, Dict[str, Any]] = {}

_HTTP_SESSION = requests.Session()

# ── 24-Hour Rolling Historical Greeks & CVD In-Memory Tracker ──
class RollingGreeksCVDTracker:
    def __init__(self, maxlen: int = 96):
        # 96 intervals = 24 hours of 15m intervals
        self.history: Dict[str, deque] = {}
        self.maxlen = maxlen
        self._lock = threading.Lock()

    def record_sample(self, asset: str, greeks: dict, spot: float, strike: float, cvd_delta: float = 0.0):
        a_up = str(asset or "BTC").upper().strip()
        try:
            d_delta = float(greeks.get("digital_delta", 0.0))
            d_gamma = float(greeks.get("digital_gamma", 0.0))
            t_sec = float(greeks.get("theta_decay_per_sec_pct", 0.0))
            d2_val = float(greeks.get("d2_score", 0.0))
            cvd_val = float(cvd_delta or 0.0)
            spot_val = float(spot or 0.0)
            strike_val = float(strike or 0.0)
            if not all(math.isfinite(x) for x in (d_delta, d_gamma, t_sec, d2_val, cvd_val, spot_val, strike_val)):
                return
        except (TypeError, ValueError, AttributeError):
            return

        with self._lock:
            if a_up not in self.history:
                self.history[a_up] = deque(maxlen=self.maxlen)
            
            entry = {
                "ts": time.time(),
                "digital_delta": d_delta,
                "digital_gamma": d_gamma,
                "theta_sec": t_sec,
                "d2": d2_val,
                "cvd_delta": cvd_val,
                "spot": spot_val,
                "strike": strike_val
            }
            self.history[a_up].append(entry)

    def get_rolling_metrics(self, asset: str) -> Dict[str, Any]:
        a_up = str(asset or "BTC").upper().strip()
        with self._lock:
            samples = list(self.history.get(a_up, []))

        if not samples:
            return {
                "rolling_samples_count": 0,
                "gamma_regime": "INITIALIZING (Recording 24h baseline)",
                "rolling_avg_gamma": 0.0,
                "rolling_gamma_volatility": 0.0,
                "rolling_cumulative_cvd": 0.0,
                "rolling_theta_drag_pct": 0.0,
                "intraday_regime_summary": "Rolling Greek database initialized"
            }

        gammas = [s["digital_gamma"] for s in samples]
        cvds = [s["cvd_delta"] for s in samples]
        thetas = [s["theta_sec"] for s in samples]

        avg_gamma = sum(gammas) / len(gammas)
        total_cvd = sum(cvds)
        avg_theta = sum(thetas) / len(thetas)

        gamma_var = sum((g - avg_gamma)**2 for g in gammas) / len(gammas) if len(gammas) > 1 else 0.0
        gamma_std = math.sqrt(gamma_var)

        if gamma_std > 0.00003:
            regime = "HIGH_STRIKE_CLIFF_VOLATILITY (Frequent sharp strike tests over past 24h)"
        elif abs(avg_gamma) < 0.000005:
            regime = "SMOOTH_DIRECTIONAL_TREND (Low strike-pinning friction)"
        else:
            regime = "NORMAL_EXPIRATION_PIN_REGIME (Steady state 15m gamma profile)"

        return {
            "rolling_samples_count": len(samples),
            "gamma_regime": regime,
            "rolling_avg_gamma": round(avg_gamma, 8),
            "rolling_gamma_volatility": round(gamma_std, 8),
            "rolling_cumulative_cvd": round(total_cvd, 4),
            "rolling_theta_drag_pct": round(avg_theta, 4),
            "intraday_regime_summary": f"24h rolling {len(samples)} intervals | {regime} | Cumulative CVD: {total_cvd:+.2f}"
        }

ROLLING_GREEKS_TRACKER = RollingGreeksCVDTracker(maxlen=96)
_HTTP_SESSION.headers.update({"User-Agent": "Mozilla/5.0 KalshiAI/2.0"})


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def normal_pdf(x: float) -> float:
    return (1.0 / math.sqrt(2.0 * math.pi)) * math.exp(-0.5 * x * x)


def compute_odds_dislocation(
    strike: float,
    current_spot: float,
    sec_remaining: float,
    yes_ask: float,
    no_ask: float,
    asset: str,
    realized_ann_vol: Optional[float] = None,
) -> Dict[str, Any]:
    """
    1. Closed-Form Black-Scholes Binary Option Pricing and Greeks Arbitrage Engine.
    Computes fair digital call/put probability (Cash-or-Nothing), digital delta, digital gamma,
    second-by-second theta decay, and strike-dislocation alpha vs. Kalshi contract pricing.
    Uses live realized volatility when provided, falling back to asset baseline volatility.
    """
    fallback_payload = {
        "dislocation_edge": "NONE",
        "fair_prob_yes_pct": 50.0,
        "fair_prob_no_pct": 50.0,
        "kalshi_implied_yes_pct": 50.0,
        "kalshi_implied_no_pct": 50.0,
        "dislocation_regime": "FAIR_VALUE",
        "math_edge_pct": 0.0,
        "recommended_arbitrage_side": "NEUTRAL",
        "annualized_vol_used": 0.50,
        "greeks": {
            "digital_delta": 0.0,
            "digital_gamma": 0.0,
            "theta_decay_per_sec_pct": 0.0,
            "d2_score": 0.0,
            "strike_cliff_risk": "NEUTRAL"
        },
        "rolling_24h_greeks_and_cvd": ROLLING_GREEKS_TRACKER.get_rolling_metrics(asset)
    }

    if any(not math.isfinite(x) or x <= 0 for x in (sec_remaining, strike, current_spot)):
        return fallback_payload

    ratio = current_spot / strike if strike > 0 else 0.0
    if ratio <= 0.0 or not math.isfinite(ratio):
        return fallback_payload

    # Live realized volatility blended with Deribit DVOL implied vol when available
    a_up = asset.upper()
    dvol_dec = None
    _blend_fn = None
    _t8_fn = None
    try:
        from backend.btc.prophet_engine import (
            get_deribit_dvol,
            compute_blended_annual_vol,
            _student_t8_approx_cdf,
        )
        _blend_fn = compute_blended_annual_vol
        _t8_fn = _student_t8_approx_cdf
        dvol_dec = float((get_deribit_dvol(a_up) or {}).get("dvol_decimal") or 0.0) or None
    except Exception:
        pass

    default_ann_vol = dvol_dec if (dvol_dec and 0.12 <= dvol_dec <= 2.50) else (0.42 if a_up == "BTC" else (0.85))
    if realized_ann_vol is not None and isinstance(realized_ann_vol, (int, float)) and math.isfinite(realized_ann_vol) and realized_ann_vol > 0.05:
        r_vol = max(0.12, min(2.50, float(realized_ann_vol)))
        ann_vol = _blend_fn(asset=a_up, ewma_vol_15m=r_vol, dvol_dec=dvol_dec) if _blend_fn else r_vol
    else:
        ann_vol = default_ann_vol

    # Asian 60s TWAP settlement horizon adjustment: effective variance duration = max(20s, sec_rem - 40s)
    t_sec = max(sec_remaining, 1.0)
    tau_eff_sec = max(20.0, t_sec - 40.0) if t_sec > 60.0 else max(10.0, t_sec * 0.58)
    t_years = tau_eff_sec / (365.25 * 24.0 * 3600.0)
    sigma_sqrt_t = ann_vol * math.sqrt(t_years)

    try:
        log_ratio = math.log(ratio)
        if not math.isfinite(log_ratio):
            return fallback_payload
    except (ValueError, OverflowError):
        return fallback_payload

    if sigma_sqrt_t <= 0:
        d2 = 0.0
        d1 = 0.0
    else:
        d1 = (log_ratio + 0.5 * (ann_vol ** 2) * t_years) / sigma_sqrt_t
        d2 = d1 - sigma_sqrt_t

    if not math.isfinite(d1) or not math.isfinite(d2):
        return fallback_payload

    # Analytical Cash-or-Nothing binary option valuation (mild Student-t8 tail blend)
    if math.isfinite(d2):
        p_norm = normal_cdf(d2)
        p_t8 = _t8_fn(d2) if _t8_fn is not None else p_norm
        fair_yes_prob = max(0.015, min(0.985, 0.80 * p_norm + 0.20 * p_t8))
    else:
        fair_yes_prob = 1.0 if d2 > 0 else 0.0
    fair_yes_prob_pct = round(fair_yes_prob * 100.0, 1)
    fair_no_prob_pct = round((1.0 - fair_yes_prob) * 100.0, 1)

    # Analytical Digital Greeks:
    # Digital Delta: rate of change of binary payoff probability w.r.t. spot price
    pdf_d2 = normal_pdf(d2) if math.isfinite(d2) else 0.0
    digital_delta = pdf_d2 / (current_spot * sigma_sqrt_t) if (current_spot > 0 and sigma_sqrt_t > 0) else 0.0

    # Digital Gamma: curvature of binary probability (extreme cliff risk when near strike and expiring)
    denom_gamma = (current_spot ** 2) * (sigma_sqrt_t ** 2)
    digital_gamma = (-pdf_d2 * d1 / denom_gamma) if denom_gamma > 0 else 0.0

    # Digital Theta (decay per second in %): time-decay rate of the digital call
    sec_in_year = 365.25 * 24.0 * 3600.0
    theta_bracket = (log_ratio / (2.0 * t_years * sigma_sqrt_t)) - (0.5 * ann_vol / math.sqrt(t_years))
    theta_per_sec_pct = round((pdf_d2 * theta_bracket / sec_in_year) * 100.0, 4) if math.isfinite(theta_bracket) else 0.0

    digital_delta = digital_delta if math.isfinite(digital_delta) else 0.0
    digital_gamma = digital_gamma if math.isfinite(digital_gamma) else 0.0
    theta_per_sec_pct = theta_per_sec_pct if math.isfinite(theta_per_sec_pct) else 0.0
    d2 = d2 if math.isfinite(d2) else 0.0

    implied_yes_pct = round(yes_ask * 100.0, 1) if (0.0 < yes_ask < 1.0) else 50.0
    implied_no_pct = round(no_ask * 100.0, 1) if (0.0 < no_ask < 1.0) else 50.0

    # Exact Kalshi quadratic taker fee: 0.07 * P * (1 - P)
    fee_yes_pct = round(0.07 * yes_ask * (1.0 - yes_ask) * 100.0, 2) if (0.0 < yes_ask < 1.0) else 1.75
    fee_no_pct = round(0.07 * no_ask * (1.0 - no_ask) * 100.0, 2) if (0.0 < no_ask < 1.0) else 1.75
    edge_yes = fair_yes_prob_pct - implied_yes_pct - fee_yes_pct
    edge_no = fair_no_prob_pct - implied_no_pct - fee_no_pct

    dislocation = "FAIR_VALUE"
    edge_val = 0.0
    recommended_side = "NEUTRAL"

    if edge_yes >= 5.0 and edge_yes >= edge_no:
        dislocation = "UNDERPRICED_YES"
        edge_val = round(edge_yes, 1)
        recommended_side = "YES"
    elif edge_no >= 5.0 and edge_no > edge_yes:
        dislocation = "UNDERPRICED_NO"
        edge_val = round(edge_no, 1)
        recommended_side = "NO"

    greeks_dict = {
        "digital_delta": round(digital_delta, 6),
        "digital_gamma": round(digital_gamma, 8),
        "theta_decay_per_sec_pct": theta_per_sec_pct,
        "d2_score": round(d2, 3),
        "strike_cliff_risk": "HIGH_GAMMA_CLIFF (High pin volatility)" if abs(d2) < 0.25 else "MOMENTUM_CONVICTION"
    }

    # Record sample in persistent rolling database
    try:
        ROLLING_GREEKS_TRACKER.record_sample(
            asset=asset,
            greeks=greeks_dict,
            spot=current_spot,
            strike=strike
        )
        rolling_24h_greeks = ROLLING_GREEKS_TRACKER.get_rolling_metrics(asset)
    except Exception:
        rolling_24h_greeks = {"gamma_regime": "NORMAL", "intraday_regime_summary": "Active"}

    return {
        "fair_prob_yes_pct": fair_yes_prob_pct,
        "fair_prob_no_pct": fair_no_prob_pct,
        "kalshi_implied_yes_pct": implied_yes_pct,
        "kalshi_implied_no_pct": implied_no_pct,
        "dislocation_regime": dislocation,
        "math_edge_pct": edge_val,
        "recommended_arbitrage_side": recommended_side,
        "net_ev_yes_cents": round(edge_yes, 2),
        "net_ev_no_cents": round(edge_no, 2),
        "annualized_vol_used": round(ann_vol, 4),
        "greeks": greeks_dict,
        "rolling_24h_greeks_and_cvd": rolling_24h_greeks
    }


def fetch_external_spot_orderbook_depth(asset: str, strike: float, spot: float) -> Dict[str, Any]:
    """
    Dual-Constituent Institutional L2/L3 Spot Depth & Order Book Imbalance (OBI).
    Concurrently aggregates real-time limit order books from Coinbase Prime and Kraken
    (the two dominant CF Benchmarks settlement constituents) to detect institutional
    iceberg bids and ask walls capping or defending the Kalshi strike.
    """
    from concurrent.futures import ThreadPoolExecutor

    now = time.time()
    cache_entry = _EXTERNAL_OB_CACHE.get(asset)
    if cache_entry and (now - cache_entry["ts"]) < 3.5:
        return cache_entry["data"]

    a_norm = asset.upper().strip()
    kraken_pairs = {"BTC": "XBTUSD", "SOL": "SOLUSD"}
    pair_kr = kraken_pairs.get(a_norm, "XBTUSD")
    pair_cb = f"{a_norm}-USD"

    default_res = {
        "strike_shield_wall": "NEUTRAL",
        "bid_wall_quantity": 0.0,
        "ask_wall_quantity": 0.0,
        "defense_ratio": 1.0,
        "orderbook_imbalance_pct": 0.0,
        "microprice": spot,
        "microprice_skew_dollars": 0.0,
        "sources": ["coinbase_prime", "kraken_cf_constituent"],
        "wall_summary": "Orderbook balanced"
    }

    def _get_coinbase():
        try:
            url = f"https://api.exchange.coinbase.com/products/{pair_cb}/book?level=2"
            r = _HTTP_SESSION.get(url, timeout=2.0)
            if r.status_code == 200:
                data = r.json()
                bids = [[float(b[0]), float(b[1])] for b in data.get("bids", [])[:50]]
                asks = [[float(a[0]), float(a[1])] for a in data.get("asks", [])[:50]]
                return bids, asks
        except Exception:
            pass
        return [], []

    def _get_kraken():
        try:
            url = f"https://api.kraken.com/0/public/Depth?pair={pair_kr}&count=30"
            r = _HTTP_SESSION.get(url, timeout=2.0)
            if r.status_code == 200:
                res = r.json().get("result", {})
                k = list(res.keys())[0]
                bids = [[float(b[0]), float(b[1])] for b in res[k].get("bids", [])]
                asks = [[float(a[0]), float(a[1])] for a in res[k].get("asks", [])]
                return bids, asks
        except Exception:
            pass
        return [], []

    try:
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="DualDepth") as executor:
            f_cb = executor.submit(_get_coinbase)
            f_kr = executor.submit(_get_kraken)
            cb_bids, cb_asks = f_cb.result()
            kr_bids, kr_asks = f_kr.result()

        all_bids = cb_bids + kr_bids
        all_asks = cb_asks + kr_asks

        if all_bids and all_asks:
            band = max(strike * 0.002, 12.0 if a_norm == "BTC" else 1.2)
            strike_bids = sum(b[1] for b in all_bids if abs(b[0] - strike) <= band)
            strike_asks = sum(a[1] for a in all_asks if abs(a[0] - strike) <= band)

            # Top 20 composite volume imbalance
            top_bids_vol = sum(b[1] for b in sorted(all_bids, key=lambda x: -x[0])[:20])
            top_asks_vol = sum(a[1] for a in sorted(all_asks, key=lambda x: x[0])[:20])
            total_top = top_bids_vol + top_asks_vol
            obi_pct = round(((top_bids_vol - top_asks_vol) / max(total_top, 0.0001)) * 100.0, 1)

            # High-Precision Composite Microprice
            best_bids = sorted(all_bids, key=lambda x: -x[0])
            best_asks = sorted(all_asks, key=lambda x: x[0])
            microprice = spot
            microprice_skew_dollars = 0.0
            if best_bids and best_asks:
                best_b, b_v = best_bids[0][0], best_bids[0][1]
                best_a, a_v = best_asks[0][0], best_asks[0][1]
                denom_v = b_v + a_v
                if denom_v > 0:
                    microprice = (best_b * a_v + best_a * b_v) / denom_v
                    mid_price = (best_b + best_a) / 2.0
                    microprice_skew_dollars = round(microprice - mid_price, 2)

            ratio = round(strike_bids / max(strike_asks, 0.0001), 2)
            shield = "NEUTRAL"
            min_depth_threshold = 1.0 if a_norm == "BTC" else 15.0
            if ratio >= 2.0 and strike_bids > min_depth_threshold:
                shield = "STRONG_COMPOSITE_BID_WALL_DEFENDING_STRIKE (Favors YES Holding Above)"
            elif ratio <= 0.50 and strike_asks > min_depth_threshold:
                shield = "STRONG_COMPOSITE_ASK_WALL_CAPPING_STRIKE (Favors NO Holding Below)"

            active_sources = []
            if cb_bids: active_sources.append("coinbase_prime")
            if kr_bids: active_sources.append("kraken_cf")

            default_res = {
                "strike_shield_wall": shield,
                "bid_wall_quantity": round(strike_bids, 3),
                "ask_wall_quantity": round(strike_asks, 3),
                "defense_ratio": ratio,
                "orderbook_imbalance_pct": obi_pct,
                "microprice": round(microprice, 2),
                "microprice_skew_dollars": microprice_skew_dollars,
                "sources": active_sources,
                "wall_summary": f"Coinbase+Kraken Dual-Exchange OBI {obi_pct:+.1f}%, Defense Ratio {ratio}x near ${strike:,.2f}"
            }
            _EXTERNAL_OB_CACHE[asset] = {"ts": now, "data": default_res}
    except Exception as e:
        default_res["wall_summary"] = f"Spot depth note: {e}"

    return default_res


_AGGRESSOR_CVD_CACHE: Dict[str, Dict[str, Any]] = {}


def fetch_taker_aggressor_cvd(asset: str) -> Dict[str, Any]:
    """
    3. Real-Time Taker Aggressor Cumulative Volume Delta (CVD) Telemetry.
    Ingests live tick-by-tick market orders from Coinbase (CF Benchmarks primary constituent)
    to detect institutional aggressor sweeps vs. passive absorption.
    """
    now = time.time()
    cache_entry = _AGGRESSOR_CVD_CACHE.get(asset)
    if cache_entry and (now - cache_entry["ts"]) < 4.0:
        return cache_entry["data"]

    cb_map = {"BTC": "BTC-USD", "SOL": "SOL-USD"}
    prod = cb_map.get(asset.upper(), "BTC-USD")

    default_res = {
        "taker_aggressor_bias": "BALANCED",
        "taker_buy_volume": 0.0,
        "taker_sell_volume": 0.0,
        "net_aggressor_cvd": 0.0,
        "source": "coinbase_cf_constituent",
        "aggressor_flow_summary": "Balanced orderflow"
    }

    try:
        url = f"https://api.exchange.coinbase.com/products/{prod}/trades?limit=60"
        resp = _HTTP_SESSION.get(url, timeout=2.0)
        if resp.status_code == 200:
            trades = resp.json()
            buy_vol = sum(float(t["size"]) for t in trades if t.get("side") == "buy")
            sell_vol = sum(float(t["size"]) for t in trades if t.get("side") == "sell")
            net_delta = buy_vol - sell_vol
            total = buy_vol + sell_vol

            bias = "BALANCED"
            if total > 0:
                buy_ratio = buy_vol / total
                if buy_ratio >= 0.65:
                    bias = "STRONG_TAKER_BUYING_AGGRESSION (Institutional Market Sweeps)"
                elif buy_ratio <= 0.35:
                    bias = "STRONG_TAKER_SELLING_AGGRESSION (Institutional Market Sweeps)"

            default_res = {
                "taker_aggressor_bias": bias,
                "taker_buy_volume": round(buy_vol, 4),
                "taker_sell_volume": round(sell_vol, 4),
                "net_aggressor_cvd": round(net_delta, 4),
                "source": "coinbase_cf_constituent",
                "aggressor_flow_summary": f"Net Taker CVD: {net_delta:+.4f} (Buy: {buy_vol:.2f}, Sell: {sell_vol:.2f})"
            }
            _AGGRESSOR_CVD_CACHE[asset] = {"ts": now, "data": default_res}
    except Exception as e:
        default_res["aggressor_flow_summary"] = f"Aggressor trade note: {e}"

    return default_res

def compute_volatility_squeeze_and_tick_speed(df_ind: Any, sec_elapsed: float) -> Dict[str, Any]:
    """
    3. Volatility Compression & Tick Velocity (The Squeeze Gauge).
    Identifies tight BB bandwidth compression and deadzone lockup.
    """
    try:
        if df_ind is None or len(df_ind) < 15:
            return {"squeeze_state": "NORMAL", "bb_bandwidth_pct": 0.0, "is_compressed": False}

        # Bollinger bandwidth = (BB_Upper - BB_Lower) / SMA_20
        last = df_ind.iloc[-1]
        bb_upper = float(last.get("bb_upper") or 0.0)
        bb_lower = float(last.get("bb_lower") or 0.0)
        close = float(last.get("close") or 1.0)

        if close > 0 and bb_upper > bb_lower:
            bandwidth_pct = ((bb_upper - bb_lower) / close) * 100.0
        else:
            bandwidth_pct = 0.5

        # In 15m crypto, BB bandwidth < 0.25% indicates tight compression (impending breakout or deadzone pin)
        is_compressed = bandwidth_pct < 0.22
        if is_compressed and sec_elapsed > 600:
            squeeze = "LATE_CANDLE_PIN_DEADZONE (High probability price stays on current side)"
        elif is_compressed:
            squeeze = "VOLATILITY_COMPRESSION_SQUEEZE (Imminent momentum expansion)"
        else:
            squeeze = "NORMAL_EXPANSION"

        return {
            "squeeze_state": squeeze,
            "bb_bandwidth_pct": round(bandwidth_pct, 4),
            "is_compressed": is_compressed
        }
    except Exception as e:
        return {"squeeze_state": "NORMAL", "bb_bandwidth_pct": 0.0, "is_compressed": False}


def get_cf_benchmarks_settlement_telemetry(
    asset: str,
    strike: float,
    current_spot: float,
    sec_remaining: float
) -> Dict[str, Any]:
    """
    4. Settlement Index Constituent Weighting (CF Benchmarks Exact Math).
    Tracks distance to strike in the context of CME/CF constituent multi-exchange median.
    """
    is_settlement_window = sec_remaining <= 75.0
    dist_dollars = current_spot - strike
    dist_pct = (dist_dollars / strike) * 100.0 if strike > 0 else 0.0

    math_status = "IN_PLAY"
    if sec_remaining <= 45.0:
        if abs(dist_pct) >= 0.12:
            math_status = "MATHEMATICALLY_SETTLED_YES" if dist_pct > 0 else "MATHEMATICALLY_SETTLED_NO"
        elif abs(dist_pct) <= 0.03:
            math_status = "HIGH_UNCERTAINTY_COINFLIP"

    return {
        "cf_index_name": f"CF {asset} Currency Index (BRTI)",
        "in_60s_settlement_calculation_window": is_settlement_window,
        "settlement_status": math_status,
        "spot_dist_from_strike_dollars": round(dist_dollars, 2),
        "spot_dist_from_strike_pct": round(dist_pct, 4)
    }


def compute_multitimeframe_trend_vector(df_ind: Any, asset: str) -> Dict[str, Any]:
    """
    Multi-Timeframe Trend & Momentum Confluence Matrix:
    Evaluates 1m (Instant Micro-momentum), 5m (Liquidity / Swings), 15m (Execution candle), and 1h (Macro institutional trend).
    Computes EMA9 vs EMA21 alignment, RSI slope, and unified confluence score.
    """
    now = time.time()
    cache_entry = _HTF_CACHE.get(asset)
    if cache_entry and (now - cache_entry["ts"]) < 20.0:
        return cache_entry["data"]

    t_1m = "NEUTRAL"
    rsi_1m = 50.0
    t_5m = "NEUTRAL"
    rsi_5m = 50.0
    t_15m = "NEUTRAL"
    rsi_15m = 50.0
    t_1h = "NEUTRAL"
    rsi_1h = 50.0
    t_4h = "NEUTRAL"
    rsi_4h = 50.0

    # 1. 15m trend from df_ind if available
    if df_ind is not None and len(df_ind) >= 15:
        last = df_ind.iloc[-1]
        e9 = float(last.get("ema_9") or 0.0)
        e21 = float(last.get("ema_21") or 0.0)
        rsi_15m = float(last.get("rsi") or 50.0)
        if e9 > 0 and e21 > 0:
            t_15m = "BULLISH" if e9 > e21 else "BEARISH"

    # Helper to compute EMA cross and RSI from a DataFrame
    def _eval_df(df_c):
        if df_c is None or len(df_c) < 14:
            return "NEUTRAL", 50.0
        try:
            close = df_c["close"].astype(float)
            e9_val = close.ewm(span=9, adjust=False).mean().iloc[-1]
            e21_val = close.ewm(span=21, adjust=False).mean().iloc[-1]
            trend = "BULLISH" if e9_val > e21_val else "BEARISH"
            # Quick RSI(14)
            delta = close.diff()
            gain = delta.clip(lower=0).rolling(14).mean().iloc[-1]
            loss = (-delta.clip(upper=0)).rolling(14).mean().iloc[-1]
            rsi = 50.0
            if loss > 0:
                rs = gain / loss
                rsi = 100.0 - (100.0 / (1.0 + rs))
            elif gain > 0:
                rsi = 100.0
            return trend, round(float(rsi), 1)
        except Exception:
            return "NEUTRAL", 50.0

    roc_1h = 0.0
    try:
        from backend.btc.data_fetcher import fetch_candles
        # 1m candle evaluation
        df_1m = fetch_candles(timeframe="1m", limit=30, asset=asset)
        t_1m, rsi_1m = _eval_df(df_1m)

        # 5m candle evaluation
        df_5m = fetch_candles(timeframe="5m", limit=30, asset=asset)
        t_5m, rsi_5m = _eval_df(df_5m)

        # 1h candle evaluation
        df_1h = fetch_candles(timeframe="1h", limit=30, asset=asset)
        t_1h, rsi_1h = _eval_df(df_1h)
        roc_1h = 0.0
        if df_1h is not None and not df_1h.empty and len(df_1h) >= 2:
            try:
                _c_now = float(df_1h["close"].iloc[-1])
                _c_prev = float(df_1h["close"].iloc[-2])
                if _c_prev > 0:
                    roc_1h = round((_c_now - _c_prev) / _c_prev * 100.0, 4)
            except Exception:
                roc_1h = 0.0

        # 4h macro trend evaluation (Institutional Backbone)
        df_4h = fetch_candles(timeframe="4h", limit=30, asset=asset)
        t_4h, rsi_4h = _eval_df(df_4h)
    except Exception as e:
        logger.debug(f"[MTF] Error fetching MTF candles for {asset}: {e}")

    # Calculate overall confluence score (-5 to +5) across 1m, 5m, 15m, 1h, 4h
    bull_votes = sum([t == "BULLISH" for t in [t_1m, t_5m, t_15m, t_1h, t_4h]])
    bear_votes = sum([t == "BEARISH" for t in [t_1m, t_5m, t_15m, t_1h, t_4h]])
    net_score = bull_votes - bear_votes

    if net_score >= 3:
        alignment = "STRONG_BULLISH_CONFLUENCE"
        recommendation = "FAVOR_YES_VETO_NO"
    elif net_score == 2:
        alignment = "MODERATE_BULLISH"
        recommendation = "LEAN_YES"
    elif net_score <= -3:
        alignment = "STRONG_BEARISH_CONFLUENCE"
        recommendation = "FAVOR_NO_VETO_YES"
    elif net_score == -2:
        alignment = "MODERATE_BEARISH"
        recommendation = "LEAN_NO"
    else:
        alignment = "NEUTRAL_MIXED_CHOP"
        recommendation = "DEFENSIVE_OR_PASS"

    res = {
        "asset": asset,
        "confluence_score": f"{bull_votes}BULL / {bear_votes}BEAR (Net {net_score:+d})",
        "alignment": alignment,
        "recommendation": recommendation,
        "trend_1m": t_1m,
        "rsi_1m": rsi_1m,
        "trend_5m": t_5m,
        "rsi_5m": rsi_5m,
        "trend_15m": t_15m,
        "rsi_15m": rsi_15m,
        "trend_1h_macro": t_1h,
        "rsi_1h": rsi_1h,
        "roc_1h": roc_1h,
        "trend_4h_macro": t_4h,
        "rsi_4h": rsi_4h,
        "htf_alignment": "BULLISH_TREND" if (t_1h == "BULLISH" and t_4h == "BULLISH") else ("BEARISH_TREND" if (t_1h == "BEARISH" and t_4h == "BEARISH") else "MIXED"),
    }
    _HTF_CACHE[asset] = {"ts": now, "data": res}
    return res
def fetch_crypto_fear_and_greed() -> Dict[str, Any]:
    """
    6. Crypto Fear & Greed Index & Retail Sentiment.
    """
    now = time.time()
    if (now - _FNG_CACHE["ts"]) < 300.0:
        return _FNG_CACHE["data"]

    try:
        resp = _HTTP_SESSION.get("https://api.alternative.me/fng/?limit=1", timeout=2.0)
        if resp.status_code == 200:
            d = resp.json().get("data", [{}])[0]
            val = int(d.get("value", 50))
            class_str = str(d.get("value_classification", "Neutral"))
            _FNG_CACHE["ts"] = now
            _FNG_CACHE["data"] = {"value": val, "classification": class_str}
    except Exception:
        pass

    return _FNG_CACHE["data"]


def compute_volume_profile_poc(df_ind: Any, strike: float) -> Dict[str, Any]:
    """
    7. Volume Profile Point of Control (POC) & Value Area.
    Determines if strike sits above/below the highest volume node.
    """
    try:
        if df_ind is None or len(df_ind) < 15:
            return {"poc_price": 0.0, "strike_vs_poc": "NEUTRAL"}

        # Approximate POC using price bars & volume
        df_sub = df_ind.tail(30)
        bins = {}
        for _, row in df_sub.iterrows():
            p_bin = round(float(row.get("close") or 0.0), -1 if strike > 1000 else 0)
            vol = float(row.get("volume") or 1.0)
            bins[p_bin] = bins.get(p_bin, 0.0) + vol

        if not bins:
            return {"poc_price": 0.0, "strike_vs_poc": "NEUTRAL"}

        poc_price = max(bins.items(), key=lambda x: x[1])[0]
        strike_rel = "STRIKE_ABOVE_POC (Favors NO reversion)" if strike > poc_price else "STRIKE_BELOW_POC (Favors YES reversion)"

        return {
            "volume_poc_price": round(poc_price, 2),
            "strike_vs_volume_poc": strike_rel
        }
    except Exception:
        return {"volume_poc_price": 0.0, "strike_vs_volume_poc": "NEUTRAL"}


def compute_kalshi_mm_toxicity(active_m: Dict[str, Any]) -> Dict[str, Any]:
    """
    8. Kalshi Market Maker Spread & Toxicity Score.
    Detects pulling bids/asks and wide market-maker spreads.
    """
    try:
        yes_ask = float(active_m.get("yes_ask") or 0.0)
        yes_bid = float(active_m.get("yes_bid") or 0.0)
        spread = round(yes_ask - yes_bid, 4) if (yes_ask > 0 and yes_bid > 0) else 0.50

        if spread <= 0.03:
            tox = "ULTRA_TIGHT (High market maker confidence, clean fills)"
        elif spread <= 0.07:
            tox = "NORMAL_LIQUIDITY"
        else:
            tox = "WIDE_SPREAD_PULLBACK (Market makers pulling liquidity / expecting volatility)"

        return {
            "spread_dollars": spread,
            "mm_liquidity_regime": tox
        }
    except Exception:
        return {"spread_dollars": 0.05, "mm_liquidity_regime": "NORMAL_LIQUIDITY"}


# ═══════════════════════════════════════════════════════════════════════════
# HIGH-PRECISION INSTITUTIONAL INDICATORS FOR GEMINI & 5-TIER
# ═══════════════════════════════════════════════════════════════════════════

def compute_liquidity_sweep_and_fvg(df_ind: Any, spot: float, strike: float) -> Dict[str, Any]:
    """
    Computes Turtle-Soup Liquidity Sweeps and Fair Value Gaps (FVGs).
    Prevents chasing breakdown traps (false NO) and breakout traps (false YES).
    """
    res = {
        "liquidity_sweep": "NONE",
        "sweep_side": "NONE",
        "sweep_magnitude_dollars": 0.0,
        "nearest_bullish_fvg": 0.0,
        "nearest_bearish_fvg": 0.0,
        "dist_to_bullish_fvg_dollars": 9999.0,
        "dist_to_bearish_fvg_dollars": 9999.0,
        "fvg_magnet_side": "NONE",
        "veto_short": False,
        "veto_long": False,
    }
    try:
        if df_ind is None or len(df_ind) < 6:
            return res

        df_sub = df_ind.tail(20)
        curr = df_sub.iloc[-1]
        prev1 = df_sub.iloc[-2]
        prev2 = df_sub.iloc[-3]

        c_low = float(curr.get("low") or spot)
        c_high = float(curr.get("high") or spot)
        c_close = float(curr.get("close") or spot)

        # 1. Liquidity Sweep Detection (Turtle Soup)
        # Look back over prior 15 bars for swing high / low
        prior_low = float(df_sub.iloc[:-1]["low"].min())
        prior_high = float(df_sub.iloc[:-1]["high"].max())

        # Bullish Sweep: Price dipped below prior swing low, but closed back above it (Absorption)
        if c_low < prior_low and c_close > prior_low:
            sweep_mag = round(prior_low - c_low, 2)
            res["liquidity_sweep"] = "BULLISH_SWEEP_ABSORPTION"
            res["sweep_side"] = "BULLISH"
            res["sweep_magnitude_dollars"] = sweep_mag
            res["veto_short"] = True  # Strict VETO against shorting NO after a bullish sweep

        # Bearish Sweep: Price wicked above prior swing high, but closed back below it (Exhaustion)
        elif c_high > prior_high and c_close < prior_high:
            sweep_mag = round(c_high - prior_high, 2)
            res["liquidity_sweep"] = "BEARISH_SWEEP_REJECTION"
            res["sweep_side"] = "BEARISH"
            res["sweep_magnitude_dollars"] = sweep_mag
            res["veto_long"] = True  # Strict VETO against buying YES after a bearish sweep

        # 2. Fair Value Gap (FVG) Detection (3-candle imbalance)
        # Bullish FVG: Low of candle 1 is higher than High of candle 3
        # Bearish FVG: High of candle 1 is lower than Low of candle 3
        for i in range(len(df_sub) - 1, 2, -1):
            c_i = df_sub.iloc[i]
            c_i_minus_2 = df_sub.iloc[i - 2]
            
            c_i_low = float(c_i.get("low") or 0.0)
            c_i_minus_2_high = float(c_i_minus_2.get("high") or 0.0)
            
            c_i_high = float(c_i.get("high") or 0.0)
            c_i_minus_2_low = float(c_i_minus_2.get("low") or 0.0)

            # Bullish FVG (Imbalance between bar i-2 high and bar i low)
            if c_i_low > c_i_minus_2_high and res["nearest_bullish_fvg"] == 0.0:
                fvg_mid = round((c_i_low + c_i_minus_2_high) / 2.0, 2)
                res["nearest_bullish_fvg"] = fvg_mid
                res["dist_to_bullish_fvg_dollars"] = round(spot - fvg_mid, 2)

            # Bearish FVG (Imbalance between bar i-2 low and bar i high)
            if c_i_high < c_i_minus_2_low and res["nearest_bearish_fvg"] == 0.0:
                fvg_mid = round((c_i_high + c_i_minus_2_low) / 2.0, 2)
                res["nearest_bearish_fvg"] = fvg_mid
                res["dist_to_bearish_fvg_dollars"] = round(fvg_mid - spot, 2)

        # If price is resting right on top of a bullish FVG (within 0.15%), expect bounce up
        if 0.0 <= res["dist_to_bullish_fvg_dollars"] <= (spot * 0.002):
            res["fvg_magnet_side"] = "BULLISH_SUPPORT"
            res["veto_short"] = True
        elif 0.0 <= res["dist_to_bearish_fvg_dollars"] <= (spot * 0.002):
            res["fvg_magnet_side"] = "BEARISH_RESISTANCE"
            res["veto_long"] = True

    except Exception as e:
        pass
    return res


def compute_cvd_divergence_and_absorption(df_ind: Any, spot: float, strike: float, asset: str) -> Dict[str, Any]:
    """
    Computes aggressive taker volume absorption vs price divergence.
    Distinguishes real directional momentum from spoofed limit orders.
    """
    res = {
        "cvd_divergence": "NEUTRAL",
        "absorption_state": "BALANCED",
        "taker_flow_bias": "NEUTRAL",
        "cvd_slope_3bar": 0.0,
        "veto_counter_trend": False,
        "recommended_side": "NONE"
    }
    try:
        if df_ind is None or len(df_ind) < 4:
            return res

        df_sub = df_ind.tail(6)
        if "cvd" not in df_sub.columns or "close" not in df_sub.columns:
            return res

        closes = [float(x) for x in df_sub["close"].tolist()]
        cvds = [float(x) for x in df_sub["cvd"].tolist()]

        price_delta = closes[-1] - closes[-3]
        cvd_delta = cvds[-1] - cvds[-3]
        res["cvd_slope_3bar"] = round(cvd_delta, 1)

        # Bullish Absorption: Price went down or flat, but aggressive buyers absorbed sells (CVD surged)
        if price_delta <= 0 and cvd_delta > 0:
            res["cvd_divergence"] = "BULLISH_CVD_ABSORPTION"
            res["absorption_state"] = "AGGRESSIVE_BUYING_ABSORPTION"
            res["taker_flow_bias"] = "BULLISH"
            res["recommended_side"] = "YES"
            res["veto_counter_trend"] = True  # Veto short NO

        # Bearish Absorption: Price drifted up or flat, but aggressive sellers absorbed bids (CVD dumped)
        elif price_delta >= 0 and cvd_delta < 0:
            res["cvd_divergence"] = "BEARISH_CVD_ABSORPTION"
            res["absorption_state"] = "AGGRESSIVE_SELLING_ABSORPTION"
            res["taker_flow_bias"] = "BEARISH"
            res["recommended_side"] = "NO"
            res["veto_counter_trend"] = True  # Veto long YES
        elif cvd_delta > 0 and price_delta > 0:
            res["taker_flow_bias"] = "STRONG_BULL_MOMENTUM"
            res["recommended_side"] = "YES"
        elif cvd_delta < 0 and price_delta < 0:
            res["taker_flow_bias"] = "STRONG_BEAR_MOMENTUM"
            res["recommended_side"] = "NO"

    except Exception:
        pass
    return res


def compute_pin_risk_deadzone(spot: float, strike: float, sec_remaining: float, atr: float, asset: str) -> Dict[str, Any]:
    """
    Computes expiration pin risk parity.
    When time is short and spot is near strike, predicting direction is coin-flip noise.
    Mandates DEFENSIVE_PASS or TIGHT_BOUNDARIES.
    """
    res = {
        "pin_risk_state": "SAFE_RUNWAY",
        "pin_distance_dollars": round(abs(spot - strike), 2),
        "pin_distance_in_atrs": 99.0,
        "seconds_remaining": sec_remaining,
        "pin_veto_active": False,
        "mandate_action": "ALLOW_TRADE"
    }
    try:
        minutes_left = max(0.2, sec_remaining / 60.0)
        norm_atr = atr if atr > 0 else (150.0 if asset == "BTC" else (1.2))
        
        # 1-minute expected movement standard deviation
        expected_drift = norm_atr * (minutes_left ** 0.5) * 0.25
        dist = abs(spot - strike)
        dist_in_drift = dist / max(0.01, expected_drift)
        res["pin_distance_in_atrs"] = round(dist_in_drift, 2)

        # If under 4 minutes and spot is pinned within 0.70x expected drift: high chop coin-flip
        if sec_remaining <= 240.0 and dist_in_drift < 0.75:
            res["pin_risk_state"] = "CRITICAL_PIN_DEADZONE"
            res["pin_veto_active"] = True
            res["mandate_action"] = "PIN_RISK_COIN_FLIP_VETO"
        elif sec_remaining <= 120.0 and dist_in_drift < 1.10:
            res["pin_risk_state"] = "SUB_2MIN_PIN_RISK"
            res["pin_veto_active"] = True
            res["mandate_action"] = "PIN_RISK_COIN_FLIP_VETO"
        elif dist_in_drift < 0.50:
            res["pin_risk_state"] = "ATM_CHOP_PIN"
            res["mandate_action"] = "REQUIRE_EXTRA_CONFIRMATION"

    except Exception:
        pass
    return res


def compute_anchored_vwap_distances(df_ind: Any, spot: float, strike: float) -> Dict[str, Any]:
    """
    Computes institutional anchored VWAP references:
    1. Rolling 24-Hour Mean
    2. Session Open / Intraday Bias Anchor
    """
    res = {
        "intraday_anchored_vwap": 0.0,
        "spot_vs_avwap": "NEUTRAL",
        "strike_vs_avwap": "NEUTRAL",
        "avwap_structural_bias": "NEUTRAL"
    }
    try:
        if df_ind is None or len(df_ind) < 10:
            return res

        df_sub = df_ind.tail(40)
        if "close" in df_sub.columns and "volume" in df_sub.columns:
            pv = (df_sub["close"] * df_sub["volume"]).sum()
            v = df_sub["volume"].sum()
            if v > 0:
                avwap = round(float(pv / v), 2)
                res["intraday_anchored_vwap"] = avwap
                res["spot_vs_avwap"] = "ABOVE_AVWAP (Bullish)" if spot >= avwap else "BELOW_AVWAP (Bearish)"
                res["strike_vs_avwap"] = "STRIKE_ABOVE_AVWAP" if strike >= avwap else "STRIKE_BELOW_AVWAP"
                
                # If Spot and Strike are BOTH above Anchored VWAP, shorting NO is fighting institutional flow
                if spot > avwap and strike > avwap:
                    res["avwap_structural_bias"] = "STRONG_BULLISH_REGIME (Veto NO)"
                elif spot < avwap and strike < avwap:
                    res["avwap_structural_bias"] = "STRONG_BEARISH_REGIME (Veto YES)"
    except Exception:
        pass
    return res
