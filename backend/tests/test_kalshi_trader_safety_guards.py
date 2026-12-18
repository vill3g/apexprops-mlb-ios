"""
Regression tests for the live-order safety chokepoint in
backend/btc/kalshi_trader.py (audit 2026-12-18).

Every automated 15-minute crypto entry -- master bot, SaaS copy trades, one-shot,
RL scalper, Gemini every-interval, EIT sniper, re-entries, scalp engine -- passes
through KalshiTrader._place_order_internal(). These tests pin down two guards there
that must never be weakened by a future edit:

1. The entry-corridor guard is fail-closed: if it raises for any reason, the order
   is blocked, never silently allowed through.
2. The WRONG-MARKET guard: an order is only ever placed on the ticker Kalshi itself
   verified as the active market, never on whatever ticker the caller passed.
"""
import sys
import time
import types

import pytest


def _install_edge_model_stub(monkeypatch, *, raises=False, allowed=True, reason="",
                              corridor=(0.45, 0.68)):
    """Registers a fake backend.btc.edge_model so kalshi_trader.py's inline
    `from backend.btc.edge_model import check_entry_rules, corridor_bounds` picks it up,
    without needing the real module or a real entry_rules.json on disk."""
    backend_pkg = sys.modules.get("backend") or types.ModuleType("backend")
    backend_pkg.__path__ = getattr(backend_pkg, "__path__", [])
    btc_pkg = sys.modules.get("backend.btc") or types.ModuleType("backend.btc")
    btc_pkg.__path__ = getattr(btc_pkg, "__path__", [])
    edge_model_stub = types.ModuleType("backend.btc.edge_model")

    def check_entry_rules(ticker, price):
        if raises:
            raise RuntimeError("simulated edge_model failure")
        return allowed, reason

    def corridor_bounds():
        if raises:
            raise RuntimeError("simulated edge_model failure")
        return corridor

    edge_model_stub.check_entry_rules = check_entry_rules
    edge_model_stub.corridor_bounds = corridor_bounds

    monkeypatch.setitem(sys.modules, "backend", backend_pkg)
    monkeypatch.setitem(sys.modules, "backend.btc", btc_pkg)
    monkeypatch.setitem(sys.modules, "backend.btc.edge_model", edge_model_stub)


def _make_trader(kalshi_trader_module):
    # key_id set (non-None) so this is not treated as the unauthenticated global
    # singleton, which only matters for the dry_run=False safeguard check.
    return kalshi_trader_module.KalshiTrader(key_id="test-key", private_key_pem=None)


# ── 1. Corridor guard must fail closed ──────────────────────────────────────────────

def test_corridor_guard_exception_blocks_the_order(kalshi_trader_module, monkeypatch):
    """If check_entry_rules/corridor_bounds raises for any reason, the order must be
    blocked -- not placed on the assumption that "no answer" means "no objection"."""
    _install_edge_model_stub(monkeypatch, raises=True)
    trader = _make_trader(kalshi_trader_module)

    result = trader.place_order(
        ticker="KXBTC15M-26DEC181015-15",
        side="yes",
        count=1,
        limit_price_dollars=0.55,
        dry_run=True,
        is_manual=False,
    )

    assert result["success"] is False
    assert result.get("status") == "blocked"
    assert "CORRIDOR GUARD FAILED" in result["error"]


def test_corridor_guard_rejection_blocks_the_order(kalshi_trader_module, monkeypatch):
    """Sanity check: when the guard runs cleanly and says "not allowed", the order is
    still blocked (this was already true; guards the fail-closed patch didn't break it)."""
    _install_edge_model_stub(monkeypatch, allowed=False, reason="ETH is not in the allowed assets (BTC)")
    trader = _make_trader(kalshi_trader_module)

    result = trader.place_order(
        ticker="KXETH15M-26DEC181015-15",
        side="yes",
        count=1,
        limit_price_dollars=0.55,
        dry_run=True,
        is_manual=False,
    )

    assert result["success"] is False
    assert "ENTRY CORRIDOR BLOCK" in result["error"]


def test_corridor_guard_allows_a_clean_order_through_to_simulation(kalshi_trader_module, monkeypatch):
    """Confirms the fail-closed change didn't also become fail-closed when nothing is
    wrong: a clean, allowed, in-corridor order still simulates a fill."""
    _install_edge_model_stub(monkeypatch, allowed=True, corridor=(0.45, 0.68))
    # Paper fills are deliberately random (a per-minute simulated no-fill) and read Kalshi's
    # live order book over the network. Pin both so this test checks only the guard logic.
    monkeypatch.setattr(kalshi_trader_module, "_simulated_book_depth", lambda *a, **k: 5)
    monkeypatch.setattr(kalshi_trader_module, "paper_buy_from_book", lambda *a, **k: None)
    trader = _make_trader(kalshi_trader_module)

    result = trader.place_order(
        ticker="KXBTC15M-26DEC181015-15",
        side="yes",
        count=1,
        limit_price_dollars=0.55,
        dry_run=True,
        is_manual=False,
    )

    assert result["success"] is True
    assert result["mode"] == "PAPER"


# ── 2. Wrong-market guard ────────────────────────────────────────────────────────────

def _future_close_time(seconds_from_now: float) -> str:
    t = time.gmtime(time.time() + seconds_from_now)
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", t)


def test_wrong_market_guard_blocks_mismatched_ticker(kalshi_trader_module, monkeypatch):
    """The caller's price and forecast were evaluated against one ticker; Kalshi's own
    verified active market is a different one. The order must never be silently
    redirected onto a contract nobody evaluated."""
    trader = _make_trader(kalshi_trader_module)

    verified = {
        "ticker": "KXBTC15M-26DEC181015-15",
        "close_time": _future_close_time(400),
        "yes_ask": 0.55,
        "no_ask": 0.45,
    }
    monkeypatch.setattr(trader, "get_active_15m_market", lambda **kwargs: verified)

    result = trader.place_order(
        ticker="KXBTC15M-26DEC181000-10",  # a different (e.g. prior-interval) contract
        side="yes",
        count=1,
        limit_price_dollars=0.55,
        dry_run=False,
        is_manual=True,  # skips the corridor guard; isolates this test to the market check
    )

    assert result["success"] is False
    assert result.get("status") == "blocked"
    assert "WRONG MARKET" in result["error"] or "not the active market" in result["error"]


def test_matching_ticker_passes_the_wrong_market_guard(kalshi_trader_module, monkeypatch):
    """Control: when the caller's ticker does match Kalshi's verified active market, the
    guard must not block it (execution continues past this check, e.g. to the balance
    check, which fails in this test only because there's no live account -- confirming
    we got past the market-identity guard, not that the whole order succeeded)."""
    trader = _make_trader(kalshi_trader_module)

    verified = {
        "ticker": "KXBTC15M-26DEC181015-15",
        "close_time": _future_close_time(400),
        "yes_ask": 0.55,
        "no_ask": 0.45,
    }
    monkeypatch.setattr(trader, "get_active_15m_market", lambda **kwargs: verified)

    result = trader.place_order(
        ticker="KXBTC15M-26DEC181015-15",
        side="yes",
        count=1,
        limit_price_dollars=0.55,
        dry_run=False,
        is_manual=True,
    )

    assert "WRONG MARKET" not in (result.get("error") or "")
    assert result.get("status") != "blocked" or "WRONG MARKET" not in result.get("error", "")
