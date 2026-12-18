
import logging

logger = logging.getLogger(__name__)
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests.exceptions

try:
    from backend.btc.data_fetcher import (get_binance_futures_data,
                                          get_coinbase_orderbook_imbalance,
                                          get_fear_and_greed_index)
    from backend.btc.indicators import (add_all_indicators, compute_ema,
                                        extract_indicator_summary)
    from backend.btc.kalshi_client import get_kalshi_15m_market
    from backend.btc.ml_engine import build_live_ml_features, get_ml_engine
    from backend.btc.news_fetcher import get_news_sentiment_summary
    from backend.btc.pattern_detector import (analyze_market_structure,
                                              analyze_wick_absorption,
                                              detect_candlestick_patterns,
                                              detect_fair_value_gaps,
                                              detect_liquidity_sweeps,
                                              detect_order_blocks)
    from backend.btc.trend_boxes import (compute_last_5_targets,
                                         enrich_targets_with_ml)
    from backend.engine.multi_asset_fetcher import \
        fetch_asset_candles as fetch_candles
except ImportError:
    from indicators import add_all_indicators, extract_indicator_summary, compute_ema
    from pattern_detector import (
        detect_candlestick_patterns,
        analyze_market_structure,
        detect_liquidity_sweeps,
        detect_fair_value_gaps,
        detect_order_blocks,
        analyze_wick_absorption
    )
    from kalshi_client import get_kalshi_15m_market
    from trend_boxes import (
        compute_last_5_targets,
        enrich_targets_with_ml
    )
    from ml_engine import build_live_ml_features, get_ml_engine
    from data_fetcher import get_coinbase_orderbook_imbalance, get_binance_futures_data, get_fear_and_greed_index

from .config import THRESHOLDS
from .contract_eval import evaluate_next_15m_contract

_ANALYZER_EXECUTOR = None
_ANALYZER_EXEC_LOCK = threading.Lock()
_ML_TRAIN_LOCK = threading.Lock()
_ML_TRAIN_INFLIGHT = set()


def _get_analyzer_executor() -> ThreadPoolExecutor:
    global _ANALYZER_EXECUTOR
    if _ANALYZER_EXECUTOR is None:
        with _ANALYZER_EXEC_LOCK:
            if _ANALYZER_EXECUTOR is None:
                _ANALYZER_EXECUTOR = ThreadPoolExecutor(max_workers=7, thread_name_prefix="analyzer-io")
    return _ANALYZER_EXECUTOR


def analyze_btc(df: pd.DataFrame, asset: str = "BTC", timeframe: str = "15m") -> dict:
    """
    Complete analysis pipeline for any Bitcoin timeframe (1m, 5m, 15m, 1h, 4h, 1d).
    Takes clean OHLCV DataFrame, calculates indicators, detects patterns,
    evaluates confluence score, and produces trade setup.
    """
    # 0. Dispatch ALL independent I/O fetches concurrently so they overlap with local indicator/pattern math
    _pool = _get_analyzer_executor()
    _fut_1h = _pool.submit(fetch_candles, asset, "1h", limit=50)
    _fut_4h = _pool.submit(fetch_candles, asset, "4h", limit=50)
    _fut_cb_ob = _pool.submit(get_coinbase_orderbook_imbalance, asset=asset)
    _fut_kalshi = _pool.submit(get_kalshi_15m_market, series_ticker=f"KX{asset}15M", allow_synthetic=True)
    _fut_futures = _pool.submit(get_binance_futures_data, asset=asset)
    _fut_fng = _pool.submit(get_fear_and_greed_index)
    _fut_news = _pool.submit(get_news_sentiment_summary)

    # 1. Calculate indicators (runs in parallel with I/O above)
    df_ind = add_all_indicators(df)
    if df_ind is None or df_ind.empty:
        logger.warning(f"[Analyzer] Empty DataFrame after adding indicators for {asset} {timeframe}. Returning neutral fallback.")
        return {
            "timestamp": datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %I:%M:%S %p ET"),
            "price": 0.0, "direction": "NEUTRAL / CHOPPY", "primary_bias": "NEUTRAL",
            "confluence_score": 0, "confidence_percent": 50,
            "reasons_bullish": [], "reasons_bearish": ["No candle data available"],
            "detected_patterns": [], "market_structure": {}, "indicators": {},
            "trade_setup": {"action": "WAIT", "reason": "Insufficient data"}
        }
    ind_summary = extract_indicator_summary(df_ind)

    # Collect MTF Macro Alignment results
    macro_trend_1h = "NEUTRAL"
    macro_trend_4h = "NEUTRAL"
    try:
        df_1h = _fut_1h.result(timeout=4.0)
        df_4h = _fut_4h.result(timeout=4.0)
        if df_1h is not None and not df_1h.empty:
            ema50_1h = compute_ema(df_1h["close"], 50).iloc[-1]
            macro_trend_1h = "BULLISH" if float(df_1h.iloc[-1]["close"]) > float(ema50_1h) else "BEARISH"
        if df_4h is not None and not df_4h.empty:
            ema50_4h = compute_ema(df_4h["close"], 50).iloc[-1]
            macro_trend_4h = "BULLISH" if float(df_4h.iloc[-1]["close"]) > float(ema50_4h) else "BEARISH"
    except Exception as e:
        logger.warning(f"MTF Macro Alignment Fetching failed: {e}")

    # 2. Detect candlestick patterns, market structure, sweeps, FVGs, & wicks
    patterns = detect_candlestick_patterns(df_ind)
    structure = analyze_market_structure(df_ind)
    sweeps = detect_liquidity_sweeps(df_ind)
    fvgs = detect_fair_value_gaps(df_ind)
    obs = detect_order_blocks(df_ind)
    wicks = analyze_wick_absorption(df_ind)

    curr_price = float(df_ind.iloc[-1]["close"])
    atr = ind_summary.get("atr", curr_price * 0.005)

    # 3. Calculate Confluence Score
    score = 0
    bullish_reasons = []
    bearish_reasons = []

    # --- A. Trend & Moving Averages (Weight: up to +-30) ---
    # Macro Trend (EMA 200)
    if ind_summary.get("macro_bull") is True:
        score += 3
        bullish_reasons.append(f"Price above 200 EMA (${ind_summary['ema_200']:.1f}) - Macro Bullish (+3)")
    elif ind_summary.get("macro_bull") is False:
        score -= 3
        bearish_reasons.append(f"Price below 200 EMA (${ind_summary['ema_200']:.1f}) - Macro Bearish (-3)")

    # EMA Ribbon (9 / 21 / 50)
    if ind_summary.get("bullish_ribbon"):
        score += 12
        bullish_reasons.append("Bullish EMA Ribbon (EMA 9 > 21 > 50 aligned) (+12)")
    elif ind_summary.get("bearish_ribbon"):
        score -= 12
        bearish_reasons.append("Bearish EMA Ribbon (EMA 9 < 21 < 50 aligned) (-12)")
    else:
        # Partial alignment
        if ind_summary.get("ema_9", 0) > ind_summary.get("ema_21", 0):
            score += 4
            bullish_reasons.append("Short-term EMA 9 above EMA 21 (+4)")
        else:
            score -= 4
            bearish_reasons.append("Short-term EMA 9 below EMA 21 (-4)")

    # EMA Crossover
    if ind_summary.get("ema_cross") == "BULLISH_CROSS":
        score += 8
        bullish_reasons.append("Recent Bullish EMA 9/21 Golden Crossover (+8)")
    elif ind_summary.get("ema_cross") == "BEARISH_CROSS":
        score -= 8
        bearish_reasons.append("Recent Bearish EMA 9/21 Death Crossover (-8)")

    # --- B. Candlestick Patterns (Weight: up to +-30) ---
    for p in patterns:
        p_name = p["name"]
        p_type = p["type"]
        p_strength = p.get("strength", 1)
        base_points = p_strength * 8  # 8, 16, 24 pts

        if p_type == "BULLISH":
            score += base_points
            bullish_reasons.append(f"Candlestick: {p_name} detected (+{base_points})")
        elif p_type == "BEARISH":
            score -= base_points
            bearish_reasons.append(f"Candlestick: {p_name} detected (-{base_points})")

    # --- C. Momentum & Divergence (Weight: up to +-25) ---
    # RSI Divergences (Highest weight momentum factor)
    for div in ind_summary.get("divergences", []):
        if div["type"] == "BULLISH_RSI_DIVERGENCE":
            score += 20
            bullish_reasons.append(f"HIGH CONVICTION: Bullish RSI Divergence ({div['description']}) (+20)")
        elif div["type"] == "BEARISH_RSI_DIVERGENCE":
            score -= 20
            bearish_reasons.append(f"HIGH CONVICTION: Bearish RSI Divergence ({div['description']}) (-20)")

    # CVD Divergences
    for cdiv in ind_summary.get("cvd_divergences", []):
        if cdiv["type"] == "BULLISH_CVD_DIVERGENCE":
            score += 18
            bullish_reasons.append(f"CVD: Bullish Volume Delta Divergence ({cdiv['description']}) (+18)")
        elif cdiv["type"] == "BEARISH_CVD_DIVERGENCE":
            score -= 18
            bearish_reasons.append(f"CVD: Bearish Volume Delta Divergence ({cdiv['description']}) (-18)")

    # RSI condition
    rsi = ind_summary.get("rsi", 50)
    if rsi <= 30:
        score += 8
        bullish_reasons.append(f"RSI deeply oversold at {rsi:.1f} (Mean-reversion bounce likely) (+8)")
    elif rsi >= 70:
        score -= 8
        bearish_reasons.append(f"RSI overbought at {rsi:.1f} (Overextended pullback risk) (-8)")
    elif 50 <= rsi < 65:
        score += 3
        bullish_reasons.append(f"RSI positive momentum at {rsi:.1f} (+3)")
    elif 35 < rsi < 50:
        score -= 3
        bearish_reasons.append(f"RSI negative momentum at {rsi:.1f} (-3)")

    # MACD crossover & histogram
    if ind_summary.get("macd_cross") == "BULLISH_CROSS":
        score += 10
        bullish_reasons.append("MACD Line crossed above Signal Line (+10)")
    elif ind_summary.get("macd_cross") == "BEARISH_CROSS":
        score -= 10
        bearish_reasons.append("MACD Line crossed below Signal Line (-10)")

    if ind_summary.get("macd_hist_direction") == "EXPANDING_UP":
        score += 4
        bullish_reasons.append("MACD histogram expanding upward (+4)")
    else:
        score -= 4
        bearish_reasons.append("MACD histogram expanding downward (-4)")

    # --- D. Market Structure & Volume (Weight: up to +-15) ---
    trend_bias = structure.get("trend_bias", "NEUTRAL")
    if trend_bias == "BULLISH":
        score += 8
        bullish_reasons.append("Market Structure: Higher Highs & Higher Lows (+8)")
    elif trend_bias == "BEARISH":
        score -= 8
        bearish_reasons.append("Market Structure: Lower Highs & Lower Lows (-8)")

    if structure.get("bos"):
        bos = structure["bos"]
        if bos["type"] == "BULLISH_BOS":
            score += 7
            bullish_reasons.append(f"Structure Breakout: {bos['description']} (+7)")
        elif bos["type"] == "BEARISH_BOS":
            score -= 7
            bearish_reasons.append(f"Structure Breakdown: {bos['description']} (-7)")

    if structure.get("choch"):
        choch = structure["choch"]
        if choch["type"] == "BULLISH_CHOCH":
            score += 10
            bullish_reasons.append(f"Trend Shift: {choch['description']} (+10)")
        elif choch["type"] == "BEARISH_CHOCH":
            score -= 10
            bearish_reasons.append(f"Trend Shift: {choch['description']} (-10)")

    if structure.get("double_pattern"):
        dp = structure["double_pattern"]
        if dp["type"] == "DOUBLE_BOTTOM":
            score += 10
            bullish_reasons.append(f"Chart Pattern: {dp['description']} (+10)")
        elif dp["type"] == "DOUBLE_TOP":
            score -= 10
            bearish_reasons.append(f"Chart Pattern: {dp['description']} (-10)")

    # Volume surge
    if ind_summary.get("vol_surge"):
        last_candle_green = df_ind.iloc[-1]["close"] >= df_ind.iloc[-1]["open"]
        if last_candle_green:
            score += 6
            bullish_reasons.append(f"High Volume Surge ({ind_summary['vol_ratio']:.1f}x avg volume) on Green candle (+6)")
        else:
            score -= 6
            bearish_reasons.append(f"High Volume Surge ({ind_summary['vol_ratio']:.1f}x avg volume) on Red candle (-6)")

    # VWAP factor
    if ind_summary.get("vwap"):
        vwap_val = ind_summary["vwap"]
        if ind_summary.get("vwap_status") == "ABOVE_VWAP":
            score += 6
            bullish_reasons.append(f"Holding above Session VWAP (${vwap_val:.1f}) - Buyer edge (+6)")
        else:
            score -= 6
            bearish_reasons.append(f"Trading below Session VWAP (${vwap_val:.1f}) - Seller edge (-6)")

    # Fair Value Gaps (FVG) factor
    for fvg in ind_summary.get("fvgs", [])[-2:]:
        if fvg["type"] == "BULLISH_FVG" and curr_price >= fvg["bottom"]:
            score += 5
            bullish_reasons.append(f"Smart Money: Reacting to {fvg['description']} (+5)")
        elif fvg["type"] == "BEARISH_FVG" and curr_price <= fvg["top"]:
            score -= 5
            bearish_reasons.append(f"Smart Money: Facing {fvg['description']} (-5)")

    # MTF Macro Alignment
    if macro_trend_4h == "BULLISH" and macro_trend_1h == "BULLISH":
        score += 5
        bullish_reasons.append("MTF Alignment: 1H and 4H charts are heavily BULLISH (+5)")
    elif macro_trend_4h == "BEARISH" and macro_trend_1h == "BEARISH":
        score -= 5
        bearish_reasons.append("MTF Alignment: 1H and 4H charts are heavily BEARISH (-5)")
    elif macro_trend_4h == "BULLISH":
        score += 2
        bullish_reasons.append("MTF Macro: 4H trend is BULLISH (+2)")
    elif macro_trend_4h == "BEARISH":
        score -= 2
        bearish_reasons.append("MTF Macro: 4H trend is BEARISH (-2)")

    # Volume Profile Point of Control (POC)
    if ind_summary.get("poc"):
        poc = ind_summary["poc"]
        if curr_price > poc:
            score += 8
            bullish_reasons.append(f"Volume Profile: Trading above 24H Point of Control (${poc:.1f}) (+8)")
            if curr_price <= poc * 1.002:
                score += 10
                bullish_reasons.append("Volume Profile: Perfect rejection bounce off POC Support (+10)")
        elif curr_price < poc:
            score -= 8
            bearish_reasons.append(f"Volume Profile: Trading below 24H Point of Control (${poc:.1f}) (-8)")
            if curr_price >= poc * 0.998:
                score -= 10
                bearish_reasons.append("Volume Profile: Perfect rejection fade off POC Resistance (-10)")

    # CVD Acceleration (Trapped Trader Logic)
    cvd_accel = ind_summary.get("cvd_acceleration", 0.0)
    if cvd_accel > 0 and ind_summary.get("vol_surge"):
        score += 10
        bullish_reasons.append("CVD Acceleration: Fresh aggressive market buying detected (+10)")
    elif cvd_accel < 0 and ind_summary.get("vol_surge"):
        score -= 10
        bearish_reasons.append("CVD Acceleration: Aggressive market selling into volume surge (-10)")
    elif df_ind.iloc[-1]["close"] > df_ind.iloc[-1]["open"] and cvd_accel < 0:
        score -= 5
        bearish_reasons.append("TRAP DETECTED: Green candle with negative CVD (Short covering / Limit Selling absorption) (-5)")
    elif df_ind.iloc[-1]["close"] < df_ind.iloc[-1]["open"] and cvd_accel > 0:
        score += 5
        bullish_reasons.append("TRAP DETECTED: Red candle with positive CVD (Long liquidation / Limit Buying absorption) (+5)")

    # Clamp score to [-100, 100]
    

    # --- F. Derivatives & Market Microstructure (Weight: up to +-40) ---
    cb_ob = {}
    try:
        cb_ob = _fut_cb_ob.result(timeout=4.0) or {}
        imb = float(cb_ob.get('imbalance', 0.0) or 0.0)
        # P0-16: Normalize fraction [-1, 1] -> percent [-100, 100] if caller/mock returns ratio
        if -1.0 <= imb <= 1.0 and imb != 0.0:
            imb *= 100.0
        
        # Check resting liquidity walls
        largest_bid = cb_ob.get('largest_bid_wall')
        largest_ask = cb_ob.get('largest_ask_wall')
        
        if largest_ask and curr_price <= largest_ask <= curr_price * 1.0015:
            score -= 20
            bearish_reasons.append(f"L2 Heatmap: Massive Sell Wall sitting right overhead at ${largest_ask:.2f} (-20)")
        if largest_bid and curr_price >= largest_bid >= curr_price * 0.9985:
            score += 20
            bullish_reasons.append(f"L2 Heatmap: Massive Buy Wall sitting right underneath at ${largest_bid:.2f} (+20)")

        if imb >= 25.0:
            score += 15
            bullish_reasons.append(f"Massive Spot Buy Wall (+{imb:.1f}% Bid Imbalance) (+15)")
        elif imb <= -25.0:
            score -= 15
            bearish_reasons.append(f"Massive Spot Sell Wall ({imb:.1f}% Ask Imbalance) (-15)")
        elif imb >= 10.0:
            score += 5
            bullish_reasons.append(f"Spot Bid Skew (+{imb:.1f}%) (+5)")
        elif imb <= -10.0:
            score -= 5
            bearish_reasons.append(f"Spot Ask Skew ({imb:.1f}%) (-5)")
    except Exception as _e:
        logger.warning(f"[Analyzer] Orderbook imbalance fetch failed: {_e}")

    kalshi_market = None
    try:
        kalshi_market = _fut_kalshi.result(timeout=4.0)
        if kalshi_market:
            yes_prob = kalshi_market.get('yes_prob', 50.0)
            if yes_prob >= 75.0:
                score += 10
                bullish_reasons.append(f"Kalshi Whales Heavily Bullish ({yes_prob}% YES) (+10)")
            elif yes_prob <= 25.0:
                score -= 10
                bearish_reasons.append(f"Kalshi Whales Heavily Bearish ({yes_prob}% YES) (-10)")
            elif yes_prob >= 60.0:
                score += 5
                bullish_reasons.append(f"Kalshi Sentiment Bullish ({yes_prob}% YES) (+5)")
            elif yes_prob <= 40.0:
                score -= 5
                bearish_reasons.append(f"Kalshi Sentiment Bearish ({yes_prob}% YES) (-5)")
    except Exception as _e:
        logger.warning(f"[Analyzer] Kalshi market fetch failed: {_e}")

    futures = None
    try:
        futures = _fut_futures.result(timeout=4.0)
        if futures:
            fr = float(futures.get('funding_rate', 0.0) or 0.0)
            # P0-16: Funding rate from OKX/Binance is a decimal (e.g. 0.0001 = 0.01%, 0.00015 = 0.015%)
            if fr > 0.00015:
                score -= 10
                bearish_reasons.append(f"Retail Over-leveraged Long (High Funding {fr*100:.4f}%) - Liquidation risk (-10)")
            elif fr < -0.00015:
                score += 10
                bullish_reasons.append(f"Retail Heavily Short (Negative Funding {fr*100:.4f}%) - Short squeeze risk (+10)")
    except Exception as _e:
        logger.warning(f"[Analyzer] Binance futures fetch failed: {_e}")

    try:
        news_summary = _fut_news.result(timeout=4.0) or {}
        n_score = news_summary.get("sentiment_score", 0.0)
        
        if n_score >= 0.15:
            score += int(n_score * 15)
            bullish_reasons.append(f"📰 Breaking News: Bullish sentiment (+{n_score:.2f}) (+{int(n_score * 15)})")
        elif n_score <= -0.15:
            score -= int(abs(n_score) * 15)
            bearish_reasons.append(f"📰 Breaking News: Bearish sentiment ({n_score:.2f}) (-{int(abs(n_score) * 15)})")
    except Exception as _e:
        logger.warning(f"[Analyzer] News sentiment fetch failed: {_e}")

    score = max(-100, min(100, score))

    # Determine Direction & Bias
    if score >= 45:
        direction = "STRONG BULLISH (UP)"
        primary_bias = "UP"
    elif score >= 20:
        direction = "BULLISH (UP)"
        primary_bias = "UP"
    elif score <= -45:
        direction = "STRONG BEARISH (DOWN)"
        primary_bias = "DOWN"
    elif score <= -20:
        direction = "BEARISH (DOWN)"
        primary_bias = "DOWN"
    else:
        direction = "NEUTRAL / CHOPPY"
        primary_bias = "NEUTRAL"

    # Confidence calculation: 50% baseline up to 95%
    confidence_percent = int(round(50 + (abs(score) / 100.0) * 45))

    # --- 4. Dynamic Trade Setup Generation ---
    near_support = structure.get("nearest_support") or (curr_price - (1.5 * atr))
    near_resistance = structure.get("nearest_resistance") or (curr_price + (1.5 * atr))

    if primary_bias == "UP":
        sl_distance = max(1.2 * atr, curr_price - near_support)
        sl_distance = min(sl_distance, 2.5 * atr)
        stop_loss = round(curr_price - sl_distance, 2)
        
        # M2: Constrain TP1 to structural resistance if closer than standard 1.5R
        raw_tp1 = curr_price + (1.5 * sl_distance)
        if near_resistance > curr_price:
            tp1_val = min(raw_tp1, near_resistance)
            tp1_val = max(tp1_val, curr_price + (0.5 * atr)) # Ensure minimum viable profit distance
        else:
            tp1_val = raw_tp1
        tp1 = round(tp1_val, 2)
        tp2 = round(max(tp1 + (1.0 * sl_distance), curr_price + (2.5 * sl_distance)), 2)
        
        rr1 = round(abs(tp1 - curr_price) / max(sl_distance, 1e-9), 2)
        rr2 = round(abs(tp2 - curr_price) / max(sl_distance, 1e-9), 2)
        risk_pct = round((sl_distance / max(curr_price, 1e-9)) * 100, 2)
        setup = {
            "direction": "BUY (UP)",
            "entry_price": round(curr_price, 2),
            "stop_loss": stop_loss,
            "take_profit_1": tp1,
            "take_profit_2": tp2,
            "risk_reward_1": rr1,
            "risk_reward_2": rr2,
            "risk_amount": round(sl_distance, 2),
            "risk_percent": risk_pct,
            "breakeven_rule": f"Move SL to Breakeven (${round(curr_price, 2)}) after TP1 hit"
        }
    elif primary_bias == "DOWN":
        sl_distance = max(1.2 * atr, near_resistance - curr_price)
        sl_distance = min(sl_distance, 2.5 * atr)
        stop_loss = round(curr_price + sl_distance, 2)
        
        # M2: Constrain TP1 to structural support if closer than standard 1.5R
        raw_tp1 = curr_price - (1.5 * sl_distance)
        if near_support < curr_price:
            tp1_val = max(raw_tp1, near_support)
            tp1_val = min(tp1_val, curr_price - (0.5 * atr)) # Ensure minimum viable profit distance
        else:
            tp1_val = raw_tp1
        tp1 = round(tp1_val, 2)
        tp2 = round(min(tp1 - (1.0 * sl_distance), curr_price - (2.5 * sl_distance)), 2)
        
        rr1 = round(abs(curr_price - tp1) / max(sl_distance, 1e-9), 2)
        rr2 = round(abs(curr_price - tp2) / max(sl_distance, 1e-9), 2)
        risk_pct = round((sl_distance / max(curr_price, 1e-9)) * 100, 2)
        setup = {
            "direction": "SELL (DOWN)",
            "entry_price": round(curr_price, 2),
            "stop_loss": stop_loss,
            "take_profit_1": tp1,
            "take_profit_2": tp2,
            "risk_reward_1": rr1,
            "risk_reward_2": rr2,
            "risk_amount": round(sl_distance, 2),
            "risk_percent": risk_pct,
            "breakeven_rule": f"Move SL to Breakeven (${round(curr_price, 2)}) after TP1 hit"
        }
    else:
        direction = "PASS"
        setup = {
            "direction": "WAIT (NEUTRAL)",
            "entry_price": round(curr_price, 2),
            "stop_loss": round(near_support, 2),
            "take_profit_1": round(near_resistance, 2),
            "take_profit_2": round(near_resistance + atr, 2),
            "risk_reward_1": 1.0,
            "risk_reward_2": 1.5,
            "risk_amount": round(atr, 2),
            "risk_percent": round((atr / max(curr_price, 1e-9)) * 100, 2),
            "breakeven_rule": "Range trading - scalp tight limits"
        }

    setup["timeframe"] = timeframe.upper()

    # --- 5. 15-Minute Price Target Benchmark & Above/Below Predictor ---
    n_rows = len(df_ind)
    active_target = curr_price
    target_source = "15M Candle Close"
    last_5_targets = []
    higher_count = 0
    lower_count = 0

    # Target benchmark is current 15m candle start/open price
    now_dt = datetime.now(ZoneInfo("America/New_York"))
    curr_15m_start_min = (now_dt.minute // 15) * 15
    interval_start_dt = now_dt.replace(minute=curr_15m_start_min, second=0, microsecond=0)
    start_time_12hr = interval_start_dt.strftime("%I:%M %p").lstrip('0')

    if n_rows > 0:
        active_target = round(float(df_ind.iloc[-1]["open"]), 2)
        target_source = f"15M Start Price ({start_time_12hr} ET)"
    else:
        active_target = float(curr_price)
        target_source = "15M Start Price"

    # Reuse concurrently fetched Kalshi, Futures & Fear & Greed results (no duplicate round-trips)
    kalshi_m = kalshi_market
    futures_data = futures
    fng_data = None
    try:
        fng_data = _fut_fng.result(timeout=3.0)
    except Exception as e:
        logger.debug(f"Fear & Greed fetch unavailable in analyzer: {e}")
    if kalshi_m and kalshi_m.get("target_price"):
        active_target = float(kalshi_m["target_price"])
        target_source = "Kalshi Official Strike"

    last_5_targets = compute_last_5_targets(df_ind)
    try:
        import os
        data_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        ml_engine = get_ml_engine(data_dir, trading_style="SNIPER", asset=asset)
    except (json.JSONDecodeError, FileNotFoundError, OSError) as e:
        logger.warning(f"ML engine init failed: {e}")
        ml_engine = None
    last_5_targets = enrich_targets_with_ml(last_5_targets, df_ind, ml_engine=ml_engine)

    higher_count = sum(1 for t in last_5_targets if t.get("direction") == "HIGHER" or t.get("arrow") == "▲")
    lower_count = len(last_5_targets) - higher_count

    target_delta = round(curr_price - active_target, 2)
    target_delta_pct = round((target_delta / (active_target + 1e-10)) * 100, 3)
    target_status = "ABOVE" if target_delta >= 0 else "BELOW"

    # -------------------------------------------------------------------------
    # UNIFIED 15M CONTRACT INTELLIGENCE ENGINE (DIFFUSION & CONFLUENCE BLEND)
    # -------------------------------------------------------------------------
    # 1. Dynamic Time-Decay & Brownian Volatility Diffusion
    now_epoch = int(time.time())
    seconds_in_15m = now_epoch % 900
    seconds_remaining = max(10, 900 - seconds_in_15m)
    minutes_remaining = max(0.15, seconds_remaining / 60.0)

    # P0-16: Scale ATR floor proportionally to asset price (~$4 at $80k BTC)
    atr_floor = max(0.01, curr_price * 0.00005)
    atr_1m = max(atr_floor, atr / math.sqrt(15.0))
    expected_stddev = atr_1m * math.sqrt(minutes_remaining)
    z_score = target_delta / max(1e-6, expected_stddev)

    # Base mathematical probability of closing above target
    p_decay_raw = 1.0 / (1.0 + math.exp(-1.702 * z_score))
    p_decay = p_decay_raw * 100.0

    pred_weight = 0
    pred_factors = []

    # A. Time-Decay Factor
    min_str = f"{seconds_remaining // 60}m {seconds_remaining % 60}s"
    if target_delta >= 0:
        if seconds_remaining <= 180 and target_delta > (atr_1m * 0.8):
            pred_factors.append(f"⏱️ Theta Lock: +${target_delta:.2f} lead with only {min_str} left (High probability lock)")
        else:
            pred_factors.append(f"⏱️ Time-Decay: Holding +${target_delta:.2f} lead ({min_str} remaining, Vol: ${expected_stddev:.1f})")
    else:
        if seconds_remaining <= 180 and abs(target_delta) > (atr_1m * 0.8):
            pred_factors.append(f"⏱️ Theta Deficit: -${abs(target_delta):.2f} deficit with only {min_str} left (Steep hurdle)")
        else:
            pred_factors.append(f"⏱️ Time-Decay: -${abs(target_delta):.2f} deficit ({min_str} remaining, Vol: ${expected_stddev:.1f})")

    # B. Multi-Timeframe Alignment (1H & 4H Trend via Resampling)
        # 1H Trend (compare current close vs close 4 bars ago, i.e., 1h ago)
    try:
        trend_1h_up = float(df["close"].iloc[-1]) >= float(df["close"].iloc[-5]) if len(df) >= 5 else True
        # 4H Trend (compare current close vs open 16 bars ago, i.e., 4h ago)
        trend_4h_up = float(df["close"].iloc[-1]) >= float(df["open"].iloc[-16]) if len(df) >= 16 else True

        if trend_1h_up and trend_4h_up:
            pred_weight += 16
            pred_factors.append("🌐 MTF Context: 1H & 4H Macro Trends are BULLISH (Strong alignment)")
        elif (not trend_1h_up) and (not trend_4h_up):
            pred_weight -= 16
            pred_factors.append("🌐 MTF Context: 1H & 4H Macro Trends are BEARISH (Strong downward pressure)")
        elif trend_1h_up and not trend_4h_up:
            pred_weight += 4
            pred_factors.append("🌐 MTF Context: 1H Bullish, but 4H Bearish (Mixed Macro)")
        else:
            pred_weight -= 4
            pred_factors.append("🌐 MTF Context: 1H Bearish, but 4H Bullish (Mixed Macro)")
    except (ValueError, TypeError, IndexError) as e:
        logger.error(f"[MTF] Error resampling timeframe: {e}")
        # fallback
        macro_bull = ind_summary.get("macro_bull")
        if macro_bull is True:
            pred_weight += 10
            pred_factors.append("🌐 MTF Context: 1H Macro Trend Bullish (Price above 200 EMA)")
        elif macro_bull is False:
            pred_weight -= 10
            pred_factors.append("🌐 MTF Context: 1H Macro Trend Bearish (Price below 200 EMA)")

    # 15M EMA Ribbon
    if ind_summary.get("bullish_ribbon"):
        pred_weight += 18
        pred_factors.append("📈 15M Ribbon: Bullish EMA 9 > 21 > 50 providing upward thrust")
    elif ind_summary.get("bearish_ribbon"):
        pred_weight -= 18
        pred_factors.append("📉 15M Ribbon: Bearish EMA 9 < 21 < 50 exerting downward pressure")
    elif ind_summary.get("ema_9", 0) > ind_summary.get("ema_21", 0):
        pred_weight += 6
        pred_factors.append("📈 Micro EMA: Short-term EMA 9 sloping above EMA 21")
    else:
        pred_weight -= 6
        pred_factors.append("📉 Micro EMA: Short-term EMA 9 sloping below EMA 21")

    # C. Smart Money Liquidity Sweeps (Judas Swings)
    for sw in sweeps:
        if sw["type"] == "BULLISH":
            pred_weight += 24
            pred_factors.append(f"🧲 SMC Sweep: {sw['name']} (+${sw['wick_depth']:.1f} dip reclaimed above target)")
        elif sw["type"] == "BEARISH":
            pred_weight -= 24
            pred_factors.append(f"🧲 SMC Sweep: {sw['name']} (+${sw['wick_depth']:.1f} spike rejected below target)")

    # D. Fair Value Gaps (FVG)
    for fvg in fvgs[:2]:
        if fvg["type"] == "BULLISH_FVG":
            pred_weight += 10
            pred_factors.append(f"🟢 FVG Floor: Bullish imbalance support (${fvg['bottom']:.0f} - ${fvg['top']:.0f})")
        elif fvg["type"] == "BEARISH_FVG":
            pred_weight -= 10
            pred_factors.append(f"🔴 FVG Ceiling: Bearish imbalance resistance (${fvg['bottom']:.0f} - ${fvg['top']:.0f})")

    # D2. Order Blocks (SMC)
    for ob in obs[:2]:
        if ob["type"] == "BULLISH_OB":
            pred_weight += 15
            pred_factors.append(f"🟢 SMC Order Block: Bullish institutional footprint (${ob['bottom']:.0f} - ${ob['top']:.0f})")
        elif ob["type"] == "BEARISH_OB":
            pred_weight -= 15
            pred_factors.append(f"🔴 SMC Order Block: Bearish institutional footprint (${ob['bottom']:.0f} - ${ob['top']:.0f})")

    # E. Order Flow & Wick Absorption
    if wicks["bias"] == "BUYER_ABSORPTION":
        pred_weight += 16
        pred_factors.append(f"📊 Order Flow: Institutional Bid Absorption ({wicks['buyer_absorption_pct']}% lower wicks)")
    elif wicks["bias"] == "SELLER_REJECTION":
        pred_weight -= 16
        pred_factors.append(f"📊 Order Flow: Heavy Overhead Capping ({wicks['seller_rejection_pct']}% upper wicks)")

    # F. Candle Progression & RSI Momentum
    last_candle = df_ind.iloc[-1]
    candle_green = float(last_candle["close"]) >= float(last_candle["open"])
    if candle_green:
        pred_weight += 10
        pred_factors.append("🟢 Active Candle: Green bar (buyers defending bid)")
    else:
        pred_weight -= 10
        pred_factors.append("🔴 Active Candle: Red bar (sellers in control)")

    rsi_val = ind_summary.get("rsi", 50)
    if rsi_val >= 58:
        pred_weight += 10
        pred_factors.append(f"⚡ RSI Momentum: Bullish expansion ({rsi_val:.1f})")
    elif rsi_val <= 42:
        pred_weight -= 10
        pred_factors.append(f"⚡ RSI Momentum: Bearish compression ({rsi_val:.1f})")

    # G. Market Structure (BOS, CHoCH)
    bos_info = structure.get("bos")
    if bos_info:
        if bos_info.get("type") == "BULLISH_BOS":
            pred_weight += 14
            pred_factors.append("🏛️ Structure: Bullish Break of Structure (BOS) confirmed")
        elif bos_info.get("type") == "BEARISH_BOS":
            pred_weight -= 14
            pred_factors.append("🏛️ Structure: Bearish Break of Structure (BOS) confirmed")

    choch_info = structure.get("choch")
    if choch_info:
        if choch_info.get("type") == "BULLISH_CHOCH":
            pred_weight += 10
            pred_factors.append("🏛️ Structure: Bullish Change of Character (CHoCH)")
        elif choch_info.get("type") == "BEARISH_CHOCH":
            pred_weight -= 10
            pred_factors.append("🏛️ Structure: Bearish Change of Character (CHoCH)")

    # I. Kalshi & Robinhood Top-of-Book Order Flow & Market Implied Odds
    if kalshi_m and "yes_prob" in kalshi_m:
        k_yes = float(kalshi_m["yes_prob"])
        k_no = float(kalshi_m.get("no_prob") or (100.0 - k_yes))
        imbalance = float(kalshi_m.get("orderbook_imbalance") or 0.0)
        spread = float(kalshi_m.get("spread") or 0.04)

        if k_yes >= 58.0:
            k_shift = min(22, int((k_yes - 50.0) * 0.7))
            pred_weight += k_shift
            pred_factors.append(f"🎲 Order Flow (Kalshi/RH): Implied market odds favor ABOVE ({k_yes:.1f}% YES, +{k_shift} pts)")
        elif k_yes <= 42.0:
            k_shift = min(22, int((50.0 - k_yes) * 0.7))
            pred_weight -= k_shift
            pred_factors.append(f"🎲 Order Flow (Kalshi/RH): Implied market odds favor BELOW ({k_no:.1f}% NO, -{k_shift} pts)")
        elif k_yes >= 53.0:
            pred_weight += 8
            pred_factors.append(f"🎲 Order Flow (Kalshi/RH): Bullish market bias ({k_yes:.1f}% YES)")
        elif k_yes <= 47.0:
            pred_weight -= 8
            pred_factors.append(f"🎲 Order Flow (Kalshi/RH): Bearish market bias ({k_no:.1f}% NO)")

        if imbalance > 20.0:
            pred_weight += 8
            pred_factors.append(f"📊 Book Imbalance: Institutional Bid Pressure (+{imbalance:.1f}% net buy size)")
        elif imbalance < -20.0:
            pred_weight -= 8
            pred_factors.append(f"📊 Book Imbalance: Institutional Ask Capping ({imbalance:.1f}% net sell size)")

        if spread > 0 and spread <= 0.05:
            pred_factors.append(f"⚡ Market Liquidity: Tight Top-of-Book Spread (${spread:.2f})")

    # J. Advanced Signals: VWAP, Funding Rate, Volatility Regime
    vwap_val = ind_summary.get("vwap")
    if vwap_val and not pd.isna(vwap_val):
        if curr_price > vwap_val:
            pred_weight += 12
            pred_factors.append(f"📈 VWAP Context: Bullish (Price ${curr_price:.0f} > VWAP ${vwap_val:.0f})")
        else:
            pred_weight -= 12
            pred_factors.append(f"📉 VWAP Context: Bearish (Price ${curr_price:.0f} < VWAP ${vwap_val:.0f})")

    if futures_data:
        fr = futures_data.get("funding_rate", 0.0)
        oi = futures_data.get("open_interest", 0.0)
        
        # Funding rate is usually very small (e.g. 0.0001 = 0.01%)
        if fr > 0.0003: # High positive funding = overly long, risk of flush
            pred_weight -= 8
            pred_factors.append(f"⚠️ Funding Rate: Overheated (+{fr*100:.3f}%). Bearish contrarian signal.")
        elif fr < -0.0001: # Negative funding = overly short, short squeeze risk
            pred_weight += 8
            pred_factors.append(f"🚀 Funding Rate: Negative ({fr*100:.3f}%). Bullish squeeze potential.")
            
        if oi > 0:
            pred_factors.append(f"🧮 Futures Open Interest: {oi:,.0f} {asset}")

    atr_pct = ind_summary.get("atr_percentile", 50.0)
    if atr_pct < 20.0:
        # Chop regime: shrink edge
        pred_weight = pred_weight * 0.7
        pred_factors.append(f"🥱 Volatility Regime: Low volatility chop (ATR {atr_pct:.1f}th percentile). Edges reduced.")
    elif atr_pct > 80.0:
        pred_factors.append(f"🌪️ Volatility Regime: High expansion (ATR {atr_pct:.1f}th percentile). Expected larger swings.")

    # Phase 3: Fear & Greed Index
    if fng_data:
        fng_val = fng_data.get("value", 50)
        
        if fng_val >= 80:
            pred_weight -= 6
            pred_factors.append(f"😱 Macro Sentiment: Extreme Greed ({fng_val}). Market overheated, mean-reversion risk.")
        elif fng_val <= 25:
            pred_weight += 6
            pred_factors.append(f"🥶 Macro Sentiment: Extreme Fear ({fng_val}). Over-sold, relief bounce likely.")
        else:
            pred_factors.append(f"🧭 Macro Sentiment: {fng_data.get('classification', 'Neutral')} ({fng_val}).")

    # Phase 3: Major Psychological Levels (P0-16: asset-scaled step, not hardcoded BTC $5k)
    _psych_step = 5000.0 if curr_price >= 20000.0 else (250.0 if curr_price >= 1000.0 else (50.0 if curr_price >= 100.0 else 10.0))
    _psych_tol = _psych_step * 0.03
    nearest_level = round(curr_price / _psych_step) * _psych_step
    dist_to_level = curr_price - nearest_level
    if nearest_level > 0 and abs(dist_to_level) < _psych_tol:
        if dist_to_level < 0:
            # Approaching from below, acts as heavy resistance
            pred_weight -= 10
            pred_factors.append(f"🧱 Psychological Level: Heavy resistance approaching ${nearest_level:,.0f} wall.")
        else:
            # Sitting just above, acts as heavy support
            pred_weight += 10
            pred_factors.append(f"🛡️ Psychological Level: Heavy support resting on ${nearest_level:,.0f} floor.")

    # -------------------------------------------------------------------------
    # Calibrated Probability Blending
    # -------------------------------------------------------------------------
    p_tech_shift = (pred_weight / 140.0) * 35.0
    # Dynamic decay factor: allow technical momentum to drive the trade early (minutes 10-15),
    # gradually scaling up strike distance/theta lock in the final 5 minutes.
    decay_weight_factor = min(0.88, max(0.12, 1.0 - (minutes_remaining / 15.0)))
    
    # 1. Base rule-based probability
    p_rules = (decay_weight_factor * p_decay) + ((1.0 - decay_weight_factor) * (50.0 + p_tech_shift))

    # Phase 4: Machine Learning Overlay
    p_ml = 50.0
    try:
        import os
        data_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        ml_engine = get_ml_engine(data_dir, trading_style="SNIPER", asset=asset)
        model_age = time.time() - getattr(ml_engine, "last_trained_mtime", 0.0)
        if not ml_engine.is_trained or model_age > 7 * 86400:
            _train_key = f"{asset}:SNIPER"
            _should_train = False
            with _ML_TRAIN_LOCK:
                if _train_key not in _ML_TRAIN_INFLIGHT:
                    _ML_TRAIN_INFLIGHT.add(_train_key)
                    _should_train = True
            if _should_train:
                _df_train_copy = df_ind.copy()
                def _bg_train(_eng=ml_engine, _df=_df_train_copy, _k=_train_key):
                    try:
                        logger.info(f"[Analyzer] Background ML auto-train starting for {_k}...")
                        _eng.self_train_on_historical_market(_df)
                    except Exception as _te:
                        logger.debug(f"[Analyzer] Background ML train error ({_k}): {_te}")
                    finally:
                        with _ML_TRAIN_LOCK:
                            _ML_TRAIN_INFLIGHT.discard(_k)
                threading.Thread(target=_bg_train, name=f"ml-train-{asset}", daemon=True).start()
        
        # Build live features to pass to ML via unified builder
        c_last = df_ind.iloc[-1] if len(df_ind) > 0 else None
        p_last = df_ind.iloc[-2] if len(df_ind) >= 2 else c_last
        current_raw_features = build_live_ml_features(
            df_ind=df_ind,
            c=c_last,
            p=p_last,
            target=active_target,
            kalshi_m=kalshi_m,
            futures_data=futures_data,
            fng_data=fng_data,
            cb_ob=cb_ob,
            minutes_remaining=minutes_remaining,
            heuristic_score=float(pred_weight),
        )
        
        ml_prob_raw = ml_engine.predict_probability(current_raw_features)
        p_ml = ml_prob_raw * 100.0
        
        if ml_engine.is_trained:
            if p_ml >= 55.0:
                pred_factors.append(f"🧠 ML Engine Overlay: AI Model favors UP ({p_ml:.1f}% Confidence based on historical trades)")
            elif p_ml <= 45.0:
                pred_factors.append(f"🧠 ML Engine Overlay: AI Model favors DOWN ({100.0 - p_ml:.1f}% Confidence based on historical trades)")
            else:
                pred_factors.append(f"🧠 ML Engine Overlay: AI Model is neutral ({p_ml:.1f}% Confidence)")
    except (json.JSONDecodeError, FileNotFoundError, OSError, ValueError, TypeError) as e:
        logger.error(f"[Analyzer] Failed to load or predict with ML Engine: {e}")

    # Blend Rules + ML with confidence-aware weighting (Task 2)
    try:
        raw_w = ml_engine.get_ml_confidence_weight(THRESHOLDS["analyze_ml_weight"])
        effective_ml_weight = float(raw_w) if isinstance(raw_w, (int, float)) else float(THRESHOLDS["analyze_ml_weight"])
    except (TypeError, ValueError, AttributeError):
        effective_ml_weight = float(THRESHOLDS["analyze_ml_weight"])
    effective_rules_weight = 1.0 - effective_ml_weight
    if p_ml != 50.0 and effective_ml_weight > 0.0:
        p_final = (p_rules * effective_rules_weight) + (p_ml * effective_ml_weight)
    else:
        p_final = p_rules

    # Streak & Mean Reversion Dampener
    if higher_count >= 4 and target_delta > 0:
        p_final = max(52, p_final - 5)
        pred_factors.append(f"⚠️ Streak Warning: {higher_count} consecutive UP closes (Pullback risk elevated)")
    elif lower_count >= 4 and target_delta < 0:
        p_final = min(48, p_final + 5)
        pred_factors.append(f"⚠️ Streak Warning: {lower_count} consecutive DOWN closes (Oversold bounce risk elevated)")

    pred_prob = int(round(max(5, min(95, p_final))))
    pred_outcome = "ABOVE TARGET (OVER)" if pred_prob >= 50 else "BELOW TARGET (UNDER)"
    # `pred_prob` represents the probability of an ABOVE close. Expose a
    # direction-aligned confidence for UI cards that display the chosen side.
    predicted_outcome_probability = pred_prob if pred_prob >= 50 else 100 - pred_prob

    if pred_prob >= 80 or pred_prob <= 20:
        conf_badge = "LOCKED RUNWAY"
    elif pred_prob >= 70 or pred_prob <= 30:
        conf_badge = "HIGH CONVICTION"
    elif pred_prob >= 60 or pred_prob <= 40:
        conf_badge = "MODERATE EDGE"
    else:
        conf_badge = "TIGHT PIVOT BATTLE"

    # Autonomous Next 15M Contract Rollover Forecast Engine
    next_contract_forecast = evaluate_next_15m_contract(df_ind, target_price=active_target, patterns=patterns, structure=structure, kalshi_m=kalshi_m, fvgs=fvgs, obs=obs, sweeps=sweeps, wicks=wicks)

    # Center forecast around Shadow AI Tri-Core model when SHADOW_AI_MODE is active
    if os.getenv("SHADOW_AI_MODE", "").strip().lower() in ("1", "true", "yes", "on"):
        try:
            from backend.btc.shadow_ai_engine import evaluate_shadow_ai
            sh_res = evaluate_shadow_ai(asset)
            if sh_res:
                sh_dir = sh_res.get("direction", "PASS")
                sh_conf = float(sh_res.get("confidence", 50.0))
                sh_reason = str(sh_res.get("reason", ""))
                is_trade = sh_dir in ("YES", "NO")
                next_contract_forecast["direction"] = sh_dir
                next_contract_forecast["action_type"] = "BUY" if is_trade else "PASS"
                next_contract_forecast["recommendation"] = f"Shadow AI Tri-Core ({sh_dir})" if is_trade else "Shadow AI Stand Down (PASS)"
                next_contract_forecast["probability_percent"] = sh_conf
                next_contract_forecast["predicted_probability"] = (sh_conf / 100.0) if sh_dir == "YES" else ((100.0 - sh_conf) / 100.0 if sh_dir == "NO" else 0.50)
                next_contract_forecast["conviction_badge"] = "⚡ SHADOW AI (TRI-CORE)" if is_trade else "🛡️ SHADOW AI (PASS)"
                next_contract_forecast["conviction_grade"] = "GRADE A+ (SHADOW AI)" if is_trade else "PASS / CHOP"
                next_contract_forecast["primary_edge"] = "Tri-Core Engine: Delta Cushion (>=0.06%) + 15m ROC In Sync + Pricing Corridor ($0.40-$0.68)"
                next_contract_forecast["catalysts"] = [sh_reason]
                next_contract_forecast["model"] = "Shadow_AI"
                next_contract_forecast["is_prime_setup"] = is_trade
        except Exception as _sh_ui_err:
            logger.debug(f"[Confluence] Shadow AI UI enrichment error: {_sh_ui_err}")

    # Extract Raw Features for ML Pipeline
    raw_features = {
        "rsi": ind_summary.get("rsi", 50),
        "macd_hist": ind_summary.get("macd_hist", 0.0),
        "atr_percentile": ind_summary.get("atr_percentile", 50.0),
        "volume_ratio": ind_summary.get("vol_ratio", 1.0),
        "funding_rate": futures_data.get("funding_rate", 0.0) if futures_data else 0.0,
        "fng_index": fng_data.get("value", 50) if fng_data else 50,
        "delta_to_target": target_delta_pct,
        "minutes_remaining": minutes_remaining,
        "cvd_value": float(df_ind["cvd"].iloc[-1]) if "cvd" in df_ind.columns else 0.0
    }

    target_benchmark = {
        "target_price": active_target,
        "target_source": target_source,
        "kalshi": kalshi_m,
        "current_price": curr_price,
        "delta": target_delta,
        "delta_pct": target_delta_pct,
        "status": target_status,
        "predicted_outcome": pred_outcome,
        "probability_percent": pred_prob,
        "predicted_outcome_probability": predicted_outcome_probability,
        "confidence_badge": conf_badge,
        "decision_factors": pred_factors,
        "last_5_targets": last_5_targets,
        "streak_summary": f"{higher_count} Higher / {lower_count} Lower",
        "next_contract_forecast": next_contract_forecast,
        "raw_features": raw_features
    }

    return {
        "timestamp": str(df_ind.iloc[-1]["datetime"]),
        "timeframe": timeframe.upper(),
        "price": round(curr_price, 5 if str(asset).upper() == "DOGE" else 2),
        "direction": direction,
        "primary_bias": primary_bias,
        "confluence_score": score,
        "confidence_percent": confidence_percent,
        "reasons_bullish": bullish_reasons,
        "reasons_bearish": bearish_reasons,
        "detected_patterns": patterns,
        "market_structure": structure,
        "indicators": ind_summary,
        "trade_setup": setup,
        "target_benchmark": target_benchmark,
        "ml_prob": float(p_final / 100.0),
        "ml_probability": float(p_final / 100.0)
    }






def analyze_btc_15m(df: pd.DataFrame, asset: str = "BTC") -> dict:
    """Backwards-compatibility alias."""
    return analyze_btc(df, asset=asset, timeframe="15m")


def evaluate_multi_confluence(
    df: pd.DataFrame | None = None,
    orderbook_snapshot: dict | None = None,
    contract_price: float = 0.50,
    spot_price: float = 0.0,
    strike_price: float = 0.0,
    direction: str = "YES",
    asset: str = "BTC",
    is_grade_a: bool = False,
    **kwargs,
) -> dict:
    """
    Evaluates multi-confluence leading indicators for binary contract entry.
    Contract defined in PROJECT.md § Interface Contracts.
    
    Parameters:
        df: Optional pandas DataFrame with 1m OHLCV candles, RSI, Bollinger Bands, and CVD proxy.
        orderbook_snapshot: dict with bid_vol_top, ask_vol_top, imbalance_ratio, wall_side, wall_price.
        contract_price: float in [0.01, 0.99].
        spot_price: float current asset spot price.
        strike_price: float target binary contract strike price.
        direction: str ("YES" / "NO" or "ABOVE" / "BELOW").
        asset: str ("BTC").
        is_grade_a: bool, True if signal has Grade A+ institutional confirmation.
        
    Returns:
        dict with keys:
            passed: bool
            veto_reason: Optional[str]
            cvd_slope: float
            orderbook_skew: float
            exhaustion_flag: bool
            pin_risk_flag: bool
            corridor_flag: bool
    """
    dir_upper = str(direction or "").upper().strip()
    asset_upper = str(asset or "BTC").upper().strip()
    orderbook_snapshot = orderbook_snapshot or {}
    passed = True
    veto_reason = None

    # 1. Strike Pin Dead-Zone Buffer (primary spatial filter)
    # BTC required buffer: $35.00
    delta_to_strike = abs(spot_price - strike_price)
    pin_threshold = 35.00
    pin_risk_flag = delta_to_strike < pin_threshold

    if pin_risk_flag:
        passed = False
        if not veto_reason:
            veto_reason = f"STRIKE_PIN_DEADZONE: |Spot - Strike| (${delta_to_strike:.2f}) < required buffer (${pin_threshold:.2f}) for {asset_upper}"

    # 2. Fair-Value Pricing Corridor Enforcement (0.40 <= P <= 0.58)
    corridor_flag = 0.40 <= contract_price <= 0.58
    if not corridor_flag:
        passed = False
        if not veto_reason:
            veto_reason = f"CORRIDOR_PRICING_VIOLATION: Contract price ${contract_price:.2f} outside positive EV band ($0.40-$0.58)"
    elif 0.44 <= contract_price <= 0.56 and not is_grade_a:
        # Near-the-money 50c binary chop gate requires Grade A+ confirmation
        passed = False
        if not veto_reason:
            veto_reason = f"BINARY_50C_CHOP_GATE: Contract price ${contract_price:.2f} requires Grade A+ confluence to enter"

    # 3. CVD 3-Candle Slope Tracking
    # Formula: sum of volume * (close - open) / (high - low + eps) over last 3 candles
    cvd_slope = 0.0
    if df is not None and not df.empty and len(df) >= 3:
        if "cvd_acceleration" in df.columns and not pd.isna(df["cvd_acceleration"].iloc[-1]):
            cvd_slope = float(df["cvd_acceleration"].iloc[-1])
        else:
            try:
                from backend.btc.indicators import compute_cvd_acceleration
                cvd_series = compute_cvd_acceleration(df)
                cvd_slope = float(cvd_series.iloc[-1]) if not pd.isna(cvd_series.iloc[-1]) else 0.0
            except Exception:
                range_hl = (df["high"] - df["low"]).replace(0, 1e-9)
                delta_proxy = df["volume"] * ((df["close"] - df["open"]) / range_hl)
                cvd_series = delta_proxy.rolling(3).sum()
                cvd_slope = float(cvd_series.iloc[-1]) if not pd.isna(cvd_series.iloc[-1]) else 0.0
    elif "cvd_slope" in kwargs:
        cvd_slope = float(kwargs["cvd_slope"])
    elif "cvd_acceleration" in orderbook_snapshot:
        cvd_slope = float(orderbook_snapshot["cvd_acceleration"])

    if dir_upper in ["YES", "ABOVE", "BUY"] and (cvd_slope < -150.0 or (cvd_slope < 0 and abs(cvd_slope) > 50.0)):
        passed = False
        if not veto_reason:
            veto_reason = f"CVD_SLOPE_DIVERGENCE: Negative CVD slope ({cvd_slope:.1f}) indicates hostile seller absorption"
    elif dir_upper in ["NO", "BELOW", "SELL"] and (cvd_slope > 150.0 or (cvd_slope > 0 and abs(cvd_slope) > 50.0)):
        passed = False
        if not veto_reason:
            veto_reason = f"CVD_SLOPE_DIVERGENCE: Positive CVD slope ({cvd_slope:.1f}) indicates hostile buyer absorption"

    # 4. Hostile Orderbook Wall Absorption Skew (V_bid / V_ask >= 1.5 for YES, <= 0.65 for NO)
    bid_vol = float(orderbook_snapshot.get("bid_vol_top", 0.0) or 0.0)
    ask_vol = float(orderbook_snapshot.get("ask_vol_top", 0.0) or 0.0)
    imbalance = float(orderbook_snapshot.get("imbalance_ratio", 0.0) or 0.0)
    # P0-16: Normalize percentage imbalance (-100..+100) to ratio (-1.0..+1.0) so callers cannot 100x-trip wall gate
    if abs(imbalance) > 1.0:
        imbalance = imbalance / 100.0
    wall_side = str(orderbook_snapshot.get("wall_side", "")).upper()
    wall_price = float(orderbook_snapshot.get("wall_price", 0.0) or 0.0)
    spread = orderbook_snapshot.get("spread", None)

    if spread is not None and float(spread) < 0:
        passed = False
        if not veto_reason:
            veto_reason = f"ORDERBOOK_CROSSED_SPREAD: Inverted spread ({spread})"

    if ask_vol > 0:
        book_skew = bid_vol / ask_vol
    elif bid_vol > 0:
        book_skew = 99.0
    else:
        book_skew = 1.0

    if dir_upper in ["YES", "ABOVE", "BUY"]:
        # Hostile ask wall overhead
        is_hostile_wall = (wall_side == "ASK_WALL" and wall_price > 0 and spot_price <= wall_price <= spot_price * 1.0015)
        if book_skew <= 0.65 or imbalance <= -0.25 or is_hostile_wall:
            passed = False
            if not veto_reason:
                veto_reason = f"HOSTILE_ORDERBOOK_WALL: Ask dominance (skew {book_skew:.2f}, imb {imbalance:.2f}) absorbs upward momentum"
    elif dir_upper in ["NO", "BELOW", "SELL"]:
        # Hostile bid wall underneath
        is_hostile_wall = (wall_side == "BID_WALL" and wall_price > 0 and spot_price >= wall_price >= spot_price * 0.9985)
        if book_skew >= 1.50 or imbalance >= 0.25 or is_hostile_wall:
            passed = False
            if not veto_reason:
                veto_reason = f"HOSTILE_ORDERBOOK_WALL: Bid dominance (skew {book_skew:.2f}, imb {imbalance:.2f}) blocks downward progress"

    # 5. Anti-Exhaustion Filters (RSI & Bollinger Bands %b)
    rsi_val = 50.0
    bb_upper = None
    bb_lower = None
    exhaustion_flag = False

    if df is not None and not df.empty:
        if "rsi" in df.columns and not pd.isna(df["rsi"].iloc[-1]):
            rsi_val = float(df["rsi"].iloc[-1])
        if "bb_upper" in df.columns and not pd.isna(df["bb_upper"].iloc[-1]):
            bb_upper = float(df["bb_upper"].iloc[-1])
        if "bb_lower" in df.columns and not pd.isna(df["bb_lower"].iloc[-1]):
            bb_lower = float(df["bb_lower"].iloc[-1])
    elif "rsi" in kwargs:
        rsi_val = float(kwargs["rsi"])
    elif "raw_features" in kwargs and isinstance(kwargs["raw_features"], dict) and "rsi" in kwargs["raw_features"]:
        rsi_val = float(kwargs["raw_features"]["rsi"])
        bb_upper = kwargs.get("bb_upper")
        bb_lower = kwargs.get("bb_lower")
    elif "rsi" in orderbook_snapshot:
        rsi_val = float(orderbook_snapshot["rsi"])
        bb_upper = orderbook_snapshot.get("bb_upper")
        bb_lower = orderbook_snapshot.get("bb_lower")

    if bb_upper is not None and bb_lower is not None:
        bb_span = max(1e-9, bb_upper - bb_lower)
        pct_b = (spot_price - bb_lower) / bb_span
    else:
        pct_b = 0.50

    if dir_upper in ["YES", "ABOVE", "BUY"]:
        is_bb_extended = pct_b >= 0.85 or (bb_upper is not None and spot_price >= bb_upper)
        if rsi_val >= 68.0 and is_bb_extended:
            exhaustion_flag = True
            passed = False
            if not veto_reason:
                veto_reason = f"ANTI_EXHAUSTION_VETO: Overbought RSI ({rsi_val:.1f}) and extended Bollinger Band (%b {pct_b:.2f})"
    elif dir_upper in ["NO", "BELOW", "SELL"]:
        is_bb_extended = pct_b <= 0.15 or (bb_lower is not None and spot_price <= bb_lower)
        if rsi_val <= 32.0 and is_bb_extended:
            exhaustion_flag = True
            passed = False
            if not veto_reason:
                veto_reason = f"ANTI_EXHAUSTION_VETO: Oversold RSI ({rsi_val:.1f}) and extended Bollinger Band (%b {pct_b:.2f})"

    # 6. P15 Range Support / Resistance Barrier Vetoes (P15 Structural Geometry Rule)
    p15h_val = float(kwargs.get("p15h", 0.0) or (orderbook_snapshot.get("p15h", 0.0) if isinstance(orderbook_snapshot, dict) else 0.0) or 0.0)
    p15l_val = float(kwargs.get("p15l", 0.0) or (orderbook_snapshot.get("p15l", 0.0) if isinstance(orderbook_snapshot, dict) else 0.0) or 0.0)
    if p15h_val <= 0 and df is not None and len(df) >= 2 and "high" in df.columns:
        p15h_val = float(df.iloc[-2]["high"])
    if p15l_val <= 0 and df is not None and len(df) >= 2 and "low" in df.columns:
        p15l_val = float(df.iloc[-2]["low"])

    if p15h_val > p15l_val and p15l_val > 0 and spot_price > 0:
        p15_pos = (spot_price - p15l_val) / (p15h_val - p15l_val)
        # Suppress NO when spot is at P15L floor and oversold (prevent selling into support)
        if dir_upper in ["NO", "BELOW", "SELL"] and (p15_pos <= 0.20 or spot_price <= p15l_val * 1.0005) and rsi_val <= 36.0:
            exhaustion_flag = True
            passed = False
            if not veto_reason:
                veto_reason = f"P15L_SUPPORT_VETO: Spot (${spot_price:.2f}) at P15L support floor (${p15l_val:.2f}, pos {p15_pos:.2f}) with oversold RSI ({rsi_val:.1f}). Selling into support is prohibited."
        # Suppress YES when spot is at P15H ceiling and overbought (prevent buying into resistance)
        elif dir_upper in ["YES", "ABOVE", "BUY"] and (p15_pos >= 0.80 or spot_price >= p15h_val * 0.9995) and rsi_val >= 64.0:
            exhaustion_flag = True
            passed = False
            if not veto_reason:
                veto_reason = f"P15H_RESISTANCE_VETO: Spot (${spot_price:.2f}) at P15H resistance ceiling (${p15h_val:.2f}, pos {p15_pos:.2f}) with overbought RSI ({rsi_val:.1f}). Buying into resistance is prohibited."

    return {
        "passed": bool(passed),
        "veto_reason": veto_reason,
        "cvd_slope": float(cvd_slope),
        "orderbook_skew": float(book_skew),
        "exhaustion_flag": bool(exhaustion_flag),
        "pin_risk_flag": bool(pin_risk_flag),
        "corridor_flag": bool(corridor_flag),
    }



def compute_directional_confluence_score(
    spot_price: float,
    strike_price: float,
    atr: float = 0.0,
    kalshi_yes_prob: float = 50.0,
    bb_percent_b: float = 0.50,
    bb_percent_b_lag_2: float = 0.50,
    ema_9: float = 0.0,
    ema_21: float = 0.0,
    roc_15m: float = 0.0,
    roc_1h: float = 0.0,
    orderbook_imbalance: float = 0.0,
    raw_features: dict | None = None,
) -> dict:
    """
    Computes the empirically validated 7-factor Multi-Confluence Directional Score
    discovered across 2,522 historical trades (and 539 live GEMINI_REASONING trades).

    Positive score (+1.5 to +9.5) -> Bullish (YES) directional confluence.
    Negative score (-1.5 to -9.5) -> Bearish (NO) directional confluence.

    Empirical accuracy on GEMINI_REASONING trades:
      |score| >= 0.0: 57.5% WR
      |score| >= 1.5: 59.6% WR
      |score| >= 2.5: 60.5% WR
      |score| >= 3.5: 62.7% WR
      |score| >= 4.5: 64.4% WR
    Flipping contrarian Every-Interval calls when |score| >= 2.0 opposes the chosen side
    turns 41.8% WR contrarian entries into 58.2% WR winners.
    """
    rf = raw_features if isinstance(raw_features, dict) else {}

    spot = float(rf.get("current_price") or spot_price or 0.0)
    strike = float(rf.get("target_price") or strike_price or 0.0)
    eff_atr = float(rf.get("atr") or atr or max(abs(spot) * 0.0015, 1e-4))
    if eff_atr <= 0:
        eff_atr = max(abs(spot) * 0.0015, 1e-4)

    dist_atr = (spot - strike) / eff_atr if strike > 0 else 0.0
    k_yes = float(rf.get("kalshi_yes_prob", kalshi_yes_prob) or 50.0)
    if 0.0 < k_yes <= 1.0:
        k_yes *= 100.0
    raw_kalshi = k_yes - 50.0

    bbb_0 = float(rf.get("bb_percent_b_lag_0", rf.get("bb_percent_b", bb_percent_b)) or 0.50)
    bbb_2 = float(rf.get("bb_percent_b_lag_2", bb_percent_b_lag_2) or bbb_0)
    bbb_slope = bbb_0 - bbb_2

    e9 = float(rf.get("ema_9", ema_9) or spot)
    e21 = float(rf.get("ema_21", ema_21) or spot)
    ema_diff = e9 - e21

    r15 = float(rf.get("roc_15m", roc_15m) or 0.0)
    r1h = float(rf.get("roc_1h", roc_1h) or 0.0)
    ob_imb = float(rf.get("orderbook_imbalance", orderbook_imbalance) or 0.0)
    if -1.0 <= ob_imb <= 1.0 and ob_imb != 0.0:
        ob_imb *= 100.0

    score = 0.0
    factors = []

    # 1. Spot vs Strike in ATR units (+/- 2.0)
    if dist_atr > 0.10:
        score += 2.0
        factors.append(f"Spot +{dist_atr:.2f} ATR > Strike (+2.0)")
    elif dist_atr > 0:
        score += 1.0
        factors.append(f"Spot +{dist_atr:.2f} ATR > Strike (+1.0)")
    elif dist_atr < -0.10:
        score -= 2.0
        factors.append(f"Spot {dist_atr:.2f} ATR < Strike (-2.0)")
    elif dist_atr < 0:
        score -= 1.0
        factors.append(f"Spot {dist_atr:.2f} ATR < Strike (-1.0)")

    # 2. Kalshi Market Implied Odds (+/- 2.0)
    if raw_kalshi > 4.0:
        score += 2.0
        factors.append(f"Kalshi YES {k_yes:.0f}c (+2.0)")
    elif raw_kalshi > 0:
        score += 1.0
        factors.append(f"Kalshi YES {k_yes:.0f}c (+1.0)")
    elif raw_kalshi < -4.0:
        score -= 2.0
        factors.append(f"Kalshi YES {k_yes:.0f}c (-2.0)")
    elif raw_kalshi < 0:
        score -= 1.0
        factors.append(f"Kalshi YES {k_yes:.0f}c (-1.0)")

    # 3. Bollinger %b 2-Candle Slope (0.0 weight — 7d empirical accuracy 48.6%, telemetry only)
    if bbb_slope > 0.03:
        factors.append(f"BB %b slope +{bbb_slope:.2f} (0.0)")
    elif bbb_slope < -0.03:
        factors.append(f"BB %b slope {bbb_slope:.2f} (0.0)")

    # 4. EMA 9 vs EMA 21 Alignment (0.0 weight — 7d empirical accuracy 47.9%, telemetry only)
    if ema_diff > 0:
        factors.append("EMA9 > EMA21 (0.0)")
    elif ema_diff < 0:
        factors.append("EMA9 < EMA21 (0.0)")

    # 5. 15m Rate of Change (Empirical 28k Kalshi calibration: mild trend continues, >=0.25% mean-reverts)
    if r15 >= 0.25:
        score -= 1.5
        factors.append(f"15m ROC +{r15:.3f}% (Exhaustion Fade -1.5)")
    elif r15 <= -0.25:
        score += 1.5
        factors.append(f"15m ROC {r15:.3f}% (Exhaustion Bounce +1.5)")
    elif r15 > 0:
        score += 1.5
        factors.append(f"15m ROC +{r15:.3f}% (+1.5)")
    elif r15 < 0:
        score -= 1.5
        factors.append(f"15m ROC {r15:.3f}% (-1.5)")

    # 6. 1h Rate of Change (Empirical 28k Kalshi calibration: |1H|>=0.25% mean-reverts +3.1c to +4.8c EV; mild drift follows)
    if r1h >= 0.25:
        score -= 1.0
        factors.append(f"1h ROC +{r1h:.3f}% (Stretched Mean-Reversion -1.0)")
    elif r1h <= -0.25:
        score += 1.0
        factors.append(f"1h ROC {r1h:.3f}% (Stretched Bounce +1.0)")
    elif r1h > 0:
        score += 0.5
        factors.append(f"1h ROC +{r1h:.3f}% (+0.5)")
    elif r1h < 0:
        score -= 0.5
        factors.append(f"1h ROC {r1h:.3f}% (-0.5)")

    # 7. Orderbook Imbalance (0.0 weight — 7d empirical accuracy 48.4%, telemetry only)
    if ob_imb >= 10.0:
        factors.append(f"OB Imb +{ob_imb:.0f}% (0.0)")
    elif ob_imb <= -10.0:
        factors.append(f"OB Imb {ob_imb:.0f}% (0.0)")

    # 8. P15 Structural Geometry & Range Positioning (+/- 1.5)
    p15h = float(rf.get("p15h", 0.0) or 0.0)
    p15l = float(rf.get("p15l", 0.0) or 0.0)
    if p15h > p15l and p15l > 0 and spot > 0:
        p15_range = p15h - p15l
        p15_pos = (spot - p15l) / p15_range
        # Lower 25% of P15 Range or below P15L (Support Zone / Spring Reversion)
        if p15_pos <= 0.25:
            score += 1.5
            factors.append(f"P15 Support Zone (pos {p15_pos:.2f} <= 0.25, Spring Reversal +1.5)")
        # Upper 25% of P15 Range or above P15H (Resistance Zone / Sweep Reversion)
        elif p15_pos >= 0.75:
            score -= 1.5
            factors.append(f"P15 Resistance Zone (pos {p15_pos:.2f} >= 0.75, Sweep Reversal -1.5)")
        # Inside Range Harmonic (Lower half vs Upper half)
        elif 0.25 < p15_pos < 0.50:
            score += 0.5
            factors.append(f"P15 Lower-Half Compression (pos {p15_pos:.2f}, Bullish Bias +0.5)")
        elif 0.50 <= p15_pos < 0.75:
            score -= 0.5
            factors.append(f"P15 Upper-Half Compression (pos {p15_pos:.2f}, Bearish Bias -0.5)")

    # Pure Chart-Only Score (0% Kalshi price contamination + upper/lower BB ceiling dampener)
    kalshi_component = (
        2.0 if raw_kalshi > 4.0
        else (1.0 if raw_kalshi > 0 else (-2.0 if raw_kalshi < -4.0 else (-1.0 if raw_kalshi < 0 else 0.0)))
    )
    pure_chart_score = score - kalshi_component
    pure_chart_factors = [f for f in factors if not f.startswith("Kalshi YES")]
    if bbb_0 >= 0.98 and pure_chart_score > 0:
        pure_chart_score -= 1.5
        pure_chart_factors.append(f"Upper BB ceiling %b={bbb_0:.2f} (-1.5)")
    elif bbb_0 <= 0.02 and pure_chart_score < 0:
        pure_chart_score += 1.5
        pure_chart_factors.append(f"Lower BB floor %b={bbb_0:.2f} (+1.5)")

    recommended_side = "yes" if score >= 0 else "no"
    pure_recommended_side = "yes" if pure_chart_score >= 0 else "no"
    return {
        "score": round(score, 2),
        "pure_chart_score": round(pure_chart_score, 2),
        "recommended_side": recommended_side,
        "pure_chart_recommended_side": pure_recommended_side,
        "dist_atr": round(dist_atr, 3),
        "kalshi_yes_prob": round(k_yes, 1),
        "bbb_slope": round(bbb_slope, 4),
        "factors": factors,
        "pure_chart_factors": pure_chart_factors,
    }


if __name__ == "__main__":
    from data_fetcher import fetch_15m_candles
    df = fetch_15m_candles(limit=250)
    result = analyze_btc_15m(df)
    logger.info("=" * 60)
    logger.info(f"BTC 15-MINUTE ANALYSIS: {result['direction']}")
    logger.info(f"Current Price: ${result['price']:.2f}")
    logger.info(f"Confluence Score: {result['confluence_score']} / 100")
    logger.info(f"Confidence: {result['confidence_percent']}%")
    logger.info("=" * 60)
    logger.info("Bullish Factors:")
    for r in result["reasons_bullish"]:
        logger.info(f"  + {r}")
    logger.info("\nBearish Factors:")
    for r in result["reasons_bearish"]:
        logger.info(f"  - {r}")
    logger.info("\nTrade Setup:")
    for k, v in result["trade_setup"].items():
        logger.info(f"  {k}: {v}")

