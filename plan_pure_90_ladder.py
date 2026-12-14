import sys, os
sys.path.insert(0, os.path.abspath("C:/Users/Vill3/Desktop/kalshi-ai-trader"))
import sqlite3
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from backend.engine.kalshi_market_cache import DB_PATH

kconn = sqlite3.connect(DB_PATH)
kconn.row_factory = sqlite3.Row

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
    if any(fi in tk_u for fi in ("NASDAQ", "INX", "SP500", "BTC", "ETH", "SOL", "USD", "GOLD", "FED", "CPI")):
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

# Sort all candidates by start_dt, then price descending
all_candidates.sort(key=lambda x: (x["start_dt"], -x["price"]))

# We want 17 consecutive zero-overlapping steps (Step 4 to Step 20) starting after Step 3 finishes (Nov 7 21:15 ET).
current_time = datetime(2026, 11, 7, 21, 30, tzinfo=ZoneInfo("America/New_York"))
print(f"Planning steps starting from {current_time}...")

steps_planned = {}
used_tickers = set()

# Load step 1, 2, 3 tickers to ensure no repeats
sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
c = sconn.cursor()
c.execute("SELECT legs_json FROM sports_ladder_steps WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number <= 3")
for row in c.fetchall():
    if row[0]:
        for l in json.loads(row[0]):
            used_tickers.add(l["ticker"])
sconn.close()

for step_no in range(4, 21):
    # Find candidates that start after current_time (with at least 5 min cushion)
    step_candidates = [c for c in all_candidates if c["ticker"] not in used_tickers and c["start_dt"] >= current_time]
    
    # We want a combination of legs whose product of prices is as close to 0.50 (+100 odds, 2.0x multiplier) as possible!
    # For legs between 0.88 and 0.94:
    # 0.90^7 = 0.478 (+109)
    # 0.91^7 = 0.516 (+93)
    # 0.89^6 = 0.496 (+101) -> 6 legs @ 0.89 is 0.4969 (essentially PERFECT +100!)
    # 0.90^6 = 0.531 (+88)
    # 0.91^8 = 0.470
    
    # Let's find a cluster of games starting around the earliest available time
    if not step_candidates:
        print(f"Step {step_no}: No candidates found after {current_time}!")
        break
        
    earliest_start = step_candidates[0]["start_dt"]
    # Allow games starting within a 1.5 - 2 hour window from earliest_start
    window_candidates = [c for c in step_candidates if c["start_dt"] <= earliest_start + timedelta(hours=2.5)]
    
    # Group by game_key so we don't pick multiple legs from the same game
    by_game = {}
    for c in window_candidates:
        gk = c["game_key"]
        if gk not in by_game:
            by_game[gk] = []
        by_game[gk].append(c)
        
    game_list = list(by_game.values())
    
    # Greedy or small search to pick 1 leg per game such that product of prices is closest to 0.500
    best_combo = None
    best_diff = 999.0
    
    import itertools
    # Try different sizes: 6 legs, 7 legs, 8 legs
    for k in [6, 7, 8, 5]:
        if len(game_list) < k:
            continue
        # Take up to 12 games to avoid combinatorial explosion
        sub_games = game_list[:12]
        for game_choice in itertools.combinations(sub_games, k):
            # For each game, pick the best candidate (e.g. highest price or around 0.90)
            combo = []
            prob = 1.0
            for g_cands in game_choice:
                # pick candidate closest to 0.905
                best_c = min(g_cands, key=lambda x: abs(x["price"] - 0.905))
                combo.append(best_c)
                prob *= best_c["price"]
                
            diff = abs(prob - 0.500)
            if diff < best_diff:
                best_diff = diff
                best_combo = (combo, prob)
                if diff < 0.005: # within half a percent of +100!
                    break
        if best_combo and best_diff < 0.01:
            break
            
    if not best_combo:
        print(f"Step {step_no}: Could not form combo with window starting {earliest_start} (had {len(game_list)} games). Widening window...")
        # Widen window
        window_candidates = [c for c in step_candidates if c["start_dt"] <= earliest_start + timedelta(hours=6.0)]
        by_game = {}
        for c in window_candidates:
            gk = c["game_key"]
            if gk not in by_game:
                by_game[gk] = []
            by_game[gk].append(c)
        game_list = list(by_game.values())
        for k in [6, 7, 5, 8]:
            if len(game_list) < k:
                continue
            sub_games = game_list[:14]
            for game_choice in itertools.combinations(sub_games, k):
                combo = [min(g_cands, key=lambda x: abs(x["price"] - 0.905)) for g_cands in game_choice]
                prob = 1.0
                for c in combo: prob *= c["price"]
                diff = abs(prob - 0.500)
                if diff < best_diff:
                    best_diff = diff
                    best_combo = (combo, prob)
                    if diff < 0.005: break
            if best_combo and best_diff < 0.01: break
            
    if not best_combo:
        print(f"Step {step_no}: Still could not form combo!")
        break
        
    combo, prob = best_combo
    max_end = max(c["end_dt"] for c in combo)
    # Next step starts after max_end + 15 min cushion
    current_time = max_end + timedelta(minutes=15)
    
    # Mark tickers as used
    for c in combo:
        used_tickers.add(c["ticker"])
        
    steps_planned[step_no] = {
        "combo": combo,
        "prob": prob,
        "implied_payout_mult": 1.0 / prob,
        "start": min(c["start_dt"] for c in combo),
        "end": max_end
    }
    
    print(f"Step {step_no:2d}: {len(combo)} legs | Combined: {prob:.4f} (Multiplier: {1.0/prob:.2f}x) | Start: {steps_planned[step_no]['start'].strftime('%a %m/%d %H:%M')} -> End: {max_end.strftime('%a %m/%d %H:%M')}")
    for idx, leg in enumerate(combo):
        print(f"   [{idx+1}] {leg['price']:.2f} ({leg['side']}) {leg['sport']} | {leg['matchup']}")

print(f"\nTotal steps planned: {len(steps_planned)}")
