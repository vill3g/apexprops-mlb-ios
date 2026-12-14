"""
Milestone 5 Final Adversarial Challenge Suite: Backend Coverage Hardening.
Authored by: Adversarial Challenger 1 (challenger_m5_1)

Mission Requirements:
1. Extreme spot/strike underflow and boundary arithmetic in council_arbiter.py and gemini_panel.py.
2. Concurrency and latency SLA under 16+ simultaneous workers against:
   - /api/engine/status
   - /api/engine/council
   - /api/btc/dossier
   - /api/engine/{asset}/dossier
3. Corrupt market feeds or empty database state resilience (zero unhandled exceptions).
"""

import math
import os
import time
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("IN_PROCESS_WORKER", "0")

from backend.main import app
import backend.btc.gemini_panel as gp
import backend.btc.council_arbiter as ca
import backend.btc.gemini_15m_gate as gate
from backend.btc.council_arbiter import evaluate_math_guards, reconcile_council_verdicts
from backend.btc.gemini_panel import panel_summary, kalshi_taker_fee, call_stats

client = TestClient(app)


# ============================================================================
# 1. BOUNDARY ARITHMETIC & EXTREME NUMERICAL UNDERFLOW / OVERFLOW
# ============================================================================

class TestExtremeArithmeticAndBoundaryConditions:
    """Stress tests arithmetic boundaries in gemini_panel.py and council_arbiter.py."""

    @pytest.mark.parametrize("price,expected", [
        (0.0, 0.0),
        (1.0, 0.0),
        (-0.5, 0.0),
        (1.5, 0.0),
        (0.000001, 0.01),
        (0.999999, 0.01),
        (0.50, 0.02),
        (float("nan"), 0.0),
        (float("inf"), 0.0),
        (-float("inf"), 0.0),
    ])
    def test_kalshi_taker_fee_boundary_resilience(self, price, expected):
        """Verify kalshi_taker_fee handles extreme, invalid, NaN, and Inf inputs gracefully."""
        res = kalshi_taker_fee(price)
        assert math.isclose(res, expected, abs_tol=1e-4) or res == expected

    @pytest.mark.parametrize("spot,strike", [
        (1e-12, 1e-12),
        (1e-9, 1e-9),
        (1e12, 1e12),
        (1e18, 1e18),
        (0.0, 0.0),
        (-100.0, 50.0),
        (50.0, -100.0),
        (float("nan"), 50000.0),
        (50000.0, float("nan")),
        (float("inf"), 50000.0),
        (50000.0, float("inf")),
    ])
    def test_evaluate_math_guards_extreme_spot_strike(self, spot, strike):
        """Verify evaluate_math_guards survives extreme underflow, overflow, and non-finite numbers."""
        mg = evaluate_math_guards(spot=spot, strike=strike, g_dir="NO", g_conf=70.0)
        assert isinstance(mg, dict)
        assert "spot_above_strike" in mg
        assert "cushion_boundaries" in mg
        assert "oversold_shorting_ban" in mg
        assert "trend_alignment" in mg
        for name, guard in mg.items():
            assert isinstance(guard, dict)
            assert "triggered" in guard
            assert isinstance(guard["triggered"], bool)
            assert "status" in guard

    def test_panel_summary_with_corrupt_and_empty_payloads(self):
        """Verify panel_summary never raises even on None, primitives, or deeply corrupt structures."""
        for corrupt_input in [None, {}, {"contract": None}, {"contract": "bad"}, 12345, "invalid_str", []]:
            res = panel_summary(corrupt_input)
            assert isinstance(res, dict)
            # Default schema invariants
            assert "greeks" in res
            assert "microstructure" in res
            assert "whale_flow" in res

    def test_panel_summary_with_extreme_indicators(self):
        """Verify panel_summary safely formats extreme RSI and BB values and handles malformed confidences."""
        # Scenario A: Extreme RSI and BB with numeric confidence
        dossier_a = {
            "contract": {"ticker": "KXBTC15M-TEST", "strike_price": 65000.0, "current_spot_price": 65100.0},
            "price_action_and_indicators": {
                "indicators": {
                    "rsi": -999.0,
                    "bb_pct_b": 999.0,
                }
            },
            "council": {
                "active": True,
                "gemini": {"direction": "YES", "confidence": 75.0},
                "claude": {"direction": "PASS", "confidence": 50.0},
            }
        }
        res_a = panel_summary(dossier_a)
        assert isinstance(res_a, dict)
        assert res_a.get("ticker") == "KXBTC15M-TEST"
        assert any(s["name"] == "RSI / BB %b" for s in res_a.get("signals", []))

        # Scenario B: Malformed string confidence - must never raise unhandled exception
        dossier_b = {
            "contract": {"ticker": "KXBTC15M-TEST2"},
            "council": {
                "active": True,
                "gemini": {"direction": "YES", "confidence": "INVALID_CONF_STR"},
                "claude": {"direction": "PASS", "confidence": None},
            }
        }
        res_b = panel_summary(dossier_b)
        assert isinstance(res_b, dict)  # Degrades safely without throwing unhandled exception

    def test_reconcile_council_unanimous_boost_clamped(self):
        """Verify 1.10x boost is strictly clamped between 50.0 and 95.0%."""
        g_res = {"direction": "YES", "confidence": 92.0, "model": "gemini-3.6-flash", "available": True}
        c_res = {"direction": "YES", "confidence": 90.0, "model": "claude-sonnet-5-5", "available": True}
        dossier = {"contract": {"asset": "BTC", "current_spot": 65200.0, "strike_price": 65000.0}}
        res = reconcile_council_verdicts(g_res, c_res, dossier)
        # 92.0 * 1.10 = 101.2 -> must be clamped to 95.0
        assert res["confidence"] == 95.0
        assert res["consensus"]["status"] == "AGREEMENT"
        assert res["consensus"]["is_unanimous"] is True


# ============================================================================
# 2. CONCURRENCY & LATENCY SLA (<200MS) UNDER 16+ WORKERS
# ============================================================================

class TestConcurrencyAndLatencySLAUnder16PlusWorkers:
    """Stress tests concurrency and verifies <200ms SLA with 16+ worker threads."""

    def test_status_endpoint_concurrency_16_workers(self):
        """16 concurrent threads making 100 requests to /api/engine/status."""
        # Warmup
        warm = client.get("/api/engine/status")
        assert warm.status_code == 200

        num_requests = 100
        latencies = []
        errors = []

        def req():
            t0 = time.perf_counter()
            r = client.get("/api/engine/status")
            lat_ms = (time.perf_counter() - t0) * 1000.0
            return r.status_code, lat_ms

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(req) for _ in range(num_requests)]
            for f in as_completed(futures):
                sc, lat = f.result()
                latencies.append(lat)
                if sc != 200:
                    errors.append((sc, lat))

        assert len(errors) == 0, f"Encountered non-200 responses on status: {errors}"
        assert len(latencies) == num_requests
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        assert p95_lat < 200.0, f"p95 latency {p95_lat:.2f}ms exceeded 200ms SLA!"

    def test_council_endpoint_concurrency_16_workers(self):
        """16 concurrent threads making 100 requests to /api/engine/council."""
        # Warmup
        warm = client.get("/api/engine/council")
        assert warm.status_code == 200

        num_requests = 100
        latencies = []
        errors = []

        def req():
            t0 = time.perf_counter()
            r = client.get("/api/engine/council")
            lat_ms = (time.perf_counter() - t0) * 1000.0
            return r.status_code, lat_ms

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(req) for _ in range(num_requests)]
            for f in as_completed(futures):
                sc, lat = f.result()
                latencies.append(lat)
                if sc != 200:
                    errors.append((sc, lat))

        assert len(errors) == 0, f"Encountered non-200 responses on council: {errors}"
        assert len(latencies) == num_requests
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        assert p95_lat < 200.0, f"p95 latency {p95_lat:.2f}ms exceeded 200ms SLA!"

    def test_btc_dossier_endpoint_concurrency_16_workers(self):
        """16 concurrent threads making 100 requests to /api/btc/dossier."""
        # Warmup
        warm = client.get("/api/btc/dossier")
        assert warm.status_code == 200

        num_requests = 100
        latencies = []
        errors = []

        def req():
            t0 = time.perf_counter()
            r = client.get("/api/btc/dossier")
            lat_ms = (time.perf_counter() - t0) * 1000.0
            return r.status_code, lat_ms

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(req) for _ in range(num_requests)]
            for f in as_completed(futures):
                sc, lat = f.result()
                latencies.append(lat)
                if sc != 200:
                    errors.append((sc, lat))

        assert len(errors) == 0, f"Encountered non-200 responses on btc dossier: {errors}"
        assert len(latencies) == num_requests
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        assert p95_lat < 200.0, f"p95 latency {p95_lat:.2f}ms exceeded 200ms SLA!"

    def test_multi_asset_dossier_concurrency_16_workers(self):
        """16 concurrent threads requesting /api/engine/{asset}/dossier for BTC, ETH, SOL, DOGE."""
        assets = ["BTC", "ETH", "SOL", "DOGE"]
        for a in assets:
            warm = client.get(f"/api/engine/{a}/dossier")
            assert warm.status_code == 200

        num_requests = 100
        latencies = []
        errors = []

        def req(idx):
            a = assets[idx % len(assets)]
            t0 = time.perf_counter()
            r = client.get(f"/api/engine/{a}/dossier")
            lat_ms = (time.perf_counter() - t0) * 1000.0
            return r.status_code, lat_ms

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(req, i) for i in range(num_requests)]
            for f in as_completed(futures):
                sc, lat = f.result()
                latencies.append(lat)
                if sc != 200:
                    errors.append((sc, lat))

        assert len(errors) == 0, f"Encountered non-200 responses on multi-asset dossier: {errors}"
        assert len(latencies) == num_requests
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        assert p95_lat < 200.0, f"p95 multi-asset latency {p95_lat:.2f}ms exceeded 200ms SLA!"

    def test_mixed_endpoints_barrage_under_16_plus_workers(self):
        """16+ simultaneous workers hammering status, council, and dossiers concurrently."""
        endpoints = [
            "/api/engine/status",
            "/api/engine/council",
            "/api/btc/dossier",
            "/api/engine/ETH/dossier",
            "/api/engine/SOL/council",
        ]
        for ep in endpoints:
            warm = client.get(ep)
            assert warm.status_code == 200

        num_requests = 120
        latencies = []
        errors = []

        def req(idx):
            ep = endpoints[idx % len(endpoints)]
            t0 = time.perf_counter()
            r = client.get(ep)
            lat_ms = (time.perf_counter() - t0) * 1000.0
            return r.status_code, lat_ms

        with ThreadPoolExecutor(max_workers=20) as pool:
            futures = [pool.submit(req, i) for i in range(num_requests)]
            for f in as_completed(futures):
                sc, lat = f.result()
                latencies.append(lat)
                if sc != 200:
                    errors.append((sc, lat))

        assert len(errors) == 0, f"Encountered non-200 responses in mixed barrage: {errors}"
        assert len(latencies) == num_requests
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        assert p95_lat < 200.0, f"Barrage p95 latency {p95_lat:.2f}ms exceeded 200ms SLA!"


# ============================================================================
# 3. CORRUPT MARKET FEEDS & DATABASE STATE RESILIENCE
# ============================================================================

class TestCorruptFeedsAndDatabaseStateResilience:
    """Stress tests adversarial cache corruptions, malformed feeds, and DB edge cases."""

    def test_master_cache_adversarial_injection(self):
        """Inject corrupt and malformed entries into _MASTER_CACHE and verify endpoints survive."""
        corrupt_entries = [
            (("BTC", "CORRUPT_NONE"), None),
            (("BTC", "CORRUPT_INT"), 999999),
            (("BTC", "CORRUPT_STR"), "garbage_string"),
            (("BTC", "CORRUPT_EMPTY"), {}),
            (("BTC", "CORRUPT_PARTIAL"), {"greeks": None, "panel": "not_a_dict"}),
            (("INVALID_ASSET", "TICKER"), {"direction": "YES", "confidence": "high"}),
            ((123, 456), {"bad_key": True}),
        ]
        with gate._CACHE_LOCK:
            old_cache = dict(gate._MASTER_CACHE)
            for k, v in corrupt_entries:
                gate._MASTER_CACHE[k] = v

        try:
            # Endpoints must not raise 500
            resp_btc = client.get("/api/btc/dossier")
            assert resp_btc.status_code == 200
            data_btc = resp_btc.json()
            assert data_btc["status"] == "ok"
            assert "greeks" in data_btc

            resp_council = client.get("/api/engine/council")
            assert resp_council.status_code == 200
            data_council = resp_council.json()
            assert data_council["status"] == "ok"

            resp_status = client.get("/api/engine/status")
            assert resp_status.status_code == 200
        finally:
            with gate._CACHE_LOCK:
                gate._MASTER_CACHE.clear()
                gate._MASTER_CACHE.update(old_cache)

    def test_spot_streamer_nan_inf_resilience(self, monkeypatch):
        """Verify endpoints sanitize NaN and Inf prices from spot_streamer into RFC 8259 compliant numbers."""
        import backend.btc.spot_streamer as streamer

        # Case 1: NaN spot price
        monkeypatch.setattr(streamer, "get_live_spot_price", lambda asset, fallback_price=0.0: float("nan"))
        resp_nan = client.get("/api/engine/council")
        assert resp_nan.status_code == 200
        data_nan = resp_nan.json()
        assert not math.isnan(data_nan["live_telemetry"]["spot"])
        assert data_nan["live_telemetry"]["spot"] == 0.0

        # Case 2: Inf spot price
        monkeypatch.setattr(streamer, "get_live_spot_price", lambda asset, fallback_price=0.0: float("inf"))
        resp_inf = client.get("/api/engine/council")
        assert resp_inf.status_code == 200
        data_inf = resp_inf.json()
        assert not math.isinf(data_inf["live_telemetry"]["spot"])
        assert data_inf["live_telemetry"]["spot"] == 0.0

    def test_corrupt_inverted_orderbook_dossier_resilience(self):
        """Verify panel_summary safely handles inverted bids/asks (ask < bid) and negative values."""
        inverted_dossier = {
            "contract": {"ticker": "KXBTC15M-INVERTED", "strike_price": 60000.0, "current_spot_price": 60100.0},
            "kalshi_orderbook": {
                "yes_bid": 0.85,
                "yes_ask": 0.20,  # inverted
                "no_bid": -0.10,   # negative
                "no_ask": 1.50,    # out of [0, 1] range
            },
            "kalshi_microstructure_l2_oi_twap": {
                "level2_orderbook_depth": {
                    "l2_book_imbalance_minus1_to_plus1": float("nan")
                }
            }
        }
        res = panel_summary(inverted_dossier)
        assert isinstance(res, dict)
        assert res.get("ticker") == "KXBTC15M-INVERTED"
        assert "greeks" in res
        assert "microstructure" in res

    def test_empty_and_unknown_assets_in_asset_dossier(self):
        """Verify /{asset}/dossier for unusual assets returns 200 with standard fallback and zero 500s."""
        unusual_assets = ["ETH", "SOL", "DOGE", "INVALID_COIN", "UNKNOWN123", "NULL", "NONE"]
        for a in unusual_assets:
            resp = client.get(f"/api/engine/{a}/dossier")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "ok"
            assert data["asset"] == a
            assert "greeks" in data
            assert "microstructure" in data
            assert "whale_flow" in data
