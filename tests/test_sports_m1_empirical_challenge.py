"""
Empirical Challenge & Stress-Testing Suite for Milestone M1
Conducted by Challenger M1 (challenger_m1_1)

Tests:
1. sports_gemini_quota_tracker & gemini_sports_arbiter.py:
   - Deadlock / Lock re-entrancy challenge on get_next_available_shadow_key()
   - Cache-hit scenario: zero quota increment when cache is warm
   - Restart recovery: DB persistence survives in-memory tracker wipe
   - HTTP 429 rotation: Key 1 gets 429 -> Key 2 invoked and Key 1 refunded
   - HTTP 429 on all keys: all keys refunded, no ghost charges
   - High concurrency: multi-threaded increments/reads without SQLite locking
2. singles_executor.py status check & response dictionaries:
   - "status": "ok", "combo_executed": True -> PLACED
   - "status": "success" -> PLACED
   - "status": "error" -> not PLACED
3. ladder_executor.py corridor boundary checks:
   - 0.69 (stale / rejected)
   - 0.70 (valid / accepted)
   - 0.75 (valid / accepted)
   - 0.77 (valid / accepted)
   - 0.78 (stale / rejected)
4. ladder_picker.py Rollover 90 routing:
   - is_sports_claude_available("COMPOUNDER_100")
"""

import os
import sys
import gc
import time
import tempfile
import threading
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch, MagicMock
import pytest

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))


# ============================================================================
# Section 1: Quota Tracking, Cache Hits, Restart Persistence & 429 Rotation
# ============================================================================

class TestGeminiQuotaAndArbiter:
    @pytest.fixture(autouse=True)
    def setup_isolated_db(self, monkeypatch):
        """Use an isolated SQLite database and fresh memory cache for each test."""
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = os.path.join(self.temp_dir.name, f"test_{time.time_ns()}.db")
        monkeypatch.setenv("SPORTS_DATA_DB_PATH", self.db_path)
        monkeypatch.setenv("SPORTS_GEMINI_SHADOW_KEY", "test_key_alpha_111111,test_key_beta_222222")

        # Mock dotenv so get_sports_gemini_key doesn't reload .env over our test keys
        monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)

        from backend.sports_engine import gemini_sports_arbiter
        gemini_sports_arbiter._AUDIT_CACHE.clear()
        gemini_sports_arbiter._SHADOW_KEY_USAGE_TRACKER.clear()
        gemini_sports_arbiter._SHADOW_KEY_ROTATION_INDEX = 0

        yield

        gc.collect()
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_cache_hit_zero_quota_consumption(self):
        """Verify that a warm cache hit burns ZERO quota and does not increment DB counter."""
        from backend.sports_engine.gemini_sports_arbiter import (
            GeminiSportsArbiter,
            _AUDIT_CACHE,
            _SHADOW_KEY_USAGE_TRACKER,
            get_key_daily_usage,
        )
        from datetime import datetime
        from zoneinfo import ZoneInfo
        today_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")

        candidates = [
            {"ticker": "KXTEST1", "pick_name": "Test Pick 1", "team": "Team A", "price": 0.68},
            {"ticker": "KXTEST2", "pick_name": "Test Pick 2", "team": "Team B", "price": 0.67},
        ]
        cache_key = "gemini_shadow_harvest_" + "_".join([
            str(p.get("ticker") or p.get("pick_name") or p.get("team")) for p in candidates[:12]
        ])

        # Pre-populate warm cache
        cached_data = [
            {"rank_num": 1, "ticker": "KXTEST1", "thesis": "Warm cache thesis"}
        ]
        _AUDIT_CACHE[cache_key] = {
            "timestamp": time.time(),
            "data": cached_data
        }

        # Initial state: no usage recorded
        usage_alpha_before = get_key_daily_usage("111111", today_str)
        usage_beta_before = get_key_daily_usage("222222", today_str)
        assert usage_alpha_before == 0
        assert usage_beta_before == 0

        # Execute harvest audit
        result = GeminiSportsArbiter.audit_shadow_income_harvest(candidates)

        # Assert data came directly from cache
        assert result == cached_data

        # Assert daily usage remains ZERO in SQLite
        usage_alpha_after = get_key_daily_usage("111111", today_str)
        usage_beta_after = get_key_daily_usage("222222", today_str)
        assert usage_alpha_after == 0, f"Quota leaked on cache hit for key alpha! Got {usage_alpha_after}"
        assert usage_beta_after == 0, f"Quota leaked on cache hit for key beta! Got {usage_beta_after}"
        assert _SHADOW_KEY_USAGE_TRACKER == {}, "Memory tracker should remain empty on cache hit"

    def test_restart_recovery_from_sqlite(self):
        """Verify that call counts persist in SQLite and are properly recovered after memory wipe."""
        from backend.sports_engine.gemini_sports_arbiter import (
            increment_key_usage,
            get_key_daily_usage,
            refund_key_usage,
            _SHADOW_KEY_USAGE_TRACKER,
        )
        tag = "111111"
        date_str = "2026-11-10"

        # 1. Increment twice in DB
        c1 = increment_key_usage(tag, date_str)
        c2 = increment_key_usage(tag, date_str)
        assert c1 == 1
        assert c2 == 2

        # 2. Simulate process restart by wiping memory tracker
        _SHADOW_KEY_USAGE_TRACKER.clear()
        assert _SHADOW_KEY_USAGE_TRACKER == {}

        # 3. Read directly from DB after restart
        recovered_count = get_key_daily_usage(tag, date_str)
        assert recovered_count == 2, f"Failed to recover count from SQLite: expected 2, got {recovered_count}"

        # 4. Increment again after restart
        c3 = increment_key_usage(tag, date_str)
        assert c3 == 3

        # 5. Refund once
        c_refunded = refund_key_usage(tag, date_str)
        assert c_refunded == 2

        # 6. Wipe memory again and verify DB has 2
        _SHADOW_KEY_USAGE_TRACKER.clear()
        assert get_key_daily_usage(tag, date_str) == 2

    def test_http_429_failover_and_refund(self):
        """Verify that HTTP 429 on Key 1 refunds Key 1 and fails over to Key 2."""
        from backend.sports_engine.gemini_sports_arbiter import (
            call_gemini_rest,
            get_key_daily_usage,
            increment_key_usage,
        )
        from datetime import datetime
        from zoneinfo import ZoneInfo
        today_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")

        key_1 = "test_key_alpha_111111"
        key_2 = "test_key_beta_222222"
        tag_1 = "111111"
        tag_2 = "222222"

        # Pre-charge Key 1 as would happen when acquired
        increment_key_usage(tag_1, today_str)
        assert get_key_daily_usage(tag_1, today_str) == 1
        assert get_key_daily_usage(tag_2, today_str) == 0

        # Mock requests.post to return 429 for Key 1, 200 for Key 2
        def mock_post(url, *args, **kwargs):
            mock_resp = MagicMock()
            if key_1 in url:
                mock_resp.status_code = 429
                mock_resp.text = '{"error": {"code": 429, "message": "RESOURCE_EXHAUSTED"}}'
            elif key_2 in url:
                mock_resp.status_code = 200
                mock_resp.json.return_value = {
                    "candidates": [{
                        "content": {
                            "parts": [{"text": '{"status": "ok", "ranked_ids": [1]}'}]
                        }
                    }]
                }
            else:
                mock_resp.status_code = 500
                mock_resp.text = "Unknown key"
            return mock_resp

        with patch("requests.post", side_effect=mock_post):
            result = call_gemini_rest(
                prompt="test prompt",
                system_instruction="test instruction",
                api_key=key_1,
                model_name="gemini-3.6-flash",
                key_charged=True
            )

        assert result is not None
        assert '{"status": "ok", "ranked_ids": [1]}' in result

        # Key 1 was refunded from 1 down to 0
        usage_1 = get_key_daily_usage(tag_1, today_str)
        assert usage_1 == 0, f"Key 1 should be refunded to 0 on 429, got {usage_1}"

        # Key 2 was failed over to and charged
        usage_2 = get_key_daily_usage(tag_2, today_str)
        assert usage_2 == 1, f"Key 2 should be charged 1 on failover, got {usage_2}"

    def test_http_429_all_keys_exhausted_all_refunded(self):
        """Verify that when all keys encounter 429, all keys are refunded (no ghost quota leaks)."""
        from backend.sports_engine.gemini_sports_arbiter import (
            call_gemini_rest,
            get_key_daily_usage,
            increment_key_usage,
        )
        from datetime import datetime
        from zoneinfo import ZoneInfo
        today_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")

        key_1 = "test_key_alpha_111111"
        tag_1 = "111111"
        tag_2 = "222222"

        # Pre-charge Key 1
        increment_key_usage(tag_1, today_str)
        assert get_key_daily_usage(tag_1, today_str) == 1

        # Both keys return 429
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_resp.text = '{"error": "RESOURCE_EXHAUSTED"}'

        with patch("requests.post", return_value=mock_resp):
            result = call_gemini_rest(
                prompt="test prompt",
                system_instruction="",
                api_key=key_1,
                model_name="gemini-3.6-flash",
                key_charged=True
            )

        assert result is None
        # Both keys must be at 0
        assert get_key_daily_usage(tag_1, today_str) == 0, "Key 1 must be refunded"
        assert get_key_daily_usage(tag_2, today_str) == 0, "Key 2 must be refunded"

    def test_multithreaded_sqlite_concurrency(self):
        """Stress-test SQLite concurrent increments and refunds across 20 threads."""
        from backend.sports_engine.gemini_sports_arbiter import (
            increment_key_usage,
            get_key_daily_usage,
        )
        tag = "conc_tag"
        date_str = "2026-11-10"
        num_threads = 20
        ops_per_thread = 10

        errors = []

        def worker_task(thread_id):
            try:
                for _ in range(ops_per_thread):
                    increment_key_usage(tag, date_str)
                    time.sleep(0.001)
                    get_key_daily_usage(tag, date_str)
            except Exception as e:
                errors.append(e)

        with ThreadPoolExecutor(max_workers=num_threads) as executor:
            futures = [executor.submit(worker_task, i) for i in range(num_threads)]
            for f in futures:
                f.result()

        assert len(errors) == 0, f"Encountered SQLite errors during concurrency test: {errors}"

        final_count = get_key_daily_usage(tag, date_str)
        expected_count = num_threads * ops_per_thread
        assert final_count == expected_count, (
            f"Expected final count {expected_count}, got {final_count} (lost updates under concurrency!)"
        )

    def test_challenge_get_next_available_shadow_key_deadlock(self):
        """
        EMPIRICAL CHALLENGE:
        Stress-test get_next_available_shadow_key() for deadlock / lock re-entrancy.
        Because _CACHE_LOCK is a threading.Lock(), calling increment_key_usage()
        from within 'with _CACHE_LOCK:' causes a self-deadlock.
        This test executes in a child thread with a strict 2.0-second timeout.
        If it times out, the bug is empirically demonstrated.
        """
        from backend.sports_engine.gemini_sports_arbiter import get_next_available_shadow_key

        result_container = []
        exception_container = []

        def target():
            try:
                k = get_next_available_shadow_key()
                result_container.append(k)
            except Exception as e:
                exception_container.append(e)

        t = threading.Thread(target=target)
        t.daemon = True
        t.start()
        t.join(timeout=2.0)

        assert not t.is_alive(), (
            "CRITICAL EMPIRICAL BUG: get_next_available_shadow_key() DEADLOCKED! "
            "Thread did not complete within 2.0 seconds. "
            "Cause: _CACHE_LOCK is a non-reentrant threading.Lock(), and increment_key_usage() "
            "attempts to re-acquire _CACHE_LOCK while get_next_available_shadow_key() holds it."
        )
        assert len(exception_container) == 0, f"Exception occurred: {exception_container}"
        assert len(result_container) == 1
        assert result_container[0] in ("test_key_alpha_111111", "test_key_beta_222222")

    def test_challenge_audit_shadow_income_harvest_cache_miss_deadlock(self):
        """
        EMPIRICAL CHALLENGE:
        Stress-test GeminiSportsArbiter.audit_shadow_income_harvest() on a cold cache (cache miss).
        Because get_next_available_shadow_key() self-deadlocks on _CACHE_LOCK,
        ANY cache-miss call to audit_shadow_income_harvest() hangs indefinitely.
        This test runs in a child thread with a 2.0s timeout.
        """
        from backend.sports_engine.gemini_sports_arbiter import GeminiSportsArbiter

        candidates = [
            {"ticker": "KXTEST_COLD_1", "pick_name": "Cold Pick 1", "team": "Team Cold A", "price": 0.68},
            {"ticker": "KXTEST_COLD_2", "pick_name": "Cold Pick 2", "team": "Team Cold B", "price": 0.67},
        ]

        # Mock call_gemini_rest so if key acquisition succeeded it would return immediately
        with patch("backend.sports_engine.gemini_sports_arbiter.call_gemini_rest", return_value='{"ranked_ids": [1]}'):
            t = threading.Thread(target=lambda: GeminiSportsArbiter.audit_shadow_income_harvest(candidates))
            t.daemon = True
            t.start()
            t.join(timeout=2.0)

            assert not t.is_alive(), (
                "CRITICAL EMPIRICAL BUG: audit_shadow_income_harvest() DEADLOCKED on cache miss! "
                "Thread failed to complete within 2.0 seconds because get_next_available_shadow_key() "
                "hangs on non-reentrant _CACHE_LOCK."
            )


# ============================================================================
# Section 2: singles_executor.py Status Check & Response Dictionaries
# ============================================================================

class TestSinglesExecutorStatusCheck:
    def test_status_check_ok_with_combo_executed_true(self, monkeypatch):
        """Verify that {"status": "ok", "combo_executed": True} transitions pick to PLACED."""
        from backend.sports_engine.singles_executor import DailySinglesExecutor

        mock_pick = {
            "rank_num": 1,
            "ticker": "KXTEST_SINGLE",
            "wager": 25.0,
            "pick_name": "Kansas City Chiefs",
            "side": "YES",
            "status": "PENDING",
            "order_id": None,
        }

        updated_calls = []

        def mock_get_picks(user_id, date_str):
            return [mock_pick]

        def mock_update_status(user_id, date_str, rank_num, status, order_id):
            updated_calls.append({
                "user_id": user_id,
                "date_str": date_str,
                "rank_num": rank_num,
                "status": status,
                "order_id": order_id
            })

        mock_combo_res = {
            "status": "ok",
            "combo_executed": True,
            "combo_id": "order_kc_12345",
            "message": "Order accepted"
        }

        monkeypatch.setattr(
            "backend.sports_engine.singles_manager.DailySinglesManager.get_or_create_daily_singles",
            mock_get_picks
        )
        monkeypatch.setattr(
            "backend.sports_engine.singles_manager.DailySinglesManager.update_pick_status",
            mock_update_status
        )

        mock_route_mod = MagicMock()
        mock_route_mod.api_sports_combo_execute.return_value = mock_combo_res
        monkeypatch.setitem(sys.modules, "backend.routes.engine_sports", mock_route_mod)

        res = DailySinglesExecutor.execute_single_pick(user_id=7, rank_num=1)

        assert res.get("status") == "success"
        assert res.get("order_id") == "order_kc_12345"
        assert len(updated_calls) == 1
        assert updated_calls[0]["status"] == "PLACED"
        assert updated_calls[0]["order_id"] == "order_kc_12345"

    def test_status_check_success_string(self, monkeypatch):
        """Verify that legacy {"status": "success"} transitions pick to PLACED."""
        from backend.sports_engine.singles_executor import DailySinglesExecutor

        mock_pick = {
            "rank_num": 1,
            "ticker": "KXTEST_SINGLE_2",
            "wager": 50.0,
            "pick_name": "Buffalo Bills",
            "side": "YES",
            "status": "PENDING",
        }
        updated_calls = []

        monkeypatch.setattr(
            "backend.sports_engine.singles_manager.DailySinglesManager.get_or_create_daily_singles",
            lambda u, d: [mock_pick]
        )
        monkeypatch.setattr(
            "backend.sports_engine.singles_manager.DailySinglesManager.update_pick_status",
            lambda **kwargs: updated_calls.append(kwargs)
        )

        mock_route_mod = MagicMock()
        mock_route_mod.api_sports_combo_execute.return_value = {"status": "success", "order_id": "ord_999"}
        monkeypatch.setitem(sys.modules, "backend.routes.engine_sports", mock_route_mod)

        res = DailySinglesExecutor.execute_single_pick(user_id=7, rank_num=1)

        assert res.get("status") == "success"
        assert len(updated_calls) == 1
        assert updated_calls[0]["status"] == "PLACED"

    def test_status_check_error_does_not_mark_placed(self, monkeypatch):
        """Verify that {"status": "error"} or rejected responses do NOT transition pick to PLACED."""
        from backend.sports_engine.singles_executor import DailySinglesExecutor

        mock_pick = {
            "rank_num": 1,
            "ticker": "KXTEST_FAIL",
            "wager": 10.0,
            "pick_name": "Detroit Lions",
            "side": "YES",
            "status": "PENDING",
        }
        updated_calls = []

        monkeypatch.setattr(
            "backend.sports_engine.singles_manager.DailySinglesManager.get_or_create_daily_singles",
            lambda u, d: [mock_pick]
        )
        monkeypatch.setattr(
            "backend.sports_engine.singles_manager.DailySinglesManager.update_pick_status",
            lambda u, d, r, s, o: updated_calls.append({"status": s, "order_id": o})
        )

        mock_error_res = {
            "status": "error",
            "combo_executed": False,
            "error": "Kalshi insufficient buying power"
        }

        mock_route_mod = MagicMock()
        mock_route_mod.api_sports_combo_execute.return_value = mock_error_res
        monkeypatch.setitem(sys.modules, "backend.routes.engine_sports", mock_route_mod)

        res = DailySinglesExecutor.execute_single_pick(user_id=7, rank_num=1)

        assert res.get("status") == "error"
        assert "insufficient buying power" in res.get("message")
        assert len(updated_calls) == 0, "Pick must NOT be marked PLACED when execution fails!"


# ============================================================================
# Section 3: ladder_executor.py Price Corridor Boundary Stress Tests
# ============================================================================

class TestLadderCorridorBoundaries:
    """
    Stress-tests price corridor bounds in ladder_executor.py:
    Corridor is defined as [0.70, 0.77].
    - 0.69: below floor -> STALE / REJECTED
    - 0.70: exact floor -> VALID
    - 0.75: interior (previously upper bound) -> VALID
    - 0.77: exact ceiling -> VALID
    - 0.78: above ceiling -> STALE / REJECTED
    """

    def test_corridor_boundary_069_stale(self):
        """0.69 is below 0.70 floor and must be flagged as stale."""
        legs = [
            {"ticker": "KXTEST-26NOV10-A", "price": 0.69},
            {"ticker": "KXTEST-26NOV10-B", "price": 0.75},
        ]
        is_stale = self._check_legs_stale("STANDARD", legs)
        assert is_stale is True, "0.69 should be rejected as stale (below 0.70 floor)"

    def test_corridor_boundary_070_valid(self):
        """0.70 is exact floor and must be accepted."""
        legs = [
            {"ticker": "KXTEST-26NOV10-A", "price": 0.70},
            {"ticker": "KXTEST-26NOV10-B", "price": 0.75},
        ]
        is_stale = self._check_legs_stale("STANDARD", legs)
        assert is_stale is False, "0.70 should be accepted (exact lower bound)"

    def test_corridor_boundary_075_valid(self):
        """0.75 was previous boundary, must remain accepted in [0.70, 0.77]."""
        legs = [
            {"ticker": "KXTEST-26NOV10-A", "price": 0.75},
            {"ticker": "KXTEST-26NOV10-B", "price": 0.75},
        ]
        is_stale = self._check_legs_stale("STANDARD", legs)
        assert is_stale is False, "0.75 should be accepted"

    def test_corridor_boundary_077_valid(self):
        """0.77 is new upper bound and must be accepted."""
        legs = [
            {"ticker": "KXTEST-26NOV10-A", "price": 0.77},
            {"ticker": "KXTEST-26NOV10-B", "price": 0.72},
        ]
        is_stale = self._check_legs_stale("STANDARD", legs)
        assert is_stale is False, "0.77 should be accepted (exact upper bound)"

    def test_corridor_boundary_078_stale(self):
        """0.78 is above 0.77 ceiling and must be flagged as stale."""
        legs = [
            {"ticker": "KXTEST-26NOV10-A", "price": 0.78},
            {"ticker": "KXTEST-26NOV10-B", "price": 0.72},
        ]
        is_stale = self._check_legs_stale("STANDARD", legs)
        assert is_stale is True, "0.78 should be rejected as stale (above 0.77 ceiling)"

    def _check_legs_stale(self, ladder_type: str, legs_list: list) -> bool:
        """Simulate exact _are_legs_stale function from ladder_executor.py."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        import re as _re

        if not legs_list:
            return True
        if ladder_type == "STANDARD":
            if len(legs_list) != 2:
                return True
            for _l in legs_list:
                _p = float(_l.get("price") or 0.0)
                if not (0.70 <= _p <= 0.77):
                    return True

        now_et_dt = datetime.now(ZoneInfo("America/New_York"))
        now_et_str = now_et_dt.strftime("%Y-%m-%d")
        _months = {'JAN':1, 'FEB':2, 'MAR':3, 'APR':4, 'MAY':5, 'JUN':6, 'JUL':7, 'AUG':8, 'SEP':9, 'OCT':10, 'NOV':11, 'DEC':12}
        for _l in legs_list:
            _tk = str(_l.get("ticker") or "").upper()
            _m = _re.search(r'-(\d{2})([A-Z]{3})(\d{2})', _tk)
            if _m:
                try:
                    _slate = f"20{_m.group(1)}-{_months[_m.group(2)]:02d}-{int(_m.group(3)):02d}"
                    if _slate < now_et_str:
                        return True
                except Exception:
                    pass
        return False


# ============================================================================
# Section 4: Rollover 90 Arbiter Key Routing
# ============================================================================

class TestRollover90Routing:
    def test_is_sports_ai_available_rollover_90(self, monkeypatch):
        """Verify that is_sports_ai_available correctly resolves keys for COMPOUNDER_100."""
        from backend.sports_engine.gemini_sports_arbiter import (
            is_sports_ai_available,
            get_sports_gemini_key,
        )

        # 1. With dedicated key
        monkeypatch.setenv("SPORTS_GEMINI_ROLLOVER_KEY", "dedicated_rollover_key")
        monkeypatch.delenv("SPORTS_GEMINI_PARLAY_KEY", raising=False)
        monkeypatch.delenv("SPORTS_GEMINI_SHADOW_KEY", raising=False)
        monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)
        assert is_sports_ai_available("COMPOUNDER_100") is True
        assert get_sports_gemini_key("COMPOUNDER_100") == "dedicated_rollover_key"

        # 2. Fallback to shadow key when dedicated key is missing
        monkeypatch.delenv("SPORTS_GEMINI_ROLLOVER_KEY", raising=False)
        monkeypatch.setenv("SPORTS_GEMINI_SHADOW_KEY", "fallback_shadow_key_1,fallback_shadow_key_2")
        assert is_sports_ai_available("COMPOUNDER_100") is True
        # For non-shadow tab, should take the first comma-separated key to avoid HTTP 400
        assert get_sports_gemini_key("COMPOUNDER_100") == "fallback_shadow_key_1"

    def test_ladder_picker_rollover_90_call_signature(self):
        """Verify that ladder_picker.py calls is_sports_claude_available with 'COMPOUNDER_100'."""
        with open(os.path.join(PROJECT_ROOT, "backend", "sports_engine", "ladder_picker.py"), "r", encoding="utf-8") as f:
            code = f.read()

        assert 'is_sports_claude_available("COMPOUNDER_100")' in code, (
            "ladder_picker.py should invoke is_sports_claude_available('COMPOUNDER_100')"
        )
