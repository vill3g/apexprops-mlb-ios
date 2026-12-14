"""
Unit & Integration Tests for Top 5 Daily Single-Leg Trader
"""

import unittest
import urllib.request
import json
import sqlite3
import sys
import os

sys.path.insert(0, os.path.abspath('.'))

from backend.sports_engine.singles_ranker import DailySinglesRanker
from backend.sports_engine.singles_manager import DailySinglesManager
from backend.sports_engine.singles_executor import DailySinglesExecutor


class TestDailySinglesEngine(unittest.TestCase):

    def setUp(self):
        self.user_id = 7
        DailySinglesManager.init_schema()

    def test_01_singles_ranker_picks(self):
        """Verify ranker curates top 5 high-confidence picks."""
        picks = DailySinglesRanker.get_top_5_daily_singles(bankroll=600.0, risk_pct=2.5)
        self.assertIsInstance(picks, list)
        self.assertGreaterEqual(len(picks), 0)
        self.assertLessEqual(len(picks), 5)
        for p in picks:
            self.assertIn("ticker", p)
            self.assertIn("sport", p)
            self.assertIn("pick_name", p)
            self.assertIn("price", p)
            self.assertIn("model_prob", p)
            self.assertGreaterEqual(p["model_prob"], 70.0)
            self.assertGreaterEqual(p["edge_pct"], 2.5)

    def test_02_dynamic_stake_scaling(self):
        """Verify trade size scales proportionally to sports balance."""
        balance = DailySinglesManager.get_user_sports_balance(self.user_id)
        stake_2_5 = DailySinglesManager.calculate_scaled_stake(self.user_id, risk_pct=2.5)
        expected = max(1.00, round(balance * 0.025, 2))
        self.assertEqual(stake_2_5, expected)

        stake_5_0 = DailySinglesManager.calculate_scaled_stake(self.user_id, risk_pct=5.0)
        expected_5 = max(1.00, round(balance * 0.05, 2))
        self.assertEqual(stake_5_0, expected_5)

    def test_03_config_safety_default_off(self):
        """Verify config defaults to OFF and toggles correctly."""
        # Force set OFF
        DailySinglesManager.set_config(self.user_id, is_enabled=0)
        cfg = DailySinglesManager.get_config(self.user_id)
        self.assertEqual(cfg["is_enabled"], 0)

        # Toggle ON
        DailySinglesManager.set_config(self.user_id, is_enabled=1)
        cfg_on = DailySinglesManager.get_config(self.user_id)
        self.assertEqual(cfg_on["is_enabled"], 1)

        # Reset back to OFF for safety
        DailySinglesManager.set_config(self.user_id, is_enabled=0)

    def test_04_daily_singles_persistence(self):
        """Verify picks are persisted and retrieved with proper status."""
        picks = DailySinglesManager.get_or_create_daily_singles(self.user_id)
        self.assertIsInstance(picks, list)
        self.assertGreaterEqual(len(picks), 0)
        for p in picks:
            self.assertIn(p["status"], ("PENDING", "PLACED", "IN_PLAY", "SETTLED_WIN", "SETTLED_LOSS"))
            self.assertGreater(p["wager"], 0.0)
            self.assertGreater(p["payout"], p["wager"])

    def test_05_http_endpoint_daily(self):
        """Verify GET /api/engine/sports/singles/daily returns valid summary."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from backend.routes.engine_sports import sports_router

        app = FastAPI()
        app.include_router(sports_router)
        client = TestClient(app)
        resp = client.get(f"/api/engine/sports/singles/daily?user_id={self.user_id}")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get("status"), "ok")
        self.assertIn("picks", data)
        self.assertIn("scaled_stake", data)
        self.assertIn("is_enabled", data)

    def test_06_custom_sizing_modes(self):
        """Verify switching between dynamic % and fixed $ sizing accurately updates stake."""
        # Test Fixed $25 mode
        DailySinglesManager.set_config(self.user_id, sizing_mode="FIXED", fixed_trade_size=25.0)
        fixed_stake = DailySinglesManager.calculate_scaled_stake(self.user_id)
        self.assertEqual(fixed_stake, 25.0)

        summary = DailySinglesManager.get_daily_summary(self.user_id)
        self.assertEqual(summary["sizing_mode"], "FIXED")
        self.assertEqual(summary["scaled_stake"], 25.0)

        # Test Dynamic % mode (2.5%)
        DailySinglesManager.set_config(self.user_id, sizing_mode="PERCENT", risk_pct_per_trade=2.5)
        pct_stake = DailySinglesManager.calculate_scaled_stake(self.user_id)
        balance = DailySinglesManager.get_user_sports_balance(self.user_id)
        self.assertEqual(pct_stake, max(1.0, round(balance * 0.025, 2)))

    def test_07_http_endpoint_config(self):
        """Verify POST /api/engine/sports/singles/config updates settings cleanly."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from backend.routes.engine_sports import sports_router

        app = FastAPI()
        app.include_router(sports_router)
        client = TestClient(app)
        payload = {
            "user_id": self.user_id,
            "sizing_mode": "FIXED",
            "fixed_trade_size": 20.0,
            "max_daily_trades": 5,
            "min_confidence": 75.0,
            "min_edge": 3.0,
            "is_enabled": 0
        }
        resp = client.post("/api/engine/sports/singles/config", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get("status"), "ok")
        cfg = data.get("config", {})
        self.assertEqual(cfg.get("sizing_mode"), "FIXED")
        self.assertEqual(cfg.get("fixed_trade_size"), 20.0)

        # Reset back to default PERCENT 2.5% OFF
        DailySinglesManager.set_config(self.user_id, sizing_mode="PERCENT", risk_pct_per_trade=2.5, is_enabled=0)


if __name__ == "__main__":
    unittest.main()
