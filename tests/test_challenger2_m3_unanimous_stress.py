"""Adversarial stress-test for saas_broadcaster.py is_unanimous resolution and confluence logic.

Milestone M3 Gate 2 Verification - Challenger 2:
Empirically stress-test saas_broadcaster.py with gemini_decision payloads:
1. gemini_decision is None
2. gemini_decision with fallback=True
3. gemini_decision lacking 'is_unanimous' key
4. gemini_decision with 'is_unanimous': None
5. gemini_decision with 'is_unanimous': False
6. gemini_decision with 'is_unanimous': True
7. gemini_decision with direction='PASS' (chop/confluence branch)
8. Opposed directional confluence (_dc_score <= -2.5 on YES or >= 2.5 on NO)
9. Verify line 1306-1307 executes cleanly without UnboundLocalError
10. Verify no warning/debug log about "cannot access local variable 'is_unanimous'"
"""

import json
import logging
import os
import time
import uuid
from unittest.mock import MagicMock
import numpy as np
import pandas as pd
import pytest

import backend.database.models as models
from backend.btc.auto_executor.executor import AutoExecutor
import backend.btc.auto_executor.saas_broadcaster as sb
from backend.database.trade_store import TradeStore


class LogCaptureHandler(logging.Handler):
    """Custom in-memory log capture handler."""
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


class TestBroadcasterIsUnanimousAdversarialStress:
    """Stress tests verifying saas_broadcaster.py handles missing or varied is_unanimous values."""

    @pytest.fixture(autouse=True)
    def setup_users_and_caches(self):
        models.init_db()
        self.user_id = 955
        conn = models.get_db_connection()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO users (id, username, password_hash, ai_enabled, trading_universe, target_asset, trading_mode, paper_balance, trade_size_dollars, paper_trade_size_dollars, gemini_every_interval_enabled) "
                "VALUES (?, 'challenger2_stress_user', 'hash', 1, 'CRYPTO', 'BTC', 'PAPER', 500.0, 2.0, 2.0, 1)",
                (self.user_id,)
            )
            conn.commit()
        finally:
            conn.close()

        with sb._saas_users_cache_lock:
            sb._saas_users_cache["users"] = None
            sb._saas_users_cache["ts"] = 0.0
        with sb._user_last_traded_lock:
            sb._user_last_traded_cache.clear()
        with sb._saas_candle_cache_lock:
            sb._saas_candle_cache.clear()

        # Attach log capture
        self.log_handler = LogCaptureHandler()
        self.logger = logging.getLogger("backend.btc.auto_executor.saas_broadcaster")
        self.orig_level = self.logger.level
        self.logger.setLevel(logging.DEBUG)
        self.logger.addHandler(self.log_handler)

        yield

        self.logger.removeHandler(self.log_handler)
        self.logger.setLevel(self.orig_level)

    def _make_dummy_candles(self, n=50, base_price=68000.0):
        base_ts = int(time.time() - n * 900)
        timestamps = [base_ts + i * 900 for i in range(n)]
        prices = base_price + np.zeros(n)
        return pd.DataFrame({
            "timestamp": timestamps,
            "open": prices,
            "high": prices + 5,
            "low": prices - 5,
            "close": prices,
            "volume": [100.0] * n,
            "atr": [50.0] * n,
            "bb_upper": prices + 60,
            "bb_lower": prices - 60,
            "ema_9": prices,
            "ema_21": prices,
            "trend_1h": ["FLAT"] * n,
            "rsi": [50.0] * n,
            "cvd_value": [0.0] * n,
        })

    @pytest.mark.parametrize("gemini_payload,expected_unanimous_high,expected_flip", [
        # Case 1: gemini_decision lacks 'is_unanimous' key entirely
        ({"direction": "YES", "confidence": 80.0, "reason": "Missing key test", "model": "GEMINI_FLASH"}, False, True),
        # Case 2: 'is_unanimous' is explicitly None
        ({"direction": "YES", "confidence": 80.0, "reason": "None key test", "model": "GEMINI_FLASH", "is_unanimous": None}, False, True),
        # Case 3: 'is_unanimous' is explicitly False
        ({"direction": "YES", "confidence": 80.0, "reason": "False key test", "model": "GEMINI_FLASH", "is_unanimous": False}, False, True),
        # Case 4: 'is_unanimous' is True and confidence >= 75 -> unanimous high blocks flip!
        ({"direction": "YES", "confidence": 80.0, "reason": "True key high conf", "model": "GEMINI_FLASH", "is_unanimous": True}, True, False),
        # Case 5: 'is_unanimous' is True but confidence < 75 -> does not block flip
        ({"direction": "YES", "confidence": 70.0, "reason": "True key low conf", "model": "GEMINI_FLASH", "is_unanimous": True}, False, True),
        # Case 6: gemini_decision has fallback=True
        ({"fallback": True, "direction": "PASS", "confidence": 50.0, "reason": "Fallback mode"}, False, True),
        # Case 7: gemini_decision is completely None
        (None, False, True),
    ])
    def test_saas_broadcaster_unanimous_resolution_and_no_unbound_local(
        self, monkeypatch, tmp_path, gemini_payload, expected_unanimous_high, expected_flip
    ):
        """Stress-test _execute_single_user_trade with adversarial gemini_decision payloads."""
        executor = AutoExecutor()
        executor.asset = "BTC"
        executor.broadcast_trades = True
        executor._last_saas_eval_time = 0.0

        user = {
            "id": self.user_id,
            "username": "challenger2_stress_user",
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
            "gemini_every_interval_enabled": 1,
        }

        current_market = {
            "ticker": f"KXBTC15M-26OCT262330-{uuid.uuid4().hex[:4]}",
            "strike_price": 68000.0,
            "yes_bid": 0.50,
            "yes_ask": 0.52,
            "no_bid": 0.48,
            "no_ask": 0.50,
            "is_synthetic": False,
        }

        df_candles = self._make_dummy_candles(50, 68000.0)

        monkeypatch.setattr(sb, "is_market_open", lambda asset: True)
        monkeypatch.setattr(sb, "get_candle_countdown", lambda *args, **kwargs: {"seconds_left": 800})
        monkeypatch.setattr(sb.kalshi_trader, "get_active_15m_market", lambda **kwargs: current_market)
        monkeypatch.setattr(sb, "get_all_active_users", lambda: [user])
        monkeypatch.setattr(sb, "fetch_candles", lambda asset, timeframe, limit: df_candles)
        monkeypatch.setattr(sb, "add_all_indicators", lambda df: df)
        monkeypatch.setattr(sb, "DATA_DIR", str(tmp_path))

        mock_forecast = {
            "direction": "YES",
            "probability_percent": 75.0,
            "confidence": 75.0,
            "conviction_grade": "A",
            "catalysts": ["Baseline momentum"],
            "primary_edge": "MOMENTUM",
            "raw_features": {"rsi": 50.0, "cvd_value": 0.0},
            "reason": "Baseline call",
        }
        monkeypatch.setattr(sb, "evaluate_next_15m_contract", lambda *args, **kwargs: dict(mock_forecast))
        monkeypatch.setattr(
            "backend.btc.gemini_15m_gate.get_or_create_master_decision",
            lambda *args, **kwargs: (dict(gemini_payload) if isinstance(gemini_payload, dict) else gemini_payload)
        )

        # Strongly opposed directional confluence: score = -3.5 against YES side
        monkeypatch.setattr(
            "backend.btc.analyzer.confluence.compute_directional_confluence_score",
            lambda *args, **kwargs: {
                "score": -3.5,
                "factors": ["Heavy ask wall (-1.5)", "Bearish CVD divergence (-1.0)", "RSI downturn (-1.0)"],
            }
        )

        placed_orders = []
        def mock_place_order(**kwargs):
            placed_orders.append(kwargs)
            return {
                "success": True,
                "filled_price": 0.48 if kwargs.get("side") == "no" else 0.52,
                "count": 3,
                "client_order_id": f"trade-{uuid.uuid4().hex[:8]}",
                "total_cost": 1.44,
            }
        monkeypatch.setattr(sb.kalshi_trader, "place_order", mock_place_order)

        # Execute cycle
        executor.evaluate_and_execute_saas_users()

        # 1. VERIFY: Zero UnboundLocalError logged or raised
        error_logs = [r.getMessage() for r in self.log_handler.records if "is_unanimous" in r.getMessage() and "cannot access local variable" in r.getMessage()]
        assert len(error_logs) == 0, f"UnboundLocalError detected in logs: {error_logs}"

        # 2. VERIFY: Directional confluence was NOT skipped due to unhandled exceptions
        confluence_skipped = [r.getMessage() for r in self.log_handler.records if "Directional confluence check skipped:" in r.getMessage()]
        assert len(confluence_skipped) == 0, f"Directional confluence was skipped due to exception: {confluence_skipped}"

        # 3. VERIFY: Order placed matching expected contrarian flip behavior
        assert len(placed_orders) == 1, "Expected exactly 1 order placed"
        placed_side = placed_orders[0].get("side")

        if expected_flip:
            assert placed_side == "no", f"Expected contrarian flip to NO, got {placed_side}"
        else:
            assert placed_side == "yes", f"Expected unanimous decision to override flip and stay YES, got {placed_side}"

        # 4. VERIFY: Confluence score accurately persisted in TradeStore / SQLite
        trades = TradeStore.get_recent_trades(self.user_id, limit=5)
        trade = next(t for t in trades if t["ticker"] == current_market["ticker"])
        assert trade["cost"] > 0
        assert trade["strike_price"] == 68000.0
        assert trade["directional_confluence_score"] == pytest.approx(-3.5)
        assert len(trade["confluence_factors"]) == 3
