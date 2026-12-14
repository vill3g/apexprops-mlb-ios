import pytest
from backend.investments.portfolio_builder import get_portfolio_builder, PRESET_BASKETS

def test_dividend_engine_payload_and_calculations():
    builder = get_portfolio_builder()
    payload = builder.build_dashboard_payload(1, {"balance": 15000.0, "buying_power": 7500.0})
    
    assert payload.get("success") is True
    assert "summary" in payload
    assert "pie_holdings" in payload
    assert "preset_baskets" in payload
    
    summary = payload["summary"]
    
    # 1. Financial Freedom run-rates
    assert "annual_dividend_dollars" in summary
    assert "monthly_dividend_dollars" in summary
    assert "daily_dividend_dollars" in summary
    assert "hourly_dividend_dollars" in summary
    
    # 2. 12-Month distribution forecast
    forecast = summary.get("monthly_cash_flow_forecast")
    assert isinstance(forecast, list)
    assert len(forecast) == 12
    for item in forecast:
        assert "month" in item
        assert "amount" in item
        assert item["amount"] >= 0.0

    # 3. Dividend Safety & Health Scoring
    assert "safety_score" in summary
    assert 0 <= summary["safety_score"] <= 100
    assert summary["safety_tier"] in ["VERY_SAFE", "SAFE", "BORDERLINE", "SPECULATIVE"]
    assert "kings_count" in summary
    assert "aristocrats_count" in summary
    assert summary["kings_count"] >= 0
    assert summary["aristocrats_count"] >= 0
    
    # 4. Multi-Horizon DRIP Snowball
    assert "snowball_1y" in summary
    assert "snowball_5y" in summary
    assert "snowball_10y" in summary
    assert "snowball_20y" in summary
    assert "snowball_30y" in summary
    assert summary["snowball_30y"]["projected_equity"] > summary["snowball_10y"]["projected_equity"]
    
    # 5. Elite presets available
    assert "DIVIDEND_KINGS_ELITE" in PRESET_BASKETS
    assert "DIVIDEND_GROWTH_TECH" in PRESET_BASKETS
    assert "BALANCED_COMPOUNDER" in PRESET_BASKETS
