import sys, os
sys.path.insert(0, os.path.abspath("C:/Users/Vill3/Desktop/kalshi-ai-trader"))
import sqlite3
import json
import itertools
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from backend.engine.kalshi_market_cache import DB_PATH

kconn = sqlite3.connect(DB_PATH)
kconn.row_factory = sqlite3.Row

# Look for active/open sports markets with price 0.88 to 0.94
km_rows = kconn.execute("""
    SELECT ticker, event_ticker, series_ticker, title, yes_sub_title, no_sub_title, yes_bid, yes_ask, no_bid, no_ask, close_time, expected_expiration_time
    FROM kalshi_markets
    WHERE status IN ('active', 'open')
      AND (
          (yes_ask >= 0.88 AND yes_ask <= 0.94) OR
          (no_ask >= 0.88 AND no_ask <= 0.94)
      )
""").fetchall()

all_candidates = []
seen_tickers = set()

for r in km_rows:
    tk = r["ticker"]
    if tk in seen_tickers:
        continue
    seen_tickers.add(tk)
    tk_u = tk.upper()
    if any(q in tk_u for q in ("1H", "1P", "2P", "3P", "1Q", "2Q", "3Q", "4Q")):
        continue
    if any(fi in tk_u for fi in ("NASDAQ", "INX", "SP500", "BTC", "ETH", "SOL", "USD", "GOLD", "FED", "CPI", "WINS")):
        continue
        
    side = "YES" if (0.88 <= (r["yes_ask"] or 0) <= 0.94) else "NO"
    price = float(r["yes_ask"] if side == "YES" else r["no_ask"])
    sub = r["yes_sub_title"] if side == "YES" else (r["no_sub_title"] or f"NO {r['title']}")
    
    exp_str = r["expected_expiration_time"] or r["close_time"]
    try:
        exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    except Exception:
        continue
        
    is_ufc = "UFC" in tk_u
    dur_hrs = 2.0 if is_ufc else (3.0 if any(fb in tk_u for fb in ("NFL", "NCAAF")) else (2.5 if any(b in tk_u for b in ("NBA", "NHL", "MLB")) else 2.0))
    ct_dt = exp_dt - timedelta(hours=dur_hrs)
    
    # Exclude games that have already ended or started in the past (before Nov 7 21:15 ET)
    if ct_dt < datetime(2026, 11, 7, 21, 15, tzinfo=ZoneInfo("America/New_York")):
        continue
        
    sport = str(r["series_ticker"] or "SPORTS").replace("KX", "").replace("TOTAL", "").replace("SPREAD", "").replace("GAME", "")
    
    cand = {
        "ticker": tk,
        "event_ticker": r["event_ticker"] or tk,
        "sport": sport or "SPORTS",
        "team": sub or r["title"],
        "side": side,
        "price": round(price, 2),
        "odds_pct": int(round(price * 100)),
        "confidence": round(price * 100.0, 1),
        "historical_hit_rate": 90.0,
        "line": sub,
        "matchup": r["title"] or tk,
        "start_time": ct_dt.isoformat(),
        "start_time_iso": ct_dt.isoformat(),
        "start_dt": ct_dt,
        "est_end_dt": exp_dt.isoformat(),
        "end_dt": exp_dt,
        "status": "PENDING",
        "game_key": r["event_ticker"] or tk
    }
    all_candidates.append(cand)

kconn.close()
all_candidates.sort(key=lambda x: (x["start_dt"], -x["price"]))
print(f"Candidates available from tonight onwards: {len(all_candidates)}")

# Used tickers in Steps 1-3
used_tickers = set()
sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
c = sconn.cursor()
c.execute("SELECT legs_json FROM sports_ladder_steps WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number <= 3")
for row in c.fetchall():
    if row[0]:
        for l in json.loads(row[0]):
            used_tickers.add(l["ticker"])
sconn.close()

# Let's explore how many non-overlapping windows exist
t_ptr = datetime(2026, 11, 7, 21, 30, tzinfo=ZoneInfo("America/New_York"))
windows = []
while t_ptr < datetime(2026, 11, 25, 0, 0, tzinfo=ZoneInfo("America/New_York")):
    avail = [c for c in all_candidates if c["ticker"] not in used_tickers and c["start_dt"] >= t_ptr]
    if not avail:
        break
    earliest = avail[0]["start_dt"]
    # Group by game within a 3.5 hour window
    win_cands = [c for c in avail if c["start_dt"] <= earliest + timedelta(hours=3.5)]
    by_game = {}
    for c in win_cands:
        gk = c["game_key"]
        if gk not in by_game: by_game[gk] = []
        by_game[gk].append(c)
        
    game_list = list(by_game.values())
    if len(game_list) >= 5:
        windows.append((earliest, game_list))
        # advance t_ptr past the end of these games
        max_end = max(c["end_dt"] for c in win_cands)
        t_ptr = max_end + timedelta(minutes=15)
    else:
        # advance t_ptr slightly
        t_ptr = earliest + timedelta(hours=2)

print(f"Found {len(windows)} candidate zero-overlap time windows with at least 5 games.")
for i, (st, glist) in enumerate(windows):
    print(f"  Window {i+1}: Start {st.strftime('%a %m/%d %H:%M')} | {len(glist)} games")
