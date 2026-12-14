"""
Live Multi-Layer Dynamic Chart Vision Engine for BTC 15M Contracts.

Renders an institutional 6-layer optical canvas in memory (zero disk I/O):
  Layer 1: 15m Macro Trend Structure + 1m Micro-Candle Flow (Dual Resolution).
  Layer 2: Kalshi Strike Horizon with Dynamic Signed Distance Field (SDF).
  Layer 3: Live Orderbook Heatmap Density Bands (Ask Walls Capping / Bid Walls Cushioning).
  Layer 4: Dynamic Indicators Overlay: EMA 9 / EMA 21 Ribbon + Session VWAP.
  Layer 5: Horizontal Volume Profile (VPVR) & Point of Control (POC) Liquidity Shelf.
  Layer 6: Expiration Delta Volatility Time-Decay Cone (Theta Cone).

Outputs:
  - Base64-encoded optimized PNG for direct Gemini 3.8 Flash Multimodal Vision input.
  - Quantitative Visual Telemetry extracted via OpenCV (0ms latency).
"""

import base64
import logging
import math
import time
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Cache for rendered visual canvases
_CANVAS_CACHE: Dict[str, Dict[str, Any]] = {}
_CACHE_TTL = 15.0  # seconds


def render_live_multi_layer_chart_canvas(
    asset: str,
    interval_id: str,
    df_15m: Any,
    spot_price: float,
    strike_price: float,
    df_1m: Optional[Any] = None,
    orderbook_data: Optional[Dict[str, Any]] = None,
    sec_elapsed: float = 0.0,
) -> Dict[str, Any]:
    """
    Renders the 6-layer institutional visual canvas and computes visual geometry.
    """
    t0 = time.time()
    cache_key = f"{asset}_{interval_id}"
    cached = _CANVAS_CACHE.get(cache_key)
    if cached and (t0 - cached.get("timestamp", 0) < _CACHE_TTL):
        return cached

    # Canvas dimensions: 540w x 270h (high density, clear institutional readability)
    width, height = 720, 360
    canvas = np.zeros((height, width, 3), dtype=np.uint8)

    # Dark institutional terminal background (#0c1017)
    canvas[:] = (23, 16, 12)

    if df_15m is None or len(df_15m) < 4:
        return {
            "available": False,
            "base64_png": "",
            "visual_summary": "Insufficient candle data for live visual rendering.",
            "render_latency_ms": 0.0,
        }

    try:
        # Extract 15m candles
        recent_15m = df_15m.tail(20).copy()
        highs_15 = recent_15m["high"].astype(float).values
        lows_15 = recent_15m["low"].astype(float).values
        opens_15 = recent_15m["open"].astype(float).values
        closes_15 = recent_15m["close"].astype(float).values
        vols_15 = recent_15m["volume"].astype(float).values if "volume" in recent_15m else np.ones(len(recent_15m))

        # Price scaling
        min_p = min(np.min(lows_15), strike_price, spot_price) * 0.9990
        max_p = max(np.max(highs_15), strike_price, spot_price) * 1.0010
        p_range = max(1.0, max_p - min_p)

        def price_to_y(p: float) -> int:
            norm = (p - min_p) / p_range
            y = int((height - 1) - norm * (height - 1))
            return max(0, min(height - 1, y))

        x_split = int(width * 0.60)   # Left 60% for 15m macro + indicators
        x_vpvr_start = int(width * 0.90) # Far right 10% for Volume Profile (VPVR)

        # ── LAYER 3: Orderbook Depth Heatmap Density Bands ─────────────────────
        wall_bias = "NEUTRAL"
        if orderbook_data:
            ask_walls = orderbook_data.get("ask_walls") or []
            for w_price, w_vol in ask_walls[:5]:
                try:
                    w_p = float(w_price)
                    if min_p <= w_p <= max_p:
                        y_w = price_to_y(w_p)
                        alpha = min(0.65, float(w_vol) / 15.0)
                        cv2.line(canvas, (0, y_w), (x_vpvr_start - 2, y_w), (40, 40, int(200 * alpha)), 2)
                except Exception:
                    pass

            bid_walls = orderbook_data.get("bid_walls") or []
            for w_price, w_vol in bid_walls[:5]:
                try:
                    w_p = float(w_price)
                    if min_p <= w_p <= max_p:
                        y_w = price_to_y(w_p)
                        alpha = min(0.65, float(w_vol) / 15.0)
                        cv2.line(canvas, (0, y_w), (x_vpvr_start - 2, y_w), (40, int(200 * alpha), 40), 2)
                except Exception:
                    pass

            bid_vol_top = sum(float(v) for _, v in (bid_walls[:3])) if bid_walls else 0.0
            ask_vol_top = sum(float(v) for _, v in (ask_walls[:3])) if ask_walls else 0.0
            if ask_vol_top > bid_vol_top * 1.5:
                wall_bias = "HEAVY_ASK_WALL_CEILING_RESISTANCE"
            elif bid_vol_top > ask_vol_top * 1.5:
                wall_bias = "HEAVY_BID_WALL_FLOOR_SUPPORT"

        # ── LAYER 5: Horizontal Volume Profile (VPVR) on Right Margin ─────────
        num_bins = 24
        bin_edges = np.linspace(min_p, max_p, num_bins + 1)
        vpvr_hist = np.zeros(num_bins, dtype=np.float32)
        
        # Distribute volume across candle ranges
        for o, c, h, l, v in zip(opens_15, closes_15, highs_15, lows_15, vols_15):
            idx_low = np.clip(np.digitize(l, bin_edges) - 1, 0, num_bins - 1)
            idx_high = np.clip(np.digitize(h, bin_edges) - 1, 0, num_bins - 1)
            span = max(1, idx_high - idx_low + 1)
            vol_per_bin = v / span
            for b in range(idx_low, idx_high + 1):
                vpvr_hist[b] += vol_per_bin

        max_vpvr = max(1.0, float(np.max(vpvr_hist)))
        poc_bin = int(np.argmax(vpvr_hist))
        poc_price = (bin_edges[poc_bin] + bin_edges[poc_bin + 1]) / 2.0
        poc_y = price_to_y(poc_price)

        # Draw VPVR Histogram bars on right 10%
        vpvr_max_w = width - x_vpvr_start - 4
        for b in range(num_bins):
            p_mid = (bin_edges[b] + bin_edges[b + 1]) / 2.0
            y_bar = price_to_y(p_mid)
            bar_len = int((vpvr_hist[b] / max_vpvr) * vpvr_max_w)
            is_poc = (b == poc_bin)
            bar_col = (50, 210, 255) if is_poc else (80, 75, 70) # Gold for POC, Slate for rest
            cv2.line(canvas, (x_vpvr_start, y_bar), (x_vpvr_start + bar_len, y_bar), bar_col, 3)

        cv2.putText(canvas, "POC", (x_vpvr_start - 24, max(14, poc_y + 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.32, (50, 210, 255), 1)

        # ── LAYER 2: Kalshi Strike Horizon & Signed Distance Field (SDF) ──────
        y_strike = price_to_y(strike_price)
        y_spot = price_to_y(spot_price)
        sdf_dist_px = float(y_strike - y_spot)  # y_strike > y_spot means spot is ABOVE strike!

        is_above = spot_price >= strike_price
        strike_color = (255, 200, 50)  # Bright cyan/gold
        cv2.line(canvas, (0, y_strike), (x_vpvr_start - 2, y_strike), strike_color, 2)
        cv2.putText(
            canvas,
            f"STRIKE: {strike_price:.2f}",
            (10, max(18, y_strike - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            strike_color,
            1,
            cv2.LINE_AA,
        )

        # ── LAYER 6: Dynamic Expiration Theta Volatility Cone ──────────────────
        # Expands from current spot to expiration boundary (reflects decaying standard deviation)
        time_left_ratio = max(0.05, (900.0 - min(890.0, sec_elapsed)) / 900.0)
        # Volatility cone width proportional to remaining time
        sigma_px = int(24.0 * math.sqrt(time_left_ratio))
        pt_spot = (x_vpvr_start - 25, y_spot)
        pt_cone_up = (x_vpvr_start - 2, max(0, y_spot - sigma_px))
        pt_cone_dn = (x_vpvr_start - 2, min(height - 1, y_spot + sigma_px))

        cone_pts = np.array([pt_spot, pt_cone_up, pt_cone_dn], np.int32)
        cv2.polylines(canvas, [cone_pts], isClosed=True, color=(100, 100, 160), thickness=1)

        # ── LAYER 1: Dual-Resolution Candlesticks (15m Macro + 1m Micro) ──────
        n_15 = len(recent_15m)
        xs_15 = np.linspace(15, x_split - 15, n_15, dtype=np.int32)
        candle_w = max(4, int((x_split - 30) / (n_15 * 1.6)))

        # Draw 15m Candlesticks
        for i in range(n_15):
            x = int(xs_15[i])
            o_y = price_to_y(opens_15[i])
            c_y = price_to_y(closes_15[i])
            h_y = price_to_y(highs_15[i])
            l_y = price_to_y(lows_15[i])

            bullish = closes_15[i] >= opens_15[i]
            color = (80, 210, 110) if bullish else (90, 90, 230)  # Bright green vs bright red

            cv2.line(canvas, (x, h_y), (x, l_y), color, 1)
            top_y = min(o_y, c_y)
            bot_y = max(o_y, c_y)
            cv2.rectangle(canvas, (x - candle_w // 2, top_y), (x + candle_w // 2, bot_y), color, -1)

        # ── LAYER 4: Dynamic Indicators Overlay: EMA Ribbon & VWAP ────────────
        # EMA 9 & EMA 21 on 15m closes
        if n_15 >= 9:
            ema9 = np.zeros(n_15)
            ema21 = np.zeros(n_15)
            k9 = 2.0 / (9.0 + 1.0)
            k21 = 2.0 / (21.0 + 1.0)
            ema9[0] = closes_15[0]
            ema21[0] = closes_15[0]
            for i in range(1, n_15):
                ema9[i] = closes_15[i] * k9 + ema9[i - 1] * (1.0 - k9)
                ema21[i] = closes_15[i] * k21 + ema21[i - 1] * (1.0 - k21)

            pts_ema9 = []
            pts_ema21 = []
            for i in range(n_15):
                pts_ema9.append((int(xs_15[i]), price_to_y(ema9[i])))
                pts_ema21.append((int(xs_15[i]), price_to_y(ema21[i])))

            cv2.polylines(canvas, [np.array(pts_ema9, np.int32)], isClosed=False, color=(240, 210, 60), thickness=1) # Cyan EMA 9
            cv2.polylines(canvas, [np.array(pts_ema21, np.int32)], isClosed=False, color=(180, 70, 220), thickness=1) # Magenta EMA 21

        # Session VWAP
        cum_vol = np.cumsum(vols_15)
        typ_price = (highs_15 + lows_15 + closes_15) / 3.0
        cum_vp = np.cumsum(typ_price * vols_15)
        vwap_vals = cum_vp / np.maximum(1e-5, cum_vol)
        pts_vwap = [(int(xs_15[i]), price_to_y(vwap_vals[i])) for i in range(n_15)]
        cv2.polylines(canvas, [np.array(pts_vwap, np.int32)], isClosed=False, color=(40, 230, 240), thickness=1) # Bright Gold VWAP

        # Panel Separators & Headers
        cv2.line(canvas, (x_split, 10), (x_split, height - 10), (80, 60, 50), 1)
        cv2.line(canvas, (x_vpvr_start, 10), (x_vpvr_start, height - 10), (70, 55, 45), 1)
        cv2.putText(canvas, "15M MACRO + EMA/VWAP", (15, height - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (140, 130, 120), 1)
        cv2.putText(canvas, "1M INTRADAY", (x_split + 10, height - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (140, 130, 120), 1)
        cv2.putText(canvas, "VPVR", (x_vpvr_start + 4, height - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.32, (140, 130, 120), 1)

        # Draw 1m Microstructure Candlesticks if available, else spot pulse
        if df_1m is not None and len(df_1m) >= 3:
            recent_1m = df_1m.tail(12).copy()
            n_1m = len(recent_1m)
            xs_1m = np.linspace(x_split + 12, x_vpvr_start - 12, n_1m, dtype=np.int32)
            c_w_1m = max(3, int((x_vpvr_start - x_split - 24) / (n_1m * 1.6)))
            o_1m = recent_1m["open"].astype(float).values
            c_1m = recent_1m["close"].astype(float).values
            h_1m = recent_1m["high"].astype(float).values
            l_1m = recent_1m["low"].astype(float).values

            for j in range(n_1m):
                x = int(xs_1m[j])
                o_y = price_to_y(o_1m[j])
                c_y = price_to_y(c_1m[j])
                h_y = price_to_y(h_1m[j])
                l_y = price_to_y(l_1m[j])
                bullish = c_1m[j] >= o_1m[j]
                color = (80, 230, 120) if bullish else (80, 80, 240)
                cv2.line(canvas, (x, h_y), (x, l_y), color, 1)
                top_y = min(o_y, c_y)
                bot_y = max(o_y, c_y)
                cv2.rectangle(canvas, (x - c_w_1m // 2, top_y), (x + c_w_1m // 2, bot_y), color, -1)
        else:
            # Draw live spot pulse marker on right edge
            cv2.circle(canvas, (x_vpvr_start - 20, y_spot), 5, (255, 255, 255), -1)
            cv2.line(canvas, (x_split + 10, y_spot), (x_vpvr_start - 10, y_spot), (220, 220, 220), 1)

        # Current Spot Banner
        spot_color = (100, 240, 120) if is_above else (100, 100, 245)
        spot_status = f"SPOT: {spot_price:.2f} ({'+' if is_above else ''}{spot_price - strike_price:.2f} to strike)"
        cv2.putText(canvas, spot_status, (width - 290, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.40, spot_color, 1, cv2.LINE_AA)

        # ── LAYER 6.5: Linear Regression Channel + HH/HL vs LH/LL Swing Structure ──
        trend_label = "SIDEWAYS"
        slope_per_bar = 0.0
        r2_val = 0.0
        swing_struct = "NEUTRAL"
        ema_stack = "MIXED"
        try:
            n_c = len(closes_15)
            x_idx = np.arange(n_c, dtype=float)
            slope_per_bar, intercept = np.polyfit(x_idx, closes_15, 1)
            reg_line = slope_per_bar * x_idx + intercept
            residuals = closes_15 - reg_line
            std_res = float(np.std(residuals)) if n_c > 2 else 0.0
            ss_res = float(np.sum(residuals ** 2))
            ss_tot = float(np.sum((closes_15 - np.mean(closes_15)) ** 2))
            r2_val = max(0.0, min(1.0, 1.0 - (ss_res / ss_tot))) if ss_tot > 1e-9 else 0.0

            ch_color = (70, 220, 110) if slope_per_bar >= 0 else (70, 70, 235)
            # Draw regression center line and +/- 1.5 sigma channel bands across 15m zone
            xs_15_pts = np.linspace(15, x_split - 10, n_c)
            for k in range(n_c - 1):
                x1, x2 = int(xs_15_pts[k]), int(xs_15_pts[k + 1])
                cv2.line(canvas, (x1, price_to_y(reg_line[k])), (x2, price_to_y(reg_line[k + 1])), ch_color, 1, cv2.LINE_AA)
                if std_res > 0:
                    cv2.line(canvas, (x1, price_to_y(reg_line[k] + 1.5 * std_res)), (x2, price_to_y(reg_line[k + 1] + 1.5 * std_res)), ch_color, 1, cv2.LINE_AA)
                    cv2.line(canvas, (x1, price_to_y(reg_line[k] - 1.5 * std_res)), (x2, price_to_y(reg_line[k + 1] - 1.5 * std_res)), ch_color, 1, cv2.LINE_AA)

            # Swing Structure (HH/HL vs LH/LL)
            from backend.btc.chart_pattern_detector import _find_swing_pivots
            sh_idx, sl_idx = _find_swing_pivots(highs_15, lows_15, order=2)
            hh_hl = 0
            lh_ll = 0
            if len(sh_idx) >= 2:
                if highs_15[sh_idx[-1]] > highs_15[sh_idx[-2]]:
                    hh_hl += 1
                    cv2.putText(canvas, "HH", (int(xs_15_pts[sh_idx[-1]]) - 8, max(14, price_to_y(highs_15[sh_idx[-1]]) - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (80, 230, 120), 1, cv2.LINE_AA)
                else:
                    lh_ll += 1
                    cv2.putText(canvas, "LH", (int(xs_15_pts[sh_idx[-1]]) - 8, max(14, price_to_y(highs_15[sh_idx[-1]]) - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (80, 80, 240), 1, cv2.LINE_AA)
            if len(sl_idx) >= 2:
                if lows_15[sl_idx[-1]] > lows_15[sl_idx[-2]]:
                    hh_hl += 1
                    cv2.putText(canvas, "HL", (int(xs_15_pts[sl_idx[-1]]) - 8, min(height - 6, price_to_y(lows_15[sl_idx[-1]]) + 12)), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (80, 230, 120), 1, cv2.LINE_AA)
                else:
                    lh_ll += 1
                    cv2.putText(canvas, "LL", (int(xs_15_pts[sl_idx[-1]]) - 8, min(height - 6, price_to_y(lows_15[sl_idx[-1]]) + 12)), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (80, 80, 240), 1, cv2.LINE_AA)

            if hh_hl >= 2 or (hh_hl == 1 and lh_ll == 0):
                swing_struct = "HH+HL"
            elif lh_ll >= 2 or (lh_ll == 1 and hh_hl == 0):
                swing_struct = "LH+LL"

            # EMA 9/21/50 Stack
            if "ema_9" in recent_15m and "ema_21" in recent_15m:
                e9 = float(recent_15m["ema_9"].iloc[-1])
                e21 = float(recent_15m["ema_21"].iloc[-1])
                e50 = float(recent_15m["ema_50"].iloc[-1]) if "ema_50" in recent_15m else e21
                if e9 > e21 >= e50:
                    ema_stack = "EMA9>21>50"
                elif e9 < e21 <= e50:
                    ema_stack = "EMA9<21<50"

            if slope_per_bar > 0 and (swing_struct == "HH+HL" or ema_stack == "EMA9>21>50"):
                trend_label = "UPTREND"
            elif slope_per_bar < 0 and (swing_struct == "LH+LL" or ema_stack == "EMA9<21<50"):
                trend_label = "DOWNTREND"
            elif abs(slope_per_bar) > (spot_price * 0.00025):
                trend_label = "UPTREND" if slope_per_bar > 0 else "DOWNTREND"

            hud_col = (80, 235, 120) if trend_label == "UPTREND" else ((80, 80, 245) if trend_label == "DOWNTREND" else (200, 200, 200))
            hud_txt = f"TREND: {trend_label} ({swing_struct} | {ema_stack} | {slope_per_bar:+.1f}/bar R2={r2_val:.2f})"
            cv2.rectangle(canvas, (10, height - 24), (16 + len(hud_txt) * 6, height - 6), (15, 18, 26), -1)
            cv2.putText(canvas, hud_txt, (14, height - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.35, hud_col, 1, cv2.LINE_AA)
        except Exception as _e_tr:
            logger.debug(f"[LiveChartVision] Trend channel overlay error: {_e_tr}")

        # ── LAYER 7: Classical Chart Pattern Overlay (15m Macro + 1m Micro) ──
        pattern_intel = {}
        try:
            from backend.btc.chart_pattern_detector import detect_chart_patterns
            pattern_intel = detect_chart_patterns(df_15m, spot=spot_price, strike=strike_price)
            if pattern_intel.get("pattern_detected"):
                p_name = pattern_intel["pattern_name"]
                p_bias = pattern_intel["directional_bias"]
                p_key = pattern_intel.get("key_level", 0.0)
                p_conf = pattern_intel.get("confidence_pct", 50.0)
                p_color = (80, 230, 120) if p_bias == "YES" else (80, 80, 240)

                # 1. Pattern Banner Tag on Top Left
                p_label = f"[{p_name}] {p_bias} ({p_conf:.0f}%)"
                cv2.rectangle(canvas, (12, 10), (14 + len(p_label)*7, 26), (20, 20, 20), -1)
                cv2.rectangle(canvas, (12, 10), (14 + len(p_label)*7, 26), p_color, 1)
                cv2.putText(canvas, p_label, (16, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.36, p_color, 1, cv2.LINE_AA)

                # 2. Draw Neckline / Key Breakout Horizon
                if p_key > 0:
                    y_key = price_to_y(p_key)
                    # Dashed horizontal neckline
                    for x_dash in range(15, x_split - 10, 8):
                        cv2.line(canvas, (x_dash, y_key), (x_dash + 4, y_key), p_color, 1)
                    cv2.putText(canvas, f"NECK: {p_key:.2f}", (x_split - 80, max(18, y_key - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.30, p_color, 1)
        except Exception as _e_pat:
            logger.debug(f"[LiveChartVision] Pattern overlay error: {_e_pat}")

        # Calculate Optical Velocity
        flow_velocity_px = round(sdf_dist_px / max(1.0, math.sqrt(max(1.0, 900.0 - sec_elapsed))), 2)

        # Encode canvas directly to base64 PNG in memory
        _, buffer = cv2.imencode(".png", canvas, [cv2.IMWRITE_PNG_COMPRESSION, 4])
        b64_png = base64.b64encode(buffer).decode("utf-8")

        micro_pattern = {}
        micro_trend = "FLAT"
        if df_1m is not None and len(df_1m) >= 10:
            try:
                from backend.btc.chart_pattern_detector import detect_chart_patterns as _detect_pat_1m
                micro_pattern = _detect_pat_1m(df_1m, spot=spot_price, strike=strike_price, window_bars=25)
                c1m = df_1m["close"].tail(10).astype(float).values
                s1m = float(np.polyfit(np.arange(len(c1m), dtype=float), c1m, 1)[0])
                micro_trend = f"{'UP' if s1m > 0 else 'DOWN'} ({s1m:+.2f}/1m)"
            except Exception:
                pass

        render_latency = round((time.time() - t0) * 1000.0, 2)
        pat_str = f"{pattern_intel.get('pattern_name')} ({pattern_intel.get('directional_bias')})" if pattern_intel.get("pattern_detected") else "NONE"
        mpat_str = f"{micro_pattern.get('pattern_name')} ({micro_pattern.get('directional_bias')})" if micro_pattern.get("pattern_detected") else "NONE"
        summary = (
            f"[Live Chart Vision v3] Spot {spot_price:.2f} vs Strike {strike_price:.2f} (SDF: {sdf_dist_px:+.1f}px, POC: {poc_price:.2f}). "
            f"Macro Trend: {trend_label} ({swing_struct}, {ema_stack}, Slope {slope_per_bar:+.1f}/bar, R2={r2_val:.2f}). "
            f"1m Micro-Trend: {micro_trend}. Wall Bias: {wall_bias}. "
            f"Patterns: 15m={pat_str}, 1m={mpat_str}. Rendered in {render_latency}ms."
        )

        res = {
            "available": True,
            "base64_png": b64_png,
            "visual_summary": summary,
            "optical_flow_velocity": flow_velocity_px,
            "wall_absorption_bias": wall_bias,
            "sdf_distance_px": sdf_dist_px,
            "poc_price": round(poc_price, 2),
            "chart_structure": "ABOVE_STRIKE_EXPANSION" if is_above else "BELOW_STRIKE_DEFENSE",
            "chart_pattern": pattern_intel,
            "render_latency_ms": render_latency,
            "timestamp": t0,
        }

        _CANVAS_CACHE[cache_key] = res
        return res

    except Exception as e:
        logger.error(f"[LiveChartVision] Error rendering live chart canvas: {e}")
        return {
            "available": False,
            "base64_png": "",
            "visual_summary": f"Live chart vision rendering error: {e}",
            "render_latency_ms": round((time.time() - t0) * 1000.0, 2),
        }
