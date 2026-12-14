from datetime import datetime
from zoneinfo import ZoneInfo

from backend.engine.macro_calendar import get_worldwide_crypto_session_status

ET = ZoneInfo("America/New_York")


def test_cme_sunday_t_minus_15m_warning():
    """Sunday 5:45 PM ET triggers T-15m warning for CME Crypto Futures & Global Week Open."""
    dt = datetime(2026, 10, 25, 17, 45, 0, tzinfo=ET)  # Sunday 5:45 PM ET
    res = get_worldwide_crypto_session_status(dt)
    assert res["success"] is True
    assert res["is_weekend_break"] is True
    alerts = res["active_alerts"]
    assert any(a["id"] == "CME_FUTURES_WEEK_OPEN" and a["phase"] == "T_MINUS_15M" for a in alerts)
    cme_alert = next(a for a in alerts if a["id"] == "CME_FUTURES_WEEK_OPEN")
    assert "15m" in cme_alert["title"]
    assert cme_alert["is_post_weekend_wave"] is True


def test_cme_sunday_exact_market_open_bell():
    """Sunday 6:00 PM ET triggers exact Market Open Bell for CME Crypto Futures & Global Week Open."""
    dt = datetime(2026, 10, 25, 18, 0, 15, tzinfo=ET)  # Sunday 6:00:15 PM ET
    res = get_worldwide_crypto_session_status(dt)
    assert res["is_weekend_break"] is False
    alerts = res["active_alerts"]
    assert any(a["id"] == "CME_FUTURES_WEEK_OPEN" and a["phase"] == "MARKET_OPEN_BELL" for a in alerts)
    cme_alert = next(a for a in alerts if a["id"] == "CME_FUTURES_WEEK_OPEN")
    assert "NOW OPEN" in cme_alert["title"]


def test_asia_tokyo_sunday_open_alerts():
    """Sunday 6:45 PM ET (T-15m) and 7:00 PM ET (Open Bell) trigger Asia/Tokyo Institutional Open."""
    dt_warn = datetime(2026, 10, 25, 18, 45, 0, tzinfo=ET)
    res_warn = get_worldwide_crypto_session_status(dt_warn)
    assert any(a["id"] == "ASIA_TOKYO_OPEN" and a["phase"] == "T_MINUS_15M" for a in res_warn["active_alerts"])

    dt_open = datetime(2026, 10, 25, 19, 0, 10, tzinfo=ET)
    res_open = get_worldwide_crypto_session_status(dt_open)
    assert any(a["id"] == "ASIA_TOKYO_OPEN" and a["phase"] == "MARKET_OPEN_BELL" for a in res_open["active_alerts"])


def test_europe_london_monday_open_alerts():
    """Monday 2:45 AM ET (T-15m) and 3:00 AM ET (Open Bell) trigger London/Europe Institutional Open."""
    dt_warn = datetime(2026, 10, 26, 2, 45, 0, tzinfo=ET)
    res_warn = get_worldwide_crypto_session_status(dt_warn)
    assert any(a["id"] == "EUROPE_LONDON_OPEN" and a["phase"] == "T_MINUS_15M" for a in res_warn["active_alerts"])

    dt_open = datetime(2026, 10, 26, 3, 0, 5, tzinfo=ET)
    res_open = get_worldwide_crypto_session_status(dt_open)
    assert any(a["id"] == "EUROPE_LONDON_OPEN" and a["phase"] == "MARKET_OPEN_BELL" for a in res_open["active_alerts"])


def test_us_etf_wall_street_monday_open_alerts():
    """Monday 9:15 AM ET (T-15m) and 9:30 AM ET (Open Bell) trigger US Spot Crypto ETFs & Wall Street Open."""
    dt_warn = datetime(2026, 10, 26, 9, 15, 0, tzinfo=ET)
    res_warn = get_worldwide_crypto_session_status(dt_warn)
    assert any(a["id"] == "US_ETF_WALL_STREET_OPEN" and a["phase"] == "T_MINUS_15M" for a in res_warn["active_alerts"])

    dt_open = datetime(2026, 10, 26, 9, 30, 0, tzinfo=ET)
    res_open = get_worldwide_crypto_session_status(dt_open)
    assert any(a["id"] == "US_ETF_WALL_STREET_OPEN" and a["phase"] == "MARKET_OPEN_BELL" for a in res_open["active_alerts"])


def test_saturday_mid_weekend_no_false_alerts():
    """Saturday afternoon is in weekend break with no false open alerts and CME Sunday 6 PM ET as next_session."""
    dt_sat = datetime(2026, 10, 24, 14, 0, 0, tzinfo=ET)  # Saturday 2:00 PM ET
    res = get_worldwide_crypto_session_status(dt_sat)
    assert res["is_weekend_break"] is True
    assert res["active_alerts"] == []
    assert res["next_session"] is not None
    assert res["next_session"]["id"] == "CME_FUTURES_WEEK_OPEN"
