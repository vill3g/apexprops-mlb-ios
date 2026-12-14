"""Unit tests for Feature 3: Order Intent Crash Recovery & Concurrency/Lock Resilience."""

import os
import sqlite3
import subprocess
import sys
import threading
import time
import pytest

from backend.database import models, order_intents
from backend.database.models import CrossProcessLock


@pytest.fixture(autouse=True)
def clean_test_intents():
    """Ensure test intents and locks are cleaned up before and after each test."""
    test_keys = ["test_user_rec_1", "test_user_rec_2", "test_user_rec_3", "test_user_rec_4", "user:9099"]
    for k in test_keys:
        for suffix in ["T1", "T2", "T3", "T4"]:
            order_intents.release(k, f"KXBTC15M-{suffix}")
    yield
    for k in test_keys:
        for suffix in ["T1", "T2", "T3", "T4"]:
            order_intents.release(k, f"KXBTC15M-{suffix}")


def test_reconcile_stale_sending_unconfirmed_released():
    """If an intent was stranded in 'sending' and no trade was recorded, it must be released."""
    acc_key = "test_user_rec_1"
    ticker = "KXBTC15M-T1"
    order_intents.release(acc_key, ticker)

    # Simulate crash: insert stranded intent 90s ago
    past = time.time() - 90.0
    conn = order_intents._connect()
    with conn:
        conn.execute(
            "INSERT INTO order_intents (account_key, ticker, side, state, created_at, updated_at) "
            "VALUES (?, ?, 'YES', 'sending', ?, ?)",
            (acc_key, ticker, past, past),
        )
    conn.close()

    # Prior to reconciliation, claim is blocked
    assert order_intents.claim(acc_key, ticker, "YES") is False

    # Run startup reconciliation
    reconciled = order_intents.reconcile_stale_sending_intents(max_age_seconds=60.0, release_unconfirmed=True)
    assert reconciled >= 1

    # Verify intent was deleted/released
    assert order_intents.get(acc_key, ticker) is None

    # Verify user is NO LONGER locked out
    assert order_intents.claim(acc_key, ticker, "YES") is True
    order_intents.release(acc_key, ticker)


def test_reconcile_stale_sending_confirmed_transitions_to_filled():
    """If an intent was stranded in 'sending' but the trade was confirmed, transition to 'filled'."""
    acc_key = "user:9099"
    ticker = "KXBTC15M-T2"
    order_intents.release(acc_key, ticker)

    past = time.time() - 90.0
    conn = order_intents._connect()
    with conn:
        conn.execute(
            "INSERT INTO order_intents (account_key, ticker, side, state, created_at, updated_at) "
            "VALUES (?, ?, 'YES', 'sending', ?, ?)",
            (acc_key, ticker, past, past),
        )
        conn.execute(
            "INSERT OR REPLACE INTO trades (id, user_id, ticker, side, status, timestamp) "
            "VALUES (?, ?, ?, 'YES', 'OPEN', ?)",
            ("rec_trade_9099", 9099, ticker, past),
        )
    conn.close()

    reconciled = order_intents.reconcile_stale_sending_intents(max_age_seconds=60.0)
    assert reconciled >= 1

    # Intent must now be marked filled
    row = order_intents.get(acc_key, ticker)
    assert row is not None
    assert row["state"] == "filled"

    # Future claims must be BLOCKED to prevent duplicate entries
    assert order_intents.claim(acc_key, ticker, "YES") is False

    # Cleanup
    conn = order_intents._connect()
    with conn:
        conn.execute("DELETE FROM trades WHERE id = 'rec_trade_9099'")
    conn.close()
    order_intents.release(acc_key, ticker)


def test_reconcile_fresh_sending_intent_not_touched():
    """Intents actively sending within the last 60s must not be touched."""
    acc_key = "test_user_rec_3"
    ticker = "KXBTC15M-T3"
    order_intents.release(acc_key, ticker)

    fresh_time = time.time() - 10.0  # 10s ago (in-flight order)
    conn = order_intents._connect()
    with conn:
        conn.execute(
            "INSERT INTO order_intents (account_key, ticker, side, state, created_at, updated_at) "
            "VALUES (?, ?, 'YES', 'sending', ?, ?)",
            (acc_key, ticker, fresh_time, fresh_time),
        )
    conn.close()

    reconciled = order_intents.reconcile_stale_sending_intents(max_age_seconds=60.0)
    row = order_intents.get(acc_key, ticker)
    assert row is not None
    assert row["state"] == "sending"
    order_intents.release(acc_key, ticker)


def test_reconcile_abandon_mode_and_reclaim():
    """When release_unconfirmed=False, intent is marked 'abandoned' and claim() can reclaim it."""
    acc_key = "test_user_rec_4"
    ticker = "KXBTC15M-T4"
    order_intents.release(acc_key, ticker)

    past = time.time() - 80.0
    conn = order_intents._connect()
    with conn:
        conn.execute(
            "INSERT INTO order_intents (account_key, ticker, side, state, created_at, updated_at) "
            "VALUES (?, ?, 'YES', 'sending', ?, ?)",
            (acc_key, ticker, past, past),
        )
    conn.close()

    reconciled = order_intents.reconcile_stale_sending_intents(max_age_seconds=60.0, release_unconfirmed=False)
    assert reconciled >= 1
    row = order_intents.get(acc_key, ticker)
    assert row["state"] == "abandoned"

    # Enhanced claim() must succeed in reclaiming the abandoned row
    assert order_intents.claim(acc_key, ticker, "YES") is True
    row2 = order_intents.get(acc_key, ticker)
    assert row2["state"] == "sending"
    order_intents.release(acc_key, ticker)


def test_worker_singleton_lock_retry_window():
    """A 5-second lock timeout allows the incoming worker to wait for an exiting worker to finish."""
    lock_name = "test_worker_singleton_retry"

    def holder():
        l1 = CrossProcessLock(lock_name, timeout=2.0)
        l1.acquire()
        time.sleep(0.4)
        l1.release()

    t = threading.Thread(target=holder)
    t.start()
    time.sleep(0.05)  # Ensure holder acquired

    t0 = time.time()
    l2 = CrossProcessLock(lock_name, timeout=3.0)
    assert l2.acquire(timeout=3.0) is True
    dt = time.time() - t0
    assert 0.30 <= dt <= 1.0  # Successfully waited and acquired
    l2.release()
    t.join()


def test_worker_singleton_lock_held_raises_timeout():
    """If another worker is permanently holding the lock, timeout is raised after the window."""
    lock_name = "test_worker_singleton_block"
    l1 = CrossProcessLock(lock_name, timeout=5.0)
    l1.acquire()

    l2 = CrossProcessLock(lock_name, timeout=0.25)
    with pytest.raises(TimeoutError):
        l2.acquire(timeout=0.25)

    l1.release()
