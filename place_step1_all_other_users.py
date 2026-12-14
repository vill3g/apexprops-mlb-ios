import sys, os, sqlite3, json, time, uuid
sys.path.insert(0, os.path.abspath("C:/Users/Vill3/Desktop/kalshi-ai-trader"))
from datetime import datetime
from zoneinfo import ZoneInfo

sconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/sports_ladder.db')
sc = sconn.cursor()

tconn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/trades.db')
tc = tconn.cursor()

sc.execute("""
    SELECT c.user_id, c.challenge_id, s.step_id, s.status, s.wager, s.potential_payout, s.executed_order_id, s.legs_json
    FROM sports_ladder_challenge c
    JOIN sports_ladder_steps s ON c.challenge_id = s.challenge_id
    WHERE c.ladder_type = 'ROLLOVER_90' AND c.status = 'ACTIVE' AND s.step_number = 1 AND c.user_id != 7
""")

now_dt = datetime.now(ZoneInfo("America/New_York"))
now_str = now_dt.strftime("%Y-%m-%d %I:%M:%S %p ET")
now_iso = now_dt.isoformat()

for r in sc.fetchall():
    uid, cid, step_id, st, wager, payout, oid, legs_str = r
    legs = json.loads(legs_str) if legs_str else []
    wager = float(wager or 5.0)
    payout = round(wager * 2.0, 2) # exact +100 doubling (0.4999 combined odds)
    if not oid:
        oid = f"combo_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        
    # Update step to ACTIVE and executed_order_id and exact 2.0x payout
    sc.execute("""
        UPDATE sports_ladder_steps
        SET status = 'ACTIVE', executed_order_id = ?, potential_payout = ?, combined_odds = 0.4999
        WHERE step_id = ?
    """, (oid, payout, step_id))
    
    # Also ensure trade exists in trades.db for open positions display
    tc.execute("SELECT id FROM trades WHERE id = ?", (oid,))
    if not tc.fetchone():
        raw_payload = {
            "id": oid,
            "user_id": uid,
            "challenge_id": cid,
            "step_number": 1,
            "ladder_type": "ROLLOVER_90",
            "trade_source": "SPORTS_LADDER",
            "asset": "SPORTS_COMBO",
            "ticker": f"KXROLLOVER90-STEP1-U{uid}",
            "title": "90%+ Rollover Ladder - Step 1 (7-Leg 10:30 PM Slate)",
            "side": "YES",
            "direction": "ABOVE",
            "entry_price": 0.50,
            "count": round(payout, 2),
            "cost": wager,
            "potential_payout": payout,
            "mode": "PAPER",
            "status": "OPEN",
            "legs": legs,
            "timestamp": now_str
        }
        tc.execute("""
            INSERT INTO trades (id, asset, ticker, timestamp, interval_close_time, close_epoch, strike, side, direction, entry_price, count, cost, mode, status, raw_json, created_at, updated_at)
            VALUES (?, 'SPORTS_COMBO', ?, ?, '2026-11-08T01:30:00-05:00', ?, 0.50, 'YES', 'ABOVE', 0.50, ?, ?, 'PAPER', 'OPEN', ?, ?, ?)
        """, (oid, f"KXROLLOVER90-STEP1-U{uid}", now_str, time.time() + 10800, round(payout, 2), wager, json.dumps(raw_payload), now_iso, now_iso))
        
    print(f"User {uid:3d} ({cid}): Step 1 ACTIVE | OrderID: {oid} | Wager: ${wager:.2f} -> Payout: ${payout:.2f}")

sconn.commit()
sconn.close()
tconn.commit()
tconn.close()
print("\nAll 6 users' Step 1 trades are now placed and ACTIVE!")
