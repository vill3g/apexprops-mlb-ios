import logging
from logging.handlers import RotatingFileHandler
import os
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
import sys
import threading
import time
import traceback

# Add project root to sys.path
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

LOG_FILE = os.path.join(APP_DIR, "worker.log")
logger = logging.getLogger('worker')
if not logger.handlers:
    _fh = RotatingFileHandler(LOG_FILE, maxBytes=50 * 1024 * 1024, backupCount=10, encoding="utf-8")
    _fh.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))
    logger.addHandler(_fh)
    logger.setLevel(logging.INFO)
# app-file-logging (audit 2026-12-18): worker.log above only receives the "worker" logger.
# The broadcaster, settler, kalshi_trader and edge_model log under their own module names,
# so attach a root-level file too: logs/worker_app.log gets everything this process logs.
try:
    from backend.core.app_logging import install_file_logging
    install_file_logging("worker_app")
except Exception as _app_log_err:
    logger.warning(f"[Logging] could not attach logs/worker_app.log: {_app_log_err}")
_worker_lock = None

from backend.core.registry import get_auto_executor
from backend.database.models import init_db
from backend.sports_bridge.executor import SportsBridgeExecutor
from backend.saas_settler import (archive_old_trades, fast_exit_check,
                                  settle_saas_trades)

# decision-trace (audit 2026-12-18, architecture phase 1): record which exit each crypto trade
# decision takes, as a baseline for restructuring it. Does not modify the decision code.
# DECISION_TRACE=0 in the environment disables it.
try:
    import atexit as _atexit
    from backend.btc.decision_trace import install as _install_decision_trace, flush_all as _flush_decision_trace
    if _install_decision_trace():
        _atexit.register(_flush_decision_trace)
except Exception as _dt_err:
    logger.warning(f"[DecisionTrace] not started: {_dt_err}")

def run_worker():
    logger.info("================================================================")
    logger.info("   KALSHI AI TRADER - STANDALONE BACKGROUND WORKER STARTED      ")
    logger.info("================================================================")
    
    # Single instance: two workers would each place the same orders (duplicate LIVE trades).
    # A 5.0s retry window ensures rapid process restarts / supervisor reloads do not crash with TimeoutError.
    from backend.database.models import CrossProcessLock
    global _worker_lock
    _worker_lock = CrossProcessLock("worker_singleton", timeout=0.5)
    if not _worker_lock.acquire(blocking=False):
        logger.warning("[Worker] Another worker already holds worker_singleton lock. Exiting cleanly to prevent duplicate polling/429s.")
        return

    # Ensure database is initialized
    init_db()

    # Reconcile any stale order intents stranded in 'sending' state from a previous crash/restart
    # P0-5 fix: require_broker_verification=True ensures unverified LIVE intents transition to
    # 'ambiguous' instead of blindly releasing without querying Kalshi.
    try:
        from backend.database import order_intents
        reconciled = order_intents.reconcile_stale_sending_intents(
            max_age_seconds=60.0,
            require_broker_verification=True,
        )
        if reconciled > 0:
            logger.info(f"[Worker] Startup reconciliation recovered {reconciled} stale order intent(s).")
    except Exception as e:
        logger.error(f"[Worker] Order intent startup reconciliation error: {e}")
    
    # Start high-frequency spot streamer for synthetic settlement index
    try:
        from backend.btc.spot_streamer import start_spot_streamer
        start_spot_streamer()
        logger.info("[Worker] Sub-second Kraken spot streamer launched.")
    except Exception as e:
        logger.warning(f"[Worker] Spot streamer failed to start: {e}")

    # Start zero-latency in-memory Kalshi WebSocket orderbook streamer
    try:
        from backend.btc.kalshi_trader import kalshi_trader
        from backend.btc.kalshi_ws import start_kalshi_ws
        start_kalshi_ws(kalshi_trader)
        logger.info("[Worker] Zero-latency Kalshi WebSocket streamer launched.")
    except Exception as e:
        logger.warning(f"[Worker] Kalshi WebSocket streamer failed to start: {e}")

    # Start Kalshi active 15M contracts poller (BTC only)
    try:
        from backend.btc.kalshi_client import start_kalshi_background_poller
        start_kalshi_background_poller()
        logger.info("[Worker] Kalshi BTC 15M active contract poller launched.")
    except Exception as e:
        logger.warning(f"[Worker] Kalshi background poller failed to start: {e}")

    # Research data (audit Dec 14): 1-second BTC 15m quote + spot recorder, and the
    # sports decision log's leg-result resolver. Both only record; neither trades.
    try:
        from backend.btc.price_recorder import start_price_recorder
        start_price_recorder()
    except Exception as e:
        logger.warning(f"[Worker] Price recorder failed to start: {e}")
    try:
        from backend.sports_engine.decision_log import start_result_resolver
        start_result_resolver()
        logger.info("[Worker] Sports decision-log result resolver launched.")
    except Exception as e:
        logger.warning(f"[Worker] Sports decision-log resolver failed to start: {e}")
    try:
        # Dec 14: no-money tracking of 1st-half / 1st-quarter unders (records legs + results, never places orders)
        from backend.sports_engine.early_unders_tracker import start_early_unders_tracker
        start_early_unders_tracker()
        logger.info("[Worker] Early-settling unders paper tracker launched (record only).")
    except Exception as e:
        logger.warning(f"[Worker] Early-unders paper tracker failed to start: {e}")
    try:
        # Dec 17: full Kalshi Sports event/market snapshot & settlement logger (record only)
        from backend.sports_engine.kalshi_sports_logger import start_kalshi_sports_logger
        start_kalshi_sports_logger()
        logger.info("[Worker] Full Kalshi Sports training logger launched (record only).")
    except Exception as e:
        logger.warning(f"[Worker] Full Kalshi Sports logger failed to start: {e}")

    # P0-10 fix: Start OKX perpetual-swap flow collector + live 10s cache warmer
    try:
        from backend.btc.okx_flow_collector import start_collector as start_okx_collector
        start_okx_collector()
        logger.info("[Worker] OKX perp flow collector & 10s live cache warmer launched.")
    except Exception as e:
        logger.warning(f"[Worker] OKX flow collector failed to start: {e}")

    # Forex engine is retired/deprecated to focus resources on Crypto, Stocks & Sports
    # Forex background auto-executor loop intentionally disabled.
    
    # Fast stop-loss / take-profit watcher for financial universe.
    # Evaluates open crypto trades against fresh market bids every 0.35s when open positions exist,
    # and throttles cleanly to 2.5s when zero open crypto trades exist to save idle CPU/GIL cycles.
    sports_bridge = SportsBridgeExecutor()

    def _has_open_trades(crypto_only: bool = False) -> bool:
        try:
            from backend.database.models import get_db_connection
            with get_db_connection() as _c:
                if crypto_only:
                    row = _c.execute(
                        "SELECT 1 FROM trades WHERE status = 'OPEN' "
                        "AND (ticker LIKE 'KXBTC15M%' OR ticker LIKE 'KXETH15M%') LIMIT 1"
                    ).fetchone()
                else:
                    row = _c.execute("SELECT 1 FROM trades WHERE status = 'OPEN' LIMIT 1").fetchone()
                return row is not None
        except Exception:
            return True  # fail-safe: stay at fast cadence if DB check errors

    def _fast_exit_loop():
        while True:
            _has_open = _has_open_trades(crypto_only=True)
            if _has_open:
                try:
                    fast_exit_check()
                except Exception as e:
                    logger.warning(f"[Worker] Fast exit check error: {e}")
                time.sleep(0.35)  # Ultra-fast sub-500ms TP/SL watcher when positions are open
            else:
                time.sleep(2.5)   # Adaptive idle sleep when zero open crypto positions exist

    threading.Thread(target=_fast_exit_loop, daemon=True, name="FastExitWatcher").start()

    # Sports Universe: Dedicated background execution thread so heavy network requests
    # across sports series never block or delay the 15-minute Financial candle loop.
    def _sports_cycle_loop():
        logger.info("[Worker] Sports Execution Loop initialized (continuous execution, no refresh throttling).")
        while True:
            try:
                # Decoupled sports trade settlement: executes dedicated settlement pass alongside sports cycle
                try:
                    sports_bridge.settle_all_open_trades()
                except Exception as sse:
                    logger.error(f"[Worker] Sports settlement cycle error: {sse}", exc_info=True)

                sports_bridge.run_cycle()
                try:
                    from backend.sports_engine.ladder_executor import LadderExecutor
                    LadderExecutor.run_ladder_cycle()
                except Exception as le:
                    logger.error(f"[Worker] Ladder cycle error: {le}", exc_info=True)
                try:
                    from backend.sports_engine.singles_executor import DailySinglesExecutor
                    DailySinglesExecutor.run_singles_cycle()
                except Exception as se:
                    logger.error(f"[Worker] Singles cycle error: {se}", exc_info=True)
                try:
                    from backend.sports_engine.shadow_income_executor import ShadowIncomeExecutor
                    ShadowIncomeExecutor.run_shadow_income_cycle()
                except Exception as she:
                    logger.error(f"[Worker] Shadow Income cycle error: {she}", exc_info=True)
            except Exception as e:
                logger.error(f"[Worker] Sports Bridge cycle error: {e}", exc_info=True)
            time.sleep(4.0)

    threading.Thread(target=_sports_cycle_loop, daemon=True, name="SportsCycleLoop").start()

    # Investments Universe: Dedicated background execution thread for Robinhood US Stocks, ETFs & Options
    def _investments_cycle_loop():
        logger.info("[Worker] Investments Execution Loop initialized (Robinhood US Stocks, ETFs & Options).")
        try:
            from backend.investments.executor import InvestmentsExecutor
            inv_executor = InvestmentsExecutor()
        except Exception as e:
            logger.error(f"[Worker] Failed to initialize InvestmentsExecutor: {e}")
            return

        while True:
            try:
                inv_executor.run_cycle()
            except Exception as e:
                logger.error(f"[Worker] Investments cycle error: {e}")
            time.sleep(10.0)

    # Investments Execution Loop disabled per user request (phasing out Stocks universe).
    # threading.Thread(target=_investments_cycle_loop, daemon=True, name="InvestmentsCycleLoop").start()

    # SaaS Settlement Worker: Dedicated background daemon thread so network latency,
    # Kalshi 429 rate limits, and market result polling never block the main financial
    # execution loop or delay 15-minute candle rollovers.
    def _saas_settler_loop():
        logger.info("[Worker] SaasSettlerLoop initialized (independent background settlement daemon, adaptive idle sleep).")
        last_archive_ts = time.time()
        last_idle_sync_ts = 0.0
        while True:
            _has_open_crypto = _has_open_trades(crypto_only=True)
            _has_open = _has_open_crypto or _has_open_trades(crypto_only=False)
            now_ts = time.time()
            # S2 fix: even when 0 open trades exist in SQLite, run settler if an unresolved/ambiguous
            # LIVE order intent exists (or every 30s) so untracked Kalshi fills are recovered.
            _has_unresolved = False
            if not _has_open:
                try:
                    from backend.database import order_intents as _oi_w
                    _has_unresolved = _oi_w.has_unresolved_intents()
                except Exception:
                    _has_unresolved = False
            _periodic_sync_due = (not _has_open) and ((now_ts - last_idle_sync_ts) >= 30.0)
            if _has_open or _has_unresolved or _periodic_sync_due:
                if not _has_open:
                    last_idle_sync_ts = now_ts
                try:
                    settle_saas_trades(blocking=False)
                except Exception as e:
                    logger.error(f"[Worker] SaasSettlerLoop settlement error: {e}")
                    logger.error(traceback.format_exc())

            if (now_ts - last_archive_ts) >= 60.0:
                last_archive_ts = now_ts
                try:
                    archive_old_trades()
                except Exception as e:
                    logger.error(f"[Worker] SaasSettlerLoop archive error: {e}")

            time.sleep(0.5 if (_has_open_crypto or _has_unresolved) else (2.0 if _has_open else 2.5))  # 500ms only when crypto/ambiguous open; 2s for sports-only; 2.5s idle

    threading.Thread(target=_saas_settler_loop, daemon=True, name="SaasSettlerLoop").start()

    # Crypto Universe: evaluates the active crypto assets concurrently, prioritizing SaaS users first (S3).
    # Only active assets are looped (BTC). Retired assets (GOLD, SOL, DOGE) are no longer
    # evaluated or polled; any open positions they still have are settled by settle_saas_trades().
    from concurrent.futures import ThreadPoolExecutor
    from backend.config import ACTIVE_FINANCIAL_ASSETS
    financial_assets = list(ACTIVE_FINANCIAL_ASSETS)
    active_crypto_assets = financial_assets
    crypto_pool = ThreadPoolExecutor(max_workers=len(active_crypto_assets), thread_name_prefix="CryptoAssetLoop")
    heartbeat_tick = 0

    def _run_asset_cycle(asset_sym: str, run_legacy: bool):
        try:
            ae = get_auto_executor(asset_sym)
            # S3 fix: execute multi-tenant SaaS users FIRST before legacy single-user PAPER rollover
            ae.evaluate_and_execute_saas_users()
            if run_legacy:
                ae.check_and_execute_rollover()
        except Exception as e:
            logger.error(f"[Worker] AutoExecutor error for {asset_sym}: {e}")
            logger.error(traceback.format_exc())

    def _run_ordered_crypto_cycle(run_legacy: bool):
        for asset_sym in active_crypto_assets:
            _run_asset_cycle(asset_sym, run_legacy)

    crypto_future = None
    crypto_started_at = 0.0

    while True:
        try:
            if heartbeat_tick % 60 == 0:
                logger.info(f"[Worker] Heartbeat: financial background execution running (cycle {heartbeat_tick})")

            # High-priority active assets (strictly ordered per cycle: no race, no pile-up)
            _run_legacy = (heartbeat_tick % 10 == 0)
            now_loop = time.time()
            if crypto_future is not None:
                if crypto_future.done():
                    exc = crypto_future.exception()
                    if exc is not None:
                        logger.error(f"[Worker] Crypto cycle future error: {repr(exc)}")
                    crypto_future = None
                else:
                    elapsed_f = now_loop - crypto_started_at
                    if elapsed_f > 120.0:
                        logger.critical(
                            f"[Worker] Crypto cycle hung for {elapsed_f:.1f}s (> 120s limit); exiting process so watchdog respawns a clean worker."
                        )
                        # Diagnostics (Dec 14): log exactly where each crypto thread is stuck before exiting,
                        # so the cause of the hang shows up in the log. Search for "HUNG THREAD".
                        try:
                            import sys as _sys
                            _names = {t.ident: t.name for t in threading.enumerate()}
                            for _tid, _frame in _sys._current_frames().items():
                                _tname = _names.get(_tid, str(_tid))
                                if not str(_tname).startswith("CryptoAssetLoop"):
                                    continue
                                _stack = "".join(traceback.format_stack(_frame)[-25:])
                                logger.critical(f"[Worker] HUNG THREAD {_tname} stack:\n{_stack}")
                        except Exception as _dump_err:
                            logger.critical(f"[Worker] Could not dump hung thread stacks: {_dump_err}")
                        os._exit(1)
                    if elapsed_f > 30.0 and heartbeat_tick % 15 == 0:
                        logger.warning(f"[Worker] Crypto cycle still running ({elapsed_f:.1f}s); skipping duplicate submit.")
            if crypto_future is None:
                crypto_started_at = now_loop
                crypto_future = crypto_pool.submit(_run_ordered_crypto_cycle, _run_legacy)

            heartbeat_tick += 1
            if heartbeat_tick % 15 == 0:
                try:
                    from backend.database import order_intents
                    order_intents.reconcile_stale_sending_intents(
                        max_age_seconds=60.0,
                        require_broker_verification=True,
                    )
                except Exception as e:
                    logger.debug(f"[Worker] Periodic order intent reconciliation error: {e}")

        except Exception as e:
            logger.error(f"[Worker] Global financial loop error: {e}")

        time.sleep(0.35)  # Responsive financial tick

if __name__ == "__main__":
    run_worker()
