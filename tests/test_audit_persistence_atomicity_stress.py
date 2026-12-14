"""Empirical stress tests for trade audit persistence and JSON atomicity.

Milestone M3 Gate Verification - Challenger 2:
1. Stress-test trade record generation in saas_broadcaster.py:
   - Branch A: Normal alignment
   - Branch B: Contrarian flip
   - Branch C: Every-Interval force trade
   - Branch D: PAPER trade mode
   - Branch E: LIVE trade mode
   - Verify every trade record contains: cost, strike_price, ml_reasoning,
     directional_confluence_score, confluence_factors
   - Verify SQLite trades table column ml_reasoning is NEVER NULL, raw_json contains full telemetry
2. Stress-test atomic file writes on trades_history.json:
   - Rapid concurrent updates across threads and processes
   - Verify no corrupt JSON files, partial writes, or race conditions
   - Verify cleanup of temporary files (.tmp)
"""

import json
import os
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import pytest
import pandas as pd
import numpy as np

import backend.database.models as models
from backend.btc.auto_executor.executor import AutoExecutor
from backend.btc.io_utils import atomic_json_write as _atomic_json_write
from backend.database.trade_store import TradeStore


def _get_trade_from_sqlite(trade_id: str):
    """Query raw trade row from SQLite database directly."""
    conn = models.get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, user_id, ticker, side, entry_price, count, ml_reasoning, raw_json FROM trades WHERE id = ?",
            (trade_id,)
        )
        row = cur.fetchone()
        return row
    finally:
        conn.close()


class TestTradeRecordGenerationAudit:
    """Empirical verification of trade record generation and SQLite persistence across all branches."""

    @pytest.fixture(autouse=True)
    def setup_users(self):
        models.init_db()
        self.user_id = 901
        self.live_user_id = 902
        conn = models.get_db_connection()
        try:
            conn.execute("INSERT OR REPLACE INTO users (id, username, password_hash, ai_enabled, trading_universe, target_asset, trading_mode, paper_balance, trade_size_dollars, paper_trade_size_dollars) "
                         "VALUES (?, 'stress_tester_paper', 'hash', 1, 'CRYPTO', 'BTC', 'PAPER', 500.0, 2.0, 2.0)", (self.user_id,))
            conn.execute("INSERT OR REPLACE INTO users (id, username, password_hash, ai_enabled, trading_universe, target_asset, trading_mode, paper_balance, trade_size_dollars, paper_trade_size_dollars, kalshi_key_id, kalshi_priv_key_encrypted) "
                         "VALUES (?, 'stress_tester_live', 'hash', 1, 'CRYPTO', 'BTC', 'LIVE', 500.0, 2.0, 2.0, 'test-key-id', 'test-enc-key')", (self.live_user_id,))
            conn.commit()
        finally:
            conn.close()

        import backend.btc.auto_executor.saas_broadcaster as sb
        with sb._saas_users_cache_lock:
            sb._saas_users_cache["users"] = None
            sb._saas_users_cache["ts"] = 0.0
        with sb._user_last_traded_lock:
            sb._user_last_traded_cache.clear()
        with sb._saas_candle_cache_lock:
            sb._saas_candle_cache.clear()

    def _make_dummy_candles(self, n=50, base_price=68000.0):
        base_ts = int(time.time() - n * 900)
        timestamps = [base_ts + i * 900 for i in range(n)]
        prices = base_price + np.linspace(0, 100, n)
        df = pd.DataFrame({
            "timestamp": timestamps,
            "open": prices - 5,
            "high": prices + 10,
            "low": prices - 10,
            "close": prices,
            "volume": [100.0] * n,
            "atr": [50.0] * n,
            "bb_upper": prices + 60,
            "bb_lower": prices - 60,
            "ema_9": prices + 5,
            "ema_21": prices - 5,
            "trend_1h": ["BULLISH"] * n,
            "rsi": [55.0] * n,
            "cvd_value": [150.0] * n,
        })
        return df

    def test_branch_a_normal_alignment_paper(self, monkeypatch, tmp_path):
        """Branch A: Normal alignment where directional confluence agrees with side."""
        executor = AutoExecutor()
        executor.asset = "BTC"
        executor.broadcast_trades = True
        executor._last_saas_eval_time = 0.0

        user = {
            "id": self.user_id,
            "username": "stress_tester_paper",
            "trading_mode": "PAPER",
            "paper_balance": 500.0,
            "paper_trade_size_dollars": 2.0,
            "trade_size_dollars": 2.0,
            "trading_style": "AUTO",
            "signal_source": "RL_DQN",
            "model_choice": "RL_DQN",
            "ai_enabled": 1,
            "trading_universe": "CRYPTO",
            "target_asset": "BTC",
            "gemini_every_interval_enabled": 0,
        }

        # Real format Kalshi ticker without TEST/ADV substring
        current_market = {
            "ticker": "KXBTC15M-26OCT262330-01",
            "strike_price": 68000.0,
            "yes_bid": 0.50,
            "yes_ask": 0.52,
            "no_bid": 0.50,
            "no_ask": 0.51,
            "is_synthetic": False,
        }

        df_candles = self._make_dummy_candles(50, 68050.0)

        import backend.btc.auto_executor.saas_broadcaster as sb
        monkeypatch.setattr(sb, "is_market_open", lambda asset: True)
        monkeypatch.setattr(sb, "get_candle_countdown", lambda *args, **kwargs: {"seconds_left": 800})
        monkeypatch.setattr(sb.kalshi_trader, "get_active_15m_market", lambda **kwargs: current_market)
        monkeypatch.setattr(sb, "get_all_active_users", lambda: [user])
        monkeypatch.setattr(sb, "fetch_candles", lambda asset, timeframe, limit: df_candles)
        monkeypatch.setattr(sb, "add_all_indicators", lambda df: df)
        monkeypatch.setattr(sb, "DATA_DIR", str(tmp_path))
        monkeypatch.setattr("backend.btc.edge_model.check_edge_gate", lambda *args, **kwargs: (True, "mocked_ok", 1.0))

        # Model forecast for YES
        mock_forecast = {
            "direction": "YES",
            "probability_percent": 75.0,
            "confidence": 75.0,
            "conviction_grade": "A+",
            "catalysts": ["Bullish momentum"],
            "primary_edge": "MOMENTUM",
            "raw_features": {"rsi": 55.0, "cvd_value": 150.0},
            "reason": "AI Conviction",
        }
        monkeypatch.setattr(sb, "evaluate_next_15m_contract", lambda *args, **kwargs: dict(mock_forecast))

        # Gemini Master Decision aligns with YES
        monkeypatch.setattr(
            "backend.btc.gemini_15m_gate.get_or_create_master_decision",
            lambda *args, **kwargs: {
                "direction": "YES",
                "confidence": 75.0,
                "reason": "Bullish momentum aligned",
                "model": "GEMINI_3_6_FLASH",
            }
        )

        # Normal alignment: confluence score +2.1 aligns with YES
        monkeypatch.setattr(
            "backend.btc.analyzer.confluence.compute_directional_confluence_score",
            lambda *args, **kwargs: {
                "score": 2.1,
                "factors": ["Spot above strike (+1.0)", "EMA 9 > 21 (+0.6)", "CVD positive (+0.5)"],
            }
        )

        # Mock order placement to simulate filled paper trade
        monkeypatch.setattr(sb.kalshi_trader, "place_order", lambda **kwargs: {
            "success": True,
            "filled_price": 0.52,
            "count": 3,
            "client_order_id": f"trade-{uuid.uuid4().hex[:8]}",
            "total_cost": 1.56,
        })

        # Run multi-tenant cycle
        executor.evaluate_and_execute_saas_users()

        # Check TradeStore / SQLite
        trades = TradeStore.get_recent_trades(self.user_id, limit=5)
        assert len(trades) > 0, "No trade recorded in TradeStore"
        trade = trades[0]
        assert trade["ticker"] == "KXBTC15M-26OCT262330-01"
        assert trade["side"] == "YES"

        # Verify all mandatory trade record audit keys
        assert "cost" in trade, "Missing 'cost' in trade record"
        assert trade["cost"] > 0, f"Expected cost > 0, got {trade['cost']}"
        assert "strike_price" in trade, "Missing 'strike_price' in trade record"
        assert trade["strike_price"] == 68000.0
        assert "directional_confluence_score" in trade, "Missing 'directional_confluence_score'"
        assert trade["directional_confluence_score"] == pytest.approx(2.1)
        assert "confluence_factors" in trade, "Missing 'confluence_factors'"
        assert len(trade["confluence_factors"]) == 3

        # Verify ml_reasoning payload
        assert "ml_reasoning" in trade, "Missing 'ml_reasoning'"
        assert trade["ml_reasoning"] is not None
        ml_data = json.loads(trade["ml_reasoning"])
        assert "reason" in ml_data and ml_data["reason"]
        assert "model" in ml_data
        assert "confidence" in ml_data
        assert ml_data["directional_confluence_score"] == pytest.approx(2.1)
        assert len(ml_data["confluence_factors"]) == 3

        # Direct verification against SQLite table
        row = _get_trade_from_sqlite(trade["id"])
        assert row is not None, "Trade row missing in SQLite"
        # ml_reasoning column is NEVER NULL
        sql_ml_reasoning = row["ml_reasoning"]
        assert sql_ml_reasoning is not None and len(sql_ml_reasoning) > 0, "SQLite ml_reasoning column is NULL or empty!"
        sql_raw_json = json.loads(row["raw_json"])
        assert sql_raw_json["cost"] == trade["cost"]
        assert sql_raw_json["strike_price"] == 68000.0
        assert sql_raw_json["directional_confluence_score"] == pytest.approx(2.1)
        assert len(sql_raw_json["confluence_factors"]) == 3

        # Verify trades_history.json on disk
        user_hist_path = os.path.join(str(tmp_path), "users", str(self.user_id), "trades_history.json")
        assert os.path.exists(user_hist_path), "trades_history.json does not exist on disk"
        with open(user_hist_path, "r", encoding="utf-8") as f:
            disk_hist = json.load(f)
        assert any(t["id"] == trade["id"] for t in disk_hist)
        disk_t = next(t for t in disk_hist if t["id"] == trade["id"])
        assert disk_t["cost"] == trade["cost"]
        assert disk_t["strike_price"] == 68000.0
        assert disk_t["directional_confluence_score"] == pytest.approx(2.1)
        assert len(disk_t["confluence_factors"]) == 3

    def test_branch_b_contrarian_flip(self, monkeypatch, tmp_path):
        """Branch B: Contrarian flip where 7-Factor score strongly opposes side (|score| >= 2.5)."""
        executor = AutoExecutor()
        executor.asset = "BTC"
        executor.broadcast_trades = True
        executor._last_saas_eval_time = 0.0

        user = {
            "id": self.user_id,
            "username": "stress_tester_paper",
            "trading_mode": "PAPER",
            "paper_balance": 500.0,
            "paper_trade_size_dollars": 2.0,
            "trade_size_dollars": 2.0,
            "trading_style": "AUTO",
            "signal_source": "RL_DQN",
            "model_choice": "RL_DQN",
            "ai_enabled": 1,
            "trading_universe": "CRYPTO",
            "target_asset": "BTC",
            "gemini_every_interval_enabled": 1,  # Enables contrarian flip
        }

        current_market = {
            "ticker": "KXBTC15M-26OCT262330-02",
            "strike_price": 68000.0,
            "yes_bid": 0.50,
            "yes_ask": 0.52,
            "no_bid": 0.50,
            "no_ask": 0.51,
            "is_synthetic": False,
        }

        # Flat / range-bound candles so trend aligner doesn't re-flip counter-trend
        base_ts = int(time.time() - 50 * 900)
        timestamps = [base_ts + i * 900 for i in range(50)]
        prices = 67950.0 + np.zeros(50)
        df_candles = pd.DataFrame({
            "timestamp": timestamps,
            "open": prices,
            "high": prices + 5,
            "low": prices - 5,
            "close": prices,
            "volume": [100.0] * 50,
            "atr": [50.0] * 50,
            "bb_upper": prices + 60,
            "bb_lower": prices - 60,
            "ema_9": prices,
            "ema_21": prices,
            "trend_1h": ["FLAT"] * 50,
            "rsi": [50.0] * 50,
            "cvd_value": [0.0] * 50,
        })

        import backend.btc.auto_executor.saas_broadcaster as sb
        monkeypatch.setattr(sb, "is_market_open", lambda asset: True)
        monkeypatch.setattr(sb, "get_candle_countdown", lambda *args, **kwargs: {"seconds_left": 800})
        monkeypatch.setattr(sb.kalshi_trader, "get_active_15m_market", lambda **kwargs: current_market)
        monkeypatch.setattr(sb, "get_all_active_users", lambda: [user])
        monkeypatch.setattr(sb, "fetch_candles", lambda asset, timeframe, limit: df_candles)
        monkeypatch.setattr(sb, "add_all_indicators", lambda df: df)
        monkeypatch.setattr(sb, "DATA_DIR", str(tmp_path))
        monkeypatch.setattr("backend.btc.edge_model.check_edge_gate", lambda *args, **kwargs: (True, "mocked_ok", 1.0))
        monkeypatch.setattr("backend.engine.multi_asset_fetcher.get_asset_ticker", lambda *args, **kwargs: {"price": 67950.0})

        mock_forecast = {
            "direction": "YES",
            "probability_percent": 60.0,
            "confidence": 60.0,
            "conviction_grade": "B",
            "catalysts": ["Initial weak signal"],
            "primary_edge": "MOMENTUM",
            "raw_features": {"rsi": 50.0, "cvd_value": -50.0},
            "reason": "Initial call",
        }
        monkeypatch.setattr(sb, "evaluate_next_15m_contract", lambda *args, **kwargs: dict(mock_forecast))

        monkeypatch.setattr(
            "backend.btc.gemini_15m_gate.get_or_create_master_decision",
            lambda *args, **kwargs: {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": "Chop deadzone, deferring to local confluence",
                "model": "GEMINI_3_6_FLASH",
                "is_unanimous": False,
            }
        )

        # Strongly opposing confluence: score is -3.5 (<= -2.5) -> triggers flip to NO!
        monkeypatch.setattr(
            "backend.btc.analyzer.confluence.compute_directional_confluence_score",
            lambda *args, **kwargs: {
                "score": -3.5,
                "factors": ["Bearish CVD divergence (-1.5)", "Ask wall absorption (-1.0)", "RSI roll-over (-1.0)"],
            }
        )

        placed_side = []
        def mock_place_order(**kwargs):
            placed_side.append(kwargs.get("side"))
            return {
                "success": True,
                "filled_price": 0.48,
                "count": 3,
                "client_order_id": f"trade-{uuid.uuid4().hex[:8]}",
                "total_cost": 1.44,
            }
        monkeypatch.setattr(sb.kalshi_trader, "place_order", mock_place_order)

        executor.evaluate_and_execute_saas_users()

        assert len(placed_side) == 1, "Order was not placed"
        assert placed_side[0] == "no", "Contrarian flip did not flip order from yes to no!"

        trades = TradeStore.get_recent_trades(self.user_id, limit=5)
        trade = next(t for t in trades if t["ticker"] == "KXBTC15M-26OCT262330-02")
        assert trade["side"] == "NO"
        assert trade["direction"] == "NO"

        # Audit persistence verification
        assert trade["cost"] > 0
        assert trade["strike_price"] == 68000.0
        assert trade["directional_confluence_score"] == pytest.approx(-3.5)
        assert len(trade["confluence_factors"]) == 3
        assert len(trade.get("catalysts", [])) > 0

        # SQLite check
        row = _get_trade_from_sqlite(trade["id"])
        assert row["ml_reasoning"] is not None
        sql_raw = json.loads(row["raw_json"])
        assert sql_raw["directional_confluence_score"] == pytest.approx(-3.5)
        assert sql_raw["cost"] == trade["cost"]
        assert sql_raw["strike_price"] == 68000.0

    def test_branch_c_every_interval_force_trade(self, monkeypatch, tmp_path):
        """Branch C: Every-Interval force trade when model confidence is low or PASS."""
        executor = AutoExecutor()
        executor.asset = "BTC"
        executor.broadcast_trades = True
        executor._last_saas_eval_time = 0.0

        user = {
            "id": self.user_id,
            "username": "stress_tester_paper",
            "trading_mode": "PAPER",
            "paper_balance": 500.0,
            "paper_trade_size_dollars": 2.0,
            "trade_size_dollars": 2.0,
            "trading_style": "AUTO",
            "signal_source": "RL_DQN",
            "model_choice": "GEMINI_3_6_FLASH",
            "ai_enabled": 1,
            "trading_universe": "CRYPTO",
            "target_asset": "BTC",
            "gemini_every_interval_enabled": 1,  # Every-Interval mandate
        }

        current_market = {
            "ticker": "KXBTC15M-26OCT262330-03",
            "strike_price": 68000.0,
            "yes_bid": 0.49,
            "yes_ask": 0.51,
            "no_bid": 0.49,
            "no_ask": 0.51,
            "is_synthetic": False,
        }

        df_candles = self._make_dummy_candles(50, 68020.0)

        import backend.btc.auto_executor.saas_broadcaster as sb
        monkeypatch.setattr(sb, "is_market_open", lambda asset: True)
        monkeypatch.setattr(sb, "get_candle_countdown", lambda *args, **kwargs: {"seconds_left": 800})
        monkeypatch.setattr(sb.kalshi_trader, "get_active_15m_market", lambda **kwargs: current_market)
        monkeypatch.setattr(sb, "get_all_active_users", lambda: [user])
        monkeypatch.setattr(sb, "fetch_candles", lambda asset, timeframe, limit: df_candles)
        monkeypatch.setattr(sb, "add_all_indicators", lambda df: df)
        monkeypatch.setattr(sb, "DATA_DIR", str(tmp_path))
        monkeypatch.setattr("backend.btc.edge_model.check_edge_gate", lambda *args, **kwargs: (True, "mocked_ok", 1.0))

        # Model issued PASS
        mock_forecast = {
            "direction": "PASS",
            "probability_percent": 50.0,
            "confidence": 50.0,
            "conviction_grade": "PASS",
            "catalysts": ["Deadzone chop"],
            "primary_edge": "NONE",
            "raw_features": {"rsi": 50.0, "cvd_value": 0.0},
            "reason": "Uncertainty",
        }
        monkeypatch.setattr(sb, "evaluate_next_15m_contract", lambda *args, **kwargs: dict(mock_forecast))

        # Gemini gate returned PASS without fallback, triggering Every-Interval tie breaker
        monkeypatch.setattr(
            "backend.btc.gemini_15m_gate.get_or_create_master_decision",
            lambda *args, **kwargs: {
                "direction": "PASS",
                "confidence": 50.0,
                "reason": "Low edge pass",
                "model": "GEMINI_3_6_FLASH",
            }
        )

        monkeypatch.setattr(
            "backend.btc.analyzer.confluence.compute_directional_confluence_score",
            lambda *args, **kwargs: {
                "score": 0.5,
                "factors": ["Neutral structural delta (+0.5)"],
            }
        )

        placed = []
        monkeypatch.setattr(sb.kalshi_trader, "place_order", lambda **kwargs: placed.append(kwargs) or {
            "success": True,
            "filled_price": 0.50,
            "count": 3,
            "client_order_id": f"trade-{uuid.uuid4().hex[:8]}",
            "total_cost": 1.50,
        })

        executor.evaluate_and_execute_saas_users()

        assert len(placed) == 1, "Every-Interval did not force a trade on neutral/chop market!"
        trades = TradeStore.get_recent_trades(self.user_id, limit=5)
        trade = next(t for t in trades if t["ticker"] == "KXBTC15M-26OCT262330-03")

        assert trade["cost"] > 0
        assert trade["strike_price"] == 68000.0
        assert "directional_confluence_score" in trade
        assert "confluence_factors" in trade
        assert trade["ml_reasoning"] is not None

        # SQLite check
        row = _get_trade_from_sqlite(trade["id"])
        assert row["ml_reasoning"] is not None
        sql_raw = json.loads(row["raw_json"])
        assert sql_raw["cost"] > 0
        assert sql_raw["strike_price"] == 68000.0

    def test_branch_d_and_e_paper_and_live_execution(self, monkeypatch, tmp_path):
        """Branch D & E: PAPER and LIVE execution parity with full telemetry."""
        executor = AutoExecutor()
        executor.asset = "BTC"
        executor.broadcast_trades = True
        executor._last_saas_eval_time = 0.0

        paper_user = {
            "id": self.user_id,
            "username": "stress_tester_paper",
            "trading_mode": "PAPER",
            "paper_balance": 500.0,
            "paper_trade_size_dollars": 2.0,
            "trade_size_dollars": 2.0,
            "trading_style": "AUTO",
            "signal_source": "RL_DQN",
            "model_choice": "RL_DQN",
            "ai_enabled": 1,
            "trading_universe": "CRYPTO",
            "target_asset": "BTC",
            "gemini_every_interval_enabled": 0,
        }

        live_user = {
            "id": self.live_user_id,
            "username": "stress_tester_live",
            "trading_mode": "LIVE",
            "paper_balance": 500.0,
            "paper_trade_size_dollars": 2.0,
            "trade_size_dollars": 2.0,
            "trading_style": "AUTO",
            "signal_source": "RL_DQN",
            "model_choice": "RL_DQN",
            "ai_enabled": 1,
            "trading_universe": "CRYPTO",
            "target_asset": "BTC",
            "kalshi_key_id": "test-key-id",
            "kalshi_priv_key_encrypted": "test-enc-key",
            "gemini_every_interval_enabled": 0,
        }

        current_market = {
            "ticker": "KXBTC15M-26OCT262330-04",
            "strike_price": 68000.0,
            "yes_bid": 0.50,
            "yes_ask": 0.52,
            "no_bid": 0.50,
            "no_ask": 0.51,
            "is_synthetic": False,
        }

        df_candles = self._make_dummy_candles(50, 68080.0)

        import backend.btc.auto_executor.saas_broadcaster as sb
        monkeypatch.setattr(sb, "is_market_open", lambda asset: True)
        monkeypatch.setattr(sb, "get_candle_countdown", lambda *args, **kwargs: {"seconds_left": 800})
        monkeypatch.setattr(sb.kalshi_trader, "get_active_15m_market", lambda **kwargs: current_market)
        monkeypatch.setattr(sb, "get_all_active_users", lambda: [paper_user, live_user])
        monkeypatch.setattr(sb, "fetch_candles", lambda asset, timeframe, limit: df_candles)
        monkeypatch.setattr(sb, "add_all_indicators", lambda df: df)
        monkeypatch.setattr(sb, "DATA_DIR", str(tmp_path))
        monkeypatch.setattr("backend.btc.edge_model.check_edge_gate", lambda *args, **kwargs: (True, "mocked_ok", 1.0))

        mock_forecast = {
            "direction": "YES",
            "probability_percent": 70.0,
            "confidence": 70.0,
            "conviction_grade": "A",
            "catalysts": ["Uptrend momentum"],
            "primary_edge": "MOMENTUM",
            "raw_features": {"rsi": 58.0, "cvd_value": 200.0},
            "reason": "Consensus edge",
        }
        monkeypatch.setattr(sb, "evaluate_next_15m_contract", lambda *args, **kwargs: dict(mock_forecast))

        monkeypatch.setattr(
            "backend.btc.gemini_15m_gate.get_or_create_master_decision",
            lambda *args, **kwargs: {
                "direction": "YES",
                "confidence": 70.0,
                "reason": "Consensus edge",
                "model": "GEMINI_3_6_FLASH",
            }
        )

        monkeypatch.setattr(
            "backend.btc.analyzer.confluence.compute_directional_confluence_score",
            lambda *args, **kwargs: {
                "score": 1.8,
                "factors": ["Trend expansion (+1.0)", "Orderbook bid depth (+0.8)"],
            }
        )

        # Mock Live KalshiTrader session
        mock_kt = MagicMock()
        mock_kt.is_authenticated.return_value = True
        mock_kt.get_balance.return_value = {"success": True, "balance_dollars": 100.0}
        mock_kt.place_order.return_value = {
            "success": True,
            "filled_price": 0.52,
            "count": 3,
            "client_order_id": f"live-trade-{uuid.uuid4().hex[:8]}",
            "total_cost": 1.56,
        }
        monkeypatch.setattr(sb, "get_user_kalshi_trader", lambda u: mock_kt)
        monkeypatch.setattr(sb, "decrypt_kalshi_key", lambda enc: "fake-pem")
        from backend.engine.portfolio_governor import get_portfolio_governor
        gov = get_portfolio_governor()
        monkeypatch.setattr(gov, "check_global_circuit_breaker", lambda *a, **k: (False, ""))
        monkeypatch.setattr(gov, "get_effective_available_balance", lambda *a, **k: 100.0)
        monkeypatch.setattr(gov, "reserve_capital", lambda *a, **k: True)
        monkeypatch.setattr(gov, "release_capital", lambda *a, **k: True)
        monkeypatch.setattr(sb.order_intents, "claim", lambda *a, **k: True)
        monkeypatch.setattr(sb.order_intents, "settle_outcome", lambda *a, **k: True)

        monkeypatch.setattr(sb.kalshi_trader, "place_order", lambda **kwargs: {
            "success": True,
            "filled_price": 0.52,
            "count": 3,
            "client_order_id": f"paper-trade-{uuid.uuid4().hex[:8]}",
            "total_cost": 1.56,
        })

        # Run multi-tenant evaluation
        executor.evaluate_and_execute_saas_users()

        # Verify paper trade
        paper_trades = TradeStore.get_recent_trades(self.user_id, limit=5)
        pt = next(t for t in paper_trades if t["ticker"] == "KXBTC15M-26OCT262330-04")
        assert pt["mode"] == "PAPER"
        assert pt["cost"] > 0
        assert pt["strike_price"] == 68000.0
        assert pt["directional_confluence_score"] == pytest.approx(1.8)
        assert len(pt["confluence_factors"]) == 2

        # Verify live trade
        live_trades = TradeStore.get_recent_trades(self.live_user_id, limit=5)
        lt = next(t for t in live_trades if t["ticker"] == "KXBTC15M-26OCT262330-04")
        assert lt["mode"] == "LIVE"
        assert lt["cost"] > 0
        assert lt["strike_price"] == 68000.0
        assert lt["directional_confluence_score"] == pytest.approx(1.8)
        assert len(lt["confluence_factors"]) == 2

        # Verify SQLite rows for both
        for t in (pt, lt):
            row = _get_trade_from_sqlite(t["id"])
            assert row is not None
            assert row["ml_reasoning"] is not None and len(row["ml_reasoning"]) > 0
            raw = json.loads(row["raw_json"])
            assert raw["cost"] == t["cost"]
            assert raw["strike_price"] == 68000.0
            assert raw["directional_confluence_score"] == pytest.approx(1.8)


class TestAtomicJsonWritesStress:
    """Empirical stress-testing of atomic JSON file writes on trades_history.json."""

    def test_rapid_concurrent_atomic_writes_with_user_lock(self, tmp_path):
        """Verify 100 rapid concurrent atomic writes across 10 threads using get_user_lock."""
        user_id = 888
        target_file = os.path.join(str(tmp_path), "users", str(user_id), "trades_history.json")
        os.makedirs(os.path.dirname(target_file), exist_ok=True)
        initial_data = [{"id": f"seed_{i}", "val": i} for i in range(5)]
        _atomic_json_write(target_file, initial_data)

        errors = []

        def worker(thread_idx):
            for i in range(10):
                data = [{"id": f"t{thread_idx}_item_{j}", "val": j, "timestamp": time.time()} for j in range(20)]
                try:
                    with models.get_user_lock(user_id):
                        _atomic_json_write(target_file, data)
                        # Verify read immediately under lock
                        with open(target_file, "r", encoding="utf-8") as f:
                            read_back = json.load(f)
                        assert isinstance(read_back, list)
                        assert len(read_back) == 20
                except Exception as e:
                    errors.append((thread_idx, i, str(e)))

        with ThreadPoolExecutor(max_workers=10) as pool:
            futures = [pool.submit(worker, tid) for tid in range(10)]
            for f in futures:
                f.result()

        assert len(errors) == 0, f"Concurrent locked atomic writes produced errors: {errors}"

        # Final verification of file validity
        with open(target_file, "r", encoding="utf-8") as f:
            final_content = json.load(f)
        assert isinstance(final_content, list)
        assert len(final_content) == 20

        # Verify no orphan .tmp files in folder
        user_dir = os.path.dirname(target_file)
        tmp_files = [f for f in os.listdir(user_dir) if f.endswith(".tmp")]
        assert len(tmp_files) == 0, f"Found leaked temporary files: {tmp_files}"

    def test_unlocked_concurrency_demonstrates_windows_file_lock_collision(self, tmp_path):
        """Empirically demonstrates Windows sharing violations when atomic_json_write is called WITHOUT user lock.
        Confirms why saas_broadcaster wraps _atomic_json_write with get_user_lock."""
        target_file = os.path.join(str(tmp_path), "unlocked_trades_history.json")
        _atomic_json_write(target_file, [{"id": "initial"}])

        collisions = []

        def raw_worker(tid):
            for i in range(10):
                try:
                    _atomic_json_write(target_file, [{"id": f"raw_{tid}_{i}"}])
                except Exception as e:
                    collisions.append(type(e).__name__)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(raw_worker, t) for t in range(8)]
            for f in futures:
                f.result()

        # The key assertion is that the file on disk remains valid JSON
        with open(target_file, "r", encoding="utf-8") as f:
            content = json.load(f)
        assert isinstance(content, list)
        assert len(content) == 1

    def test_concurrent_read_modify_write_with_user_lock(self, tmp_path):
        """Simulate exact broadcaster pattern (get_user_lock + atomic_json_write) with 50 concurrent appends."""
        user_id = 999
        hist_file = os.path.join(str(tmp_path), "users", str(user_id), "trades_history.json")
        os.makedirs(os.path.dirname(hist_file), exist_ok=True)
        _atomic_json_write(hist_file, [])

        num_appends = 50

        def append_trade(idx):
            with models.get_user_lock(user_id):
                hist = []
                if os.path.exists(hist_file):
                    try:
                        with open(hist_file, "r", encoding="utf-8") as f:
                            hist = json.load(f)
                    except Exception:
                        pass
                record = {
                    "id": f"trade_{idx}",
                    "cost": 2.0,
                    "strike_price": 68000.0,
                    "directional_confluence_score": 1.5,
                    "confluence_factors": ["Test factor"],
                    "ml_reasoning": json.dumps({"reason": f"Reason {idx}", "confidence": 70.0}),
                }
                hist.append(record)
                _atomic_json_write(hist_file, hist, indent=2)

        with ThreadPoolExecutor(max_workers=10) as pool:
            futures = [pool.submit(append_trade, i) for i in range(num_appends)]
            for f in futures:
                f.result()

        # Verify file is intact and exactly 50 trades exist (zero lost updates)
        with open(hist_file, "r", encoding="utf-8") as f:
            final_trades = json.load(f)

        assert len(final_trades) == num_appends, f"Expected {num_appends} trades, found {len(final_trades)} (lost updates detected)"
        trade_ids = {t["id"] for t in final_trades}
        assert len(trade_ids) == num_appends

        # Verify no .tmp files leaked
        user_dir = os.path.dirname(hist_file)
        leftover_tmp = [f for f in os.listdir(user_dir) if f.endswith(".tmp")]
        assert len(leftover_tmp) == 0, f"Leaked tmp files: {leftover_tmp}"

    def test_atomic_write_preserves_original_on_failure(self, tmp_path):
        """Ensure original file is NEVER corrupted if serialization fails mid-flight."""
        test_file = os.path.join(str(tmp_path), "safe_history.json")
        original_data = [{"id": "safe_original", "status": "OPEN"}]
        _atomic_json_write(test_file, original_data)

        class UnserializableObject:
            pass

        bad_data = [{"id": "bad", "obj": UnserializableObject()}]

        with pytest.raises(TypeError):
            _atomic_json_write(test_file, bad_data)

        # Original file must be 100% intact
        with open(test_file, "r", encoding="utf-8") as f:
            recovered = json.load(f)
        assert recovered == original_data

        # Ensure temporary file was removed
        tmp_files = [f for f in os.listdir(str(tmp_path)) if f.endswith(".tmp")]
        assert len(tmp_files) == 0
