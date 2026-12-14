
import logging

logger = logging.getLogger(__name__)
import os
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np

try:
    from zoneinfo import ZoneInfo
except ImportError:
    pass


from backend.btc.backtest import analyze_calibration_overconfidence
from backend.btc.ml_engine import get_ml_engine
from backend.core.trade_time import trade_epoch

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "data")
HISTORY_FILE = os.path.join(DATA_DIR, "trades_history.json")
CONFIG_FILE = os.path.join(DATA_DIR, "trading_config.json")

_DRIFT_RETRAIN_LOCK = threading.Lock()
_DRIFT_RETRAIN_LAST_TS: Dict[str, float] = {}
_DRIFT_RETRAIN_IN_FLIGHT: set = set()
_DRIFT_RETRAIN_COOLDOWN_SEC = 1800.0  # 30 minutes per asset

class RiskManagerMixin:
        def _compute_effective_daily_risk(self, today_trades: list) -> tuple:
            """Returns (today_net_pnl, open_collateral, effective_risk) for a list of
            today's trades already filtered to the current mode. Shared by
            check_risk_budget() and get_status() so pause/block logic never diverges.
            """
            today_net_pnl = sum(float(t.get("pnl", 0.0)) for t in today_trades if t.get("status") in ["SETTLED", "CLOSED"])
            # Also account for realized profits already locked in on still-open trades (partial exits, trailing TP)
            today_net_pnl += sum(float(t.get("realized_pnl", 0.0)) for t in today_trades if t.get("status") == "OPEN" and float(t.get("realized_pnl", 0.0)) != 0.0)
            open_collateral = sum(
                float(t.get("entry_price", 0.50)) * float(t.get("count", 1.0))
                for t in today_trades
                if t.get("status") in ["OPEN", "PENDING"]
            )
            effective_risk = today_net_pnl - open_collateral
            return today_net_pnl, open_collateral, effective_risk

        def check_risk_budget(self, trades: Optional[List[Dict[str, Any]]] = None) -> Optional[str]:
            """Returns None if trading is allowed, or a human-readable reason string if blocked.
    
            Enforces today's ET trade count limit (max_daily_trades) and effective risk limit (max_daily_risk),
            where effective risk = settled net PnL minus open trade collateral.
            """
            if trades is None:
                trades = self.get_trades_history()
            today_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")

            def _is_today_trade(trade_item: Dict[str, Any]) -> bool:
                ts = trade_item.get("timestamp")
                if not ts:
                    return False
                ep = trade_epoch(ts)
                if ep > 0.0:
                    dt = datetime.fromtimestamp(ep, ZoneInfo("America/New_York"))
                    return dt.strftime("%Y-%m-%d") == today_str
                return str(ts).startswith(today_str)

            today_trades = [
                t for t in trades
                if t.get("mode", self.mode).upper() == self.mode
                and _is_today_trade(t)
            ]
            if len(today_trades) >= self.max_daily_trades:
                return f"Max daily trades reached ({len(today_trades)}/{self.max_daily_trades})"
    
            today_net_pnl, open_collateral, effective_risk = self._compute_effective_daily_risk(today_trades)
            if effective_risk <= -abs(self.max_daily_risk):
                return (
                    f"Max daily risk limit reached (Settled PnL: ${today_net_pnl:.2f}, "
                    f"Open Collateral: ${open_collateral:.2f}, Effective: ${effective_risk:.2f} <= -${self.max_daily_risk:.2f})"
                )

            # Circuit Breaker: Halt trading after 3 consecutive losing INTERVALS
            interval_pnl_map = {}
            for trade in sorted(today_trades, key=lambda x: trade_epoch(x.get("timestamp"))):
                ticker = trade.get("ticker")
                if trade.get("status") in ["SETTLED", "CLOSED"]:
                    pnl = float(trade.get("pnl", 0.0))
                    interval_pnl_map.setdefault(ticker, []).append(pnl)
                    
            consecutive_losses = 0
            for ticker in reversed(list(interval_pnl_map.keys())):
                net_interval_pnl = sum(interval_pnl_map[ticker])
                if net_interval_pnl < 0.0:
                    consecutive_losses += 1
                    if consecutive_losses >= 3:
                        return f"Circuit Breaker Activated: {consecutive_losses} consecutive losing intervals. Halting to protect capital."
                else:
                    break
            return None

        def check_live_calibration_drift(self, min_samples: int = 40, window: int = 100) -> Dict[str, Any]:
            """
            Computes 10-bucket calibration over trailing settled trades (up to window) and checks
            for systematic calibration drift / overconfidence using analyze_calibration_overconfidence.
            If drift is detected, logs a warning and triggers async ml_engine.train(force=True).
            """
            trades = self.get_trades_history()
            settled_trades = [
                t for t in trades
                if t.get("status") in ["SETTLED", "CLOSED"]
                and t.get("result") in ["WIN", "LOSS"]
                and (t.get("predicted_probability") is not None or t.get("probability_percent") is not None)
            ]
            trailing = settled_trades[-window:] if len(settled_trades) > window else settled_trades
    
            if len(trailing) < min_samples:
                return {
                    "status": "insufficient_data",
                    "sample_count": len(trailing),
                    "min_samples": min_samples,
                    "drift_detected": False,
                    "calibration_table": [],
                }
    
            preds = []
            actuals = []
            for t in trailing:
                p = t.get("predicted_probability")
                if p is None:
                    p = float(t.get("probability_percent", 50)) / 100.0
                else:
                    p = float(p)
                p = max(0.0, min(1.0, p))
                y = 1.0 if t.get("result") == "WIN" else 0.0
                preds.append(p)
                actuals.append(y)
    
            p_arr = np.array(preds)
            y_arr = np.array(actuals)
    
            calibration_table = []
            for b in range(10):
                low = b * 0.10
                high = (b + 1) * 0.10
                if b == 9:
                    mask = (p_arr >= low) & (p_arr <= high)
                else:
                    mask = (p_arr >= low) & (p_arr < high)
    
                count = int(np.sum(mask))
                if count > 0:
                    mean_p = float(np.mean(p_arr[mask]))
                    realized_wr = float(np.mean(y_arr[mask]))
                else:
                    mean_p = float((low + high) / 2.0)
                    realized_wr = 0.0
    
                calibration_table.append({
                    "bucket": f"{int(low * 100)}-{int(high * 100)}%",
                    "count": count,
                    "mean_predicted_prob": round(mean_p, 4),
                    "realized_win_rate": round(realized_wr, 4),
                    "diff": round(mean_p - realized_wr, 4),
                })
    
            min_bucket = max(3, min_samples // 15)
            drift_detected, reason = analyze_calibration_overconfidence(calibration_table, min_bucket_count=min_bucket)
    
            retrain_triggered = False
            if drift_detected:
                _asset_key = str(getattr(self, "asset", "BTC") or "BTC").upper()
                _now_ts = time.time()
                _should_launch = False
                with _DRIFT_RETRAIN_LOCK:
                    _last_ts = _DRIFT_RETRAIN_LAST_TS.get(_asset_key, 0.0)
                    if _asset_key not in _DRIFT_RETRAIN_IN_FLIGHT and (_now_ts - _last_ts) >= _DRIFT_RETRAIN_COOLDOWN_SEC:
                        _DRIFT_RETRAIN_IN_FLIGHT.add(_asset_key)
                        _DRIFT_RETRAIN_LAST_TS[_asset_key] = _now_ts
                        _should_launch = True

                if _should_launch:
                    logger.warning(f"[AutoExecutor] Live calibration drift detected ({_asset_key}): {reason}. Triggering ML model retraining and Platt calibration refit.")
                    def _drift_retrain_and_recalibrate(_ak=_asset_key):
                        try:
                            try:
                                ml_eng = get_ml_engine()
                                ml_eng.train(force=True)
                            except Exception as _tr_err:
                                logger.error(f"[AutoExecutor] Drift ML retraining failed: {_tr_err}")
                            try:
                                from backend.scripts.calibrate_rl import calibrate
                                cal_res = calibrate()
                                logger.info(f"[AutoExecutor] Automated Platt calibration refit succeeded: a={cal_res.get('a'):.4f}, b={cal_res.get('b'):.4f}")
                            except Exception as _cal_err:
                                logger.error(f"[AutoExecutor] Automated Platt calibration refit failed: {_cal_err}")
                        finally:
                            with _DRIFT_RETRAIN_LOCK:
                                _DRIFT_RETRAIN_IN_FLIGHT.discard(_ak)

                    try:
                        threading.Thread(target=_drift_retrain_and_recalibrate, daemon=True, name=f"MLDriftRetrainThread-{_asset_key}").start()
                        retrain_triggered = True
                    except Exception as e:
                        with _DRIFT_RETRAIN_LOCK:
                            _DRIFT_RETRAIN_IN_FLIGHT.discard(_asset_key)
                        logger.error(f"[AutoExecutor] Failed to launch drift retraining thread: {e}")
                else:
                    logger.info(f"[AutoExecutor] Live calibration drift detected ({_asset_key}), but retrain is throttled/in-flight.")

            return {
                "status": "ok",
                "sample_count": len(trailing),
                "drift_detected": drift_detected,
                "retrain_triggered": retrain_triggered,
                "reason": reason,
                "calibration_table": calibration_table,
            }



