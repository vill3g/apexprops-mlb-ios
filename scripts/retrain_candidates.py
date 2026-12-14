"""Retrain BTC and ETH ML models into a CANDIDATE folder and score them on held-out recent trades.

Does not touch the live model cache. Usage: python -I scripts/retrain_candidates.py <out_dir>
  - BTC uses backend/data/trades_history.json
  - ETH has no history file yet, so it is exported from users.db closed ETH trades (with features)
Each model is trained on the earliest 80% of trades and scored on the latest 20% it never saw.
"""
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import joblib  # noqa: E402
import numpy as np  # noqa: E402
from backend.btc.ml_engine import MLEngine  # noqa: E402

OUT = os.path.abspath(sys.argv[1])
DATA_OUT = os.path.join(OUT, "data")
CACHE_OUT = os.path.join(OUT, "model_cache")
os.makedirs(DATA_OUT, exist_ok=True)
os.makedirs(CACHE_OUT, exist_ok=True)

# Export ETH training history from the database (closed ETH trades, in time order).
con = sqlite3.connect(f"file:{os.path.join(ROOT, 'backend', 'data', 'users.db')}?mode=ro", uri=True)
eth = []
for (raw,) in con.execute("SELECT raw_json FROM trades WHERE ticker LIKE 'KXETH15M%' AND status IN ('CLOSED','SETTLED') ORDER BY rowid"):
    try:
        t = json.loads(raw)
    except (TypeError, ValueError):
        continue
    snap = t.get("market_snapshot")
    if isinstance(snap, str):
        try:
            snap = json.loads(snap)
        except (TypeError, ValueError):
            continue
    if not isinstance(snap, dict):
        continue
    raw = snap.get("raw_features")
    if isinstance(raw, str):
        try:
            snap["raw_features"] = json.loads(raw)
        except (TypeError, ValueError):
            continue
    t["market_snapshot"] = snap
    eth.append(t)
btc_src = os.path.join(ROOT, "backend", "data", "trades_history.json")
with open(btc_src, encoding="utf-8") as f:
    btc = json.load(f)

# Label every trade with the market's real outcome (YES = closed at or above strike), from market_results.json.
with open(os.path.join(ROOT, "backend", "data", "market_results.json"), encoding="utf-8") as f:
    market_results = json.load(f)
for t in eth + btc:
    outcome = market_results.get(str(t.get("ticker") or "").upper())
    if outcome in ("YES", "NO"):
        t["official_result"] = outcome
eth = [t for t in eth if t.get("official_result") in ("YES", "NO")]
btc = [t for t in btc if t.get("official_result") in ("YES", "NO")]

with open(os.path.join(DATA_OUT, "trades_history_ETH.json"), "w", encoding="utf-8") as f:
    json.dump(eth, f)
with open(os.path.join(DATA_OUT, "trades_history.json"), "w", encoding="utf-8") as f:
    json.dump(btc, f)
print(f"exported: BTC {len(btc)} trades, ETH {len(eth)} trades")

for asset in ("BTC", "ETH"):
    eng = MLEngine(data_dir=DATA_OUT, trading_style="SNIPER", asset=asset)
    eng.cache_dir = CACHE_OUT
    X, y, w = eng._extract_features_and_labels()
    if X is None or len(X) < 50:
        print(f"{asset}: not enough labelled trades ({0 if X is None else len(X)})")
        continue
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=int)
    w = np.asarray(w, dtype=float)
    n = len(X)
    split = int(n * 0.8)
    base_rate = y[split:].mean()
    majority_acc = max(base_rate, 1 - base_rate)

    model = eng.model.__class__()
    model.fit(X[:split], y[:split], sample_weight=w[:split])
    if not model.is_trained:
        print(f"{asset}: training failed on the first 80%")
        continue
    p = model.predict_proba(X[split:])
    p = np.asarray(p)
    p1 = p[:, 1] if p.ndim == 2 else p
    acc = float(((p1 >= 0.5).astype(int) == y[split:]).mean())
    brier = float(((p1 - y[split:]) ** 2).mean())
    print(f"{asset}: {n} trades | holdout {n - split} trades | model accuracy {acc:.1%} | "
          f"always-majority {majority_acc:.1%} | Brier {brier:.3f}")

    # Candidate on all data, saved to the candidate folder only.
    final = eng.model.__class__()
    final.fit(X, y, sample_weight=w)
    final.is_normalized = True
    path = os.path.join(CACHE_OUT, f"{asset}_SNIPER_all_model.pkl")
    joblib.dump(final, path)
    print(f"  candidate saved: {path}")
