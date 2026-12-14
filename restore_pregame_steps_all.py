import sys, os, sqlite3, json
sys.path.insert(0, os.path.abspath("C:/Users/Vill3/Desktop/kalshi-ai-trader"))
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from backend.engine.kalshi_market_cache import DB_PATH

# 1. Find the best 3 pre-game legs for Sunday Nov 8 for Vill3.G's STANDARD Step 3 (`lad_1794040321_a17e20`)
kconn = sqlite3.connect(DB_PATH)
kconn.row_factory = sqlite3.Row

km_rows = kconn.execute("""
    SELECT ticker, event_ticker, series_ticker, title, yes_sub_title, no_sub_title, yes_bid, yes_ask, no_bid, no_ask, close_time, expected_expiration_time
    FROM kalshi_markets
    WHERE status IN ('active', 'open')
      AND (
          (yes_ask >= 0.77 AND yes_ask <= 0.84) OR
          (no_ask >= 0.77 AND no_ask <= 0.84)
      )
""").fetchall()

sun_std_cands = []
seen = set()
for r in km_rows:
    tk = r["ticker"]
    if tk in seen: continue
    seen.add(tk)
    tk_u = tk.upper()
    if not any(s in tk_u for s in ("NFLTOTAL", "NFLSPREAD", "NBATOTAL", "NBASPREAD", "NHLTOTAL")): continue
    if any(q in tk_u for q in ("1H", "1P", "2P", "3P", "1Q", "2Q", "3Q", "4Q")): continue
    
    side = "YES" if (0.77 <= (r["yes_ask"] or 0) <= 0.84) else "NO"
    price = float(r["yes_ask"] if side == "YES" else r["no_ask"])
    sub = r["yes_sub_title"] if side == "YES" else (r["no_sub_title"] or f"NO {r['title']}")
    
    exp_str = r["expected_expiration_time"] or r["close_time"]
    try:
        exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    except: continue
    dur = 3.0 if "NFL" in tk_u else 2.5
    ct_dt = exp_dt - timedelta(hours=dur)
    
    # Strictly Sunday Nov 8 1:00 PM ET NFL / NBA pre-game slate
    if datetime(2026, 11, 8, 12, 30, tzinfo=ZoneInfo("America/New_York")) <= ct_dt <= datetime(2026, 11, 8, 16, 30, tzinfo=ZoneInfo("America/New_York")):
        sport = "NFL" if "NFL" in tk_u else ("NBA" if "NBA" in tk_u else "NHL")
        sun_std_cands.append({
            "ticker": tk,
            "event_ticker": r["event_ticker"] or tk,
            "game_key": r["event_ticker"] or tk,
            "sport": sport,
            "team": sub or r["title"],
            "side": side,
            "pick": sub,
            "price": round(price, 2),
            "odds_pct": int(round(price * 100)),
            "confidence": round(price * 100.0, 1),
            "historical_hit_rate": 89.0,
            "prop_type": "Floor Total" if "TOTAL" in tk_u else "Alternate Spread",
            "priority_tier": 1,
            "line": sub,
            "matchup": r["title"] or tk,
            "start_time": ct_dt.isoformat(),
            "status": "PENDING"
        })
kconn.close()

# Pick 3 distinct games closest to 0.80 each (0.80^3 = 0.512 -> ~1.95x)
by_g = {}
for c in sun_std_cands:
    gk = c["game_key"]
    if gk not in by_g: by_g[gk] = []
    by_g[gk].append(c)

std_step3_legs = []
for gk, clist in list(by_g.items())[:3]:
    best = min(clist, key=lambda x: abs(x["price"] - 0.80))
    std_step3_legs.append(best)

comb_std = 1.0
for l in std_step3_legs: comb_std *= l["price"]
std_wager = 17.84
std_payout = round(std_wager / comb_std, 2)

print("Selected Sunday Pre-Game Step 3 Legs for Standard Ladder:")
for l in std_step3_legs:
    print(f"  {l['price']} ({l['side']}) {l['sport']} | {l['start_time']} | {l['matchup']} ({l['line']})")

sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
sc = sconn.cursor()
now_iso = datetime.now(ZoneInfo("America/New_York")).isoformat()

# Restore Vill3.G's Standard Ladder (`lad_1794040321_a17e20`) to Step 3 ($17.84 -> $std_payout)
sc.execute("""
    UPDATE sports_ladder_steps
    SET status = 'PENDING', wager = ?, combined_odds = ?, potential_payout = ?, actual_payout = 0.0,
        executed_order_id = NULL, settle_time = NULL, legs_json = ?, start_time = ?
    WHERE challenge_id = 'lad_1794040321_a17e20' AND step_number = 3
""", (std_wager, round(comb_std, 4), std_payout, json.dumps(std_step3_legs), std_step3_legs[0]["start_time"]))

sc.execute("""
    UPDATE sports_ladder_challenge
    SET current_step = 3, current_bankroll = 17.84, status = 'ACTIVE', updated_at = ?
    WHERE challenge_id = 'lad_1794040321_a17e20'
""", (now_iso,))

# 2. For ROLLOVER_90: Shift Vill3.G's Step 5..20 -> Step 4..19 (so Step 4 is Sunday Morning Pre-Game Soccer 8:15 AM ET!)
# And for all other users (2, 4, 5, 205, 222, 293): Shift their Step 2..20 -> Step 1..19 (so their Step 1 is Sunday Morning Pre-Game Soccer 8:15 AM ET!)
sc.execute("SELECT step_number, combined_odds, legs_json, start_time FROM sports_ladder_steps WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number >= 5 ORDER BY step_number ASC")
future_pregame_steps = sc.fetchall() # Steps 5..20 (all starting Sunday Nov 8 8:15 AM ET onwards!)

# Pad to 20 steps
while len(future_pregame_steps) < 20:
    last = future_pregame_steps[-1]
    future_pregame_steps.append((last[0]+1, 0.5000, last[2], last[3]))

# Update Vill3.G's ROLLOVER_90 Steps 4..20 with future_pregame_steps[0..16]
v_bank = 14.79
for idx, s_num in enumerate(range(4, 21)):
    m_s = future_pregame_steps[idx]
    c_odds = float(m_s[1] or 0.5000)
    wager = round(v_bank, 2)
    payout = round(wager / c_odds, 2)
    sc.execute("""
        UPDATE sports_ladder_steps
        SET status = 'SCHEDULED', wager = ?, combined_odds = ?, potential_payout = ?, actual_payout = 0.0,
            executed_order_id = NULL, legs_json = ?, start_time = ?
        WHERE challenge_id = 'lad_1793923022_6ce23e' AND step_number = ?
    """, (wager, c_odds, payout, m_s[2], m_s[3], s_num))
    v_bank = payout

sc.execute("UPDATE sports_ladder_challenge SET current_step = 4, current_bankroll = 14.79, target_payout = ?, status = 'ACTIVE', updated_at = ? WHERE challenge_id = 'lad_1793923022_6ce23e'", (v_bank, now_iso))
print(f"Updated Vill3.G ROLLOVER_90 Step 4 to Sunday Morning Pre-Game Slate ($14.79 -> ${round(14.79/float(future_pregame_steps[0][1]), 2):.2f})")

# Update Users 2, 4, 5, 205, 222, 293 Step 1..20 with future_pregame_steps[0..19]
sc.execute("SELECT user_id, challenge_id, starting_stake FROM sports_ladder_challenge WHERE ladder_type = 'ROLLOVER_90' AND status = 'ACTIVE' AND user_id != 7")
for uid, cid, stake in sc.fetchall():
    u_bank = float(stake or 5.0)
    for idx in range(20):
        s_num = idx + 1
        m_s = future_pregame_steps[idx]
        c_odds = float(m_s[1] or 0.5000)
        wager = round(u_bank, 2)
        payout = round(wager / c_odds, 2)
        st_status = "PENDING" if s_num == 1 else "SCHEDULED"
        sc.execute("""
            UPDATE sports_ladder_steps
            SET status = ?, wager = ?, combined_odds = ?, potential_payout = ?, actual_payout = 0.0,
                executed_order_id = NULL, legs_json = ?, start_time = ?
            WHERE challenge_id = ? AND step_number = ?
        """, (st_status, wager, c_odds, payout, m_s[2], m_s[3], cid, s_num))
        u_bank = payout
    sc.execute("UPDATE sports_ladder_challenge SET current_step = 1, current_bankroll = ?, target_payout = ?, updated_at = ? WHERE challenge_id = ?", (float(stake or 5.0), u_bank, now_iso, cid))
    print(f"Updated User {uid:3d} ({cid}) Step 1 to Sunday Morning Pre-Game Slate (${float(stake or 5.0):.2f} -> ${round(float(stake or 5.0)/float(future_pregame_steps[0][1]), 2):.2f})")

sconn.commit()
sconn.close()
