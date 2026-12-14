import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

import sqlite3
from backend.engine.kalshi_market_cache import DB_PATH

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
rows = conn.execute("""
    SELECT ticker, series_ticker, title, yes_sub_title, yes_ask, no_ask
    FROM kalshi_markets
    WHERE status IN ('active', 'open')
      AND ((yes_ask >= 0.88 AND yes_ask <= 0.94) OR (no_ask >= 0.88 AND no_ask <= 0.94))
""").fetchall()

by_sport = {}
for r in rows:
    st = r["series_ticker"] or "OTHER"
    by_sport[st] = by_sport.get(st, 0) + 1

print("Candidates by series_ticker:")
for k, v in sorted(by_sport.items(), key=lambda x: -x[1])[:30]:
    print(f"  {k}: {v}")

print("\nSample YES 90%+ candidates:")
yes_rows = [r for r in rows if r["yes_ask"] and 0.88 <= r["yes_ask"] <= 0.94][:10]
for r in yes_rows:
    print(f"  [{r['series_ticker']}] {r['ticker']} YES@{r['yes_ask']} | {r['title']} | {r['yes_sub_title']}")
