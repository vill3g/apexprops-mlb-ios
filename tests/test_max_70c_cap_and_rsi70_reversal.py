"""Regression tests for:
1. Hard <= 70¢ ($0.70) max fill cap across all automated Crypto 15m entries (PAPER, LIVE,
   slippage clamping, IOC fast-retry spike protection, entry_rules, Sentinel, RegimeSelector).
2. Unanimous Exhaustion Reversal pass-through on the Physical Trend Alignment Guard
   (e.g. Trade #39: Lead + Challenger unanimously calling NO at RSI >= 70.0 in a bullish trend,
   and symmetric unanimous YES at RSI <= 30.0 in a bearish trend), while still vetoing
   non-unanimous or non-extreme counter-trend calls to PASS.
"""

import copy
from unittest import mock

import pytest

from backend.btc.council_arbiter import reconcile_council_verdicts
from backend.btc.edge_model import check_entry_rules
from backend.btc.haiku_sentinel import evaluate_sentinel_reentry
from backend.btc.kalshi_trader import KalshiTrader
from backend.btc.regime_strike_selector import evaluate_dynamic_strike_regime


def _trade_39_dossier() -> dict:
    return {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-26OCT281630-30",
            "current_spot": 81256.80,
            "strike_price": 81244.79,
        },
        "dynamic_strike_and_regime_selector": {
            "delta_buffer_status": {"spot_minus_strike": 12.01}
        },
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 12.31,
                "lower_wick_pct": 5.58,
                "indicators": {
                    "ema_9": 81066.42,
                    "ema_21": 80871.25,
                    "vwap": 80594.99,
                    "rsi": 72.29,
                    "atr": 239.54,
                    "bb_b_slope": 0.10,
                    "bb_percent_b": 1.083,
                    "cvd": 107.68,
                },
            }
        },
    }


def test_unanimous_rsi_70_overbought_reversal_passes_trend_guard():
    """Exact replay of Setup #39: Lead + Challenger both NO at RSI 72.29 >= 70.0 passes Trend Guard."""
    dossier = _trade_39_dossier()
    lead = {
        "direction": "NO",
        "confidence": 78.0,
        "available": True,
        "playbook": "EXHAUSTION_COUNTER",
        "model": "gemini-3.8-flash",
        "reason": "RSI 72.3 blow-off into 5x ask wall",
    }
    challenger = {
        "direction": "NO",
        "confidence": 75.0,
        "available": True,
        "playbook": "EXHAUSTION_COUNTER",
        "model": "gemini-3.5-flash-lite",
        "reason": "Overbought exhaustion + ask wall",
    }

    res = reconcile_council_verdicts(lead, challenger, dossier, allow_pass=True)
    assert res["direction"] == "NO"
    assert res["council"]["mode"] == "UNANIMOUS_CONFLUENCE"
    assert res["is_unanimous"] is True
    assert res["confidence"] == pytest.approx(85.8, 0.01)
    assert res["math_guards"]["trend_alignment"]["triggered"] is False
    assert res["math_guards"]["trend_alignment"]["unanimous_exhaustion_exempt"] is True


def test_non_unanimous_or_sub_70_rsi_counter_trend_no_still_vetoed():
    """Non-unanimous counter-trend NO or unanimous NO with RSI < 70 must still be vetoed to PASS."""
    dossier = _trade_39_dossier()
    lead = {"direction": "NO", "confidence": 78.0, "available": True, "playbook": "EXHAUSTION_COUNTER"}
    challenger_pass = {"direction": "PASS", "confidence": 50.0, "available": True}

    res_div = reconcile_council_verdicts(lead, challenger_pass, dossier, allow_pass=True)
    assert res_div["direction"] == "PASS"
    assert res_div["council"]["mode"] == "TREND_ALIGNMENT_PASS"

    dossier_rsi64 = copy.deepcopy(dossier)
    dossier_rsi64["price_action_and_indicators"]["candle_summary"]["indicators"]["rsi"] = 64.0
    challenger_no = {"direction": "NO", "confidence": 75.0, "available": True}
    res_sub70 = reconcile_council_verdicts(lead, challenger_no, dossier_rsi64, allow_pass=True)
    assert res_sub70["direction"] == "PASS"
    assert res_sub70["council"]["mode"] == "TREND_ALIGNMENT_PASS"


def test_symmetric_unanimous_oversold_rsi_30_yes_reversal_passes_trend_guard():
    """Symmetric check: Lead + Challenger both YES at RSI <= 30.0 passes Bearish Trend Guard."""
    dossier = {
        "contract": {"asset": "BTC", "ticker": "KXBTC15M-TEST", "current_spot": 80100.0, "strike_price": 80110.0},
        "dynamic_strike_and_regime_selector": {"delta_buffer_status": {"spot_minus_strike": -10.0}},
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 10.0,
                "lower_wick_pct": 15.0,
                "indicators": {"ema_9": 80200.0, "ema_21": 80400.0, "vwap": 80500.0, "rsi": 27.5, "atr": 200.0},
            }
        },
    }
    res = reconcile_council_verdicts(
        {"direction": "YES", "confidence": 76.0, "available": True, "playbook": "EXHAUSTION_COUNTER"},
        {"direction": "YES", "confidence": 74.0, "available": True},
        dossier,
        allow_pass=True,
    )
    assert res["direction"] == "YES"
    assert res["council"]["mode"] == "UNANIMOUS_CONFLUENCE"
    assert res["is_unanimous"] is True
    assert res["math_guards"]["trend_alignment"]["triggered"] is False


def test_entry_rules_and_corridors_enforce_70c_ceiling():
    ok_70, _ = check_entry_rules("KXBTC15M-26OCT281615-15", 0.70)
    ok_71, why_71 = check_entry_rules("KXBTC15M-26OCT281615-15", 0.71)
    ok_85, why_85 = check_entry_rules("KXBTC15M-26OCT281615-15", 0.85)
    assert ok_70 is True
    assert ok_71 is False and "70c" in why_71
    assert ok_85 is False and "70c" in why_85

    sent = evaluate_sentinel_reentry("BTC", "KXBTC15M-T", 81000.0, 81100.0, 150.0, {}, None, "YES", 0.75)
    assert sent["approved"] is False and "0.70" in sent["reason"]

    reg = evaluate_dynamic_strike_regime(None, 81000.0, 81000.0, 90.0, "BTC")
    assert reg["target_corridor"]["max_ask"] <= 0.70


def test_paper_and_live_place_order_strictly_capped_at_70c_including_ioc_retry():
    # 1. PAPER fills never exceed $0.70 and asks > $0.70 are rejected
    kt_paper = KalshiTrader()
    with mock.patch("backend.btc.kalshi_trader.paper_buy_from_book", return_value=None), \
         mock.patch("backend.btc.kalshi_trader._simulated_book_depth", return_value=10):
        for ask in (0.66, 0.68, 0.69, 0.70):
            slip = min(0.04, max(0.0, round(0.70 - ask, 4)))
            r = kt_paper.place_order(
                ticker="KXBTC15M-TESTCAP",
                side="yes",
                count=2,
                limit_price_dollars=ask,
                dry_run=True,
                slippage_buffer_dollars=slip,
                max_fill_price_dollars=0.70,
                available_balance=20.0,
            )
            assert r["success"] is True
            assert r["filled_price"] <= 0.70

        for blocked_ask in (0.71, 0.85):
            r_bad = kt_paper.place_order(
                ticker="KXBTC15M-TESTCAP",
                side="yes",
                count=2,
                limit_price_dollars=blocked_ask,
                dry_run=True,
                slippage_buffer_dollars=0.0,
                max_fill_price_dollars=0.70,
                available_balance=20.0,
            )
            assert r_bad["success"] is False

    # 2. LIVE book prices never imply an outcome limit > $0.70, >$0.70 blocked, and IOC spike skipped
    kt_live = KalshiTrader(key_id="test-key", private_key_pem="dummy")
    kt_live._is_global_singleton = False
    sent_payloads = []

    def fake_post(url, json=None, headers=None, timeout=5.0):
        sent_payloads.append(dict(json))
        m = mock.MagicMock()
        m.status_code = 200
        m.json.return_value = {
            "order_id": "ord-test",
            "client_order_id": json["client_order_id"],
            "fill_count": "2.00",
            "average_fill_price": json["price"],
        }
        return m

    with mock.patch.object(kt_live, "is_authenticated", return_value=True), \
         mock.patch.object(kt_live, "_sign_headers", return_value={}), \
         mock.patch.object(kt_live, "get_positions", return_value={"success": True, "positions": []}), \
         mock.patch.object(kt_live, "get_balance", return_value={"success": True, "balance_dollars": 25.0, "raw": {}}), \
         mock.patch("backend.btc.kalshi_trader.evaluate_l2_slippage_gate", return_value={"book_available": False}), \
         mock.patch.object(kt_live, "get_active_15m_market", return_value={
             "ticker": "KXBTC15M-26OCT281900-00",
             "is_synthetic": False,
             "yes_ask": 0.69,
             "no_ask": 0.69,
             "exchange_index": 0,
         }), \
         mock.patch.object(kt_live.order_session, "post", side_effect=fake_post):

        for side in ("yes", "no"):
            for ask in (0.68, 0.69, 0.70):
                sent_payloads.clear()
                slip = min(0.04, max(0.0, round(0.70 - ask, 4)))
                res_l = kt_live.place_order(
                    ticker="KXBTC15M-26OCT281900-00",
                    side=side,
                    count=2,
                    limit_price_dollars=ask,
                    dry_run=False,
                    slippage_buffer_dollars=slip,
                    max_fill_price_dollars=0.70,
                )
                assert res_l["success"] is True
                assert len(sent_payloads) == 1
                book_p = float(sent_payloads[0]["price"])
                outcome_limit = book_p if side == "yes" else round(1.0 - book_p, 4)
                assert outcome_limit <= 0.70
                assert res_l["filled_price"] <= 0.70

        for blocked_ask in (0.71, 0.85):
            sent_payloads.clear()
            res_bad = kt_live.place_order(
                ticker="KXBTC15M-26OCT281900-00",
                side="yes",
                count=2,
                limit_price_dollars=blocked_ask,
                dry_run=False,
                slippage_buffer_dollars=0.0,
                max_fill_price_dollars=0.70,
            )
            assert res_bad["success"] is False and len(sent_payloads) == 0

        # IOC retry skipped when fresh_ask spikes from 0.68 -> 0.73 (> 0.70 cap)
        sent_payloads.clear()

        def fake_unfilled_post(url, json=None, headers=None, timeout=5.0):
            sent_payloads.append(dict(json))
            m = mock.MagicMock()
            m.status_code = 200
            m.json.return_value = {
                "order_id": "ord-miss",
                "client_order_id": json["client_order_id"],
                "fill_count": "0.00",
                "remaining_count": "0.00",
            }
            return m

        market_seq = [
            {"ticker": "KXBTC15M-26OCT281900-00", "is_synthetic": False, "yes_ask": 0.68, "exchange_index": 0},
            {"ticker": "KXBTC15M-26OCT281900-00", "is_synthetic": False, "yes_ask": 0.73, "exchange_index": 0},
        ]
        with mock.patch.object(kt_live.order_session, "post", side_effect=fake_unfilled_post), \
             mock.patch.object(kt_live, "get_active_15m_market", side_effect=market_seq):
            res_spike = kt_live.place_order(
                ticker="KXBTC15M-26OCT281900-00",
                side="yes",
                count=2,
                limit_price_dollars=0.68,
                dry_run=False,
                slippage_buffer_dollars=0.02,
                max_fill_price_dollars=0.70,
            )
            assert res_spike["success"] is False
            assert len(sent_payloads) == 1
