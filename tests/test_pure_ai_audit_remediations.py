"""Comprehensive regression tests covering all root causes of the Pure AI 12-trade audit."""

from datetime import datetime, timedelta, timezone
import json
import time
import uuid
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import backend.btc.auto_executor.saas_broadcaster as sb
from backend.btc.auto_executor.executor import AutoExecutor
from backend.btc.auto_executor.remediations import (
    evaluate_ai_dynamic_exits,
    evaluate_mid_peak_harvester,
    get_min_profitable_bid,
    is_net_profitable_exit,
    should_fast_wake_ai_stop,
)
from backend.btc.council_arbiter import reconcile_council_verdicts
from backend.btc.fees import net_pnl
import backend.btc.gemini_15m_gate as gate
from backend.btc.kalshi_trader import PAPER_LATENCY_TAX_DOLLARS
import backend.database.models as models
from backend.database.trade_store import TradeStore
import backend.saas_settler as settler


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """Isolate SQLite DB, DATA_DIR, Gemini caches, and broadcaster caches away from live users.db."""
    db_file = str(tmp_path / "test_users.db")
    data_dir = str(tmp_path)
    monkeypatch.setattr(models, "DB_PATH", db_file)
    monkeypatch.setattr(models, "DATA_DIR", data_dir)
    monkeypatch.setattr(settler, "DATA_DIR", data_dir)
    monkeypatch.setattr(sb, "DATA_DIR", data_dir)
    models.init_db()
    settler.clear_unresolved_settlement_cache()
    settler.reset_incubator_settle_throttle()

    with gate._CACHE_LOCK:
        gate._MASTER_CACHE.clear()
        gate._MASTER_INFLIGHT.clear()
    gate._MODEL_COOLDOWN_UNTIL.clear()
    gate._KEY_COOLDOWN_UNTIL.clear()

    with sb._saas_users_cache_lock:
        sb._saas_users_cache["users"] = None
        sb._saas_users_cache["ts"] = 0.0
    with sb._user_last_traded_lock:
        sb._user_last_traded_cache.clear()
    with sb._saas_candle_cache_lock:
        sb._saas_candle_cache.clear()
    with sb._user_trader_cache_lock:
        sb._user_trader_cache.clear()

    yield tmp_path

    with gate._CACHE_LOCK:
        gate._MASTER_CACHE.clear()
        gate._MASTER_INFLIGHT.clear()


def _create_user(
    *,
    pure_ai_mode: int = 1,
    gemini_every_interval_enabled: int = 0,
    trading_mode: str = "PAPER",
    paper_trade_size_dollars: float = 20.0,
) -> tuple[int, dict]:
    uname = f"audit_{uuid.uuid4().hex[:8]}"
    uid = models.create_user(uname, "pw-hash")
    conn = models.get_db_connection()
    try:
        conn.execute(
            """
            UPDATE users
            SET ai_enabled = 1,
                trading_universe = 'CRYPTO',
                target_asset = 'BTC',
                trading_mode = ?,
                crypto_trading_mode = ?,
                pure_ai_mode = ?,
                ai_dynamic_exits_enabled = 1,
                take_profit_enabled = 1,
                take_profit_pct = 50.0,
                stop_loss_enabled = 0,
                stop_loss_pct = 60.0,
                trailing_stop_enabled = 0,
                paper_balance = 500.0,
                trade_size_dollars = ?,
                paper_trade_size_dollars = ?,
                trading_style = 'AUTO',
                signal_source = 'GEMINI_REASONING',
                model_choice = 'gemini-3.8-flash',
                gemini_every_interval_enabled = ?,
                chop_engine_enabled = 1
            WHERE id = ?
            """,
            (
                trading_mode,
                trading_mode,
                pure_ai_mode,
                paper_trade_size_dollars,
                paper_trade_size_dollars,
                gemini_every_interval_enabled,
                uid,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    user = {
        "id": uid,
        "username": uname,
        "ai_enabled": 1,
        "trading_universe": "CRYPTO",
        "target_asset": "BTC",
        "trading_mode": trading_mode,
        "crypto_trading_mode": trading_mode,
        "pure_ai_mode": pure_ai_mode,
        "ai_dynamic_exits_enabled": 1,
        "take_profit_enabled": 1,
        "take_profit_pct": 50.0,
        "stop_loss_enabled": 0,
        "stop_loss_pct": 60.0,
        "trailing_stop_enabled": 0,
        "paper_balance": 500.0,
        "trade_size_dollars": paper_trade_size_dollars,
        "paper_trade_size_dollars": paper_trade_size_dollars,
        "trading_style": "AUTO",
        "signal_source": "GEMINI_REASONING",
        "model_choice": "gemini-3.8-flash",
        "gemini_every_interval_enabled": gemini_every_interval_enabled,
        "chop_engine_enabled": 1,
    }
    return uid, user


def _make_candles(spot: float = 95100.0, vol_pct: float = 0.55, n: int = 40) -> pd.DataFrame:
    base_ts = int(time.time() - n * 900)
    timestamps = [base_ts + i * 900 for i in range(n)]
    prices = [spot - 20.0 + (i * (20.0 / max(1, n - 1))) for i in range(n)]
    return pd.DataFrame({
        "timestamp": timestamps,
        "open": [p - 5.0 for p in prices],
        "high": [p + 12.0 for p in prices],
        "low": [p - 12.0 for p in prices],
        "close": prices,
        "volume": [120.0] * n,
        "atr": [45.0] * n,
        "bb_upper": [p + 55.0 for p in prices],
        "bb_lower": [p - 55.0 for p in prices],
        "bb_middle": prices,
        "bb_b": [0.55] * n,
        "ema_9": [p + 4.0 for p in prices],
        "ema_21": [p - 4.0 for p in prices],
        "trend_1h": ["BULLISH"] * n,
        "rsi": [54.0] * n,
        "rsi_1m": [54.0] * n,
        "rsi_5m": [54.0] * n,
        "cvd_value": [200.0] * n,
        "cvd_acceleration": [25.0] * n,
        "vol_regime_percentile": [vol_pct] * n,
    })


def _make_dossier(*, spot: float = 95020.0, strike: float = 95000.0, yes_ask: float = 0.54, no_ask: float = 0.48, vol_pct: float | None = None) -> dict:
    rf = {"vol_regime_percentile": vol_pct} if vol_pct is not None else {}
    return {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-AUDIT-TEST",
            "seconds_elapsed_in_15m_candle": 60.0,
            "seconds_remaining": 840.0,
            "strike_price": strike,
            "current_spot_price": spot,
            "spot_minus_strike": spot - strike,
        },
        "kalshi_orderbook": {
            "yes_ask": yes_ask,
            "yes_bid": round(max(0.01, yes_ask - 0.02), 2),
            "no_ask": no_ask,
            "no_bid": round(max(0.01, no_ask - 0.02), 2),
        },
        "price_action_and_indicators": {
            "indicators": {
                "rsi": 52.0,
                "ema_9": spot + 2.0,
                "ema_21": spot - 2.0,
                "vwap": spot - 5.0,
                "atr": 60.0,
                **({"vol_regime_percentile": vol_pct} if vol_pct is not None else {}),
            },
            "candle_summary": {"upper_wick_pct": 10.0, "lower_wick_pct": 10.0},
        },
        "directional_confluence_score": {"score": 0.5},
        "dynamic_strike_and_regime_selector": {
            "recommended_playbook": "TREND_EXPANSION",
            "delta_buffer_status": {"spot_minus_strike": spot - strike},
        },
        "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 52.0},
        "raw_features": rf,
    }


def _setup_broadcaster_env(
    monkeypatch,
    tmp_path,
    user: dict,
    *,
    spot: float = 95030.0,
    strike: float = 95000.0,
    yes_ask: float = 0.54,
    no_ask: float = 0.48,
    vol_pct: float = 0.55,
    forecast_side: str = "YES",
    sec_left: int = 840,
):
    now_et = datetime.now(ZoneInfo("America/New_York")) + timedelta(hours=1)
    ticker = f"KXBTC15M-{now_et.strftime('%y%b%d%H%M').upper()}-00"
    market = {
        "ticker": ticker,
        "status": "active",
        "strike_price": strike,
        "floor_strike": strike,
        "yes_bid": round(max(0.01, yes_ask - 0.02), 2),
        "yes_ask": yes_ask,
        "no_bid": round(max(0.01, no_ask - 0.02), 2),
        "no_ask": no_ask,
        "is_synthetic": False,
    }
    df_candles = _make_candles(spot=spot, vol_pct=vol_pct)
    mock_forecast = {
        "direction": forecast_side,
        "probability_percent": 68.0,
        "confidence": 68.0,
        "conviction_grade": "A",
        "catalysts": ["Base model forecast"],
        "primary_edge": "MOMENTUM",
        "raw_features": {
            "rsi": 54.0,
            "cvd_value": 200.0,
            "cvd_acceleration": 25.0,
            "vol_regime_percentile": vol_pct,
        },
        "reason": "Base signal",
        "vol_regime_percentile": vol_pct,
    }

    with sb._saas_users_cache_lock:
        sb._saas_users_cache["users"] = None
        sb._saas_users_cache["ts"] = 0.0
    monkeypatch.setattr(sb, "is_market_open", lambda asset: True)
    monkeypatch.setattr(sb, "get_candle_countdown", lambda *a, **kw: {"seconds_left": sec_left})
    monkeypatch.setattr(sb.kalshi_trader, "get_active_15m_market", lambda **kw: market)
    monkeypatch.setattr(sb, "get_all_active_users", lambda: [user])
    monkeypatch.setattr(sb, "fetch_candles", lambda asset, timeframe, limit: df_candles)
    monkeypatch.setattr(sb, "add_all_indicators", lambda df: df)
    monkeypatch.setattr(sb, "evaluate_next_15m_contract", lambda *a, **kw: dict(mock_forecast))
    monkeypatch.setattr(
        "backend.btc.analyzer.confluence.compute_directional_confluence_score",
        lambda *a, **kw: {"score": 2.0 if forecast_side == "YES" else -2.0, "factors": ["Aligned DCS"]},
    )
    return ticker, market


# =============================================================================
# 1. EXIT BUG 1: AI_HARVEST_BREAKEVEN_SHIELD MUST GUARANTEE NET_PNL > 0 AFTER FEES + TAX
# =============================================================================

def test_trade_12_and_190013_breakeven_shield_never_exits_at_net_loss():
    """
    Trade #12 replay: YES@0.68 x28 peaked at $0.88 and bid gapped down to $0.71.
    After $0.01 paper latency tax ($0.70 fill), net_pnl(0.68, 0.70, 28) == -$0.29 < 0.
    Shield & Part 1 harvester MUST NOT dump at $0.71, and MUST arm cleanly once >= $0.73.
    """
    assert net_pnl(0.68, 0.70, 28) < 0.0
    assert get_min_profitable_bid(0.68, count=28, latency_tax_dollars=0.01) == 0.73

    trade_12 = {
        "entry_price": 0.68,
        "count": 28,
        "mode": "PAPER",
        "direction": "YES",
        "side": "YES",
        "ticker": "KXBTC15M-26NOV131930-30",
        "asset": "BTC",
    }
    assert evaluate_mid_peak_harvester(0.68, 0.71, 0.88, count=28, latency_tax_dollars=0.01) is None
    res_hold = evaluate_ai_dynamic_exits(
        trade=trade_12,
        current_bid=0.71,
        current_ask=0.73,
        spot_price=95020.0,
        strike_price=95000.0,
        seconds_left=420,
        asset="BTC",
        max_seen_bid=0.88,
        trade_age_seconds=240.0,
    )
    assert res_hold["should_close"] is False

    # Recovering into profitable shield band ($0.73 -> $0.72 after latency tax -> +$0.29 net) closes cleanly
    res_ok = evaluate_mid_peak_harvester(0.68, 0.73, 0.88, count=28, latency_tax_dollars=0.01)
    assert res_ok is not None and res_ok["should_close"] is True
    assert is_net_profitable_exit(0.68, 0.73, count=28, latency_tax_dollars=0.01) is True

    # 19:00:13 replay: YES@0.66 x36 peak $0.79 -> bid $0.70 ($0.69 after tax) nets -$0.03 -> blocked; LIVE 0 tax ($0.70) nets +$0.34 -> allowed
    assert net_pnl(0.66, 0.69, 36) < 0.0
    assert evaluate_mid_peak_harvester(0.66, 0.70, 0.79, count=36, latency_tax_dollars=PAPER_LATENCY_TAX_DOLLARS) is None
    assert evaluate_mid_peak_harvester(0.66, 0.70, 0.79, count=36, latency_tax_dollars=0.0) is not None


def test_settler_rejects_breakeven_shield_when_fresh_quote_or_book_walk_leaks_loss(isolated_env):
    """Both _fresh_quote confirmation and paper_exit_price check must block loss-making BREAKEVEN_SHIELD exits."""
    uid, user = _create_user(pure_ai_mode=1, trading_mode="PAPER")
    ticker = "KXBTC15M-SHIELD-LOSS-BLOCK"
    now = datetime.now(timezone.utc)
    TradeStore.insert_trade(uid, {
        "id": "t_shield_1",
        "ticker": ticker,
        "side": "YES",
        "direction": "YES",
        "entry_price": 0.68,
        "count": 28,
        "status": "OPEN",
        "mode": "PAPER",
        "trade_mode": "PAPER",
        "pure_ai_mode": 1,
        "max_seen_bid": 0.80,
        "min_seen_bid": 0.68,
        "timestamp": (now - timedelta(seconds=300)).isoformat(),
    })

    exp_iso = (now + timedelta(seconds=300)).isoformat()
    market = {
        "ticker": ticker,
        "status": "active",
        "yes_bid": 0.74,  # above 0.73 min profitable shield bid, <= 0.76 shield floor
        "yes_ask": 0.76,
        "no_bid": 0.24,
        "no_ask": 0.26,
        "floor_strike": 95000.0,
        "close_time": exp_iso,
        "expiration_time": exp_iso,
    }
    fresh_bad = {"success": True, "ticker": ticker, "yes_bid": 0.71, "yes_ask": 0.73, "no_bid": 0.27, "no_ask": 0.29}
    fresh_good = {"success": True, "ticker": ticker, "yes_bid": 0.74, "yes_ask": 0.76, "no_bid": 0.24, "no_ask": 0.26}

    with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
         patch("backend.saas_settler.get_kalshi_15m_market", return_value=market), \
         patch("backend.saas_settler.credit_user_paper_balance"), \
         patch("backend.saas_settler.settle_incubator_trades_async"), \
         patch("backend.btc.market_results.market_close_epoch", return_value=now.timestamp() + 300), \
         patch("backend.btc.data_fetcher.get_btc_ticker", return_value={"price": 95020.0}):
        # 1) Fresh quote drops to fee-negative $0.71 -> must hold
        with patch("backend.saas_settler._fresh_quote", return_value=fresh_bad):
            settler.settle_saas_trades(blocking=True)
        assert len(TradeStore.get_open_trades(uid)) == 1

        # 2) Fresh quote holds $0.74, but depth walk paper_exit_price returns $0.67 -> must STILL hold
        with patch("backend.saas_settler._fresh_quote", return_value=fresh_good), \
             patch("backend.btc.kalshi_trader.paper_exit_price", return_value=0.67):
            settler.settle_saas_trades(blocking=True)
        assert len(TradeStore.get_open_trades(uid)) == 1


# =============================================================================
# 2. EXIT BUG 2: AI_CATASTROPHE_DISASTER_STOP EARLY SHAKEOUT PROTECTION
# =============================================================================

def test_catastrophe_stop_protects_early_noise_and_trade_11_01_shakeouts():
    """
    < 30s early-noise window never fires AI_CATASTROPHE_DISASTER_STOP.
    30s..90s early shakeouts (like #11 at 41s / -$64.96 and #01-LIVE at 84s) survive wick #1,
    while confirmed 2-tick 1.5x collapses, extreme 2.0x/-50% crashes, and >= 90s cascades still exit.
    """
    # 1) < 30s noise maturation guard blocks Rule 1 and fast wake
    t_early = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M-T11", "asset": "BTC"}
    res_12s = evaluate_ai_dynamic_exits(
        trade=t_early,
        current_bid=0.24,
        current_ask=0.26,
        spot_price=94920.0,  # -$80 deficit (> $55 disaster)
        strike_price=95000.0,
        seconds_left=888,
        asset="BTC",
        max_seen_bid=0.59,
        trade_age_seconds=12.0,
    )
    assert res_12s["should_close"] is False
    assert should_fast_wake_ai_stop(t_early, "YES", 0.50, 0.24, 0.26, 0.59, 94920.0, 95000.0, 12.0, seconds_left=888) is False

    # 2) Trade #11 replay (41s, -$64.96 deficit, bid 0.24): survives single shakeout ticks
    t_11 = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M-26NOV131945-45", "asset": "BTC"}
    assert should_fast_wake_ai_stop(dict(t_11), "YES", 0.50, 0.24, 0.26, 0.59, 94935.04, 95000.0, 41.0, seconds_left=859) is False
    res_41s = evaluate_ai_dynamic_exits(
        trade=t_11,
        current_bid=0.24,
        current_ask=0.26,
        spot_price=94935.04,
        strike_price=95000.0,
        seconds_left=859,
        asset="BTC",
        max_seen_bid=0.59,
        trade_age_seconds=41.0,
    )
    assert res_41s["should_close"] is False
    assert t_11["ai_catastrophe_wick_count"] == 1
    assert should_fast_wake_ai_stop(t_11, "YES", 0.50, 0.24, 0.26, 0.59, 94935.04, 95000.0, 41.0, seconds_left=859) is True

    # Spot reclaiming strike resets both early wick counters
    res_reclaim = evaluate_ai_dynamic_exits(
        trade=t_11,
        current_bid=0.55,
        current_ask=0.57,
        spot_price=95010.0,
        strike_price=95000.0,
        seconds_left=840,
        asset="BTC",
        max_seen_bid=0.59,
        trade_age_seconds=60.0,
    )
    assert res_reclaim["should_close"] is False
    assert t_11["ai_catastrophe_wick_count"] == 0
    assert t_11["ai_sl_wick_count"] == 0

    # 3) #01-LIVE replay (NO@0.46, 84s, -39.1% to 0.28, -$60 deficit): holds wick #1
    t_01 = {"entry_price": 0.46, "direction": "NO", "side": "NO", "ticker": "KXBTC15M-26NOV132300-00", "asset": "BTC"}
    res_84s = evaluate_ai_dynamic_exits(
        trade=t_01,
        current_bid=0.28,
        current_ask=0.30,
        spot_price=95060.0,
        strike_price=95000.0,
        seconds_left=816,
        asset="BTC",
        max_seen_bid=0.46,
        trade_age_seconds=84.0,
    )
    assert res_84s["should_close"] is False

    # 4) Confirmed 2-tick 1.5x eff_disaster ($85 >= $82.50) during 30..90s exits on wick #2
    t_severe = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M-SEV", "asset": "BTC"}
    assert evaluate_ai_dynamic_exits(t_severe, 0.30, 0.32, 94915.0, 95000.0, 840, asset="BTC", max_seen_bid=0.50, trade_age_seconds=45.0)["should_close"] is False
    res_w2 = evaluate_ai_dynamic_exits(t_severe, 0.30, 0.32, 94915.0, 95000.0, 835, asset="BTC", max_seen_bid=0.50, trade_age_seconds=50.0)
    assert res_w2["should_close"] is True and "AI_CATASTROPHE_DISASTER_STOP" in res_w2["reason"]

    # 5) Extreme 2.0x eff_disaster ($110) + >= 50% loss fires immediately even at 45s
    t_flash = {"entry_price": 0.50, "direction": "YES", "side": "YES", "ticker": "KXBTC15M-FLASH", "asset": "BTC"}
    res_flash = evaluate_ai_dynamic_exits(t_flash, 0.24, 0.26, 94885.0, 95000.0, 855, asset="BTC", max_seen_bid=0.50, trade_age_seconds=45.0)
    assert res_flash["should_close"] is True and "AI_CATASTROPHE_DISASTER_STOP" in res_flash["reason"]

    # 6) Past 90s maturation (>= 90s), standard $55 deficit + >= 35% drawdown retains immediate wick #1 exit
    t_late = {"entry_price": 0.54, "direction": "NO", "side": "NO", "ticker": "KXBTC15M-LATE", "asset": "BTC"}
    res_late = evaluate_ai_dynamic_exits(t_late, 0.30, 0.32, 95060.0, 95000.0, 350, asset="BTC", max_seen_bid=0.58, trade_age_seconds=120.0)
    assert res_late["should_close"] is True and "AI_CATASTROPHE_DISASTER_STOP" in res_late["reason"]


# =============================================================================
# 3. FORCED TRADING / ALLOW_PASS PROPAGATION, FALLBACK PASS, & VOLPCT CHOP
# =============================================================================

def test_master_cache_not_poisoned_and_degraded_llm_returns_pass_when_allowed(monkeypatch, isolated_env):
    """
    allow_pass=False runs must populate force_key ONLY without poisoning base_key (allow_pass=True).
    Exhausted LLM fallback returns PASS under allow_pass=True and 5-tier YES/NO under allow_pass=False.
    """
    monkeypatch.setattr("backend.btc.gemini_quota.order_keys", lambda *a, **kw: [])
    monkeypatch.setattr(gate, "_load_env_gemini_keys", lambda: [])
    monkeypatch.setattr(gate, "PRIMARY_GEMINI_KEYS", [])
    dossier = _make_dossier(vol_pct=0.45)

    # Direct master fallback: allow_pass=True -> PASS; allow_pass=False -> 5-tier directional
    fb_pass = gate._call_gemini_master_decision(dossier, allow_pass=True)
    assert fb_pass["direction"] == "PASS"
    assert fb_pass["decision"] == "PASS"
    assert fb_pass["fallback"] is True
    assert "degraded" in fb_pass["model"]

    fb_force = gate._call_gemini_master_decision(dossier, allow_pass=False)
    assert fb_force["direction"] in ("YES", "NO")
    assert fb_force["fallback"] is True

    # Prefetch/get_or_create non-poisoning: run force first, then allow_pass=True must NOT inherit force decision
    with patch("backend.btc.dual_model_debate.run_dual_model_debate") as mock_debate:
        mock_debate.side_effect = [
            {"consensus_direction": "YES", "confidence": 61.0, "model_pair": "gemini-3.5-flash-lite (Lead)", "combined_reasoning": "Forced call", "council": {"mode": "FORCED"}},
            {"consensus_direction": "PASS", "confidence": 50.0, "model_pair": "gemini-3.5-flash-lite (Lead)", "combined_reasoning": "Dead chop PASS", "council": {"mode": "GEMINI_PASS_CONSENSUS"}},
        ]
        res_eit = gate.get_or_create_master_decision("BTC", "KXBTC15M-CACHE-ISO", 95000.0, 95010.0, 45.0, {"yes_ask": 0.54, "no_ask": 0.48}, {}, None, sync_if_missing=True, allow_pass=False)
        assert res_eit["direction"] == "YES"
        assert ("BTC", "KXBTC15M-CACHE-ISO", True) not in gate._MASTER_CACHE

        res_pure = gate.get_or_create_master_decision("BTC", "KXBTC15M-CACHE-ISO", 95000.0, 95010.0, 50.0, {"yes_ask": 0.54, "no_ask": 0.48}, {}, None, sync_if_missing=True, allow_pass=True)
        assert res_pure["direction"] == "PASS"
        assert mock_debate.call_count == 2
        assert mock_debate.call_args_list[0].kwargs["allow_pass"] is False
        assert mock_debate.call_args_list[1].kwargs["allow_pass"] is True


def test_dead_low_vol_chop_and_degraded_lead_pass_in_gate_and_council(monkeypatch):
    """Low volPct (< 0.15) without high conviction / unanimity and degraded Lead both yield PASS when allow_pass=True."""
    dossier_low_vol = _make_dossier(spot=95020.0, strike=95000.0, yes_ask=0.54, no_ask=0.48, vol_pct=0.08)

    # Council arbiter returns PASS on degraded Lead fallback or low-vol non-unanimous chop
    verdict_fb = reconcile_council_verdicts(
        {"direction": "YES", "confidence": 65.0, "model": "singularity-tier5", "available": False, "fallback": True},
        {"direction": "PASS", "confidence": 50.0, "model": "gemini-3.5-flash-lite", "available": False},
        dossier_low_vol,
        allow_pass=True,
    )
    assert verdict_fb["direction"] == "PASS"
    assert verdict_fb["council"]["mode"] == "DEGRADED_LEAD_FALLBACK_PASS"

    verdict_lv = reconcile_council_verdicts(
        {"direction": "YES", "confidence": 68.0, "model": "gemini-3.5-flash-lite", "available": True},
        {"direction": "NO", "confidence": 65.0, "model": "gemini-3.5-flash-lite", "available": True},
        dossier_low_vol,
        allow_pass=True,
    )
    assert verdict_lv["direction"] == "PASS"
    assert verdict_lv["council"]["mode"] == "LOW_VOL_CHOP_PASS"

    # Gemini master gate itself suppresses medium-confidence (< 78%) LLM call to PASS when volPct < 0.15
    class _OkResp:
        status_code = 200
        text = '{"direction":"YES","confidence":70,"reason":"Slight lean","playbook":"TREND_EXPANSION"}'

        @staticmethod
        def json():
            return {"candidates": [{"content": {"parts": [{"text": _OkResp.text}]}}]}

    gate._MODEL_COOLDOWN_UNTIL.clear()
    gate._KEY_COOLDOWN_UNTIL.clear()
    monkeypatch.setattr(gate, "_load_env_gemini_keys", lambda: ["fake-key-1"])
    monkeypatch.setattr(gate, "PRIMARY_GEMINI_KEYS", ["fake-key-1"])
    monkeypatch.setattr("backend.btc.gemini_quota.order_keys", lambda *a, **kw: ["fake-key-1"])
    monkeypatch.setattr("backend.btc.gemini_quota.should_use_premium", lambda *a, **kw: (True, "test"))
    monkeypatch.setattr("backend.btc.gemini_quota.record_success", lambda *a, **kw: None)
    monkeypatch.setattr("backend.btc.gemini_quota.mark_premium_spent", lambda *a, **kw: None)
    with patch("backend.btc.gemini_15m_gate.requests.post", return_value=_OkResp()):
        dec_lv = gate._call_gemini_master_decision(dossier_low_vol, allow_pass=True)
    assert dec_lv["direction"] == "PASS"
    assert "Dead Low-Vol Chop Gate" in dec_lv["reason"]


def test_broadcaster_pure_ai_passes_allow_pass_true_and_honors_pass(isolated_env, monkeypatch):
    """
    Autonomous Pure AI user (gemini_every_interval_enabled=0) must pass allow_pass=True
    to get_or_create_master_decision, honor PASS without calling Chop Engine or 5-tier override,
    and place zero trades; EIT user (gemini_every_interval_enabled=1) keeps allow_pass=False.
    """
    uid, user = _create_user(pure_ai_mode=1, gemini_every_interval_enabled=0)
    _setup_broadcaster_env(monkeypatch, isolated_env, user, spot=95020.0, strike=95000.0, yes_ask=0.54, vol_pct=0.55)

    captured_kwargs = []

    def fake_get_master(**kwargs):
        captured_kwargs.append(kwargs)
        return {
            "direction": "PASS",
            "decision": "PASS",
            "confidence": 50.0,
            "reason": "[DCS Confluence Gate] Bearish momentum vetoes YES entry.",
            "model": "gemini_dcs_guard",
            "timestamp": time.time(),
        }

    placed = []
    monkeypatch.setattr("backend.btc.gemini_15m_gate.get_or_create_master_decision", fake_get_master)
    monkeypatch.setattr(sb.kalshi_trader, "place_order", lambda **kw: placed.append(kw) or {"success": True})

    executor = AutoExecutor()
    executor.asset = "BTC"
    executor.broadcast_trades = True
    executor._last_saas_eval_time = 0.0
    executor.evaluate_and_execute_saas_users()

    assert len(captured_kwargs) == 1
    assert captured_kwargs[0]["allow_pass"] is True
    assert placed == []
    assert TradeStore.get_recent_trades(uid) == []

    # Now verify EIT still passes allow_pass=False and enters
    uid_eit, user_eit = _create_user(pure_ai_mode=0, gemini_every_interval_enabled=1)
    _setup_broadcaster_env(monkeypatch, isolated_env, user_eit, spot=95020.0, strike=95000.0, yes_ask=0.51, vol_pct=0.55)
    captured_eit = []
    monkeypatch.setattr(
        "backend.btc.gemini_15m_gate.get_or_create_master_decision",
        lambda **kw: captured_eit.append(kw) or {
            "direction": "YES",
            "decision": "APPROVE",
            "confidence": 72.0,
            "reason": "EIT momentum",
            "model": "gemini-3.5-flash-lite (Lead) & gemini-3.5-flash-lite",
            "timestamp": time.time(),
        },
    )
    monkeypatch.setattr(
        sb.kalshi_trader,
        "place_order",
        lambda **kw: placed.append(kw) or {"success": True, "filled_price": 0.51, "count": 10, "client_order_id": "ord-eit", "total_cost": 5.10},
    )
    monkeypatch.setattr(
        "backend.btc.prophet_engine.compute_prophet_fair_value",
        lambda **kw: {"ev_yes_cents": 2.5, "ev_no_cents": -3.0, "p_prophet_yes_pct": 56.0, "p_prophet_no_pct": 44.0},
    )
    executor._last_saas_eval_time = 0.0
    executor.evaluate_and_execute_saas_users()
    assert len(captured_eit) == 1
    assert captured_eit[0]["allow_pass"] is False
    assert len(placed) == 1


# =============================================================================
# 4. PURE AI CORRIDOR [0.50, 0.65], PROPHET EV GUARD, LOW-VOL EV, & TELEMETRY
# =============================================================================

@pytest.mark.parametrize(
    "ask,vol_pct,ev_yes,is_unanimous,expect_trade",
    [
        (0.46, 0.55, 4.0, True, False),    # #01-LIVE style < $0.50 OTM trap blocked for Pure AI
        (0.68, 0.55, 4.0, True, False),    # #12 style > $0.65 inverted R:R blocked under Pure AI default 0.65 ceiling
        (0.62, 0.55, -5.2, True, False),   # #04 style Prophet EV < -4.0c blocked even in Pure AI
        (0.58, 0.18, -1.5, True, False),   # Low vol (< 0.25) + negative NetEV (< 0.0c) blocked
        (0.58, 0.10, 0.5, False, False),   # Dead ultra-low vol (< 0.15) chop blocked without unanimous +2c EV
        (0.58, 0.55, -1.5, True, True),    # Healthy vol (0.55) with tolerable NetEV (-1.5c >= -4.0c) inside [$0.50, $0.65] executes
        (0.62, 0.58, 2.5, True, True),     # Avoids 0.52 collapse: $0.62 positive-EV Pure AI entry executes
    ],
)
def test_pure_ai_corridor_prophet_lowvol_guards_and_honest_model_telemetry(
    isolated_env, monkeypatch, ask, vol_pct, ev_yes, is_unanimous, expect_trade
):
    uid, user = _create_user(pure_ai_mode=1, gemini_every_interval_enabled=0)
    monkeypatch.delenv("PURE_AI_CORRIDOR_MAX", raising=False)
    ticker, _ = _setup_broadcaster_env(
        monkeypatch,
        isolated_env,
        user,
        spot=95040.0,
        strike=95000.0,
        yes_ask=ask,
        no_ask=round(1.0 - ask + 0.02, 2),
        vol_pct=vol_pct,
        forecast_side="YES",
    )

    real_model = "gemini-3.5-flash-lite (Lead) & gemini-3.5-flash-lite"
    monkeypatch.setattr(
        "backend.btc.gemini_15m_gate.get_or_create_master_decision",
        lambda **kw: {
            "direction": "YES",
            "decision": "APPROVE",
            "confidence": 74.0,
            "reason": "🎯 Lead Trader (gemini-3.5-flash-lite, YES 74%): Clean breakout above strike",
            "model": real_model,
            "is_unanimous": is_unanimous,
            "tier": 2,
            "timestamp": time.time(),
        },
    )
    monkeypatch.setattr(
        "backend.btc.prophet_engine.compute_prophet_fair_value",
        lambda **kw: {"ev_yes_cents": ev_yes, "ev_no_cents": -10.0, "p_prophet_yes_pct": 60.0, "p_prophet_no_pct": 40.0},
    )
    placed = []
    monkeypatch.setattr(
        sb.kalshi_trader,
        "place_order",
        lambda **kw: placed.append(kw) or {
            "success": True,
            "filled_price": ask,
            "count": 10,
            "client_order_id": f"ord-{uuid.uuid4().hex[:6]}",
            "total_cost": round(ask * 10, 2),
        },
    )

    executor = AutoExecutor()
    executor.asset = "BTC"
    executor.broadcast_trades = True
    executor._last_saas_eval_time = 0.0
    executor.evaluate_and_execute_saas_users()

    trades = TradeStore.get_recent_trades(uid)
    if expect_trade:
        assert len(placed) == 1
        assert len(trades) == 1
        tr = trades[0]
        assert tr["ticker"] == ticker
        # Verify telemetry stamps actual model identity, never hardcoded GEMINI_3_8_FLASH
        assert tr["model_choice"] == real_model
        assert "GEMINI_3_8_FLASH" not in str(tr["model_choice"])
        ml = json.loads(tr["ml_reasoning"])
        assert ml["model"] == real_model
        assert "gemini-3.5-flash-lite" in (tr.get("catalysts") or [""])[0]
    else:
        assert placed == []
        assert trades == []


def test_council_and_master_gate_reason_never_hardcode_38_flash_when_lite_runs(monkeypatch):
    dossier = _make_dossier(vol_pct=0.55)
    verdict = reconcile_council_verdicts(
        {"direction": "YES", "confidence": 72.0, "model": "gemini-3.5-flash-lite", "reason": "Higher lows", "available": True},
        {"direction": "YES", "confidence": 70.0, "model": "gemini-3.5-flash-lite", "reason": "Confirmed", "available": True},
        dossier,
        allow_pass=True,
    )
    assert "Gemini 3.8 Flash" not in verdict["reason"]
    assert "gemini-3.5-flash-lite" in verdict["reason"]
    assert "gemini-3.5-flash-lite" in verdict["model"]

    class _OkLiteResp:
        status_code = 200
        text = '{"direction":"YES","confidence":74,"reason":"VWAP reclaim","playbook":"TREND_EXPANSION"}'

        @staticmethod
        def json():
            return {"candidates": [{"content": {"parts": [{"text": _OkLiteResp.text}]}}]}

    gate._MODEL_COOLDOWN_UNTIL.clear()
    gate._KEY_COOLDOWN_UNTIL.clear()
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setattr(gate, "_load_env_gemini_keys", lambda: ["fake-lite-key"])
    monkeypatch.setattr(gate, "PRIMARY_GEMINI_KEYS", ["fake-lite-key"])
    monkeypatch.setattr("backend.btc.gemini_quota.order_keys", lambda keys, m: ["fake-lite-key"] if "lite" in str(m) else [])
    monkeypatch.setattr("backend.btc.gemini_quota.should_use_premium", lambda *a, **kw: (False, "exhausted"))
    monkeypatch.setattr("backend.btc.gemini_quota.record_success", lambda *a, **kw: None)
    monkeypatch.setattr("backend.btc.gemini_quota.mark_premium_spent", lambda *a, **kw: None)
    with patch("backend.btc.gemini_15m_gate.requests.post", return_value=_OkLiteResp()):
        dec = gate._call_gemini_master_decision(dossier, allow_pass=True)
    assert dec["model"] == "gemini-3.5-flash-lite"
    assert "Gemini 3.8 Flash" not in dec["reason"]
    assert "gemini-3.5-flash-lite" in dec["reason"]


def test_derive_forced_from_normal_decision_honors_wicks_and_spot_minus_strike():
    wick_no_dossier = {
        "contract": {"asset": "BTC", "current_spot": 67000.0, "strike_price": 67000.0},
        "price_action_and_indicators": {
            "candle_summary": {"upper_wick_pct": 50.0, "lower_wick_pct": 10.0, "indicators": {"rsi": 50.0}},
        },
    }
    res_u = gate._derive_forced_from_normal_decision({"direction": "PASS", "decision": "PASS"}, wick_no_dossier)
    assert res_u["direction"] == "NO"
    assert res_u["tier"] == 2

    wick_yes_dossier = {
        "contract": {"asset": "BTC", "current_spot": 67000.0, "strike_price": 67000.0},
        "price_action_and_indicators": {
            "candle_summary": {"upper_wick_pct": 10.0, "lower_wick_pct": 50.0, "indicators": {"rsi": 50.0}},
        },
    }
    res_l = gate._derive_forced_from_normal_decision({"direction": "PASS", "decision": "PASS"}, wick_yes_dossier)
    assert res_l["direction"] == "YES"
    assert res_l["tier"] == 2

    delta_no_dossier = {
        "contract": {"asset": "BTC", "current_spot": 0.0, "strike_price": 0.0},
        "delta_buffer_status": {"spot_minus_strike": -5.0},
    }
    res_d = gate._derive_forced_from_normal_decision({"direction": "PASS", "decision": "PASS"}, delta_no_dossier)
    assert res_d["direction"] == "NO"


def test_council_arbiter_lead_role_top_level_vol_pct_and_non_unanimous_extreme_rsi_veto():
    dossier = _make_dossier(spot=95100.0, strike=95000.0, vol_pct=None)
    dossier["raw_features"] = {}
    dossier["price_action_and_indicators"]["candle_summary"] = {"upper_wick_pct": 10.0, "lower_wick_pct": 10.0}
    dossier["price_action_and_indicators"]["indicators"]["vol_regime_percentile"] = 0.05

    verdict_low_vol = reconcile_council_verdicts(
        {"direction": "YES", "confidence": 72.0, "model": "gemini-3.5-flash-lite", "reason": "Setup", "available": True},
        {"direction": "PASS", "confidence": 50.0, "model": "claude", "available": True},
        dossier,
        allow_pass=True,
    )
    assert verdict_low_vol["direction"] == "PASS"
    assert verdict_low_vol["council"]["lead_trader"]["role"] == "Lead Tactical Trader (gemini-3.5-flash-lite)"
    assert "Gemini 3.8 Flash" not in verdict_low_vol["council"]["lead_trader"]["role"]

    # Non-unanimous counter-trend NO at RSI >= 70 must still be vetoed; unanimous NO+NO stays exempt
    ob_dossier = _make_dossier(spot=95100.0, strike=95000.0, vol_pct=0.55)
    ob_dossier["directional_confluence_score"] = {"score": -0.2}
    ob_dossier["price_action_and_indicators"]["indicators"].update({"rsi": 75.0, "cvd": 500.0, "bb_b_slope": -0.05})
    ob_dossier["realtime_taker_aggressor_cvd"] = {"cvd_5m": 500.0}
    verdict_div = reconcile_council_verdicts(
        {"direction": "NO", "confidence": 78.0, "model": "gemini-3.5-flash-lite", "reason": "Overbought", "available": True},
        {"direction": "PASS", "confidence": 50.0, "model": "claude", "available": True},
        ob_dossier,
        allow_pass=True,
    )
    assert verdict_div["direction"] == "PASS"

    verdict_unan = reconcile_council_verdicts(
        {"direction": "NO", "confidence": 78.0, "model": "gemini-3.5-flash-lite", "reason": "Overbought", "available": True},
        {"direction": "NO", "confidence": 75.0, "model": "claude", "available": True},
        ob_dossier,
        allow_pass=True,
    )
    assert verdict_unan["direction"] == "NO"


def test_ai_structural_stop_resilient_ask_and_settler_defers_spot_blind_sl(isolated_env, monkeypatch):
    trade = {
        "id": "spot-blind-sl-1",
        "asset": "BTC",
        "side": "no",
        "direction": "NO",
        "entry_price": 0.50,
        "count": 10,
        "pure_ai_mode": True,
    }
    # Resilient ask keeps mid at 0.25 (-50% mid loss < 55%) despite bid=0.10 (-80% bid loss)
    res_w1 = evaluate_ai_dynamic_exits(
        trade=trade,
        current_bid=0.10,
        current_ask=0.40,
        spot_price=0.0,
        strike_price=0.0,
        seconds_left=400,
        asset="BTC",
        max_seen_bid=0.50,
        trade_age_seconds=120.0,
    )
    assert res_w1["should_close"] is False
    assert trade["ai_sl_wick_count"] == 1

    # End-to-end settler: spot-blind trade with sl_enabled=True & ai_dynamic_exits_enabled=True defers to static STOP_LOSS
    uid, user = _create_user(pure_ai_mode=0, trading_mode="PAPER")
    conn = models.get_db_connection()
    try:
        conn.execute(
            "UPDATE users SET stop_loss_enabled = 1, stop_loss_pct = 60.0, ai_dynamic_exits_enabled = 1, take_profit_enabled = 0 WHERE id = ?",
            (uid,),
        )
        conn.commit()
    finally:
        conn.close()
    user.update({"stop_loss_enabled": 1, "stop_loss_pct": 60.0, "ai_dynamic_exits_enabled": 1, "take_profit_enabled": 0})

    now = datetime.now(timezone.utc)
    exp_iso = (now + timedelta(seconds=400)).isoformat()
    ticker = "KXBTC15M-SPOTBLIND-00"
    TradeStore.insert_trade(uid, {
        "id": "spotblind-settle-1",
        "ticker": ticker,
        "asset": "BTC",
        "side": "NO",
        "direction": "NO",
        "entry_price": 0.50,
        "count": 10,
        "cost": 5.0,
        "mode": "PAPER",
        "trade_mode": "PAPER",
        "timestamp": (now - timedelta(seconds=120)).isoformat(),
        "status": "OPEN",
        "max_seen_bid": 0.50,
        "min_seen_bid": 0.50,
        "ai_sl_wick_count": 1,
    })

    # Mid = (0.10 + 0.40)/2 = 0.25 -> 50% mid loss < 60% SL -> static SL logs 1-sec bid wick, does NOT fire AI_STRUCTURAL_STOP
    fake_market = {
        "ticker": ticker,
        "status": "active",
        "yes_bid": 0.60,
        "yes_ask": 0.90,
        "no_bid": 0.10,
        "no_ask": 0.40,
        "close_time": exp_iso,
        "expiration_time": exp_iso,
        "close_epoch_ms": int((now.timestamp() + 400) * 1000),
    }
    with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
         patch("backend.saas_settler.get_kalshi_15m_market", return_value=fake_market), \
         patch("backend.saas_settler.settle_incubator_trades_async"), \
         patch("backend.btc.market_results.market_close_epoch", return_value=now.timestamp() + 400), \
         patch("backend.btc.data_fetcher.get_btc_ticker", return_value={"price": 0.0}):
        settler.settle_saas_trades(blocking=True)

    open_after = TradeStore.get_open_trades(uid)
    assert len(open_after) == 1
    assert open_after[0].get("sl_low_bid_count", 0) == 1


def test_settler_breakeven_shield_fresh_quote_accepts_min_profit_bid_above_8c(isolated_env, monkeypatch):
    import backend.btc.auto_executor.remediations as remediations
    uid, user = _create_user(pure_ai_mode=1, trading_mode="PAPER")
    monkeypatch.setattr(settler, "PAPER_LATENCY_TAX_DOLLARS", 0.08)
    monkeypatch.setattr(remediations, "PAPER_LATENCY_TAX_DOLLARS", 0.08)
    now = datetime.now(timezone.utc)
    exp_iso = (now + timedelta(seconds=400)).isoformat()
    ticker = "KXBTC15M-SHIELD-MINPROF"
    TradeStore.insert_trade(uid, {
        "id": "shield-minprof-1",
        "ticker": ticker,
        "asset": "BTC",
        "side": "YES",
        "direction": "YES",
        "entry_price": 0.50,
        "count": 1,
        "cost": 0.50,
        "mode": "PAPER",
        "trade_mode": "PAPER",
        "pure_ai_mode": 1,
        "timestamp": (now - timedelta(seconds=240)).isoformat(),
        "status": "OPEN",
        "max_seen_bid": 0.75,
        "min_seen_bid": 0.50,
    })
    min_req = get_min_profitable_bid(0.50, count=1, latency_tax_dollars=0.08)
    assert min_req > 0.58  # Strictly exceeds entry + 0.08 due to 0.08 tax + fees

    # First verify evaluate_mid_peak_harvester directly at latency_tax_dollars=0.08 with peak $0.75 (+$0.25 -> BREAKEVEN_SHIELD)
    ev = evaluate_mid_peak_harvester(0.50, min_req, 0.75, is_solid_itm=False, count=1, latency_tax_dollars=0.08)
    assert ev is not None and "BREAKEVEN_SHIELD" in ev["reason"]

    # Fresh quote holds min_req (> entry + 0.08, strictly net profitable): settler must confirm and close
    req_ask = round(min(0.99, min_req + 0.02), 2)
    fake_market = {
        "ticker": ticker,
        "status": "active",
        "yes_bid": min_req,
        "yes_ask": req_ask,
        "no_bid": round(max(0.01, 1.0 - req_ask), 2),
        "no_ask": round(max(0.01, 1.0 - min_req), 2),
        "close_time": exp_iso,
        "expiration_time": exp_iso,
        "close_epoch_ms": int((now.timestamp() + 400) * 1000),
        "price": 95100.0,
    }
    fresh_q = {
        "success": True,
        "ticker": ticker,
        "yes_bid": min_req,
        "yes_ask": req_ask,
        "no_bid": round(max(0.01, 1.0 - req_ask), 2),
        "no_ask": round(max(0.01, 1.0 - min_req), 2),
    }
    with patch("backend.saas_settler.get_all_active_users", return_value=[user]), \
         patch("backend.saas_settler.get_kalshi_15m_market", return_value=fake_market), \
         patch("backend.saas_settler._fresh_quote", return_value=fresh_q), \
         patch("backend.btc.kalshi_trader.paper_exit_price", return_value=min_req), \
         patch("backend.saas_settler.credit_user_paper_balance"), \
         patch("backend.saas_settler.settle_incubator_trades_async"), \
         patch("backend.btc.market_results.market_close_epoch", return_value=now.timestamp() + 400), \
         patch("backend.btc.data_fetcher.get_btc_ticker", return_value={"price": 95100.0}):
        settler.settle_saas_trades(blocking=True)

    assert TradeStore.get_open_trades(uid) == []
    closed = TradeStore.get_recent_trades(uid)
    assert len(closed) == 1
    assert "BREAKEVEN_SHIELD" in (closed[0].get("exit_reason") or closed[0].get("close_reason") or "")


def test_compute_selective_risk_budget_custom_price_floor_vs_default():
    from backend.btc.auto_executor.remediations import compute_selective_risk_budget

    default_res = compute_selective_risk_budget(25.0, "BTC", "YES", 0.48, confidence=75.0, dc_score=2.0, cvd_acceleration=50.0, vol_percentile=0.6)
    assert default_res["allowed"] is True

    strict_res = compute_selective_risk_budget(25.0, "BTC", "YES", 0.48, confidence=75.0, dc_score=2.0, cvd_acceleration=50.0, vol_percentile=0.6, price_floor=0.50)
    assert strict_res["allowed"] is False
    assert "SUB_50C_FLOOR" in strict_res["block_reason"]


def test_broadcaster_one_shot_ai_passes_allow_pass_false_and_consumes_flag(isolated_env, monkeypatch):
    uid, user = _create_user(pure_ai_mode=0, gemini_every_interval_enabled=0)
    conn = models.get_db_connection()
    try:
        conn.execute("UPDATE users SET one_shot_ai = 1 WHERE id = ?", (uid,))
        conn.commit()
    finally:
        conn.close()
    user["one_shot_ai"] = 1
    ticker, _ = _setup_broadcaster_env(monkeypatch, isolated_env, user, spot=95020.0, strike=95000.0, yes_ask=0.54, vol_pct=0.55, sec_left=890)

    captured_kwargs = []
    monkeypatch.setattr(
        "backend.btc.gemini_15m_gate.get_or_create_master_decision",
        lambda **kw: captured_kwargs.append(kw) or {
            "direction": "YES",
            "decision": "APPROVE",
            "confidence": 72.0,
            "reason": "One shot AI signal",
            "model": "gemini-3.5-flash-lite",
            "timestamp": time.time(),
        },
    )
    placed = []
    monkeypatch.setattr(
        sb.kalshi_trader,
        "place_order",
        lambda **kw: placed.append(kw) or {"success": True, "filled_price": 0.54, "count": 10, "client_order_id": "ord-1shot", "total_cost": 5.40},
    )
    monkeypatch.setattr(
        "backend.btc.prophet_engine.compute_prophet_fair_value",
        lambda **kw: {"ev_yes_cents": 2.5, "ev_no_cents": -3.0, "p_prophet_yes_pct": 56.0, "p_prophet_no_pct": 44.0},
    )

    executor = AutoExecutor()
    executor.asset = "BTC"
    executor.broadcast_trades = True
    executor._last_saas_eval_time = 0.0
    executor.evaluate_and_execute_saas_users()

    assert len(captured_kwargs) == 1
    assert captured_kwargs[0]["allow_pass"] is False
    assert len(placed) == 1
    assert placed[0]["ticker"] == ticker
    row = models.get_user_by_id(uid)
    assert int(row["one_shot_ai"]) == 0
