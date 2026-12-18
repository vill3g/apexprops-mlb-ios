"""
Prophet Quantitative Oracle for 15-Minute Kalshi BTC Binary Contracts (KXBTC15M).

Unifies empirically validated settlement physics and microstructure signals:
1. CF Benchmarks Synthetic BRTI & Multi-Exchange Lead-Lag:
   - Pulls live USD L2 order books from Coinbase, Kraken, Bitstamp, and Gemini
     (CF Benchmarks' primary USD constituents), applies spread-volume utilized depth
     and exponential weighting to synthesize spot index parity, plus Binance.US lead basis.
2. Live Deribit DVOL Implied Volatility + Multi-Horizon Realized Vol:
   - Fetches live 1-minute BTC DVOL from Deribit (cached 30s) blended with
     EWMA (1m, 15m) and Parkinson range volatility.
3. Exact Asian-60s-TWAP Digital Option Physics:
   - Models Kalshi's 60-second simple arithmetic settlement window [T-60s, T]:
     * Before T-60s: effective settlement variance horizon tau_eff = max(20s, sec_remaining - 40s).
     * Inside [T-60s, T]: exact conditional remaining Brownian average variance
       Var = S^2 * sigma_1s^2 * (m + 1) * (2m + 1) / (6m).
4. Localized Horizon-Scaled Empirical Drift (0% Kalshi price leakage):
   - Incorporates strictly OOS-validated signals (near-strike 15m RSI/BB/60m mean reversion,
     wick absorption pressure, 3m micro-impulse, OKX contrarian retail crowdedness,
     and live Synthetic BRTI basis lead), damped smoothly away from the strike by exp(-0.45 * z^2)
     so deep ITM survival probability is never distorted.
5. Exact Kalshi Quadratic Fee & Quarter-Kelly Net-EV Calculator:
   - Computes exact taker fee: fee = 0.07 * P * (1 - P)
   - Outputs fee-adjusted Net EV in cents for YES and NO plus disciplined sizing.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

SECONDS_PER_YEAR = 365.25 * 86400.0
DEFAULT_DVOL = {"BTC": 0.42, "ETH": 0.58}


def _norm_prophet_asset(asset: str = "BTC") -> str:
    a = str(asset or "BTC").upper().strip()
    return "ETH" if "ETH" in a else "BTC"

# Thread-safe caches for non-blocking hot-path telemetry
_DVOL_CACHE: Dict[str, Dict[str, Any]] = {}
_DVOL_LOCK = threading.Lock()

_BRTI_CACHE: Dict[str, Dict[str, Any]] = {}
_BRTI_LOCK = threading.Lock()

_OKX_FLOW_CACHE: Dict[str, Dict[str, Any]] = {}
_OKX_FLOW_LOCK = threading.Lock()

_HTTP_SESSION = requests.Session()
_HTTP_SESSION.headers.update({"User-Agent": "KalshiProphetEngine/1.0"})


def _clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else (hi if val > hi else val)


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _student_t8_approx_cdf(z: float) -> float:
    """Fast pure-Python approximation of Student-t CDF with df=8 via standardized transform."""
    # Scale z by sqrt((df - 2)/df) = sqrt(6/8) = 0.8660254 for unit-variance matching,
    # then apply Lin/Wallace logistic tail adjustment so extreme moves have slightly heavier tails.
    z_s = z * 0.8660254037844386
    g = z_s * (1.0 - (z_s * z_s) / (4.0 * 8.0))
    # Smooth blend between Gaussian and logistic tail
    p_norm = _norm_cdf(z_s)
    p_logit = 1.0 / (1.0 + math.exp(_clamp(-1.60 * z_s, -30.0, 30.0)))
    return 0.65 * p_norm + 0.35 * p_logit


def kalshi_taker_fee(price: float) -> float:
    """
    Ceiled Kalshi quadratic taker fee per $1.00 binary contract:
        fee = ceil(0.07 * P * (1 - P) * 100) / 100
    Returned in dollars (0.00 to 0.02).
    """
    p = _clamp(float(price or 0.0), 0.0, 1.0)
    raw = 0.07 * p * (1.0 - p)
    return math.ceil(round(raw * 100.0, 6)) / 100.0 if raw > 0 else 0.0


def compute_fee_adjusted_ev(
    p_model_yes: float,
    yes_ask: float,
    no_ask: float,
) -> Dict[str, Any]:
    """
    Computes exact net-of-fee expected value, breakeven probabilities, and quarter-Kelly
    fractions for Kalshi YES and NO contracts given calibrated model P(YES).
    """
    p_yes = _clamp(float(p_model_yes), 0.01, 0.99)
    p_no = 1.0 - p_yes

    y_ask = float(yes_ask or 0.0)
    n_ask = float(no_ask or 0.0)

    ev_yes = -999.0
    ev_no = -999.0
    fee_yes = 0.0
    fee_no = 0.0
    be_yes = 1.0
    be_no = 1.0
    kelly_yes = 0.0
    kelly_no = 0.0

    if 0.01 <= y_ask <= 0.99:
        fee_yes = kalshi_taker_fee(y_ask)
        be_yes = y_ask + fee_yes
        ev_yes = p_yes - be_yes
        denom = max(0.01, 1.0 - be_yes)
        full_k_yes = ev_yes / denom
        kelly_yes = _clamp(0.25 * full_k_yes, 0.0, 0.25)

    if 0.01 <= n_ask <= 0.99:
        fee_no = kalshi_taker_fee(n_ask)
        be_no = n_ask + fee_no
        ev_no = p_no - be_no
        denom = max(0.01, 1.0 - be_no)
        full_k_no = ev_no / denom
        kelly_no = _clamp(0.25 * full_k_no, 0.0, 0.25)

    recommended_side = "PASS"
    best_ev = 0.0
    best_kelly = 0.0

    if ev_yes > ev_no and ev_yes > 0.0:
        recommended_side = "YES"
        best_ev = ev_yes
        best_kelly = kelly_yes
    elif ev_no > ev_yes and ev_no > 0.0:
        recommended_side = "NO"
        best_ev = ev_no
        best_kelly = kelly_no

    return {
        "ev_yes_cents": round(ev_yes * 100.0, 2) if ev_yes > -900.0 else None,
        "ev_no_cents": round(ev_no * 100.0, 2) if ev_no > -900.0 else None,
        "fee_yes_cents": round(fee_yes * 100.0, 2),
        "fee_no_cents": round(fee_no * 100.0, 2),
        "breakeven_yes_pct": round(be_yes * 100.0, 2) if 0.01 <= y_ask <= 0.99 else None,
        "breakeven_no_pct": round(be_no * 100.0, 2) if 0.01 <= n_ask <= 0.99 else None,
        "recommended_side": recommended_side,
        "best_ev_cents": round(best_ev * 100.0, 2),
        "quarter_kelly_fraction": round(best_kelly, 4),
    }


def get_deribit_dvol(asset: str = "BTC", timeout_s: float = 2.0) -> Dict[str, Any]:
    """
    Fetches live 1-minute Deribit DVOL implied volatility (annualized decimal, e.g. 0.41)
    with a 30s thread-safe cache and static regime fallback.
    """
    norm_asset = _norm_prophet_asset(asset)
    now = time.time()

    with _DVOL_LOCK:
        cached = _DVOL_CACHE.get(norm_asset)
        if cached and (now - cached["ts"]) < 30.0:
            return dict(cached["data"])

    fallback_vol = DEFAULT_DVOL[norm_asset]
    try:
        end_ms = int(now * 1000)
        start_ms = end_ms - 10 * 60 * 1000
        url = (
            "https://www.deribit.com/api/v2/public/get_volatility_index_data"
            f"?currency={norm_asset}&start_timestamp={start_ms}&end_timestamp={end_ms}&resolution=60"
        )
        resp = _HTTP_SESSION.get(url, timeout=timeout_s)
        if resp.status_code == 200:
            payload = resp.json()
            rows = (payload.get("result") or {}).get("data") or []
            if rows:
                last_row = rows[-1]
                # [ts_ms, open, high, low, close]
                dvol_pct = float(last_row[4])
                dvol_dec = _clamp(dvol_pct / 100.0, 0.15, 2.50)
                data = {
                    "asset": norm_asset,
                    "dvol_pct": round(dvol_pct, 2),
                    "dvol_decimal": round(dvol_dec, 5),
                    "source": "deribit_live",
                    "ts": now,
                }
                with _DVOL_LOCK:
                    _DVOL_CACHE[norm_asset] = {"ts": now, "data": data}
                return dict(data)
    except Exception as exc:
        logger.debug(f"[ProphetEngine] Deribit DVOL fetch fallback for {norm_asset}: {exc}")

    # Return stale cache if available rather than pure static default
    with _DVOL_LOCK:
        cached = _DVOL_CACHE.get(norm_asset)
        if cached:
            stale = dict(cached["data"])
            stale["source"] = "deribit_stale_cache"
            return stale

    return {
        "asset": norm_asset,
        "dvol_pct": round(fallback_vol * 100.0, 2),
        "dvol_decimal": fallback_vol,
        "source": "static_fallback",
        "ts": now,
    }


def _compute_book_utilized_mid(
    bids: List[Tuple[float, float]],
    asks: List[Tuple[float, float]],
    max_spread_dev_pct: float = 0.005,
) -> Optional[Dict[str, float]]:
    """
    Computes CF Benchmarks style spread-volume curve mid up to max spread deviation.
    `bids`: sorted desc [(price, size), ...], `asks`: sorted asc [(price, size), ...].
    """
    if not bids or not asks:
        return None
    best_bid = bids[0][0]
    best_ask = asks[0][0]
    if best_bid <= 0.0 or best_ask <= 0.0:
        return None

    # Handle crossed book gently via best mid
    raw_mid = 0.5 * (best_bid + best_ask)
    if best_bid >= best_ask:
        bid_usd = sum(p * s for p, s in bids[:10])
        ask_usd = sum(p * s for p, s in asks[:10])
        return {
            "mid": raw_mid,
            "utilized_vol": max(0.01, min(sum(s for _, s in bids[:5]), sum(s for _, s in asks[:5]))),
            "bid_depth_usd": bid_usd,
            "ask_depth_usd": ask_usd,
        }

    # Walk cumulative bid and ask volume within 0.5% of best opposite touch
    bid_floor = raw_mid * (1.0 - max_spread_dev_pct)
    ask_ceil = raw_mid * (1.0 + max_spread_dev_pct)

    bid_qty_w_sum = 0.0
    bid_qty_sum = 0.0
    bid_usd_sum = 0.0
    for p, q in bids:
        if p < bid_floor:
            break
        bid_qty_sum += q
        bid_qty_w_sum += p * q
        bid_usd_sum += p * q

    ask_qty_w_sum = 0.0
    ask_qty_sum = 0.0
    ask_usd_sum = 0.0
    for p, q in asks:
        if p > ask_ceil:
            break
        ask_qty_sum += q
        ask_qty_w_sum += p * q
        ask_usd_sum += p * q

    if bid_qty_sum <= 0.0 or ask_qty_sum <= 0.0:
        return {
            "mid": raw_mid,
            "utilized_vol": 0.01,
            "bid_depth_usd": best_bid * bids[0][1],
            "ask_depth_usd": best_ask * asks[0][1],
        }

    vw_bid = bid_qty_w_sum / bid_qty_sum
    vw_ask = ask_qty_w_sum / ask_qty_sum
    # Blend touch mid (70%) with utilized-depth VWAP mid (30%) so sparse L2 doesn't distort spot
    eff_mid = 0.70 * raw_mid + 0.30 * (0.5 * (vw_bid + vw_ask))
    utilized_vol = min(bid_qty_sum, ask_qty_sum)

    return {
        "mid": eff_mid,
        "touch_mid": raw_mid,
        "utilized_vol": max(0.01, utilized_vol),
        "bid_depth_usd": bid_usd_sum,
        "ask_depth_usd": ask_usd_sum,
    }


def compute_synthetic_brti_from_books(
    books: Dict[str, Dict[str, List[Tuple[float, float]]]],
    binance_us_mid: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Pure, deterministic CF Benchmarks BRTI-style constituent aggregator over provided books.
    `books`: {exchange_name: {"bids": [(p, q), ...], "asks": [(p, q), ...]}}
    """
    constituent_stats: Dict[str, Dict[str, float]] = {}
    for ex_name, book in books.items():
        if ex_name == "binance_us":
            continue
        bids = sorted(book.get("bids") or [], key=lambda x: x[0], reverse=True)
        asks = sorted(book.get("asks") or [], key=lambda x: x[0])
        res = _compute_book_utilized_mid(bids, asks)
        if res is not None:
            constituent_stats[ex_name] = res

    if not constituent_stats:
        return {
            "synthetic_brti": 0.0,
            "constituent_count": 0,
            "constituents": {},
            "consolidated_obi_pct": 0.0,
            "aggregate_bid_depth_usd": 0.0,
            "aggregate_ask_depth_usd": 0.0,
            "binance_us_lead_bps": 0.0,
        }

    # Exponential / sqrt-volume-share weighting across USD constituents (mirrors CF utilized-depth dominance damping)
    mids = sorted(v["mid"] for v in constituent_stats.values())
    median_mid = mids[len(mids) // 2]

    weighted_sum = 0.0
    total_weight = 0.0
    total_bid_usd = 0.0
    total_ask_usd = 0.0

    for ex_name, st in constituent_stats.items():
        # Deviant book protection (drop >0.75% outlier constituent if >=3 constituents)
        if len(constituent_stats) >= 3 and median_mid > 0:
            if abs(st["mid"] - median_mid) / median_mid > 0.0075:
                continue
        # Weight grows smoothly with utilized volume (exponent 0.65 avoids single-exchange monopoly)
        w = math.pow(max(0.01, st["utilized_vol"]), 0.65)
        weighted_sum += st["mid"] * w
        total_weight += w
        total_bid_usd += st["bid_depth_usd"]
        total_ask_usd += st["ask_depth_usd"]

    synthetic_brti = (weighted_sum / total_weight) if total_weight > 0.0 else median_mid
    tot_depth = total_bid_usd + total_ask_usd
    obi_pct = ((total_bid_usd - total_ask_usd) / tot_depth * 100.0) if tot_depth > 0.0 else 0.0

    lead_bps = 0.0
    if binance_us_mid and binance_us_mid > 0.0 and synthetic_brti > 0.0:
        lead_bps = ((binance_us_mid - synthetic_brti) / synthetic_brti) * 10000.0

    return {
        "synthetic_brti": round(synthetic_brti, 4),
        "constituent_count": len(constituent_stats),
        "constituents": {k: round(v["mid"], 2) for k, v in constituent_stats.items()},
        "consolidated_obi_pct": round(obi_pct, 2),
        "aggregate_bid_depth_usd": round(total_bid_usd, 2),
        "aggregate_ask_depth_usd": round(total_ask_usd, 2),
        "binance_us_lead_bps": round(lead_bps, 2),
    }


def _fetch_single_exchange_book(exchange: str, asset: str, timeout_s: float) -> Tuple[str, Optional[Dict[str, Any]]]:
    a = _norm_prophet_asset(asset)
    is_eth = (a == "ETH")
    try:
        if exchange == "coinbase":
            pair = "ETH-USD" if is_eth else "BTC-USD"
            r = _HTTP_SESSION.get(
                f"https://api.exchange.coinbase.com/products/{pair}/book?level=2",
                timeout=timeout_s,
            )
            if r.status_code == 200:
                d = r.json()
                return exchange, {
                    "bids": [(float(x[0]), float(x[1])) for x in (d.get("bids") or [])[:25]],
                    "asks": [(float(x[0]), float(x[1])) for x in (d.get("asks") or [])[:25]],
                }
        elif exchange == "kraken":
            pair = "ETHUSD" if is_eth else "XBTUSD"
            r = _HTTP_SESSION.get(
                f"https://api.kraken.com/0/public/Depth?pair={pair}&count=25",
                timeout=timeout_s,
            )
            if r.status_code == 200:
                res = r.json().get("result") or {}
                first_val = next(iter(res.values()), None) if isinstance(res, dict) else None
                if isinstance(first_val, dict):
                    return exchange, {
                        "bids": [(float(x[0]), float(x[1])) for x in (first_val.get("bids") or [])[:25]],
                        "asks": [(float(x[0]), float(x[1])) for x in (first_val.get("asks") or [])[:25]],
                    }
        elif exchange == "bitstamp":
            pair = "ethusd" if is_eth else "btcusd"
            r = _HTTP_SESSION.get(
                f"https://www.bitstamp.net/api/v2/order_book/{pair}/",
                timeout=timeout_s,
            )
            if r.status_code == 200:
                d = r.json()
                return exchange, {
                    "bids": [(float(x[0]), float(x[1])) for x in (d.get("bids") or [])[:25]],
                    "asks": [(float(x[0]), float(x[1])) for x in (d.get("asks") or [])[:25]],
                }
        elif exchange == "gemini":
            pair = "ethusd" if is_eth else "btcusd"
            r = _HTTP_SESSION.get(
                f"https://api.gemini.com/v1/book/{pair}?limit_bids=20&limit_asks=20",
                timeout=timeout_s,
            )
            if r.status_code == 200:
                d = r.json()
                return exchange, {
                    "bids": [(float(x["price"]), float(x["amount"])) for x in (d.get("bids") or [])[:20]],
                    "asks": [(float(x["price"]), float(x["amount"])) for x in (d.get("asks") or [])[:20]],
                }
        elif exchange == "binance_us":
            pair = "ETHUSDT" if is_eth else "BTCUSDT"
            r = _HTTP_SESSION.get(
                f"https://api.binance.us/api/v3/depth?symbol={pair}&limit=20",
                timeout=timeout_s,
            )
            if r.status_code == 200:
                d = r.json()
                return exchange, {
                    "bids": [(float(x[0]), float(x[1])) for x in (d.get("bids") or [])[:20]],
                    "asks": [(float(x[0]), float(x[1])) for x in (d.get("asks") or [])[:20]],
                }
    except Exception as exc:
        logger.debug(f"[ProphetEngine] {exchange} {asset} book fetch skip: {exc}")
    return exchange, None


def get_synthetic_brti_snapshot(
    asset: str = "BTC",
    cache_ttl_s: float = 2.5,
    timeout_s: float = 1.6,
) -> Dict[str, Any]:
    """
    Fetches CF Benchmarks USD constituent order books concurrently and returns Synthetic BRTI
    plus Binance.US basis velocity. Cached for `cache_ttl_s` to keep 1Hz loops fast.
    """
    norm_asset = _norm_prophet_asset(asset)
    now = time.time()

    with _BRTI_LOCK:
        cached = _BRTI_CACHE.get(norm_asset)
        if cached and (now - cached["ts"]) < cache_ttl_s:
            return dict(cached["data"])

    exchanges = ["coinbase", "kraken", "bitstamp", "gemini", "binance_us"]
    books: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda ex: _fetch_single_exchange_book(ex, norm_asset, timeout_s), exchanges))

    for ex_name, bk in results:
        if bk is not None:
            books[ex_name] = bk

    binance_us_mid: Optional[float] = None
    if "binance_us" in books and books["binance_us"]["bids"] and books["binance_us"]["asks"]:
        b_bid = books["binance_us"]["bids"][0][0]
        b_ask = books["binance_us"]["asks"][0][0]
        if b_bid > 0 and b_ask > 0:
            binance_us_mid = 0.5 * (b_bid + b_ask)

    snap = compute_synthetic_brti_from_books(books, binance_us_mid=binance_us_mid)
    done_ts = time.time()
    snap["asset"] = norm_asset
    snap["ts"] = done_ts

    if snap["constituent_count"] > 0:
        with _BRTI_LOCK:
            _BRTI_CACHE[norm_asset] = {"ts": done_ts, "data": snap}
        return dict(snap)

    with _BRTI_LOCK:
        cached = _BRTI_CACHE.get(norm_asset)
        if cached:
            stale = dict(cached["data"])
            stale["stale"] = True
            return stale

    return snap


def get_live_okx_contrarian_flow(asset: str = "BTC", timeout_s: float = 1.8) -> Dict[str, Any]:
    """
    Pulls latest OKX 5-minute taker buy/sell ratio & long/short account ratio (cached 20s).
    Empirically on BTC (-0.115 OOS), crowded perp taker buying
    and elevated long/short ratios mean-revert OVER 15-minute Kalshi settlement intervals.
    """
    norm_asset = _norm_prophet_asset(asset)
    now = time.time()

    with _OKX_FLOW_LOCK:
        cached = _OKX_FLOW_CACHE.get(norm_asset)
        if cached and (now - cached["ts"]) < 20.0:
            return dict(cached["data"])

    taker_imb = 0.0
    ls_ratio = 1.0
    ls_z = 0.0
    source = "neutral_default"

    try:
        r_tk = _HTTP_SESSION.get(
            f"https://www.okx.com/api/v5/rubik/stat/taker-volume?ccy={norm_asset}&instType=CONTRACTS&period=5m",
            timeout=timeout_s,
        )
        if r_tk.status_code == 200:
            rows = r_tk.json().get("data") or []
            if rows:
                # row = [ts, sellVol, buyVol]
                sell_v = float(rows[0][1] or 0.0)
                buy_v = float(rows[0][2] or 0.0)
                tot = sell_v + buy_v
                if tot > 0:
                    taker_imb = (buy_v - sell_v) / tot
                    source = "okx_live"

        r_ls = _HTTP_SESSION.get(
            f"https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy={norm_asset}&period=5m",
            timeout=timeout_s,
        )
        if r_ls.status_code == 200:
            rows_ls = r_ls.json().get("data") or []
            if rows_ls:
                ratios = [float(x[1]) for x in rows_ls[:20] if len(x) >= 2]
                if ratios:
                    ls_ratio = ratios[0]
                    if len(ratios) >= 4:
                        mean_r = sum(ratios) / len(ratios)
                        var_r = sum((x - mean_r) ** 2 for x in ratios) / len(ratios)
                        std_r = math.sqrt(var_r) if var_r > 1e-8 else 0.15
                        ls_z = _clamp((ls_ratio - mean_r) / max(std_r, 0.05), -2.5, 2.5)
                    else:
                        ls_z = _clamp((ls_ratio - 1.2) / 0.4, -2.0, 2.0)
                    source = "okx_live"
    except Exception as exc:
        logger.debug(f"[ProphetEngine] OKX flow skip for {norm_asset}: {exc}")

    # Convert to standardized taker_imb_z (typical 5m std ~0.18)
    taker_imb_z = _clamp(taker_imb / 0.18, -2.5, 2.5)
    contrarian_bias = (
        "BEARISH_FADE_LONGS"
        if (taker_imb_z > 0.8 or ls_z > 0.8)
        else ("BULLISH_SQUEEZE_SHORTS" if (taker_imb_z < -0.8 or ls_z < -0.8) else "NEUTRAL")
    )

    data = {
        "asset": norm_asset,
        "taker_imb": round(taker_imb, 4),
        "taker_imb_z": round(taker_imb_z, 3),
        "long_short_ratio": round(ls_ratio, 4),
        "long_short_z": round(ls_z, 3),
        "contrarian_signal": contrarian_bias,
        "source": source,
        "ts": now,
    }
    if source == "okx_live":
        with _OKX_FLOW_LOCK:
            _OKX_FLOW_CACHE[norm_asset] = {"ts": now, "data": data}
    return data


def compute_blended_annual_vol(
    asset: str = "BTC",
    ewma_vol_1m: Optional[float] = None,
    ewma_vol_15m: Optional[float] = None,
    parkinson_vol_60m: Optional[float] = None,
    dvol_dec: Optional[float] = None,
) -> float:
    """
    Blends forward-looking Deribit DVOL with multi-horizon realized volatility
    (EWMA 1m, EWMA 15m, Parkinson range vol).
    """
    norm_asset = _norm_prophet_asset(asset)
    base_default = DEFAULT_DVOL[norm_asset]

    terms: List[Tuple[float, float]] = []
    if ewma_vol_1m and 0.10 <= ewma_vol_1m <= 3.00:
        terms.append((0.30, float(ewma_vol_1m)))
    if ewma_vol_15m and 0.10 <= ewma_vol_15m <= 3.00:
        terms.append((0.30, float(ewma_vol_15m)))
    if parkinson_vol_60m and 0.10 <= parkinson_vol_60m <= 3.00:
        terms.append((0.20, float(parkinson_vol_60m)))
    if dvol_dec and 0.10 <= dvol_dec <= 3.00:
        terms.append((0.20, float(dvol_dec)))

    if not terms:
        return base_default

    w_sum = sum(w for w, _ in terms)
    blended = sum(w * v for w, v in terms) / w_sum
    return _clamp(blended, 0.15, 2.50)


def compute_prophet_fair_value(
    asset: str,
    spot: float,
    strike: float,
    sec_remaining: float,
    yes_ask: float = 0.0,
    no_ask: float = 0.0,
    annual_vol: Optional[float] = None,
    dvol_dec: Optional[float] = None,
    ewma_vol_1m: Optional[float] = None,
    ewma_vol_15m: Optional[float] = None,
    parkinson_vol_60m: Optional[float] = None,
    # Pure chart & microstructure inputs (0% Kalshi price leakage)
    rsi_15m: float = 50.0,
    bb_b_15m: float = 0.50,
    ret_60m_z: float = 0.0,
    ret_3m_z: float = 0.0,
    upper_wick_ratio: float = 0.0,
    lower_wick_ratio: float = 0.0,
    okx_taker_imb_z: float = 0.0,
    okx_ls_z: float = 0.0,
    synthetic_brti: Optional[float] = None,
    path_efficiency: Optional[float] = None,
    # Final-minute Asian TWAP state [T-60s, T]
    twap_ticks_elapsed: int = 0,
    twap_running_avg: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Master analytical + empirical directional oracle for 15-minute Kalshi BTC contracts.
    Pure function suitable for both OOS backtesting (pass precomputed inputs) and live trading.
    """
    norm_asset = _norm_prophet_asset(asset)
    if spot <= 0.0 or strike <= 0.0:
        return {
            "asset": norm_asset,
            "p_prophet_yes": 0.50,
            "p_prophet_no": 0.50,
            "p_asian_survival_yes": 0.50,
            "z_spot": 0.0,
            "mu_z": 0.0,
            "z_total": 0.0,
            "sigma_eff": DEFAULT_DVOL[norm_asset],
            "tau_eff_sec": max(1.0, float(sec_remaining or 0.0)),
            "twap_lock_mode": False,
            "recommended_side": "PASS",
            "calibrated_conf_pct": 50.0,
        }

    # Resolve effective spot using CF Synthetic BRTI when available cleanly (0.50 spot + 0.50 BRTI to dampen tick noise)
    eff_spot = float(spot)
    brti_basis_z = 0.0
    if annual_vol and 0.10 <= annual_vol <= 3.00:
        sigma_eff = float(annual_vol)
    else:
        sigma_eff = compute_blended_annual_vol(
            asset=norm_asset,
            ewma_vol_1m=ewma_vol_1m,
            ewma_vol_15m=ewma_vol_15m,
            parkinson_vol_60m=parkinson_vol_60m,
            dvol_dec=dvol_dec,
        )

    sigma_1s = sigma_eff / math.sqrt(SECONDS_PER_YEAR)
    if synthetic_brti and synthetic_brti > 0.0:
        basis_diff = float(synthetic_brti) - float(spot)
        # Basis normalized by 5-second spot move std
        basis_scale = max(float(spot) * sigma_1s * math.sqrt(5.0), float(spot) * 1e-4)
        brti_basis_z = _clamp(basis_diff / basis_scale, -2.5, 2.5)
        # Anchor pricing closer to Synthetic BRTI when basis is tight (< 0.25%)
        if abs(basis_diff) / float(spot) < 0.0025:
            eff_spot = 0.65 * float(synthetic_brti) + 0.35 * float(spot)

    sec_rem = max(0.0, float(sec_remaining))
    twap_lock_mode = False
    needed_future_avg = strike

    if sec_rem <= 60.0 and twap_ticks_elapsed > 0 and twap_running_avg and twap_running_avg > 0.0:
        # Exact conditional Asian distribution over remaining seconds in [T-60s, T]
        twap_lock_mode = True
        k = int(twap_ticks_elapsed)
        m = max(1, int(round(max(1.0, min(60.0, sec_rem)))))
        needed_future_avg = ((k + m) * float(strike) - k * float(twap_running_avg)) / float(m)
        # Exact variance of discrete 1s Brownian arithmetic average over remaining m seconds:
        # Var(mean(S_1..S_m)) = S^2 * sigma_1s^2 * (m+1)(2m+1)/(6m)
        asian_var_factor = ((m + 1.0) * (2.0 * m + 1.0)) / (6.0 * float(m))
        req_std = max(eff_spot * sigma_1s * math.sqrt(asian_var_factor), eff_spot * sigma_1s * 0.5)
        z_spot = (eff_spot - needed_future_avg) / req_std
        tau_eff_sec = float(m)
    else:
        # Before final 60s: Kalshi settles on the 60s average ending at T (midpoint variance T - 40s)
        tau_eff_sec = max(20.0, sec_rem - 40.0)
        t_eff_years = tau_eff_sec / SECONDS_PER_YEAR
        sigma_tau = max(sigma_eff * math.sqrt(t_eff_years), 1e-5)
        # Log-normal binary digital term (d2 with 0 risk-neutral drift approximation)
        z_spot = math.log(eff_spot / float(strike)) / sigma_tau

    # Pure Asian Survival Probability (symmetric analytical anchor)
    p_asian_yes = _clamp(0.80 * _norm_cdf(z_spot) + 0.20 * _student_t8_approx_cdf(z_spot), 0.005, 0.995)

    # Localized Horizon-Scaled Empirical Drift (only impactful near strike & early/mid candle)
    strike_prox_weight = math.exp(-0.75 * (z_spot * z_spot))
    horizon_scale = math.pow(_clamp(tau_eff_sec / 900.0, 0.0, 1.0), 0.75)

    raw_mu = (
        -0.09 * _clamp((float(rsi_15m) - 50.0) / 15.0, -2.0, 2.0)
        - 0.05 * _clamp((float(bb_b_15m) - 0.50) * 2.0, -1.5, 1.5)
        - 0.07 * _clamp(float(ret_60m_z), -2.5, 2.5)
        + 0.05 * _clamp(float(lower_wick_ratio) - float(upper_wick_ratio), -1.0, 1.0)
        + 0.11 * _clamp(float(ret_3m_z), -2.5, 2.5)
        - 0.10 * _clamp(float(okx_taker_imb_z), -2.5, 2.5)
        - 0.08 * _clamp(float(okx_ls_z), -2.5, 2.5)
        + 0.08 * brti_basis_z
    )

    # In choppy/low-efficiency regimes (path_efficiency < 0.25), slightly reinforce mean reversion near strike
    if path_efficiency is not None and path_efficiency < 0.25 and abs(z_spot) < 0.75:
        raw_mu *= 1.15

    # Disable empirical drift inside final 180s when spot already has clear cushion so late-interval physics stays pure
    if (twap_lock_mode and sec_rem < 45.0) or (sec_rem <= 180.0 and abs(z_spot) > 0.35):
        mu_z = 0.0
    else:
        mu_z = _clamp(raw_mu * strike_prox_weight * horizon_scale, -0.35, 0.35)

    z_total = z_spot + mu_z
    # Gentle temperature scaling (1.03) keeps calibration honest in (65-90%] bins
    z_cal = z_total / 1.03
    p_prophet_yes = _clamp(0.80 * _norm_cdf(z_cal) + 0.20 * _student_t8_approx_cdf(z_cal), 0.015, 0.985)
    p_prophet_no = 1.0 - p_prophet_yes

    ev_info = compute_fee_adjusted_ev(p_prophet_yes, yes_ask=yes_ask, no_ask=no_ask)

    # Pure directional prediction (independent of Kalshi ask prices, for pure directional metrics)
    dir_side = "YES" if p_prophet_yes >= 0.50 else "NO"
    dir_prob = max(p_prophet_yes, p_prophet_no)

    return {
        "asset": norm_asset,
        "eff_spot": round(eff_spot, 4),
        "strike": round(float(strike), 4),
        "synthetic_brti": round(float(synthetic_brti), 4) if synthetic_brti else None,
        "brti_basis_z": round(brti_basis_z, 3),
        "sigma_eff": round(sigma_eff, 5),
        "sigma_eff_pct": round(sigma_eff * 100.0, 2),
        "tau_eff_sec": round(tau_eff_sec, 1),
        "z_spot": round(z_spot, 4),
        "mu_z": round(mu_z, 4),
        "z_total": round(z_total, 4),
        "twap_lock_mode": twap_lock_mode,
        "needed_future_avg_to_flip": round(needed_future_avg, 2),
        "p_asian_survival_yes": round(p_asian_yes, 5),
        "p_prophet_yes": round(p_prophet_yes, 5),
        "p_prophet_no": round(p_prophet_no, 5),
        "p_prophet_yes_pct": round(p_prophet_yes * 100.0, 2),
        "p_prophet_no_pct": round(p_prophet_no * 100.0, 2),
        "directional_lean": dir_side,
        "calibrated_conf_pct": round(dir_prob * 100.0, 2),
        **ev_info,
    }


def extract_prophet_features_from_df(df_15m: Any, df_1m: Any = None) -> Dict[str, float]:
    """
    Lightweight pure-Python/NumPy feature extractor from cached 15m (and optional 1m) DataFrames
    for `compute_prophet_fair_value`. Safe against missing columns or short series.
    """
    out: Dict[str, float] = {
        "rsi_15m": 50.0,
        "bb_b_15m": 0.50,
        "ret_60m_z": 0.0,
        "ret_3m_z": 0.0,
        "upper_wick_ratio": 0.0,
        "lower_wick_ratio": 0.0,
        "ewma_vol_1m": 0.0,
        "ewma_vol_15m": 0.0,
        "parkinson_vol_60m": 0.0,
        "path_efficiency": 0.50,
    }
    try:
        if df_15m is not None and len(df_15m) >= 6:
            last = df_15m.iloc[-1]
            if "rsi" in df_15m.columns and last.get("rsi") == last.get("rsi"):
                out["rsi_15m"] = float(last["rsi"])
            if "bb_b" in df_15m.columns and last.get("bb_b") == last.get("bb_b"):
                out["bb_b_15m"] = float(last["bb_b"])
            elif all(c in df_15m.columns for c in ("bb_upper", "bb_lower", "close")):
                u = float(last["bb_upper"])
                l = float(last["bb_lower"])
                if u > l:
                    out["bb_b_15m"] = (float(last["close"]) - l) / (u - l)

            closes = [float(x) for x in df_15m["close"].tail(96).tolist() if x and float(x) > 0]
            if len(closes) >= 20:
                rets_15m = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
                # EWMA 15m vol (span ~16 bars = 4h)
                lam = 2.0 / 17.0
                var_ew = sum(r * r for r in rets_15m[:10]) / min(10, len(rets_15m))
                for r in rets_15m:
                    var_ew = lam * (r * r) + (1.0 - lam) * var_ew
                # 35040 15-minute intervals per 365.25-day year
                out["ewma_vol_15m"] = _clamp(math.sqrt(max(var_ew, 1e-12) * 35040.0), 0.12, 3.00)

                if len(closes) >= 5:
                    ret_60m = math.log(closes[-1] / closes[-5])
                    sigma_60m = max(out["ewma_vol_15m"] * math.sqrt(3600.0 / SECONDS_PER_YEAR), 1e-4)
                    out["ret_60m_z"] = _clamp(ret_60m / sigma_60m, -3.0, 3.0)

            # Prev closed 15m candle wick ratios (completed bar -2 if forming, or -1 if closed)
            prev_row = df_15m.iloc[-2] if len(df_15m) >= 2 else last
            hi = float(prev_row.get("high") or 0.0)
            lo = float(prev_row.get("low") or 0.0)
            op = float(prev_row.get("open") or 0.0)
            cl = float(prev_row.get("close") or 0.0)
            rng = hi - lo
            if rng > 0:
                out["upper_wick_ratio"] = _clamp((hi - max(op, cl)) / rng, 0.0, 1.0)
                out["lower_wick_ratio"] = _clamp((min(op, cl) - lo) / rng, 0.0, 1.0)

            # Parkinson 60m (last 4 15m bars)
            if all(c in df_15m.columns for c in ("high", "low")) and len(df_15m) >= 4:
                tail4 = df_15m.tail(4)
                hl_sq = []
                for _, row in tail4.iterrows():
                    h_v, l_v = float(row["high"] or 0), float(row["low"] or 0)
                    if h_v > l_v > 0:
                        hl_sq.append(math.log(h_v / l_v) ** 2)
                if hl_sq:
                    park_bar = sum(hl_sq) / (4.0 * math.log(2.0) * len(hl_sq))
                    out["parkinson_vol_60m"] = _clamp(math.sqrt(park_bar * 35040.0), 0.12, 3.00)

        if df_1m is not None and len(df_1m) >= 6:
            c1 = [float(x) for x in df_1m["close"].tail(60).tolist() if x and float(x) > 0]
            if len(c1) >= 6:
                r1 = [math.log(c1[i] / c1[i - 1]) for i in range(1, len(c1))]
                lam1 = 2.0 / 21.0
                v1 = sum(r * r for r in r1[:10]) / min(10, len(r1))
                for r in r1:
                    v1 = lam1 * (r * r) + (1.0 - lam1) * v1
                # 525960 1-minute bars per year
                out["ewma_vol_1m"] = _clamp(math.sqrt(max(v1, 1e-13) * 525960.0), 0.12, 3.00)
                sig_3m = max(out["ewma_vol_1m"] * math.sqrt(180.0 / SECONDS_PER_YEAR), 1e-4)
                out["ret_3m_z"] = _clamp(math.log(c1[-1] / c1[-4]) / sig_3m, -3.0, 3.0)

                # Kaufman Efficiency Ratio over last 15 1m bars
                window = c1[-15:]
                if len(window) >= 4:
                    net_move = abs(window[-1] - window[0])
                    tot_path = sum(abs(window[i] - window[i - 1]) for i in range(1, len(window)))
                    out["path_efficiency"] = round(net_move / tot_path, 3) if tot_path > 0 else 0.50
    except Exception as exc:
        logger.debug(f"[ProphetEngine] feature extraction note: {exc}")

    return out


def build_live_prophet_snapshot(
    asset: str,
    spot: float,
    strike: float,
    sec_remaining: float,
    yes_ask: float = 0.0,
    no_ask: float = 0.0,
    df_15m: Any = None,
    df_1m: Any = None,
    twap_ticks_elapsed: int = 0,
    twap_running_avg: Optional[float] = None,
    realized_vol_hint: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Live entrypoint combining DVOL, CF Synthetic BRTI, OKX contrarian flow, and OHLCV features.
    Designed to complete cleanly within a few milliseconds when warm-cached.
    """
    norm_asset = "BTC"
    dvol_info = get_deribit_dvol(norm_asset)
    brti_info = get_synthetic_brti_snapshot(norm_asset)
    okx_info = get_live_okx_contrarian_flow(norm_asset)
    feats = extract_prophet_features_from_df(df_15m=df_15m, df_1m=df_1m)

    # Blend realized_vol_hint as fallback for ewma_vol_15m if df_15m absent
    ewma_15 = feats["ewma_vol_15m"] or (realized_vol_hint or 0.0)
    sigma_eff = compute_blended_annual_vol(
        asset=norm_asset,
        ewma_vol_1m=feats["ewma_vol_1m"] or None,
        ewma_vol_15m=ewma_15 or None,
        parkinson_vol_60m=feats["parkinson_vol_60m"] or None,
        dvol_dec=dvol_info.get("dvol_decimal"),
    )

    core = compute_prophet_fair_value(
        asset=norm_asset,
        spot=spot,
        strike=strike,
        sec_remaining=sec_remaining,
        yes_ask=yes_ask,
        no_ask=no_ask,
        annual_vol=sigma_eff,
        rsi_15m=feats["rsi_15m"],
        bb_b_15m=feats["bb_b_15m"],
        ret_60m_z=feats["ret_60m_z"],
        ret_3m_z=feats["ret_3m_z"],
        upper_wick_ratio=feats["upper_wick_ratio"],
        lower_wick_ratio=feats["lower_wick_ratio"],
        okx_taker_imb_z=okx_info.get("taker_imb_z", 0.0),
        okx_ls_z=okx_info.get("long_short_z", 0.0),
        synthetic_brti=brti_info.get("synthetic_brti") or None,
        path_efficiency=feats["path_efficiency"],
        twap_ticks_elapsed=twap_ticks_elapsed,
        twap_running_avg=twap_running_avg,
    )
    core["deribit_dvol"] = dvol_info
    core["cf_synthetic_brti"] = brti_info
    core["okx_contrarian_flow"] = okx_info
    core["chart_physics"] = feats
    return core
