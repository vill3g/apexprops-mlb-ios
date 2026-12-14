import sys, os, sqlite3, json, itertools, time, uuid
sys.path.insert(0, os.path.abspath("C:/Users/Vill3/Desktop/kalshi-ai-trader"))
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

tonight_1030_cands = []
seen_tk = set()
for r in km_rows:
    tk = r["ticker"]
    if tk in seen_tk: continue
    seen_tk.add(tk)
    tk_u = tk.upper()
    if any(q in tk_u for q in ("1H", "1P", "2P", "3P", "1Q", "2Q", "3Q", "4Q")): continue
    if any(fi in tk_u for fi in ("NASDAQ", "INX", "SP500", "BTC", "ETH", "SOL", "USD", "GOLD", "FED", "CPI", "WINS")): continue
    
    side = "YES" if (0.88 <= (r["yes_ask"] or 0) <= 0.94) else "NO"
    price = float(r["yes_ask"] if side == "YES" else r["no_ask"])
    sub = r["yes_sub_title"] if side == "YES" else (r["no_sub_title"] or f"NO {r['title']}")
    
    exp_str = r["expected_expiration_time"] or r["close_time"]
    try:
        exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    except: continue
    
    is_ufc = "UFC" in tk_u
    dur_hrs = 2.0 if is_ufc else (3.0 if any(fb in tk_u for fb in ("NFL", "NCAAF")) else (2.5 if any(b in tk_u for b in ("NBA", "NHL", "MLB")) else 2.0))
    ct_dt = exp_dt - timedelta(hours=dur_hrs)
    
    if datetime(2026, 11, 7, 22, 30, tzinfo=ZoneInfo("America/New_York")) <= ct_dt <= datetime(2026, 11, 8, 1, 0, tzinfo=ZoneInfo("America/New_York")):
        sport = str(r["series_ticker"] or "SPORTS").replace("KX", "").replace("TOTAL", "").replace("SPREAD", "").replace("GAME", "")
        tonight_1030_cands.append({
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
        })

kconn.close()

# Sort tonight_1030_cands preferring game totals / spreads first, starting at 10:30 PM ET
def score_cand(c):
    is_game_line = 0 if any(x in c["ticker"] for x in ("TOTAL", "SPREAD", "GAME", "TEAM")) else 1
    return (is_game_line, c["start_dt"], abs(c["price"] - 0.905))

tonight_1030_cands.sort(key=score_cand)

by_game = {}
for c in tonight_1030_cands:
    gk = c["game_key"]
    if gk not in by_game: by_game[gk] = []
    by_game[gk].append(c)

game_list = list(by_game.values())
best_combo = None
best_diff = 999.0
for k in [7, 6]:
    sub_games = game_list[:15]
    for game_choice in itertools.combinations(sub_games, k):
        combo = [min(g_cands, key=lambda x: abs(x["price"] - 0.905)) for g_cands in game_choice]
        prob = 1.0
        for leg in combo: prob *= leg["price"]
        diff = abs(prob - 0.500)
        if diff < best_diff:
            best_diff = diff
            best_combo = (combo, prob)
            if diff < 0.002: break
    if best_combo and best_diff < 0.005: break

combo_1030, prob_1030 = best_combo
clean_1030_legs = []
print(f"=== SELECTED 10:30 PM ET LEGS ({len(combo_1030)} legs, Combined Odds: {prob_1030:.4f}, Multiplier: {1.0/prob_1030:.3f}x) ===")
for idx, l in enumerate(combo_1030):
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
    clean_1030_legs.append(clean_leg)
    print(f"  [{idx+1}] {l['price']:.2f} ({l['side']:3s}) {l['sport']:10s} | {l['start_time']} | {l['matchup']}")

sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
sc = sconn.cursor()

# 1. Update Vill3.G's Step 4 with these pure 10:30 PM ET legs
sc.execute("SELECT wager FROM sports_ladder_steps WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number = 4")
v_wager = float(sc.fetchone()[0] or 14.79)
v_payout = round(v_wager * (1.0 / prob_1030), 2)
sc.execute("""
    UPDATE sports_ladder_steps
    SET combined_odds = ?, potential_payout = ?, legs_json = ?, start_time = ?
    WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number = 4
""", (round(prob_1030, 4), v_payout, json.dumps(clean_1030_legs), clean_1030_legs[0]["start_time"]))

# Now fetch Vill3.G's Steps 4 through 20 as the master template
sc.execute("SELECT step_number, combined_odds, legs_json, start_time FROM sports_ladder_steps WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number >= 4 ORDER BY step_number ASC")
master_steps = sc.fetchall() # 17 steps (4..20)

# Add 3 extra steps for steps 18, 19, 20 of other users (since Vill3's 4..20 maps to their 1..17)
while len(master_steps) < 20:
    last_s = master_steps[-1]
    master_steps.append((len(master_steps)+4, 0.5000, last_s[2], last_s[3]))

# 2. Apply to all other users (2, 4, 5, 205, 222, 293)
other_user_ids = [2, 4, 5, 205, 222, 293]
now_str = datetime.now(ZoneInfo("America/New_York")).isoformat()

for uid in other_user_ids:
    sc.execute("SELECT challenge_id, starting_stake FROM sports_ladder_challenge WHERE user_id = ? AND ladder_type = 'ROLLOVER_90' AND status = 'ACTIVE' ORDER BY created_at DESC LIMIT 1", (uid,))
    row = sc.fetchone()
    if row:
        cid, stake = row[0], float(row[1] or 5.0)
    else:
        cid = f"lad_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        stake = 5.0
        sc.execute("""
            INSERT INTO sports_ladder_challenge (challenge_id, user_id, status, current_step, starting_stake, current_bankroll, target_payout, auto_rollover, created_at, updated_at, ladder_type, is_enabled)
            VALUES (?, ?, 'ACTIVE', 1, ?, ?, ?, 1, ?, ?, 'ROLLOVER_90', 1)
        """, (cid, uid, stake, stake, round(stake * (2**20), 2), now_str, now_str))
        
    # Clear old steps for this challenge and insert Steps 1 to 20 matching Vill3.G's trajectory starting at 10:30 PM ET Step 1!
    sc.execute("DELETE FROM sports_ladder_steps WHERE challenge_id = ?", (cid,))
    
    curr_b = stake
    for idx in range(20):
        step_num = idx + 1
        m_step = master_steps[idx]
        c_odds = float(m_step[1] or 0.5000)
        mult = (1.0 / c_odds) if c_odds > 0 else 2.0
        wager = round(curr_b, 2)
        payout = round(wager * mult, 2)
        legs_str = m_step[2]
        st_time = m_step[3]
        st_status = "PENDING" if step_num == 1 else "SCHEDULED"
        
        step_id = f"{cid}_step_{step_num}"
        sc.execute("""
            INSERT INTO sports_ladder_steps (step_id, challenge_id, step_number, status, wager, combined_odds, potential_payout, actual_payout, legs_json, start_time, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?)
        """, (step_id, cid, step_num, st_status, wager, c_odds, payout, legs_str, st_time, now_str))
        curr_b = payout
        
    sc.execute("UPDATE sports_ladder_challenge SET current_step = 1, current_bankroll = ?, target_payout = ?, updated_at = ? WHERE challenge_id = ?", (stake, curr_b, now_str, cid))
    print(f"Synced User {uid} (Challenge {cid}): Step 1 = 10:30 PM ET legs (${stake:.2f} -> ${round(stake*(1.0/prob_1030), 2):.2f}), Step 20 Target = ${curr_b:,.2f}")

sconn.commit()
sconn.close()
print("\nALL USERS SYNCED WITH 10:30 PM ET STEP 1 AND VILL3.G'S SCHEDULE!")
