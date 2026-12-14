import sys
import re

path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\sports_engine\ladder_picker.py"
with open(path, "r", encoding="utf-8") as f:
    content = f.read()

# Replace SQL in extract_rollover_90_candidates:
old_sql_block = """        conn = sqlite3.connect(DB_PATH, timeout=10.0)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(\"\"\"
            SELECT ticker, event_ticker, series_ticker, title, yes_sub_title, no_sub_title, yes_bid, yes_ask, no_bid, no_ask, close_time, expected_expiration_time
            FROM kalshi_markets
            WHERE status IN ('active', 'open')
              AND close_time >= ?
              AND (series_ticker LIKE '%TOTAL%' OR series_ticker LIKE '%GAME%' OR series_ticker LIKE '%MATCH%' OR series_ticker LIKE '%SPREAD%')
              AND ((yes_ask >= 0.86 AND yes_ask <= 0.94 AND (yes_ask - yes_bid) <= 0.05)
                   OR (no_ask >= 0.86 AND no_ask <= 0.94 AND (no_ask - no_bid) <= 0.05))
            ORDER BY close_time ASC
        \"\"\", (now_iso,)).fetchall()
        conn.close()"""

new_sql_block = """        conn = sqlite3.connect(DB_PATH, timeout=10.0)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(\"\"\"
            SELECT ticker, event_ticker, series_ticker, title, yes_sub_title, no_sub_title, yes_bid, yes_ask, no_bid, no_ask, close_time, expected_expiration_time
            FROM kalshi_markets
            WHERE status IN ('active', 'open')
              AND close_time >= ?
              AND (series_ticker LIKE '%TOTAL%' OR series_ticker LIKE '%GAME%' OR series_ticker LIKE '%MATCH%' OR series_ticker LIKE '%SPREAD%')
              AND series_ticker NOT LIKE '%1H%'
              AND series_ticker NOT LIKE '%1P%'
              AND series_ticker NOT LIKE '%2P%'
              AND series_ticker NOT LIKE '%3P%'
              AND ((yes_ask >= 0.89 AND yes_ask <= 0.94 AND (yes_ask - yes_bid) <= 0.05)
                   OR (no_ask >= 0.89 AND no_ask <= 0.94 AND (no_ask - no_bid) <= 0.05))
            ORDER BY close_time ASC
        \"\"\", (now_iso,)).fetchall()
        conn.close()"""

if old_sql_block not in content:
    print("Error: old_sql_block not found!")
    sys.exit(1)

content = content.replace(old_sql_block, new_sql_block)

# Also update side determination to 0.89 <= ask <= 0.94:
old_side = 'side = "YES" if (0.86 <= (r["yes_ask"] or 0) <= 0.94 and (r["yes_ask"] - (r["yes_bid"] or 0)) <= 0.05) else "NO"'
new_side = 'side = "YES" if (0.89 <= (r["yes_ask"] or 0) <= 0.94 and (r["yes_ask"] - (r["yes_bid"] or 0)) <= 0.05) else "NO"'

if old_side not in content:
    print("Error: old_side not found!")
    sys.exit(1)

content = content.replace(old_side, new_side)

# Add explicit period prop reject in candidate loop:
old_cand_filter = """            if is_series_banned(cand["ticker"], cand["event_ticker"], cand["matchup"]):
                continue
            if is_trivial_or_low_quality_prop(cand):
                continue"""

new_cand_filter = """            # Explicitly reject single-period and quarter props for ladder safety
            tk_upper = cand["ticker"].upper()
            title_upper = cand["matchup"].upper()
            if any(p in tk_upper for p in ("1H", "1P", "2P", "3P", "1Q", "2Q", "3Q", "4Q")) or \
               any(p in title_upper for p in ("1ST PERIOD", "2ND PERIOD", "3RD PERIOD", "1ST HALF", "2ND HALF", "QUARTER")):
                continue

            if is_series_banned(cand["ticker"], cand["event_ticker"], cand["matchup"]):
                continue
            if is_trivial_or_low_quality_prop(cand):
                continue"""

if old_cand_filter not in content:
    print("Error: old_cand_filter not found!")
    sys.exit(1)

content = content.replace(old_cand_filter, new_cand_filter)

# Update find_earliest_rollover_90_parlay candidate pool sorting:
old_pool = """        valid = [c for c in candidates if c["start_dt"] >= floor_time]
        if len(valid) < 5:
            return None

        pool = valid[:24]"""

new_pool = """        valid = [c for c in candidates if c["start_dt"] >= floor_time]
        if len(valid) < 5:
            return None

        # Prioritize true high-certainty locks (92c-94c) within the immediate slate window
        # Sort primarily by starting window (within 6h buckets) and descending by price certainty
        valid.sort(key=lambda c: (
            int(c["start_dt"].timestamp() // (6 * 3600)),
            -float(c["price"]),
            c["start_dt"]
        ))
        pool = valid[:24]"""

if old_pool not in content:
    print("Error: old_pool not found!")
    sys.exit(1)

content = content.replace(old_pool, new_pool)

with open(path, "w", encoding="utf-8") as f:
    f.write(content)

print("Successfully applied ladder picker optimizations!")
