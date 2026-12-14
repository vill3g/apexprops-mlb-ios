"""
Adversarial Empirical Challenge Test Suite for Milestone 1 Gate.
Tests concurrent requests, latency SLA (<200ms), extreme spot/strike ratios,
zero remaining seconds, invalid/empty asset queries, and zero-500 guarantee.
"""

import math
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("IN_PROCESS_WORKER", "0")

from backend.main import app
import backend.btc.gemini_15m_gate as gate
import backend.btc.intelligence_enhancer as ie
from backend.btc.intelligence_enhancer import compute_odds_dislocation
from backend.routes.engine import _build_dossier_payload

client = TestClient(app)


class TestGreeksExtremeMath:
    """Stress tests closed-form Black-Scholes Greeks calculation under extreme mathematical boundary conditions."""

    @pytest.mark.parametrize("sec_rem", [
        0.0, -0.0, -1.0, -100.0, 1e-12, 1e-9, 1e-6, 0.001, 0.1, 1.0, 900.0, 86400.0
    ])
    def test_greeks_zero_and_boundary_seconds(self, sec_rem):
        res = compute_odds_dislocation(
            strike=67000.0,
            current_spot=67000.0,
            sec_remaining=sec_rem,
            yes_ask=0.50,
            no_ask=0.50,
            asset="BTC"
        )
        assert isinstance(res, dict)
        assert "greeks" in res
        g = res["greeks"]
        for key in ["digital_delta", "digital_gamma", "theta_decay_per_sec_pct", "d2_score"]:
            val = g[key]
            assert isinstance(val, (int, float)), f"{key} was not numeric: {val}"
            assert not math.isnan(val), f"{key} was NaN for sec_remaining={sec_rem}"
            assert not math.isinf(val), f"{key} was Inf for sec_remaining={sec_rem}"

    @pytest.mark.parametrize("spot,strike", [
        (1e-12, 67000.0),      # Deep OTM (nearly 0 spot)
        (67000.0, 1e-12),      # Deep ITM (nearly 0 strike)
        (1e10, 1.0),           # Extreme high ratio
        (1.0, 1e10),           # Extreme low ratio
        (67000.0, 67000.0),    # Exact ATM pin
        (0.0, 67000.0),        # Zero spot
        (67000.0, 0.0),        # Zero strike
        (-500.0, 67000.0),     # Negative spot
        (67000.0, -500.0),     # Negative strike
        (1e-6, 1e-6),          # Tiny identical
        (1e9, 1e9),            # Huge identical
    ])
    def test_greeks_extreme_spot_strike_ratios(self, spot, strike):
        res = compute_odds_dislocation(
            strike=strike,
            current_spot=spot,
            sec_remaining=300.0,
            yes_ask=0.50,
            no_ask=0.50,
            asset="BTC"
        )
        assert isinstance(res, dict)
        assert "greeks" in res
        g = res["greeks"]
        for key in ["digital_delta", "digital_gamma", "theta_decay_per_sec_pct", "d2_score"]:
            val = g[key]
            assert isinstance(val, (int, float)), f"{key} was not numeric: {val}"
            assert not math.isnan(val), f"{key} was NaN for spot={spot}, strike={strike}"
            assert not math.isinf(val), f"{key} was Inf for spot={spot}, strike={strike}"

    def test_greeks_extreme_asks_and_probabilities(self):
        cases = [
            (0.0, 1.0),
            (1.0, 0.0),
            (0.0, 0.0),
            (1.0, 1.0),
            (-0.5, 1.5),
            (0.9999, 0.0001),
        ]
        for y_ask, n_ask in cases:
            res = compute_odds_dislocation(
                strike=67000.0,
                current_spot=67100.0,
                sec_remaining=450.0,
                yes_ask=y_ask,
                no_ask=n_ask,
                asset="ETH"
            )
            assert isinstance(res, dict)
            assert "greeks" in res
            assert isinstance(res["fair_prob_yes_pct"], (int, float))
            assert isinstance(res["fair_prob_no_pct"], (int, float))


class TestAssetQueryAdversarial:
    """Stress tests endpoint asset queries against malformed, casing, and unexpected inputs."""

    @pytest.mark.parametrize("asset_input", [
        "btc", "BTC", "bTc", "Btc",
        "eth", "ETH", "Eth",
        "sol", "SOL", "Sol",
        "doge", "DOGE",
        "INVALID_XYZ", "12345", "UNKNOWN_COIN",
        " ", "null", "none"
    ])
    def test_endpoint_asset_variations_no_500(self, asset_input):
        url = f"/api/engine/{asset_input}/dossier"
        resp = client.get(url)
        assert resp.status_code != 500, f"Endpoint returned 500 for asset='{asset_input}': {resp.text}"
        assert resp.status_code in (200, 404), f"Unexpected status code {resp.status_code} for asset='{asset_input}'"
        if resp.status_code == 200:
            data = resp.json()
            assert "greeks" in data
            assert "microstructure" in data
            assert "whale_flow" in data

    def test_btc_direct_dossier_endpoint(self):
        resp = client.get("/api/btc/dossier")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("status") == "ok"
        assert data.get("asset") == "BTC"
        assert "greeks" in data
        assert "digital_delta" in data["greeks"]
        assert "digital_gamma" in data["greeks"]
        assert "theta_decay_per_sec_pct" in data["greeks"]
        assert "microstructure" in data
        assert "depth_imbalance_top5" in data["microstructure"]
        assert "whale_flow" in data
        assert "whale_blocks_50plus_yes" in data["whale_flow"]


class TestConcurrencyAndLatencySLA:
    """Fires concurrent bursts to verify sub-200ms latency under multi-threaded load without deadlocks or 500s."""

    def test_concurrent_btc_dossier_requests(self):
        url = "/api/btc/dossier"
        num_requests = 100
        latencies = []
        errors = []

        def req():
            t0 = time.time()
            r = client.get(url)
            elapsed_ms = (time.time() - t0) * 1000.0
            return r.status_code, elapsed_ms, r.json() if r.status_code == 200 else r.text

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(req) for _ in range(num_requests)]
            for f in as_completed(futures):
                status_code, elapsed_ms, payload = f.result()
                latencies.append(elapsed_ms)
                if status_code != 200:
                    errors.append((status_code, payload))

        assert len(errors) == 0, f"Encountered non-200 responses: {errors}"
        max_lat = max(latencies)
        avg_lat = sum(latencies) / len(latencies)
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]

        print(f"\n[Concurrent BTC Dossier] 100 reqs: avg={avg_lat:.2f}ms, p95={p95_lat:.2f}ms, max={max_lat:.2f}ms")
        assert p95_lat < 200.0, f"p95 latency exceeded 200ms SLA: {p95_lat:.2f}ms"
        assert max_lat < 500.0, f"Max latency was unreasonably high: {max_lat:.2f}ms"

    def test_concurrent_multi_asset_dossier_requests(self):
        assets = ["BTC", "btc", "ETH", "eth", "SOL", "sol", "INVALID_COIN", "doge"]
        num_requests = 80
        latencies = []
        errors = []

        def req(idx):
            asset = assets[idx % len(assets)]
            url = f"/api/engine/{asset}/dossier"
            t0 = time.time()
            r = client.get(url)
            elapsed_ms = (time.time() - t0) * 1000.0
            return r.status_code, elapsed_ms

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(req, i) for i in range(num_requests)]
            for f in as_completed(futures):
                status_code, elapsed_ms = f.result()
                latencies.append(elapsed_ms)
                if status_code == 500:
                    errors.append((status_code, elapsed_ms))

        assert len(errors) == 0, f"Encountered 500 internal server errors: {errors}"
        avg_lat = sum(latencies) / len(latencies)
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        print(f"\n[Concurrent Multi-Asset Dossier] 80 reqs: avg={avg_lat:.2f}ms, p95={p95_lat:.2f}ms")
        assert p95_lat < 200.0, f"p95 latency exceeded 200ms SLA: {p95_lat:.2f}ms"


class TestCacheCorruptionAndFallbacks:
    """Stress tests resilience against corrupted or missing cache states."""

    def test_dossier_with_empty_and_corrupt_cache(self):
        with gate._CACHE_LOCK:
            orig_cache = dict(gate._MASTER_CACHE)
            gate._MASTER_CACHE.clear()
            # Inject a corrupted entry with missing sub-dicts
            gate._MASTER_CACHE[("BTC", "CORRUPT")] = {
                "direction": "YES",
                "panel": None,
                "telemetry": None,
                "greeks": "not_a_dict",
                "microstructure": None
            }

        try:
            # Endpoint must not crash with 500
            resp = client.get("/api/btc/dossier")
            assert resp.status_code == 200
            data = resp.json()
            assert "greeks" in data
            assert isinstance(data["greeks"], dict)
            assert "microstructure" in data
            assert isinstance(data["microstructure"], dict)
            assert "whale_flow" in data
            assert isinstance(data["whale_flow"], dict)
        finally:
            with gate._CACHE_LOCK:
                gate._MASTER_CACHE.clear()
                gate._MASTER_CACHE.update(orig_cache)
