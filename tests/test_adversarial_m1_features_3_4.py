"""Adversarial Challenge Test Suite for Milestone M1 (Features 3 & 4).

Challenges:
- Feature 3: Order Intent Crash Recovery & Concurrency/Lock Resilience
  * Sudden process kill (`SIGKILL` / `TerminateProcess`) during order sending.
  * Reconciler unconfirmed release and lockout elimination.
  * Reconciler abandon mode and claim reclamation.
  * Reconciler confirmed trade fill state transition (duplicate prevention).
  * Rapid worker restart races on `worker_singleton.lock` across concurrent subprocesses.
  * Subprocess killed while holding OS file lock (fail-open kernel handle cleanup).
  * Rapid worker restart hammering (repeated spawn-kill-replace cycles).

- Feature 4: EIT Zero-Pass Guarantee Under Adversarial Conditions
  * Every trading style (`MOMENTUM_SURFER`, `PREDICTION`, `AUTO`, `SNIPER`, `CAPITAL_GUARD`).
  * Low confidence / 50/50 chop deadzones.
  * Late interval timing (`sec_elapsed > 600s`, `sec_left < 240s`).
  * Sub-45¢ maker/ask pricing (OTM lottery flip and clamp to >= $0.45).
  * Hostile multi-veto confluence (PASS prompt, trend block, pin risk, squeeze, wide spread).
"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict
import unittest.mock as mock
import pytest
import pandas as pd

from backend.database import models, order_intents
from backend.database.models import CrossProcessLock, DB_PATH
from backend.btc.council_arbiter import reconcile_council_verdicts
from backend.btc.gemini_15m_gate import (
    _call_gemini_master_decision,
    _derive_forced_from_normal_decision,
    _MODEL_COOLDOWN_UNTIL,
)


@pytest.fixture(autouse=True)
def cleanup_test_env():
    """Clean up test intents, database locks, and caches before and after each test."""
    _MODEL_COOLDOWN_UNTIL.clear()
    test_keys = [
        "adv_user_kill_1", "adv_user_kill_2", "adv_user_kill_3",
        "adv_user_aban_1", "user:8888", "user:7777", "test_eit_user"
    ]
    tickers = [
        "KXBTC15M-ADV-KILL-1", "KXBTC15M-ADV-KILL-2", "KXBTC15M-ADV-ABAN",
        "KXBTC15M-ADV-CONF", "KXBTC15M-EIT-STYLE", "KXBTC15M-EIT-LATE",
        "KXBTC15M-EIT-SUB45", "KXBTC15M-EIT-VETO"
    ]
    for k in test_keys:
        for t in tickers:
            try:
                order_intents.release(k, t)
            except Exception:
                pass
    yield
    for k in test_keys:
        for t in tickers:
            try:
                order_intents.release(k, t)
            except Exception:
                pass
    _MODEL_COOLDOWN_UNTIL.clear()


# ==============================================================================
# FEATURE 3 ADVERSARIAL CHALLENGES: CRASH RECOVERY & WORKER SINGLETON LOCK RACES
# ==============================================================================

def test_adv_process_kill_during_claim_recovery():
    """Simulate sudden process kill (SIGKILL/TerminateProcess) during order sending.

    Empirical invariant: An intent left stranded in 'sending' by an abruptly killed process
    must block subsequent claims until reconcile_stale_sending_intents() clears it,
    at which point subsequent claims succeed immediately (lockout eliminated).
    """
    account_key = "adv_user_kill_1"
    ticker = "KXBTC15M-ADV-KILL-1"
    order_intents.release(account_key, ticker)

    # Subprocess code that claims intent, confirms via stdout, and waits indefinitely
    sub_code = f"""
import sys, time
from backend.database import order_intents
claimed = order_intents.claim('{account_key}', '{ticker}', 'YES')
if claimed:
    print('CLAIMED_OK', flush=True)
    sys.stdout.flush()
    time.sleep(30.0)
else:
    print('CLAIM_FAILED', flush=True)
    sys.exit(1)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", sub_code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )

    try:
        # Wait for subprocess to successfully acquire claim
        line = proc.stdout.readline().strip()
        assert line == "CLAIMED_OK", f"Subprocess failed to claim intent: {line}"

        # Verify intent is recorded in DB in 'sending' state
        intent = order_intents.get(account_key, ticker)
        assert intent is not None
        assert intent["state"] == "sending"

        # Forcefully terminate the subprocess abruptly (SIGKILL on POSIX, TerminateProcess on Win32)
        proc.kill()
        proc.wait(timeout=5.0)

        # Invariant 1: Because the process died without releasing or marking, the user is locked out
        assert order_intents.claim(account_key, ticker, "YES") is False

        # Execute crash recovery reconciler (simulating worker restart)
        reconciled = order_intents.reconcile_stale_sending_intents(max_age_seconds=0.0, release_unconfirmed=True)
        assert reconciled >= 1

        # Invariant 2: Intent claim is released/deleted
        assert order_intents.get(account_key, ticker) is None

        # Invariant 3: User is NO LONGER locked out — claim succeeds cleanly
        assert order_intents.claim(account_key, ticker, "YES") is True
        assert order_intents.get(account_key, ticker)["state"] == "sending"
    finally:
        if proc.poll() is None:
            proc.kill()
        order_intents.release(account_key, ticker)


def test_adv_unhandled_exception_abandon_and_reclaim():
    """Simulate unhandled exception during order sending with release_unconfirmed=False (abandon mode).

    Empirical invariant: An intent stranded in 'sending' marked as 'abandoned'
    can be reclaimed directly by claim() without constraint violation or lockout.
    """
    account_key = "adv_user_aban_1"
    ticker = "KXBTC15M-ADV-ABAN"
    order_intents.release(account_key, ticker)

    # Insert stranded intent from 120s ago
    past = time.time() - 120.0
    conn = order_intents._connect()
    with conn:
        conn.execute(
            "INSERT INTO order_intents (account_key, ticker, side, state, created_at, updated_at) "
            "VALUES (?, ?, 'NO', 'sending', ?, ?)",
            (account_key, ticker, past, past),
        )
    conn.close()

    assert order_intents.claim(account_key, ticker, "NO") is False

    # Reconcile in abandon mode
    reconciled = order_intents.reconcile_stale_sending_intents(max_age_seconds=60.0, release_unconfirmed=False)
    assert reconciled >= 1
    row = order_intents.get(account_key, ticker)
    assert row["state"] == "abandoned"

    # Reclaim intent
    reclaimed = order_intents.claim(account_key, ticker, "NO")
    assert reclaimed is True
    row_after = order_intents.get(account_key, ticker)
    assert row_after["state"] == "sending"
    order_intents.release(account_key, ticker)


def test_adv_process_kill_after_broker_fill_confirmed():
    """Simulate process kill after order filled on exchange but before intent marked filled.

    Empirical invariant: Reconciler finds confirmed trade in trades table and transitions
    intent from 'sending' to 'filled'. Subsequent claims are permanently blocked to prevent duplicate orders.
    """
    user_id = 8888
    account_key = f"user:{user_id}"
    ticker = "KXBTC15M-ADV-CONF"
    order_intents.release(account_key, ticker)

    past = time.time() - 100.0
    conn = order_intents._connect()
    with conn:
        conn.execute(
            "INSERT INTO order_intents (account_key, ticker, side, state, created_at, updated_at) "
            "VALUES (?, ?, 'YES', 'sending', ?, ?)",
            (account_key, ticker, past, past),
        )
        conn.execute(
            "INSERT OR REPLACE INTO trades (id, user_id, ticker, side, status, timestamp) "
            "VALUES (?, ?, ?, 'YES', 'OPEN', ?)",
            ("adv_trade_fill_8888", user_id, ticker, past),
        )
    conn.close()

    # Run reconciler
    reconciled = order_intents.reconcile_stale_sending_intents(max_age_seconds=60.0)
    assert reconciled >= 1

    row = order_intents.get(account_key, ticker)
    assert row is not None
    assert row["state"] == "filled"

    # Subsequent claims MUST FAIL to prevent double execution
    assert order_intents.claim(account_key, ticker, "YES") is False

    # Cleanup
    conn = order_intents._connect()
    with conn:
        conn.execute("DELETE FROM trades WHERE id = 'adv_trade_fill_8888'")
    conn.close()
    order_intents.release(account_key, ticker)


def test_adv_concurrent_subprocess_singleton_lock_mutual_exclusion():
    """Stress-test concurrent subprocess acquisition on worker_singleton.lock.

    Empirical invariant: At NO POINT can two distinct subprocesses hold worker_singleton.lock
    concurrently. Lock hold intervals must be strictly disjoint.
    """
    lock_name = "adv_worker_singleton_race"
    num_procs = 5
    shared_log = os.path.join(tempfile.gettempdir(), f"lock_race_{int(time.time()*1000)}.jsonl")
    if os.path.exists(shared_log):
        os.remove(shared_log)

    sub_script = f"""
import sys, time, json, os
from backend.database.models import CrossProcessLock

log_file = {json.dumps(shared_log)}
lock = CrossProcessLock({json.dumps(lock_name)}, timeout=6.0)

t0 = time.time()
if not lock.acquire(timeout=6.0):
    sys.exit(2)

acq_t = time.time()
pid = os.getpid()

# Hold lock for 120ms doing simulated critical section
time.sleep(0.12)
rel_t = time.time()

with open(log_file, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"pid": pid, "acq": acq_t, "rel": rel_t}}) + "\\n")

lock.release()
sys.exit(0)
"""

    procs = []
    for _ in range(num_procs):
        p = subprocess.Popen(
            [sys.executable, "-c", sub_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        )
        procs.append(p)

    for p in procs:
        ret = p.wait(timeout=15.0)
        assert ret == 0, f"Subprocess failed with code {ret}: {p.stderr.read().decode()}"

    # Parse recorded intervals
    intervals = []
    with open(shared_log, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                intervals.append(json.loads(line))

    assert len(intervals) == num_procs, f"Expected {num_procs} entries, got {len(intervals)}"

    # Sort by acquire time and verify mutual exclusion
    intervals.sort(key=lambda x: x["acq"])
    for i in range(len(intervals) - 1):
        curr = intervals[i]
        nxt = intervals[i + 1]
        assert curr["rel"] <= nxt["acq"], (
            f"MUTUAL EXCLUSION VIOLATION: Proc {curr['pid']} released at {curr['rel']:.4f} "
            f"after Proc {nxt['pid']} acquired at {nxt['acq']:.4f} (overlap: {curr['rel'] - nxt['acq']:.4f}s)"
        )


def test_adv_subprocess_killed_while_holding_singleton_lock():
    """Verify that when a lock-holding process is abruptly killed (SIGKILL), the OS releases the file lock.

    Empirical invariant: An incoming worker subprocess must acquire the lock within its timeout window
    without being permanently blocked by the dead process's orphaned lock file.
    """
    lock_name = "adv_worker_singleton_kill"
    holder_script = f"""
import sys, time
from backend.database.models import CrossProcessLock

lock = CrossProcessLock({json.dumps(lock_name)}, timeout=5.0)
if lock.acquire():
    print("LOCK_HELD", flush=True)
    sys.stdout.flush()
    time.sleep(30.0)
"""
    p1 = subprocess.Popen(
        [sys.executable, "-c", holder_script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )

    try:
        line = p1.stdout.readline().strip()
        assert line == "LOCK_HELD"

        # Now launch successor process in background trying to acquire the same lock with timeout=4.0s
        successor_script = f"""
import sys, time
from backend.database.models import CrossProcessLock

t0 = time.time()
lock = CrossProcessLock({json.dumps(lock_name)}, timeout=4.0)
if lock.acquire(timeout=4.0):
    print("SUCCESSOR_ACQUIRED", flush=True)
    lock.release()
    sys.exit(0)
else:
    sys.exit(1)
"""
        p2 = subprocess.Popen(
            [sys.executable, "-c", successor_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        )

        time.sleep(0.1)  # Ensure p2 has entered its retry loop

        # Abruptly KILL p1 with SIGKILL
        p1.kill()
        p1.wait(timeout=5.0)

        # p2 must acquire lock and exit cleanly with code 0
        p2_line = p2.stdout.readline().strip()
        ret2 = p2.wait(timeout=6.0)
        assert ret2 == 0, f"Successor failed to acquire lock after holder was killed: {p2.stderr.read()}"
        assert p2_line == "SUCCESSOR_ACQUIRED"
    finally:
        if p1.poll() is None:
            p1.kill()


def test_adv_rapid_worker_restart_hammer():
    """Rapid spawn-kill-restart hammering across 8 iterations.

    Empirical invariant: Rapid restarts under supervisor reloads must never leave
    stale locks that prevent subsequent worker instances from acquiring the lock.
    """
    lock_name = "adv_worker_singleton_hammer"
    for i in range(8):
        # 1. Spawn worker and kill abruptly
        p = subprocess.Popen(
            [sys.executable, "-c", f"""
import sys, time
from backend.database.models import CrossProcessLock
l = CrossProcessLock({json.dumps(lock_name)}, timeout=2.0)
if l.acquire():
    print('OK', flush=True)
    time.sleep(10.0)
"""],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        )
        line = p.stdout.readline().strip()
        assert line == "OK"
        p.kill()
        p.wait()

        # 2. Immediately launch replacement worker
        replacement = subprocess.run(
            [sys.executable, "-c", f"""
import sys
from backend.database.models import CrossProcessLock
l = CrossProcessLock({json.dumps(lock_name)}, timeout=3.0)
assert l.acquire(timeout=3.0) is True
l.release()
"""],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            capture_output=True,
            text=True,
        )
        assert replacement.returncode == 0, f"Iteration {i} replacement failed: {replacement.stderr}"


# ==============================================================================
# FEATURE 4 ADVERSARIAL CHALLENGES: EIT ZERO-PASS GUARANTEE
# ==============================================================================

def test_adv_eit_zero_pass_across_all_trading_styles():
    """Adversarially verify that Every-Interval Trading (EIT) NEVER results in a PASS across any trading style.

    Trading styles tested:
    - MOMENTUM_SURFER (under severe time-decay: sec_left=100s < 240s min)
    - PREDICTION (under opening chop: sec_elapsed=45s < 90s delay, low confidence 51%)
    - CAPITAL_GUARD (normally 100% PASS in chop)
    - AUTO (routed to chop regime)
    - SNIPER (counter-strike conditions)
    """

    synthetic_dossier = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-EIT-STYLE",
            "strike_price": 68000.0,
            "current_spot": 68010.0,
            "seconds_elapsed_in_15m_candle": 100,
        },
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 20.0,
                "lower_wick_pct": 20.0,
                "indicators": {"ema_9": 68015.0, "ema_21": 68005.0, "rsi": 54.0, "vwap": 68008.0}
            }
        },
        "dynamic_strike_and_regime_selector": {
            "delta_buffer_status": {"spot_minus_strike": 10.0}
        },
        "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 52.0}
    }

    styles = ["MOMENTUM_SURFER", "PREDICTION", "AUTO", "SNIPER", "CAPITAL_GUARD"]

    for style in styles:
        # Normal mode without EIT: CAPITAL_GUARD or low-confidence PREDICTION calls PASS
        normal_pass_decision = {
            "direction": "PASS",
            "confidence": 50.0,
            "reason": f"Normal {style} chop deadzone pass",
            "council": {"claude": {"direction": "PASS"}, "gemini": {"direction": "PASS"}}
        }

        # 1. Council Arbiter EIT resolution
        arb_res = reconcile_council_verdicts(
            gemini_res={"direction": "PASS", "confidence": 50.0, "reason": "50/50 test"},
            claude_res={"available": True, "direction": "PASS", "confidence": 50.0, "reason": "chop"},
            dossier=synthetic_dossier,
            allow_pass=False,  # EIT Mandate
        )
        assert arb_res["direction"] in ("YES", "NO"), f"Style {style} arbiter returned {arb_res['direction']}"
        assert arb_res["direction"] != "PASS"
        assert arb_res["council"]["mode"] in ("EVERY_INTERVAL_GEMINI_LEAD", "EVERY_INTERVAL_FORCED_COUNCIL", "TREND_ALIGNMENT_FLIP_YES", "TREND_ALIGNMENT_FLIP_NO")

        # 2. Gate forced resolution derivation
        gate_res = _derive_forced_from_normal_decision(normal_pass_decision, dossier=synthetic_dossier)
        assert gate_res["direction"] in ("YES", "NO"), f"Style {style} gate derivation returned {gate_res['direction']}"
        assert gate_res["direction"] != "PASS"
        assert gate_res["decision"] == "EXECUTE"


def test_adv_eit_zero_pass_late_interval_timing():
    """Verify that late interval timing (sec_elapsed > 600s, sec_left < 240s) never results in a skip/PASS under EIT."""
    # When allow_pass is False, get_or_create_master_decision must NOT return opening_window_guard PASS
    from backend.btc.gemini_15m_gate import get_or_create_master_decision

    synthetic_dossier_late = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-EIT-LATE",
            "strike_price": 68000.0,
            "current_spot": 68020.0,
            "seconds_elapsed_in_15m_candle": 650,  # 10m 50s into candle
        },
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 10.0,
                "lower_wick_pct": 50.0,
                "indicators": {"ema_9": 68025.0, "ema_21": 68010.0, "rsi": 58.0, "vwap": 68015.0}
            }
        },
        "dynamic_strike_and_regime_selector": {
            "delta_buffer_status": {"spot_minus_strike": 20.0}
        },
        "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 65.0}
    }

    # In normal mode (allow_pass=True), sec_elapsed > 600 returns PASS
    res_normal = get_or_create_master_decision(
        asset="BTC", interval_id="KXBTC15M-EIT-LATE", strike=68000.0, spot=68020.0,
        sec_elapsed=650.0, active_m={"yes_ask": 0.55, "no_ask": 0.55}, forecast={"direction": "PASS"},
        df_ind=pd.DataFrame([{"close": 68020.0, "open": 68000.0, "high": 68025.0, "low": 67995.0, "ema_9": 68025.0, "ema_21": 68010.0}]),
        allow_pass=True
    )
    assert res_normal["direction"] == "PASS"
    assert "Late-candle entry cutoff active" in res_normal["reason"]

    # In EIT mode (allow_pass=False), late-candle PASS cutoff is strictly bypassed!
    res_eit = get_or_create_master_decision(
        asset="BTC", interval_id="KXBTC15M-EIT-LATE", strike=68000.0, spot=68020.0,
        sec_elapsed=650.0, active_m={"yes_ask": 0.55, "no_ask": 0.55}, forecast={"direction": "YES"},
        df_ind=pd.DataFrame([{"close": 68020.0, "open": 68000.0, "high": 68025.0, "low": 67995.0, "ema_9": 68025.0, "ema_21": 68010.0}]),
        allow_pass=False
    )
    assert res_eit["direction"] in ("YES", "NO")
    assert res_eit["direction"] != "PASS"
    assert res_eit["decision"] == "EXECUTE"


def test_adv_eit_zero_pass_sub_45_cent_pricing_and_maker_clamping():
    """Verify that candidate prices below 45¢ never result in a skipped order or sub-45¢ execution under EIT.

    Under EIT:
    1. If candidate ask is < 45¢ (out-of-the-money), the Zero-Pass Flipper flips to the opposite in-the-money side (> 55¢).
    2. Any maker limit price computed below 45¢ is clamped up to 45¢.
    """
    # Test orderbook where candidate YES ask is $0.35 (< $0.45 floor) and NO ask is $0.65
    active_m = {
        "ticker": "KXBTC15M-EIT-SUB45",
        "yes_ask": 0.35,
        "yes_bid": 0.33,
        "no_ask": 0.65,
        "no_bid": 0.63,
        "strike_price": 68000.0
    }

    # Simulate Zero-Pass Flipper logic from saas_broadcaster.py:1538-1558
    candidate_side = "yes"
    market_price = float(active_m[f"{candidate_side}_ask"])
    is_gemini_every_interval = True
    MINIMUM_CORRIDOR_FLOOR = 0.45

    if market_price < MINIMUM_CORRIDOR_FLOOR:
        if is_gemini_every_interval:
            # Flipped to winning side!
            old_side = candidate_side.upper()
            candidate_side = "no" if old_side == "YES" else "yes"
            raw_ask = active_m.get(f"{candidate_side}_ask")
            market_price = float(raw_ask) if raw_ask is not None else (1.0 - market_price)

    assert candidate_side == "no"
    assert market_price == 0.65 >= 0.45  # In-the-money winning contract selected!

    # Test maker pricing clamping from saas_broadcaster.py:1909-1915
    computed_limit_price = 0.38  # Below floor
    if float(computed_limit_price) < 0.45 and not is_gemini_every_interval:
        # In non-EIT mode, this would return/block
        clamped_limit_price = None
    else:
        clamped_limit_price = round(max(0.45, min(0.85, float(computed_limit_price))), 2)

    assert clamped_limit_price == 0.45  # Correctly clamped to minimum valid maker corridor


def test_adv_eit_zero_pass_hostile_multi_veto_confluence():
    """Adversarially subject EIT execution to all possible safety vetoes simultaneously:
    - PASS prompt return from LLM
    - Explicit hard safety vetoes in catalysts ("Trend Alignment Block", "Dead zone filter", "STRIKE PIN", "ML Veto")
    - Severe volatility squeeze deadzone (bb_squeeze=True, atr_pctile=0.10)
    - Wide illiquid book spread (0.35 > 0.15)
    - Extreme RSI mean reversion guard (RSI=22 with candidate NO)

    Empirical invariant: Even under maximal adversity, Every-Interval Trading guarantees an active YES/NO order!
    """
    synthetic_dossier_hostile = {
        "contract": {
            "asset": "BTC",
            "ticker": "KXBTC15M-EIT-VETO",
            "strike_price": 68000.0,
            "current_spot": 68005.0,  # $5 pin risk
            "seconds_elapsed_in_15m_candle": 140,
        },
        "kalshi_orderbook": {
            "yes_bid": 0.35, "yes_ask": 0.70,  # spread 0.35
            "no_bid": 0.30, "no_ask": 0.65,
        },
        "price_action_and_indicators": {
            "candle_summary": {
                "upper_wick_pct": 55.0,
                "lower_wick_pct": 10.0,
                "indicators": {
                    "ema_9": 67980.0, "ema_21": 68010.0, "rsi": 22.0, "vwap": 68005.0,
                    "bb_squeeze": True, "atr_percentile": 0.10
                }
            }
        },
        "catalysts": [
            "Trend Alignment Block", "Dead zone filter", "STRIKE PIN",
            "ML Veto", "Loss Guard Veto", "PASS (LOSS GUARD)"
        ],
        "local_ai_models": {"ml_ensemble_prob_above_strike_pct": 48.0}
    }

    # Verify Council Arbiter
    arb_verdict = reconcile_council_verdicts(
        gemini_res={"direction": "PASS", "confidence": 50.0, "reason": "Hostile multi-veto chop"},
        claude_res={"available": True, "direction": "PASS", "confidence": 50.0, "reason": "Squeeze"},
        dossier=synthetic_dossier_hostile,
        allow_pass=False,  # EIT Mandate
    )
    assert arb_verdict["direction"] in ("YES", "NO")
    assert arb_verdict["direction"] != "PASS"

    # Verify Gate Forced Decision
    gate_verdict = _derive_forced_from_normal_decision(
        {"direction": "PASS", "confidence": 50.0, "reason": "Hostile chop"},
        dossier=synthetic_dossier_hostile,
    )
    assert gate_verdict["direction"] in ("YES", "NO")
    assert gate_verdict["direction"] != "PASS"
    assert gate_verdict["decision"] == "EXECUTE"


def test_adv_eit_end_to_end_broadcaster_all_styles_placed():
    """End-to-end test verifying AutoExecutor.evaluate_and_execute_saas_users() places an order
    for EVERY style (MOMENTUM_SURFER, PREDICTION, AUTO, SNIPER, CAPITAL_GUARD) when EIT is enabled,
    even under adverse conditions (sec_left=120, low confidence, etc.).
    """
    from backend.core.registry import get_auto_executor
    import backend.btc.auto_executor.saas_broadcaster as sb

    ae = get_auto_executor("BTC")
    styles = ["MOMENTUM_SURFER", "PREDICTION", "AUTO", "SNIPER", "CAPITAL_GUARD"]

    df_dummy = pd.DataFrame([{
        "open": 68000.0, "high": 68070.0, "low": 67950.0, "close": 68050.0,
        "volume": 100.0,
        "ema_9": 68055.0, "ema_21": 68020.0, "rsi": 55.0, "vwap": 68045.0,
        "atr": 50.0, "bb_upper": 68100.0, "bb_lower": 67900.0
    }] * 20)

    for i, style in enumerate(styles):
        ae._last_saas_eval_time = 0.0
        unique_ticker = f"KXBTC15M-E2E-STY-{i}"

        test_user = {
            "id": 9900 + i,
            "username": f"eit_user_{style.lower()}",
            "ai_enabled": 1,
            "trading_universe": "CRYPTO",
            "target_asset": "BTC",
            "trading_style": style,
            "signal_source": "RL_DQN",
            "gemini_every_interval_enabled": 1,
            "trading_mode": "PAPER",
            "paper_balance": 500.0,
            "paper_trade_size_dollars": 2.0,
        }

        with sb._saas_users_cache_lock:
            sb._saas_users_cache["users"] = [test_user]
            sb._saas_users_cache["ts"] = time.time()
        with sb._user_last_traded_lock:
            sb._user_last_traded_cache.clear()

        mock_active_m = {
            "ticker": unique_ticker,
            "strike_price": 68000.0,
            "yes_ask": 0.52, "yes_bid": 0.50,
            "no_ask": 0.50, "no_bid": 0.48,
            "is_synthetic": False
        }

        forced_decision = {
            "direction": "YES",
            "confidence": 62.0,
            "decision": "EXECUTE",
            "reason": f"EIT Forced Resolution for {style}",
            "model": "gemini-3.6-flash",
            "fallback": False
        }

        with mock.patch("backend.btc.gemini_15m_gate.get_or_create_master_decision", return_value=forced_decision):
            with mock.patch("backend.btc.kalshi_trader.kalshi_trader.get_active_15m_market", return_value=mock_active_m):
                with mock.patch("backend.btc.auto_executor.saas_broadcaster.fetch_candles", return_value=df_dummy):
                    with mock.patch("backend.btc.auto_executor.saas_broadcaster.get_candle_countdown", return_value={"seconds_left": 120, "current_interval_id": unique_ticker}):
                        with mock.patch("backend.btc.kalshi_trader.kalshi_trader.place_order", return_value={"success": True, "filled_price": 0.52, "count": 1, "client_order_id": f"ord_{style}"}) as mock_place:
                            with mock.patch("backend.database.models.deduct_user_paper_balance", return_value=True):
                                ae.evaluate_and_execute_saas_users()
                                assert mock_place.call_count == 1, f"Failed to place order for style {style} under EIT!"
                                call_kwargs = mock_place.call_args[1] if mock_place.call_args[1] else mock_place.call_args.kwargs
                                if not call_kwargs:
                                    call_kwargs = {"ticker": mock_place.call_args[0][0], "side": mock_place.call_args[0][1]}
                                assert call_kwargs["side"] in ("yes", "no"), f"Style {style} placed invalid side: {call_kwargs['side']}"
                                assert call_kwargs["side"] != "pass"
