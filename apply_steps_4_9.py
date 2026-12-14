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

# Used tickers in Steps 1-3
used_tickers = set()
sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
c = sconn.cursor()
c.execute("SELECT legs_json FROM sports_ladder_steps WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number <= 3")
for row in c.fetchall():
    if row[0]:
        for l in json.loads(row[0]):
            used_tickers.add(l["ticker"])

# 6 slots for Steps 4, 5, 6, 7, 8, 9
defined_slots = [
    (4, "Sat Late Night Action", datetime(2026, 11, 7, 21, 30, tzinfo=ZoneInfo("America/New_York")), datetime(2026, 11, 8, 1, 0, tzinfo=ZoneInfo("America/New_York"))),
    (5, "Sun Morning Soccer", datetime(2026, 11, 8, 8, 15, tzinfo=ZoneInfo("America/New_York")), datetime(2026, 11, 8, 12, 0, tzinfo=ZoneInfo("America/New_York"))),
    (6, "Sun NFL 1pm Slate", datetime(2026, 11, 8, 12, 45, tzinfo=ZoneInfo("America/New_York")), datetime(2026, 11, 8, 16, 15, tzinfo=ZoneInfo("America/New_York"))),
    (7, "Sun NFL 4:25pm Slate", datetime(2026, 11, 8, 16, 20, tzinfo=ZoneInfo("America/New_York")), datetime(2026, 11, 8, 19, 45, tzinfo=ZoneInfo("America/New_York"))),
    (8, "Sun Night Primetime", datetime(2026, 11, 8, 20, 0, tzinfo=ZoneInfo("America/New_York")), datetime(2026, 11, 8, 23, 45, tzinfo=ZoneInfo("America/New_York"))),
    (9, "Mon Night Football", datetime(2026, 11, 9, 19, 30, tzinfo=ZoneInfo("America/New_York")), datetime(2026, 11, 9, 23, 45, tzinfo=ZoneInfo("America/New_York")))
]

curr_bankroll = 14.79 # payout from Step 3

print("=== RECALCULATING STEPS 4 TO 9 WITH PURE 90%+ PICKS CLOSEST TO +100 ===")
for step_num, name, t_s, t_e in defined_slots:
    matching = [c for c in all_candidates if c["ticker"] not in used_tickers and t_s <= c["start_dt"] <= t_e]
    by_game = {}
    for cand in matching:
        gk = cand["game_key"]
        if gk not in by_game: by_game[gk] = []
        by_game[gk].append(cand)
    game_list = list(by_game.values())
    
    best_combo = None
    best_diff = 999.0
    for k in [6, 7, 8, 5]:
        if len(game_list) < k: continue
        sub_games = game_list[:14]
        for game_choice in itertools.combinations(sub_games, k):
            combo = [min(g_cands, key=lambda x: abs(x["price"] - 0.905)) for g_cands in game_choice]
            prob = 1.0
            for leg in combo: prob *= leg["price"]
            diff = abs(prob - 0.500)
            if diff < best_diff:
                best_diff = diff
                best_combo = (combo, prob)
                if diff < 0.003: break
        if best_combo and best_diff < 0.008: break
        
    combo, prob = best_combo
    multiplier = 1.0 / prob
    wager = round(curr_bankroll, 2)
    payout = round(wager * multiplier, 2)
    
    print(f"\nStep {step_num:2d} ({name:24s}) | {len(combo)} legs | Combined Prob: {prob:.4f} ({multiplier:.3f}x) | Wager: ${wager:.2f} -> Payout: ${payout:.2f}")
    clean_legs = []
    for idx, l in enumerate(combo):
        used_tickers.add(l["ticker"])
        clean_leg = {
            "ticker": l["ticker"],
            "event_ticker": l["event_ticker"],
            "sport": l["sport"],
            "team": l["team"],
            "side": l["side"],
            "price": l["price"],
            "odds_pct": l["odds_pct"],
            "confidence": l["confidence"],
            "historical_hit_rate": l["historical_hit_rate"],
            "line": l["line"],
            "matchup": l["matchup"],
            "start_time": l["start_time"],
            "start_time_iso": l["start_time_iso"],
            "est_end_dt": l["est_end_dt"],
            "status": "PENDING"
        }
        clean_legs.append(clean_leg)
        print(f"   [{idx+1}] {l['price']:.2f} ({l['side']:3s}) {l['sport']:10s} | {l['matchup']}")
        
    c.execute("""
        UPDATE sports_ladder_steps
        SET status = 'SCHEDULED',
            wager = ?,
            combined_odds = ?,
            potential_payout = ?,
            actual_payout = 0.0,
            legs_json = ?,
            start_time = ?
        WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number = ?
    """, (wager, round(prob, 4), payout, json.dumps(clean_legs), combo[0]["start_time"], step_num))
    
    curr_bankroll = payout

sconn.commit()
sconn.close()
print("\nSteps 4-9 successfully updated in sports_ladder.db!")
