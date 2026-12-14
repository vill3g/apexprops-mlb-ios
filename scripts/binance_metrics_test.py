"""Walk-forward test: do Binance futures metrics (open interest, long/short, taker ratio) add to price-only features?

Features for a 15m bar that opens at t use only data available before t:
  - price features from bars that closed before t
  - metrics from the 5m row starting at t-5m (it finishes at t, so it is known before the bar opens)
Label: the bar's close above its open.
Train on the earliest 70% of bars, score on the latest 30%.
"""
import glob
import os
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

ROOT = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
CANDLES = os.path.join(ROOT, "backend", "data", "coinbase_btc15m_history.csv")
METRICS_DIR = os.path.join(os.environ.get("TEMP", ""), "binance_metrics_csv")

# ── 15m candles ────────────────────────────────────────────────────────
c15 = pd.read_csv(CANDLES).sort_values("time").drop_duplicates("time").reset_index(drop=True)
c15["t"] = pd.to_datetime(c15["time"], unit="s", utc=True)
c15 = c15.set_index("t")

# ── 5m metrics from the daily archives ────────────────────────────────
frames = [pd.read_csv(f) for f in sorted(glob.glob(os.path.join(METRICS_DIR, "*.csv")))]
m = pd.concat(frames, ignore_index=True)
m["t"] = pd.to_datetime(m["create_time"], utc=True)
m = m.sort_values("t").drop_duplicates("t").set_index("t")
m5 = m[["sum_open_interest", "count_long_short_ratio", "count_toptrader_long_short_ratio",
        "sum_taker_long_short_vol_ratio"]].astype(float)

# Map each 15m bar to the metrics row that finished just before it opened (row starting at t-5m).
idx = c15.index
need = idx - pd.Timedelta(minutes=5)
m_at = m5.reindex(need, method="ffill", tolerance=pd.Timedelta(minutes=10))
m_prev = m5.reindex(need - pd.Timedelta(minutes=15), method="ffill", tolerance=pd.Timedelta(minutes=20))
feat_m = pd.DataFrame(index=idx)
feat_m["oi_change_15m"] = (m_at["sum_open_interest"].values / m_prev["sum_open_interest"].values) - 1.0
feat_m["ls_accounts"] = m_at["count_long_short_ratio"].values
feat_m["ls_top_traders"] = m_at["count_toptrader_long_short_ratio"].values
feat_m["taker_ratio"] = m_at["sum_taker_long_short_vol_ratio"].values

# ── price features (only bars that closed before the bar being predicted) ─────
c, o, h, l, v = c15["close"], c15["open"], c15["high"], c15["low"], c15["volume"]
feat_p = pd.DataFrame(index=idx)
for n in (1, 2, 4, 8, 16):
    feat_p[f"ret_{n}"] = c.pct_change(n)
delta = c.diff()
gain = delta.clip(lower=0).rolling(14).mean()
loss = (-delta.clip(upper=0)).rolling(14).mean()
feat_p["rsi14"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
feat_p["ema_gap"] = (c.ewm(span=9).mean() - c.ewm(span=21).mean()) / c
mid, sd = c.rolling(20).mean(), c.rolling(20).std()
feat_p["bb_pct"] = (c - (mid - 2 * sd)) / (4 * sd)
tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
feat_p["atr_pct"] = tr.rolling(14).mean() / c
feat_p["vol_ratio"] = v / v.rolling(20).mean()
feat_p = feat_p.shift(1)  # bar i's price features use bars before i

label = (c15["close"] > c15["open"]).astype(float)
X_all = pd.concat([feat_p, feat_m], axis=1)
ok = X_all.notna().all(axis=1) & label.notna()
data = X_all[ok]
y = label[ok].to_numpy().astype(int)
cols_p = list(feat_p.columns)
cols_m = list(feat_m.columns)
n = len(data)
split = int(n * 0.7)
base = y[split:].mean()
print(f"overlapping bars with all features: {n} | train {split} | test {n - split}")
print(f"always-majority test accuracy: {max(base, 1 - base):.1%}")


def run(label_name, cols):
    X = data[cols].to_numpy()
    for name, model in (("logistic", LogisticRegression(max_iter=2000)),
                        ("gradient boosting", HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05))):
        model.fit(X[:split], y[:split])
        p = model.predict_proba(X[split:])[:, 1]
        acc = ((p >= 0.5).astype(int) == y[split:]).mean()
        brier = ((p - y[split:]) ** 2).mean()
        print(f"  {label_name:<22} {name:<18} accuracy {acc:.1%} | Brier {brier:.3f}")


run("price only", cols_p)
run("price + binance", cols_p + cols_m)
run("binance only", cols_m)
