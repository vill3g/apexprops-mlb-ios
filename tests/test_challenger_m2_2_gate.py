"""
Adversarial Challenger 2 (challenger_m2_2) Gate Test Suite for Milestone 2.
Adversarially challenges /api/engine/council and /api/engine/status:
1. Invalid query parameters, extreme asset paths, unsupported HTTP methods.
2. Empty, missing, and corrupted cache resilience (zero 500 guarantee).
3. Rapid sequential calls, concurrent multithreaded bursts, and <200ms SLA verification.
4. Strict sports universe isolation and cache purity.
"""

import math
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("IN_PROCESS_WORKER", "0")

from backend.main import app
import backend.btc.gemini_15m_gate as gate
from backend.btc.gemini_15m_gate import _MASTER_CACHE, _CACHE_LOCK
from backend.routes.engine import _DOSSIER_PAYLOAD_CACHE, _DOSSIER_CACHE_LOCK

client = TestClient(app)


# ============================================================================
# FIXTURES
# ============================================================================

@pytest.fixture(autouse=True)
def clean_caches():
    """Isolate cache states between test runs."""
    with _CACHE_LOCK:
        orig_master = dict(_MASTER_CACHE)
    with _DOSSIER_CACHE_LOCK:
        orig_dossier = dict(_DOSSIER_PAYLOAD_CACHE)
    yield
    with _CACHE_LOCK:
        _MASTER_CACHE.clear()
        _MASTER_CACHE.update(orig_master)
    with _DOSSIER_CACHE_LOCK:
        _DOSSIER_PAYLOAD_CACHE.clear()
        _DOSSIER_PAYLOAD_CACHE.update(orig_dossier)


# ============================================================================
# 1. INVALID QUERY PARAMETERS & ASSET PATH ADVERSARIAL CHALLENGES
# ============================================================================

class TestCouncilAndStatusInvalidParams:
    """Stress tests parameter injection, special characters, and edge inputs."""

    @pytest.mark.parametrize("query_param", [
        "",
        "?asset=ETH",
        "?asset=BTC&format=json&debug=true",
        "?foo=bar&baz=123",
        "?<script>alert(1)</script>",
        "?null=None&undefined=NaN",
        "?limit=-99999999999999999999",
        "?offset=99999999999999999999",
        "?' OR '1'='1",
        "?special=" + "%20" * 50,
        "?" + "&".join([f"param_{i}={i}" for i in range(100)]),
    ])
    def test_council_query_param_variations_no_500(self, query_param):
        """Verify GET /api/engine/council handles any query string gracefully without 500."""
        url = f"/api/engine/council{query_param}"
        resp = client.get(url)
        assert resp.status_code in (200, 400, 422), f"Unexpected status {resp.status_code} for {url}"
        assert resp.status_code != 500, f"500 Internal Server Error encountered on {url}"
        if resp.status_code == 200:
            data = resp.json()
            assert "consensus" in data
            assert "lead_trader" in data
            assert "risk_challenger" in data
            assert "math_guards" in data

    @pytest.mark.parametrize("asset", [
        "BTC",
        "btc",
        "bTc",
        "ETH",
        "eth",
        "SOL",
        "sol",
        "DOGE",
        "doge",
        "INVALID_ASSET_XYZ",
        "12345",
        "UNKNOWN_TOKEN",
        "null",
        "none",
        "undefined",
        "true",
        "false",
        "0",
        "-1",
        "KXBTC15M",
        "BTC-USD",
        "SPORTS",
        "NBA",
        "NFL",
        "A" * 256,
        "space%20asset",
        "asset_with_special!@#$",
    ])
    def test_asset_council_variations_no_500(self, asset):
        """Verify GET /api/engine/{asset}/council handles wild/unknown assets without 500."""
        url = f"/api/engine/{asset}/council"
        resp = client.get(url)
        assert resp.status_code in (200, 400, 404, 422), f"Unexpected status {resp.status_code} for {url}"
        assert resp.status_code != 500, f"500 Internal Server Error encountered on {url}"
        if resp.status_code == 200:
            data = resp.json()
            assert "consensus" in data
            assert "lead_trader" in data
            assert "risk_challenger" in data
            assert "asset" in data

    @pytest.mark.parametrize("query_param", [
        "",
        "?universe=sports",
        "?universe=crypto",
        "?universe=BOTH",
        "?universe=UNKNOWN_UNIVERSE",
        "?verbose=true",
        "?refresh=1",
        "?start_time=-1000",
        "?start_time=invalid_timestamp",
        "?start_time=1e12",
        "?format=json",
        "?<script>evil()</script>",
        "?' OR 1=1 --",
        "?" + "&".join([f"k{i}=v{i}" for i in range(50)]),
    ])
    def test_status_query_param_variations_no_500(self, query_param):
        """Verify GET /api/engine/status handles any query string gracefully without 500."""
        url = f"/api/engine/status{query_param}"
        resp = client.get(url)
        assert resp.status_code in (200, 400, 422), f"Unexpected status {resp.status_code} for {url}"
        assert resp.status_code != 500, f"500 Internal Server Error encountered on {url}"
        if resp.status_code == 200:
            data = resp.json()
            assert data.get("status") == "online"
            assert "active_asset" in data
            assert "engine_mode" in data
            assert "universes" in data

    def test_unsupported_methods_return_405_not_500(self):
        """Verify POST/PUT/DELETE return 405 Method Not Allowed, never 500."""
        for path in ["/api/engine/council", "/api/engine/BTC/council", "/api/engine/status"]:
            for method in ["post", "put", "delete", "patch"]:
                caller = getattr(client, method)
                resp = caller(path)
                assert resp.status_code == 405, f"Expected 405 for {method.upper()} {path}, got {resp.status_code}"


# ============================================================================
# 2. EMPTY, MISSING, AND CORRUPTED CACHE RESILIENCE
# ============================================================================

class TestEmptyAndCorruptCacheResilience:
    """Stress tests endpoint resilience under empty, missing, or corrupted in-memory and disk states."""

    def test_council_with_empty_master_cache(self):
        """Verify /api/engine/council responds cleanly when _MASTER_CACHE is empty."""
        with _CACHE_LOCK:
            _MASTER_CACHE.clear()

        resp = client.get("/api/engine/council")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("status") == "ok"
        assert data.get("asset") == "BTC"
        assert "lead_trader" in data
        assert "risk_challenger" in data
        assert "consensus" in data
        assert "math_guards" in data
        assert "live_telemetry" in data
        # Fallback values should be sensible
        assert data["consensus"]["final_direction"] in ("YES", "NO", "PASS")
        assert isinstance(data["consensus"]["final_confidence"], (int, float))

    def test_status_with_empty_master_cache(self):
        """Verify /api/engine/status responds cleanly when _MASTER_CACHE is empty."""
        with _CACHE_LOCK:
            _MASTER_CACHE.clear()

        resp = client.get("/api/engine/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("status") == "online"
        assert data.get("universes", {}).get("crypto") == "ACTIVE"
        assert data.get("universes", {}).get("sports") == "ISOLATED"
        assert isinstance(data.get("response_time_ms"), (int, float))

    def test_council_with_corrupt_master_cache_entries(self):
        """Inject corrupt types and missing schemas into _MASTER_CACHE, verify zero 500s."""
        corrupt_entries = [
            # Corrupted key types
            ("INVALID_KEY_STR", {"direction": "YES"}),
            (12345, {"direction": "YES"}),
            (None, {"direction": "YES"}),
            ((), {"direction": "YES"}),
            # Corrupted value types
            (("BTC", "T1", False), "NOT_A_DICT"),
            (("BTC", "T2", False), None),
            (("BTC", "T3", False), 42),
            (("BTC", "T4", False), [1, 2, 3]),
            # Dict with corrupt/missing council sub-dicts
            (("BTC", "T5", False), {"direction": "YES", "council": "CORRUPT_COUNCIL"}),
            (("BTC", "T6", False), {"direction": "YES", "council": None}),
            (("BTC", "T7", False), {"direction": "YES", "council": {"lead_trader": None, "risk_challenger": None}}),
            (("BTC", "T8", False), {"direction": "YES", "council": {"consensus": "NOT_DICT"}}),
            (("BTC", "T9", False), {"direction": "YES", "council": {"math_guards": "NOT_DICT"}}),
            (("BTC", "T10", False), {"panel": None, "telemetry": None}),
            # NaN and Inf values
            (("BTC", "T11", False), {"direction": "YES", "confidence": float("nan"), "spot": float("inf")}),
        ]

        with _CACHE_LOCK:
            _MASTER_CACHE.clear()
            for k, v in corrupt_entries:
                _MASTER_CACHE[k] = v

        # Both endpoints should survive corrupted cache without raising 500
        resp_council = client.get("/api/engine/council")
        assert resp_council.status_code == 200
        data_c = resp_council.json()
        assert "consensus" in data_c
        assert data_c.get("status") == "ok"

        resp_status = client.get("/api/engine/status")
        assert resp_status.status_code == 200
        data_s = resp_status.json()
        assert data_s.get("status") == "online"

    def test_council_with_nonexistent_or_corrupt_decision_file(self, tmp_path):
        """Verify behavior when LATEST_DECISION_PATH points to non-existent or invalid JSON."""
        corrupt_json_file = str(tmp_path / "corrupt_decision.json")
        with open(corrupt_json_file, "w") as f:
            f.write("{NOT_VALID_JSON: 1234, ...}")

        with _CACHE_LOCK:
            _MASTER_CACHE.clear()

        with patch("backend.btc.gemini_15m_gate.LATEST_DECISION_PATH", corrupt_json_file):
            resp = client.get("/api/engine/council")
            assert resp.status_code == 200
            data = resp.json()
            assert data.get("status") == "ok"
            assert "consensus" in data

    def test_council_with_extreme_spot_streamer_values(self):
        """Verify council payload building survives spot streamer returning extreme/abnormal values."""
        extreme_spots = [0.0, -100.0, 1e12, 1e-6]
        for extreme_spot in extreme_spots:
            with patch("backend.btc.spot_streamer.get_live_spot_price", return_value=extreme_spot):
                with _CACHE_LOCK:
                    _MASTER_CACHE.clear()
                resp = client.get("/api/engine/council")
                assert resp.status_code == 200
                data = resp.json()
                assert data.get("status") == "ok"
                assert "live_telemetry" in data
                assert data["live_telemetry"]["spot"] == extreme_spot


# ============================================================================
# 3. RAPID SEQUENTIAL & CONCURRENT MULTITHREADED SLA (<200ms)
# ============================================================================

class TestRapidSequentialAndConcurrencySLA:
    """Stress tests high-frequency and parallel calls against latency SLA (<200ms) and zero-500 rule."""

    def test_rapid_sequential_council_calls(self):
        """Verify 100 rapid sequential calls to /api/engine/council all pass <200ms SLA."""
        latencies = []
        for _ in range(100):
            t0 = time.perf_counter()
            resp = client.get("/api/engine/council")
            lat_ms = (time.perf_counter() - t0) * 1000.0
            assert resp.status_code == 200
            latencies.append(lat_ms)

        avg_lat = sum(latencies) / len(latencies)
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        max_lat = max(latencies)

        print(f"\n[Rapid Sequential Council] 100 reqs: avg={avg_lat:.2f}ms, p95={p95_lat:.2f}ms, max={max_lat:.2f}ms")
        assert p95_lat < 200.0, f"p95 latency exceeded 200ms SLA: {p95_lat:.2f}ms"
        assert avg_lat < 50.0, f"Average council latency too high: {avg_lat:.2f}ms"

    def test_rapid_sequential_status_calls(self):
        """Verify 100 rapid sequential calls to /api/engine/status all pass <200ms SLA."""
        latencies = []
        for _ in range(100):
            t0 = time.perf_counter()
            resp = client.get("/api/engine/status")
            lat_ms = (time.perf_counter() - t0) * 1000.0
            assert resp.status_code == 200
            latencies.append(lat_ms)

        avg_lat = sum(latencies) / len(latencies)
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        max_lat = max(latencies)

        print(f"\n[Rapid Sequential Status] 100 reqs: avg={avg_lat:.2f}ms, p95={p95_lat:.2f}ms, max={max_lat:.2f}ms")
        assert p95_lat < 200.0, f"p95 latency exceeded 200ms SLA: {p95_lat:.2f}ms"
        assert avg_lat < 50.0, f"Average status latency too high: {avg_lat:.2f}ms"

    def test_concurrent_council_requests(self):
        """16 concurrent threads making 100 requests to /api/engine/council."""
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

        assert len(errors) == 0, f"Encountered non-200 responses on concurrent council: {errors}"
        avg_lat = sum(latencies) / len(latencies)
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        max_lat = max(latencies)

        print(f"\n[Concurrent Council] 100 reqs (16 workers): avg={avg_lat:.2f}ms, p95={p95_lat:.2f}ms, max={max_lat:.2f}ms")
        assert p95_lat < 200.0, f"p95 latency exceeded 200ms SLA: {p95_lat:.2f}ms"

    def test_concurrent_status_requests(self):
        """16 concurrent threads making 100 requests to /api/engine/status."""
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

        assert len(errors) == 0, f"Encountered non-200 responses on concurrent status: {errors}"
        avg_lat = sum(latencies) / len(latencies)
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        max_lat = max(latencies)

        print(f"\n[Concurrent Status] 100 reqs (16 workers): avg={avg_lat:.2f}ms, p95={p95_lat:.2f}ms, max={max_lat:.2f}ms")
        assert p95_lat < 200.0, f"p95 latency exceeded 200ms SLA: {p95_lat:.2f}ms"

    def test_concurrent_mixed_endpoints_barrage(self):
        """Barrage of 120 concurrent requests across council, asset-council, and status."""
        endpoints = [
            "/api/engine/council",
            "/api/engine/BTC/council",
            "/api/engine/ETH/council",
            "/api/engine/SOL/council",
            "/api/engine/status",
            "/api/engine/status?universe=crypto",
            "/api/engine/status?universe=sports",
        ]
        num_requests = 120
        latencies = []
        errors = []

        def req(idx):
            url = endpoints[idx % len(endpoints)]
            t0 = time.perf_counter()
            r = client.get(url)
            lat_ms = (time.perf_counter() - t0) * 1000.0
            return r.status_code, lat_ms, url

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(req, i) for i in range(num_requests)]
            for f in as_completed(futures):
                sc, lat, url = f.result()
                latencies.append(lat)
                if sc != 200:
                    errors.append((sc, lat, url))

        assert len(errors) == 0, f"Encountered non-200 responses during mixed barrage: {errors}"
        avg_lat = sum(latencies) / len(latencies)
        p95_lat = sorted(latencies)[int(len(latencies) * 0.95)]
        max_lat = max(latencies)

        print(f"\n[Concurrent Mixed Barrage] 120 reqs (16 workers): avg={avg_lat:.2f}ms, p95={p95_lat:.2f}ms, max={max_lat:.2f}ms")
        assert p95_lat < 200.0, f"p95 latency exceeded 200ms SLA: {p95_lat:.2f}ms"


# ============================================================================
# 4. STRICT SPORTS UNIVERSE ISOLATION & PURITY
# ============================================================================

class TestStrictSportsUniverseIsolation:
    """Stress tests absolute isolation between Sports and Crypto universes."""

    def test_status_explicit_universe_isolation_contract(self):
        """Verify /api/engine/status explicitly reports sports as ISOLATED."""
        resp = client.get("/api/engine/status")
        assert resp.status_code == 200
        data = resp.json()
        assert "universes" in data, "Engine status missing 'universes' mapping"
        universes = data["universes"]
        assert universes.get("crypto") == "ACTIVE", f"Crypto universe should be ACTIVE, got {universes.get('crypto')}"
        assert universes.get("sports") == "ISOLATED", f"Sports universe should be ISOLATED, got {universes.get('sports')}"

    def test_status_calls_do_not_pollute_crypto_caches(self):
        """Verify calling /api/engine/status leaves _MASTER_CACHE completely untouched."""
        with _CACHE_LOCK:
            initial_cache_keys = set(_MASTER_CACHE.keys())

        # Repeated calls
        for _ in range(10):
            resp = client.get("/api/engine/status")
            assert resp.status_code == 200

        with _CACHE_LOCK:
            final_cache_keys = set(_MASTER_CACHE.keys())

        assert initial_cache_keys == final_cache_keys, "Cache keys were mutated by status calls"

    def test_council_calls_do_not_pollute_crypto_master_cache(self):
        """Verify calling /api/engine/council does not inject unexpected cache keys into _MASTER_CACHE."""
        with _CACHE_LOCK:
            initial_cache_keys = set(_MASTER_CACHE.keys())

        for asset in ["BTC", "ETH", "SOL"]:
            resp = client.get(f"/api/engine/{asset}/council")
            assert resp.status_code == 200

        with _CACHE_LOCK:
            final_cache_keys = set(_MASTER_CACHE.keys())

        # Calling council endpoints must be read-only on _MASTER_CACHE
        assert initial_cache_keys == final_cache_keys, "Council read endpoints mutated _MASTER_CACHE"

    def test_council_never_contains_sports_tickers(self):
        """Verify /api/engine/council returns crypto assets only, never leaking sports tickers."""
        resp = client.get("/api/engine/council")
        assert resp.status_code == 200
        data = resp.json()
        asset = data.get("asset", "")
        assert asset in ("BTC", "ETH", "SOL"), f"Council returned unexpected asset: {asset}"

        # Ensure no sports-related keys leaked into council payload
        sports_indicators = ["KXNFL", "KXMLB", "KXNHL", "KXNPB", "KXKBO", "parlay", "ladder"]
        raw_str = resp.text.upper()
        for ind in sports_indicators:
            assert ind not in raw_str, f"Found sports leak '{ind}' in crypto council payload"
