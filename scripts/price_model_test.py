"""Feasibility test: can price-only features on historical BTC 15m candles predict the next bar's direction?

Walk-forward style: train on the earliest 70% of bars, score on the latest 30% the model never saw.
Features use only bars that closed before the one being predicted (no look-ahead).
Label: next bar closes above its open (UP = 1).
"""
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

PATH = sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\coinbase_btc15m_history.csv"
df = pd.read_csv(PATH).sort_values("time").drop_duplicates("time").reset_index(drop=True)
c, o, h, l, v = df["close"], df["open"], df["high"], df["low"], df["volume"]
ts = pd.to_datetime(df["time"], unit="s", utc=True).dt.tz_convert("America/New_York")

feat = pd.DataFrame(index=df.index)
for n in (1, 2, 4, 8, 16):
    feat[f"ret_{n}"] = c.pct_change(n)
delta = c.diff()
gain = delta.clip(lower=0).rolling(14).mean()
loss = (-delta.clip(upper=0)).rolling(14).mean()
feat["rsi14"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
ema9, ema21 = c.ewm(span=9).mean(), c.ewm(span=21).mean()
feat["ema_gap"] = (ema9 - ema21) / c
mid, sd = c.rolling(20).mean(), c.rolling(20).std()
feat["bb_pct"] = (c - (mid - 2 * sd)) / (4 * sd)
tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
feat["atr_pct"] = tr.rolling(14).mean() / c
feat["vol_ratio"] = v / v.rolling(20).mean()
rng = (h - l).replace(0, np.nan)
feat["body_frac"] = (c - o) / rng
feat["upper_wick"] = (h - pd.concat([c, o], axis=1).max(axis=1)) / rng
feat["hour"] = ts.dt.hour
feat["weekend"] = (ts.dt.dayofweek >= 5).astype(int)
feat = feat.shift(1)  # features for bar i use only bars before i

label = (df["close"].shift(-1) > df["open"].shift(-1)).astype(float)
ok = feat.notna().all(axis=1) & label.notna()
X = feat[ok].to_numpy()
y = label[ok].to_numpy().astype(int)
n = len(X)
split = int(n * 0.7)
base = y[split:].mean()
print(f"bars: {len(df)} | usable: {n} | train {split} | test {n - split}")
print(f"always-majority accuracy on test: {max(base, 1 - base):.1%} (UP share {base:.1%})")

for name, model in (("logistic", LogisticRegression(max_iter=1000)),
                    ("gradient boosting", HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05))):
    model.fit(X[:split], y[:split])
    p = model.predict_proba(X[split:])[:, 1]
    acc = ((p >= 0.5).astype(int) == y[split:]).mean()
    brier = ((p - y[split:]) ** 2).mean()
    print(f"{name:<18} test accuracy {acc:.1%} | Brier {brier:.3f}")
