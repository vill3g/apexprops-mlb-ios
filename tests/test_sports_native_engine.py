"""
Unit & Integration Tests for NativeSportsClient (NBA simulator, explainer, capper)
and staged SPORTS_BRIDGE_MODE ('http', 'shadow', 'native') in SportsPredictionClient.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from backend.sports_bridge.prediction_client import (
    SportsPredictionClient,
    get_sports_bridge_mode,
)
from backend.sports_engine.native_client import NativeSportsClient
from backend.sports_engine.simulators.nba_simulator import (
    NBASimulator,
    calculate_nba_spread_cover,
    simulate_nba_matchup,
)


def test_nba_simulator_basic_and_key_numbers():
    sim = simulate_nba_matchup(
        home_team="Los Angeles Lakers",
        away_team="Boston Celtics",
        ticker="KXNBAGAME-26DEC17BOSLAL-BOS",
        title="Boston Celtics vs Los Angeles Lakers",
        sport="NBA",
        seed=42,
        use_vegas_consensus=False,
    )
    assert 0.0 < sim["home_win_prob"] < 100.0
    assert 0.0 < sim["away_win_prob"] < 100.0
    assert abs((sim["home_win_prob"] + sim["away_win_prob"]) - 100.0) <= 0.2
    assert sim["home_win_prob"] != 50.0
    assert sim["projected_total"] > 180.0
    assert "net_rating_differential" in sim["factor_impacts"]

    spread = calculate_nba_spread_cover(projected_margin=4.5, spread_line=-5.0, sigma=12.0)
    total_mass = spread["cover_prob"] + spread["push_prob"] + spread["loss_prob"]
    assert abs(total_mass - 100.0) <= 0.3
    assert spread["push_prob"] > 0.0


def test_nba_simulator_vegas_devig_blend():
    fake_vegas = {
        "matched": True,
        "home_prob_pct": 40.0,
        "away_prob_pct": 60.0,
        "spread_home": 3.5,
        "over_under": 224.5,
        "details": "BOS -3.5",
    }
    with patch(
        "backend.sports_engine.simulators.nba_simulator._fetch_vegas_consensus",
        return_value=fake_vegas,
    ):
        sim = simulate_nba_matchup(
            home_team="Los Angeles Lakers",
            away_team="Boston Celtics",
            seed=42,
            use_vegas_consensus=True,
        )
    assert sim["vegas_matched"] is True
    assert sim["spread_line"] == 3.5
    assert sim["total_line"] == 224.5
    assert sim["away_win_prob"] > sim["home_win_prob"]


def test_native_client_predict_for_event_nba():
    client = NativeSportsClient()
    pred = client.predict_for_event(
        "KXNBAGAME-26DEC17BOSLAL-BOS",
        title="Boston Celtics vs Los Angeles Lakers",
        sport="NBA",
        market_price=0.58,
    )
    assert pred is not None
    assert pred["sport"] == "NBA"
    assert pred["market_type"] == "MONEYLINE"
    assert pred["predicted_team"] in ("Boston Celtics", "Los Angeles Lakers")
    assert pred["confidence_pct"] != 50.0
    assert 0.0 < pred["confidence_pct"] < 100.0
    assert isinstance(pred["edge_pct"], float)

    md = pred["metadata"]
    assert md["capper"] is not None
    assert md["capper_grade"]
    assert md["explain"]["success"] is True
    assert len(md["explain"]["primary_factors"]) >= 2
    assert "Possession" in md["explain"]["primary_factors"][0]["name"]
    assert md["narrative"]


def test_native_client_nba_spread_total_ncaab_wnba_and_edge_cases():
    client = NativeSportsClient()

    assert client.predict_for_event("") is None

    sp_pred = client.predict_for_event(
        "KXNBASPREAD-26DEC17BOSLAL",
        title="Boston Celtics at Los Angeles Lakers Spread",
        sport="NBA",
        market_price=0.52,
    )
    assert sp_pred is not None
    assert sp_pred["market_type"] == "SPREAD"

    tot_pred = client.predict_for_event(
        "KXNBATOTAL-26DEC17BOSLAL",
        title="Boston Celtics at Los Angeles Lakers Total",
        sport="NBA",
        market_price=0.50,
    )
    assert tot_pred is not None
    assert tot_pred["market_type"] == "TOTAL"
    assert tot_pred["predicted_team"].startswith(("Over ", "Under "))

    ncaab_pred = client.predict_for_event(
        "KXNCAABGAME-26DEC17DUKEUNC",
        title="Duke Blue Devils at North Carolina Tar Heels",
    )
    assert ncaab_pred is not None
    assert ncaab_pred["sport"] == "NCAAB"

    wnba_pred = client.predict_for_event(
        "KXWNBAGAME-26JUL10NYLLVA",
        title="New York Liberty at Las Vegas Aces",
    )
    assert wnba_pred is not None
    assert wnba_pred["sport"] == "WNBA"


def test_native_client_games_top_picks_simulate_explain():
    client = NativeSportsClient()
    games = client.fetch_all_games()
    assert isinstance(games, list)
    assert len(games) > 0
    assert "ml_prediction" in games[0]

    top = client.fetch_top_picks(limit=3)
    assert 1 <= len(top) <= 3

    sim = client.simulate("NBA", "Boston Celtics", "Los Angeles Lakers", seed=7, use_vegas_consensus=False)
    assert sim["home_win_prob"] != 50.0

    exp = client.explain("NBA", "Boston Celtics vs Los Angeles Lakers", "Boston Celtics", win_prob=62.5, edge_pct=4.5)
    assert exp["success"] is True
    assert exp["sport"] == "NBA"


def test_sports_bridge_mode_native_no_http(monkeypatch):
    monkeypatch.setenv("SPORTS_BRIDGE_MODE", "native")
    assert get_sports_bridge_mode() == "native"

    client = SportsPredictionClient()
    with patch.object(client, "client") as mock_http:
        mock_http.get.side_effect = AssertionError("HTTP port 8057 must not be called in native mode!")

        pred = client.predict_for_event(
            "KXNBAGAME-26DEC17BOSLAL-BOS",
            title="Boston Celtics vs Los Angeles Lakers",
            sport="NBA",
        )
        assert pred is not None
        assert pred["sport"] == "NBA"
        assert pred["confidence_pct"] != 50.0
        assert pred["metadata"]["explain"]["success"] is True

        picks = client.fetch_latest_picks()
        assert len(picks) > 0

        games = client.fetch_all_games()
        assert len(games) > 0

        top = client.fetch_top_picks(limit=2)
        assert len(top) > 0

        mock_http.get.assert_not_called()


def test_sports_bridge_mode_http_default_and_invalid_fallback(monkeypatch):
    monkeypatch.delenv("SPORTS_BRIDGE_MODE", raising=False)
    assert get_sports_bridge_mode() == "http"

    monkeypatch.setenv("SPORTS_BRIDGE_MODE", "invalid_mode")
    assert get_sports_bridge_mode() == "http"

    monkeypatch.setenv("SPORTS_BRIDGE_MODE", "http")
    client = SportsPredictionClient()
    fake_pick = {
        "sport": "NBA",
        "league": "NBA",
        "market_type": "MONEYLINE",
        "predicted_team": "Boston Celtics",
        "opponent": "Boston Celtics vs Los Angeles Lakers",
        "confidence_pct": 64.0,
        "edge_pct": 6.0,
        "metadata": {"game_id": "http-8057-test", "matchup": "Boston Celtics vs Los Angeles Lakers"},
    }
    with patch("backend.sports_bridge.apex_bridge.get_sports_predictions", return_value=[fake_pick]) as mock_apx:
        picks = client.fetch_latest_picks(force_refresh=True)
        assert len(picks) == 1
        assert picks[0]["metadata"]["game_id"] == "http-8057-test"
        mock_apx.assert_called()


def test_sports_bridge_mode_shadow_non_blocking(monkeypatch):
    monkeypatch.setenv("SPORTS_BRIDGE_MODE", "shadow")
    assert get_sports_bridge_mode() == "shadow"

    client = SportsPredictionClient()
    fake_pick = {
        "sport": "NBA",
        "league": "NBA",
        "market_type": "MONEYLINE",
        "predicted_team": "Boston Celtics",
        "opponent": "Boston Celtics vs Los Angeles Lakers",
        "confidence_pct": 64.0,
        "edge_pct": 6.0,
        "metadata": {"game_id": "shadow-http-test", "matchup": "Boston Celtics vs Los Angeles Lakers"},
    }
    with patch("backend.sports_bridge.apex_bridge.get_sports_predictions", return_value=[fake_pick]):
        picks = client.fetch_latest_picks(force_refresh=True)
        assert len(picks) == 1
        assert picks[0]["metadata"]["game_id"] == "shadow-http-test"


def test_nba_aliases_and_explainer_none_pace():
    client = NativeSportsClient()
    # Ticker-only 3-letter codes: BOS (+11.3 net) at WAS (-10.3 net) -> BOS must be favored
    with patch("backend.sports_engine.simulators.nba_simulator._fetch_vegas_consensus", return_value=None):
        p_code = client.predict_for_event("KXNBAGAME-26DEC17BOSWAS-WAS", title="", sport="NBA", market_price=0.50)
        assert p_code is not None
        assert p_code["predicted_team"] == "BOS"
        assert p_code["confidence_pct"] > 65.0

        # City-only Kalshi title: Boston at Washington Winner? -> Boston must be favored
        p_city = client.predict_for_event(
            "KXNBAGAME-26DEC17BOSWAS-WAS",
            title="Boston at Washington Winner?",
            sport="NBA",
            market_price=0.50,
        )
        assert p_city is not None
        assert p_city["predicted_team"] == "Boston"
        assert p_city["confidence_pct"] > 65.0

    # Explainer must handle projected_pace=None gracefully
    exp = client.explain(
        "NBA",
        "Boston Celtics vs Los Angeles Lakers",
        "Boston Celtics",
        sim_data={"factor_impacts": {"net_rating_differential": 5.0, "projected_pace": None}},
    )
    assert exp["success"] is True


def test_stage2_spread_total_and_vegas_anchor_blend():
    client = NativeSportsClient()
    fake_vegas = {
        "matched": True,
        "fair_prob": 0.72,
        "edge_cents": 12.0,
        "vetoed": False,
        "reason": None,
        "vegas_summary": "ESPN Vegas 72.0%",
    }
    with patch("backend.sports_engine.simulators.nba_simulator._fetch_vegas_consensus", return_value=None), \
         patch("backend.sports_engine.espn_sharp_anchor.evaluate_espn_sharp_fair_value", return_value=fake_vegas):
        pred = client.predict_for_event(
            "KXNBASPREAD-26DEC17BOSLAL-BOS5",
            title="Boston Celtics at Los Angeles Lakers Spread",
            sport="NBA",
            market_price=0.60,
        )
        assert pred is not None
        assert pred["market_type"] == "SPREAD"
        assert pred["confidence_pct"] >= 60.0
        assert pred["edge_pct"] == round(pred["confidence_pct"] - 60.0, 1)
