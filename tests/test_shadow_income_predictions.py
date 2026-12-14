"""Unit tests verifying Shadow Income aligns strictly with ShadowAi Sports (8057)."""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from backend.sports_engine.shadow_income_predictions import (
    build_bridge_ticker_index,
    build_slate_index,
    is_raw_event_aligned_with_shadow_ai,
    match_kalshi_market_to_shadow_ai,
)


def _sample_slate_index():
    nba_games = [
        {
            "home_team": {"name": "Indiana Pacers", "abbr": "IND"},
            "away_team": {"name": "Washington Wizards", "abbr": "WSH"},
            "home_win_prob": 62.7,
            "away_win_prob": 37.3,
            "ml_pick": {"team": "Indiana Pacers", "prob": 62.7},
            "spread_pick": {"pick": "Indiana Pacers -3.5", "line": -3.5, "prob": 68.6},
            "totals_pick": {"pick": "Over 227.5", "line": 227.5, "prob": 51.5},
            "kalshi_event_tickers": [
                "KXNBAGAME-26NOV11WASIND",
                "KXNBASPREAD-26NOV11WASIND",
                "KXNBATOTAL-26NOV11WASIND",
            ],
            "start_time_utc": "2026-11-12T00:00:00Z",
            "status": "Upcoming",
        },
        {
            "home_team": {"name": "Toronto Raptors", "abbr": "TOR"},
            "away_team": {"name": "Boston Celtics", "abbr": "BOS"},
            "ml_pick": {"team": "Boston Celtics", "prob": 74.8},
            "spread_pick": {"pick": "Boston Celtics -5.5", "line": 5.5, "prob": 81.7},
            "totals_pick": {"pick": "Under 221.5", "line": 221.5, "prob": 78.5},
            "kalshi_event_tickers": [
                "KXNBAGAME-26NOV11BOSTOR",
                "KXNBASPREAD-26NOV11BOSTOR",
                "KXNBATOTAL-26NOV11BOSTOR",
            ],
            "start_time_utc": "2026-11-12T00:30:00Z",
            "status": "Upcoming",
        },
        {
            "home_team": {"name": "Portland Trail Blazers", "abbr": "POR"},
            "away_team": {"name": "Oklahoma City Thunder", "abbr": "OKC"},
            "ml_pick": {"team": "Portland Trail Blazers", "prob": 52.1},
            "spread_pick": {"pick": "Oklahoma City Thunder +2.5", "line": -2.5, "prob": 64.6},
            "totals_pick": {"pick": "Under 224.5", "line": 224.5, "prob": 79.2},
            "kalshi_event_tickers": [
                "KXNBAGAME-26NOV11OKCPOR",
                "KXNBASPREAD-26NOV11OKCPOR",
                "KXNBATOTAL-26NOV11OKCPOR",
            ],
            "start_time_utc": "2026-11-12T03:00:00Z",
            "status": "Upcoming",
        },
    ]
    nhl_games = [
        {
            "home_team": {"name": "Calgary Flames", "abbr": "CGY"},
            "away_team": {"name": "New York Rangers", "abbr": "NYR"},
            "ml_pick": {"team": "New York Rangers", "prob": 56.5},
            "totals_pick": {"pick": "Over 5.5", "line": 5.5, "prob": 62.6},
            "kalshi_event_tickers": [
                "KXNHLGAME-26NOV11NYRCGY",
                "KXNHLTOTAL-26NOV11NYRCGY",
                "KXNHLTEAMTOTAL-26NOV11NYRCGY",
                "KXNHL2PTOTAL-26NOV11NYRCGY",
            ],
            "start_time_utc": "2026-11-12T00:30:00Z",
            "status": "Upcoming",
        }
    ]
    return build_slate_index([("NBA", nba_games), ("NHL", nhl_games)])


def test_washington_ml_rejected_and_indiana_ml_matched():
    slate_idx = _sample_slate_index()
    bridge_idx = {}

    # Bug regression: -WAS has no_ask=0.59 which previously injected pick_name="Washington", side="NO"
    was_row = (
        "KXNBAGAME-26NOV11WASIND-WAS",
        "KXNBAGAME",
        "KXNBAGAME-26NOV11WASIND",
        "Washington wins",
        "Washington",
        "Washington",
        0.42,
        0.59,
        "2026-11-12T03:00:00Z",
        5000.0,
    )
    assert match_kalshi_market_to_shadow_ai(was_row, slate_idx, bridge_idx) is None

    # Predicted winner Indiana Pacers (YES @ 0.58) aligns and carries exact 8057 prob (62.7%)
    ind_row = (
        "KXNBAGAME-26NOV11WASIND-IND",
        "KXNBAGAME",
        "KXNBAGAME-26NOV11WASIND",
        "Indiana wins",
        "Indiana",
        "Indiana",
        0.58,
        0.43,
        "2026-11-12T03:00:00Z",
        5000.0,
    )
    cand = match_kalshi_market_to_shadow_ai(ind_row, slate_idx, bridge_idx)
    assert cand is not None
    assert cand["team"] == "Indiana Pacers"
    assert cand["side"] == "YES"
    assert cand["price"] == 0.58
    assert cand["confidence"] == 62.7
    assert cand["historical_hit_rate"] == 62.7


def test_unpredicted_markets_never_fabricate_confidence():
    slate_idx = _sample_slate_index()
    bridge_idx = {}

    unknown_row = (
        "KXNBAGAME-26NOV11ATLMIA-ATL",
        "KXNBAGAME",
        "KXNBAGAME-26NOV11ATLMIA",
        "Atlanta wins",
        "Atlanta",
        "Atlanta",
        0.59,
        0.42,
        "2026-11-12T03:00:00Z",
        1000.0,
    )
    assert match_kalshi_market_to_shadow_ai(unknown_row, slate_idx, bridge_idx) is None


def test_spread_alignment_favorite_and_underdog():
    slate_idx = _sample_slate_index()
    bridge_idx = {}

    # 8057 predicts Boston Celtics -5.5 (81.7%).
    # Boston -3.5 YES (easier) aligns; Boston -7.5 NO (against Boston!) must be rejected.
    bos4_row = (
        "KXNBASPREAD-26NOV11BOSTOR-BOS4",
        "KXNBASPREAD",
        "KXNBASPREAD-26NOV11BOSTOR",
        "Boston wins by over 3.5 points",
        "Boston wins by over 3.5 points",
        "Boston wins by over 3.5 points",
        0.57,
        0.44,
        "2026-11-12T03:30:00Z",
        2000.0,
    )
    cand = match_kalshi_market_to_shadow_ai(bos4_row, slate_idx, bridge_idx)
    assert cand is not None
    assert cand["team"] == "Boston Celtics -3.5"
    assert cand["side"] == "YES"
    assert cand["confidence"] == 81.7

    bos8_row = (
        "KXNBASPREAD-26NOV11BOSTOR-BOS8",
        "KXNBASPREAD",
        "KXNBASPREAD-26NOV11BOSTOR",
        "Boston wins by over 7.5 points",
        "Boston wins by over 7.5 points",
        "Boston wins by over 7.5 points",
        0.41,
        0.60,
        "2026-11-12T03:30:00Z",
        2000.0,
    )
    assert match_kalshi_market_to_shadow_ai(bos8_row, slate_idx, bridge_idx) is None

    # 8057 predicts Oklahoma City Thunder +2.5 (64.6%) -> NO on Portland wins by over 2.5
    okc_row = (
        "KXNBASPREAD-26NOV11OKCPOR-POR3",
        "KXNBASPREAD",
        "KXNBASPREAD-26NOV11OKCPOR",
        "Portland wins by over 2.5 points",
        "Portland wins by over 2.5 points",
        "Portland wins by over 2.5 points",
        0.49,
        0.52,
        "2026-11-12T06:00:00Z",
        2000.0,
    )
    okc_cand = match_kalshi_market_to_shadow_ai(okc_row, slate_idx, bridge_idx)
    assert okc_cand is not None
    assert okc_cand["team"] == "Oklahoma City Thunder +2.5"
    assert okc_cand["side"] == "NO"
    assert okc_cand["price"] == 0.52
    assert okc_cand["confidence"] == 64.6


def test_totals_and_derivative_series_guard():
    slate_idx = _sample_slate_index()
    bridge_idx = {}

    # 8057 predicts Under 221.5 (78.5%) -> NO on Over 225.5 points labels cleanly as "Under 225.5 points"
    tot_under_row = (
        "KXNBATOTAL-26NOV11BOSTOR-226",
        "KXNBATOTAL",
        "KXNBATOTAL-26NOV11BOSTOR",
        "Full Game: Over 225.5 points scored",
        "Over 225.5 points",
        "Over 225.5 points",
        0.41,
        0.60,
        "2026-11-12T03:30:00Z",
        2000.0,
    )
    cand = match_kalshi_market_to_shadow_ai(tot_under_row, slate_idx, bridge_idx)
    assert cand is not None
    assert cand["team"] == "Under 225.5 points"
    assert cand["side"] == "NO"
    assert cand["confidence"] == 78.5

    # Derivative NHL team total & 2P total must NOT borrow full-game totals_pick
    nhl_team_total = (
        "KXNHLTEAMTOTAL-26NOV11NYRCGY-NYR3",
        "KXNHLTEAMTOTAL",
        "KXNHLTEAMTOTAL-26NOV11NYRCGY",
        "New York R over 2.5 goals",
        "New York R over 2.5",
        "New York R over 2.5",
        0.64,
        0.37,
        "2026-11-12T03:30:00Z",
        1000.0,
    )
    assert match_kalshi_market_to_shadow_ai(nhl_team_total, slate_idx, bridge_idx) is None


def test_bot_bridge_props_and_veto_filtering():
    slate_idx = {"by_event_ticker": {}, "by_sport": {}}
    bridge_idx = build_bridge_ticker_index([
        {
            "sport": "NBA",
            "market_type": "Player PTS",
            "predicted_team": "Anthony Davis 20+ PTS",
            "ticker": "KXNBAPTS-26NOV11WASIND-WASADAVIS23-20",
            "confidence_pct": 80.9,
            "vetoed": False,
            "metadata": {"matchup": "Anthony Davis: 20+ points"},
        },
        {
            "sport": "NBA",
            "market_type": "Player PTS",
            "predicted_team": "Vetoed Player 25+ PTS",
            "ticker": "KXNBAPTS-26NOV11WASIND-VETO-25",
            "confidence_pct": 85.0,
            "vetoed": True,
            "metadata": {"matchup": "Vetoed Player: 25+ points"},
        },
    ])

    ok_row = (
        "KXNBAPTS-26NOV11WASIND-WASADAVIS23-20",
        "KXNBAPTS",
        "KXNBAPTS-26NOV11WASIND",
        "Anthony Davis: 20+ points",
        "Anthony Davis: 20+",
        "Anthony Davis: 20+",
        0.65,
        0.36,
        "2026-11-12T03:00:00Z",
        1000.0,
    )
    cand = match_kalshi_market_to_shadow_ai(ok_row, slate_idx, bridge_idx)
    assert cand is not None
    assert cand["confidence"] == 80.9
    assert cand["price"] == 0.65

    veto_row = (
        "KXNBAPTS-26NOV11WASIND-VETO-25",
        "KXNBAPTS",
        "KXNBAPTS-26NOV11WASIND",
        "Vetoed Player: 25+ points",
        "Vetoed Player: 25+",
        "Vetoed Player: 25+",
        0.60,
        0.41,
        "2026-11-12T03:00:00Z",
        1000.0,
    )
    assert match_kalshi_market_to_shadow_ai(veto_row, slate_idx, bridge_idx) is None


def test_raw_event_guard_blocks_market_consensus_and_wrong_ml_team():
    slate_idx = _sample_slate_index()

    assert not is_raw_event_aligned_with_shadow_ai(
        {
            "event_ticker": "KXNBAGAME-26NOV11WASIND",
            "ai_source": "Market Consensus",
            "has_ai_prediction": True,
            "ai_pick": "Washington",
            "prop_type": "Moneyline",
        },
        slate_index=slate_idx,
    )
    assert not is_raw_event_aligned_with_shadow_ai(
        {
            "event_ticker": "KXNBAGAME-26NOV11WASIND",
            "ai_source": "Sports AI",
            "has_ai_prediction": True,
            "ai_pick": "Washington",
            "prop_type": "Moneyline",
        },
        slate_index=slate_idx,
    )
    assert is_raw_event_aligned_with_shadow_ai(
        {
            "event_ticker": "KXNBAGAME-26NOV11WASIND",
            "ai_source": "Sports AI",
            "has_ai_prediction": True,
            "ai_pick": "Indiana Pacers",
            "prop_type": "Moneyline",
        },
        slate_index=slate_idx,
    )
