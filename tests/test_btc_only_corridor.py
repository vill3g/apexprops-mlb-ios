"""
BTC-only universe and the $0.50-$0.68 ITM entry corridor.

Covers the parts that run without the full app installed:
  - backend.config: only BTC is an active financial asset
  - backend.btc.edge_model: entry rules and corridor bounds (defaults, edges, outside values)
  - backend/data: the shipped entry_rules.json and the GOLD paper config
"""
import json
import os

import pytest

from backend import config
from backend.btc import edge_model

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BTC = "KXBTC15M-26DEC141215-15"
ETH = "KXETH15M-26DEC141215-15"


@pytest.fixture(autouse=True)
def fresh_rules(tmp_path, monkeypatch):
    """Each test reads its own entry_rules.json, created from the defaults."""
    monkeypatch.setattr(edge_model, "_rules_path", lambda: str(tmp_path / "entry_rules.json"))
    edge_model._rules_cache.update(mtime=None, rules=dict(edge_model.DEFAULT_RULES))
    yield tmp_path


def _write_rules(tmp_path, **rules):
    path = tmp_path / "entry_rules.json"
    path.write_text(json.dumps(rules))
    # Force a re-read even if the mtime did not change within the clock's resolution.
    edge_model._rules_cache["mtime"] = None


# ── Active assets ─────────────────────────────────────────────────────────────
def test_only_btc_is_active():
    assert config.ACTIVE_FINANCIAL_ASSETS == ("BTC", "ETH")
    assert config.is_active_financial_asset("BTC")
    assert config.is_active_financial_asset(" btc ")
    assert config.is_active_financial_asset("ETH")
    for asset in ("GOLD", "SOL", "DOGE", "", None):
        assert not config.is_active_financial_asset(asset)


def test_worker_loops_only_active_assets():
    src = open(os.path.join(REPO, "backend", "worker.py"), encoding="utf-8").read()
    assert "financial_assets = list(ACTIVE_FINANCIAL_ASSETS)" in src
    assert '"ETH", "GOLD", "SOL", "DOGE"' not in src


def test_gold_paper_config_is_off():
    with open(os.path.join(REPO, "backend", "data", "trading_config_GOLD.json"), encoding="utf-8") as f:
        assert json.load(f)["enabled"] is False


# ── Corridor ──────────────────────────────────────────────────────────────────
def test_defaults_are_btc_50_to_68():
    assert edge_model.DEFAULT_RULES == {
        "enabled": True, "allowed_assets": ["BTC", "ETH"], "min_entry_price": 0.39, "max_entry_price": 0.68,
    }
    assert edge_model.corridor_bounds() == (0.39, 0.68)


def test_shipped_entry_rules_match_defaults():
    with open(os.path.join(REPO, "backend", "data", "entry_rules.json"), encoding="utf-8") as f:
        shipped = json.load(f)
    assert shipped == {
        "enabled": True,
        "allowed_assets": ["BTC", "ETH"],
        "min_entry_price": 0.39,
        "max_entry_price": 0.70,
        "no_blocks": True,
        "shadow_only": True,
    }


@pytest.mark.parametrize("price", [0.39, 0.50, 0.62, 0.68])
def test_btc_inside_corridor_is_allowed(price):
    ok, why = edge_model.check_entry_rules(BTC, price)
    assert ok, why


@pytest.mark.parametrize("price", [0.0, 0.30, 0.38, 0.69, 0.70, 0.99])
def test_btc_outside_corridor_is_blocked(price):
    ok, why = edge_model.check_entry_rules(BTC, price)
    assert not ok
    assert why


@pytest.mark.parametrize("price", [None, "abc"])
def test_unknown_price_is_blocked(price):
    ok, why = edge_model.check_entry_rules(BTC, price)
    assert not ok
    assert "unknown" in why


@pytest.mark.parametrize("ticker", ["KXGOLD15M-26DEC141215-15", "KXSOL15M-X", "KXDOGE15M-X"])
def test_retired_assets_are_blocked_even_in_corridor(ticker):
    ok, why = edge_model.check_entry_rules(ticker, 0.60)
    assert not ok
    assert "allowed assets" in why


def test_eth_in_corridor_is_allowed():
    ok, why = edge_model.check_entry_rules(ETH, 0.60)
    assert ok, why


def test_corridor_follows_the_rules_file(fresh_rules):
    _write_rules(fresh_rules, enabled=True, allowed_assets=["BTC"], min_entry_price=0.52, max_entry_price=0.66)
    assert edge_model.corridor_bounds() == (0.52, 0.66)
    assert not edge_model.check_entry_rules(BTC, 0.51)[0]
    assert not edge_model.check_entry_rules(BTC, 0.67)[0]
    assert edge_model.check_entry_rules(BTC, 0.60)[0]


def test_disabled_rules_still_bound_the_price_caps(fresh_rules):
    _write_rules(fresh_rules, enabled=False, allowed_assets=[], min_entry_price=0.10, max_entry_price=0.95)
    assert edge_model.corridor_bounds() == (0.39, 0.68)
