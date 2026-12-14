import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

import sqlite3
from backend.sports_engine.ladder_picker import is_trivial_or_low_quality_prop, is_series_banned
from backend.engine.kalshi_market_cache import DB_PATH

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
rows = conn.execute("""
    SELECT ticker, event_ticker, series_ticker, title, yes_sub_title, yes_ask, no_ask, close_time
    FROM kalshi_markets
    WHERE status IN ('active', 'open')
      AND (
          (series_ticker LIKE '%TOTAL%' OR series_ticker LIKE '%GAME%' OR series_ticker LIKE '%MATCH%' OR series_ticker LIKE '%SPREAD%')
          OR (series_ticker IN ('KXNBAPTS', 'KXNBAREB', 'KXNBAAST', 'KXNFLTD', 'KXNFLRSHYDS', 'KXNFLRECYDS'))
      )
      AND ((yes_ask >= 0.88 AND yes_ask <= 0.94) OR (no_ask >= 0.88 AND no_ask <= 0.94))
""").fetchall()

print(f"Total matching markets: {len(rows)}")

market_types = {
    "Total_Under_Astronomical": [],
    "Spread_No_Blowout": [],
    "Soccer_Total_Under_4_5_or_Over_0_5": [],
    "Period_Props (3P, 1P, 1H)": [],
    "Player_Props": [],
    "Other": []
}

for r in rows:
    tk = r["ticker"]
    st = r["series_ticker"] or ""
    title = (r["title"] or "").upper()
    side = "YES" if (r["yes_ask"] and 0.88 <= r["yes_ask"] <= 0.94) else "NO"
    price = r["yes_ask"] if side == "YES" else r["no_ask"]
    
    if "1H" in tk or "1P" in tk or "3P" in tk or "PERIOD" in title or "HALF" in title:
        market_types["Period_Props (3P, 1P, 1H)"].append((tk, side, price, title))
    elif any(p in st for p in ("PTS", "REB", "AST", "TD", "YDS", "STL", "BLK")):
        market_types["Player_Props"].append((tk, side, price, title))
    elif "TOTAL" in st:
        if side == "NO":
            market_types["Total_Under_Astronomical"].append((tk, side, price, title, r["yes_sub_title"]))
        else:
            market_types["Soccer_Total_Under_4_5_or_Over_0_5"].append((tk, side, price, title, r["yes_sub_title"]))
    elif "SPREAD" in st:
        market_types["Spread_No_Blowout"].append((tk, side, price, title, r["yes_sub_title"]))
    else:
        market_types["Other"].append((tk, side, price, title))

for cat, items in market_types.items():
    print(f"\n--- {cat} (Count: {len(items)}) ---")
    for it in items[:6]:
        print(f"  {it[0]} | {it[1]} @ {it[2]} | {it[3]}")
