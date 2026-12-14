"""Tests verifying EIT unblocking and quantitative resolution for ETH & SOL."""

import pytest
from backend.btc.shadow_ai_engine import resolve_shadow_ai_eit


def test_resolve_shadow_ai_eit_eth_unblocked_yes():
    # Spot is above strike with fair ask
    res = resolve_shadow_ai_eit(
        asset="ETH",
        spot=1705.0,
        strike=1700.0,  # +0.294% delta
        sec_elapsed=120.0,
        yes_ask=0.55,
        no_ask=0.47,
        btc_context={"direction": "YES", "roc_30m": 0.10},
    )
    assert res["decision"] == "APPROVE"
    assert res["direction"] == "YES"
    assert res["confidence"] >= 72.0
    assert "ETH" in res["reason"] or "ETH" in res["catalysts"][0]


def test_resolve_shadow_ai_eit_sol_unblocked_no():
    # Spot is below strike with fair ask
    res = resolve_shadow_ai_eit(
        asset="SOL",
        spot=70.50,
        strike=71.00,  # -0.704% delta
        sec_elapsed=120.0,
        yes_ask=0.45,
        no_ask=0.56,
        btc_context={"direction": "NO", "roc_30m": -0.10},
    )
    assert res["decision"] == "APPROVE"
    assert res["direction"] == "NO"
    assert res["confidence"] >= 72.0
    assert "SOL" in res["reason"] or "SOL" in res["catalysts"][0]


def test_resolve_shadow_ai_eit_beta_synchronization_harmonizes():
    # ETH delta is slightly positive (+0.04%), but BTC is firmly in NO.
    # Beta synchronization harmonizes ETH to NO to prevent counter-macro drag.
    res = resolve_shadow_ai_eit(
        asset="ETH",
        spot=1700.68,
        strike=1700.0,  # +0.04% delta
        sec_elapsed=120.0,
        yes_ask=0.51,
        no_ask=0.51,
        btc_context={"direction": "NO", "roc_30m": -0.15},
    )
    assert res["decision"] == "APPROVE"
    assert res["direction"] == "NO"
    assert "Beta Alignment" in res["reason"] or "Synchronized to BTC" in res["reason"]


def test_resolve_shadow_ai_eit_allows_explicit_stand_down_flag():
    # Explicitly setting allow_alt_eit=False locks ETH back down
    res = resolve_shadow_ai_eit(
        asset="ETH",
        spot=1705.0,
        strike=1700.0,
        allow_alt_eit=False,
    )
    assert res["decision"] == "PASS"
    assert res["direction"] == "PASS"
    assert "locked to Gemini 15m Gate" in res["reason"]
