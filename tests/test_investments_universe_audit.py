import json
from unittest.mock import patch

from backend.investments.agentic_desk import AgenticInvestmentsDesk, get_guardrail_stats
from backend.investments.executor import InvestmentsExecutor


def _make_tech(
    rvol=1.8,
    price=101.0,
    vwap=100.0,
    bias="BULLISH",
    conf=78.0,
    change_pct=1.5,
    atr=0.6,
    overhead_res_pct=None,
    pdh=99.5,
    pdl=97.0,
    sma200=90.0,
):
    return {
        "symbol": "TEST",
        "price": price,
        "vwap": vwap,
        "ema9": price - 0.2,
        "ema21": price - 0.5,
        "rsi": 60.0,
        "rvol": rvol,
        "atr": atr,
        "adx": 28.0,
        "change_pct": change_pct,
        "bias": bias,
        "setup_type": "TREND_MOMENTUM",
        "confidence": conf,
        "opportunity_score": conf + 5.0,
        "pdh": pdh,
        "pdl": pdl,
        "daily_sma200": sma200,
        "overhead_res_pct": overhead_res_pct,
        "bars": [],
    }


def test_daytrade_guardrails_and_telemetry():
    desk = AgenticInvestmentsDesk()
    cfg = {
        "investments_min_confidence": 72.0,
        "investments_min_rvol": 1.3,
        "investments_asset_classes": "EQUITIES",
        "investments_stock_tp_pct": 2.5,
        "investments_stock_sl_pct": 1.0,
        "investments_daytrade_trade_size_dollars": 100.0,
    }
    before = get_guardrail_stats()

    with patch("backend.investments.agentic_desk.RobinhoodMarketSession.get_current_session", return_value={"can_daytrade": True, "state": "REGULAR"}), \
         patch("backend.investments.agentic_desk.MacroCatalystEngine.get_kalshi_macro_lead_lag", return_value={"event_freeze_active": False}), \
         patch("backend.investments.agentic_desk.MacroCatalystEngine.evaluate_sec_catalyst", return_value={"conviction_boost": 1.0, "binary_trap": False, "catalyst_sentiment": "POSITIVE", "headline": "Company beats Q3 earnings and raises guidance"}), \
         patch("backend.investments.agentic_desk.RegimeBanditEngine.detect_market_regime", return_value={"regime": "TRENDING"}), \
         patch("backend.investments.agentic_desk.datetime") as mock_dt:
        mock_dt.now.return_value.hour = 10
        mock_dt.now.return_value.minute = 15

        # 1. Min RVOL gate
        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_ON_BULLISH", "spy_change_pct": 0.4, "qqq_change_pct": 0.6}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=_make_tech(rvol=0.35)):
            r = desk.evaluate_opportunity("TEST", cfg, 500.0)
            assert r["decision"] == "PASS" and "RVOL" in r["reason"]

        # 2. Macro RISK_OFF_BEARISH gate
        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_OFF_BEARISH", "spy_change_pct": -0.6, "qqq_change_pct": -1.1}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=_make_tech(rvol=2.5)):
            r = desk.evaluate_opportunity("TEST", cfg, 500.0)
            assert r["decision"] == "PASS" and "RISK_OFF_BEARISH" in r["reason"]

        # 3. Anti-VWAP-chasing gate
        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "MIXED_ROTATIONAL", "spy_change_pct": 0.1, "qqq_change_pct": 0.1}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=_make_tech(rvol=2.5, price=104.0, vwap=100.0)):
            r = desk.evaluate_opportunity("TEST", cfg, 500.0)
            assert r["decision"] == "PASS" and "Overextended" in r["reason"]

        # 4. Overhead PDH/SMA200 resistance trap
        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_ON_BULLISH", "spy_change_pct": 0.4, "qqq_change_pct": 0.6}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=_make_tech(rvol=2.5, overhead_res_pct=0.25)):
            r = desk.evaluate_opportunity("TEST", cfg, 500.0)
            assert r["decision"] == "PASS" and "Overhead resistance" in r["reason"]

        # 5. Weak Relative Strength vs SPY
        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_ON_BULLISH", "spy_change_pct": 0.8, "qqq_change_pct": 0.9}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=_make_tech(rvol=2.5, change_pct=0.2)):
            r = desk.evaluate_opportunity("TEST", cfg, 500.0)
            assert r["decision"] == "PASS" and "Relative Strength" in r["reason"]

        # 6. Binary/dilution trap gate
        with patch("backend.investments.agentic_desk.MacroCatalystEngine.evaluate_sec_catalyst", return_value={"conviction_boost": 1.0, "binary_trap": True, "catalyst_sentiment": "TRAP_RISK", "headline": "Announces $200M secondary offering"}), \
             patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_ON_BULLISH", "spy_change_pct": 0.4, "qqq_change_pct": 0.6}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=_make_tech(rvol=2.5)):
            r = desk.evaluate_opportunity("TEST", cfg, 500.0)
            assert r["decision"] == "PASS" and "binary/dilution trap" in r["reason"]

        # 7. Opening-bell 09:35 ET gate
        mock_dt.now.return_value.hour = 9
        mock_dt.now.return_value.minute = 35
        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_ON_BULLISH", "spy_change_pct": 0.4, "qqq_change_pct": 0.6}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=_make_tech(rvol=2.5, price=101.0, vwap=100.0)):
            r = desk.evaluate_opportunity("TEST", cfg, 500.0)
            assert r["decision"] == "PASS" and "Opening-bell" in r["reason"]

        # 8. Valid setup passes with ATR-normalized SL/TP (>= 2.5:1 R:R) & catalyst dossier
        mock_dt.now.return_value.hour = 10
        mock_dt.now.return_value.minute = 15
        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_ON_BULLISH", "spy_change_pct": 0.4, "qqq_change_pct": 0.6}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=_make_tech(rvol=2.5, price=101.0, vwap=100.0, atr=0.9)):
            r = desk.evaluate_opportunity("TEST", cfg, 500.0)
            assert r["decision"] == "EXECUTE"
            sizing = r["sizing"]
            assert sizing["sl_pct"] > 1.0
            assert sizing["tp_pct"] >= round(sizing["sl_pct"] * 2.5, 2)
            assert sizing["vol_scale"] < 1.0
            assert r["dossier"]["key_levels"]["pdh"] == 99.5
            assert r["dossier"]["rs_vs_spy"] == 1.1
            assert r["dossier"]["catalyst_sentiment"] == "POSITIVE"
            assert "beats Q3 earnings" in r["dossier"]["catalyst_headline"]

    after = get_guardrail_stats()
    assert after["min_rvol_blocked"] >= before["min_rvol_blocked"] + 1
    assert after["macro_bearish_blocked"] >= before["macro_bearish_blocked"] + 1
    assert after["vwap_extended_blocked"] >= before["vwap_extended_blocked"] + 1
    assert after["overhead_res_blocked"] >= before["overhead_res_blocked"] + 1
    assert after["weak_rs_blocked"] >= before["weak_rs_blocked"] + 1
    assert after["binary_trap_blocked"] >= before["binary_trap_blocked"] + 1
    assert after["opening_bell_blocked"] >= before["opening_bell_blocked"] + 1
    assert after["executed"] >= before["executed"] + 1


def test_partial_scale_out_and_ema9_runner():
    ex = InvestmentsExecutor()
    trade = {
        "id": "t-scale-1",
        "asset": "INVESTMENTS",
        "mode": "PAPER",
        "status": "OPEN",
        "side": "BUY",
        "ticker": "TEST_STK",
        "entry_price": 100.0,
        "count": 2.0,
        "trading_style": "DAYTRADE",
        "metadata": json.dumps({
            "symbol": "TEST",
            "vehicle": "STOCK",
            "sub_desk": "DAYTRADE",
            "sl_pct": 1.0,
            "tp_pct": 3.0,
        }),
    }
    cfg = {"investments_trailing_stop_enabled": 1, "investments_trailing_stop_pct": 0.8, "investments_eod_auto_flatten": 0}
    credited = []
    updated = {}

    def fake_update_meta(t, changes, top=None):
        m = json.loads(t["metadata"])
        m.update(changes)
        t["metadata"] = json.dumps(m)
        if top:
            t.update(top)
        updated.update(changes)
        return True

    # 1) At +1.6% (>= 1.5R), scale out 50% (1.0 share), stay OPEN with 1.0 share runner
    with patch("backend.investments.executor.TradeStore.get_open_trades", return_value=[trade]), \
         patch("backend.investments.executor.RobinhoodClientFactory.get_client", return_value=object()), \
         patch("backend.investments.executor.get_decision_quote", return_value={"bid": 101.6, "ask": 101.65, "price": 101.62}), \
         patch("backend.investments.executor.credit_user_investments_paper_balance", side_effect=lambda uid, amt: credited.append(amt)), \
         patch("backend.investments.executor.update_meta", side_effect=fake_update_meta), \
         patch.object(ex.desk.scanner, "analyze_symbol", return_value={"ema9": 101.0}):
        settled = ex._monitor_and_manage_positions(7, cfg, {"is_eod_flatten_window": False})
        assert settled == 0
        assert updated.get("scaled_out") is True
        assert updated.get("partial_realized_pnl") == 1.6
        assert trade["count"] == 1.0
        assert credited == [101.6]

    # 2) Runner drops below EMA9 (101.0) at 100.8 while still in profit (+0.8%) -> EMA9_RUNNER_EXIT
    settled_calls = []
    with patch("backend.investments.executor.TradeStore.get_open_trades", return_value=[trade]), \
         patch("backend.investments.executor.RobinhoodClientFactory.get_client", return_value=object()), \
         patch("backend.investments.executor.get_decision_quote", return_value={"bid": 100.8, "ask": 100.85, "price": 100.82}), \
         patch("backend.investments.executor.update_meta", side_effect=fake_update_meta), \
         patch.object(ex.desk.scanner, "analyze_symbol", return_value={"ema9": 101.0}), \
         patch.object(ex, "_settle_investment_trade", side_effect=lambda **kw: settled_calls.append(kw) or True):
        settled = ex._monitor_and_manage_positions(7, cfg, {"is_eod_flatten_window": False})
        assert settled == 1
        assert settled_calls[0]["exit_reason"] == "EMA9_RUNNER_EXIT"


def test_session_sweep_fvg_strategy_and_trend_day_guardrail():
    from backend.investments.microstructure_engine import MicrostructureEngine

    # 1. Test Fair Value Gap (FVG) detection
    # Bullish FVG: Bar 0 High = 100.0, Bar 1 (Impulse) Low = 100.1, Bar 2 Low = 100.5 -> Imbalance between 100.0 and 100.5
    bars_bullish = [
        {"time": 1000, "open": 99.0, "high": 100.0, "low": 98.8, "close": 99.8, "volume": 10000},
        {"time": 1300, "open": 99.9, "high": 101.5, "low": 99.9, "close": 101.4, "volume": 50000},
        {"time": 1600, "open": 101.4, "high": 102.0, "low": 100.6, "close": 101.8, "volume": 30000},
    ]
    fvgs = MicrostructureEngine.detect_fair_value_gaps(bars_bullish)
    assert len(fvgs) == 1
    assert fvgs[0]["type"] == "BULLISH"
    assert fvgs[0]["fvg_low"] == 100.0
    assert fvgs[0]["fvg_high"] == 100.6
    assert fvgs[0]["fvg_mid"] == 100.3

    # 2. Test Session Liquidity Sweep Detection
    # Setup: London/Pre-market low is 99.0. Price drops to 98.5 (sweeping stops), then surges leaving Bullish FVG to 101.2
    bars_sweep = [
        {"time": 1000, "open": 99.5, "high": 99.6, "low": 98.5, "close": 99.2, "volume": 40000}, # Swept below 99.0 to 98.5
        {"time": 1300, "open": 99.3, "high": 100.8, "low": 99.2, "close": 100.7, "volume": 80000},
        {"time": 1600, "open": 100.7, "high": 101.4, "low": 100.2, "close": 101.2, "volume": 60000},
    ]
    # Bar 0 high = 99.6, Bar 2 low = 100.2 -> Bullish FVG [99.6, 100.2]
    sweep_res = MicrostructureEngine.detect_session_sweep_fvg(
        bars=bars_sweep,
        curr_price=101.2,
        session_low=99.0,
        vwap=102.5,
        rvol=1.8
    )
    assert sweep_res is not None
    assert sweep_res["sweep_type"] == "SELL_SIDE_SWEEP"
    assert sweep_res["bias"] == "BULLISH"
    assert sweep_res["invalidation_level"] == 98.5
    assert sweep_res["draw_on_liquidity"] == 102.5  # Targets VWAP
    assert sweep_res["projected_rr"] >= 0.4

    # 3. Test Agentic Desk Execution for SESSION_SWEEP_FVG Long
    desk = AgenticInvestmentsDesk()
    cfg = {
        "investments_min_confidence": 72.0,
        "investments_min_rvol": 1.3,
        "investments_asset_classes": "EQUITIES",
        "investments_daytrade_trade_size_dollars": 200.0,
    }

    mock_tech_sweep = {
        "symbol": "SWEEP_TEST",
        "price": 101.2,
        "vwap": 102.5,
        "ema9": 101.0,
        "ema21": 100.5,
        "rsi": 58.0,
        "rvol": 1.8,
        "atr": 0.8,
        "change_pct": 1.2,
        "bias": "BULLISH",
        "setup_type": "SESSION_SWEEP_FVG",
        "confidence": 81.0,
        "opportunity_score": 86.0,
        "pdh": 104.0,
        "pdl": 99.0,
        "daily_sma200": 95.0,
        "session_sweep_fvg": sweep_res,
        "bars": bars_sweep,
    }

    with patch("backend.investments.agentic_desk.RobinhoodMarketSession.get_current_session", return_value={"can_daytrade": True, "state": "REGULAR"}), \
         patch("backend.investments.agentic_desk.MacroCatalystEngine.get_kalshi_macro_lead_lag", return_value={"event_freeze_active": False}), \
         patch("backend.investments.agentic_desk.MacroCatalystEngine.evaluate_sec_catalyst", return_value={"conviction_boost": 1.0, "binary_trap": False, "catalyst_sentiment": "POSITIVE", "headline": "Strong institutional order flow"}), \
         patch("backend.investments.agentic_desk.RegimeBanditEngine.detect_market_regime", return_value={"regime": "TRENDING"}), \
         patch("backend.investments.agentic_desk.datetime") as mock_dt:
        mock_dt.now.return_value.hour = 10
        mock_dt.now.return_value.minute = 15

        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_ON_BULLISH", "spy_change_pct": 0.4, "qqq_change_pct": 0.5}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=mock_tech_sweep):
            eval_res = desk.evaluate_opportunity("SWEEP_TEST", cfg, 1000.0)
            assert eval_res["decision"] == "EXECUTE"
            sizing = eval_res["sizing"]
            assert sizing["vehicle"] == "STOCK"
            # Stop loss incorporates invalidation level (98.5) with 0.25 ATR buffer
            assert sizing["sl_pct"] >= 2.0
            assert sizing["tp_pct"] >= round(sizing["sl_pct"] * 2.5, 2)
            assert eval_res["dossier"]["key_levels"]["swept_level"] == "London/Pre-Market Low"
            assert eval_res["dossier"]["key_levels"]["draw_on_liquidity"] == 102.5

        # 4. Test Guardrail 8: Trend Day Breakout Fade Trap (Bearish sweep blocked during explosive trend day)
        mock_tech_bear_sweep = {
            "symbol": "BEAR_SWEEP",
            "price": 105.0,
            "vwap": 103.0,
            "ema9": 104.5,
            "ema21": 104.0,
            "rsi": 70.0,
            "rvol": 2.5,
            "atr": 1.0,
            "change_pct": 2.5,  # Strong relative strength
            "bias": "BEARISH",
            "setup_type": "SESSION_SWEEP_FVG",
            "confidence": 80.0,
            "opportunity_score": 85.0,
            "pdh": 104.5,
            "pdl": 101.0,
            "daily_sma200": 98.0,
            "session_sweep_fvg": {
                "sweep_type": "BUY_SIDE_SWEEP",
                "bias": "BEARISH",
                "swept_level_name": "London/Pre-Market High",
                "swept_level_price": 104.5,
                "invalidation_level": 105.5,
                "draw_on_liquidity": 103.0,
            },
            "bars": bars_sweep,
        }
        with patch.object(desk.scanner, "get_market_breadth", return_value={"macro_bias": "RISK_ON_BULLISH", "spy_change_pct": 0.8, "qqq_change_pct": 1.2}), \
             patch.object(desk.scanner, "analyze_symbol", return_value=mock_tech_bear_sweep):
            pass_res = desk.evaluate_opportunity("BEAR_SWEEP", cfg, 1000.0)
            assert pass_res["decision"] == "PASS"
            assert "Trend Day Breakout trap" in pass_res["reason"]
