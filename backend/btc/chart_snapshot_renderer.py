"""
Institutional Multimodal 3-Timeframe Trinity Chart Snapshot Renderer for Gemini Vision.
SINGULARITY TIER UPGRADE:
- Cosmic Brownian Bridge dynamic survival funnels replace static amber deadzone boxes.
- Dynamic momentum vector arrows from live spot pointer show directional force.
- Candle-by-candle printed wick percentages (UW / LW %) with >= 45% absorption highlights.
- Embedded Singularity HUD Banner: 5-Tier status, Brownian clearance, 60s TWAP, CVD, VWAP.
- Zero-PASS Binary Mandate visual alignment for Gemini 3.8 Flash.
"""

import base64
import io
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)


def _load_fonts() -> Tuple[Any, Any, Any, Any]:
    try:
        f_title = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", 15)
        f_sub = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", 12)
        f_lbl = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 11)
        f_tiny = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 9)
        return f_title, f_sub, f_lbl, f_tiny
    except Exception:
        d = ImageFont.load_default()
        return d, d, d, d


def _fmt_price(val: float, asset: str = "BTC") -> str:
    a = str(asset or "BTC").upper()
    if a == "DOGE" or (0 < abs(val) < 1.0):
        return f"${val:,.5f}"
    if a in ("SOL", "XRP") or (1.0 <= abs(val) < 500.0):
        return f"${val:,.2f}"
    return f"${val:,.2f}"


def _draw_dashed_hline(
    draw: ImageDraw.ImageDraw,
    x0: int,
    x1: int,
    y: int,
    color: Tuple[int, int, int, int],
    dash_len: int = 8,
    gap_len: int = 5,
    width: int = 1,
) -> None:
    cur_x = x0
    while cur_x < x1:
        end_x = min(x1, cur_x + dash_len)
        draw.line([(cur_x, y), (end_x, y)], fill=color, width=width)
        cur_x += dash_len + gap_len


def _draw_vector_arrow(
    draw: ImageDraw.ImageDraw,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    color: Tuple[int, int, int, int],
    width: int = 3,
    arrow_size: int = 8,
) -> None:
    """Draws a directional momentum vector arrow with a solid triangular head."""
    draw.line([(x0, y0), (x1, y1)], fill=color, width=width)
    dx = x1 - x0
    dy = y1 - y0
    length = math.hypot(dx, dy)
    if length < 1e-4:
        return
    ux = dx / length
    uy = dy / length
    # Perpendicular unit vector
    px = -uy
    py = ux

    p1 = (x1, y1)
    p2 = (int(x1 - arrow_size * ux + (arrow_size * 0.5) * px), int(y1 - arrow_size * uy + (arrow_size * 0.5) * py))
    p3 = (int(x1 - arrow_size * ux - (arrow_size * 0.5) * px), int(y1 - arrow_size * uy - (arrow_size * 0.5) * py))
    draw.polygon([p1, p2, p3], fill=color)


def _draw_brownian_funnel(
    ov_draw: ImageDraw.ImageDraw,
    draw: ImageDraw.ImageDraw,
    x0: int,
    x1: int,
    y_min_pixel: int,
    y_max_pixel: int,
    y_fn: Any,
    strike: float,
    cushion_buffer: float,
    sec_elapsed: float,
    steps: int = 24,
) -> None:
    """
    Renders narrowing Cosmic Brownian Bridge survival funnel:
    tau(t) = sqrt(max(0, 900 - t) / 900)
    As t -> 900s expiration, diffusion variance compresses to strike.
    """
    if x1 <= x0 or cushion_buffer <= 0:
        return

    top_pts: List[Tuple[int, int]] = []
    bot_pts: List[Tuple[int, int]] = []

    # Calculate time mapped across panel width from sec_elapsed to 900s (or 0 to 900)
    for i in range(steps + 1):
        frac = i / float(steps)
        xi = int(x0 + frac * (x1 - x0))
        # Simulated time along horizontal projection
        t_sim = min(900.0, max(0.0, sec_elapsed + frac * (900.0 - sec_elapsed)))
        tau = math.sqrt(max(0.0, (900.0 - t_sim) / 900.0))
        sigma_buf = cushion_buffer * tau

        y_top = y_fn(strike + sigma_buf)
        y_bot = y_fn(strike - sigma_buf)

        # Clamp within panel boundaries
        y_top_c = max(y_min_pixel, min(y_max_pixel, y_top))
        y_bot_c = max(y_min_pixel, min(y_max_pixel, y_bot))

        top_pts.append((xi, y_top_c))
        bot_pts.append((xi, y_bot_c))

    # Fill narrowing survival envelope with translucent cosmic violet/amber
    polygon = top_pts + list(reversed(bot_pts))
    ov_draw.polygon(polygon, fill=(120, 60, 210, 24))

    # Upper and lower Brownian survival boundary contours
    draw.line(top_pts, fill=(175, 120, 255, 140), width=1)
    draw.line(bot_pts, fill=(175, 120, 255, 140), width=1)


def render_gemini_chart_snapshot(
    asset: str,
    ticker: str,
    strike: float,
    spot: float,
    sec_elapsed: float,
    df_15m: Any,
    df_5m: Any = None,
    df_1m: Any = None,
    dossier: Optional[Dict[str, Any]] = None,
    **kwargs: Any,
) -> Optional[Dict[str, Any]]:
    """
    Renders the Singularity Tier 3-Timeframe Trinity visual chart (15m + 5m + 1m) as a high-contrast PNG.
    """
    try:
        if df_15m is None or len(df_15m) < 4:
            return None

        a_up = str(asset or "BTC").upper()

        # Fetch 5m and 1m if missing
        from backend.engine.multi_asset_fetcher import fetch_asset_candles
        if df_5m is None or len(df_5m) < 4:
            try:
                df_5m = fetch_asset_candles(a_up, "5m", limit=16)
            except Exception:
                df_5m = None

        if df_1m is None or len(df_1m) < 3:
            try:
                df_1m = fetch_asset_candles(a_up, "1m", limit=16)
            except Exception:
                df_1m = None

        W, H = 1440, 750
        img = Image.new("RGBA", (W, H), (10, 14, 23, 255))
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        ov_draw = ImageDraw.Draw(overlay)
        f_title, f_sub, f_lbl, f_tiny = _load_fonts()

        # Extract indicators & Cosmic Brownian Physics
        curr_15m = df_15m.iloc[-1]
        rsi_now = float(curr_15m.get("rsi", 50.0) or 50.0)
        adx_now = float(curr_15m.get("adx", 20.0) or 20.0)
        trend_1h = str(curr_15m.get("trend_1h", "NEUTRAL")).upper()
        ema9_now = float(curr_15m.get("ema_9", spot) or spot)
        ema21_now = float(curr_15m.get("ema_21", spot) or spot)
        vwap_now = float(curr_15m.get("vwap", spot) or spot)
        atr_val = float(curr_15m.get("atr", 0.0) or 0.0)
        if atr_val <= 0:
            atr_val = 150.0 if a_up == "BTC" else (max(1.0, spot * 0.002))

        # Orderbook Imbalance (Upgrade C)
        try:
            from backend.btc.data_fetcher import get_coinbase_orderbook_imbalance
            ob_info = get_coinbase_orderbook_imbalance(a_up) or {}
            ob_ratio = float(ob_info.get("imbalance_ratio", 0.50) or 0.50)
            ob_status = str(ob_info.get("status", "BALANCED")).upper()
        except Exception:
            ob_ratio = 0.50
            ob_status = "BALANCED"

        # Perp Liquidation Risk (Upgrade B)
        try:
            from backend.btc.liquidation_feed import fetch_perp_liquidation_and_funding
            liq_info = fetch_perp_liquidation_and_funding(a_up) or {}
            long_flush = str(liq_info.get("long_flush_risk", "LOW")).upper()
            short_sq = str(liq_info.get("short_squeeze_risk", "LOW")).upper()
            liq_pres = str(liq_info.get("liquidation_pressure", "BALANCED")).upper()
        except Exception:
            long_flush, short_sq, liq_pres = "LOW", "LOW", "BALANCED"

        # Cosmic Brownian Bridge Buffer: tau = sqrt((900 - t)/900)
        rem_sec = max(0.0, 900.0 - float(sec_elapsed))
        tau = math.sqrt(rem_sec / 900.0)
        cushion_buffer = max(0.20 * atr_val, 15.0 if a_up == "BTC" else (0.5))
        current_brownian_buffer = cushion_buffer * tau

        delta = spot - strike
        delta_pct = (delta / strike * 100.0) if strike > 0 else 0.0
        is_above = delta >= 0
        is_tier1_cleared = abs(delta) >= current_brownian_buffer

        # CVD Extraction
        cvd_val = float(
            ((dossier or {}).get("realtime_taker_aggressor_cvd") or {}).get("cvd_5m")
            or ((dossier or {}).get("cvd_orderflow_delta") or {}).get("cvd_value")
            or curr_15m.get("cvd", 0.0)
            or 0.0
        )

        # ── 1. TOP HEADER BANNER (SINGULARITY HUD) ──────────────────────────────
        draw.rectangle([(0, 0), (W, 60)], fill=(15, 20, 32, 255))
        draw.line([(0, 60), (W, 60)], fill=(45, 58, 86, 255), width=2)

        tier_status_label = "TIER 1 [CUSHION LOCK]" if is_tier1_cleared else "TIER 2-5 [CONTESTED EV]"
        header_left = (
            f"SINGULARITY RADAR: {a_up} 15M [{ticker}]  |  T+{int(sec_elapsed)}s ({int(rem_sec)}s REMAINING)  |  "
            f"Brownian Buffer: ±${current_brownian_buffer:.2f} (tau={tau:.2f})  |  Mandate: 100% BINARY"
        )
        draw.text((16, 9), header_left, fill=(235, 242, 255, 255), font=f_title)

        # Upgrade C: Orderbook Imbalance Display
        ob_bids_pct = int(round(ob_ratio * 100))
        ob_asks_pct = 100 - ob_bids_pct
        ob_color_str = "BULL_WALL" if ob_bids_pct >= 60 else ("BEAR_WALL" if ob_bids_pct <= 40 else "BALANCED")

        # Upgrade B: Liquidation Alert String
        liq_alert_str = ""
        if long_flush in ("HIGH", "EXTREME"):
            liq_alert_str = "  |  ⚠️ LIQ: LONG FLUSH ALERT"
        elif short_sq in ("HIGH", "EXTREME"):
            liq_alert_str = "  |  ⚡ LIQ: SHORT SQUEEZE ALERT"

        sub_left = (
            f"1H: {trend_1h}  |  EMA 9 vs 21: {'BULLISH' if ema9_now >= ema21_now else 'BEARISH'}  |  "
            f"RSI: {rsi_now:.1f}  |  ADX: {adx_now:.1f}  |  5m CVD: {cvd_val:+,.0f}  |  "
            f"Book: Bids {ob_bids_pct}% / Asks {ob_asks_pct}% [{ob_color_str}]{liq_alert_str}  |  Status: {tier_status_label}"
        )
        draw.text((16, 35), sub_left, fill=(160, 185, 220, 255), font=f_lbl)

        # Right status badge
        if is_tier1_cleared:
            if is_above:
                badge_bg = (0, 135, 75, 255)
                badge_border = (0, 240, 125, 255)
                zone_txt = "TIER 1 ABSOLUTE MANDATE: YES (CLEARED)"
            else:
                badge_bg = (175, 25, 50, 255)
                badge_border = (255, 55, 85, 255)
                zone_txt = "TIER 1 ABSOLUTE MANDATE: NO (CLEARED)"
        else:
            badge_bg = (115, 75, 175, 255)
            badge_border = (185, 135, 255, 255)
            zone_txt = "CONTESTED DIFFUSION: 5-TIER EV SKEW"

        sign_s = "+" if delta >= 0 else "-"
        pill_text = (
            f"SPOT: {_fmt_price(spot, a_up)}  vs  STRIKE: {_fmt_price(strike, a_up)}  "
            f"({sign_s}{_fmt_price(abs(delta), a_up)} / {delta_pct:+.2f}%)  [{zone_txt}]"
        )
        draw.rounded_rectangle([(650, 9), (W - 14, 51)], radius=6, fill=badge_bg, outline=badge_border, width=2)
        draw.text((662, 22), pill_text, fill=(255, 255, 255, 255), font=f_sub)

        # ── 2. PANEL LAYOUT (TRINITY: 42% / 33% / 25%) ───────────────────────────
        A_X0, A_X1 = 14, 595
        A_P_Y0, A_P_Y1 = 88, 465
        A_V_Y0, A_V_Y1 = 478, 570
        A_R_Y0, A_R_Y1 = 584, 715

        B_X0, B_X1 = 608, 1065
        B_P_Y0, B_P_Y1 = 88, 560
        B_V_Y0, B_V_Y1 = 574, 715

        C_X0, C_X1 = 1078, 1426
        C_P_Y0, C_P_Y1 = 88, 560
        C_V_Y0, C_V_Y1 = 574, 715

        # Titles
        draw.text((A_X0, 68), "PANEL A: 15-MINUTE MACRO STRUCTURE + BROWNIAN SURVIVAL FUNNEL", fill=(130, 205, 255, 255), font=f_sub)
        draw.text((B_X0, 68), "PANEL B: 5-MINUTE TACTICAL CYCLE + WICK ABSORPTION FORENSICS", fill=(160, 235, 130, 255), font=f_sub)
        draw.text((C_X0, 68), "PANEL C: 1-MINUTE MICRO-DRIVE & MOMENTUM VECTOR", fill=(255, 215, 80, 255), font=f_sub)

        for (x0, y0, x1, y1) in [
            (A_X0, A_P_Y0, A_X1, A_P_Y1), (A_X0, A_V_Y0, A_X1, A_V_Y1), (A_X0, A_R_Y0, A_X1, A_R_Y1),
            (B_X0, B_P_Y0, B_X1, B_P_Y1), (B_X0, B_V_Y0, B_X1, B_V_Y1),
            (C_X0, C_P_Y0, C_X1, C_P_Y1), (C_X0, C_V_Y0, C_X1, C_V_Y1),
        ]:
            draw.rectangle([(x0, y0), (x1, y1)], fill=(13, 18, 30, 255), outline=(36, 46, 68, 255), width=1)

        # ── 3. RENDER PANEL A (15M MACRO: 16 BARS = 4 HOURS) ─────────────────────
        sub_15 = df_15m.tail(16).copy().reset_index(drop=True)
        n15 = len(sub_15)

        h15 = [float(r.get("high", 0) or 0) for _, r in sub_15.iterrows()]
        l15 = [float(r.get("low", 0) or 0) for _, r in sub_15.iterrows()]
        o15 = [float(r.get("open", 0) or 0) for _, r in sub_15.iterrows()]
        c15 = [float(r.get("close", 0) or 0) for _, r in sub_15.iterrows()]
        v15 = [float(r.get("volume", 0) or 0) for _, r in sub_15.iterrows()]
        if n15 > 0 and spot > 0:
            c15[-1] = spot
            h15[-1] = max(h15[-1], spot)
            l15[-1] = min(l15[-1], spot) if l15[-1] > 0 else spot

        sh_4h, sl_4h = max(h15), min(l15)
        p_min_A, p_max_A = min(sl_4h, strike - cushion_buffer, spot), max(sh_4h, strike + cushion_buffer, spot)
        for _, r in sub_15.iterrows():
            bbu, bbl = float(r.get("bb_upper", 0) or 0), float(r.get("bb_lower", 0) or 0)
            if bbu > 0: p_max_A = max(p_max_A, bbu)
            if bbl > 0: p_min_A = min(p_min_A, bbl)
        pad_A = max((p_max_A - p_min_A) * 0.08, strike * 0.0006, 1e-6)
        p_min_A -= pad_A
        p_max_A += pad_A

        def y_A(p: float) -> int:
            f = (p - p_min_A) / max(p_max_A - p_min_A, 1e-9)
            return int(A_P_Y1 - max(0.0, min(1.0, f)) * (A_P_Y1 - A_P_Y0))

        y_strk_A = y_A(strike)

        # Cosmic Brownian Bridge Dynamic Funnel replaces static box
        _draw_brownian_funnel(
            ov_draw=ov_draw,
            draw=draw,
            x0=A_X0 + 2,
            x1=A_X1 - 2,
            y_min_pixel=A_P_Y0 + 2,
            y_max_pixel=A_P_Y1 - 2,
            y_fn=y_A,
            strike=strike,
            cushion_buffer=cushion_buffer,
            sec_elapsed=sec_elapsed,
        )

        draw.text((A_X0 + 6, max(A_P_Y0 + 4, y_strk_A - 26)), f"BROWNIAN SURVIVAL FUNNEL (±${current_brownian_buffer:.1f})", fill=(200, 160, 255, 220), font=f_tiny)

        for i in range(5):
            gp = p_min_A + (p_max_A - p_min_A) * (i / 4.0)
            draw.line([(A_X0, y_A(gp)), (A_X1, y_A(gp))], fill=(24, 32, 48, 255), width=1)

        # 4H Swing High / Low
        y_sh_A = y_A(sh_4h)
        y_sl_A = y_A(sl_4h)
        _draw_dashed_hline(draw, A_X0 + 2, A_X1 - 2, y_sh_A, (255, 110, 130, 180), dash_len=4, gap_len=5)
        draw.text((A_X0 + 6, max(A_P_Y0 + 2, y_sh_A - 11)), f"4H HIGH: {_fmt_price(sh_4h, a_up)}", fill=(255, 130, 145, 255), font=f_tiny)
        _draw_dashed_hline(draw, A_X0 + 2, A_X1 - 2, y_sl_A, (90, 230, 150, 180), dash_len=4, gap_len=5)
        draw.text((A_X0 + 6, min(A_P_Y1 - 12, y_sl_A + 2)), f"4H LOW: {_fmt_price(sl_4h, a_up)}", fill=(105, 240, 165, 255), font=f_tiny)

        usable_w_A = (A_X1 - A_X0) - 80
        step_A = usable_w_A / max(n15, 1)
        cw_A = max(7, int(step_A * 0.62))
        def x_A(idx: int) -> int: return int(A_X0 + 14 + (idx + 0.5) * step_A)

        # EMA curves & VWAP
        ema9_A, ema21_A, ema50_A, bbu_A, bbl_A, vwap_A = [], [], [], [], [], []
        for idx, r in sub_15.iterrows():
            cx = x_A(idx)
            e9, e21, e50 = float(r.get("ema_9", 0) or 0), float(r.get("ema_21", 0) or 0), float(r.get("ema_50", 0) or 0)
            bu, bl = float(r.get("bb_upper", 0) or 0), float(r.get("bb_lower", 0) or 0)
            vwap = float(r.get("vwap", 0) or 0)
            if e9 > 0: ema9_A.append((cx, y_A(e9)))
            if e21 > 0: ema21_A.append((cx, y_A(e21)))
            if e50 > 0: ema50_A.append((cx, y_A(e50)))
            if bu > 0: bbu_A.append((cx, y_A(bu)))
            if bl > 0: bbl_A.append((cx, y_A(bl)))
            if vwap > 0: vwap_A.append((cx, y_A(vwap)))

        if len(bbu_A) >= 2: draw.line(bbu_A, fill=(90, 130, 210, 150), width=1)
        if len(bbl_A) >= 2: draw.line(bbl_A, fill=(90, 130, 210, 150), width=1)
        if len(vwap_A) >= 2: draw.line(vwap_A, fill=(255, 255, 255, 220), width=1)
        if len(ema50_A) >= 2: draw.line(ema50_A, fill=(195, 110, 255, 230), width=2)
        if len(ema21_A) >= 2: draw.line(ema21_A, fill=(255, 165, 40, 240), width=2)
        if len(ema9_A) >= 2: draw.line(ema9_A, fill=(0, 225, 255, 255), width=2)

        # 15m Candlesticks with printed wick forensics (UW% / LW%)
        max_v_A = max(v15 + [1e-6])
        for idx in range(n15):
            cx = x_A(idx)
            o, h, l, c, v = o15[idx], h15[idx], l15[idx], c15[idx], v15[idx]
            bull = c >= o
            col = (0, 230, 118, 255) if bull else (255, 45, 85, 255)
            wcol = (120, 245, 175, 255) if bull else (255, 120, 145, 255)
            draw.line([(cx, y_A(h)), (cx, y_A(l))], fill=wcol, width=2)
            top_b, bot_b = min(y_A(o), y_A(c)), max(y_A(o), y_A(c))
            if bot_b - top_b < 2: bot_b = top_b + 2
            hw = cw_A // 2
            draw.rectangle([(cx - hw, top_b), (cx + hw, bot_b)], fill=col, outline=col)

            # Forensic Wick Calculations
            candle_rng = max(h - l, 1e-6)
            uw_pct = ((h - max(o, c)) / candle_rng) * 100.0
            lw_pct = ((min(o, c) - l) / candle_rng) * 100.0

            # Active candle spotlight & momentum vector
            if idx == n15 - 1:
                draw.rectangle([(cx - hw - 3, top_b - 3), (cx + hw + 3, bot_b + 3)], outline=(255, 255, 0, 255), width=2)
                # Dynamic momentum vector arrow from active close
                impulse = c - o
                vec_len = min(40, max(12, int(abs(impulse) / max(atr_val * 0.05, 1.0) * 15)))
                target_y = y_A(c) - vec_len if impulse >= 0 else y_A(c) + vec_len
                arrow_color = (0, 255, 140, 255) if impulse >= 0 else (255, 60, 95, 255)
                _draw_vector_arrow(draw, cx, y_A(c), cx, target_y, arrow_color, width=3, arrow_size=7)

            # Print printed wick percentages for the last 5 candles
            if idx >= n15 - 5:
                y_uw_txt = max(A_P_Y0 + 2, y_A(h) - 10)
                y_lw_txt = min(A_P_Y1 - 10, y_A(l) + 2)
                if uw_pct >= 45.0:
                    draw.rectangle([(cx - 16, y_uw_txt - 1), (cx + 16, y_uw_txt + 9)], fill=(160, 20, 40, 220))
                    draw.text((cx - 14, y_uw_txt), f"UW{uw_pct:.0f}%", fill=(255, 255, 255, 255), font=f_tiny)
                if lw_pct >= 45.0:
                    draw.rectangle([(cx - 16, y_lw_txt - 1), (cx + 16, y_lw_txt + 9)], fill=(0, 120, 60, 220))
                    draw.text((cx - 14, y_lw_txt), f"LW{lw_pct:.0f}%", fill=(255, 255, 255, 255), font=f_tiny)

            # Volume
            vf = min(1.0, max(0.04, v / max_v_A))
            vy = int(A_V_Y1 - vf * (A_V_Y1 - A_V_Y0 - 14))
            draw.rectangle([(cx - hw, vy), (cx + hw, A_V_Y1 - 1)], fill=(0, 230, 118, 220) if bull else (255, 45, 85, 220))

        draw.text((A_X0 + 6, A_V_Y0 + 2), "15M VOL", fill=(140, 160, 195, 255), font=f_tiny)

        # Kalshi Strike on Panel A
        _draw_dashed_hline(draw, A_X0 + 2, A_X1 - 2, y_strk_A, (255, 215, 0, 255), dash_len=8, gap_len=4, width=2)
        draw.rectangle([(A_X1 - 75, y_strk_A - 8), (A_X1 - 2, y_strk_A + 8)], fill=(255, 205, 0, 255))
        draw.text((A_X1 - 72, y_strk_A - 5), "STRIKE", fill=(10, 14, 24, 255), font=f_tiny)

        # Live Spot Pointer on Panel A
        y_spot_A = y_A(spot)
        spot_col_A = (0, 230, 118, 255) if is_above else (255, 50, 80, 255)
        draw.line([(A_X0 + 2, y_spot_A), (A_X1 - 2, y_spot_A)], fill=spot_col_A, width=1)
        draw.rectangle([(A_X1 - 85, y_spot_A - 8), (A_X1 - 2, y_spot_A + 8)], fill=spot_col_A)
        draw.text((A_X1 - 82, y_spot_A - 5), f"{_fmt_price(spot, a_up)}", fill=(10, 14, 24, 255), font=f_tiny)

        # Panel A RSI(14)
        def y_rsi(rv: float) -> int:
            f = (max(10.0, min(90.0, rv)) - 10.0) / 80.0
            return int(A_R_Y1 - f * (A_R_Y1 - A_R_Y0 - 12))

        _draw_dashed_hline(draw, A_X0 + 2, A_X1 - 2, y_rsi(70.0), (255, 90, 110, 160), dash_len=4, gap_len=5)
        _draw_dashed_hline(draw, A_X0 + 2, A_X1 - 2, y_rsi(50.0), (105, 120, 150, 130), dash_len=3, gap_len=6)
        _draw_dashed_hline(draw, A_X0 + 2, A_X1 - 2, y_rsi(30.0), (80, 230, 145, 160), dash_len=4, gap_len=5)
        rsi_pts_A = [(x_A(idx), y_rsi(float(r.get("rsi", 50.0) or 50.0))) for idx, r in sub_15.iterrows()]
        if len(rsi_pts_A) >= 2:
            draw.line(rsi_pts_A, fill=(255, 210, 75, 255), width=2)
        draw.text((A_X0 + 6, A_R_Y0 + 2), f"RSI(14): {rsi_now:.1f} [70=OB / 30=OS]", fill=(255, 215, 90, 255), font=f_tiny)

        # ── 4. RENDER PANEL B (5M TACTICAL: 12 BARS = 1 HOUR) ────────────────────
        sub_5 = df_5m.tail(12).copy().reset_index(drop=True) if (df_5m is not None and len(df_5m) >= 3) else sub_15.tail(8).copy().reset_index(drop=True)
        n5 = len(sub_5)

        h5 = [float(r.get("high", 0) or 0) for _, r in sub_5.iterrows()]
        l5 = [float(r.get("low", 0) or 0) for _, r in sub_5.iterrows()]
        o5 = [float(r.get("open", 0) or 0) for _, r in sub_5.iterrows()]
        c5 = [float(r.get("close", 0) or 0) for _, r in sub_5.iterrows()]
        v5 = [float(r.get("volume", 0) or 0) for _, r in sub_5.iterrows()]
        if n5 > 0 and spot > 0:
            c5[-1] = spot
            h5[-1] = max(h5[-1], spot)
            l5[-1] = min(l5[-1], spot) if l5[-1] > 0 else spot

        p_min_B, p_max_B = min(min(l5), strike - cushion_buffer, spot), max(max(h5), strike + cushion_buffer, spot)
        pad_B = max((p_max_B - p_min_B) * 0.10, strike * 0.0005, 1e-6)
        p_min_B -= pad_B
        p_max_B += pad_B

        def y_B(p: float) -> int:
            f = (p - p_min_B) / max(p_max_B - p_min_B, 1e-9)
            return int(B_P_Y1 - max(0.0, min(1.0, f)) * (B_P_Y1 - B_P_Y0))

        y_strk_B = y_B(strike)

        # Cosmic Brownian Funnel on Panel B
        _draw_brownian_funnel(
            ov_draw=ov_draw,
            draw=draw,
            x0=B_X0 + 2,
            x1=B_X1 - 2,
            y_min_pixel=B_P_Y0 + 2,
            y_max_pixel=B_P_Y1 - 2,
            y_fn=y_B,
            strike=strike,
            cushion_buffer=cushion_buffer,
            sec_elapsed=sec_elapsed,
        )

        for i in range(5):
            draw.line([(B_X0, y_B(p_min_B + (p_max_B - p_min_B)*(i/4.0))), (B_X1, y_B(p_min_B + (p_max_B - p_min_B)*(i/4.0)))], fill=(24, 32, 48, 255), width=1)

        usable_w_B = (B_X1 - B_X0) - 75
        step_B = usable_w_B / max(n5, 1)
        cw_B = max(8, int(step_B * 0.64))
        def x_B(idx: int) -> int: return int(B_X0 + 14 + (idx + 0.5) * step_B)

        # 5m EMA9, 21 & VWAP
        ema9_B, ema21_B, vwap_B = [], [], []
        for idx, r in sub_5.iterrows():
            cx = x_B(idx)
            e9 = float(r.get("ema_9", 0) or 0)
            e21 = float(r.get("ema_21", 0) or 0)
            vwap = float(r.get("vwap", 0) or 0)
            if e9 > 0: ema9_B.append((cx, y_B(e9)))
            if e21 > 0: ema21_B.append((cx, y_B(e21)))
            if vwap > 0: vwap_B.append((cx, y_B(vwap)))
        if len(vwap_B) >= 2: draw.line(vwap_B, fill=(255, 255, 255, 220), width=1)
        if len(ema21_B) >= 2: draw.line(ema21_B, fill=(255, 165, 40, 240), width=2)
        if len(ema9_B) >= 2: draw.line(ema9_B, fill=(0, 225, 255, 255), width=2)

        max_v_B = max(v5 + [1e-6])
        for idx in range(n5):
            cx = x_B(idx)
            o, h, l, c, v = o5[idx], h5[idx], l5[idx], c5[idx], v5[idx]
            bull = c >= o
            col = (0, 230, 118, 255) if bull else (255, 45, 85, 255)
            wcol = (120, 245, 175, 255) if bull else (255, 120, 145, 255)
            draw.line([(cx, y_B(h)), (cx, y_B(l))], fill=wcol, width=2)
            top_b, bot_b = min(y_B(o), y_B(c)), max(y_B(o), y_B(c))
            if bot_b - top_b < 2: bot_b = top_b + 2
            hw = cw_B // 2
            draw.rectangle([(cx - hw, top_b), (cx + hw, bot_b)], fill=col, outline=col)

            # Candle Wick Percentages & Absorption Highlighting
            c_rng_5 = max(h - l, 1e-6)
            uw_5 = ((h - max(o, c)) / c_rng_5) * 100.0
            lw_5 = ((min(o, c) - l) / c_rng_5) * 100.0

            if idx == n5 - 1:
                draw.rectangle([(cx - hw - 3, top_b - 3), (cx + hw + 3, bot_b + 3)], outline=(255, 255, 0, 255), width=2)
                # Active momentum vector
                imp_5 = c - o
                vec_len_5 = min(36, max(10, int(abs(imp_5) / max(atr_val * 0.04, 1.0) * 14)))
                t_y5 = y_B(c) - vec_len_5 if imp_5 >= 0 else y_B(c) + vec_len_5
                _draw_vector_arrow(draw, cx, y_B(c), cx, t_y5, (0, 255, 140, 255) if imp_5 >= 0 else (255, 60, 95, 255), width=3, arrow_size=6)

            if idx >= n5 - 4:
                y_uw5 = max(B_P_Y0 + 2, y_B(h) - 10)
                y_lw5 = min(B_P_Y1 - 10, y_B(l) + 2)
                if uw_5 >= 45.0:
                    draw.rectangle([(cx - 16, y_uw5 - 1), (cx + 16, y_uw5 + 9)], fill=(160, 20, 40, 220))
                    draw.text((cx - 14, y_uw5), f"UW{uw_5:.0f}%", fill=(255, 255, 255, 255), font=f_tiny)
                if lw_5 >= 45.0:
                    draw.rectangle([(cx - 16, y_lw5 - 1), (cx + 16, y_lw5 + 9)], fill=(0, 120, 60, 220))
                    draw.text((cx - 14, y_lw5), f"LW{lw_5:.0f}%", fill=(255, 255, 255, 255), font=f_tiny)

            vf = min(1.0, max(0.04, v / max_v_B))
            vy = int(B_V_Y1 - vf * (B_V_Y1 - B_V_Y0 - 14))
            draw.rectangle([(cx - hw, vy), (cx + hw, B_V_Y1 - 1)], fill=(0, 230, 118, 220) if bull else (255, 45, 85, 220))

        draw.text((B_X0 + 6, B_V_Y0 + 2), "5M VOLUME (BUY/SELL PRESSURE)", fill=(140, 160, 195, 255), font=f_tiny)

        _draw_dashed_hline(draw, B_X0 + 2, B_X1 - 2, y_strk_B, (255, 215, 0, 255), dash_len=8, gap_len=4, width=2)
        draw.text((B_X0 + 6, max(B_P_Y0 + 4, y_strk_B - 14)), f"STRIKE: {_fmt_price(strike, a_up)}", fill=(255, 220, 60, 255), font=f_tiny)
        draw.text((B_X1 - 180, B_P_Y0 + 6), "EMA9(Cyan) EMA21(Orange) VWAP(White)", fill=(175, 195, 225, 255), font=f_tiny)

        # ── 5. RENDER PANEL C (1M MICRO-DRIVE: 15 BARS = 15 MINUTES) ─────────────
        sub_1 = df_1m.tail(15).copy().reset_index(drop=True) if (df_1m is not None and len(df_1m) >= 3) else sub_5.tail(10).copy().reset_index(drop=True)
        n1 = len(sub_1)

        h1 = [float(r.get("high", 0) or 0) for _, r in sub_1.iterrows()]
        l1 = [float(r.get("low", 0) or 0) for _, r in sub_1.iterrows()]
        o1 = [float(r.get("open", 0) or 0) for _, r in sub_1.iterrows()]
        c1 = [float(r.get("close", 0) or 0) for _, r in sub_1.iterrows()]
        v1 = [float(r.get("volume", 0) or 0) for _, r in sub_1.iterrows()]
        if n1 > 0 and spot > 0:
            c1[-1] = spot
            h1[-1] = max(h1[-1], spot)
            l1[-1] = min(l1[-1], spot) if l1[-1] > 0 else spot

        p_min_C, p_max_C = min(min(l1), strike - cushion_buffer, spot), max(max(h1), strike + cushion_buffer, spot)
        pad_C = max((p_max_C - p_min_C) * 0.12, strike * 0.0004, 1e-6)
        p_min_C -= pad_C
        p_max_C += pad_C

        def y_C(p: float) -> int:
            f = (p - p_min_C) / max(p_max_C - p_min_C, 1e-9)
            return int(C_P_Y1 - max(0.0, min(1.0, f)) * (C_P_Y1 - C_P_Y0))

        y_strk_C = y_C(strike)

        # Cosmic Brownian Funnel on Panel C
        _draw_brownian_funnel(
            ov_draw=ov_draw,
            draw=draw,
            x0=C_X0 + 2,
            x1=C_X1 - 2,
            y_min_pixel=C_P_Y0 + 2,
            y_max_pixel=C_P_Y1 - 2,
            y_fn=y_C,
            strike=strike,
            cushion_buffer=cushion_buffer,
            sec_elapsed=sec_elapsed,
        )

        for i in range(5):
            gp = p_min_C + (p_max_C - p_min_C) * (i / 4.0)
            draw.line([(C_X0, y_C(gp)), (C_X1, y_C(gp))], fill=(24, 32, 48, 255), width=1)
            draw.text((C_X1 - 65, y_C(gp) - 6), _fmt_price(gp, a_up), fill=(140, 160, 190, 255), font=f_tiny)

        usable_w_C = (C_X1 - C_X0) - 75
        step_C = usable_w_C / max(n1, 1)
        cw_C = max(7, int(step_C * 0.62))
        def x_C(idx: int) -> int: return int(C_X0 + 10 + (idx + 0.5) * step_C)

        max_v_C = max(v1 + [1e-6])
        # Upgrade A: Real-time WebSocket Order Flow CVD Delta for the active candle
        ws_flow_summary = {}
        try:
            from backend.btc.kalshi_ws import get_trade_flow_summary
            ws_flow_summary = get_trade_flow_summary(ticker) or {}
        except Exception:
            pass
        flow_verdict = ws_flow_summary.get("tape_orderflow_verdict", "")
        flow_net_ratio = float(ws_flow_summary.get("net_taker_flow_ratio_minus1_to_plus1", 0.0) or 0.0)

        for idx in range(n1):
            cx = x_C(idx)
            o, h, l, c, v = o1[idx], h1[idx], l1[idx], c1[idx], v1[idx]
            bull = c >= o
            col = (0, 230, 118, 255) if bull else (255, 45, 85, 255)
            wcol = (120, 245, 175, 255) if bull else (255, 120, 145, 255)
            draw.line([(cx, y_C(h)), (cx, y_C(l))], fill=wcol, width=2)
            top_b, bot_b = min(y_C(o), y_C(c)), max(y_C(o), y_C(c))
            if bot_b - top_b < 2: bot_b = top_b + 2
            hw = cw_C // 2
            draw.rectangle([(cx - hw, top_b), (cx + hw, bot_b)], fill=col, outline=col)

            # Candle Wick Percentages & Absorption Highlighting
            c_rng_1 = max(h - l, 1e-6)
            uw_1 = ((h - max(o, c)) / c_rng_1) * 100.0
            lw_1 = ((min(o, c) - l) / c_rng_1) * 100.0

            if idx == n1 - 1:
                draw.rectangle([(cx - hw - 3, top_b - 3), (cx + hw + 3, bot_b + 3)], outline=(255, 255, 0, 255), width=2)
                # Active momentum vector arrow
                imp_1 = c - o
                vec_len_1 = min(32, max(8, int(abs(imp_1) / max(atr_val * 0.03, 1.0) * 12)))
                t_y1 = y_C(c) - vec_len_1 if imp_1 >= 0 else y_C(c) + vec_len_1
                _draw_vector_arrow(draw, cx, y_C(c), cx, t_y1, (0, 255, 140, 255) if imp_1 >= 0 else (255, 60, 95, 255), width=3, arrow_size=6)

                # Upgrade B: Draw Liquidation Spike Flag on Panel C if risk is high
                if long_flush in ("HIGH", "EXTREME"):
                    # Downward crimson triangle marker above candle
                    tri_y = max(C_P_Y0 + 4, y_C(h) - 18)
                    draw.polygon([(cx, tri_y + 10), (cx - 7, tri_y), (cx + 7, tri_y)], fill=(255, 30, 60, 255))
                    draw.text((cx - 14, tri_y - 10), "FLUSH", fill=(255, 100, 120, 255), font=f_tiny)
                elif short_sq in ("HIGH", "EXTREME"):
                    # Upward green triangle marker below candle
                    tri_y = min(C_P_Y1 - 20, y_C(l) + 12)
                    draw.polygon([(cx, tri_y), (cx - 7, tri_y + 10), (cx + 7, tri_y + 10)], fill=(0, 240, 120, 255))
                    draw.text((cx - 16, tri_y + 11), "SQUEEZE", fill=(100, 255, 150, 255), font=f_tiny)

            if idx >= n1 - 4:
                y_uw1 = max(C_P_Y0 + 2, y_C(h) - 10)
                y_lw1 = min(C_P_Y1 - 10, y_C(l) + 2)
                if uw_1 >= 45.0:
                    draw.rectangle([(cx - 16, y_uw1 - 1), (cx + 16, y_uw1 + 9)], fill=(160, 20, 40, 220))
                    draw.text((cx - 14, y_uw1), f"UW{uw_1:.0f}%", fill=(255, 255, 255, 255), font=f_tiny)
                if lw_1 >= 45.0:
                    draw.rectangle([(cx - 16, y_lw1 - 1), (cx + 16, y_lw1 + 9)], fill=(0, 120, 60, 220))
                    draw.text((cx - 14, y_lw1), f"LW{lw_1:.0f}%", fill=(255, 255, 255, 255), font=f_tiny)

            vf = min(1.0, max(0.04, v / max_v_C))
            vy = int(C_V_Y1 - vf * (C_V_Y1 - C_V_Y0 - 14))
            v_col = (0, 230, 118, 220) if bull else (255, 45, 85, 220)
            # If this is the current active bar and we have WebSocket CVD orderflow, tint the volume bar by taker aggressor
            if idx == n1 - 1 and flow_verdict:
                if "YES" in flow_verdict or flow_net_ratio > 0.15:
                    v_col = (0, 255, 180, 255)  # Bright Emerald Taker Sweep
                elif "NO" in flow_verdict or flow_net_ratio < -0.15:
                    v_col = (255, 20, 80, 255)   # Vivid Red Taker Dump
            draw.rectangle([(cx - hw, vy), (cx + hw, C_V_Y1 - 1)], fill=v_col)

        vol_lbl = "1M VOLUME + WS CVD TAKER FLOW" if flow_verdict else "1M INTRABAR VOLUME DELTA"
        draw.text((C_X0 + 6, C_V_Y0 + 2), vol_lbl, fill=(140, 160, 195, 255), font=f_tiny)

        _draw_dashed_hline(draw, C_X0 + 2, C_X1 - 2, y_strk_C, (255, 215, 0, 255), dash_len=8, gap_len=4, width=2)
        draw.text((C_X0 + 6, max(C_P_Y0 + 4, y_strk_C - 14)), f"STRIKE: {_fmt_price(strike, a_up)}", fill=(255, 220, 60, 255), font=f_tiny)

        # Micro Spot Line & Right Tag
        y_spot_C = y_C(spot)
        spot_col_C = (0, 230, 118, 255) if is_above else (255, 50, 80, 255)
        draw.line([(C_X0 + 2, y_spot_C), (C_X1 - 2, y_spot_C)], fill=spot_col_C, width=2)
        draw.rectangle([(C_X1 - 70, y_spot_C - 8), (C_X1 - 2, y_spot_C + 8)], fill=spot_col_C)
        draw.text((C_X1 - 67, y_spot_C - 5), f"{_fmt_price(spot, a_up)}", fill=(10, 14, 24, 255), font=f_tiny)

        draw.text((C_X0 + 6, C_P_Y0 + 4), "TIER 1 YES CLEARANCE ZONE", fill=(80, 245, 155, 230), font=f_tiny)
        draw.text((C_X0 + 6, C_P_Y1 - 14), "TIER 1 NO CLEARANCE ZONE", fill=(255, 110, 130, 230), font=f_tiny)

        # Composite & return (quantized palette PNG cuts payload ~60% while keeping text/lines sharp)
        final_img = Image.alpha_composite(img, overlay).convert("RGB")
        adaptive_palette = getattr(getattr(Image, "Palette", Image), "ADAPTIVE", Image.ADAPTIVE)
        final_img = final_img.convert("P", palette=adaptive_palette, colors=96)
        buf = io.BytesIO()
        final_img.save(buf, format="PNG", optimize=True)
        png_bytes = buf.getvalue()
        b64_str = base64.b64encode(png_bytes).decode("ascii")

        return {
            "mime_type": "image/png",
            "base64_data": b64_str,
            "png_bytes": png_bytes,
            "width": W,
            "height": H,
            "brownian_buffer": round(current_brownian_buffer, 2),
            "tau": round(tau, 3),
        }
    except Exception as e:
        logger.debug(f"[ChartRenderer] Failed to render trinity chart snapshot for {asset}: {e}")
        return None
