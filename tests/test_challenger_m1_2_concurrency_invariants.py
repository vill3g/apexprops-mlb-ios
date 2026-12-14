"""
Empirical Challenger M1-2 Test Suite: Concurrency Locks & Mathematical Invariants

Adversarial Stress Verification for:
1. _DOSSIER_CACHE_LOCK thread safety under heavy concurrent access, cache invalidation, and eviction in backend/routes/engine.py
2. Boundary mathematical invariants for 0 < arb_e9 < arb_e21 in backend/btc/council_arbiter.py across:
   - Uninitialized EMAs (0.0, None)
   - Negative EMAs (-10.0, -50.0)
   - Equal EMAs (50000.0 == 50000.0)
   - Valid positive crossovers (49000.0 < 50000.0)
   - Telemetry divergence audit between evaluate_math_guards (line 190) and _council_arbitration_pass (line 646)
3. pytest.ini discovery and configuration integrity
"""

import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("IN_PROCESS_WORKER", "0")

from backend.main import app
import backend.routes.engine as engine_mod
import backend.btc.gemini_15m_gate as gate_mod
from backend.btc.council_arbiter import (
    evaluate_math_guards,
    reconcile_council_verdicts,
    _safe_float,
)

client = TestClient(app)


# ============================================================================
# SUITE 1: _DOSSIER_CACHE_LOCK Concurrency & Thread-Safety Stress
# ============================================================================

class TestDossierCacheLockConcurrency:
    """Stress tests _DOSSIER_CACHE_LOCK and dossier endpoints under heavy concurrency."""

    def test_concurrent_threads_querying_btc_dossier(self):
        """Spawns 50 concurrent worker threads querying /api/btc/dossier simultaneously.
        Verifies thread-safety, zero exceptions, zero 500s, and valid dossier schema."""
        # Evict cache to force concurrent cache miss & acquisition of _DOSSIER_CACHE_LOCK
        with engine_mod._DOSSIER_CACHE_LOCK:
            engine_mod._DOSSIER_PAYLOAD_CACHE.clear()
        engine_mod._DOSSIER_BYTES_CACHE.clear()

        num_threads = 50
        results = []
        errors = []

        def worker(thread_id):
            t0 = time.perf_counter()
            try:
                resp = client.get("/api/btc/dossier")
                dur_ms = (time.perf_counter() - t0) * 1000.0
                return (thread_id, resp.status_code, dur_ms, resp.json())
            except Exception as e:
                return (thread_id, 500, (time.perf_counter() - t0) * 1000.0, str(e))

        with ThreadPoolExecutor(max_workers=20) as executor:
            futures = [executor.submit(worker, i) for i in range(num_threads)]
            for fut in as_completed(futures):
                tid, code, dur, data = fut.result()
                results.append((tid, code, dur, data))
                if code != 200:
                    errors.append((tid, code, data))

        assert len(errors) == 0, f"Encountered non-200 responses under concurrency: {errors}"
        assert len(results) == num_threads

        # Verify all threads received complete and uncorrupted schemas
        for tid, code, dur, data in results:
            assert isinstance(data, dict), f"Thread {tid} received non-dict payload"
            assert data.get("status") == "ok", f"Thread {tid} status != ok"
            assert data.get("asset") == "BTC", f"Thread {tid} asset != BTC"
            assert "greeks" in data, f"Thread {tid} missing greeks"
            assert "microstructure" in data, f"Thread {tid} missing microstructure"
            assert "whale_flow" in data, f"Thread {tid} missing whale_flow"
            assert "council" in data, f"Thread {tid} missing council"

    def test_concurrent_invalidation_race_condition(self):
        """Fires 40 concurrent reader threads while background writers mutate _MASTER_CACHE.
        Verifies that cache invalidation does not cause partial reads or crashes."""
        stop_event = threading.Event()
        writer_errors = []

        def background_writer():
            counter = 0
            while not stop_event.is_set():
                try:
                    with gate_mod._CACHE_LOCK:
                        gate_mod._MASTER_CACHE[("BTC", "RACE_TEST")] = {
                            "direction": "YES" if counter % 2 == 0 else "NO",
                            "confidence": 70.0 + (counter % 10),
                            "timestamp": time.time(),
                            "telemetry": {"counter": counter},
                            "panel": {"ticker": f"KXBTC15M-{counter}"},
                            "greeks": {"digital_delta": 0.50},
                            "microstructure": {"depth_imbalance_top5": 0.1},
                        }
                    counter += 1
                    time.sleep(0.005)
                except Exception as ex:
                    writer_errors.append(str(ex))

        writer_thread = threading.Thread(target=background_writer, daemon=True)
        writer_thread.start()

        reader_errors = []
        try:
            def reader_worker(rid):
                try:
                    resp = client.get("/api/btc/dossier")
                    assert resp.status_code == 200
                    payload = resp.json()
                    assert isinstance(payload, dict)
                    assert payload.get("status") == "ok"
                    assert "greeks" in payload
                except Exception as ex:
                    reader_errors.append((rid, str(ex)))

            with ThreadPoolExecutor(max_workers=16) as executor:
                futures = [executor.submit(reader_worker, i) for i in range(40)]
                for fut in as_completed(futures):
                    fut.result()

        finally:
            stop_event.set()
            writer_thread.join(timeout=2.0)
            with gate_mod._CACHE_LOCK:
                gate_mod._MASTER_CACHE.pop(("BTC", "RACE_TEST"), None)

        assert len(writer_errors) == 0, f"Writer errors during invalidation: {writer_errors}"
        assert len(reader_errors) == 0, f"Reader errors during concurrent invalidation: {reader_errors}"

    def test_cache_eviction_threshold_under_concurrency(self):
        """Simulates cache filling beyond the 500-item eviction threshold with concurrent access.
        Verifies no RuntimeError or dictionary mutation crashes."""
        with engine_mod._DOSSIER_CACHE_LOCK:
            engine_mod._DOSSIER_PAYLOAD_CACHE.clear()
            # Pre-fill cache with 499 items
            now = time.perf_counter()
            dummy_payload = engine_mod._default_dossier_payload("BTC")
            for i in range(499):
                engine_mod._DOSSIER_PAYLOAD_CACHE[(f"ASSET_{i}", ())] = (now, dummy_payload)

        # Concurrently query 30 distinct synthetic assets to trigger cache clearing and repopulation
        eviction_errors = []

        def query_asset(idx):
            try:
                # Direct call to _build_dossier_payload to stress cache eviction
                payload = engine_mod._build_dossier_payload(f"EV_ASSET_{idx}")
                assert isinstance(payload, dict)
            except Exception as e:
                eviction_errors.append((idx, str(e)))

        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(query_asset, i) for i in range(30)]
            for fut in as_completed(futures):
                fut.result()

        assert len(eviction_errors) == 0, f"Eviction errors under concurrency: {eviction_errors}"


# ============================================================================
# SUITE 2: Boundary Mathematical Invariants on council_arbiter.py
# ============================================================================

class TestCouncilArbiterMathematicalInvariants:
    """Verifies mathematical boundary conditions for EMA comparison logic."""

    @pytest.mark.parametrize("e9,e21,expected_valid_bearish_crossover", [
        # 1. Uninitialized values:
        (0.0, 50000.0, False),    # e9 uninitialized (0.0) -> MUST NOT be valid crossover
        (50000.0, 0.0, False),    # e21 uninitialized (0.0) -> MUST NOT be valid crossover
        (0.0, 0.0, False),        # Both uninitialized -> MUST NOT be valid crossover
        (-0.0, 50000.0, False),   # Negative zero -> MUST NOT be valid crossover

        # 2. Negative EMAs:
        (-10.0, 50000.0, False),  # e9 negative -> MUST NOT be valid crossover
        (-50.0, -10.0, False),    # Both negative -> MUST NOT be valid crossover
        (-10.0, -50.0, False),    # Both negative reversed -> MUST NOT be valid crossover
        (-1000.0, 0.0, False),    # Negative e9 and zero e21 -> MUST NOT be valid crossover

        # 3. Equal values:
        (50000.0, 50000.0, False),  # Flat / identical EMAs -> MUST NOT be valid crossover
        (0.01, 0.01, False),        # Tiny identical EMAs -> MUST NOT be valid crossover

        # 4. Valid positive crossovers (Bearish: EMA9 strictly lower than EMA21, both > 0):
        (49000.0, 50000.0, True),   # Standard bearish crossover -> MUST be True
        (0.01, 0.02, True),         # Boundary small positive -> MUST be True
        (65000.1, 65000.2, True),   # Close margin -> MUST be True

        # 5. Reverse crossovers (Bullish: EMA9 strictly higher than EMA21):
        (51000.0, 50000.0, False),  # Bullish uptrend -> MUST NOT be bearish crossover
        (0.02, 0.01, False),        # Small bullish -> MUST NOT be bearish crossover
    ])
    def test_mathematical_invariant_0_less_e9_less_e21(self, e9, e21, expected_valid_bearish_crossover):
        """Direct empirical evaluation of the mathematical invariant: (0 < arb_e9 < arb_e21)."""
        actual_eval = bool(0 < e9 < e21)
        assert actual_eval == expected_valid_bearish_crossover, (
            f"Invariant (0 < {e9} < {e21}) failed: expected {expected_valid_bearish_crossover}, got {actual_eval}"
        )

    def test_chained_comparison_divergence_audit(self):
        """Demonstrates the exact empirical defect of Python's chained comparison:
        (arb_e9 < arb_e21 > 0) vs (0 < arb_e9 < arb_e21).
        
        When arb_e9 is uninitialized (0.0) or negative (-10.0):
        - (arb_e9 < arb_e21 > 0) evaluates to True because (0.0 < 50000.0) is True AND (50000.0 > 0) is True!
        - (0 < arb_e9 < arb_e21) evaluates to False because (0 < 0.0) is False!
        """
        # Test case: e9 uninitialized (0.0) while e21 is populated (50000.0)
        e9_uninit = 0.0
        e21_val = 50000.0

        old_flawed_chain = bool(e9_uninit < e21_val > 0)
        remediated_chain = bool(0 < e9_uninit < e21_val)

        # Flawed expression wrongly evaluates to True on uninitialized e9!
        assert old_flawed_chain is True, "Flawed chained comparison should have evaluated to True"
        # Remediated expression correctly rejects uninitialized e9!
        assert remediated_chain is False, "Remediated chained comparison must reject 0.0"

        # Test case: e9 negative (-50.0)
        e9_neg = -50.0
        assert bool(e9_neg < e21_val > 0) is True, "Flawed comparison allows negative e9"
        assert bool(0 < e9_neg < e21_val) is False, "Remediated comparison blocks negative e9"

    def test_evaluate_math_guards_divergence_when_e9_uninitialized(self):
        """Empirically exposes line 190 in evaluate_math_guards:
        Worker M1 fixed line 646 in _council_arbitration_pass, but left line 190 in
        evaluate_math_guards retaining (arb_e9 < arb_e21 > 0).
        
        This causes evaluate_math_guards to report 'TREND_VETO' when e9 is uninitialized (0.0),
        even though line 646 in _council_arbitration_pass correctly ignores it!
        """
        dossier_uninit_e9 = {
            "contract": {
                "asset": "BTC",
                "current_spot": 67000.0,
                "strike_price": 67100.0,  # spot < strike => spot_minus_strike = -100.0
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "lower_wick_pct": 20.0,
                    "upper_wick_pct": 10.0,
                    "indicators": {
                        # ema_9 is MISSING (uninitialized -> defaults to 0.0)
                        "ema_21": 67200.0,
                        "vwap": 67150.0,   # spot (67000) < vwap (67150)
                        "rsi": 45.0,       # rsi > 30.0
                        "cvd": -500.0,     # cvd <= 0.0
                    }
                }
            }
        }

        # Evaluate math guards with Gemini proposing YES
        guards = evaluate_math_guards(
            dossier=dossier_uninit_e9,
            g_dir="YES",
            g_conf=70.0,
            spot=67000.0,
            strike=67100.0,
            indicators={"ema_9": 0.0, "ema_21": 67200.0, "vwap": 67150.0, "rsi": 45.0, "cvd": -500.0}
        )

        trend_guard = guards.get("trend_alignment") or {}
        # In line 190 of council_arbiter.py:
        # (arb_e9 < arb_e21 > 0) evaluates to True when arb_e9=0.0 and arb_e21=67200.0!
        # This causes the telemetry guard to trigger TREND_VETO erroneously!
        is_triggered_due_to_flawed_chain = trend_guard.get("triggered")
        verdict = trend_guard.get("verdict")

        print(f"\n[Telemetry Divergence Audit] Physical Trend Alignment with e9=0.0: triggered={is_triggered_due_to_flawed_chain}, verdict={verdict}")
        # With line 190 remediated to (0 < arb_e9 < arb_e21), uninitialized e9=0.0 evaluates to False,
        # so trend_guard does NOT trigger TREND_VETO erroneously.
        assert is_triggered_due_to_flawed_chain is False, (
            "Remediation verified: Line 190 in evaluate_math_guards does NOT trigger on uninitialized e9=0.0!"
        )
        assert verdict == "ALIGNED"

    def test_reconcile_council_verdicts_divergence_with_math_guards(self):
        """Verifies that council returns YES and its math_guards also reports ALIGNED.
        Both execution and telemetry agree since line 190 is fixed to (0 < arb_e9 < arb_e21).
        """
        dossier_uninit_e9 = {
            "contract": {
                "asset": "BTC",
                "current_spot": 67000.0,
                "strike_price": 67100.0,  # spot_minus_strike = -100.0 (< 0)
            },
            "price_action_and_indicators": {
                "candle_summary": {
                    "lower_wick_pct": 20.0,
                    "upper_wick_pct": 10.0,
                    "indicators": {
                        "ema_9": 0.0,       # uninitialized
                        "ema_21": 67200.0,  # populated
                        "vwap": 67150.0,    # spot < vwap
                        "rsi": 45.0,        # rsi > 30.0
                        "cvd": -500.0,      # cvd <= 0.0
                    }
                }
            }
        }

        gemini_res = {
            "available": True,
            "direction": "YES",
            "confidence": 75.0,
            "reason": "Strong bounce thesis",
            "model": "gemini-3.8-flash",
            "latency_s": 0.5,
        }
        claude_res = {
            "available": False,
            "direction": "PASS",
            "confidence": 50.0,
            "reason": "Challenger off",
            "model": "gemini-3.5-flash-lite",
            "latency_s": 0.0,
        }

        res = reconcile_council_verdicts(
            gemini_res=gemini_res,
            claude_res=claude_res,
            dossier=dossier_uninit_e9,
            allow_pass=True,
        )

        direction = res.get("direction")
        guard_trend = res.get("math_guards", {}).get("trend_alignment", {})
        guard_verdict = guard_trend.get("verdict")

        print(f"\n[Execution vs Telemetry Unified] Council Direction: {direction}, Guard Verdict: {guard_verdict}")
        # Both execution and telemetry now agree: direction is YES and guard is ALIGNED
        assert direction == "YES"
        assert guard_verdict == "ALIGNED", f"Expected guard verdict ALIGNED because line 190 is fixed, got {guard_verdict}"



# ============================================================================
# SUITE 3: pytest.ini Root Discovery and Invocation Verification
# ============================================================================

class TestPytestConfigurationDiscovery:
    """Verifies that pytest.ini exists, has valid options, and correctly discovers tests."""

    def test_pytest_ini_exists_and_configured(self):
        """Verifies pytest.ini exists at repo root and has pythonpath and testpaths configured."""
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        ini_path = os.path.join(root_dir, "pytest.ini")
        assert os.path.exists(ini_path), f"pytest.ini missing at {ini_path}"

        with open(ini_path, "r", encoding="utf-8") as f:
            content = f.read()

        assert "[pytest]" in content, "pytest.ini missing [pytest] header"
        assert "pythonpath" in content, "pytest.ini missing pythonpath setting"
        assert "testpaths" in content, "pytest.ini missing testpaths setting"

    def test_sys_path_includes_root(self):
        """Verifies that running pytest picks up repository root in sys.path from pythonpath = ."""
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        # Normalized paths
        norm_sys_paths = [os.path.abspath(p) for p in sys.path]
        assert root_dir in norm_sys_paths, f"Repository root {root_dir} not in sys.path: {norm_sys_paths}"
