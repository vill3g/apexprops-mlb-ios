"""
Walk-Forward Trainer v2.0 for the Empirical 15-Minute Binary Calibration Model.

Fetches rolling N-day 1-minute OHLCV candles from Coinbase Exchange (BTC-USD, ETH-USD, SOL-USD),
reconstructs every completed 15-minute interval (:00, :15, :30, :45), extracts 17 microstructural
features (original 10 + wick pressure, vol regime ratio, normalized 3m velocity, intrabar range
position, and cyclical session hour), compares v1 (10-feat) vs v2 (17-feat) on strict chronological
out-of-sample walk-forward validation (75% train / 25% OOS test), and saves
`backend/btc/models/empirical_15m_model.joblib` + `empirical_15m_metrics.json`.
"""

import argparse
import json
import math
import os
import time
from datetime import datetime, timezone

import joblib
import numpy as np
import requests
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MODELS_DIR = os.path.join(PROJECT_ROOT, "backend", "btc", "models")
MODEL_PATH = os.path.join(MODELS_DIR, "empirical_15m_model.joblib")
METRICS_PATH = os.path.join(MODELS_DIR, "empirical_15m_metrics.json")

ASSETS = [("BTC", "BTC-USD"), ("ETH", "ETH-USD")]

FEATURE_NAMES_V1 = [
    "sec_elapsed",
    "sec_left",
    "delta_pct",
    "abs_delta_pct",
    "ema9_signed_pct",
    "vwap_signed_pct",
    "trend_1m_3m_5m_align",
    "rvol_20",
    "p15_breakout",
    "sigma_cushion",
]

FEATURE_NAMES = FEATURE_NAMES_V1 + [
    "signed_wick_pressure",
    "prev_signed_wick_pressure",
    "vol_regime_ratio",
    "d3_signed_z",
    "intrabar_range_pos",
    "utc_hour_sin",
    "utc_hour_cos",
]


def fetch_coinbase_1m(product: str, days: int = 14):
    end_ts = (int(time.time()) // 60) * 60
    start_ts = end_ts - int(days * 86400)
    candles = {}
    cur_end = end_ts
    reqs = 0
    while cur_end > start_ts:
        cur_start = max(start_ts, cur_end - 295 * 60)
        url = f"https://api.exchange.coinbase.com/products/{product}/candles"
        params = {
            "granularity": 60,
            "start": datetime.fromtimestamp(cur_start, tz=timezone.utc).isoformat(),
            "end": datetime.fromtimestamp(cur_end, tz=timezone.utc).isoformat(),
        }
        try:
            r = requests.get(url, params=params, timeout=10, headers={"User-Agent": "KalshiEmpiricalTrainer/2.0"})
            if r.status_code == 200:
                for row in (r.json() or []):
                    t, l, h, o, c, v = int(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])
                    if o > 0 and c > 0:
                        candles[t] = {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v}
            elif r.status_code == 429:
                time.sleep(0.8)
                continue
        except Exception as e:
            print(f"  [warn] fetch error {product}: {e}")
        reqs += 1
        cur_end = cur_start
        time.sleep(0.11)
    ordered = [candles[k] for k in sorted(candles.keys())]
    print(f"  Fetched {len(ordered)} 1m candles for {product} ({reqs} reqs)")
    return ordered


def _wick_imbalance(bar):
    rng = max(1e-6, bar["h"] - bar["l"])
    uw = max(0.0, bar["h"] - max(bar["o"], bar["c"])) / rng
    lw = max(0.0, min(bar["o"], bar["c"]) - bar["l"]) / rng
    return lw - uw  # >0 = bullish absorption hammer, <0 = bearish shooting star


def enrich_1m_indicators(candles):
    k = 2.0 / (9.0 + 1.0)
    ema = None
    log_rets = []
    for i, c in enumerate(candles):
        ema = c["c"] if ema is None else (c["c"] * k + ema * (1.0 - k))
        c["ema9"] = ema

        w0 = max(0, i - 59)
        pv = 0.0
        vv = 0.0
        for j in range(w0, i + 1):
            cj = candles[j]
            v = max(cj["v"], 1e-6)
            pv += ((cj["h"] + cj["l"] + cj["c"]) / 3.0) * v
            vv += v
        c["vwap"] = pv / vv if vv > 0 else c["c"]

        v0 = max(0, i - 20)
        avg_v = sum(candles[j]["v"] for j in range(v0, i)) / max(1, i - v0) if i > 0 else c["v"]
        c["rvol"] = min(10.0, c["v"] / avg_v) if avg_v > 0 else 1.0

        c["d1"] = c["c"] - candles[max(0, i - 1)]["c"]
        c["d3"] = c["c"] - candles[max(0, i - 3)]["c"]
        c["d5"] = c["c"] - candles[max(0, i - 5)]["c"]

        c["wick_imb"] = _wick_imbalance(c)
        c["prev_wick_imb"] = candles[i - 1]["wick_imb"] if i > 0 else 0.0

        if i > 0 and candles[i - 1]["c"] > 0:
            lr = math.log(c["c"] / candles[i - 1]["c"])
            log_rets.append(lr)
        else:
            log_rets.append(0.0)

        s0 = max(0, i - 29)
        window_rets = log_rets[s0 : i + 1]
        if len(window_rets) >= 5:
            mean_r = sum(window_rets) / len(window_rets)
            var_r = sum((x - mean_r) ** 2 for x in window_rets) / len(window_rets)
            bar_sigma = math.sqrt(max(var_r, 1e-12))
            c["sigma_per_sec"] = max(0.000018, min(0.00035, bar_sigma / math.sqrt(60.0)))
        else:
            bar_sigma = 0.00046
            c["sigma_per_sec"] = 0.00006

        # 5-bar short-term vol vs 30-bar vol ratio
        s5 = max(0, i - 4)
        w5 = log_rets[s5 : i + 1]
        if len(w5) >= 3:
            m5 = sum(w5) / len(w5)
            v5 = sum((x - m5) ** 2 for x in w5) / len(w5)
            sig5 = math.sqrt(max(v5, 1e-12))
            c["vol_regime_ratio"] = min(4.0, sig5 / max(bar_sigma, 1e-6))
        else:
            c["vol_regime_ratio"] = 1.0


def build_dataset(asset_code: str, candles):
    intervals = {}
    for c in candles:
        b = (c["t"] // 900) * 900
        intervals.setdefault(b, []).append(c)

    sorted_buckets = sorted(intervals.keys())
    X_rows = []
    y_rows = []
    meta_rows = []

    for idx, b in enumerate(sorted_buckets):
        arr = sorted(intervals[b], key=lambda x: x["t"])
        if len(arr) < 14:
            continue
        strike = arr[0]["o"]
        final_close = arr[-1]["c"]
        outcome_yes = 1 if final_close >= strike else 0

        prev_h = max(x["h"] for x in intervals[sorted_buckets[idx - 1]]) if idx > 0 else None
        prev_l = min(x["l"] for x in intervals[sorted_buckets[idx - 1]]) if idx > 0 else None

        run_high = arr[0]["h"]
        run_low = arr[0]["l"]

        # Sample minutes 1..13 (end of minute m)
        for m in range(1, min(14, len(arr))):
            bar = arr[m - 1]
            run_high = max(run_high, bar["h"])
            run_low = min(run_low, bar["l"])

            sec_elapsed = float(m * 60)
            sec_left = float(900 - m * 60)
            price = bar["c"]
            delta_pct = (price - strike) / strike * 100.0
            abs_delta_pct = abs(delta_pct)
            side = 1.0 if delta_pct >= 0 else -1.0

            ema9_signed_pct = ((price - bar["ema9"]) / price * 100.0) * side
            vwap_signed_pct = ((price - bar["vwap"]) / price * 100.0) * side

            align = 0.0
            for d in (bar["d1"], bar["d3"], bar["d5"]):
                if d * side > 0:
                    align += 1.0
                elif d * side < 0:
                    align -= 1.0

            p15_brk = 0.0
            if prev_h and prev_l:
                if side > 0 and price > prev_h:
                    p15_brk = 1.0
                elif side < 0 and price < prev_l:
                    p15_brk = 1.0

            exp_move_pct = max(0.015, bar["sigma_per_sec"] * math.sqrt(max(1.0, sec_left)) * 100.0)
            sigma_cushion = min(6.0, abs_delta_pct / exp_move_pct)

            # New v2 microstructural features
            signed_wick_pressure = bar["wick_imb"] * side
            prev_signed_wick_pressure = bar["prev_wick_imb"] * side
            vol_regime_ratio = bar["vol_regime_ratio"]
            d3_signed_z = max(-5.0, min(5.0, ((bar["d3"] / price * 100.0) * side) / exp_move_pct))

            rng15 = max(1e-6, run_high - run_low)
            raw_pos = ((price - run_low) / rng15) * 2.0 - 1.0  # [-1, +1]
            intrabar_range_pos = raw_pos * side

            utc_hour = (bar["t"] % 86400) / 3600.0
            utc_hour_sin = math.sin(2.0 * math.pi * utc_hour / 24.0)
            utc_hour_cos = math.cos(2.0 * math.pi * utc_hour / 24.0)

            side_wins = 1 if ((side > 0 and outcome_yes == 1) or (side < 0 and outcome_yes == 0)) else 0

            X_rows.append([
                sec_elapsed,
                sec_left,
                delta_pct,
                abs_delta_pct,
                ema9_signed_pct,
                vwap_signed_pct,
                align,
                bar["rvol"],
                p15_brk,
                sigma_cushion,
                signed_wick_pressure,
                prev_signed_wick_pressure,
                vol_regime_ratio,
                d3_signed_z,
                intrabar_range_pos,
                utc_hour_sin,
                utc_hour_cos,
            ])
            y_rows.append(side_wins)
            meta_rows.append({
                "asset": asset_code,
                "bucket": b,
                "minute": m,
                "side": "YES" if side > 0 else "NO",
                "abs_delta_pct": abs_delta_pct,
                "p15_breakout": p15_brk,
                "rvol": bar["rvol"],
                "align": align,
                "ema_ok": ema9_signed_pct > 0,
                "vwap_ok": vwap_signed_pct > 0,
                "d3_ok": (bar["d3"] * side) > 0,
            })

    return np.array(X_rows, dtype=np.float32), np.array(y_rows, dtype=np.int32), meta_rows


def _fit_ensemble(X_tr, y_tr):
    hgb = HistGradientBoostingClassifier(
        max_iter=180,
        max_depth=4,
        learning_rate=0.04,
        min_samples_leaf=50,
        l2_regularization=2.0,
        random_state=42,
    )
    cal_hgb = CalibratedClassifierCV(hgb, method="isotonic", cv=3)
    cal_hgb.fit(X_tr, y_tr)

    lr = Pipeline([
        ("scaler", StandardScaler()),
        ("clf", LogisticRegression(C=0.4, max_iter=500)),
    ])
    lr.fit(X_tr, y_tr)
    return cal_hgb, lr


def train_and_evaluate(days: int = 14):
    os.makedirs(MODELS_DIR, exist_ok=True)
    all_X, all_y = [], []
    per_asset_data = {}

    print(f"=== Training Empirical 15M Calibration Model v2.0 ({days}-day lookback) ===")
    for code, product in ASSETS:
        candles = fetch_coinbase_1m(product, days=days)
        enrich_1m_indicators(candles)
        X, y, meta = build_dataset(code, candles)
        per_asset_data[code] = (X, y, meta)
        all_X.append(X)
        all_y.append(y)

    # Strict chronological split by 15m bucket (75% train / 25% out-of-sample test, zero leakage)
    X_tr_list, y_tr_list = [], []
    X_te_list, y_te_list, meta_te_list = [], [], []

    for code, (X, y, meta) in per_asset_data.items():
        buckets = sorted(set(m["bucket"] for m in meta))
        split_bucket = buckets[int(len(buckets) * 0.75)]
        tr_idx = [i for i, m in enumerate(meta) if m["bucket"] < split_bucket]
        te_idx = [i for i, m in enumerate(meta) if m["bucket"] >= split_bucket]
        X_tr_list.append(X[tr_idx])
        y_tr_list.append(y[tr_idx])
        X_te_list.append(X[te_idx])
        y_te_list.append(y[te_idx])
        meta_te_list.extend([meta[i] for i in te_idx])

    X_train = np.vstack(X_tr_list)
    y_train = np.concatenate(y_tr_list)
    X_test = np.vstack(X_te_list)
    y_test = np.concatenate(y_te_list)

    print(f"\nDataset: {len(X_train)} train rows | {len(X_test)} out-of-sample test rows")

    # Baseline v1 (10 features) on exact same split
    v1_hgb, v1_lr = _fit_ensemble(X_train[:, :10], y_train)
    p_v1 = 0.65 * v1_hgb.predict_proba(X_test[:, :10])[:, 1] + 0.35 * v1_lr.predict_proba(X_test[:, :10])[:, 1]
    v1_auc = float(roc_auc_score(y_test, p_v1))
    v1_brier = float(brier_score_loss(y_test, p_v1))
    v1_ll = float(log_loss(y_test, p_v1))

    # Candidate v2 (17 features)
    v2_hgb, v2_lr = _fit_ensemble(X_train, y_train)
    p_hgb = v2_hgb.predict_proba(X_test)[:, 1]
    p_lr = v2_lr.predict_proba(X_test)[:, 1]
    p_blend = 0.65 * p_hgb + 0.35 * p_lr

    auc = float(roc_auc_score(y_test, p_blend))
    brier = float(brier_score_loss(y_test, p_blend))
    ll = float(log_loss(y_test, p_blend))

    print(f"\n[OOS Baseline v1 (10 feats)] ROC-AUC: {v1_auc:.4f} | Brier: {v1_brier:.4f} | LogLoss: {v1_ll:.4f}")
    print(f"[OOS Upgraded v2 (17 feats)] ROC-AUC: {auc:.4f} | Brier: {brier:.4f} | LogLoss: {ll:.4f}")

    # BTC-only OOS metrics
    btc_idx = [i for i, m in enumerate(meta_te_list) if m["asset"] == "BTC"]
    btc_m67 = [i for i in btc_idx if 6 <= meta_te_list[i]["minute"] <= 7]
    btc_auc = float(roc_auc_score(y_test[btc_idx], p_blend[btc_idx])) if btc_idx else 0.0
    btc_brier = float(brier_score_loss(y_test[btc_idx], p_blend[btc_idx])) if btc_idx else 0.0
    btc_m67_auc = float(roc_auc_score(y_test[btc_m67], p_blend[btc_m67])) if btc_m67 else 0.0
    btc_m67_v1_auc = float(roc_auc_score(y_test[btc_m67], p_v1[btc_m67])) if btc_m67 else 0.0
    print(f"[OOS BTC All Minutes]        ROC-AUC: {btc_auc:.4f} | Brier: {btc_brier:.4f} (n={len(btc_idx)})")
    print(f"[OOS BTC Minutes 6-7]        v1 AUC:  {btc_m67_v1_auc:.4f} -> v2 AUC: {btc_m67_auc:.4f} (n={len(btc_m67)})")

    prime_metrics = {}
    for label, cond_fn in [
        ("ALL M06-M07 (All Assets)", lambda m, p: 6 <= m["minute"] <= 7),
        ("BTC M06-M07 All", lambda m, p: m["asset"] == "BTC" and 6 <= m["minute"] <= 7),
        ("BTC M06-M07 + P_true >= 70%", lambda m, p: m["asset"] == "BTC" and 6 <= m["minute"] <= 7 and p >= 0.70),
        ("BTC M06-M07 + P_true >= 78%", lambda m, p: m["asset"] == "BTC" and 6 <= m["minute"] <= 7 and p >= 0.78),
        ("M06-M09 + P_true >= 75%", lambda m, p: 6 <= m["minute"] <= 9 and p >= 0.75),
        ("M06-M09 + Full Conf + |d|>=0.08%", lambda m, p: 6 <= m["minute"] <= 9 and m["ema_ok"] and m["vwap_ok"] and m["d3_ok"] and m["abs_delta_pct"] >= 0.08),
    ]:
        idxs = [i for i, m in enumerate(meta_te_list) if cond_fn(m, p_blend[i])]
        if idxs:
            acc = float(np.mean(y_test[idxs])) * 100.0
            avg_p = float(np.mean(p_blend[idxs])) * 100.0
            prime_metrics[label] = {"win_rate_pct": round(acc, 2), "avg_pred_pct": round(avg_p, 2), "samples": len(idxs)}
            print(f"  {label:<36}: Win {acc:5.1f}% (Avg Pred {avg_p:5.1f}%, n={len(idxs)})")

    # Auto-select winning feature set by out-of-sample LogLoss (tie-break Brier)
    use_v2 = (ll < v1_ll) and (brier <= v1_brier)
    if use_v2:
        selected_feats = FEATURE_NAMES
        selected_version = "2.0.0"
        sel_auc, sel_brier, sel_ll = auc, brier, ll
        sel_p = p_blend
        X_full = np.vstack(all_X)
    else:
        selected_feats = FEATURE_NAMES_V1
        selected_version = "2.1.0-10feat"
        sel_auc, sel_brier, sel_ll = v1_auc, v1_brier, v1_ll
        sel_p = p_v1
        X_full = np.vstack(all_X)[:, :10]
        btc_auc = float(roc_auc_score(y_test[btc_idx], p_v1[btc_idx])) if btc_idx else 0.0
        btc_brier = float(brier_score_loss(y_test[btc_idx], p_v1[btc_idx])) if btc_idx else 0.0
    print(f"\n>>> Selected Production Model: {selected_version} ({len(selected_feats)} feats) | OOS AUC={sel_auc:.4f}, Brier={sel_brier:.4f}, LogLoss={sel_ll:.4f}")

    # Recompute prime metrics on the selected production model
    prime_metrics = {}
    for label, cond_fn in [
        ("ALL M06-M07 (All Assets)", lambda m, p: 6 <= m["minute"] <= 7),
        ("BTC M06-M07 All", lambda m, p: m["asset"] == "BTC" and 6 <= m["minute"] <= 7),
        ("BTC M06-M07 + P_true >= 70%", lambda m, p: m["asset"] == "BTC" and 6 <= m["minute"] <= 7 and p >= 0.70),
        ("BTC M06-M07 + P_true >= 78%", lambda m, p: m["asset"] == "BTC" and 6 <= m["minute"] <= 7 and p >= 0.78),
        ("M06-M09 + P_true >= 75%", lambda m, p: 6 <= m["minute"] <= 9 and p >= 0.75),
        ("M06-M09 + Full Conf + |d|>=0.08%", lambda m, p: 6 <= m["minute"] <= 9 and m["ema_ok"] and m["vwap_ok"] and m["d3_ok"] and m["abs_delta_pct"] >= 0.08),
    ]:
        idxs = [i for i, m in enumerate(meta_te_list) if cond_fn(m, sel_p[i])]
        if idxs:
            acc = float(np.mean(y_test[idxs])) * 100.0
            avg_p = float(np.mean(sel_p[idxs])) * 100.0
            prime_metrics[label] = {"win_rate_pct": round(acc, 2), "avg_pred_pct": round(avg_p, 2), "samples": len(idxs)}

    # Refit final production bundle on 100% of N-day data
    y_full = np.concatenate(all_y)
    cal_hgb_full, lr_full = _fit_ensemble(X_full, y_full)

    import sklearn
    bundle = {
        "version": selected_version,
        "sklearn_version": sklearn.__version__,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "days": days,
        "feature_names": selected_feats,
        "hgb": cal_hgb_full,
        "lr": lr_full,
        "weights": {"hgb": 0.65, "lr": 0.35},
        "oos_auc": round(sel_auc, 4),
        "oos_brier": round(sel_brier, 4),
        "oos_logloss": round(sel_ll, 4),
        "baseline_v1_auc": round(v1_auc, 4),
        "baseline_v1_brier": round(v1_brier, 4),
        "candidate_v2_auc": round(auc, 4),
        "candidate_v2_brier": round(brier, 4),
        "btc_oos_auc": round(btc_auc, 4),
        "btc_oos_brier": round(btc_brier, 4),
        "btc_m67_v1_auc": round(btc_m67_v1_auc, 4),
        "btc_m67_v2_auc": round(btc_m67_auc, 4),
        "prime_metrics": prime_metrics,
    }
    joblib.dump(bundle, MODEL_PATH)

    summary = {k: v for k, v in bundle.items() if k not in ("hgb", "lr")}
    with open(METRICS_PATH, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print(f"\nSaved calibrated v2.0 model -> {MODEL_PATH}")
    print(f"Saved metrics report        -> {METRICS_PATH}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=14)
    args = parser.parse_args()
    train_and_evaluate(days=args.days)
