"""Read-only: how many Head Trader decisions (paid calls) per day, by asset, since the repeat-call fix.

Usage: python -I scripts/gemini_rate.py <since: YYYY-MM-DD HH:MM local>
Each decision is one call per market per asset (the decision cache prevents repeats).
"""
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
since = time.mktime(datetime.strptime(sys.argv[1], "%Y-%m-%d %H:%M").timetuple())
calls = [c for c in json.load(open(os.path.join(ROOT, "backend", "data", "gemini_calls.json"), encoding="utf-8"))
         if isinstance(c, dict) and float(c.get("ts", 0)) >= since]
hours = max((time.time() - since) / 3600.0, 1e-9)
by_asset = Counter(str(c.get("asset")) for c in calls)
by_pass = Counter("PASS" if str(c.get("direction")).upper() == "PASS" else "YES/NO" for c in calls)
print(f"decisions since {sys.argv[1]}: {len(calls)} over {hours:.2f}h -> {len(calls) / hours:.1f}/hour")
for a, n in by_asset.most_common():
    print(f"  {a:<6} {n:>4}  ({n / hours:.1f}/hour)")
print(f"  outcomes: {dict(by_pass)}")
print(f"projected per day: {len(calls) / hours * 24:.0f} decisions")
