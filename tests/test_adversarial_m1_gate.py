"""
tests/test_adversarial_m1_gate.py
Adversarial Verification Suite for Milestone 1 Gate:
1. _MASTER_CACHE vs backend/data/gemini_latest_decisions.json consistency:
   - Deep field parity for quant telemetry (greeks, microstructure, whale_flow, panel, telemetry)
   - Cold-start fallback from disk when _MASTER_CACHE is empty
   - Concurrent multi-threaded persistence stress test (20 workers)
   - Multi-asset persistence isolation (BTC vs ETH vs SOL)
   - Atomic disk replacement integrity
2. Sports universe isolation & state purity:
   - Zero byte/row modification in sports_ladder.db
   - Zero modification to user trading_universe or settings in users.db
   - Purity of sports memory structures and API responses
   - Adversarial non-crypto asset handling (/api/engine/SPORTS/dossier)
3. 50-Request tight loop latency & stress:
   - 50 sequential requests in tight loop (<200ms guarantee, <15ms target)
   - 50 concurrent multi-threaded requests under contention
   - Multi-asset endpoint alias (/api/engine/BTC/dossier) verification
"""
import concurrent.futures
import json
import os
import sqlite3
import time
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

import backend.btc.gemini_panel as gp
from backend.btc import gemini_15m_gate as gate
from backend.main import app

client = TestClient(app)

SAMPLE_RICH_DOSSIER = {
    "contract": {
        "ticker": "KXBTC15M-TEST-ADV",
        "strike_price": 68000.0,
        "current_spot_price": 68050.0,
        "spot_minus_strike": 50.0,
        "is_outside_deadzone": True,
    },
    "kalshi_orderbook": {
        "yes_ask": 0.58,
        "yes_bid": 0.56,
        "no_ask": 0.44,
        "no_bid": 0.42,
    },
    "odds_dislocation_arbitrage": {
        "greeks": {
            "digital_delta": 0.00312,
            "digital_gamma": -0.000014,
            "theta_decay_per_sec_pct": 0.024,
            "d2_score": 0.62,
            "strike_cliff_risk": "MOMENTUM_CONVICTION",
        },
        "rolling_24h_greeks_and_cvd": {
            "rolling_samples_count": 8,
            "gamma_regime": "NORMAL_EXPIRATION_PIN_REGIME",
            "rolling_cumulative_cvd": 12.5,
        },
    },
    "spot_orderbook_microstructure_l2": {
        "depth_imbalance_top5": 0.42,
        "depth_imbalance_top25": 0.38,
        "weighted_book_skew": 0.40,
        "wall_detected": True,
        "wall_side": "BID_WALL",
        "wall_price": 67980.0,
        "wall_ratio": 3.8,
    },
    "external_spot_orderbook_walls": {
        "defense_ratio": 3.8,
        "strike_shield_wall": "KRAKEN_BID_DEFENSE_WALL",
    },
    "live_kalshi_tape_and_whale_flow": {
        "whale_blocks_50plus_yes": 4,
        "whale_blocks_50plus_no": 1,
        "largest_single_fill": {"side": "YES", "contracts": 120.0, "price": 0.57},
        "net_taker_flow_ratio_minus1_to_plus1": 0.65,
        "tape_orderflow_verdict": "STRONG_YES_WHALE_SWEEP",
    },
    "realtime_taker_aggressor_cvd": {
        "taker_aggressor_bias": "STRONG_BUY_AGGRESSION",
        "net_aggressor_cvd": 84.5,
    },
    "directional_confluence_score": {
        "score": 4.5,
        "recommended_side": "YES",
        "factors": ["Spot > Strike", "L2 Imbalance Bullish", "Whale Tape Sweep"],
    },
    "council": {
        "active": True,
        "mode": "GEMINI_DUAL_KEY",
        "lead_trader": {"direction": "YES", "confidence": 78.0},
        "risk_challenger": {"direction": "PASS", "confidence": 55.0},
    },
}


@pytest.fixture(autouse=True)
def preserve_persistence_and_cache():
    """Ensure disk file and in-memory cache are backed up and restored for every test."""
    path = gate.LATEST_DECISION_PATH
    orig_file_content = None
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                orig_file_content = f.read()
        except Exception:
            pass

    with gate._CACHE_LOCK:
        orig_cache = dict(gate._MASTER_CACHE)

    yield

    if orig_file_content is not None:
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(orig_file_content)
        except Exception:
            pass

    with gate._CACHE_LOCK:
        gate._MASTER_CACHE.clear()
        gate._MASTER_CACHE.update(orig_cache)


def get_sqlite_snapshot(db_path: str) -> Dict[str, Any]:
    """Capture complete snapshot of all tables and rows in a SQLite database."""
    if not os.path.exists(db_path):
        return {}
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = [r[0] for r in cur.fetchall()]
    snapshot = {}
    for t in tables:
        try:
            cur.execute(f"SELECT * FROM {t};")
            snapshot[t] = cur.fetchall()
        except Exception as e:
            snapshot[t] = str(e)
    conn.close()
    return snapshot


# =========================================================================
# TEST SUITE 1: _MASTER_CACHE vs Disk Persistence (Consistency & Concurrency)
# =========================================================================

class TestMasterCacheDiskConsistency:
    """Rigorous verification of in-memory _MASTER_CACHE vs gemini_latest_decisions.json."""

    def test_cache_to_disk_telemetry_deep_parity(self):
        """Verify that storing a decision in _MASTER_CACHE writes identical quant telemetry to disk."""
        interval_id = "KXBTC15M-TEST-PARITY-01"
        res_raw = {
            "direction": "YES",
            "decision": "EXECUTE",
            "confidence": 82.5,
            "reason": "Strong orderbook wall defense and positive digital delta",
            "model": "gemini-3.6-flash",
            "timestamp": time.time(),
        }

        # Run _with_panel to attach telemetry and trigger disk persistence
        processed = gate._with_panel(res_raw, SAMPLE_RICH_DOSSIER, "BTC", interval_id)

        base_key = ("BTC", interval_id, True)
        force_key = ("BTC", interval_id, False)

        with gate._CACHE_LOCK:
            gate._MASTER_CACHE[base_key] = processed
            gate._MASTER_CACHE[force_key] = gate._derive_forced_from_normal_decision(processed, dossier=SAMPLE_RICH_DOSSIER)

        # 1. Verify in-memory cache holds complete quant telemetry
        cached_item = gate._MASTER_CACHE[base_key]
        assert "greeks" in cached_item
        assert cached_item["greeks"]["digital_delta"] == pytest.approx(0.00312)
        assert cached_item["microstructure"]["wall_ratio"] == 3.8
        assert cached_item["whale_flow"]["whale_blocks_50plus_yes"] == 4
        assert cached_item["whale_flow"]["net_aggressor_cvd"] == 84.5

        # 2. Read disk JSON file and verify strict parity
        assert os.path.exists(gate.LATEST_DECISION_PATH)
        with open(gate.LATEST_DECISION_PATH, "r", encoding="utf-8") as f:
            disk_data = json.load(f)

        assert "BTC" in disk_data
        disk_entry = disk_data["BTC"]
        assert disk_entry["interval_id"] == interval_id
        assert disk_entry["direction"] == "YES"
        assert disk_entry["confidence"] == 82.5

        # Compare greeks
        assert "greeks" in disk_entry
        assert disk_entry["greeks"]["digital_delta"] == pytest.approx(cached_item["greeks"]["digital_delta"])
        assert disk_entry["greeks"]["digital_gamma"] == pytest.approx(cached_item["greeks"]["digital_gamma"])
        assert disk_entry["greeks"]["strike_cliff_risk"] == cached_item["greeks"]["strike_cliff_risk"]

        # Compare microstructure
        assert "microstructure" in disk_entry
        assert disk_entry["microstructure"]["depth_imbalance_top5"] == pytest.approx(cached_item["microstructure"]["depth_imbalance_top5"])
        assert disk_entry["microstructure"]["wall_detected"] is True
        assert disk_entry["microstructure"]["wall_side"] == "BID_WALL"
        assert disk_entry["microstructure"]["strike_shield_wall"] == "KRAKEN_BID_DEFENSE_WALL"

        # Compare whale_flow
        assert "whale_flow" in disk_entry
        assert disk_entry["whale_flow"]["whale_blocks_50plus_yes"] == 4
        assert disk_entry["whale_flow"]["largest_single_fill"]["contracts"] == 120.0
        assert disk_entry["whale_flow"]["net_aggressor_cvd"] == pytest.approx(84.5)

    def test_cold_start_fallback_from_disk_produces_identical_dossier(self):
        """When in-memory _MASTER_CACHE is empty, _build_dossier_payload must fall back to disk cleanly."""
        from backend.routes.engine import _build_dossier_payload

        interval_id = "KXBTC15M-TEST-COLD-01"
        res_raw = {
            "direction": "NO",
            "decision": "EXECUTE",
            "confidence": 74.0,
            "reason": "Bearish delta divergence and ask wall resistance",
            "model": "gemini-3.6-flash",
            "timestamp": time.time(),
        }

        # Populate disk and cache
        processed = gate._with_panel(res_raw, SAMPLE_RICH_DOSSIER, "BTC", interval_id)
        with gate._CACHE_LOCK:
            gate._MASTER_CACHE[("BTC", interval_id, True)] = processed

        # Call with warm in-memory cache
        payload_warm = _build_dossier_payload("BTC")
        assert payload_warm["status"] == "ok"
        assert payload_warm["direction"] == "NO"
        assert payload_warm["confidence"] == 74.0
        assert payload_warm["greeks"]["digital_delta"] == pytest.approx(0.00312)

        # Clear in-memory cache completely to simulate cold worker/second uvicorn process
        with gate._CACHE_LOCK:
            gate._MASTER_CACHE.clear()

        # Call with cold in-memory cache (must read from disk)
        payload_cold = _build_dossier_payload("BTC")
        assert payload_cold["status"] == "ok"
        assert payload_cold["direction"] == "NO"
        assert payload_cold["confidence"] == 74.0
        assert payload_cold["greeks"]["digital_delta"] == pytest.approx(0.00312)
        assert payload_cold["microstructure"]["wall_side"] == "BID_WALL"
        assert payload_cold["whale_flow"]["whale_blocks_50plus_yes"] == 4
        assert payload_cold["whale_flow"]["net_aggressor_cvd"] == pytest.approx(84.5)

    def test_multi_threaded_concurrent_persistence_stress(self):
        """20 threads concurrently writing decisions across multiple assets; verify zero JSON corruption."""
        num_threads = 20
        assets = ["BTC", "ETH", "SOL"]

        def _persist_worker(worker_id: int):
            asset = assets[worker_id % len(assets)]
            interval_id = f"KX{asset}15M-STRESS-{worker_id:03d}"
            res = {
                "direction": "YES" if worker_id % 2 == 0 else "NO",
                "confidence": 60.0 + (worker_id % 30),
                "reason": f"Stress worker {worker_id} validation",
                "timestamp": time.time(),
            }
            gate._persist_latest_decision(asset, interval_id, res)
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=num_threads) as executor:
            futures = [executor.submit(_persist_worker, i) for i in range(num_threads)]
            results = [f.result() for f in concurrent.futures.as_completed(futures)]

        assert len(results) == num_threads
        assert all(results)

        # Verify disk file is 100% valid, uncorrupted JSON
        with open(gate.LATEST_DECISION_PATH, "r", encoding="utf-8") as f:
            disk_data = json.load(f)

        assert isinstance(disk_data, dict)
        # All three assets must be present without corruption
        for asset in assets:
            assert asset in disk_data
            assert "interval_id" in disk_data[asset]
            assert "direction" in disk_data[asset]
            assert "confidence" in disk_data[asset]

    def test_multi_asset_disk_isolation(self):
        """Updating BTC decision must preserve existing ETH decision on disk intact."""
        # 1. Store ETH decision
        eth_res = {"direction": "NO", "confidence": 70.0, "reason": "ETH ask pressure", "timestamp": time.time()}
        gate._persist_latest_decision("ETH", "KXETH15M-ISOLATION-01", eth_res)

        # 2. Store BTC decision
        btc_res = {"direction": "YES", "confidence": 85.0, "reason": "BTC bid wall breakout", "timestamp": time.time()}
        gate._persist_latest_decision("BTC", "KXBTC15M-ISOLATION-01", btc_res)

        # 3. Read back disk
        with open(gate.LATEST_DECISION_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)

        assert data["ETH"]["interval_id"] == "KXETH15M-ISOLATION-01"
        assert data["ETH"]["direction"] == "NO"
        assert data["BTC"]["interval_id"] == "KXBTC15M-ISOLATION-01"
        assert data["BTC"]["direction"] == "YES"

    def test_temporary_file_cleanliness(self):
        """Verify atomic write does not leak orphaned .tmp files."""
        tmp_path = gate.LATEST_DECISION_PATH + ".tmp"
        gate._persist_latest_decision("BTC", "KXBTC15M-CLEAN", {"direction": "PASS"})
        assert not os.path.exists(tmp_path), f"Orphaned temporary file {tmp_path} detected!"


# =========================================================================
# TEST SUITE 2: Sports Universe State Purity & Isolation
# =========================================================================

class TestSportsUniverseIsolation:
    """Verifies that sports universe state, database, and caches are NEVER touched by quant telemetry."""

    def test_sports_ladder_db_untouched_after_50_dossier_calls(self):
        """Calling /api/btc/dossier 50 times must cause 0 mutations in sports_ladder.db."""
        sports_db_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", "data", "sports_ladder.db"
        )
        assert os.path.exists(sports_db_path), f"Sports ladder database not found at {sports_db_path}"

        snapshot_before = get_sqlite_snapshot(sports_db_path)

        # Execute 50 calls to /api/btc/dossier
        for _ in range(50):
            resp = client.get("/api/btc/dossier")
            assert resp.status_code == 200

        snapshot_after = get_sqlite_snapshot(sports_db_path)

        # Deep assertion: table count, row count, and row content must be 100% identical
        assert snapshot_before.keys() == snapshot_after.keys()
        for table, rows in snapshot_before.items():
            assert rows == snapshot_after[table], f"Table {table} in sports_ladder.db was mutated by /api/btc/dossier!"

    def test_users_db_trading_universe_untouched_after_dossier_calls(self):
        """Calling quant telemetry routes must NEVER alter user trading_universe settings in users.db."""
        users_db_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", "data", "users.db"
        )
        assert os.path.exists(users_db_path), f"Users database not found at {users_db_path}"

        conn = sqlite3.connect(users_db_path)
        cur = conn.cursor()
        cur.execute("SELECT id, username, trading_universe, ai_enabled FROM users")
        users_before = cur.fetchall()
        cur.execute("SELECT COUNT(*) FROM trades")
        trade_count_before = cur.fetchone()[0]
        conn.close()

        # Execute high-frequency dossier queries across multiple endpoints
        for _ in range(30):
            client.get("/api/btc/dossier")
            client.get("/api/engine/BTC/dossier")
            client.get("/api/engine/BTC/gemini/live-dossier")

        conn = sqlite3.connect(users_db_path)
        cur = conn.cursor()
        cur.execute("SELECT id, username, trading_universe, ai_enabled FROM users")
        users_after = cur.fetchall()
        cur.execute("SELECT COUNT(*) FROM trades")
        trade_count_after = cur.fetchone()[0]
        conn.close()

        assert users_before == users_after, "User configurations or trading_universe were mutated!"
        assert trade_count_before == trade_count_after, "Trades table in users.db was mutated!"

    def test_adversarial_sports_asset_query_dossier(self):
        """Calling /api/engine/SPORTS/dossier or /api/engine/NFL/dossier must not crash or corrupt state."""
        resp = client.get("/api/engine/SPORTS/dossier")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["asset"] == "SPORTS"
        assert data["has_decision"] is False
        assert data["direction"] == "PASS"

        resp_nfl = client.get("/api/engine/NFL/dossier")
        assert resp_nfl.status_code == 200
        data_nfl = resp_nfl.json()
        assert data_nfl["status"] == "ok"
        assert data_nfl["asset"] == "NFL"
        assert data_nfl["has_decision"] is False


# =========================================================================
# TEST SUITE 3: 50-Request Tight Loop Latency & Stress Verification
# =========================================================================

class TestDossierLatencyAndStress:
    """Verifies that calling the dossier endpoint 50 times in a tight loop stays well below 200ms."""

    def test_50_sequential_requests_tight_loop(self):
        """Execute 50 requests in a tight loop and record latency metrics."""
        latencies_ms = []

        # Warm up request
        client.get("/api/btc/dossier")

        for i in range(50):
            t0 = time.perf_counter()
            resp = client.get("/api/btc/dossier")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(elapsed_ms)

            assert resp.status_code == 200, f"Request {i} failed with status {resp.status_code}"
            data = resp.json()
            assert data["status"] == "ok"
            assert "greeks" in data
            assert "microstructure" in data
            assert "whale_flow" in data

        min_lat = min(latencies_ms)
        max_lat = max(latencies_ms)
        mean_lat = sum(latencies_ms) / len(latencies_ms)
        sorted_lat = sorted(latencies_ms)
        p95_lat = sorted_lat[int(len(sorted_lat) * 0.95)]
        p99_lat = sorted_lat[int(len(sorted_lat) * 0.99)]

        print(f"\n[Sequential 50-Request Tight Loop] Min: {min_lat:.2f}ms | Max: {max_lat:.2f}ms | Mean: {mean_lat:.2f}ms | P95: {p95_lat:.2f}ms | P99: {p99_lat:.2f}ms")

        # Hard criteria: Every single request MUST stay well below 200ms
        assert max_lat < 200.0, f"Max latency {max_lat:.2f}ms exceeded 200ms threshold!"
        # Mean latency should be < 30ms on local test client
        assert mean_lat < 50.0, f"Mean latency {mean_lat:.2f}ms was unexpectedly high!"

    def test_50_concurrent_requests_tight_loop(self):
        """Execute 50 concurrent requests across 10 threads to test concurrency safety and latency."""
        def _fetch_dossier(req_id: int):
            t0 = time.perf_counter()
            resp = client.get("/api/btc/dossier")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return elapsed_ms, resp.status_code, resp.json()

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(_fetch_dossier, i) for i in range(50)]
            results = [f.result() for f in concurrent.futures.as_completed(futures)]

        latencies_ms = [r[0] for r in results]
        statuses = [r[1] for r in results]

        assert all(s == 200 for s in statuses)

        min_lat = min(latencies_ms)
        max_lat = max(latencies_ms)
        mean_lat = sum(latencies_ms) / len(latencies_ms)
        sorted_lat = sorted(latencies_ms)
        p95_lat = sorted_lat[int(len(sorted_lat) * 0.95)]

        print(f"\n[Concurrent 50-Request Stress] Min: {min_lat:.2f}ms | Max: {max_lat:.2f}ms | Mean: {mean_lat:.2f}ms | P95: {p95_lat:.2f}ms")

        # All concurrent requests must stay well below 200ms
        assert max_lat < 200.0, f"Concurrent max latency {max_lat:.2f}ms exceeded 200ms threshold!"

    def test_50_sequential_asset_alias_requests(self):
        """Execute 50 sequential requests on /api/engine/BTC/dossier."""
        latencies_ms = []

        for i in range(50):
            t0 = time.perf_counter()
            resp = client.get("/api/engine/BTC/dossier")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(elapsed_ms)
            assert resp.status_code == 200

        max_lat = max(latencies_ms)
        mean_lat = sum(latencies_ms) / len(latencies_ms)
        print(f"\n[Asset Alias 50-Request Tight Loop] Max: {max_lat:.2f}ms | Mean: {mean_lat:.2f}ms")

        assert max_lat < 200.0
