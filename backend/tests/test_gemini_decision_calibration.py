"""
Regression tests for the Gemini Decision 2 probability calibration and +EV corridor
picker in backend/btc/gemini_decision_engine.py (audit 2026-12-18).

get_decision() turns a raw model probability into a YES/NO/PASS call through three
steps that must not silently drift:
  1. a calibration shrink toward 0.5 for raw probabilities in (0.35, 0.65),
  2. picking whichever side (YES or NO) is both inside the live price corridor and
     has at least the minimum positive EV, preferring the better one when both qualify,
  3. the NO_PASS toggle: when no side clears the EV bar, commit to the model's
     favoured side instead of passing (current production default), unless NO_PASS
     is turned off, which restores PASS.

These tests stub the network call (_call) and the live price corridor
(backend.btc.no_blocks.price_limits) so the picker's own arithmetic is what's under
test, not network or file-system state.
"""
import sys
import types

import pytest


def _install_no_blocks_stub(monkeypatch, lo=0.40, hi=0.60):
    backend_pkg = sys.modules.get("backend") or types.ModuleType("backend")
    backend_pkg.__path__ = getattr(backend_pkg, "__path__", [])
    btc_pkg = sys.modules.get("backend.btc") or types.ModuleType("backend.btc")
    btc_pkg.__path__ = getattr(btc_pkg, "__path__", [])
    no_blocks_stub = types.ModuleType("backend.btc.no_blocks")
    no_blocks_stub.price_limits = lambda: (lo, hi)
    monkeypatch.setitem(sys.modules, "backend", backend_pkg)
    monkeypatch.setitem(sys.modules, "backend.btc", btc_pkg)
    monkeypatch.setitem(sys.modules, "backend.btc.no_blocks", no_blocks_stub)


@pytest.fixture
def engine(gemini_decision_engine, monkeypatch, tmp_path):
    monkeypatch.setattr(gemini_decision_engine, "LOG_PATH", tmp_path / "decision_log.jsonl")
    return gemini_decision_engine


def _decide(engine, monkeypatch, *, raw_p_yes, yes_ask, no_ask, corridor=(0.40, 0.60),
            no_pass=True, interval_id="TESTIVL"):
    _install_no_blocks_stub(monkeypatch, *corridor)
    monkeypatch.setattr(engine, "NO_PASS", no_pass)
    monkeypatch.setattr(engine, "_call", lambda *a, **k: {"p_yes": raw_p_yes, "confidence": 0.8})
    active_m = {"yes_ask": yes_ask, "no_ask": no_ask, "ticker": "KXBTC15M-TEST-15"}
    return engine.get_decision(
        asset="BTC", interval_id=interval_id, strike=100000.0, spot=100050.0,
        sec_elapsed=60.0, active_m=active_m, df_ind=None,
    )


# ── 1. Calibration shrink ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw_p_yes, expected", [
    (0.60, round(0.5 + (0.60 - 0.5) * 0.92, 4)),   # inside the shrink band
    (0.40, round(0.5 + (0.40 - 0.5) * 0.92, 4)),
])
def test_calibration_shrinks_moderate_probabilities_toward_half(engine, monkeypatch, raw_p_yes, expected):
    out = _decide(engine, monkeypatch, raw_p_yes=raw_p_yes, yes_ask=0.90, no_ask=0.10)  # both asks out of corridor -> no EV trade, isolates p_yes
    assert out["decision_p_yes"] == expected


@pytest.mark.parametrize("raw_p_yes", [0.90, 0.10, 0.65, 0.35])
def test_calibration_leaves_confident_probabilities_unchanged(engine, monkeypatch, raw_p_yes):
    """Outside the (0.35, 0.65) open interval, the raw model probability passes through
    verbatim -- the shrink is only meant to soften marginal, near-coinflip calls."""
    out = _decide(engine, monkeypatch, raw_p_yes=raw_p_yes, yes_ask=0.95, no_ask=0.05)
    assert out["decision_p_yes"] == round(raw_p_yes, 4)


# ── 2. +EV corridor picker ───────────────────────────────────────────────────────────

def test_picks_yes_when_only_yes_clears_the_ev_bar_in_corridor(engine, monkeypatch):
    # p_yes=0.70 (unshrunk, outside calibration band) vs yes_ask=0.55 in [0.40,0.60]... ask must be
    # IN corridor for the picker to consider it; use yes_ask=0.58 (in corridor), EV = 0.70-0.58=0.12 >= 0.03
    out = _decide(engine, monkeypatch, raw_p_yes=0.70, yes_ask=0.58, no_ask=0.80, corridor=(0.40, 0.60))
    assert out["direction"] == "YES"
    assert out["decision"] == "APPROVE"


def test_picks_no_when_only_no_clears_the_ev_bar_in_corridor(engine, monkeypatch):
    # p_yes=0.30 unshrunk -> p(no)=0.70; no_ask=0.55 in corridor, EV=0.70-0.55=0.15 >= 0.03
    out = _decide(engine, monkeypatch, raw_p_yes=0.30, yes_ask=0.85, no_ask=0.55, corridor=(0.40, 0.60))
    assert out["direction"] == "NO"
    assert out["decision"] == "APPROVE"


def test_prefers_the_higher_ev_side_when_both_qualify(engine, monkeypatch):
    """When both YES and NO are in the corridor and above the EV bar (can happen when
    the market itself is mispriced on both sides), the picker must take the better one,
    not whichever it checks first."""
    # p_yes=0.70 unshrunk -> p(no)=0.30. yes_ask=0.50 (EV=0.20); no_ask=0.20 is NOT in [0.40,0.60] so
    # only YES qualifies here -- construct a case where NO is deliberately the stronger pick instead:
    # p_yes=0.45 (in shrink band) -> shrunk = 0.5 + (0.45-0.5)*0.92 = 0.454; p(no)=0.546
    # yes_ask=0.41 in corridor: EV_yes = 0.454-0.41=0.044 (qualifies, >=0.03)
    # no_ask=0.42 in corridor: EV_no = 0.546-0.42=0.126 (qualifies, bigger)
    out = _decide(engine, monkeypatch, raw_p_yes=0.45, yes_ask=0.41, no_ask=0.42, corridor=(0.40, 0.60))
    assert out["direction"] == "NO", "the picker must choose the higher-EV side, not just the first that qualifies"


def test_below_minimum_ev_in_corridor_does_not_qualify(engine, monkeypatch):
    """An ask inside the price corridor with less than the minimum EV (3c) must not be
    picked via the +EV path -- the corridor alone is not sufficient, EV must clear the
    bar too. Tested with NO_PASS off so a non-qualifying side surfaces as PASS instead
    of being masked by the commit-to-favoured-side fallback."""
    # p_yes=0.52 unshrunk -> shrunk via band (0.35,0.65): 0.5+(0.52-0.5)*0.92=0.5184
    # yes_ask=0.50 in corridor: EV=0.0184 < 0.03 -> must NOT qualify as a +EV YES pick
    out = _decide(engine, monkeypatch, raw_p_yes=0.52, yes_ask=0.50, no_ask=0.90,
                  corridor=(0.40, 0.60), no_pass=False)
    assert out["direction"] == "PASS"
    assert out["decision"] == "PASS"


# ── 3. NO_PASS toggle ────────────────────────────────────────────────────────────────

def test_no_pass_on_commits_to_favoured_side_when_nothing_qualifies(engine, monkeypatch):
    """Current production default (GEMINI_DECISION_NO_PASS=1): when neither side clears
    the EV bar in the corridor, commit to the model's favoured side rather than PASS."""
    out = _decide(engine, monkeypatch, raw_p_yes=0.70, yes_ask=0.95, no_ask=0.95,
                  corridor=(0.40, 0.60), no_pass=True)
    assert out["direction"] == "YES"  # favoured side (p_yes=0.70 > 0.5)
    assert out["decision"] == "APPROVE"


def test_no_pass_off_restores_pass_when_nothing_qualifies(engine, monkeypatch):
    """With NO_PASS explicitly disabled, the original EV-only behavior must return:
    nothing qualifying means PASS, not a forced direction."""
    out = _decide(engine, monkeypatch, raw_p_yes=0.70, yes_ask=0.95, no_ask=0.95,
                  corridor=(0.40, 0.60), no_pass=False)
    assert out["direction"] == "PASS"
    assert out["decision"] == "PASS"


def test_no_ask_available_skips_pass_regardless_of_no_pass(engine, monkeypatch):
    """When Kalshi shows no real ask on either side (both <= 0), there's no price to
    evaluate EV against at all -- this must never be treated as a PASS-worthy EV miss,
    and must never raise."""
    out = _decide(engine, monkeypatch, raw_p_yes=0.70, yes_ask=0.0, no_ask=0.0, no_pass=False)
    assert out["direction"] == "YES"
    assert out["decision"] == "APPROVE"
