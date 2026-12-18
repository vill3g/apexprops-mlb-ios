"""
backend/engine/macro_calendar.py
High-Impact Macro Economic Event Calendar Horizon for Gemini 15M Gate.

Tracks major market-moving catalysts (FOMC Rate Decisions, FOMC Press Conferences,
CPI, PPI, NFP / Jobs, Core PCE, and GDP) to warn Gemini when entering trades inside
volatile macro event horizons.
"""

from datetime import datetime, timezone
import logging
import time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# Canonical schedule of Tier-1 US economic releases (ET hours)
# Format: (DayOfWeek 0=Mon..4=Fri, Hour, Minute, EventName, Description)
# CPI: Typically 8:30 AM ET on release days
# FOMC: Typically 2:00 PM ET statement, 2:30 PM ET press conference
# NFP: Typically First Friday 8:30 AM ET
TIER_1_STANDARD_TIMES = [
    (8, 30, "MORNING_MACRO_DATA_CPI_NFP_PPI", "8:30 AM ET Tier-1 Economic Release (CPI/NFP/PPI/Jobless Claims)"),
    (10, 0, "CONSUMER_SENTIMENT_ISM_PMI", "10:00 AM ET ISM / PMI / Consumer Confidence Release"),
    (14, 0, "FOMC_RATE_DECISION", "2:00 PM ET FOMC Rate Decision / Statement Release"),
    (14, 30, "FOMC_PRESS_CONFERENCE", "2:30 PM ET Fed Chair Press Conference"),
]


def check_macro_event_horizon(dt_now: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Checks if the current moment is near a Tier-1 high-volatility macro release window.
    Returns:
      - is_event_window: bool (True if within +-20 minutes of a Tier-1 release)
      - minutes_to_nearest_event: float (positive if ahead, negative if just passed)
      - nearest_event_name: str
      - volatility_freeze_recommended: bool
      - risk_warning: str
    """
    try:
        now_et = dt_now or datetime.now(ZoneInfo("America/New_York"))
        weekday = now_et.weekday()  # 0=Monday, 6=Sunday

        # Weekend check (crypto trades 24/7 but macro data releases happen Mon-Fri)
        if weekday >= 5:
            return {
                "is_event_window": False,
                "minutes_to_nearest_event": 999.0,
                "nearest_event_name": "NONE (WEEKEND)",
                "volatility_freeze_recommended": False,
                "risk_warning": "CLEAR (Weekend - No Major US Macro Data)",
            }

        now_minutes = now_et.hour * 60 + now_et.minute + now_et.second / 60.0

        min_diff = 999.0
        nearest_event = None
        nearest_name = "NONE"

        for h, m, code, desc in TIER_1_STANDARD_TIMES:
            target_minutes = h * 60 + m
            diff = target_minutes - now_minutes
            if abs(diff) < abs(min_diff):
                min_diff = diff
                nearest_event = desc
                nearest_name = code

        # High Volatility Event Window: 15 minutes before to 20 minutes after event
        is_event_window = (-20.0 <= min_diff <= 15.0)
        vol_freeze = (-10.0 <= min_diff <= 10.0)

        warning = "CLEAR"
        if vol_freeze:
            warning = f"HIGH_ALERT: Within 10m of {nearest_event}. Extreme volatility/whipsaw risk."
        elif is_event_window:
            warning = f"CAUTION: Inside 20m window of {nearest_event}."

        return {
            "is_event_window": is_event_window,
            "minutes_to_nearest_event": round(min_diff, 1),
            "nearest_event_name": nearest_name,
            "volatility_freeze_recommended": vol_freeze,
            "risk_warning": warning,
        }
    except Exception as e:
        logger.debug(f"[MacroCalendar] Error checking macro horizon: {e}")
        return {
            "is_event_window": False,
            "minutes_to_nearest_event": 999.0,
            "nearest_event_name": "ERROR",
            "volatility_freeze_recommended": False,
            "risk_warning": "CLEAR (Calendar unavailable)",
        }


WORLDWIDE_CRYPTO_SESSIONS = [
    {
        "id": "CME_FUTURES_WEEK_OPEN",
        "name": "CME Crypto Futures & Global Week Open",
        "region": "GLOBAL / CHICAGO (CME)",
        "weekdays": [6],  # Sunday
        "hour_et": 18,
        "minute_et": 0,
        "is_weekend_reopen": True,
        "impact": "Weekend break ending — institutional CME BTC futures & CME Gap liquidity begins.",
    },
    {
        "id": "ASIA_TOKYO_OPEN",
        "name": "Asia / Tokyo Institutional Crypto Open",
        "region": "ASIA / TOKYO (JST)",
        "weekdays": [6, 0, 1, 2, 3, 4],  # Sun 7:00 PM ET (Mon 8:00/9:00 AM Asia) through Fri
        "hour_et": 19,
        "minute_et": 0,
        "is_weekend_reopen": True,
        "impact": "Tokyo & Asian crypto liquidity desks and HK Spot Crypto ETFs open for the week.",
    },
    {
        "id": "EUROPE_LONDON_OPEN",
        "name": "London / Europe Institutional Crypto Open",
        "region": "EUROPE / LONDON (GMT/BST)",
        "weekdays": [0, 1, 2, 3, 4],  # Mon-Fri 3:00 AM ET (8:00 AM London)
        "hour_et": 3,
        "minute_et": 0,
        "is_weekend_reopen": True,
        "impact": "European crypto ETPs & London institutional orderbook flow comes online.",
    },
    {
        "id": "US_ETF_WALL_STREET_OPEN",
        "name": "US Spot Crypto ETFs & Wall Street Open",
        "region": "US / NEW YORK (NYSE/IBIT)",
        "weekdays": [0, 1, 2, 3, 4],  # Mon-Fri 9:30 AM ET
        "hour_et": 9,
        "minute_et": 30,
        "is_weekend_reopen": True,
        "impact": "US Spot BTC ETFs (IBIT, FBTC) & NY institutional desks open.",
    },
]


def get_worldwide_crypto_session_status(dt_now: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Evaluates worldwide institutional crypto market session openings in America/New_York (ET)
    and identifies whether any session is within its T-15m Pre-Open Warning window or
    exact Market Open Bell window.
    """
    from datetime import timedelta

    now_et = dt_now or datetime.now(ZoneInfo("America/New_York"))
    if now_et.tzinfo is None:
        now_et = now_et.replace(tzinfo=ZoneInfo("America/New_York"))
    else:
        now_et = now_et.astimezone(ZoneInfo("America/New_York"))

    wd = now_et.weekday()  # 0=Mon .. 4=Fri, 5=Sat, 6=Sun
    hr = now_et.hour
    mn = now_et.minute

    # Institutional crypto weekend break: Friday 17:00 ET -> Sunday 18:00 ET
    is_weekend_break = (
        (wd == 4 and hr >= 17)
        or (wd == 5)
        or (wd == 6 and hr < 18)
    )

    upcoming_sessions: List[Dict[str, Any]] = []
    active_alerts: List[Dict[str, Any]] = []

    for sess in WORLDWIDE_CRYPTO_SESSIONS:
        best_delta_sec: Optional[float] = None
        best_target_dt: Optional[datetime] = None

        # Search from -1 day to +7 days to catch both just-opened (within 2m) and next upcoming open
        for day_offset in range(-1, 8):
            cand_date = (now_et + timedelta(days=day_offset)).date()
            if cand_date.weekday() not in sess["weekdays"]:
                continue
            cand_dt = datetime(
                cand_date.year,
                cand_date.month,
                cand_date.day,
                sess["hour_et"],
                sess["minute_et"],
                0,
                tzinfo=ZoneInfo("America/New_York"),
            )
            delta_sec = (cand_dt - now_et).total_seconds()
            # Keep if within [-120s, +7d]
            if delta_sec >= -120.0:
                if best_delta_sec is None or delta_sec < best_delta_sec:
                    best_delta_sec = delta_sec
                    best_target_dt = cand_dt

        if best_delta_sec is None or best_target_dt is None:
            continue

        minutes_to_open = best_delta_sec / 60.0
        target_date_str = best_target_dt.strftime("%Y-%m-%d")
        is_post_weekend_wave = best_target_dt.weekday() == 6 or (
            best_target_dt.weekday() == 0 and sess["id"] in ("EUROPE_LONDON_OPEN", "US_ETF_WALL_STREET_OPEN")
        )

        alert_phase = None
        alert_title = None
        alert_subtitle = None

        # 1. Exact Market Open Bell Window: [-1.5m, +0.5m] around open (0 to 90s after open or 30s before)
        if -1.5 <= minutes_to_open <= 0.5:
            alert_phase = "MARKET_OPEN_BELL"
            alert_title = f"🔔 {sess['name']} NOW OPEN"
            alert_subtitle = f"{sess['region']} session is live! {sess['impact']}"
        # 2. T-15 Minutes Pre-Open Warning Window: [13.5m, 15.5m] before open
        elif 13.5 <= minutes_to_open <= 15.5:
            alert_phase = "T_MINUS_15M"
            alert_title = f"🌍 {sess['name']} in 15m"
            alert_subtitle = f"Opens at {best_target_dt.strftime('%I:%M %p ET')} — {sess['impact']}"

        item = {
            "id": sess["id"],
            "name": sess["name"],
            "region": sess["region"],
            "open_time_et": best_target_dt.strftime("%a %I:%M %p ET"),
            "open_iso": best_target_dt.isoformat(),
            "target_date": target_date_str,
            "seconds_to_open": round(best_delta_sec, 1),
            "minutes_to_open": round(minutes_to_open, 2),
            "is_post_weekend_wave": bool(is_post_weekend_wave),
            "impact": sess["impact"],
            "alert_phase": alert_phase,
        }
        upcoming_sessions.append(item)

        if alert_phase:
            active_alerts.append({
                "id": sess["id"],
                "phase": alert_phase,
                "dedup_key": f"crypto_session_alert_{sess['id']}_{alert_phase}_{target_date_str}",
                "title": alert_title,
                "subtitle": alert_subtitle,
                "minutes_to_open": round(minutes_to_open, 2),
                "is_post_weekend_wave": bool(is_post_weekend_wave),
            })

    upcoming_sessions.sort(key=lambda x: x["seconds_to_open"])
    next_session = upcoming_sessions[0] if upcoming_sessions else None

    return {
        "success": True,
        "now_et": now_et.strftime("%Y-%m-%d %I:%M:%S %p ET"),
        "is_weekend_break": is_weekend_break,
        "next_session": next_session,
        "upcoming_sessions": upcoming_sessions,
        "active_alerts": active_alerts,
    }
